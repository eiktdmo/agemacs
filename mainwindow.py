import csv
import difflib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from PyQt6.QtCore import QEvent, QFileSystemWatcher, QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFileSystemModel, QFont, QIcon, QKeySequence, QPalette, QPixmap, QShortcut, QTextDocument
from PyQt6.QtNetwork import QLocalServer
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFontDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTabBar,
    QTabWidget,
    QTextEdit,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from chem_tools import ChemToolsMixin
from codeeditor import CodeEditor, THEMES
from collab_client import CollabClient
from command_palette import CommandPaletteDialog, extract_document_symbols
from editor_widgets import EditorPane, FindBar, Minibuffer
from highlighter import AgyHighlighter
from pdf_pane import PdfViewerPane, _PdfPageLabel
from preview_pane import LivePreviewMixin, VisualPreviewPane, find_source_line_for_preview_text
from qm_navigator import QMNavigatorPane, detect_qm_program
from qm_runner import QM_CODE_DISPLAY, detect_qm_input_code
from terminal_pane import TerminalPane
from tex_tools import TexToolsMixin


class MainWindow(QMainWindow, ChemToolsMixin, LivePreviewMixin, TexToolsMixin):
    """Main application window for AgyEditor."""

    @property
    def current_file(self) -> Path | None:
        return getattr(self.editor, "_file_path", None) if hasattr(self, "editor") else None

    @current_file.setter
    def current_file(self, value: Path | None) -> None:
        if hasattr(self, "editor") and self.editor is not None:
            self.editor._file_path = value

    def __init__(self, file_path: str | None = None, line: int | None = None):
        super().__init__()

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.file_model = QFileSystemModel()
        self.file_model.setRootPath(str(Path.cwd()))
        self.file_tree = QTreeView()
        self.file_tree.setModel(self.file_model)
        self.file_tree.setRootIndex(self.file_model.index(str(Path.cwd())))
        for col in (1, 2, 3):
            self.file_tree.hideColumn(col)
        self.file_tree.setMaximumWidth(240)
        self.file_tree.doubleClicked.connect(self._on_tree_double_clicked)
        self.file_tree.hide()
        self.splitter.addWidget(self.file_tree)

        self.outline_list = QListWidget()
        self.outline_list.setMaximumWidth(240)
        self.outline_list.itemClicked.connect(self._on_outline_clicked)
        self.outline_list.hide()
        self.splitter.addWidget(self.outline_list)

        self.qm_nav = QMNavigatorPane(self)
        self.qm_nav.jump_requested.connect(
            lambda ln: (self.editor.goto_line(ln), self.editor.centerCursor(), self.editor.setFocus())
        )
        self.qm_nav.open_sibling_requested.connect(lambda p: self.open_file(p))
        self.qm_nav.open_agymolden_requested.connect(self.open_calculation_in_agymolden)
        self.qm_nav.open_step_xyz_requested.connect(self._open_xyz_text_in_agymolden)
        self.qm_nav.summary_requested.connect(self.chem_output_summary)
        self.qm_nav.extract_xyz_requested.connect(self.chem_extract_geometry)
        self.qm_nav.hide()
        self._qm_nav_user_hidden: bool = False
        self._qm_nav_user_pinned: bool = False
        self.splitter.addWidget(self.qm_nav)

        self.editor_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.editor = CodeEditor()
        self.editor._file_path = None
        self.editor.highlighter = AgyHighlighter(self.editor.document())
        pane0 = EditorPane()
        pane0.add_editor(self.editor, "Untitled")
        self._connect_pane_signals(pane0)
        self.panes: list[CodeEditor] = [self.editor]
        self.editor_splitter.addWidget(pane0)
        self.splitter.addWidget(self.editor_splitter)

        self.md_preview = VisualPreviewPane(self)
        self.md_preview.hide()
        self._md_theme = "light"
        self._current_preview_source: Path | None = None
        self.splitter.addWidget(self.md_preview)

        self.pdf_preview = PdfViewerPane(self)
        self.pdf_preview.clicked.connect(self._on_pdf_clicked)
        self.pdf_preview.double_clicked.connect(self._on_pdf_double_clicked)
        self.pdf_preview.installEventFilter(self)
        self.pdf_preview.viewport().installEventFilter(self)
        self.pdf_preview.hide()
        self._sync_guard = False
        self._src_to_pdf_timer = QTimer(self)
        self._src_to_pdf_timer.setSingleShot(True)
        self._src_to_pdf_timer.timeout.connect(self._auto_sync_source_to_pdf)
        self._pdf_to_src_timer = QTimer(self)
        self._pdf_to_src_timer.setSingleShot(True)
        self._pdf_to_src_timer.timeout.connect(self._auto_sync_pdf_to_source)
        self._src_to_md_timer = QTimer(self)
        self._src_to_md_timer.setSingleShot(True)
        self._src_to_md_timer.timeout.connect(self._auto_sync_source_to_md)
        self._md_to_src_timer = QTimer(self)
        self._md_to_src_timer.setSingleShot(True)
        self._md_to_src_timer.timeout.connect(lambda: self._auto_sync_md_to_source(from_cursor=False))
        self.md_preview.verticalScrollBar().valueChanged.connect(
            lambda _v: self._md_to_src_timer.start(200) if (not self._sync_guard and self.md_preview.isVisible()) else None
        )
        self.md_preview.cursorPositionChanged.connect(
            lambda: self._auto_sync_md_to_source(from_cursor=True)
            if (not self._sync_guard and self.md_preview.isVisible() and self.md_preview.hasFocus())
            else None
        )
        self.pdf_preview.verticalScrollBar().valueChanged.connect(
            lambda _v: self._pdf_to_src_timer.start(250) if not self._sync_guard else None
        )
        self.splitter.addWidget(self.pdf_preview)
        self.splitter.splitterMoved.connect(self._on_splitter_resized)
        self.find_bar = FindBar(self.editor)
        self.minibuffer = Minibuffer(self)
        self._theme = "dark"
        self.collab = CollabClient(self)
        self._applying_remote = False
        self._collab_timer = QTimer(self)
        self._collab_timer.setSingleShot(True)
        self._collab_timer.setInterval(120)
        self._collab_timer.timeout.connect(self._send_collab_update)
        self._collab_cursor_timer = QTimer(self)
        self._collab_cursor_timer.setSingleShot(True)
        self._collab_cursor_timer.setInterval(100)
        self._collab_cursor_timer.timeout.connect(self._send_collab_cursor)
        self.collab.remote_update.connect(self._on_collab_remote_update)
        self.collab.remote_delta.connect(self._on_collab_remote_delta)
        self.collab.remote_cursor.connect(self._on_collab_remote_cursor)
        self.collab.status_changed.connect(self._on_collab_status_changed)
        self.collab.message.connect(self._on_collab_message)
        from collab_project import ProjectSync
        self.project_sync = ProjectSync(self)
        self.project_sync.status.connect(lambda m: self.statusBar().showMessage(m, 6000))
        self.project_sync.presence.connect(self._on_project_presence)
        self.project_sync.file_updated.connect(self._on_project_file_updated)
        self.project_sync.initial_sync_done.connect(self._open_pending_project_doc)
        self._collab_project = None
        self._pending_project_open = None
        self._collab_followed_rel = ""
        self._active_collab_invite: str = ""
        self.file_watcher = QFileSystemWatcher(self)
        self.file_watcher.fileChanged.connect(self._on_external_file_changed)

        self.emacs_hint_bar = QLabel(
            "  Emacs:  C-a/C-e Line  |  C-Space Mark  |  C-w/M-w Kill/Copy  |  "
            "C-k Kill Line  |  C-y/M-y Yank/Cycle  |  C-x C-s Save  |  C-x r k/M-w/y Rect  |  C-g Cancel"
        )
        self.emacs_hint_bar.setFixedHeight(24)
        self.emacs_hint_bar.hide()

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.splitter, 1)
        self.tex_log_list = QListWidget()
        self.tex_log_list.setMaximumHeight(130)
        self.tex_log_list.itemClicked.connect(self._on_tex_error_clicked)
        self.tex_log_list.hide()
        layout.addWidget(self.tex_log_list)
        layout.addWidget(self.find_bar)
        layout.addWidget(self.minibuffer)
        self.emacs_hint_bar.hide()
        self.emacs_modeline = QLabel("-UUU:----F1  *scratch*   (1,0)  (Emacs)")
        self.emacs_modeline.setFixedHeight(22)
        self.emacs_modeline.setStyleSheet(
            "background-color: #30363d; color: #f0f6fc; padding: 2px 8px; "
            "font-family: monospace; font-size: 12px; border-top: 1px solid #484f58;"
        )
        layout.addWidget(self.emacs_modeline)
        self.setCentralWidget(central)

        self._setup_menus()
        self._setup_statusbar()
        self._connect_signals()
        self.set_theme("dark")
        self._on_mode_changed(self.editor.mode)
        self.load_preferences()

        self.resize(900, 650)
        self._update_title()
        self._update_cursor_status()
        self._start_companion_ipc()

        self.md_preview.viewport().installEventFilter(self)
        from PyQt6.QtWidgets import QApplication
        if QApplication.instance():
            QApplication.instance().installEventFilter(self)
            QApplication.instance().focusChanged.connect(self._on_app_focus_changed)

        if file_path:
            self.open_file(file_path, line=line)
        elif hasattr(self, "_session_file") and self._session_file:
            p = Path(self._session_file)
            if p.exists():
                self.open_file(str(p), line=getattr(self, "_session_line", None))

    def _start_companion_ipc(self) -> None:
        """Listen for companion IPC messages (e.g. from AgyMolden) to open files in this window."""
        server_name = "agemacs_companion_ipc"
        QLocalServer.removeServer(server_name)
        self._companion_server = QLocalServer(self)
        self._companion_server.newConnection.connect(self._on_companion_connection)
        self._companion_server.listen(server_name)

    def _on_companion_connection(self) -> None:
        while self._companion_server.hasPendingConnections():
            sock = self._companion_server.nextPendingConnection()
            if sock is None:
                continue
            sock.waitForReadyRead(500)
            raw = bytes(sock.readAll()).decode("utf-8", errors="ignore").strip()
            sock.disconnectFromServer()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                msg = {"action": "open", "files": [raw]}
            if msg.get("action") == "open":
                files = msg.get("files") or ([msg["file"]] if msg.get("file") else [])
                opened = []
                for f in files:
                    p = Path(f)
                    if p.is_file():
                        self.open_file(str(p))
                        opened.append(p.name)
                if opened:
                    self.statusBar().showMessage(f"Opened from companion: {', '.join(opened)}", 3000)
                self.showNormal()
                self.raise_()
                self.activateWindow()

    def _setup_menus(self) -> None:
        menu_bar = self.menuBar()

        # File menu
        file_menu = menu_bar.addMenu("&File")

        self.act_new = QAction("&New", self)
        self.act_new.setShortcut(QKeySequence("Ctrl+N"))
        self.act_new.triggered.connect(self.new_file)
        file_menu.addAction(self.act_new)

        self.act_open = QAction("&Open...", self)
        self.act_open.setShortcut(QKeySequence("Ctrl+O"))
        self.act_open.triggered.connect(self.open_file_dialog)
        file_menu.addAction(self.act_open)

        self.act_quick_open = QAction("&Quick Open...", self)
        self.act_quick_open.setShortcut(QKeySequence("Ctrl+P"))
        self.act_quick_open.triggered.connect(self.quick_open_minibuffer)
        file_menu.addAction(self.act_quick_open)

        act_diff = QAction("&Compare with File (Diff)...", self)
        act_diff.triggered.connect(self.compare_with_file)
        file_menu.addAction(act_diff)

        self.act_save = QAction("&Save", self)
        self.act_save.setShortcut(QKeySequence("Ctrl+S"))
        self.act_save.triggered.connect(self.save_file)
        file_menu.addAction(self.act_save)

        self.act_save_as = QAction("Save &As...", self)
        self.act_save_as.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.act_save_as.triggered.connect(self.save_file_as)
        file_menu.addAction(self.act_save_as)

        self.recent_menu = file_menu.addMenu("&Recent Files")
        self._recent_files: list[str] = []

        file_menu.addSeparator()
        act_save_prefs = QAction("Save &Preferences", self)
        act_save_prefs.triggered.connect(self.save_preferences)
        file_menu.addAction(act_save_prefs)

        file_menu.addSeparator()
        act_exit = QAction("E&xit", self)
        act_exit.setShortcut(QKeySequence("Ctrl+Q"))
        act_exit.triggered.connect(self.close)
        file_menu.addAction(act_exit)

        # Edit menu
        edit_menu = menu_bar.addMenu("&Edit")

        self.act_undo = QAction("&Undo", self)
        self.act_undo.triggered.connect(lambda: self.editor.undo())
        edit_menu.addAction(self.act_undo)

        self.act_redo = QAction("&Redo", self)
        self.act_redo.triggered.connect(lambda: self.editor.redo())
        edit_menu.addAction(self.act_redo)

        edit_menu.addSeparator()
        act_cut = QAction("Cu&t", self)
        act_cut.triggered.connect(lambda: self.editor.cut())
        edit_menu.addAction(act_cut)

        act_copy = QAction("&Copy", self)
        act_copy.triggered.connect(lambda: self.editor.copy())
        edit_menu.addAction(act_copy)

        act_paste = QAction("&Paste", self)
        act_paste.triggered.connect(lambda: self.editor.paste())
        edit_menu.addAction(act_paste)

        act_sel_all = QAction("Select &All", self)
        act_sel_all.triggered.connect(lambda: self.editor.selectAll())
        edit_menu.addAction(act_sel_all)

        edit_menu.addSeparator()
        self.act_find = QAction("&Find...", self)
        self.act_find.setShortcut(QKeySequence("Ctrl+F"))
        self.act_find.triggered.connect(lambda: self.find_bar.open_and_focus(replace=False))
        edit_menu.addAction(self.act_find)

        self.act_replace = QAction("&Replace...", self)
        self.act_replace.setShortcut(QKeySequence("Ctrl+H"))
        self.act_replace.triggered.connect(lambda: self.find_bar.open_and_focus(replace=True))
        edit_menu.addAction(self.act_replace)

        self.act_goto = QAction("&Go to Line...", self)
        self.act_goto.setShortcut(QKeySequence("Ctrl+G"))
        self.act_goto.triggered.connect(self.goto_line_dialog)
        edit_menu.addAction(self.act_goto)

        act_find_proj = QAction("Find in &Project...", self)
        act_find_proj.setShortcut(QKeySequence("Ctrl+Shift+F"))
        act_find_proj.triggered.connect(self.find_in_project)
        edit_menu.addAction(act_find_proj)

        self.act_symbol_outline = QAction("Go to &Symbol / Outline...", self)
        self.act_symbol_outline.setShortcut(QKeySequence("Ctrl+Shift+O"))
        self.act_symbol_outline.triggered.connect(self.open_symbol_outline)
        edit_menu.addAction(self.act_symbol_outline)

        # View menu
        view_menu = menu_bar.addMenu("&View")
        mode_menu = view_menu.addMenu("Keybinding &Mode")
        self.act_toggle_mode = QAction("Cycle &Mode (Standard / Emacs / Vim)", self)
        self.act_toggle_mode.setShortcut(QKeySequence("Ctrl+Shift+E"))
        self.act_toggle_mode.triggered.connect(self.toggle_mode)
        mode_menu.addAction(self.act_toggle_mode)
        mode_menu.addSeparator()
        self._mode_actions: dict[str, QAction] = {}
        for m_key, m_label in (("standard", "Standard"), ("emacs", "Emacs"), ("vim", "Vim")):
            act_m = QAction(m_label, self)
            act_m.setCheckable(True)
            act_m.setChecked(m_key == "emacs")
            act_m.triggered.connect(lambda _c=False, mk=m_key: self.set_mode(mk))
            mode_menu.addAction(act_m)
            self._mode_actions[m_key] = act_m
        self.act_cycle_theme = QAction("Toggle &Light / Dark Mode", self)
        self.act_cycle_theme.setShortcut(QKeySequence("Ctrl+Shift+T"))
        self.act_cycle_theme.triggered.connect(self.cycle_theme)
        view_menu.addAction(self.act_cycle_theme)

        theme_menu = view_menu.addMenu("Select &Theme")
        for t_key, t_label in (
            ("light", "Light"),
            ("dark", "Dark"),
            ("high_contrast", "High-Contrast Dark"),
            ("dracula", "Dracula"),
            ("nord", "Nord"),
            ("solarized_dark", "Solarized Dark"),
            ("gruvbox_dark", "Gruvbox Dark"),
        ):
            act_t = QAction(t_label, self)
            act_t.triggered.connect(lambda _checked=False, k=t_key: self.set_theme(k))
            theme_menu.addAction(act_t)

        view_menu.addSeparator()
        act_run_cmd = QAction("&Run Shell Command...", self)
        act_run_cmd.setShortcut(QKeySequence("Ctrl+Shift+R"))
        act_run_cmd.triggered.connect(self.run_command_minibuffer)
        view_menu.addAction(act_run_cmd)

        self.act_term = QAction("Open &Terminal Pane", self)
        self.act_term.setShortcut(QKeySequence("F12"))
        self.act_term.triggered.connect(self.open_terminal_pane)
        view_menu.addAction(self.act_term)

        view_menu.addSeparator()
        act_font = QAction("&Font...", self)
        act_font.triggered.connect(self.choose_font)
        view_menu.addAction(act_font)

        act_keybindings = QAction("&Keybindings Map...", self)
        act_keybindings.triggered.connect(self.open_keybindings_dialog)
        view_menu.addAction(act_keybindings)

        # TeX menu
        tex_menu = menu_bar.addMenu("&TeX")
        self.act_tex_compile = QAction("&Compile && View PDF", self)
        self.act_tex_compile.setShortcuts([QKeySequence("Ctrl+Shift+B"), QKeySequence("Ctrl+Return")])
        self.act_tex_compile.triggered.connect(self.smart_compile_or_run)
        tex_menu.addAction(self.act_tex_compile)

        act_tex_slide = QAction("Compile Current &Slide (Beamer)", self)
        act_tex_slide.setShortcut(QKeySequence("Ctrl+Shift+L"))
        act_tex_slide.triggered.connect(self.tex_compile_current_slide)
        tex_menu.addAction(act_tex_slide)

        self.act_toggle_pdf = QAction("Toggle &PDF Pane", self)
        self.act_toggle_pdf.setShortcut(QKeySequence("Ctrl+Shift+P"))
        self.act_toggle_pdf.triggered.connect(self.toggle_pdf_pane)
        tex_menu.addAction(self.act_toggle_pdf)

        act_tex_full = QAction("&Full Build (pdflatex + bibtex)", self)
        act_tex_full.triggered.connect(self.tex_full_build)
        tex_menu.addAction(act_tex_full)

        self.act_tex_outline = QAction("Toggle &Outline", self)
        self.act_tex_outline.setCheckable(True)
        self.act_tex_outline.triggered.connect(self.toggle_tex_outline)
        tex_menu.addAction(self.act_tex_outline)

        act_tex_wc = QAction("&Word Count", self)
        act_tex_wc.triggered.connect(self.tex_word_count)
        tex_menu.addAction(act_tex_wc)

        self.act_visual_mode = QAction("Toggle &Code / Visual", self)
        self.act_visual_mode.setCheckable(True)
        self.act_visual_mode.triggered.connect(self.toggle_visual_mode)
        tex_menu.addAction(self.act_visual_mode)

        self.act_auto_compile = QAction("&Auto-Compile on Save", self)
        self.act_auto_compile.setCheckable(True)
        tex_menu.addAction(self.act_auto_compile)

        act_synctex = QAction("&Jump to PDF Page (SyncTeX)", self)
        act_synctex.triggered.connect(self.tex_synctex_jump)
        tex_menu.addAction(act_synctex)

        act_to_table = QAction("Selection to LaTeX &Table", self)
        act_to_table.triggered.connect(self.tex_selection_to_table)
        tex_menu.addAction(act_to_table)

        act_spell = QAction("&Spellcheck Document", self)
        act_spell.triggered.connect(self.tex_spellcheck)
        tex_menu.addAction(act_spell)

        self.act_eq_prev = QAction("Preview &Equation / \\ce{...}", self)
        self.act_eq_prev.setShortcut(QKeySequence("Ctrl+Shift+Q"))
        self.act_eq_prev.triggered.connect(self.tex_preview_equation)
        tex_menu.addAction(self.act_eq_prev)

        act_all_eq = QAction("View &All Equations", self)
        act_all_eq.triggered.connect(self.tex_view_all_equations)
        tex_menu.addAction(act_all_eq)

        act_figs = QAction("Preview &Figures", self)
        act_figs.triggered.connect(self.tex_preview_figures)
        tex_menu.addAction(act_figs)

        act_check_refs = QAction("Check &Refs && Cites", self)
        act_check_refs.triggered.connect(self.tex_check_refs_cites)
        tex_menu.addAction(act_check_refs)

        act_comments = QAction("Review &Comments / TODOs", self)
        act_comments.triggered.connect(self.tex_list_comments)
        tex_menu.addAction(act_comments)

        act_doi = QAction("Fetch BibTeX from &DOI...", self)
        act_doi.triggered.connect(self.tex_fetch_doi)
        tex_menu.addAction(act_doi)

        wrap_menu = tex_menu.addMenu("&Wrap Selection")
        for w_label, w_pre, w_suf in (
            ("As \\ce{...}", "\\ce{", "}"),
            ("As \\num{...}", "\\num{", "}"),
            ("As \\textbf{...}", "\\textbf{", "}"),
            ("As \\textit{...}", "\\textit{", "}"),
            ("As $...$", "$", "$"),
        ):
            act_w = QAction(w_label, self)
            act_w.triggered.connect(lambda _c=False, p=w_pre, s=w_suf: self._wrap_selection(p, s))
            wrap_menu.addAction(act_w)

        act_fold = QAction("&Fold / Unfold Block at Cursor", self)
        act_fold.setShortcut(QKeySequence("Ctrl+Alt+F"))
        act_fold.triggered.connect(lambda: self.editor.toggle_fold_current_block())
        tex_menu.addAction(act_fold)

        bib_menu = tex_menu.addMenu("Insert &BibTeX")
        for b_label, b_tmpl in (
            ("@article", "@article{key,\n  author = {},\n  title = {},\n  journal = {},\n  year = {},\n}\n"),
            ("@book", "@book{key,\n  author = {},\n  title = {},\n  publisher = {},\n  year = {},\n}\n"),
            ("@inproceedings", "@inproceedings{key,\n  author = {},\n  title = {},\n  booktitle = {},\n  year = {},\n}\n"),
        ):
            act_b = QAction(b_label, self)
            act_b.triggered.connect(lambda _c=False, t=b_tmpl: self.editor.textCursor().insertText(t))
            bib_menu.addAction(act_b)

        self.act_proj_tree = QAction("Toggle &Project File Tree", self)
        self.act_proj_tree.setCheckable(True)
        self.act_proj_tree.triggered.connect(self.toggle_project_tree)
        view_menu.addAction(self.act_proj_tree)


        self.act_zen = QAction("Toggle &Zen Mode", self)
        self.act_zen.setShortcut(QKeySequence("Ctrl+Shift+Z"))
        self.act_zen.setCheckable(True)
        self.act_zen.triggered.connect(self.toggle_zen_mode)
        view_menu.addAction(self.act_zen)

        tex_menu.addSeparator()
        snip_menu = tex_menu.addMenu("Insert &Snippet")
        for label, snippet in (
            ("Equation", "\\begin{equation}\n    \n\\end{equation}\n"),
            ("Figure", "\\begin{figure}[htbp]\n    \\centering\n    \\includegraphics[width=0.8\\textwidth]{}\n    \\caption{}\n    \\label{fig:}\n\\end{figure}\n"),
            ("Table", "\\begin{table}[htbp]\n    \\centering\n    \\begin{tabular}{cc}\n        \\hline\n        A & B \\\\\n        \\hline\n    \\end{tabular}\n    \\caption{}\n    \\label{tab:}\n\\end{table}\n"),
            ("Section", "\\section{}\n"),
        ):
            act_s = QAction(label, self)
            act_s.triggered.connect(lambda _c=False, s=snippet: self.editor.textCursor().insertText(s))
            snip_menu.addAction(act_s)

        dpi_menu = tex_menu.addMenu("PDF Render &Quality")
        for dpi, label in ((150, "150 DPI (Fast)"), (200, "200 DPI (Balanced)"), (300, "300 DPI (Sharp)")):
            act_d = QAction(label, self)
            act_d.triggered.connect(lambda _c=False, d=dpi: self.set_pdf_dpi(d))
            dpi_menu.addAction(act_d)

        self._tex_engine = "pdflatex"
        engine_menu = tex_menu.addMenu("TeX &Engine")
        self._tex_engine_actions: dict[str, QAction] = {}
        for eng in ("pdflatex", "xelatex", "lualatex"):
            act_e = QAction(eng, self)
            act_e.setCheckable(True)
            act_e.setChecked(eng == "pdflatex")
            act_e.triggered.connect(lambda _c=False, e=eng: self.set_tex_engine(e))
            engine_menu.addAction(act_e)
            self._tex_engine_actions[eng] = act_e

        tex_menu.addSeparator()
        act_gram_light = QAction("Grammar & Prose Check (&Lightweight)", self)
        act_gram_light.triggered.connect(self.grammar_check_lightweight)
        tex_menu.addAction(act_gram_light)

        act_gram_lt = QAction("Deep Grammar Check (&LanguageTool API)", self)
        act_gram_lt.triggered.connect(self.grammar_check_languagetool)
        tex_menu.addAction(act_gram_lt)

        tex_menu.addSeparator()
        act_tex_clean = QAction("Clean &Aux Files", self)
        act_tex_clean.triggered.connect(self.tex_clean_aux)
        tex_menu.addAction(act_tex_clean)

        # Tools menu (Terminal, Shell, Collab)
        tools_menu = menu_bar.addMenu("&Tools")
        self.tools_menu = tools_menu
        tools_menu.addAction(self.act_term)
        tools_menu.addAction(act_run_cmd)
        tools_menu.addSeparator()

        act_collab_share = QAction("&Share Document / Project...", self)
        act_collab_share.setStatusTip("Share this document or project folder and copy the invite link")
        act_collab_share.triggered.connect(self.collab_one_click_share)
        tools_menu.addAction(act_collab_share)
        self.act_collab_share = act_collab_share

        act_collab_join = QAction("&Join Shared Session...", self)
        act_collab_join.setStatusTip("Join a shared document or project using an invite link")
        act_collab_join.triggered.connect(self.collab_one_click_join)
        tools_menu.addAction(act_collab_join)
        self.act_collab_join = act_collab_join

        act_collab_copy = QAction("&Copy Invite Link", self)
        act_collab_copy.setStatusTip("Copy the active collaboration invite link to the clipboard")
        act_collab_copy.setEnabled(False)
        act_collab_copy.triggered.connect(self.collab_copy_invite)
        tools_menu.addAction(act_collab_copy)
        self.act_collab_copy_invite = act_collab_copy

        act_collab_disc = QAction("&Disconnect Session", self)
        act_collab_disc.setEnabled(False)
        act_collab_disc.triggered.connect(self.collab_disconnect_all)
        tools_menu.addAction(act_collab_disc)
        self.act_collab_disc = act_collab_disc

        tools_menu.addSeparator()
        self.collab_adv_menu = tools_menu.addMenu("&Advanced Collaboration")

        act_collab_relay = QAction("Cloud Sharing &Setup (LAN only)...", self)
        act_collab_relay.setStatusTip("Configure your free 24/7 Cloudflare Worker relay for internet collab")
        act_collab_relay.triggered.connect(self.collab_set_relay_url)
        self.collab_adv_menu.addAction(act_collab_relay)
        self.act_collab_relay = act_collab_relay

        act_collab_quick = QAction("&Reconnect Last Session", self)
        act_collab_quick.triggered.connect(self.collab_quick_connect)
        self.collab_adv_menu.addAction(act_collab_quick)
        self.act_collab_quick = act_collab_quick

        self.collab_adv_menu.addSeparator()

        act_collab_host = QAction("&Host Manual LAN Server...", self)
        act_collab_host.triggered.connect(self.collab_host_server)
        self.collab_adv_menu.addAction(act_collab_host)
        self.act_collab_host = act_collab_host

        act_collab_stop = QAction("S&top LAN Server", self)
        act_collab_stop.setEnabled(False)
        act_collab_stop.triggered.connect(self.collab_stop_server)
        self.collab_adv_menu.addAction(act_collab_stop)
        self.act_collab_stop = act_collab_stop

        act_collab_conn = QAction("&Connect Manually (host:port)...", self)
        act_collab_conn.triggered.connect(self.collab_connect_dialog)
        self.collab_adv_menu.addAction(act_collab_conn)
        self.act_collab_conn = act_collab_conn

        tools_menu.addSeparator()
        act_desktop_icon = QAction("Create &Desktop Shortcut...", self)
        act_desktop_icon.setStatusTip("Create a Desktop launcher icon for AgyEditor (agemacs)")
        act_desktop_icon.triggered.connect(lambda _c=False: self.create_desktop_shortcut())
        tools_menu.addAction(act_desktop_icon)
        self.act_desktop_icon = act_desktop_icon

        self._setup_chem_menu(menu_bar)

        # Help menu
        help_menu = menu_bar.addMenu("&Help")
        act_guide = QAction("&User Guide && Workflows (README)...", self)
        act_guide.setShortcut(QKeySequence("F1"))
        act_guide.setStatusTip("Open full instructions for Collab, Figures/Folders, Git, and OS setup (F1)")
        act_guide.triggered.connect(self.open_user_guide_dialog)
        help_menu.addAction(act_guide)

        act_help_keys = QAction("&Keybindings Map...", self)
        act_help_keys.triggered.connect(self.open_keybindings_dialog)
        help_menu.addAction(act_help_keys)

        act_doctor = QAction("Run Environment &Doctor...", self)
        act_doctor.triggered.connect(self.open_doctor_dialog)
        help_menu.addAction(act_doctor)

        help_menu.addSeparator()
        act_about = QAction("&About AgyEditor (agemacs)", self)
        act_about.triggered.connect(self.open_about_dialog)
        help_menu.addAction(act_about)

        act_zoom_in = QAction("Zoom &In", self)
        act_zoom_in.setShortcuts([QKeySequence("Ctrl+="), QKeySequence("Ctrl++")])
        act_zoom_in.triggered.connect(lambda: self.adjust_font_size(1))
        view_menu.addAction(act_zoom_in)

        act_zoom_out = QAction("Zoom &Out", self)
        act_zoom_out.setShortcut(QKeySequence("Ctrl+-"))
        act_zoom_out.triggered.connect(lambda: self.adjust_font_size(-1))
        view_menu.addAction(act_zoom_out)

        view_menu.addSeparator()
        act_next_tab = QAction("Cycle &Tabs in Active Pane", self)
        act_next_tab.setShortcut(QKeySequence("Ctrl+Tab"))
        act_next_tab.triggered.connect(self.next_tab)
        view_menu.addAction(act_next_tab)

        act_next_win = QAction("Switch &Window / Pane", self)
        act_next_win.setShortcut(QKeySequence("Ctrl+Shift+Tab"))
        act_next_win.triggered.connect(self.focus_next_pane)
        view_menu.addAction(act_next_win)

        act_pdf_focus = QAction("Switch Focus: Editor <-> &PDF", self)
        act_pdf_focus.setShortcut(QKeySequence("F6"))
        act_pdf_focus.triggered.connect(self.toggle_pdf_focus)
        view_menu.addAction(act_pdf_focus)

        self.act_cmd_palette = QAction("Command &Palette...", self)
        self.act_cmd_palette.setShortcut(QKeySequence("Ctrl+Alt+P"))
        self.act_cmd_palette.triggered.connect(self.open_command_palette)
        view_menu.addAction(self.act_cmd_palette)

        sc_mx_palette = QShortcut(QKeySequence("Alt+X"), self)
        sc_mx_palette.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_mx_palette.activated.connect(self.open_command_palette)

        sc_w_dec = QShortcut(QKeySequence("Ctrl+Left"), self)
        sc_w_dec.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_w_dec.activated.connect(lambda: self.resize_active_pane(-40))

        sc_w_inc = QShortcut(QKeySequence("Ctrl+Right"), self)
        sc_w_inc.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_w_inc.activated.connect(lambda: self.resize_active_pane(40))

        sc_h_dec = QShortcut(QKeySequence("Ctrl+Up"), self)
        sc_h_dec.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_h_dec.activated.connect(lambda: self.resize_active_pane(-40, Qt.Orientation.Vertical))

        sc_h_inc = QShortcut(QKeySequence("Ctrl+Down"), self)
        sc_h_inc.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_h_inc.activated.connect(lambda: self.resize_active_pane(40, Qt.Orientation.Vertical))

        sc_buf = QShortcut(QKeySequence("Ctrl+B"), self)
        sc_buf.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_buf.activated.connect(self.switch_buffer_dialog)

        sc_ntab = QShortcut(QKeySequence("Ctrl+T"), self)
        sc_ntab.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_ntab.activated.connect(self.new_tab)

        sc_ctab = QShortcut(QKeySequence("Ctrl+Shift+W"), self)
        sc_ctab.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_ctab.activated.connect(lambda: self.close_tab(self._active_pane().tab_bar.currentIndex()))

        sc_ptab = QShortcut(QKeySequence("Ctrl+PageUp"), self)
        sc_ptab.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_ptab.activated.connect(self.prev_tab)

        sc_nxtab = QShortcut(QKeySequence("Ctrl+PageDown"), self)
        sc_nxtab.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_nxtab.activated.connect(self.next_tab)

        view_menu.addSeparator()
        self.act_md_preview = QAction("Toggle &Live Preview (.md/.html/.csv/.json/.tex/.xyz)", self)
        self.act_md_preview.setShortcut(QKeySequence("Ctrl+Shift+M"))
        self.act_md_preview.setCheckable(True)
        self.act_md_preview.triggered.connect(self.toggle_markdown_preview)
        view_menu.addAction(self.act_md_preview)

        act_md_theme = QAction("Toggle Markdown Preview &Light / Dark", self)
        act_md_theme.triggered.connect(self.toggle_markdown_theme)
        view_menu.addAction(act_md_theme)

        self.act_live_spell = QAction("Toggle Live &Spellcheck", self)
        self.act_live_spell.setCheckable(True)
        self.act_live_spell.setChecked(True)
        self.act_live_spell.triggered.connect(self.toggle_live_spellcheck)
        view_menu.addAction(self.act_live_spell)

        self.act_spell_hover = QAction("Spellcheck &Hover Suggestions", self)
        self.act_spell_hover.setCheckable(True)
        self.act_spell_hover.setChecked(True)
        self.act_spell_hover.triggered.connect(self.toggle_spell_hover)
        view_menu.addAction(self.act_spell_hover)

        self.act_tex_log = QAction("Toggle &Compilation Log", self)
        self.act_tex_log.setCheckable(True)
        self.act_tex_log.setChecked(False)
        self.act_tex_log.triggered.connect(self.toggle_tex_log_panel)
        view_menu.addAction(self.act_tex_log)
        view_menu.aboutToShow.connect(lambda: self.act_tex_log.setChecked(not self.tex_log_list.isHidden()))

        spell_lang_menu = view_menu.addMenu("Spellcheck &Language")
        self._spell_lang_actions: dict[str, QAction] = {}
        for code, label in (
            ("all", "All (English + Español + Português)"),
            ("en", "English"),
            ("es", "Español"),
            ("pt", "Português"),
        ):
            act_sl = QAction(label, self)
            act_sl.setCheckable(True)
            act_sl.setChecked(code == "all")
            act_sl.triggered.connect(lambda _c=False, c=code: self.set_spellcheck_language(c))
            spell_lang_menu.addAction(act_sl)
            self._spell_lang_actions[code] = act_sl

        self._custom_keybindings: dict[str, str] = {}
        self._keybinding_registry: list[dict] = [
            {"id": "file.new", "category": "File", "label": "New File", "default": "Ctrl+N", "obj": self.act_new},
            {"id": "file.open", "category": "File", "label": "Open File...", "default": "Ctrl+O", "obj": self.act_open},
            {"id": "file.quick_open", "category": "File", "label": "Quick Open...", "default": "Ctrl+P", "obj": self.act_quick_open},
            {"id": "file.save", "category": "File", "label": "Save", "default": "Ctrl+S", "obj": self.act_save},
            {"id": "edit.find", "category": "Edit", "label": "Find...", "default": "Ctrl+F", "obj": self.act_find},
            {"id": "edit.replace", "category": "Edit", "label": "Replace...", "default": "Ctrl+H", "obj": self.act_replace},
            {"id": "edit.goto", "category": "Edit", "label": "Go to Line...", "default": "Ctrl+G", "obj": self.act_goto},
            {"id": "edit.symbol_outline", "category": "Edit", "label": "Go to Symbol / Outline...", "default": "Ctrl+Shift+O", "obj": self.act_symbol_outline},
            {"id": "view.next_tab", "category": "View", "label": "Cycle Tabs in Active Pane", "default": "Ctrl+Tab", "obj": act_next_tab},
            {"id": "view.next_pane", "category": "View", "label": "Switch Window / Pane", "default": "Ctrl+Shift+Tab", "obj": act_next_win},
            {"id": "view.pdf_focus", "category": "View", "label": "Switch Focus: Editor <-> PDF", "default": "F6", "obj": act_pdf_focus},
            {"id": "view.md_preview", "category": "View", "label": "Toggle Live Preview", "default": "Ctrl+Shift+M", "obj": self.act_md_preview},
            {"id": "view.zen", "category": "View", "label": "Toggle Zen Mode", "default": "Ctrl+Shift+Z", "obj": self.act_zen},
            {"id": "view.terminal", "category": "View", "label": "Open Terminal Pane", "default": "F12", "obj": self.act_term},
            {"id": "view.run_cmd", "category": "View", "label": "Run Shell Command...", "default": "Ctrl+Shift+R", "obj": act_run_cmd},
            {"id": "view.switch_buf", "category": "View", "label": "Switch Buffer / Recent", "default": "Ctrl+B", "obj": sc_buf},
            {"id": "view.new_tab", "category": "View", "label": "New Tab", "default": "Ctrl+T", "obj": sc_ntab},
            {"id": "view.close_tab", "category": "View", "label": "Close Tab", "default": "Ctrl+Shift+W", "obj": sc_ctab},
            {"id": "tex.compile", "category": "TeX", "label": "Compile & View PDF", "default": "Ctrl+Shift+B", "obj": self.act_tex_compile},
            {"id": "tex.slide", "category": "TeX", "label": "Compile Current Slide (Beamer)", "default": "Ctrl+Shift+L", "obj": act_tex_slide},
            {"id": "tex.toggle_pdf", "category": "TeX", "label": "Toggle PDF Pane", "default": "Ctrl+Shift+P", "obj": self.act_toggle_pdf},
            {"id": "tex.eq_preview", "category": "TeX", "label": "Preview Equation / \\ce{...}", "default": "Ctrl+Shift+Q", "obj": self.act_eq_prev},
            {"id": "tex.fold", "category": "TeX", "label": "Fold / Unfold Block", "default": "Ctrl+Alt+F", "obj": act_fold},
        ]

    def _get_binding_seq(self, act_id: str) -> str:
        if act_id in self._custom_keybindings:
            return self._custom_keybindings[act_id]
        entry = next((e for e in self._keybinding_registry if e["id"] == act_id), None)
        return entry["default"] if entry else ""

    def _apply_all_keybindings(self, mode: str | None = None) -> None:
        from keybindings import check_keybinding_conflict
        cur_mode = mode or self.editor.mode
        for entry in self._keybinding_registry:
            act_id = entry["id"]
            seq = self._get_binding_seq(act_id)
            obj = entry["obj"]
            # If user has not explicitly customized this key, suppress conflicting standard shortcuts in Emacs/Vim
            if act_id not in self._custom_keybindings and cur_mode in ("emacs", "vim"):
                _, reason = check_keybinding_conflict(seq, mode=cur_mode)
                if reason:
                    seq = ""
            ks = QKeySequence(seq) if seq else QKeySequence()
            if isinstance(obj, QShortcut):
                obj.setKey(ks)
            else:
                obj.setShortcut(ks)

    def set_custom_keybinding(self, act_id: str, seq: str) -> None:
        self._custom_keybindings[act_id] = seq
        self._apply_all_keybindings()
        self.save_preferences()

    def reset_custom_keybinding(self, act_id: str) -> None:
        self._custom_keybindings.pop(act_id, None)
        self._apply_all_keybindings()
        self.save_preferences()

    def reset_all_keybindings(self) -> None:
        self._custom_keybindings.clear()
        self._apply_all_keybindings()
        self.save_preferences()

    def open_keybindings_dialog(self) -> None:
        from keybindings import KeybindingsDialog
        KeybindingsDialog(self).exec()

    def open_doctor_dialog(self) -> None:
        from doctor import check_environment
        checks = check_environment()
        lines = [f"{'OK' if ok else 'MISSING'}  {name}: {detail}" for name, ok, detail in checks]
        QMessageBox.information(self, "Environment Doctor", "\n".join(lines))

    def _find_readme_path(self) -> Path | None:
        for cand in (
            Path(__file__).resolve().parent / "README.md",
            Path(sys.prefix) / "share" / "agemacs" / "README.md",
            Path.home() / ".local" / "share" / "agemacs" / "README.md",
        ):
            if cand.is_file():
                return cand
        return None

    def open_user_guide_dialog(self) -> None:
        from PyQt6.QtWidgets import QTextBrowser
        readme = self._find_readme_path()
        if not readme:
            QMessageBox.information(self, "User Guide", "README.md was not found in this installation.")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("AgyEditor (agemacs) — User Guide & Workflows")
        dlg.resize(820, 620)
        lay = QVBoxLayout(dlg)
        browser = QTextBrowser(dlg)
        browser.setOpenExternalLinks(True)
        browser.setMarkdown(readme.read_text(encoding="utf-8", errors="replace"))
        lay.addWidget(browser)
        row = QHBoxLayout()
        btn_tab = QPushButton("Open README.md in Editor Tab", dlg)
        btn_tab.clicked.connect(lambda: (self.open_file(str(readme)), dlg.accept()))
        btn_close = QPushButton("Close", dlg)
        btn_close.clicked.connect(dlg.accept)
        row.addWidget(btn_tab)
        row.addStretch(1)
        row.addWidget(btn_close)
        lay.addLayout(row)
        dlg.exec()

    def open_about_dialog(self) -> None:
        QMessageBox.about(
            self,
            "About AgyEditor (agemacs)",
            "<b>AgyEditor (agemacs)</b><br>"
            "Scientific LaTeX, Markdown & Quantum Chemistry Companion Editor.<br><br>"
            "Supports Standard, Emacs, and Vim keybinding modes.",
        )

    def set_spellcheck_language(self, lang: str) -> None:
        from highlighter import SPELL_CHECKER
        SPELL_CHECKER.set_language(lang)
        for code, act in getattr(self, "_spell_lang_actions", {}).items():
            act.setChecked(code == lang)
        for pane in self._all_editor_panes():
            for ed in pane.editors():
                hl = getattr(ed, "highlighter", None)
                if hl is not None:
                    hl.rehighlight()
        self.statusBar().showMessage(f"Spellcheck language: {lang.upper()}", 2000)

    def toggle_live_spellcheck(self, checked: bool) -> None:
        for pane in self._all_editor_panes():
            for ed in pane.editors():
                hl = getattr(ed, "highlighter", None)
                if hl is not None:
                    hl.spellcheck_enabled = checked
                    hl.rehighlight()
        self.statusBar().showMessage(f"Live spellcheck {'enabled' if checked else 'disabled'}", 2000)

    def toggle_spell_hover(self, checked: bool) -> None:
        self._spell_hover_enabled = checked
        for pane in self._all_editor_panes():
            for ed in pane.editors():
                ed._spell_hover_enabled = checked
                if not checked and hasattr(ed, "_spell_hover_timer"):
                    ed._spell_hover_timer.stop()
        self.statusBar().showMessage(f"Spellcheck hover suggestions {'enabled' if checked else 'disabled'}", 2000)

    def toggle_tex_log_panel(self, checked: bool, remember: bool = True) -> None:
        self.tex_log_list.setVisible(checked)
        self.act_tex_log.setChecked(checked)
        self._show_compile_log = bool(checked)
        if remember:
            self._save_pref("show_compile_log", bool(checked))

    def _save_pref(self, key: str, value) -> None:
        """Persist one setting to settings.json without touching the others."""
        p = self._prefs_path()
        try:
            data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        except (OSError, json.JSONDecodeError):
            data = {}
        data[key] = value
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _sync_toolbar_context(self) -> None:
        """Adapt the TeX menu's run/compile items to the current file type."""
        comp_act = getattr(self, "act_tex_compile", None)
        if comp_act is None:
            return
        ext = self.current_file.suffix.lower() if self.current_file else ""
        qm_code = detect_qm_input_code(self.editor.toPlainText(), self.current_file) if hasattr(self, "editor") else None
        if qm_code:
            comp_act.setText(f"&Run {QM_CODE_DISPLAY.get(qm_code, qm_code.upper())} Job")
            other_enabled = False
        elif self._is_qm_output_buffer():
            comp_act.setText("Toggle &QM Smart Analyzer")
            other_enabled = False
        elif ext == ".py":
            comp_act.setText("&Run Script")
            other_enabled = False
        elif ext in (".md", ".markdown", ".html", ".htm", ".csv", ".tsv", ".json", ".xyz"):
            comp_act.setText("&Preview")
            other_enabled = False
        else:
            comp_act.setText("&Compile && View PDF")
            other_enabled = True
        for act in (getattr(self, "act_toggle_pdf", None), getattr(self, "act_eq_prev", None)):
            if act is not None:
                act.setEnabled(other_enabled)
    def _setup_statusbar(self) -> None:
        sb = self.statusBar()
        self.pos_label = QLabel("Ln 1, Col 1")
        self.visual_button = QPushButton("View: Code")
        self.visual_button.setFlat(True)
        self.visual_button.setToolTip("Click to toggle between Code and Visual view")
        self.visual_button.clicked.connect(lambda: self.toggle_visual_mode(self.visual_button.text() == "View: Code"))

        self.theme_button = QPushButton("Theme: Light")
        self.theme_button.setFlat(True)
        self.theme_button.setToolTip("Click to cycle Light / Dark / High-Contrast Dark")
        self.theme_button.clicked.connect(self.cycle_theme)

        self.mode_button = QPushButton("Mode: Standard")
        self.mode_button.setFlat(True)
        self.mode_button.setToolTip("Click to cycle Standard / Emacs / Vim keybindings")
        self.mode_button.clicked.connect(self.toggle_mode)

        self.collab_button = QPushButton("Collab: Off")
        self.collab_button.setFlat(True)
        self.collab_button.setToolTip("Click for Collab connection info or Quick Connect")
        self.collab_button.clicked.connect(self.show_collab_info_dialog)
        from collab_project import PresenceBar
        self.presence_bar = PresenceBar(self)
        self.presence_bar.user_clicked.connect(self._jump_to_collaborator)
        sb.addPermanentWidget(self.presence_bar)

        sb.addPermanentWidget(self.collab_button)
        sb.addPermanentWidget(self.pos_label)
        sb.addPermanentWidget(self.visual_button)
        sb.addPermanentWidget(self.theme_button)
        sb.addPermanentWidget(self.mode_button)

    def _connect_editor_signals(self, ed: CodeEditor) -> None:
        ed.cursorPositionChanged.connect(self._update_cursor_status)
        ed.cursorPositionChanged.connect(self._on_cursor_moved_for_sync)
        ed.cursorPositionChanged.connect(self._schedule_collab_cursor)
        ed.modificationChanged.connect(self._update_title)
        ed.mode_changed.connect(self._on_mode_changed)
        ed.status_message.connect(self.statusBar().showMessage)
        ed.save_requested.connect(self.save_file)
        ed.save_as_requested.connect(self.save_file_as_minibuffer)
        ed.open_requested.connect(self.open_file_minibuffer)
        ed.find_requested.connect(lambda: self.find_bar.open_and_focus(replace=False))
        ed.find_prev_requested.connect(lambda: self.find_bar.open_and_focus(replace=False, backward=True))
        ed.replace_requested.connect(lambda: self.find_bar.open_and_focus(replace=True))
        ed.goto_line_requested.connect(self.goto_line_dialog)
        ed.split_h_requested.connect(lambda: self.split_pane(Qt.Orientation.Vertical))
        ed.split_v_requested.connect(lambda: self.split_pane(Qt.Orientation.Horizontal))
        ed.next_pane_requested.connect(self.focus_next_pane)
        ed.close_other_panes_requested.connect(self.close_other_panes)
        ed.close_current_pane_requested.connect(self.close_current_pane)
        ed.synctex_forward_requested.connect(self.tex_synctex_jump)
        ed.preview_selection_requested.connect(self.tex_preview_equation)
        ed.textChanged.connect(self._update_markdown_preview)
        ed.document().contentsChange.connect(self._on_local_contents_change)

    def _connect_signals(self) -> None:
        self._connect_editor_signals(self.editor)

    def goto_line_dialog(self) -> None:
        line, ok = QInputDialog.getInt(self, "Go to Line", "Line number:", 1, 1, max(1, self.editor.blockCount()))
        if ok:
            self.editor.goto_line(line)

    def _focus_pane_and(self, pane: EditorPane, fn) -> None:
        ed = pane.current_editor()
        if ed is not None:
            self.editor = ed
            self.find_bar.editor = ed
            ed.setFocus()
        fn()

    def _connect_pane_signals(self, pane: EditorPane) -> None:
        pane.tab_bar.currentChanged.connect(lambda _idx, p=pane: self._on_pane_tab_changed(p))
        pane.tab_bar.tabCloseRequested.connect(lambda idx, p=pane: self._on_pane_tab_close_requested(p, idx))
        pane.split_h_clicked.connect(lambda p=pane: self._focus_pane_and(p, lambda: self.split_pane(Qt.Orientation.Horizontal)))
        pane.split_v_clicked.connect(lambda p=pane: self._focus_pane_and(p, lambda: self.split_pane(Qt.Orientation.Vertical)))
        pane.close_pane_clicked.connect(lambda p=pane: self._focus_pane_and(p, self.close_current_pane))

    def _pane_for_editor(self, widget: QWidget | None) -> EditorPane | None:
        w = widget
        while w is not None:
            if isinstance(w, EditorPane):
                return w
            w = w.parentWidget()
        return None

    def _active_pane(self) -> EditorPane:
        return self._pane_for_editor(self.editor) or self._pane_for_editor(self.focusWidget()) or self.findChildren(EditorPane)[0]

    def _all_editor_panes(self) -> list[EditorPane]:
        seen: list[EditorPane] = []
        for ed in self.panes:
            p = self._pane_for_editor(ed)
            if p is not None and p not in seen:
                seen.append(p)
        if hasattr(self, "editor_splitter"):
            for p in self.editor_splitter.findChildren(EditorPane):
                if p not in seen:
                    seen.append(p)
        return seen

    def _sync_panes_list(self) -> None:
        new_panes: list[CodeEditor] = []
        for p in self._all_editor_panes():
            ce = p.current_editor()
            if ce is not None:
                new_panes.append(ce)
        if new_panes:
            self.panes = new_panes
        active = self._active_pane()
        for p in self._all_editor_panes():
            p.update_header(is_active=(p is active))

    def _sync_preview_for_current_file(self) -> None:
        """Keep the PDF, Markdown, and QM Navigator panes synchronized with the active file."""
        self._refresh_qm_navigator(auto_toggle=True)
        if hasattr(self, "md_preview") and not self.md_preview.isHidden():
            self._render_preview()
        if not hasattr(self, "pdf_preview") or self.pdf_preview.isHidden():
            return
        fp = self.current_file
        pdf_path: Path | None = None
        if fp is not None:
            if fp.suffix.lower() == ".pdf":
                pdf_path = fp
            elif fp.suffix.lower() == ".tex":
                root = self._resolve_tex_root() or fp
                pdf_path = root.with_suffix(".pdf")
            else:
                cand = fp.with_suffix(".pdf")
                if cand.exists():
                    pdf_path = cand
        if pdf_path is not None and pdf_path.exists():
            if getattr(self, "_current_pdf_path", None) != pdf_path:
                self._show_pdf_in_pane(pdf_path, consolidate=False)

    def _open_xyz_text_in_agymolden(self, xyz_text: str) -> None:
        tmp = Path(tempfile.gettempdir()) / "agemacs_step.xyz"
        tmp.write_text(xyz_text, encoding="utf-8")
        if self._launch_or_send_agymolden(tmp):
            self.statusBar().showMessage("Opened step geometry in AgyMolden", 2500)

    def _ensure_qm_nav_width(self) -> None:
        if not hasattr(self, "splitter") or not hasattr(self, "qm_nav"):
            return
        sizes = self.splitter.sizes()
        nav_idx = self.splitter.indexOf(self.qm_nav)
        ed_idx = self.splitter.indexOf(self.editor_splitter)
        if nav_idx < 0 or ed_idx < 0 or nav_idx >= len(sizes) or ed_idx >= len(sizes):
            return
        if sizes[nav_idx] < 120:
            want = min(240, max(0, sizes[ed_idx] - 200))
            if want > 0:
                sizes[nav_idx] = want
                sizes[ed_idx] -= want
                self.splitter.setSizes(sizes)

    def _is_qm_output_buffer(self) -> bool:
        if not hasattr(self, "editor") or self.editor is None:
            return False
        fp = self.current_file
        ext = fp.suffix.lower() if fp else ""
        text = self.editor.toPlainText()
        if ext in (".out", ".log"):
            return True
        return bool(detect_qm_program(text, ext) and not detect_qm_input_code(text, fp))

    def toggle_qm_navigator(self, checked: bool) -> None:
        self._qm_nav_user_hidden = not checked
        self._qm_nav_user_pinned = bool(checked)
        if checked and hasattr(self, "outline_list") and not self.outline_list.isHidden():
            self.outline_list.hide()
        self.qm_nav.setVisible(checked)
        if hasattr(self, "act_qm_nav"):
            self.act_qm_nav.setChecked(checked)
        if checked:
            self._ensure_qm_nav_width()
            self._refresh_qm_navigator(auto_toggle=False)

    def _refresh_qm_navigator(self, auto_toggle: bool = False) -> None:
        if not hasattr(self, "qm_nav"):
            return
        fp = self.current_file
        ext = fp.suffix.lower() if fp else ""
        text = self.editor.toPlainText()
        is_qm_ext = ext in (".out", ".log", ".lowdin")
        prog = detect_qm_program(text, ext) if (is_qm_ext or ext == "") else None
        is_qm_output = bool(prog and (is_qm_ext or len(text) > 120))
        if auto_toggle:
            if is_qm_output and not self._qm_nav_user_hidden:
                if hasattr(self, "outline_list") and not self.outline_list.isHidden():
                    self.outline_list.hide()
                self.qm_nav.setVisible(True)
                if hasattr(self, "act_qm_nav"):
                    self.act_qm_nav.setChecked(True)
                self._ensure_qm_nav_width()
            elif not is_qm_output and not self.qm_nav.isHidden() and not self._qm_nav_user_pinned:
                self.qm_nav.setVisible(False)
                if hasattr(self, "act_qm_nav"):
                    self.act_qm_nav.setChecked(False)
        if not self.qm_nav.isHidden():
            self.qm_nav.load_text(text, fp)

    def _on_app_focus_changed(self, _old, new) -> None:
        if isinstance(new, CodeEditor):
            changed = new is not self.editor
            self.editor = new
            if hasattr(self, "find_bar"):
                self.find_bar.editor = new
            self._sync_panes_list()
            if hasattr(self, "pos_label"):
                self._update_cursor_status()
            self._update_title()
            if changed:
                self._sync_preview_for_current_file()

    def _on_pane_tab_changed(self, pane: EditorPane) -> None:
        ed = pane.current_editor()
        if ed is None:
            return
        self.editor = ed
        if hasattr(self, "find_bar"):
            self.find_bar.editor = ed
        self._sync_panes_list()
        if hasattr(self, "pos_label"):
            self._update_cursor_status()
        self._update_title()
        self._sync_preview_for_current_file()
        ed.setFocus()

    def _on_pane_tab_close_requested(self, pane: EditorPane, idx: int) -> None:
        if not (0 <= idx < pane.stack.count()):
            return
        ed = pane.stack.widget(idx)
        if ed.document().isModified():
            fp = getattr(ed, "_file_path", None)
            name = fp.name if fp else "Untitled"
            ans = QMessageBox.question(
                self,
                "Unsaved Changes",
                f"Save changes to {name} before closing?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            )
            if ans == QMessageBox.StandardButton.Cancel:
                return
            if ans == QMessageBox.StandardButton.Save:
                self.editor = ed
                if not self.save_file():
                    return
        if pane.stack.count() > 1:
            removed = pane.remove_editor_at(idx)
            if removed is not None:
                removed.setParent(None)
                removed.deleteLater()
            cur = pane.current_editor()
            if cur is not None:
                self.editor = cur
                self.find_bar.editor = cur
                cur.setFocus()
        else:
            ed.clear()
            ed._file_path = None
            ed.document().setModified(False)
        self._sync_panes_list()
        self._update_title()

    def _consolidate_vertical_panes_to_tabs(self) -> None:
        """Move editors from other side-by-side (vertical split) EditorPanes into tabs of the active pane."""
        all_panes = self._all_editor_panes()
        if len(all_panes) <= 1:
            return
        active_pane = self._active_pane()
        orig_ed = active_pane.current_editor()
        for other_pane in list(all_panes):
            if other_pane is active_pane:
                continue
            parent_sp = other_pane.parentWidget()
            # Consolidate side-by-side (Horizontal splitter) panes into tabs of the source pane
            if isinstance(parent_sp, QSplitter) and parent_sp.orientation() == Qt.Orientation.Horizontal:
                for ed in list(other_pane.editors()):
                    idx = other_pane.stack.indexOf(ed)
                    if idx >= 0:
                        other_pane.remove_editor_at(idx)
                    fp = getattr(ed, "_file_path", None)
                    has_content = fp is not None or ed.document().isModified() or ed.document().characterCount() > 1
                    if has_content:
                        active_pane.add_editor(ed, fp.name if fp else "Untitled")
                    else:
                        ed.setParent(None)
                        ed.deleteLater()
                other_pane.setParent(None)
                other_pane.deleteLater()
        if orig_ed is not None:
            orig_idx = active_pane.stack.indexOf(orig_ed)
            if orig_idx >= 0:
                active_pane.tab_bar.setCurrentIndex(orig_idx)
                active_pane.stack.setCurrentIndex(orig_idx)
                self.editor = orig_ed
                self.find_bar.editor = orig_ed
        self._sync_panes_list()
        self._update_title()

    def _set_preview_half_window(self, preview_widget: QWidget) -> None:
        """Size self.splitter so the source pane and visual preview pane each occupy half of the window."""
        if not hasattr(self, "splitter"):
            return
        total = self.splitter.width() or self.width() or 800
        tree_w = self.file_tree.width() or 200 if not self.file_tree.isHidden() else 0
        out_w = self.outline_list.width() or 200 if not self.outline_list.isHidden() else 0
        nav_w = self.qm_nav.width() or 230 if hasattr(self, "qm_nav") and not self.qm_nav.isHidden() else 0
        out_w += nav_w
        min_half = max(
            self.editor_splitter.minimumWidth(),
            self.editor_splitter.minimumSizeHint().width(),
            preview_widget.minimumWidth(),
            preview_widget.minimumSizeHint().width(),
        )
        max_side = max(0, total - 2 * min_half)
        if tree_w + out_w > max_side:
            scale = max_side / (tree_w + out_w)
            tree_w = int(tree_w * scale)
            out_w = max_side - tree_w
        rem = max(100, total - tree_w - out_w)
        half = rem // 2
        sizes: list[int] = []
        for i in range(self.splitter.count()):
            w = self.splitter.widget(i)
            if w is self.file_tree:
                sizes.append(tree_w)
            elif w is self.outline_list:
                sizes.append(out_w - nav_w if not self.outline_list.isHidden() else 0)
            elif hasattr(self, "qm_nav") and w is self.qm_nav:
                sizes.append(nav_w if not self.qm_nav.isHidden() else 0)
            elif w is self.editor_splitter:
                sizes.append(half)
            elif w is preview_widget and not preview_widget.isHidden():
                sizes.append(rem - half)
            else:
                sizes.append(0)
        self.splitter.setSizes(sizes)

    def split_pane(self, orientation: Qt.Orientation) -> None:
        cur_ed = self.editor if self.editor in self.panes else (self.focusWidget() if self.focusWidget() in self.panes else self.panes[0])
        cur_pane = self._pane_for_editor(cur_ed) or self._active_pane()
        parent_splitter = cur_pane.parentWidget()
        saved_main_sizes = self.splitter.sizes() if hasattr(self, "splitter") else None
        new_ed = CodeEditor()
        new_ed._file_path = None
        new_ed.set_mode(cur_ed.mode)
        new_ed.set_theme(self._theme)
        new_ed.set_editor_font(cur_ed.font())
        new_ed.highlighter = AgyHighlighter(new_ed.document(), theme_name=self._theme)
        self._connect_editor_signals(new_ed)

        new_pane = EditorPane()
        new_pane.add_editor(new_ed, "Untitled")
        self._connect_pane_signals(new_pane)
        self.panes.append(new_ed)

        if isinstance(parent_splitter, QSplitter):
            if parent_splitter.count() == 1:
                parent_splitter.setOrientation(orientation)
                parent_splitter.addWidget(new_pane)
                new_pane.show()
                parent_splitter.setSizes([1000, 1000])
            elif parent_splitter.orientation() == orientation:
                parent_splitter.insertWidget(parent_splitter.indexOf(cur_pane) + 1, new_pane)
                new_pane.show()
                parent_splitter.setSizes([1000] * parent_splitter.count())
            else:
                saved_parent_sizes = parent_splitter.sizes()
                idx = parent_splitter.indexOf(cur_pane)
                sub = QSplitter(orientation)
                parent_splitter.insertWidget(idx, sub)
                sub.addWidget(cur_pane)
                sub.addWidget(new_pane)
                sub.show()
                cur_pane.show()
                new_pane.show()
                sub.setSizes([1000, 1000])
                if len(saved_parent_sizes) == parent_splitter.count():
                    parent_splitter.setSizes(saved_parent_sizes)
        else:
            self.editor_splitter.addWidget(new_pane)
            new_pane.show()

        if not self.pdf_preview.isHidden():
            self._set_preview_half_window(self.pdf_preview)
        elif not self.md_preview.isHidden():
            self._set_preview_half_window(self.md_preview)
        elif saved_main_sizes:
            self.splitter.setSizes(saved_main_sizes)

        self.editor = new_ed
        self.find_bar.editor = new_ed
        new_ed.setFocus()
        self._sync_panes_list()

    def focus_next_pane(self) -> None:
        targets: list[QWidget] = list(self.panes)
        for term in self.findChildren(TerminalPane):
            if term.isVisible():
                targets.append(term.console)
        if self.md_preview.isVisible():
            targets.append(self.md_preview)
        if self.pdf_preview.isVisible():
            targets.append(self.pdf_preview)
        if len(targets) <= 1:
            return
        focused = self.focusWidget()
        if focused is self.pdf_preview.viewport():
            focused = self.pdf_preview
        idx = targets.index(focused) if focused in targets else 0
        nxt = targets[(idx + 1) % len(targets)]
        nxt.setFocus()
        if isinstance(nxt, CodeEditor):
            self.editor = nxt
            self.find_bar.editor = nxt

    def resize_active_pane(self, delta: int, orientation: Qt.Orientation = Qt.Orientation.Horizontal) -> None:
        w = self.focusWidget()
        if w is self.pdf_preview.viewport():
            w = self.pdf_preview
        while w:
            p = w.parentWidget()
            if isinstance(p, QSplitter) and p.orientation() == orientation and p.count() >= 2:
                sp = p
                break
            w = p
        else:
            return
        idx = sp.indexOf(w)
        sizes = sp.sizes()
        visible_others = [i for i in range(sp.count()) if i != idx and sp.widget(i).isVisible() and sizes[i] > 0]
        if not visible_others:
            return
        other = min(visible_others, key=lambda i: abs(i - idx))
        new_cur = max(120, sizes[idx] + delta)
        diff = new_cur - sizes[idx]
        if sizes[other] - diff >= 120:
            sizes[idx] = new_cur
            sizes[other] -= diff
            sp.setSizes(sizes)
            self._on_splitter_resized()

    def equalize_panes(self) -> None:
        for sp in self.findChildren(QSplitter) + [self.splitter]:
            vis = [i for i in range(sp.count()) if sp.widget(i).isVisible()]
            if len(vis) >= 2:
                sizes = [1000 if sp.widget(i).isVisible() else 0 for i in range(sp.count())]
                sp.setSizes(sizes)
        self._on_splitter_resized()

    def focus_pane_direction(self, d: str) -> None:
        orient = Qt.Orientation.Horizontal if d in ("h", "l") else Qt.Orientation.Vertical
        step = -1 if d in ("h", "k") else 1
        w = self.focusWidget() or self.editor
        if w is self.pdf_preview.viewport():
            w = self.pdf_preview
        while w:
            p = w.parentWidget()
            if isinstance(p, QSplitter) and p.orientation() == orient:
                vis = [i for i in range(p.count()) if not p.widget(i).isHidden()]
                idx = p.indexOf(w)
                if idx in vis:
                    pos = vis.index(idx) + step
                    if 0 <= pos < len(vis):
                        nxt = p.widget(vis[pos])
                        while isinstance(nxt, QSplitter):
                            c_vis = [j for j in range(nxt.count()) if not nxt.widget(j).isHidden()]
                            if not c_vis:
                                return
                            # Pick topmost/leftmost (index 0) when entering a perpendicular split;
                            # pick nearest edge when entering a parallel split.
                            pick = c_vis[-1] if (nxt.orientation() == orient and step < 0) else c_vis[0]
                            nxt = nxt.widget(pick)
                        if isinstance(nxt, EditorPane):
                            ed = nxt.current_editor()
                            ed.setFocus()
                            self.editor = ed
                            self.find_bar.editor = ed
                            self._sync_panes_list()
                            self._update_title()
                        elif isinstance(nxt, TerminalPane):
                            nxt.console.setFocus()
                        else:
                            nxt.setFocus()
                            if isinstance(nxt, CodeEditor):
                                self.editor = nxt
                                self.find_bar.editor = nxt
                        return
            w = p

    def exchange_panes(self) -> None:
        w = self.focusWidget()
        while w and not isinstance(w.parentWidget(), QSplitter):
            w = w.parentWidget()
        if not w or not isinstance(w.parentWidget(), QSplitter):
            return
        sp = w.parentWidget()
        vis = [i for i in range(sp.count()) if sp.widget(i).isVisible()]
        idx = sp.indexOf(w)
        if idx in vis and len(vis) >= 2:
            nxt_idx = vis[(vis.index(idx) + 1) % len(vis)]
            other = sp.widget(nxt_idx)
            sp.insertWidget(nxt_idx, w)
            sp.insertWidget(idx, other)
            w.setFocus()

    def move_pane_edge(self, d: str) -> None:
        w = self.focusWidget()
        if not w:
            return
        orient = Qt.Orientation.Horizontal if d in ("H", "L") else Qt.Orientation.Vertical
        self.splitter.setOrientation(orient)
        if d in ("H", "K"):
            self.splitter.insertWidget(0, w if w in self.panes else self.editor)
        else:
            self.splitter.addWidget(w if w in self.panes else self.editor)
        self._on_splitter_resized()

    def close_other_panes(self) -> None:
        for term in list(self.findChildren(TerminalPane)):
            term._close_self()
        if not self.pdf_preview.isHidden():
            self.pdf_preview.hide()
        if not self.md_preview.isHidden():
            self.toggle_markdown_preview(False)
        if len(self.panes) <= 1:
            return
        keep_ed = self.editor if self.editor in self.panes else (self.focusWidget() if self.focusWidget() in self.panes else self.panes[0])
        keep_pane = self._pane_for_editor(keep_ed)
        for pane in list(self._all_editor_panes()):
            if pane is not keep_pane:
                pane.setParent(None)
                pane.deleteLater()
        self.panes = [keep_ed]
        self.editor = keep_ed
        self.find_bar.editor = keep_ed
        keep_ed.setFocus()
        self._sync_panes_list()
        self._update_title()

    def close_current_pane(self) -> None:
        fw = self.focusWidget()
        if fw in (self.pdf_preview, self.pdf_preview.viewport()):
            self.pdf_preview.hide()
            self.editor.setFocus()
            return
        if fw is self.md_preview:
            self.toggle_markdown_preview(False)
            self.editor.setFocus()
            return
        for term in list(self.findChildren(TerminalPane)):
            if fw is term or fw is term.console:
                term._close_self()
                self.editor.setFocus()
                return
        if len(self.panes) <= 1:
            terms = [t for t in self.findChildren(TerminalPane) if not t.isHidden()]
            if terms:
                terms[-1]._close_self()
                self.editor.setFocus()
                return
            if not self.pdf_preview.isHidden():
                self.pdf_preview.hide()
                self.editor.setFocus()
                return
            if not self.md_preview.isHidden():
                self.toggle_markdown_preview(False)
                self.editor.setFocus()
                return
            return
        cur_ed = self.editor if self.editor in self.panes else (fw if fw in self.panes else self.panes[-1])
        cur_pane = self._pane_for_editor(cur_ed)
        self.panes.remove(cur_ed)
        if cur_pane is not None:
            cur_pane.setParent(None)
            cur_pane.deleteLater()
        self.editor = self.panes[0]
        self.find_bar.editor = self.editor
        self.editor.setFocus()
        self._sync_panes_list()
        self._update_title()

    def set_mode(self, mode: str) -> None:
        self.editor.set_mode(mode)

    def toggle_mode(self) -> str:
        return self.editor.toggle_mode()

    def _on_mode_changed(self, mode: str) -> None:
        for pane in self._all_editor_panes() if hasattr(self, "editor_splitter") else []:
            for ed in pane.editors():
                if ed is not self.editor and ed.mode != mode:
                    ed._mode = mode
                    ed._mark_pos = None
                    ed._prefix_state = ""
                    ed._vim_state = "NORMAL"
                    ed._vim_pending = ""
                    ed._vim_cmd = ""
                    ed._update_cursor_style()
        self.mode_button.setText(f"Mode: {mode.capitalize()}")
        self.emacs_hint_bar.hide()
        if hasattr(self, "_mode_actions"):
            for mk, act_m in self._mode_actions.items():
                act_m.setChecked(mk == mode)
        if hasattr(self, "emacs_modeline"):
            self.emacs_modeline.setVisible(mode != "standard")
        if hasattr(self, "_keybinding_registry"):
            self._apply_all_keybindings(mode=mode)

    def toggle_visual_mode(self, visual: bool) -> None:
        if not visual and self.md_preview.isVisible() and self.md_preview.document().isModified():
            ext = self.current_file.suffix.lower() if self.current_file else ".md"
            new_text = self.md_preview.toMarkdown() if ext == ".md" else self.md_preview.toPlainText()
            self.editor.setPlainText(new_text)
        self.visual_button.setText("View: Visual" if visual else "View: Code")
        self.act_visual_mode.setChecked(visual)
        for p in self.panes:
            p.setVisible(not visual)
        self.editor_splitter.setVisible(not visual)
        self.md_preview.setVisible(visual)
        if visual:
            self._apply_markdown_theme()
            self._render_preview()
            self.md_preview.document().setModified(False)
            self.md_preview.setFocus()

    def adjust_font_size(self, delta: int) -> None:
        for p in self.panes:
            p.adjust_font_size(delta)

    def choose_font(self) -> None:
        font, ok = QFontDialog.getFont(self.editor.font(), self, "Select Editor Font")
        if ok:
            for p in self.panes:
                p.set_editor_font(font)

    def cycle_theme(self) -> None:
        if self.focusWidget() is self.md_preview:
            self.toggle_markdown_theme()
            return
        next_theme = "light" if self._theme != "light" else "dark"
        self.set_theme(next_theme)

    def _build_theme_palette(self, theme_name: str, theme: dict) -> QPalette:
        """Build an explicit QPalette so OS dark/light themes never override button or text contrast."""
        pal = QPalette()
        if theme_name == "light":
            c_win = QColor("#f6f8fa")
            c_base = QColor("#ffffff")
            c_fg = QColor("#1f2328")
            c_btn = QColor("#f6f8fa")
            c_hi = QColor("#cfe3ff")
            c_dis_fg = QColor("#6e7781")
            c_dis_btn = QColor("#eef1f4")
            c_tip_bg = QColor("#ffffff")
            c_bright = QColor("#0969da")
        elif theme_name == "high_contrast":
            c_win = QColor("#000000")
            c_base = QColor("#000000")
            c_fg = QColor("#ffffff")
            c_btn = QColor("#111111")
            c_hi = QColor("#005f87")
            c_dis_fg = QColor("#9e9e9e")
            c_dis_btn = QColor("#0a0a0a")
            c_tip_bg = QColor("#000000")
            c_bright = QColor("#00e5ff")
        else:
            c_win = QColor(theme["gutter_bg"])
            c_base = QColor(theme["bg"])
            c_fg = QColor(theme["fg"])
            c_btn = QColor(theme["line_hl"])
            c_hi = QColor(theme["sel_bg"])
            c_dis_fg = QColor(theme["gutter_fg"])
            c_dis_btn = QColor(theme["gutter_bg"])
            c_tip_bg = QColor(theme["bg"])
            c_bright = QColor(theme["gutter_active"])

        for grp in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
            pal.setColor(grp, QPalette.ColorRole.Window, c_win)
            pal.setColor(grp, QPalette.ColorRole.WindowText, c_fg)
            pal.setColor(grp, QPalette.ColorRole.Base, c_base)
            pal.setColor(grp, QPalette.ColorRole.AlternateBase, c_btn)
            pal.setColor(grp, QPalette.ColorRole.Text, c_fg)
            pal.setColor(grp, QPalette.ColorRole.Button, c_btn)
            pal.setColor(grp, QPalette.ColorRole.ButtonText, c_fg)
            pal.setColor(grp, QPalette.ColorRole.BrightText, c_bright)
            pal.setColor(grp, QPalette.ColorRole.Highlight, c_hi)
            pal.setColor(grp, QPalette.ColorRole.HighlightedText, c_fg)
            pal.setColor(grp, QPalette.ColorRole.ToolTipBase, c_tip_bg)
            pal.setColor(grp, QPalette.ColorRole.ToolTipText, c_fg)
            pal.setColor(grp, QPalette.ColorRole.PlaceholderText, c_dis_fg)

        pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Window, c_win)
        pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, c_dis_fg)
        pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Base, c_base)
        pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, c_dis_fg)
        pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, c_dis_btn)
        pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, c_dis_fg)
        return pal

    def set_theme(self, theme_name: str) -> None:
        if theme_name not in THEMES:
            theme_name = "dark"
        self._theme = theme_name
        self.editor.set_theme(theme_name)
        if hasattr(self.editor, "highlighter"):
            self.editor.highlighter.set_theme(theme_name)
        for p in self.panes:
            p.set_theme(theme_name)
            if hasattr(p, "highlighter"):
                p.highlighter.set_theme(theme_name)
        for pane in self._all_editor_panes() if hasattr(self, "panes") else []:
            for i in range(pane.stack.count()):
                ed = pane.stack.widget(i)
                if hasattr(ed, "set_theme"):
                    ed.set_theme(theme_name)
                if hasattr(ed, "highlighter"):
                    ed.highlighter.set_theme(theme_name)
        labels = {
            "light": "Light",
            "dark": "Dark",
            "high_contrast": "High-Contrast",
            "dracula": "Dracula",
            "nord": "Nord",
            "solarized_dark": "Solarized Dark",
            "gruvbox_dark": "Gruvbox Dark",
        }
        self.theme_button.setText(f"Theme: {labels[theme_name]}")

        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        light = theme_name == "light"
        t = THEMES[theme_name]
        pal = self._build_theme_palette(theme_name, t)
        if app is not None:
            if app.style().objectName().lower() != "fusion":
                app.setStyle("Fusion")
            app.setPalette(pal)
        if not hasattr(self, "_orig_icon_theme"):
            self._orig_icon_theme = QIcon.themeName()
        if light and self._orig_icon_theme.lower().endswith("-dark"):
            QIcon.setThemeName(self._orig_icon_theme[:-5])
        elif not light and self._orig_icon_theme:
            QIcon.setThemeName(self._orig_icon_theme)
        self.setPalette(pal)
        self._apply_chrome_theme(light, theme=t)
        if hasattr(self, "pdf_preview") and hasattr(self.pdf_preview, "apply_theme"):
            self.pdf_preview.apply_theme(t, light=light)
        if hasattr(self, "md_preview"):
            self._apply_markdown_theme()
        if hasattr(self, "qm_nav") and hasattr(self.qm_nav, "apply_theme"):
            self.qm_nav.apply_theme(t, light=light)
        if light:
            # GitHub-light-like palette: white surfaces, soft gray chrome, one blue accent.
            light_qss = (
                "QMainWindow, QDialog, QMessageBox, QInputDialog, QWidget { background-color: #ffffff; color: #1f2328; }"
                "QMenuBar, QStatusBar, QToolBar { background-color: #f6f8fa; color: #1f2328; border-color: #d0d7de; }"
                "QStatusBar { border-top: 1px solid #d0d7de; }"
                "QMenuBar { border-bottom: 1px solid #d0d7de; }"
                "QMenuBar::item { background: transparent; color: #1f2328; padding: 4px 8px; }"
                "QMenuBar::item:selected, QMenu::item:selected { background-color: #ddf4ff; color: #0a3069; }"
                "QMenu { background-color: #ffffff; color: #1f2328; border: 1px solid #d0d7de; }"
                "QMenu::item:disabled { color: #8c959f; }"
                "QMenu::separator { height: 1px; background: #d8dee4; margin: 4px 8px; }"
                "QPushButton { background-color: #f6f8fa; color: #1f2328; border: 1px solid #afb8c1; padding: 4px 10px; border-radius: 5px; }"
                "QToolButton { background-color: #f6f8fa; color: #1f2328; border: 1px solid #afb8c1; padding: 2px; border-radius: 4px; min-width: 22px; min-height: 22px; }"
                "QLineEdit QToolButton { background: transparent; border: none; padding: 0px; min-width: 16px; min-height: 16px; }"
                "QPushButton:hover, QToolButton:hover { background-color: #eef1f4; color: #1f2328; border-color: #8c959f; }"
                "QPushButton:pressed, QToolButton:pressed { background-color: #ddf4ff; color: #0a3069; border-color: #0969da; }"
                "QPushButton:checked, QToolButton:checked { background-color: #ddf4ff; color: #0a3069; border-color: #0969da; }"
                "QPushButton:disabled, QToolButton:disabled { background-color: #eef1f4; color: #6e7781; border-color: #d0d7de; }"
                "QPushButton:default { background-color: #0969da; color: #ffffff; border-color: #0969da; }"
                "QPushButton:flat, QStatusBar QPushButton { background-color: transparent; color: #1f2328; border: 1px solid transparent; padding: 2px 8px; border-radius: 4px; }"
                "QPushButton:flat:hover, QStatusBar QPushButton:hover { background-color: #e8ecef; color: #1f2328; border-color: #afb8c1; }"
                "QLabel, QCheckBox, QRadioButton { color: #1f2328; background: transparent; }"
                "QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox { background-color: #ffffff; color: #1f2328; border: 1px solid #d0d7de; selection-background-color: #cfe3ff; selection-color: #1f2328; padding: 2px; border-radius: 4px; }"
                "QLineEdit:focus, QComboBox:focus { border: 1px solid #0969da; }"
                "QComboBox QAbstractItemView { background-color: #ffffff; color: #1f2328; selection-background-color: #ddf4ff; selection-color: #0a3069; }"
                "QTreeView, QListWidget, QAbstractItemView { background-color: #ffffff; color: #1f2328; border: 1px solid #d0d7de; selection-background-color: #ddf4ff; selection-color: #0a3069; }"
                "QTreeView::item:selected, QListWidget::item:selected { background-color: #ddf4ff; color: #0a3069; }"
                "QTreeView::item:hover, QListWidget::item:hover { background-color: #f6f8fa; }"
                "QTabBar::tab { background-color: #f6f8fa; color: #57606a; padding: 4px 10px; border: 1px solid #d0d7de; }"
                "QTabBar::tab:selected { background-color: #ffffff; color: #1f2328; }"
                "QHeaderView::section { background-color: #f6f8fa; color: #1f2328; border: 1px solid #d0d7de; padding: 3px; }"
                "QSplitter::handle { background-color: #d0d7de; }"
                "QSplitter::handle:horizontal { width: 5px; }"
                "QSplitter::handle:vertical { height: 5px; }"
                "QSplitter::handle:hover { background-color: #0969da; }"
                "QScrollBar:vertical, QScrollBar:horizontal { background: #f6f8fa; border: none; width: 12px; height: 12px; }"
                "QScrollBar::handle { background: #c9d1d9; border-radius: 5px; min-height: 24px; min-width: 24px; }"
                "QScrollBar::handle:hover { background: #afb8c1; }"
                "QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }"
                "QToolTip { background-color: #ffffff; color: #1f2328; border: 1px solid #d0d7de; }"
            )
            if app is not None:
                app.setStyleSheet(light_qss)
            self.setStyleSheet(light_qss)
            self.emacs_hint_bar.setStyleSheet(
                "background-color: #f6f8fa; color: #0a3069; border-top: 1px solid #d0d7de; font-size: 11px;"
            )
        elif theme_name == "high_contrast":
            hc_qss = (
                "QMainWindow, QDialog, QMessageBox, QInputDialog, QWidget { background-color: #000000; color: #ffffff; }"
                "QMenuBar, QStatusBar, QToolBar { background-color: #000000; color: #ffffff; }"
                "QMenuBar::item { background: transparent; color: #ffffff; padding: 4px 8px; }"
                "QMenuBar::item:selected, QMenu::item:selected { background-color: #005f87; color: #ffffff; }"
                "QMenu { background-color: #000000; color: #ffffff; border: 1px solid #00e5ff; }"
                "QPushButton { background-color: #111111; color: #ffffff; border: 1px solid #00e5ff; padding: 4px 10px; border-radius: 3px; }"
                "QToolButton { background-color: #111111; color: #ffffff; border: 1px solid #00e5ff; padding: 2px; border-radius: 3px; min-width: 22px; min-height: 22px; }"
                "QLineEdit QToolButton { background: transparent; border: none; padding: 0px; min-width: 16px; min-height: 16px; }"
                "QPushButton:hover, QToolButton:hover { background-color: #005f87; color: #ffffff; }"
                "QPushButton:pressed, QToolButton:pressed { background-color: #0087af; color: #ffffff; }"
                "QPushButton:checked, QToolButton:checked { background-color: #005f87; color: #ffffff; }"
                "QPushButton:disabled, QToolButton:disabled { background-color: #0a0a0a; color: #9e9e9e; border-color: #444444; }"
                "QPushButton:flat, QStatusBar QPushButton { background-color: transparent; color: #ffffff; border: 1px solid transparent; padding: 2px 8px; border-radius: 3px; }"
                "QPushButton:flat:hover, QStatusBar QPushButton:hover { background-color: #005f87; color: #ffffff; border-color: #00e5ff; }"
                "QLabel, QCheckBox, QRadioButton { color: #ffffff; background: transparent; }"
                "QLineEdit, QTextEdit, QPlainTextEdit, QComboBox { background-color: #000000; color: #ffffff; border: 1px solid #00e5ff; selection-background-color: #005f87; selection-color: #ffffff; padding: 2px; }"
                "QTreeView, QListWidget, QAbstractItemView { background-color: #000000; color: #ffffff; border: 1px solid #00e5ff; selection-background-color: #005f87; selection-color: #ffffff; }"
                "QTreeView::item:selected, QListWidget::item:selected { background-color: #005f87; color: #ffffff; }"
                "QTabBar::tab { background-color: #0a0a0a; color: #cccccc; padding: 4px 10px; border: 1px solid #00e5ff; }"
                "QTabBar::tab:selected { background-color: #005f87; color: #ffffff; }"
                "QHeaderView::section { background-color: #000000; color: #ffffff; border: 1px solid #00e5ff; padding: 3px; }"
                "QSplitter::handle { background-color: #00e5ff; }"
                "QSplitter::handle:horizontal { width: 5px; }"
                "QSplitter::handle:vertical { height: 5px; }"
                "QSplitter::handle:hover { background-color: #00e5ff; }"
                "QScrollBar:vertical, QScrollBar:horizontal { background: #0a0a0a; border: none; width: 12px; height: 12px; }"
                "QScrollBar::handle { background: #00e5ff; border-radius: 5px; min-height: 24px; min-width: 24px; }"
                "QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }"
                "QToolTip { background-color: #000000; color: #ffffff; border: 1px solid #00e5ff; }"
            )
            if app is not None:
                app.setStyleSheet(hc_qss)
            self.setStyleSheet(hc_qss)
            self.emacs_hint_bar.setStyleSheet(
                "background-color: #0a0a0a; color: #00e5ff; border-top: 1px solid #00e5ff; font-size: 11px; font-weight: bold;"
            )
        else:  # dark, dracula, nord, solarized_dark, gruvbox_dark
            bg, fg, g_bg, g_fg, l_hl, sel, acc = (
                t["bg"], t["fg"], t["gutter_bg"], t["gutter_fg"], t["line_hl"], t["sel_bg"], t["gutter_active"],
            )
            dark_qss = (
                f"QMainWindow, QDialog, QMessageBox, QInputDialog, QWidget {{ background-color: {g_bg}; color: {fg}; }}"
                f"QMenuBar, QStatusBar, QToolBar {{ background-color: {g_bg}; color: {fg}; border-color: {sel}; }}"
                f"QMenuBar::item {{ background: transparent; color: {fg}; padding: 4px 8px; }}"
                f"QMenuBar::item:selected, QMenu::item:selected {{ background-color: {sel}; color: {fg}; }}"
                f"QMenu {{ background-color: {bg}; color: {fg}; border: 1px solid {sel}; }}"
                f"QMenu::item:disabled {{ color: {g_fg}; }}"
                f"QPushButton {{ background-color: {l_hl}; color: {fg}; border: 1px solid {sel}; padding: 4px 10px; border-radius: 3px; }}"
                f"QToolButton {{ background-color: {l_hl}; color: {fg}; border: 1px solid {sel}; padding: 2px; border-radius: 3px; min-width: 22px; min-height: 22px; }}"
                "QLineEdit QToolButton { background: transparent; border: none; padding: 0px; min-width: 16px; min-height: 16px; }"
                f"QPushButton:hover, QToolButton:hover {{ background-color: {sel}; color: {fg}; }}"
                f"QPushButton:pressed, QToolButton:pressed {{ background-color: {sel}; color: {fg}; border-color: {acc}; }}"
                f"QPushButton:checked, QToolButton:checked {{ background-color: {sel}; color: {fg}; border-color: {acc}; }}"
                f"QPushButton:disabled, QToolButton:disabled {{ background-color: {g_bg}; color: {g_fg}; border-color: {l_hl}; }}"
                f"QPushButton:flat, QStatusBar QPushButton {{ background-color: transparent; color: {fg}; border: 1px solid transparent; padding: 2px 8px; border-radius: 3px; }}"
                f"QPushButton:flat:hover, QStatusBar QPushButton:hover {{ background-color: {l_hl}; color: {fg}; border-color: {sel}; }}"
                f"QLabel, QCheckBox, QRadioButton {{ color: {fg}; background: transparent; }}"
                f"QLineEdit, QTextEdit, QPlainTextEdit, QComboBox {{ background-color: {l_hl}; color: {fg}; border: 1px solid {sel}; selection-background-color: {sel}; selection-color: {fg}; padding: 2px; }}"
                f"QComboBox QAbstractItemView {{ background-color: {bg}; color: {fg}; selection-background-color: {sel}; selection-color: {fg}; }}"
                f"QTreeView, QListWidget, QAbstractItemView {{ background-color: {bg}; color: {fg}; border: 1px solid {l_hl}; selection-background-color: {sel}; selection-color: {fg}; }}"
                f"QTreeView::item:selected, QListWidget::item:selected {{ background-color: {sel}; color: {fg}; }}"
                f"QTreeView::item:hover, QListWidget::item:hover {{ background-color: {l_hl}; color: {fg}; }}"
                f"QTabBar::tab {{ background-color: {g_bg}; color: {g_fg}; padding: 4px 10px; border: 1px solid {l_hl}; }}"
                f"QTabBar::tab:selected {{ background-color: {l_hl}; color: {fg}; }}"
                f"QHeaderView::section {{ background-color: {g_bg}; color: {fg}; border: 1px solid {l_hl}; padding: 3px; }}"
                f"QSplitter::handle {{ background-color: {sel}; }}"
                "QSplitter::handle:horizontal { width: 5px; }"
                "QSplitter::handle:vertical { height: 5px; }"
                f"QSplitter::handle:hover {{ background-color: {acc}; }}"
                f"QSplitter::handle:hover {{ background-color: {acc}; }}"
                f"QScrollBar:vertical, QScrollBar:horizontal {{ background: {g_bg}; border: none; width: 12px; height: 12px; }}"
                f"QScrollBar::handle {{ background: {sel}; border-radius: 5px; min-height: 24px; min-width: 24px; }}"
                f"QScrollBar::handle:hover {{ background: {g_fg}; }}"
                "QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }"
                f"QToolTip {{ background-color: {bg}; color: {fg}; border: 1px solid {sel}; }}"
            )
            if app is not None:
                app.setStyleSheet(dark_qss)
            self.setStyleSheet(dark_qss)
            self.emacs_hint_bar.setStyleSheet(
                f"background-color: {g_bg}; color: {acc}; border-top: 1px solid {sel}; font-size: 11px;"
            )

    def _apply_chrome_theme(self, light: bool, theme: dict | None = None) -> None:
        """Pane headers, tabs, modeline and terminals follow the light/dark choice."""
        from editor_widgets import set_chrome_theme
        from terminal_pane import set_terminal_theme
        set_chrome_theme(light, theme=theme)
        set_terminal_theme(light)
        if light:
            bg, fg, border = "#f6f8fa", "#1f2328", "#d0d7de"
        elif theme is not None:
            bg, fg, border = theme["line_hl"], theme["fg"], theme["sel_bg"]
        else:
            bg, fg, border = "#30363d", "#f0f6fc", "#484f58"
        self.emacs_modeline.setStyleSheet(
            f"background-color: {bg}; color: {fg}; padding: 2px 8px; "
            f"font-family: monospace; font-size: 12px; border-top: 1px solid {border};"
        )
        for pane in self._all_editor_panes() if hasattr(self, "panes") else []:
            if hasattr(pane, "apply_chrome"):
                pane.apply_chrome()
        for term in self.findChildren(TerminalPane):
            term.apply_theme()
        if hasattr(self, "panes"):
            self._update_title()

    def _update_cursor_status(self) -> None:
        cursor = self.editor.textCursor()
        line = cursor.blockNumber() + 1
        col = cursor.positionInBlock() + 1
        self.pos_label.setText(f"Ln {line}, Col {col}")
        mod = "**" if self.editor.document().isModified() else "--"
        fname = self.current_file.name if self.current_file else "*scratch*"
        mode_str = self.editor.mode.capitalize()
        self.emacs_modeline.setText(f"-UUU:{mod}--F1  {fname}   ({line},{col - 1})  ({mode_str})")

    def _update_title(self) -> None:
        name = self.current_file.name if self.current_file else "Untitled"
        mod = "*" if self.editor.document().isModified() else ""
        self.setWindowTitle(f"{name}{mod} - AgyEditor")
        active = self._active_pane() if hasattr(self, "panes") else None
        for pane in self._all_editor_panes() if hasattr(self, "panes") else []:
            pane.update_header(is_active=(pane is active))
        self._sync_toolbar_context()
        self._collab_follow_current_file()

    def new_file(self) -> None:
        pane = self._active_pane()
        cur = pane.current_editor()
        if cur is not None and getattr(cur, "_file_path", None) is None and not cur.document().isModified() and cur.document().characterCount() <= 1:
            cur.setFocus()
            self._update_title()
            return
        new_ed = CodeEditor()
        new_ed._file_path = None
        new_ed.set_mode(self.editor.mode)
        new_ed.set_theme(self._theme)
        new_ed.set_editor_font(self.editor.font())
        new_ed.highlighter = AgyHighlighter(new_ed.document(), theme_name=self._theme)
        self._connect_editor_signals(new_ed)
        pane.add_editor(new_ed, "Untitled")
        self.editor = new_ed
        self.find_bar.editor = new_ed
        self._sync_panes_list()
        self._update_title()
        self._sync_preview_for_current_file()
        new_ed.setFocus()

    def smart_compile_or_run(self) -> None:
        ext = self.current_file.suffix.lower() if self.current_file else ""
        if ext == ".tex":
            self.tex_compile_and_view()
        elif ext in (".md", ".markdown", ".html", ".htm", ".csv", ".tsv", ".json", ".xyz"):
            self.toggle_markdown_preview(self.md_preview.isHidden())
        elif detect_qm_input_code(self.editor.toPlainText(), self.current_file):
            self.run_qm_input()
        elif self._is_qm_output_buffer():
            self.toggle_qm_navigator(self.qm_nav.isHidden())
        elif ext == ".py":
            self.run_python_script()
        else:
            self.tex_compile_and_view()

    def _show_pdf_in_pane(self, pdf_path: Path, consolidate: bool = True, cleanup_source_dir: str | None = None) -> None:
        self.md_preview.hide()
        if consolidate:
            self._consolidate_vertical_panes_to_tabs()

        def _on_loaded() -> None:
            if cleanup_source_dir:
                shutil.rmtree(cleanup_source_dir, ignore_errors=True)
            self.pdf_preview.show()
            self._set_preview_half_window(self.pdf_preview)
            self._render_pdf_pages()
            QTimer.singleShot(0, lambda: (self._set_preview_half_window(self.pdf_preview), self._render_pdf_pages()))

        self.pdf_preview.load_pdf(pdf_path, on_loaded=_on_loaded)

    def toggle_pdf_focus(self) -> None:
        if not self.pdf_preview.isVisible():
            self.statusBar().showMessage("PDF preview is not open", 2000)
            return
        if self.pdf_preview.hasFocus() or self.pdf_preview.viewport().hasFocus():
            self.editor.setFocus()
        else:
            self.pdf_preview.setFocus()

    def _polish_file_dialog(self, dlg: QFileDialog) -> None:
        if dlg.width() < 800 or dlg.height() < 500:
            dlg.resize(max(dlg.width(), 820), max(dlg.height(), 520))
        sp = dlg.findChild(QSplitter, "splitter") or dlg.findChild(QSplitter)
        if sp is not None and sp.count() >= 2:
            sp.setHandleWidth(6)
            sp.setChildrenCollapsible(False)
            sidebar = sp.widget(0)
            sidebar.setMinimumWidth(150)
            side_w = max(175, sidebar.sizeHint().width() + 50)
            rest_w = max(460, dlg.width() - side_w - 24)
            sp.setSizes([side_w, rest_w])
            QTimer.singleShot(0, lambda s=sp, sw=side_w, d=dlg: s.setSizes([sw, max(460, d.width() - sw - 24)]))

    def eventFilter(self, obj, event) -> bool:
        if isinstance(obj, QFileDialog) and event.type() == QEvent.Type.Show:
            self._polish_file_dialog(obj)
        if event.type() == QEvent.Type.ShortcutOverride:
            mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
            key = event.key()
            if mods == Qt.KeyboardModifier.ControlModifier and key in (
                Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down,
                Qt.Key.Key_Tab, Qt.Key.Key_Return, Qt.Key.Key_Enter,
            ):
                event.accept()
                return True
            if isinstance(obj, CodeEditor):
                if obj.mode == "emacs":
                    if mods == Qt.KeyboardModifier.ControlModifier and key in (
                        Qt.Key.Key_A, Qt.Key.Key_B, Qt.Key.Key_D, Qt.Key.Key_E,
                        Qt.Key.Key_F, Qt.Key.Key_G, Qt.Key.Key_H, Qt.Key.Key_K,
                        Qt.Key.Key_L, Qt.Key.Key_N, Qt.Key.Key_O, Qt.Key.Key_P,
                        Qt.Key.Key_R, Qt.Key.Key_S, Qt.Key.Key_T, Qt.Key.Key_V,
                        Qt.Key.Key_W, Qt.Key.Key_X, Qt.Key.Key_Y, Qt.Key.Key_Space,
                        Qt.Key.Key_Slash, Qt.Key.Key_Underscore,
                    ):
                        event.accept()
                        return True
                    if mods == Qt.KeyboardModifier.AltModifier and key in (
                        Qt.Key.Key_B, Qt.Key.Key_D, Qt.Key.Key_F, Qt.Key.Key_V,
                        Qt.Key.Key_W, Qt.Key.Key_Y, Qt.Key.Key_G, Qt.Key.Key_Q,
                        Qt.Key.Key_M, Qt.Key.Key_U, Qt.Key.Key_L, Qt.Key.Key_C,
                        Qt.Key.Key_Less, Qt.Key.Key_Greater, Qt.Key.Key_Percent,
                        Qt.Key.Key_Backspace,
                    ):
                        event.accept()
                        return True
                elif obj.mode == "vim":
                    if mods == Qt.KeyboardModifier.ControlModifier and key in (
                        Qt.Key.Key_B, Qt.Key.Key_D, Qt.Key.Key_F, Qt.Key.Key_R,
                        Qt.Key.Key_U, Qt.Key.Key_V, Qt.Key.Key_W, Qt.Key.Key_A,
                        Qt.Key.Key_X, Qt.Key.Key_O, Qt.Key.Key_I, Qt.Key.Key_N,
                        Qt.Key.Key_P,
                    ):
                        event.accept()
                        return True
            if mods == (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier) and event.key() in (
                Qt.Key.Key_Tab,
                Qt.Key.Key_Backtab,
            ):
                event.accept()
                return True
        if event.type() == QEvent.Type.KeyPress:
            mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
            key = event.key()
            if mods == (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
                if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                    self.focus_next_pane()
                    return True
            if mods == Qt.KeyboardModifier.ControlModifier:
                if key == Qt.Key.Key_Left:
                    self.resize_active_pane(-40, Qt.Orientation.Horizontal)
                    return True
                if key == Qt.Key.Key_Right:
                    self.resize_active_pane(40, Qt.Orientation.Horizontal)
                    return True
                if key == Qt.Key.Key_Up:
                    self.resize_active_pane(-40, Qt.Orientation.Vertical)
                    return True
                if key == Qt.Key.Key_Down:
                    self.resize_active_pane(40, Qt.Orientation.Vertical)
                    return True
                if key == Qt.Key.Key_Tab:
                    self.next_tab()
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self.smart_compile_or_run()
                    return True
        md_p = getattr(self, "md_preview", None)
        if md_p is not None and obj in (md_p, md_p.viewport()) and event.type() == QEvent.Type.MouseButtonDblClick:
            self._on_md_preview_double_clicked(event)
            return True
        pdf_p = getattr(self, "pdf_preview", None)
        if pdf_p is not None and obj in (pdf_p, pdf_p.viewport()):
            if event.type() == QEvent.Type.Wheel and (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                self._zoom_pdf(1.12 if event.angleDelta().y() > 0 else 0.89)
                return True
            if event.type() == QEvent.Type.KeyPress and self._handle_pdf_key(event):
                return True
        return super().eventFilter(obj, event)

    @property
    def _pdf_pixmaps(self) -> list[QPixmap]:
        return self.pdf_preview.pixmaps

    @_pdf_pixmaps.setter
    def _pdf_pixmaps(self, val: list[QPixmap]) -> None:
        self.pdf_preview.pixmaps = val

    @property
    def _pdf_zoom(self) -> float:
        return self.pdf_preview.zoom_factor

    @_pdf_zoom.setter
    def _pdf_zoom(self, val: float) -> None:
        self.pdf_preview.zoom_factor = val

    @property
    def _pdf_dpi(self) -> int:
        return self.pdf_preview.dpi

    @_pdf_dpi.setter
    def _pdf_dpi(self, val: int) -> None:
        self.pdf_preview.dpi = val

    @property
    def _current_pdf_path(self) -> Path | None:
        return self.pdf_preview.current_pdf_path

    @_current_pdf_path.setter
    def _current_pdf_path(self, val: Path | None) -> None:
        self.pdf_preview.current_pdf_path = val

    @property
    def pdf_layout(self):
        return self.pdf_preview.pdf_layout

    def open_command_palette(self) -> None:
        commands: list[tuple[str, str, str, object]] = []
        seen: set[int] = set()
        for entry in self._keybinding_registry:
            obj = entry["obj"]
            seen.add(id(obj))
            if isinstance(obj, QShortcut):
                seq = obj.key().toString()
                cb = obj.activated.emit
            else:
                seq = obj.shortcut().toString()
                cb = obj.trigger
            commands.append((entry["label"], seq, entry["category"], cb))
        for menu in self.menuBar().findChildren(type(self.menuBar()).__mro__[0]) if False else []:
            pass
        for act in self.findChildren(QAction):
            if id(act) in seen or act.isSeparator() or not act.text().strip():
                continue
            seen.add(id(act))
            label = act.text().replace("&", "").strip()
            commands.append((label, act.shortcut().toString(), "Menu", act.trigger))
        dlg = CommandPaletteDialog(commands, self, theme=THEMES[self._theme])
        dlg.exec()

    def _build_symbol_commands(self) -> list[tuple[str, str, str, object]]:
        text = self.editor.toPlainText()
        suffix = self.current_file.suffix if self.current_file else ""
        symbols = extract_document_symbols(text, suffix)
        if not symbols:
            from chem_tools import find_chem_outline_items
            symbols = [(ln, lbl, "Chem") for ln, lbl in find_chem_outline_items(text)]
        return [
            (
                label,
                f"L{line_num}",
                kind,
                lambda ln=line_num: (self.editor.goto_line(ln), self.editor.setFocus()),
            )
            for line_num, label, kind in symbols
        ]

    def open_symbol_outline(self) -> None:
        commands = self._build_symbol_commands()
        if not commands:
            self.statusBar().showMessage("No symbols or headings found in buffer", 2500)
            return
        dlg = CommandPaletteDialog(
            commands,
            self,
            title="Go to Symbol / Outline",
            placeholder="Jump to section, frame, heading, class, or def...",
            theme=THEMES[self._theme],
        )
        dlg.exec()

    def _handle_pdf_key(self, event) -> bool:
        return self.pdf_preview.handle_key(event, self)

    def _on_splitter_resized(self, _pos: int = 0, _index: int = 0) -> None:
        if self.pdf_preview.isVisible() and self._pdf_pixmaps:
            self.pdf_preview.schedule_render()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._on_splitter_resized()

    def _zoom_pdf(self, factor: float) -> None:
        self.pdf_preview.zoom(factor)

    def _render_pdf_pages(self) -> None:
        self.pdf_preview.render_pages()

    def find_in_project(self) -> None:
        query, ok = QInputDialog.getText(self, "Find in Project", "Search text:")
        if not ok or not query.strip():
            return
        base = self.current_file.parent if self.current_file else Path.cwd()
        self._start_project_search(base, query.strip())

    def _start_project_search(self, base: Path, q: str) -> None:
        prev = getattr(self, "_project_search_worker", None)
        if prev is not None and prev.isRunning():
            prev.requestInterruption()
            prev.wait(200)

        self.tex_log_list.clear()
        self.statusBar().showMessage(f"Searching for '{q}'...", 0)

        class _ProjectSearchWorker(QThread):
            finished_results = pyqtSignal(str, list)

            def run(self_w) -> None:
                skip_dirs = {".git", ".venv", "venv", "__pycache__", "node_modules", ".mypy_cache", ".pytest_cache"}
                exts = (".tex", ".bib", ".py", ".inp", ".md")
                matches: list[tuple[str, int, str]] = []
                for root, dirs, files in os.walk(base):
                    if self_w.isInterruptionRequested():
                        return
                    dirs[:] = sorted(d for d in dirs if d not in skip_dirs)
                    for fname in sorted(files):
                        if self_w.isInterruptionRequested():
                            return
                        p = Path(root) / fname
                        if p.suffix.lower() in exts:
                            try:
                                for idx, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
                                    if q in line:
                                        matches.append((str(p), idx, f"{p.name}:{idx}: {line.strip()[:80]}"))
                                        if len(matches) >= 500:
                                            self_w.finished_results.emit(q, matches)
                                            return
                            except OSError:
                                pass
                self_w.finished_results.emit(q, matches)

        worker = _ProjectSearchWorker(self)
        worker.finished_results.connect(self._on_project_search_done)
        self._project_search_worker = worker
        worker.start()

    def _on_project_search_done(self, q: str, matches: list[tuple[str, int, str]]) -> None:
        self.tex_log_list.clear()
        for fpath, idx, display in matches:
            item = QListWidgetItem(display)
            item.setData(Qt.ItemDataRole.UserRole, (fpath, idx))
            self.tex_log_list.addItem(item)
        if self.tex_log_list.count():
            self.tex_log_list.show()
            self.statusBar().showMessage(f"Found {len(matches)} match(es) for '{q}'", 3000)
        else:
            self.statusBar().showMessage(f"No matches for '{q}'", 2500)

    def toggle_project_tree(self, checked: bool) -> None:
        self.file_tree.setVisible(checked)

    def _on_tree_double_clicked(self, index) -> None:
        path = self.file_model.filePath(index)
        if Path(path).is_file() and self._confirm_discard():
            self.open_file(path)

    def set_pdf_dpi(self, dpi: int) -> None:
        self._pdf_dpi = dpi
        self.statusBar().showMessage(f"PDF Render Quality: {dpi} DPI", 2500)

    def _ensure_source_pane_for_visual_jump(self, src_path: Path | None, line_num: int | None = None) -> None:
        """Ensure source editor pane is visible alongside the visual pane and open/focus src_path."""
        if hasattr(self, "act_visual_mode") and self.act_visual_mode.isChecked():
            self.visual_button.setText("View: Code")
            self.act_visual_mode.setChecked(False)
        for p in self.panes:
            p.show()
        self.editor_splitter.show()
        if not self.md_preview.isHidden():
            self._set_preview_half_window(self.md_preview)
        elif not self.pdf_preview.isHidden():
            self._set_preview_half_window(self.pdf_preview)
        if src_path is not None and src_path.exists():
            self.open_file(str(src_path), line=line_num)
        elif line_num is not None:
            self.editor.goto_line(line_num)
        self.editor.setFocus()

    def _on_md_preview_double_clicked(self, event) -> None:
        c = self.md_preview.cursorForPosition(event.pos())
        snippet = c.block().text().strip()
        src = getattr(self, "_current_preview_source", None) or self.current_file
        target_line: int | None = None
        if snippet or src is not None:
            src_text = (
                src.read_text(encoding="utf-8", errors="ignore")
                if (src is not None and src.exists() and (not self.current_file or src.resolve() != self.current_file.resolve()))
                else self.editor.toPlainText()
            )
            ext = src.suffix.lower() if src is not None else ".md"
            ratio = c.block().blockNumber() / float(max(1, self.md_preview.document().blockCount() - 1))
            target_line = find_source_line_for_preview_text(src_text, snippet, ratio=ratio, ext=ext)
        self._ensure_source_pane_for_visual_jump(src, line_num=target_line)
        msg = f"Source -> Line {target_line}" if target_line else "Switched to source pane"
        self.statusBar().showMessage(msg, 2000)

    def toggle_zen_mode(self, checked: bool) -> None:
        self.menuBar().setVisible(not checked)
        self.statusBar().setVisible(not checked)
        if checked:
            self.file_tree.hide()
            self.outline_list.hide()
            self.emacs_hint_bar.hide()
            self.editor.setViewportMargins(self.editor.line_number_area_width() + 80, 20, 80, 20)
        else:
            self.editor.update_line_number_area_width(0)
            self.emacs_hint_bar.hide()

    def _wrap_selection(self, prefix: str, suffix: str) -> None:
        c = self.editor.textCursor()
        text = c.selectedText().replace("\u2029", "\n")
        c.insertText(f"{prefix}{text}{suffix}")

    def _highlight_grammar_lines(self, items: list[tuple[int, str]]) -> None:
        from PyQt6.QtGui import QColor, QTextCharFormat
        from PyQt6.QtWidgets import QTextEdit

        selections: list[QTextEdit.ExtraSelection] = []
        doc = self.editor.document()
        for line_no, _msg in items:
            blk = doc.findBlockByNumber(max(0, line_no - 1))
            if not blk.isValid():
                continue
            sel = QTextEdit.ExtraSelection()
            fmt = QTextCharFormat()
            fmt.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
            fmt.setUnderlineColor(QColor("#e3b341"))
            sel.format = fmt
            c = self.editor.textCursor()
            c.setPosition(blk.position())
            c.movePosition(c.MoveOperation.EndOfBlock, c.MoveMode.KeepAnchor)
            sel.cursor = c
            selections.append(sel)
        self.editor.setExtraSelections(selections)

    def new_tab(self, file_path: str | None = None) -> None:
        if file_path:
            self.open_file(file_path)
            return
        pane = self._active_pane()
        new_ed = CodeEditor()
        new_ed._file_path = None
        new_ed.set_mode(self.editor.mode)
        new_ed.set_theme(self._theme)
        new_ed.set_editor_font(self.editor.font())
        new_ed.highlighter = AgyHighlighter(new_ed.document(), theme_name=self._theme)
        self._connect_editor_signals(new_ed)
        pane.add_editor(new_ed, "Untitled")
        self.editor = new_ed
        self.find_bar.editor = new_ed
        self._sync_panes_list()
        self._update_title()
        self._sync_preview_for_current_file()
        new_ed.setFocus()

    def close_tab(self, index: int) -> None:
        pane = self._active_pane()
        self._on_pane_tab_close_requested(pane, index)

    def next_tab(self) -> None:
        tb = self._active_pane().tab_bar
        if tb.count() > 1:
            tb.setCurrentIndex((tb.currentIndex() + 1) % tb.count())

    def prev_tab(self) -> None:
        tb = self._active_pane().tab_bar
        if tb.count() > 1:
            tb.setCurrentIndex((tb.currentIndex() - 1) % tb.count())

    def switch_buffer_dialog(self) -> None:
        candidates: list[str] = []
        for pane in self._all_editor_panes():
            for ed in pane.editors():
                fp = getattr(ed, "_file_path", None)
                if fp and str(fp) not in candidates:
                    candidates.append(str(fp))
        for r in self._recent_files:
            if r not in candidates and Path(r).exists():
                candidates.append(r)
        if not candidates:
            self.statusBar().showMessage("No recent files or open buffers", 2000)
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Switch Buffer / Recent File (Ctrl+B)")
        dlg.resize(540, 300)
        lay = QVBoxLayout(dlg)
        lst = QListWidget()
        for c in candidates:
            lst.addItem(c)
        lst.setCurrentRow(0)
        lst.itemDoubleClicked.connect(lambda it: (self.open_file(it.text()), dlg.accept()))
        lay.addWidget(lst)
        if dlg.exec() and lst.currentItem():
            self.open_file(lst.currentItem().text())

    def _show_grammar_results(self, title: str, items: list[tuple[int, str]]) -> None:
        self._highlight_grammar_lines(items)
        if not items:
            QMessageBox.information(self, title, "No grammar or prose issues found.")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"{title} ({len(items)} issue(s))")
        dlg.resize(620, 380)
        lay = QVBoxLayout(dlg)
        lst = QListWidget()
        for line_no, msg in items:
            it = QListWidgetItem(f"Line {line_no}: {msg}")
            it.setData(Qt.ItemDataRole.UserRole, line_no)
            lst.addItem(it)
        lst.itemClicked.connect(lambda it: self.editor.goto_line(int(it.data(Qt.ItemDataRole.UserRole))))
        lst.itemDoubleClicked.connect(lambda _it: dlg.accept())
        lay.addWidget(lst)
        dlg.exec()

    def grammar_check_lightweight(self) -> None:
        text = self.editor.toPlainText()
        items: list[tuple[int, str]] = []
        ext = self.current_file.suffix.lower() if self.current_file else ".txt"

        # 1. Optional external lightweight linters (vale or proselint)
        if shutil.which("vale") and self.current_file and self.current_file.exists():
            try:
                res = subprocess.run(["vale", "--output=JSON", str(self.current_file)], capture_output=True, text=True, errors="replace", timeout=15)
            except (OSError, subprocess.TimeoutExpired):
                res = None
            if res is not None:
                try:
                    data = json.loads(res.stdout or "{}")
                    for alerts in data.values():
                        for a in alerts:
                            items.append((int(a.get("Line", 1)), f"[vale] {a.get('Message', '')}"))
                except json.JSONDecodeError:
                    pass
        elif shutil.which("proselint") and self.current_file and self.current_file.exists():
            try:
                res = subprocess.run(["proselint", str(self.current_file)], capture_output=True, text=True, errors="replace", timeout=15)
                for line in res.stdout.splitlines():
                    m = re.match(r".*?:(\d+):\d+:\s*(.+)", line)
                    if m:
                        items.append((int(m.group(1)), f"[proselint] {m.group(2)}"))
            except (OSError, subprocess.TimeoutExpired):
                pass

        # 2. Built-in zero-dependency Python prose & LaTeX checks
        for idx, line in enumerate(text.splitlines(), start=1):
            stripped = line.lstrip()
            if ext == ".tex" and stripped.startswith("%"):
                continue
            for m in re.finditer(r"\b([A-Za-z]+)\s+\1\b", line, re.IGNORECASE):
                items.append((idx, f"Repeated word: '{m.group(0)}'"))
            if ext == ".tex":
                if re.search(r"[^~\\]\s+\\(cite|ref|eqref)\b", line):
                    items.append((idx, "Use '~' before \\cite/\\ref to prevent awkward line breaks"))
                if '"' in line and not stripped.startswith("\\"):
                    items.append((idx, "Straight double quote '\"' in TeX (prefer ``...'' )"))

        self._show_grammar_results("Lightweight Grammar & Prose Check", items)

    def grammar_check_languagetool(self) -> None:
        import urllib.parse
        import urllib.request

        text = self.editor.toPlainText()
        if not text.strip():
            return
        if len(text) > 20000:
            text = text[:20000]
            self.statusBar().showMessage("LanguageTool API: checking first 20,000 characters", 3000)
        payload = urllib.parse.urlencode({"text": text, "language": "auto"}).encode("utf-8")
        req = urllib.request.Request(
            "https://api.languagetool.org/v2/check",
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "agemacs/1.0"},
        )
        self.statusBar().showMessage("Checking grammar with LanguageTool API...", 5000)
        from PyQt6.QtWidgets import QApplication
        QApplication.processEvents()
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            QMessageBox.warning(self, "LanguageTool API Error", f"Could not reach LanguageTool API:\n{exc}")
            return

        items: list[tuple[int, str]] = []
        for m in data.get("matches", []):
            offset = int(m.get("offset", 0))
            line_no = text[:offset].count("\n") + 1
            msg = m.get("message", "Grammar issue")
            repls = [r.get("value", "") for r in m.get("replacements", [])[:3] if r.get("value")]
            hint = f" (Suggestions: {', '.join(repls)})" if repls else ""
            items.append((line_no, f"{msg}{hint}"))
        self._show_grammar_results("LanguageTool API Grammar Check", items)

    def create_desktop_shortcut(self, target_dir: Path | None = None, silent: bool = False) -> Path | None:
        """Create a native Desktop shortcut for AgyEditor (Windows .lnk, Linux .desktop, macOS .command)."""
        import stat
        appimage = os.environ.get("APPIMAGE", "").strip()
        editor_py = Path(__file__).resolve().parent / "editor.py"

        if sys.platform.startswith("win"):
            if target_dir is not None:
                desk_dir = Path(target_dir)
            else:
                desk_dir = Path.home() / "Desktop"
                try:
                    ps = subprocess.run(
                        ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                        capture_output=True, text=True, timeout=4,
                    )
                    if ps.returncode == 0 and ps.stdout.strip() and Path(ps.stdout.strip()).is_dir():
                        desk_dir = Path(ps.stdout.strip())
                except Exception:
                    pass
            exe_cand = Path(sys.prefix) / "Scripts" / "agemacs.exe"
            lnk_path = desk_dir / "AgyEditor (agemacs).lnk"
            if exe_cand.is_file():
                target_exe = str(exe_cand)
                args_str = ""
                workdir = str(exe_cand.parent.parent.parent)
            else:
                pyw = Path(sys.executable).with_name("pythonw.exe")
                target_exe = str(pyw if pyw.is_file() else sys.executable)
                args_str = f'"{editor_py}"'
                workdir = str(editor_py.parent)
            ps_script = (
                "$ws = New-Object -ComObject WScript.Shell; "
                f"$s = $ws.CreateShortcut('{str(lnk_path).replace(chr(39), chr(39)*2)}'); "
                f"$s.TargetPath = '{target_exe.replace(chr(39), chr(39)*2)}'; "
                f"$s.Arguments = '{args_str.replace(chr(39), chr(39)*2)}'; "
                f"$s.WorkingDirectory = '{workdir.replace(chr(39), chr(39)*2)}'; "
                "$s.Description = 'AgyEditor (agemacs)'; $s.Save()"
            )
            try:
                res = subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True, text=True, timeout=8)
                if res.returncode == 0 and lnk_path.is_file():
                    if not silent:
                        QMessageBox.information(self, "Desktop Shortcut Created", f"Created Desktop shortcut:\n{lnk_path}")
                    return lnk_path
            except Exception:
                pass
            bat_path = desk_dir / "AgyEditor.bat"
            try:
                cmd_line = f'"{target_exe}" {args_str}'.strip()
                bat_path.write_text(f'@echo off\nstart "" {cmd_line} %*\n', encoding="utf-8")
                if not silent:
                    QMessageBox.information(self, "Desktop Shortcut Created", f"Created Desktop launcher:\n{bat_path}")
                return bat_path
            except OSError as exc:
                if not silent:
                    QMessageBox.warning(self, "Shortcut Error", f"Could not create Desktop shortcut: {exc}")
                return None

        if sys.platform == "darwin":
            desk_dir = Path(target_dir) if target_dir is not None else (Path.home() / "Desktop")
            cmd_path = desk_dir / "AgyEditor.command"
            bin_cand = Path(sys.prefix) / "bin" / "agemacs"
            exec_cmd = f'"{bin_cand}"' if bin_cand.is_file() else f'"{sys.executable}" "{editor_py}"'
            try:
                cmd_path.write_text(f'#!/bin/bash\nexec {exec_cmd} "$@"\n', encoding="utf-8")
                os.chmod(cmd_path, os.stat(cmd_path).st_mode | stat.S_IXUSR | stat.S_IRUSR)
                if not silent:
                    QMessageBox.information(self, "Desktop Shortcut Created", f"Created Desktop launcher:\n{cmd_path}")
                return cmd_path
            except OSError as exc:
                if not silent:
                    QMessageBox.warning(self, "Shortcut Error", f"Could not create Desktop shortcut: {exc}")
                return None

        desk_dir = Path(target_dir) if target_dir is not None else (Path.home() / "Desktop")
        if not desk_dir.is_dir():
            desk_dir = Path.home()
        bin_cand = Path(sys.prefix) / "bin" / "agemacs"
        if appimage and Path(appimage).is_file():
            exec_line = f'"{appimage}" %F'
        elif bin_cand.is_file():
            exec_line = f'"{bin_cand}" %F'
        else:
            exec_line = f'"{sys.executable}" "{editor_py}" %F'
        content = (
            "[Desktop Entry]\nVersion=1.0\nType=Application\nName=AgyEditor (agemacs)\n"
            "Comment=Scientific LaTeX, Markdown & Quantum Chemistry Editor\n"
            f"Exec={exec_line}\nIcon=accessories-text-editor\nTerminal=false\n"
            "Categories=Utility;TextEditor;Science;Chemistry;\nStartupNotify=true\n"
        )
        desktop_file = desk_dir / "AgyEditor.desktop"
        try:
            desktop_file.write_text(content, encoding="utf-8")
            os.chmod(desktop_file, os.stat(desktop_file).st_mode | stat.S_IXUSR | stat.S_IRUSR)
            if target_dir is None:
                app_menu_dir = Path.home() / ".local" / "share" / "applications"
                app_menu_dir.mkdir(parents=True, exist_ok=True)
                menu_file = app_menu_dir / "agemacs.desktop"
                menu_file.write_text(content, encoding="utf-8")
                os.chmod(menu_file, os.stat(menu_file).st_mode | stat.S_IXUSR | stat.S_IRUSR)
            if not silent:
                QMessageBox.information(self, "Desktop Shortcut Created", f"Created Desktop shortcut:\n{desktop_file}")
            return desktop_file
        except OSError as exc:
            if not silent:
                QMessageBox.warning(self, "Shortcut Error", f"Could not create Desktop shortcut: {exc}")
            return None

    def open_terminal_pane(self) -> TerminalPane:
        cwd = str(self.current_file.parent) if self.current_file else str(Path.cwd())
        term = TerminalPane(cwd, self)
        visible_count = (
            len(self.panes)
            + (1 if not self.pdf_preview.isHidden() else 0)
            + (1 if not self.md_preview.isHidden() else 0)
        )
        orientation = Qt.Orientation.Horizontal if visible_count == 1 else Qt.Orientation.Vertical
        cur_ed = self.editor if self.editor in self.panes else (self.focusWidget() if self.focusWidget() in self.panes else self.panes[0])
        cur_pane = self._pane_for_editor(cur_ed) or self._active_pane()
        parent_splitter = cur_pane.parentWidget()
        if isinstance(parent_splitter, QSplitter):
            if parent_splitter.count() == 1:
                parent_splitter.setOrientation(orientation)
                parent_splitter.addWidget(term)
                term.show()
                parent_splitter.setSizes([1000, 1000])
            elif parent_splitter.orientation() == orientation:
                parent_splitter.insertWidget(parent_splitter.indexOf(cur_pane) + 1, term)
                term.show()
                parent_splitter.setSizes([1000] * parent_splitter.count())
            else:
                saved_parent_sizes = parent_splitter.sizes()
                idx = parent_splitter.indexOf(cur_pane)
                sub = QSplitter(orientation)
                parent_splitter.insertWidget(idx, sub)
                sub.addWidget(cur_pane)
                sub.addWidget(term)
                sub.show()
                cur_pane.show()
                term.show()
                sub.setSizes([1000, 1000])
                if len(saved_parent_sizes) == parent_splitter.count():
                    parent_splitter.setSizes(saved_parent_sizes)
        else:
            self.editor_splitter.addWidget(term)
            term.show()
        if not self.pdf_preview.isHidden():
            self._set_preview_half_window(self.pdf_preview)
        elif not self.md_preview.isHidden():
            self._set_preview_half_window(self.md_preview)
        term.input.setFocus()
        return term

    def _get_or_create_right_pane(
        self,
        output_file: Path | None = None,
        title: str | None = None,
        scratch_key: str | None = None,
    ) -> CodeEditor:
        """Return an editor in the right pane, creating a horizontal split if needed."""
        src_ed = self.editor
        cur_pane = self._pane_for_editor(src_ed) or self._active_pane()
        panes = self._all_editor_panes()
        if len(panes) <= 1:
            self.split_pane(Qt.Orientation.Horizontal)
            self.editor = src_ed
            self.find_bar.editor = src_ed
            panes = self._all_editor_panes()
        right_pane = next((p for p in reversed(panes) if p is not cur_pane), panes[-1])

        if output_file is None and scratch_key is None:
            return right_pane.current_editor() or self.panes[-1]

        if output_file is None and scratch_key is not None:
            for idx, ed in enumerate(right_pane.editors()):
                if getattr(ed, "_scratch_run_key", None) == scratch_key:
                    right_pane.tab_bar.setCurrentIndex(idx)
                    right_pane.update_header()
                    if title:
                        right_pane.title_label.setText(title)
                    return ed
            if right_pane.tab_bar.count() == 1:
                ed0 = right_pane.current_editor()
                if ed0 is not None and getattr(ed0, "_file_path", None) is None and not ed0.document().isModified() and not ed0.toPlainText():
                    ed0._scratch_run_key = scratch_key
                    right_pane.tab_bar.setTabText(0, title or "Output")
                    right_pane.update_header()
                    if title:
                        right_pane.title_label.setText(title)
                    return ed0
            new_ed = CodeEditor()
            new_ed._scratch_run_key = scratch_key
            new_ed.set_mode(src_ed.mode)
            new_ed.set_theme(self._theme)
            new_ed.set_editor_font(src_ed.font())
            new_ed.highlighter = AgyHighlighter(new_ed.document(), theme_name=self._theme)
            self._connect_editor_signals(new_ed)
            right_pane.add_editor(new_ed, title or "Output")
            self._sync_panes_list()
            if title:
                right_pane.title_label.setText(title)
            return new_ed

        resolved_out = output_file.resolve() if output_file.exists() else output_file
        for idx, ed in enumerate(right_pane.editors()):
            efp = getattr(ed, "_file_path", None)
            if efp is not None and (efp.resolve() if efp.exists() else efp) == resolved_out:
                right_pane.tab_bar.setCurrentIndex(idx)
                right_pane.update_header()
                if title:
                    right_pane.title_label.setText(title)
                return ed

        if right_pane.tab_bar.count() == 1:
            ed0 = right_pane.current_editor()
            if ed0 is not None and getattr(ed0, "_file_path", None) is None and not ed0.document().isModified() and not ed0.toPlainText():
                ed0._file_path = output_file
                if hasattr(ed0, "highlighter"):
                    ed0.highlighter.set_extension(output_file.suffix)
                right_pane.update_header()
                if title:
                    right_pane.title_label.setText(title)
                return ed0

        new_ed = CodeEditor()
        new_ed._file_path = output_file
        new_ed.set_mode(src_ed.mode)
        new_ed.set_theme(self._theme)
        new_ed.set_editor_font(src_ed.font())
        new_ed.highlighter = AgyHighlighter(new_ed.document(), theme_name=self._theme)
        new_ed.highlighter.set_extension(output_file.suffix)
        self._connect_editor_signals(new_ed)
        right_pane.add_editor(new_ed, title or output_file.name)
        self._sync_panes_list()
        return new_ed

    def run_command_minibuffer(self) -> None:
        self.minibuffer.ask("Run:", "", self._on_minibuffer_run)

    def _on_minibuffer_run(self, cmd: str) -> None:
        cwd = str(self.current_file.parent) if self.current_file else str(Path.cwd())
        try:
            res = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=15)
            output = (res.stdout or "") + (res.stderr or "")
            if not output.strip():
                self.statusBar().showMessage(f"Command exited ({res.returncode}): {cmd}", 3000)
            else:
                out_pane = self._get_or_create_right_pane()
                out_pane.setPlainText(f"$ {cmd}\n{output}")
                self.statusBar().showMessage(f"Command finished ({res.returncode})", 3000)
        except Exception as exc:
            self.statusBar().showMessage(f"Command error: {exc}", 3000)
        self.editor.setFocus()

    def open_file_minibuffer(self) -> None:
        start_dir = str(self.current_file.parent if self.current_file else Path.cwd()) + os.sep
        self.minibuffer.ask("Find file:", start_dir, self._on_minibuffer_open)

    def _on_minibuffer_open(self, path: str) -> None:
        self.open_file(os.path.expanduser(path))
        self.editor.setFocus()

    def save_file_as_minibuffer(self) -> None:
        initial = str(self.current_file) if self.current_file else str(Path.cwd()) + os.sep
        self.minibuffer.ask("Write file:", initial, self._on_minibuffer_save_as)

    def _on_minibuffer_save_as(self, path: str) -> None:
        p = Path(os.path.expanduser(path))
        self.current_file = p
        if hasattr(self.editor, "highlighter"):
            self.editor.highlighter.set_extension(p.suffix)
        self.editor._is_tex = p.suffix.lower() == ".tex"
        self.editor._tex_dir = str(p.parent)
        self.file_tree.setRootIndex(self.file_model.index(str(p.parent)))
        if self.outline_list.isVisible():
            self._refresh_outline()
        self.save_file()
        self.editor.setFocus()

    def open_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open File")
        if path:
            self.open_file(path)

    def open_file(self, path: str, line: int | None = None) -> None:
        p = Path(path)
        pane = self._active_pane()
        resolved = p.resolve() if p.exists() else p

        # If already open in a tab of this pane, switch to it
        for idx, ed in enumerate(pane.editors()):
            efp = getattr(ed, "_file_path", None)
            if efp is not None and (efp.resolve() if efp.exists() else efp) == resolved:
                pane.tab_bar.setCurrentIndex(idx)
                self.editor = ed
                self.find_bar.editor = ed
                self._sync_panes_list()
                if line is not None:
                    self.editor.goto_line(line)
                self._update_title()
                self.editor.setFocus()
                self.statusBar().showMessage(f"Switched to {p.name}", 2000)
                return

        try:
            text = p.read_text(encoding="utf-8") if p.exists() else ""
        except OSError as exc:
            QMessageBox.critical(self, "Error", f"Could not open file:\n{exc}")
            return

        cur = pane.current_editor()
        reuse_empty = (
            cur is not None
            and getattr(cur, "_file_path", None) is None
            and not cur.document().isModified()
            and cur.document().characterCount() <= 1
        )
        if not reuse_empty:
            new_ed = CodeEditor()
            new_ed._file_path = None
            new_ed.set_mode(self.editor.mode)
            new_ed.set_theme(self._theme)
            new_ed.set_editor_font(self.editor.font())
            new_ed.highlighter = AgyHighlighter(new_ed.document(), theme_name=self._theme)
            self._connect_editor_signals(new_ed)
            pane.add_editor(new_ed, p.name)
            self.editor = new_ed
            self.find_bar.editor = new_ed
        else:
            self.editor = cur
            self.find_bar.editor = cur

        self.editor.setPlainText(text)
        self.current_file = p
        large_file = p.exists() and p.stat().st_size > 5 * 1024 * 1024
        if hasattr(self.editor, "highlighter"):
            if large_file:
                self.editor.highlighter.rules.clear()
                self.editor.highlighter.spellcheck_enabled = False
                self.editor.highlighter.rehighlight()
            else:
                ext = p.suffix
                if not ext and p.name.upper() in ("POSCAR", "CONTCAR", "INCAR", "KPOINTS"):
                    ext = f".{p.name.lower()}"
                self.editor.highlighter.set_extension(ext)
        self.editor._is_tex = p.suffix.lower() == ".tex"
        self.editor._tex_dir = str(p.parent)
        self.file_tree.setRootIndex(self.file_model.index(str(p.parent)))
        if self.outline_list.isVisible():
            self._refresh_outline()
        self.editor.document().setModified(False)
        self._sync_panes_list()
        self._update_title()
        self._sync_preview_for_current_file()
        if line is not None:
            self.editor.goto_line(line)
        self._add_recent_file(str(p.resolve()))
        if p.exists() and str(p) not in self.file_watcher.files():
            self.file_watcher.addPath(str(p))
            self._remember_disk(p)
        self.editor.setFocus()
        self.statusBar().showMessage(f"Opened {p.name}", 2500)

    # ------------------------------------------------ external-change safety
    @staticmethod
    def _disk_sig(p: Path) -> str | None:
        import hashlib
        try:
            return hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            return None

    def _remember_disk(self, p: Path) -> None:
        """Record the on-disk version this editor last loaded or wrote."""
        if not hasattr(self, "_disk_known"):
            self._disk_known = {}
        sig = self._disk_sig(p)
        if sig:
            self._disk_known[str(Path(p).resolve())] = sig

    def _disk_changed_externally(self, p: Path) -> bool:
        known = getattr(self, "_disk_known", {}).get(str(Path(p).resolve()))
        cur = self._disk_sig(p)
        return bool(known and cur and cur != known)

    def _rearm_watch(self, path: str, tries: int = 10) -> None:
        """Editors/agents often save by writing a temp file and renaming it over the
        original; Qt then stops watching the path. Watch it again."""
        if path in self.file_watcher.files():
            return
        if Path(path).exists():
            self.file_watcher.addPath(path)
        elif tries > 0:
            QTimer.singleShot(150, lambda: self._rearm_watch(path, tries - 1))

    def _reload_from_disk(self, p: Path) -> None:
        new_text = p.read_text(encoding="utf-8")
        pos = self.editor.textCursor().position()
        vpos = self.editor.verticalScrollBar().value()
        self.editor.setPlainText(new_text)
        c = self.editor.textCursor()
        c.setPosition(min(pos, len(new_text)))
        self.editor.setTextCursor(c)
        self.editor.verticalScrollBar().setValue(vpos)
        self.editor.document().setModified(False)
        self._remember_disk(p)
        if self.collab.is_connected():
            self._send_collab_update()  # collaborators get the disk version, not stale text

    def _on_external_file_changed(self, path: str) -> None:
        self._rearm_watch(path)
        if getattr(self, "_saving_self", False):
            return
        p = Path(path)
        if not p.exists() or self.current_file is None or Path(path).resolve() != self.current_file.resolve():
            return
        if self.editor.document().isModified():
            if self._disk_changed_externally(p):
                self.statusBar().showMessage(
                    f"{p.name} was changed on disk by another program; you will be asked before saving over it.", 10000
                )
            return
        try:
            new_text = p.read_text(encoding="utf-8")
            if new_text == self.editor.toPlainText():
                self._remember_disk(p)
                return
            pos = self.editor.textCursor().position()
            vpos = self.editor.verticalScrollBar().value()
            self.editor.setPlainText(new_text)
            c = self.editor.textCursor()
            c.setPosition(min(pos, len(new_text)))
            self.editor.setTextCursor(c)
            self.editor.verticalScrollBar().setValue(vpos)
            self.editor.document().setModified(False)
            self._remember_disk(p)
            if self.collab.is_connected():
                self._send_collab_update()
            self.statusBar().showMessage(f"Auto-reloaded {p.name}", 2000)
        except OSError:
            pass

    def quick_open_minibuffer(self) -> None:
        base = self.current_file.parent if self.current_file else Path.cwd()
        self.minibuffer.ask("Quick Open:", str(base) + os.sep, self._on_minibuffer_open)

    def compare_with_file(self) -> None:
        other, _ = QFileDialog.getOpenFileName(self, "Compare with File")
        if not other:
            return
        try:
            other_lines = Path(other).read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            QMessageBox.critical(self, "Error", f"Could not read file:\n{exc}")
            return
        cur_lines = self.editor.toPlainText().splitlines()
        diff = "\n".join(difflib.unified_diff(other_lines, cur_lines, fromfile=Path(other).name, tofile="Current", lineterm=""))
        if len(self.panes) == 1:
            self.split_pane(Qt.Orientation.Horizontal)
        self.panes[-1].setPlainText(diff or "No differences.")

    def _add_recent_file(self, path: str) -> None:
        if path in self._recent_files:
            self._recent_files.remove(path)
        self._recent_files.insert(0, path)
        self._recent_files = self._recent_files[:10]
        self._refresh_recent_menu()

    def _refresh_recent_menu(self) -> None:
        self.recent_menu.clear()
        for p in self._recent_files:
            act = QAction(Path(p).name + f"  ({p})", self)
            act.triggered.connect(lambda _c=False, fp=p: self.open_file(fp))
            self.recent_menu.addAction(act)

    def toggle_pdf_pane(self) -> None:
        self.pdf_preview.setVisible(self.pdf_preview.isHidden())
        if self.pdf_preview.isVisible() and self._pdf_pixmaps:
            QTimer.singleShot(0, self._render_pdf_pages)

    def save_file(self) -> bool:
        if self.current_file is None:
            return self.save_file_as()
        if self.current_file.exists() and self._disk_changed_externally(self.current_file):
            name = self.current_file.name
            if not self.editor.document().isModified():
                # Nothing of ours to save: take the newer disk version instead of reverting it.
                try:
                    self._reload_from_disk(self.current_file)
                except (OSError, UnicodeDecodeError):
                    pass
                self.statusBar().showMessage(f"{name} changed on disk; loaded the newer version", 4000)
                return True
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("File Changed on Disk")
            box.setText(
                f"{name} was changed on disk by another program since agemacs loaded it.\n\n"
                "Saving now would overwrite those changes."
            )
            keep_btn = box.addButton("Load Disk Version (keep mine as a copy)", QMessageBox.ButtonRole.AcceptRole)
            over_btn = box.addButton("Overwrite Disk", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(keep_btn)
            box.exec()
            if box.clickedButton() is keep_btn:
                copy = self.current_file.with_name(f"{self.current_file.stem}.agemacs-unsaved{self.current_file.suffix}")
                try:
                    copy.write_text(self.editor.toPlainText(), encoding="utf-8")
                    self._reload_from_disk(self.current_file)
                except (OSError, UnicodeDecodeError) as exc:
                    QMessageBox.critical(self, "Error", f"Could not reload:\n{exc}")
                    return False
                self.statusBar().showMessage(f"Loaded disk version; your edits are in {copy.name}", 8000)
                return True
            if box.clickedButton() is not over_btn:
                return False
        self._saving_self = True
        try:
            self.current_file.write_text(self.editor.toPlainText(), encoding="utf-8")
        except OSError as exc:
            self._saving_self = False
            QMessageBox.critical(self, "Error", f"Could not save file:\n{exc}")
            return False
        QTimer.singleShot(300, lambda: setattr(self, "_saving_self", False))
        self._remember_disk(self.current_file)
        self.editor.document().setModified(False)
        self._update_title()
        self.statusBar().showMessage(f"Saved {self.current_file.name}", 2500)
        rel = self._project_rel(self.current_file)
        if rel:
            self.project_sync.upload_now(rel)
        if self.act_auto_compile.isChecked() and self.current_file.suffix.lower() == ".tex":
            self.tex_compile_and_view(_from_auto=True)
        return True

    def save_file_as(self) -> bool:
        default_dir = ""
        if self.current_file is not None:
            default_dir = str(self.current_file)
        elif self.collab.is_connected() and self.collab.room:
            r = self.collab.room
            default_dir = r if "." in r else f"{r}.tex"
        elif "\\documentclass" in self.editor.toPlainText() or "\\begin{document}" in self.editor.toPlainText():
            default_dir = "document.tex"
        path, _ = QFileDialog.getSaveFileName(self, "Save File As", default_dir)
        if not path:
            return False
        self.current_file = Path(path)
        if hasattr(self.editor, "highlighter"):
            self.editor.highlighter.set_extension(self.current_file.suffix)
        return self.save_file()

    def _run_in_terminal_or_open(self, cmd: str, track_collab_term: bool = False) -> None:
        if sys.platform == "win32":
            subprocess.Popen(["cmd", "/k", cmd])
            return
        term = self.open_terminal_pane()
        if track_collab_term:
            self._collab_setup_term = term
        QTimer.singleShot(300, lambda: term._write_bytes((cmd + "\n").encode("utf-8")))

    def _save_collab_prefs(self, host_port: str, room: str, user: str) -> None:
        self._last_collab_host = host_port
        self._last_collab_room = room
        self._last_collab_user = user
        try:
            p = self._prefs_path()
            data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            data["collab_host"] = host_port
            data["collab_room"] = room
            data["collab_user"] = user
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass

    def _on_collab_status_changed(self, msg: str) -> None:
        self.statusBar().showMessage(msg, 4000)
        if not hasattr(self, "collab_button"):
            return
        if self.collab.is_connected():
            setup_term = getattr(self, "_collab_setup_term", None)
            if setup_term is not None:
                try:
                    setup_term._close_self()
                except RuntimeError:
                    pass
                self._collab_setup_term = None
            host_port = getattr(self, "_last_collab_host", "127.0.0.1:8765")
            self.collab_button.setText(f"Collab: {self.collab.room} @ {host_port}")
            self.collab_button.setStyleSheet("color: #2ea043; font-weight: bold;")
            self.collab_button.setToolTip(
                f"Connected as {self.collab.username}\nServer: {host_port}\nRoom: {self.collab.room}\nClick to view/copy connection info"
            )
            QTimer.singleShot(150, self._send_collab_cursor)
        else:
            self.collab_button.setText("Collab: Off")
            self.collab_button.setStyleSheet("")
            if hasattr(self, "presence_bar") and not getattr(self, "_following", False):
                self._doc_users = []
                self.presence_bar.set_users([])
            self.collab_button.setToolTip("Click for Collab connection info or Quick Connect")
            if hasattr(self, "editor"):
                self.editor.clear_remote_cursors()
        self._sync_collab_menu_state()

    def _sync_collab_menu_state(self) -> None:
        if not hasattr(self, "act_collab_disc"):
            return
        connected = self.collab.is_connected() or self.project_sync.is_active()
        lan_running = bool(getattr(self, "_collab_proc", None) and self._collab_proc.poll() is None)
        invite = getattr(self, "_active_collab_invite", "").strip()
        relay = getattr(self, "_collab_relay_url", "").strip()
        last_room = getattr(self, "_last_collab_room", "").strip()
        self.act_collab_copy_invite.setEnabled(bool(invite) and connected)
        self.act_collab_disc.setEnabled(connected)
        self.act_collab_stop.setEnabled(lan_running)
        self.act_collab_relay.setText(
            "Cloud Sharing &Setup (Configured)..." if relay else "Cloud Sharing &Setup (LAN only)..."
        )
        self.act_collab_quick.setText(
            f"&Reconnect Last Session ({last_room})" if last_room else "&Reconnect Last Session"
        )

    def collab_copy_invite(self) -> None:
        from PyQt6.QtWidgets import QApplication
        invite = getattr(self, "_active_collab_invite", "").strip()
        if invite:
            QApplication.clipboard().setText(invite)
            self.statusBar().showMessage(f"Invite link copied: {invite}", 3500)
        else:
            self.statusBar().showMessage("No active invite link to copy", 2500)

    def show_collab_info_dialog(self) -> None:
        from PyQt6.QtWidgets import QApplication
        connected = self.collab.is_connected()
        if not connected:
            self.collab_quick_connect()
            return
        host_port = getattr(self, "_last_collab_host", "127.0.0.1:8765")
        if self.collab.is_ws_target(host_port):
            share_text = host_port
            info_lines = [
                "Status: Connected (Cloud WebSocket)",
                f"Invite URL: {host_port}",
                f"Room: {self.collab.room}",
                f"Your name: {self.collab.username}",
            ]
        else:
            lan_ip = self._detect_lan_ip()
            port = getattr(self, "_collab_port", 8765)
            share_host = f"{lan_ip}:{port}" if lan_ip and host_port.startswith(("127.0.0.1", "localhost")) else host_port
            info_lines = [
                "Status: Connected",
                f"Server (host:port): {host_port}",
                f"Room: {self.collab.room}",
                f"Your name: {self.collab.username}",
            ]
            if lan_ip:
                info_lines.append(f"Your LAN IP: {lan_ip}:{port}")
            share_text = f"{share_host}/{self.collab.room}"
        box = QMessageBox(self)
        box.setWindowTitle("Collab Connection Info")
        box.setText("\n".join(info_lines))
        copy_btn = box.addButton("Copy Share Info", QMessageBox.ButtonRole.ActionRole)
        disc_btn = box.addButton("Disconnect", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if box.clickedButton() is copy_btn:
            QApplication.clipboard().setText(share_text)
            self.statusBar().showMessage("Copied collab share info to clipboard", 3000)
        elif box.clickedButton() is disc_btn:
            self.collab.disconnect_room()

    def _relay_dir(self) -> Path | None:
        """Folder holding the Cloudflare Worker (worker.js + wrangler.toml), if shipped."""
        roots = [Path(__file__).resolve().parent]
        if getattr(sys, "_MEIPASS", None):
            roots.insert(0, Path(sys._MEIPASS))
        for root in roots:
            cand = root / "relay"
            if (cand / "wrangler.toml").is_file() and (cand / "worker.js").is_file():
                return cand
        return None

    def _relay_setup_command(self, relay_dir: Path | None) -> str:
        """Shell command that deploys the relay with wrangler on this OS."""
        where = str(relay_dir) if relay_dir else "<agemacs folder>/relay"
        if sys.platform == "win32":
            return (
                f'where npx >nul 2>nul && cd /d "{where}" && npx --yes wrangler login && npx --yes wrangler deploy '
                "|| echo Setup did not finish. Node.js is required: winget install OpenJS.NodeJS.LTS, then reopen agemacs."
            )
        return (
            "command -v npx >/dev/null || { echo 'Node.js is required: install it first (see the setup dialog).'; false; } && "
            f'cd "{where}" && npx --yes wrangler login && npx --yes wrangler deploy'
        )

    def _probe_relay_url(self, raw_url: str) -> tuple[bool, str]:
        """Ping a Cloudflare Worker relay URL and return (reachable, status_detail)."""
        cleaned = CollabClient.normalize_target(raw_url.strip().rstrip("/"))
        if not cleaned:
            return False, "Enter a relay URL first."
        if cleaned.lower().startswith("wss://"):
            http_url = "https://" + cleaned[6:]
        elif cleaned.lower().startswith("ws://"):
            http_url = "http://" + cleaned[5:]
        elif cleaned.lower().startswith(("http://", "https://")):
            http_url = cleaned
        else:
            http_url = "https://" + cleaned
        import urllib.request
        try:
            with urllib.request.urlopen(http_url, timeout=4) as resp:
                body = resp.read(160).decode("utf-8", errors="replace").strip()
                return (resp.status == 200), (body or f"HTTP {resp.status}")
        except Exception as exc:
            return False, str(exc)

    def collab_set_relay_url(self) -> None:
        """Explain the one-time Cloudflare relay setup for this OS and store/test the relay URL."""
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        from PyQt6.QtWidgets import (
            QApplication,
            QDialog,
            QDialogButtonBox,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QPushButton,
            QTextBrowser,
            QVBoxLayout,
        )

        relay_dir = self._relay_dir()
        here = str(relay_dir) if relay_dir else "<agemacs folder>/relay"
        cur_key = "win32" if sys.platform == "win32" else ("darwin" if sys.platform == "darwin" else "linux")
        if cur_key == "win32":
            here_win = here.replace("/", "\\")
            os_label = "Windows"
            os_html = (
                "<ol>"
                "<li>Install Node.js (LTS): <code>winget install OpenJS.NodeJS.LTS</code> in PowerShell "
                "(or nodejs.org), then restart agemacs.</li>"
                f"<li>Run in PowerShell:<br><code>cd \"{here_win}\"</code><br>"
                "<code>npx wrangler login</code><br><code>npx wrangler deploy</code></li>"
                "</ol>"
            )
        elif cur_key == "darwin":
            os_label = "macOS"
            os_html = (
                "<ol>"
                "<li>Install Node.js (LTS): <code>brew install node</code> (or nodejs.org).</li>"
                f"<li>Run in Terminal:<br><code>cd \"{here}\"</code><br>"
                "<code>npx wrangler login</code><br><code>npx wrangler deploy</code></li>"
                "</ol>"
            )
        else:
            os_label = "Linux"
            os_html = (
                "<ol>"
                "<li>Install Node.js (Fedora: <code>sudo dnf install nodejs</code>, "
                "Debian/Ubuntu: <code>sudo apt install nodejs npm</code>, or LTS from nodejs.org).</li>"
                f"<li>Run in Terminal (<code>F12</code>):<br><code>cd \"{here}\"</code><br>"
                "<code>npx wrangler login</code><br><code>npx wrangler deploy</code></li>"
                "</ol>"
            )

        missing = (
            ""
            if relay_dir
            else "<p><b>Note:</b> the <code>relay</code> folder was not found next to this agemacs installation. "
            "Run the commands inside the <code>relay/</code> folder from the agemacs repository.</p>"
        )
        html = (
            "<p>Share over the internet 24/7 using <b>your own</b> free Cloudflare Worker relay "
            "(one-time setup, $0/month; collaborators only need the invite link).</p>"
            + missing
            + f"<h4>Setup on {os_label}</h4>"
            + os_html
            + "<p>Paste the printed <code>workers.dev</code> URL below, click <b>Test Relay</b>, and Save. "
            "Leave empty to share on same Wi-Fi / LAN only.</p>"
        )

        dlg = QDialog(self)
        dlg.setWindowTitle("Cloud Sharing Setup")
        dlg.resize(560, 440)
        lay = QVBoxLayout(dlg)
        info = QTextBrowser(dlg)
        info.setOpenExternalLinks(True)
        info.setHtml(html)
        lay.addWidget(info, 1)

        btn_row = QHBoxLayout()
        run_btn = QPushButton("Run Setup in Terminal", dlg)
        run_btn.setToolTip("Runs wrangler login + deploy for this OS")
        run_btn.setEnabled(relay_dir is not None)
        copy_btn = QPushButton("Copy Commands", dlg)
        cf_btn = QPushButton("Cloudflare Sign-up", dlg)
        node_btn = QPushButton("Node.js Download", dlg)
        for b in (run_btn, copy_btn, cf_btn, node_btn):
            btn_row.addWidget(b)
        lay.addLayout(btn_row)

        lay.addWidget(QLabel("Relay URL (wss://... or https://...workers.dev):", dlg))
        url_row = QHBoxLayout()
        url_edit = QLineEdit(getattr(self, "_collab_relay_url", ""), dlg)
        url_edit.setPlaceholderText("wss://agemacs-collab.your-subdomain.workers.dev")
        test_btn = QPushButton("Test Relay", dlg)
        url_row.addWidget(url_edit, 1)
        url_row.addWidget(test_btn)
        lay.addLayout(url_row)

        test_lbl = QLabel("", dlg)
        test_lbl.setWordWrap(True)
        lay.addWidget(test_lbl)

        def _on_test() -> None:
            ok, detail = self._probe_relay_url(url_edit.text())
            if ok:
                test_lbl.setStyleSheet("color: #2ea043; font-weight: bold;")
                test_lbl.setText(f"Relay reachable: {detail}")
            else:
                test_lbl.setStyleSheet("color: #f85149;")
                test_lbl.setText(f"Could not reach relay: {detail}")

        test_btn.clicked.connect(_on_test)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, dlg)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)

        cmd = self._relay_setup_command(relay_dir)
        run_btn.clicked.connect(lambda: self._run_in_terminal_or_open(cmd))
        copy_btn.clicked.connect(
            lambda: (QApplication.clipboard().setText(cmd), self.statusBar().showMessage("Relay setup commands copied", 3000))
        )
        cf_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://dash.cloudflare.com/sign-up")))
        node_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://nodejs.org/en/download")))

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        cleaned = CollabClient.normalize_target(url_edit.text().strip().rstrip("/"))
        if cleaned.lower().startswith("https://"):
            cleaned = "wss://" + cleaned[8:]
        elif cleaned.lower().startswith("http://"):
            cleaned = "ws://" + cleaned[7:]
        self._collab_relay_url = cleaned
        try:
            p = self._prefs_path()
            data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            data["collab_relay_url"] = cleaned
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass
        self._sync_collab_menu_state()
        self.statusBar().showMessage(
            f"Cloud relay set to {cleaned}" if cleaned else "Cleared cloud relay (using same Wi-Fi / LAN mode)",
            3500,
        )
    def _connect_collab_with(self, host_port: str, room: str, user: str) -> None:
        self._save_collab_prefs(host_port, room, user)
        self.collab.connect_to_target(host_port, room, user, self.editor.toPlainText())

    def _collab_user(self, default: str = "user") -> str:
        return getattr(self, "_last_collab_user", "") or os.environ.get("USER") or os.environ.get("USERNAME") or default

    def _ensure_lan_server(self, port: int) -> bool:
        proc = getattr(self, "_collab_proc", None)
        if proc is not None and proc.poll() is None:
            return True
        srv_script = Path(__file__).resolve().parent / "collab_server.py"
        if not srv_script.is_file():
            QMessageBox.warning(self, "Collab Error", f"Server script not found:\n{srv_script}")
            return False
        kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._collab_proc = subprocess.Popen(
            [sys.executable, str(srv_script), "--host", "0.0.0.0", "--port", str(port)], **kwargs
        )
        self._collab_port = port
        self._sync_collab_menu_state()
        return True

    def _ask_share_project(self) -> bool | None:
        """True = share the folder, False = only this document, None = cancel."""
        if self.current_file is None:
            return False
        from collab_project import find_project_root, scan_project
        root = find_project_root(self.current_file) or self.current_file.parent
        files = scan_project(root)
        others = [r for r in files if (root / r) != self.current_file]
        if not others:
            return False
        size_mb = sum((root / r).stat().st_size for r in files if (root / r).exists()) / 1e6
        preview = ", ".join(others[:6]) + (f", ... (+{len(others) - 6} more)" if len(others) > 6 else "")
        box = QMessageBox(self)
        box.setWindowTitle("Share Project Folder?")
        box.setText(
            f"Share the whole folder '{root.name}' so collaborators can compile?\n\n"
            f"{len(files)} files, {size_mb:.1f} MB: {preview}\n\n"
            "Figures, .bib, styles and other sources are kept in sync both ways. "
            "Build files (.aux, .log, compiled PDF, ...) are not shared."
        )
        proj_btn = box.addButton("Share Folder", QMessageBox.ButtonRole.AcceptRole)
        doc_btn = box.addButton("Only This Document", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(proj_btn)
        box.exec()
        if box.clickedButton() is proj_btn:
            return True
        if box.clickedButton() is doc_btn:
            return False
        return None

    def _start_project_share(self, server_for_sync: str, invite_base: str, user: str) -> tuple[str, str]:
        """Start project sync for the current file's folder. Returns (room, invite)."""
        from collab_project import find_project_root, load_state, new_project_id
        root = find_project_root(self.current_file) or self.current_file.parent
        state = load_state(root)
        project_id = state.get("project") or new_project_id(root)
        rel = self.current_file.relative_to(root).as_posix()
        self._collab_project = {"root": root, "id": project_id, "server": server_for_sync}
        self.project_sync.live_paths = {rel}
        self._collab_followed_rel = rel
        self.project_sync.start(server_for_sync, project_id, root, user)
        room = f"{project_id}/{rel}"
        return room, f"{invite_base.rstrip('/')}/{project_id}/{rel}"

    def collab_one_click_share(self) -> None:
        """Start a collab session and copy a single invite URL/code."""
        from PyQt6.QtWidgets import QApplication
        user = self._collab_user("host")
        relay = CollabClient.normalize_target(getattr(self, "_collab_relay_url", "").strip().rstrip("/"))
        lan_port = getattr(self, "_collab_port", 8765)
        if not relay:
            box = QMessageBox(self)
            box.setWindowTitle("Share Document")
            box.setText(
                "No cloud relay is configured yet.\n\n"
                "Internet sharing uses your own free Cloudflare relay (one-time setup, a few minutes).\n"
                "Without it, sharing only works with people on the same Wi-Fi / LAN."
            )
            setup_btn = box.addButton("Set Up Cloud Relay...", QMessageBox.ButtonRole.AcceptRole)
            lan_btn = box.addButton("Share on LAN Only", QMessageBox.ButtonRole.ActionRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is setup_btn:
                self.collab_set_relay_url()
                if getattr(self, "_collab_relay_url", "").strip():
                    self.collab_one_click_share()
                return
            if box.clickedButton() is not lan_btn:
                return
            if not self._ensure_lan_server(lan_port):
                return

        share_project = self._ask_share_project()
        if share_project is None:
            return
        self.project_sync.stop()
        self._collab_project = None
        lan_ip = self._detect_lan_ip() or "127.0.0.1"
        if relay:
            invite_base, sync_server, doc_target = relay, relay, None
        else:
            invite_base, sync_server = f"{lan_ip}:{lan_port}", f"127.0.0.1:{lan_port}"
            doc_target = f"127.0.0.1:{lan_port}"
        if share_project:
            room, invite = self._start_project_share(sync_server, invite_base, user)
            self.collab.path = room.split("/", 1)[1]
        else:
            room = (self.current_file.name if self.current_file else "paper").replace("/", "_")
            invite = f"{invite_base}/{room}"
            self.collab.path = room
        if relay:
            self._connect_collab_with(invite, room, user)
        else:
            self.collab.connect_to_room("127.0.0.1", lan_port, room, user, self.editor.toPlainText())
            self._save_collab_prefs(doc_target, room, user)
        self._active_collab_invite = invite
        self._sync_collab_menu_state()
        QApplication.clipboard().setText(invite)
        self.statusBar().showMessage(f"Sharing live! Invite copied: {invite}", 5000)
        where = "your 24/7 Cloud Relay" if relay else "this Wi-Fi / LAN only (open TCP port 8765 in your firewall)"
        what = "the project folder and this document" if share_project else "this document"
        QMessageBox.information(
            self,
            "Sharing Live",
            f"Sharing {what} through {where}.\nInvite copied to your clipboard:\n\n  {invite}\n\n"
            "Send it to your collaborator: they paste it into Tools -> Join Shared Session...",
        )

    def collab_one_click_join(self) -> None:
        """Join a shared document or project using a single invite URL/code and display name."""
        from PyQt6.QtWidgets import QApplication, QDialogButtonBox
        clip = (QApplication.clipboard().text() or "").strip()
        clip_norm = CollabClient.normalize_target(clip)
        is_clip_invite = " " not in clip and (CollabClient.is_ws_target(clip_norm) or (":" in clip and "/" in clip))
        last_host = getattr(self, "_last_collab_host", "")
        default_invite = clip if is_clip_invite else (
            last_host if CollabClient.is_ws_target(CollabClient.normalize_target(last_host))
            else f"{last_host}/{getattr(self, '_last_collab_room', '')}".strip("/")
        )
        dlg = QDialog(self)
        dlg.setWindowTitle("Join Shared Session")
        dlg.resize(460, 170)
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("Invite URL or Code (wss://... or host:port/room):", dlg))
        inv_edit = QLineEdit(default_invite, dlg)
        inv_edit.setPlaceholderText("wss://agemacs-collab.your-subdomain.workers.dev/paper-1a2b3c/main.tex")
        lay.addWidget(inv_edit)
        lay.addWidget(QLabel("Your Display Name:", dlg))
        name_edit = QLineEdit(self._collab_user("guest"), dlg)
        lay.addWidget(name_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dlg)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Join")
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        invite = inv_edit.text().strip()
        if not invite:
            return
        chosen_name = name_edit.text().strip() or self._collab_user("guest")
        self.join_invite(invite, user=chosen_name)

    def join_invite(self, raw: str, user: str | None = None) -> None:
        from urllib.parse import unquote, urlparse
        user = user.strip() if user and user.strip() else self._collab_user("guest")
        self._last_collab_user = user
        raw = CollabClient.normalize_target(raw)
        self._active_collab_invite = raw
        if CollabClient.is_ws_target(raw):
            parsed = urlparse(raw)
            room = unquote(parsed.path.strip("/"))
            server = f"{parsed.scheme}://{parsed.netloc}"
            if raw.lower().startswith("https://"):
                server = "wss://" + parsed.netloc
            elif raw.lower().startswith("http://"):
                server = "ws://" + parsed.netloc
        else:
            server, _, room = raw.partition("/")
        room = room or (self.current_file.name if self.current_file else "paper")
        self.project_sync.stop()
        self._collab_project = None
        if "/" in room and not room.endswith("/.project"):
            project_id, rel = room.split("/", 1)
            root = self._choose_project_folder(project_id)
            if root is None:
                return
            self._collab_project = {"root": root, "id": project_id, "server": server}
            self._pending_project_open = {"root": root, "rel": rel, "server": server, "room": room, "user": user}
            self.project_sync.live_paths = {rel}
            self.project_sync.start(server, project_id, root, user)
            self.statusBar().showMessage(f"Collab: downloading project '{project_id}'...", 5000)
            QTimer.singleShot(20000, self._open_pending_project_doc)  # fallback (old relay / slow link)
            return
        self.collab.path = room
        if CollabClient.is_ws_target(server):
            self._connect_collab_with(f"{server}/{room}", room.split("/")[-1], user)
        else:
            self._connect_collab_with(server.strip(), room.strip() or "paper", user)

    def _choose_project_folder(self, project_id: str) -> Path | None:
        from PyQt6.QtWidgets import QFileDialog
        from collab_project import load_state
        default = Path.home() / "agemacs-shared" / project_id
        box = QMessageBox(self)
        box.setWindowTitle("Join Shared Project")
        box.setText(
            f"This invite shares a whole project folder.\n\nFiles will be kept in sync in:\n  {default}\n\n"
            "You can compile there as usual; your changes are sent back to the others."
        )
        ok_btn = box.addButton("Use This Folder", QMessageBox.ButtonRole.AcceptRole)
        other_btn = box.addButton("Choose Folder...", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is ok_btn:
            root = default
        elif box.clickedButton() is other_btn:
            picked = QFileDialog.getExistingDirectory(self, "Folder for the shared project", str(Path.home()))
            if not picked:
                return None
            root = Path(picked)
            st = load_state(root)
            if any(root.iterdir()) and st.get("project") != project_id:
                root = root / project_id  # never mix into an unrelated non-empty folder
        else:
            return None
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "Collab Error", f"Cannot create {root}:\n{exc}")
            return None
        return root

    def _open_pending_project_doc(self) -> None:
        pend = getattr(self, "_pending_project_open", None)
        if not pend:
            return
        self._pending_project_open = None
        from collab_project import safe_local_path
        path = safe_local_path(pend["root"], pend["rel"])
        if path is None:
            return
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")
        self._collab_followed_rel = pend["rel"]
        self.open_file(str(path))
        self.collab.path = pend["rel"]
        server = pend["server"]
        if CollabClient.is_ws_target(server):
            self._connect_collab_with(f"{server}/{pend['room']}", pend["room"], pend["user"])
        else:
            self._connect_collab_with(server, pend["room"], pend["user"])

    def collab_quick_connect(self) -> None:
        """One-click connect using saved collab address/room, or prompt if not saved yet."""
        host_port = getattr(self, "_last_collab_host", "")
        room = getattr(self, "_last_collab_room", "")
        user = getattr(self, "_last_collab_user", "") or os.environ.get("USER") or os.environ.get("USERNAME") or "author"
        if host_port and room:
            self._connect_collab_with(host_port, room, user)
            return
        self.collab_connect_dialog()

    def _detect_lan_ip(self) -> str | None:
        """Return this machine's LAN IPv4 address, if any."""
        try:
            import socket
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect(("8.8.8.8", 80))
                return sock.getsockname()[0]
        except Exception:
            return None
    def collab_host_server(self) -> None:
        proc = getattr(self, "_collab_proc", None)
        if proc is not None and proc.poll() is None:
            lan_ip = self._detect_lan_ip()
            port = getattr(self, "_collab_port", 8765)
            lines = [f"Collab server is already running on port {port}."]
            if lan_ip:
                lines.append(f"Local LAN address: {lan_ip}:{port}")
            QMessageBox.information(self, "Collab Server Running", "\n".join(lines))
            return

        port, ok = QInputDialog.getInt(self, "Host Collab Server", "TCP Port:", 8765, 1024, 65535)
        if not ok:
            return
        srv_script = Path(__file__).resolve().parent / "collab_server.py"
        if not srv_script.is_file():
            QMessageBox.warning(self, "Collab Error", f"Server script not found:\n{srv_script}")
            return
        kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._collab_proc = subprocess.Popen(
            [sys.executable, str(srv_script), "--host", "0.0.0.0", "--port", str(port)],
            **kwargs,
        )
        self._collab_port = port
        lan_ip = self._detect_lan_ip()
        lines = [f"Collab server started on port {port}."]
        lines.append("\n(LAN only. For internet collaboration use Tools -> Set Cloud Relay URL.)")
        if lan_ip:
            lines.append(f"\nSame-Wi-Fi / LAN address:\n  {lan_ip}:{port}")
        lines.append(f"\nConnect yourself to 127.0.0.1:{port} now?")
        ans = QMessageBox.question(
            self,
            "Collab Server Started",
            "\n".join(lines),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        self.statusBar().showMessage(f"Collab server listening on port {port}", 4000)
        if ans == QMessageBox.StandardButton.Yes:
            self._last_collab_host = f"127.0.0.1:{port}"
            self.collab_connect_dialog()

    def collab_stop_server(self) -> None:
        proc = getattr(self, "_collab_proc", None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
            self._collab_proc = None
            self.statusBar().showMessage("Collab server stopped", 3000)
        else:
            self.statusBar().showMessage("No local collab server is running", 3000)
        self._sync_collab_menu_state()

    def collab_connect_dialog(self) -> None:
        default_host = getattr(self, "_last_collab_host", "127.0.0.1:8765") or "127.0.0.1:8765"
        host_port, ok1 = QInputDialog.getText(self, "Collab Host", "Server (host:port):", text=default_host)
        if not ok1 or not host_port.strip():
            return
        default_room = getattr(self, "_last_collab_room", "") or (self.current_file.name if self.current_file else "paper")
        room, ok2 = QInputDialog.getText(self, "Collab Room", "Room name:", text=default_room)
        if not ok2 or not room.strip():
            return
        default_user = getattr(self, "_last_collab_user", "") or os.environ.get("USER") or os.environ.get("USERNAME") or "author"
        user, ok3 = QInputDialog.getText(self, "Collab Name", "Your name:", text=default_user)
        if not ok3 or not user.strip():
            return
        self._connect_collab_with(host_port.strip(), room.strip(), user.strip())

    def _on_local_contents_change(self, pos: int, removed: int, added: int) -> None:
        if self._applying_remote:
            return
        if not self.collab.is_connected():
            return
        added_text = self.editor.toPlainText()[pos : pos + added] if added > 0 else ""
        c = self.editor.textCursor()
        self.collab.send_delta(pos, removed, added_text, c.blockNumber() + 1, c.positionInBlock() + 1)

    def _on_collab_remote_delta(self, pos: int, removed: int, added: str, sender: str, line: int, col: int) -> None:
        self._applying_remote = True
        try:
            doc = self.editor.document()
            c = self.editor.textCursor()
            cur_pos = c.position()
            edit_c = self.editor.textCursor()
            safe_pos = max(0, min(pos, doc.characterCount() - 1))
            edit_c.setPosition(safe_pos)
            if removed > 0:
                edit_c.setPosition(min(safe_pos + removed, doc.characterCount() - 1), edit_c.MoveMode.KeepAnchor)
            edit_c.insertText(added)
            if cur_pos > safe_pos:
                cur_pos = max(safe_pos, cur_pos + len(added) - removed)
            c.setPosition(min(cur_pos, doc.characterCount() - 1))
            self.editor.setTextCursor(c)
        finally:
            self._applying_remote = False
        self.editor.set_remote_cursor(sender, line, col)
        self._note_remote_peer(sender, line, col)
        self.statusBar().showMessage(f"Collab: {sender} @ Ln {line}, Col {col}", 2500)

    def _schedule_collab_cursor(self) -> None:
        if not self._applying_remote and self.collab.is_connected():
            self._collab_cursor_timer.start()

    def _send_collab_cursor(self) -> None:
        if self.collab.is_connected():
            c = self.editor.textCursor()
            self.collab.send_cursor(c.blockNumber() + 1, c.positionInBlock() + 1)
            rel = self._project_rel(self.current_file)
            if rel:
                self.project_sync.send_focus(rel, c.blockNumber() + 1, c.positionInBlock() + 1)

    def _on_collab_remote_cursor(self, sender: str, line: int, col: int) -> None:
        self.editor.set_remote_cursor(sender, line, col)
        self._note_remote_peer(sender, line, col)

    def _schedule_collab_update(self) -> None:
        if not self._applying_remote:
            self._collab_timer.start()

    def _send_collab_update(self) -> None:
        c = self.editor.textCursor()
        self.collab.send_update(self.editor.toPlainText(), c.blockNumber() + 1, c.positionInBlock() + 1)

    def _on_collab_remote_update(self, text: str, sender: str, line: int, col: int) -> None:
        if text == self.editor.toPlainText():
            if sender != "server":
                self.editor.set_remote_cursor(sender, line, col)
                self._note_remote_peer(sender, line, col)
            return
        if sender == "server" and self._project_disk_is_newer(text):
            # The room kept older text from a previous session, but the shared file on disk
            # is newer: publish the file's text instead of overwriting it.
            self._send_collab_update()
            self.statusBar().showMessage("Collab: room updated from the newer shared file", 4000)
            return
        if sender == "server" and self.editor.document().isModified() and self.editor.toPlainText().strip():
            self.split_pane(Qt.Orientation.Horizontal)
            self.panes[-1].setPlainText(text)
            self.statusBar().showMessage("Collab conflict: Server version opened in right pane", 5000)
            return
        self._applying_remote = True
        try:
            c = self.editor.textCursor()
            pos = c.position()
            self.editor.setPlainText(text)
            c.setPosition(min(pos, len(text)))
            self.editor.setTextCursor(c)
        finally:
            self._applying_remote = False
        if sender != "server":
            self.editor.set_remote_cursor(sender, line, col)
            self._note_remote_peer(sender, line, col)
            self.statusBar().showMessage(f"Collab: {sender} @ Ln {line}, Col {col}", 2500)

    # ------------------------------------------------ project collab helpers
    def _project_rel(self, path) -> str | None:
        proj = getattr(self, "_collab_project", None)
        if not proj or path is None or not self.project_sync.is_active():
            return None
        try:
            return Path(path).resolve().relative_to(Path(proj["root"]).resolve()).as_posix()
        except ValueError:
            return None

    def _project_disk_is_newer(self, server_text: str) -> bool:
        """True when the room's stored text predates the latest shared version of this file."""
        rel = self._project_rel(self.current_file)
        if not rel or self.editor.document().isModified():
            return False
        meta = self.project_sync.remote.get(rel) or {}
        if not meta.get("ts") or meta.get("ts", 0) <= self.collab.last_sync_ts:
            return False
        import hashlib
        try:
            disk = self.current_file.read_bytes()
        except OSError:
            return False
        return hashlib.sha256(disk).hexdigest() == meta.get("sha") and disk.decode("utf-8", "replace") != server_text

    def _collab_follow_current_file(self) -> None:
        """In a shared project, keep the live document room on the file being edited."""
        if getattr(self, "_following", False):
            return
        rel = self._project_rel(self.current_file)
        if not rel or rel == self._collab_followed_rel and self.collab.is_connected():
            return
        from collab_project import TEXT_EXT
        if Path(rel).suffix.lower() not in TEXT_EXT:
            return
        self._following = True
        try:
            proj = self._collab_project
            self._collab_followed_rel = rel
            self.project_sync.live_paths.add(rel)
            room = f"{proj['id']}/{rel}"
            server = proj["server"]
            self.collab.path = rel
            self.editor.clear_remote_cursors()
            if CollabClient.is_ws_target(server):
                self.collab.connect_to_target(f"{server}/{room}", room, self._collab_user(), self.editor.toPlainText())
            else:
                host, _, port = server.partition(":")
                self.collab.connect_to_room(host, int(port) if port.isdigit() else 8765, room, self._collab_user(), self.editor.toPlainText())
            self.project_sync.send_focus(rel, 1, 1)
        finally:
            self._following = False

    def _on_project_file_updated(self, rel: str) -> None:
        proj = getattr(self, "_collab_project", None)
        if not proj:
            return
        path = Path(proj["root"]) / rel
        for pane in self._all_editor_panes():
            for i in range(pane.stack.count()):
                ed = pane.stack.widget(i)
                fp = getattr(ed, "_file_path", None)
                if fp and Path(fp).resolve() == path.resolve() and not ed.document().isModified() and rel not in self.project_sync.live_paths:
                    try:
                        ed.setPlainText(path.read_text(encoding="utf-8"))
                        ed.document().setModified(False)
                    except (OSError, UnicodeDecodeError):
                        pass
        self.statusBar().showMessage(f"Collab: received {rel}", 3000)

    def _visible_collaborators(self, users: list) -> list:
        own = {self.collab.cid, self.project_sync.client.cid}
        seen, out = set(), []
        for u in users:
            if u.get("cid") in own or (not u.get("cid") and u.get("name") == self.collab.username):
                continue
            key = u.get("cid") or u.get("name")
            if key in seen:
                continue
            seen.add(key)
            out.append(u)
        return out

    def _on_project_presence(self, users: list) -> None:
        self._proj_users = self._visible_collaborators(users)
        self._refresh_presence()

    def _refresh_presence(self) -> None:
        """Project-room users plus doc-room-only users (e.g. older agemacs clients)."""
        proj = list(getattr(self, "_proj_users", []) if self.project_sync.is_active() else [])
        keys = {u.get("cid") or u.get("name") for u in proj} | {u.get("name") for u in proj}
        for u in getattr(self, "_doc_users", []):
            if (u.get("cid") or u.get("name")) not in keys and u.get("name") not in keys:
                proj.append(u)
        self._collab_users = proj
        self.presence_bar.set_users(proj)

    def _note_remote_peer(self, sender: str, line: int, col: int) -> None:
        """Ensure any active remote sender appears as a clickable collaborator button at the bottom."""
        if not sender or sender == "server":
            return
        users = list(getattr(self, "_doc_users", []))
        rel = self.collab.path or self.collab.room
        for u in users:
            if u.get("name") == sender:
                u["line"] = line
                u["col"] = col
                if rel and not u.get("path"):
                    u["path"] = rel
                break
        else:
            users.append({"cid": "", "name": sender, "path": rel, "line": line, "col": col})
            self.statusBar().showMessage(f"Collab: {sender} connected", 3000)
        self._doc_users = users
        self._refresh_presence()

    def _on_collab_message(self, msg: dict) -> None:
        if msg.get("type") != "presence":
            return
        prev_names = {str(u.get("name")) for u in getattr(self, "_doc_users", []) if u.get("name")}
        users = self._visible_collaborators([u for u in msg.get("users", []) if isinstance(u, dict)])
        names = {u.get("name") for u in users}
        for gone in [n for n in list(self.editor._remote_cursors) if n not in names]:
            self.editor._remote_cursors.pop(gone, None)
        self.editor.viewport().update()
        rel = self.collab.path or self.collab.room
        for u in users:
            u["path"] = rel  # doc-room users are always in this document
        self._doc_users = users
        self._refresh_presence()
        joined = [str(u.get("name")) for u in users if u.get("name") and str(u.get("name")) not in prev_names]
        if joined:
            self.statusBar().showMessage(f"Collab: {', '.join(joined)} connected", 3000)

    def _jump_to_collaborator(self, user: dict) -> None:
        name = str(user.get("name", ""))
        line, col = int(user.get("line") or 1), int(user.get("col") or 1)
        proj = getattr(self, "_collab_project", None)
        rel = str(user.get("path") or "")
        cur_rel = self._project_rel(self.current_file) if proj else (self.collab.path or "")
        if proj and rel and rel != cur_rel:
            target = Path(proj["root"]) / rel
            if target.exists():
                self.open_file(str(target), line=line)
                return
        live = self.editor._remote_cursors.get(name)
        if live:
            line, col = live
        doc = self.editor.document()
        block = doc.findBlockByNumber(max(0, min(line - 1, doc.blockCount() - 1)))
        c = self.editor.textCursor()
        c.setPosition(block.position() + max(0, min(col - 1, block.length() - 1)))
        self.editor.setTextCursor(c)
        self.editor.centerCursor()
        self.editor.setFocus()
        self.statusBar().showMessage(f"Jumped to {name} (Ln {line}, Col {col})", 3000)

    def collab_disconnect_all(self) -> None:
        self.project_sync.stop()
        self._collab_project = None
        self._collab_followed_rel = ""
        self._active_collab_invite = ""
        self.collab.disconnect_room()
        self._doc_users, self._proj_users = [], []
        self.presence_bar.set_users([])
        self._sync_collab_menu_state()

    def _prefs_path(self) -> Path:
        if os.name == "nt":
            base = Path(os.environ.get("APPDATA") or (Path.home() / ".config"))
        else:
            base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
        return base / "agemacs" / "settings.json"

    def _legacy_prefs_path(self) -> Path:
        return Path(__file__).resolve().parent / "settings.json"

    def save_preferences(self) -> None:
        p = self._prefs_path()
        try:
            data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        except (OSError, json.JSONDecodeError):
            data = {}
        data.update({
            "mode": self.editor.mode,
            "theme": self._theme,
            "font_family": self.editor.font().family(),
            "font_size": self.editor.font().pointSize(),
            "pdf_zoom": self._pdf_zoom,
            "keybindings": getattr(self, "_custom_keybindings", {}),
            "show_compile_log": bool(getattr(self, "_show_compile_log", False)),
        })
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data, indent=2), encoding="utf-8")
            self.statusBar().showMessage("Preferences saved to settings.json", 2500)
        except OSError as exc:
            QMessageBox.critical(self, "Error", f"Could not save preferences:\n{exc}")

    def load_preferences(self) -> None:
        p = self._prefs_path()
        if not p.exists():
            legacy = self._legacy_prefs_path()
            if legacy.exists():
                p = legacy
            else:
                return
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(data.get("keybindings"), dict):
            self._custom_keybindings = {str(k): str(v) for k, v in data["keybindings"].items()}
        if data.get("collab_host"):
            self._last_collab_host = str(data["collab_host"])
        if data.get("collab_room"):
            self._last_collab_room = str(data["collab_room"])
        if data.get("collab_user"):
            self._last_collab_user = str(data["collab_user"])
        if data.get("collab_relay_url"):
            self._collab_relay_url = CollabClient.normalize_target(str(data["collab_relay_url"]))
        if data.get("mode") in ("standard", "emacs", "vim"):
            self.editor.set_mode(data["mode"])
        if data.get("theme"):
            self.set_theme(data["theme"])
        if data.get("font_family") and data.get("font_size"):
            font = QFont(data["font_family"], int(data["font_size"]))
            for pane in self.panes:
                pane.set_editor_font(font)
        elif data.get("font_size"):
            font = QFont(self.editor.font())
            font.setPointSize(int(data["font_size"]))
            for pane in self.panes:
                pane.set_editor_font(font)
        if data.get("pdf_zoom"):
            self._pdf_zoom = max(0.3, min(3.0, float(data["pdf_zoom"])))
            if hasattr(self.pdf_preview, "zoom_label"):
                self.pdf_preview.zoom_label.setText(f"{int(round(self._pdf_zoom * 100))}%")
        if isinstance(data.get("show_compile_log"), bool):
            self.toggle_tex_log_panel(data["show_compile_log"], remember=False)
        if hasattr(self, "_keybinding_registry"):
            self._apply_all_keybindings()
        self._session_file = data.get("last_file")
        self._session_line = data.get("last_line")
        self._recent_files = data.get("recent_files", [])
        self._refresh_recent_menu()
        self._sync_collab_menu_state()

    def _confirm_discard(self) -> bool:
        if not self.editor.document().isModified():
            return True
        reply = QMessageBox.question(
            self,
            "Unsaved Changes",
            "You have unsaved changes. Discard them?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        return reply == QMessageBox.StandardButton.Yes

    def vim_quit(self, save: bool = False) -> None:
        if save and not self.save_file():
            return
        has_extra = (
            len(self.panes) > 1
            or not self.pdf_preview.isHidden()
            or not self.md_preview.isHidden()
            or any(t.isVisible() for t in self.findChildren(TerminalPane))
        )
        if has_extra:
            self.close_current_pane()
        else:
            self.close()

    def closeEvent(self, event) -> None:
        if self._confirm_discard():
            self.collab_stop_server()
            try:
                p = self._prefs_path()
                data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            except (OSError, json.JSONDecodeError):
                data = {}
            data["mode"] = self.editor.mode
            data["theme"] = self._theme
            data["font_family"] = self.editor.font().family()
            data["font_size"] = self.editor.font().pointSize()
            data["pdf_zoom"] = self._pdf_zoom
            data["recent_files"] = self._recent_files
            if self.current_file:
                data["last_file"] = str(self.current_file)
                data["last_line"] = self.editor.textCursor().blockNumber() + 1
            try:
                p = self._prefs_path()
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(data, indent=2), encoding="utf-8")
            except OSError:
                pass
            event.accept()
        else:
            event.ignore()
