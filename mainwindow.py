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
from PyQt6.QtGui import QAction, QFileSystemModel, QFont, QKeySequence, QPixmap, QShortcut, QTextDocument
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
    QToolBar,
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
from preview_pane import LivePreviewMixin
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

        self.md_preview = QTextEdit()
        self.md_preview.hide()
        self._md_theme = "light"
        self._current_preview_source: Path | None = None
        self.splitter.addWidget(self.md_preview)

        self.pdf_preview = PdfViewerPane(self)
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
        self._setup_toolbar()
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
        self.act_toggle_mode.triggered.connect(self.editor.toggle_mode)
        mode_menu.addAction(self.act_toggle_mode)
        mode_menu.addSeparator()
        self._mode_actions: dict[str, QAction] = {}
        for m_key, m_label in (("standard", "Standard"), ("emacs", "Emacs"), ("vim", "Vim")):
            act_m = QAction(m_label, self)
            act_m.setCheckable(True)
            act_m.setChecked(m_key == "emacs")
            act_m.triggered.connect(lambda _c=False, mk=m_key: self.editor.set_mode(mk))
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

        self.act_toolbar = QAction("Show &Toolbar", self)
        self.act_toolbar.setCheckable(True)
        self.act_toolbar.setChecked(True)
        self.act_toolbar.triggered.connect(self.toggle_toolbar)
        view_menu.addAction(self.act_toolbar)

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
        tools_menu.addAction(act_run_cmd)
        tools_menu.addAction(self.act_term)
        tools_menu.addAction(act_keybindings)
        tools_menu.addSeparator()
        act_collab_share = QAction("1-Click &Share Document", self)
        act_collab_share.setStatusTip("Start live/cloud sharing and copy invite URL/code to clipboard")
        act_collab_share.triggered.connect(self.collab_one_click_share)
        tools_menu.addAction(act_collab_share)
        self.act_collab_share = act_collab_share

        act_collab_join = QAction("1-Click &Join Session...", self)
        act_collab_join.setStatusTip("Join a shared document using an invite URL (wss://) or code")
        act_collab_join.triggered.connect(self.collab_one_click_join)
        tools_menu.addAction(act_collab_join)
        self.act_collab_join = act_collab_join

        act_collab_relay = QAction("Set Cloud &Relay URL (wss://)...", self)
        act_collab_relay.setStatusTip("Configure your 24/7 Cloudflare Worker URL for Tailscale-free collab")
        act_collab_relay.triggered.connect(self.collab_set_relay_url)
        tools_menu.addAction(act_collab_relay)

        tools_menu.addSeparator()

        act_collab_setup = QAction("Collab &Setup (Tailscale)...", self)
        act_collab_setup.triggered.connect(self.collab_tailscale_setup)
        tools_menu.addAction(act_collab_setup)

        act_collab_quick = QAction("&Quick Connect Collab", self)
        act_collab_quick.triggered.connect(self.collab_quick_connect)
        tools_menu.addAction(act_collab_quick)

        act_collab_host = QAction("&Host Collab Server...", self)
        act_collab_host.triggered.connect(self.collab_host_server)
        tools_menu.addAction(act_collab_host)

        act_collab_stop = QAction("&Stop Collab Server", self)
        act_collab_stop.triggered.connect(self.collab_stop_server)
        tools_menu.addAction(act_collab_stop)

        act_collab_conn = QAction("&Connect to Collab Room...", self)
        act_collab_conn.triggered.connect(self.collab_connect_dialog)
        tools_menu.addAction(act_collab_conn)

        act_collab_disc = QAction("&Disconnect Collab", self)
        act_collab_disc.triggered.connect(self.collab.disconnect_room)
        tools_menu.addAction(act_collab_disc)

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

    def toggle_tex_log_panel(self, checked: bool) -> None:
        self.tex_log_list.setVisible(checked)
        self.act_tex_log.setChecked(checked)

    def _setup_toolbar(self) -> None:
        tb = QToolBar("Main Toolbar", self)
        tb.setObjectName("MainToolbar")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.main_toolbar = tb
        mb = self.menuBar()
        if mb.isNativeMenuBar() and sys.platform == "darwin":
            # macOS global menu bar cannot host widgets: keep a regular toolbar row.
            self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)
        else:
            # Single top row: menus on the left, quick-action buttons on the right.
            tb.setStyleSheet("QToolBar { border: none; }")
            mb.setCornerWidget(tb, Qt.Corner.TopRightCorner)
            self._tb_in_menubar = True

        items = [
            ("New", self.act_new),
            ("Open", self.act_open),
            ("Save", self.act_save),
            None,
            ("Share", self.act_collab_share),
            ("Join", self.act_collab_join),
            None,
            ("Undo", self.act_undo),
            ("Redo", self.act_redo),
            ("Find", self.act_find),
            ("Symbols", self.act_symbol_outline),
            None,
            ("Files", self.act_proj_tree),
            ("Outline", self.act_tex_outline),
            ("Preview", self.act_md_preview),
            None,
            ("Compile", self.act_tex_compile),
            ("PDF", self.act_toggle_pdf),
            ("Equation", self.act_eq_prev),
            None,
            ("Terminal", self.act_term),
            ("Palette", self.act_cmd_palette),
        ]
        self._tb_actions: dict[str, QAction] = {}
        for entry in items:
            if entry is None:
                tb.addSeparator()
            else:
                text, act = entry
                btn_act = tb.addAction(text)
                btn_act.setToolTip(f"{act.text().replace('&', '')} ({act.shortcut().toString()})" if act.shortcut().toString() else act.text().replace("&", ""))
                btn_act.setCheckable(act.isCheckable())
                if act.isCheckable():
                    btn_act.setChecked(act.isChecked())
                    act.toggled.connect(btn_act.setChecked)
                btn_act.triggered.connect(act.trigger)
                self._tb_actions[text] = btn_act

        if getattr(self, "_tb_in_menubar", False):
            self._setup_toolbar_overflow(tb)

    def _setup_toolbar_overflow(self, tb: QToolBar) -> None:
        """Buttons that do not fit beside the menus go into a "»" dropdown."""
        from PyQt6.QtCore import QObject
        from PyQt6.QtWidgets import QMenu, QToolButton

        self._tb_hidden: list[QAction] = []
        menu = QMenu(self)
        btn = QToolButton(tb)
        btn.setText("»")
        btn.setToolTip("More actions")
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        btn.setMenu(menu)
        self._tb_overflow_act = tb.addWidget(btn)
        self._tb_overflow_act.setVisible(False)

        def fill_menu() -> None:
            menu.clear()
            for a in self._tb_hidden:
                if a.isSeparator():
                    if menu.actions() and not menu.actions()[-1].isSeparator():
                        menu.addSeparator()
                    continue
                proxy = menu.addAction(a.text())
                proxy.setEnabled(a.isEnabled())
                proxy.setCheckable(a.isCheckable())
                proxy.setChecked(a.isChecked())
                proxy.setToolTip(a.toolTip())
                proxy.triggered.connect(a.trigger)

        menu.aboutToShow.connect(fill_menu)

        class _Fit(QObject):
            def eventFilter(_self, obj, ev) -> bool:  # noqa: N805
                if ev.type() == QEvent.Type.Resize:
                    QTimer.singleShot(0, self._fit_toolbar_in_menubar)
                return False

        self._tb_fit_filter = _Fit(self)
        self.menuBar().installEventFilter(self._tb_fit_filter)

    def _fit_toolbar_in_menubar(self) -> None:
        tb = getattr(self, "main_toolbar", None)
        if tb is None or not getattr(self, "_tb_in_menubar", False):
            return
        mb = self.menuBar()
        fm = mb.fontMetrics()
        menus_w = sum(fm.horizontalAdvance(a.text().replace("&", "")) + 22 for a in mb.actions() if a.isVisible())
        avail = mb.width() - menus_w - 12
        acts = [a for a in tb.actions() if a is not self._tb_overflow_act]
        for a in acts:
            a.setVisible(True)
        widths = []
        for a in acts:
            w = tb.widgetForAction(a)
            widths.append(9 if a.isSeparator() else (w.sizeHint().width() if w else 60) + 4)
        more_w = 32
        self._tb_hidden = []
        if sum(widths) + 16 > avail:
            used, cut = 16 + more_w, len(acts)
            for i, w in enumerate(widths):
                if used + w > avail:
                    cut = i
                    break
                used += w
            while cut > 0 and acts[cut - 1].isSeparator():
                cut -= 1
            self._tb_hidden = acts[cut:]
            for a in self._tb_hidden:
                a.setVisible(False)
        self._tb_overflow_act.setVisible(bool(self._tb_hidden))
        tb.adjustSize()
        mb.setCornerWidget(tb, Qt.Corner.TopRightCorner)  # relayout the menu bar
        tb.show() if self.act_toolbar.isChecked() and mb.isVisible() else None

    def _sync_toolbar_context(self) -> None:
        tb_map = getattr(self, "_tb_actions", {})
        if not tb_map:
            return
        ext = self.current_file.suffix.lower() if self.current_file else ""
        comp_act = tb_map.get("Compile")
        pdf_act = tb_map.get("PDF")
        eq_act = tb_map.get("Equation")
        if ext == ".py":
            if comp_act:
                comp_act.setText("Run")
            if pdf_act:
                pdf_act.setEnabled(False)
            if eq_act:
                eq_act.setEnabled(False)
        elif ext in (".md", ".markdown", ".html", ".htm", ".csv", ".tsv", ".json", ".xyz"):
            if comp_act:
                comp_act.setText("Preview")
            if pdf_act:
                pdf_act.setEnabled(False)
            if eq_act:
                eq_act.setEnabled(False)
        else:
            if comp_act:
                comp_act.setText("Compile")
            if pdf_act:
                pdf_act.setEnabled(True)
            if eq_act:
                eq_act.setEnabled(True)

    def toggle_toolbar(self, checked: bool) -> None:
        if hasattr(self, "main_toolbar"):
            self.main_toolbar.setVisible(checked)
        if hasattr(self, "act_toolbar") and self.act_toolbar.isChecked() != checked:
            self.act_toolbar.setChecked(checked)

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
        self.mode_button.clicked.connect(self.editor.toggle_mode)

        self.collab_button = QPushButton("Collab: Off")
        self.collab_button.setFlat(True)
        self.collab_button.setToolTip("Click for Collab connection info or Quick Connect")
        self.collab_button.clicked.connect(self.show_collab_info_dialog)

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
        """Keep the PDF and Markdown preview panes synchronized with the active file."""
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

    def _on_app_focus_changed(self, _old, new) -> None:
        if isinstance(new, CodeEditor):
            self.editor = new
            if hasattr(self, "find_bar"):
                self.find_bar.editor = new
            self._sync_panes_list()
            if hasattr(self, "pos_label"):
                self._update_cursor_status()
            self._update_title()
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
        total = max(800, self.splitter.width() or self.width())
        tree_w = self.file_tree.width() or 200 if not self.file_tree.isHidden() else 0
        out_w = self.outline_list.width() or 200 if not self.outline_list.isHidden() else 0
        rem = max(400, total - tree_w - out_w)
        half = rem // 2
        sizes: list[int] = []
        for i in range(self.splitter.count()):
            w = self.splitter.widget(i)
            if w is self.file_tree:
                sizes.append(tree_w)
            elif w is self.outline_list:
                sizes.append(out_w)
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
        new_ed.highlighter = AgyHighlighter(new_ed.document())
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

    def _on_mode_changed(self, mode: str) -> None:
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

    def set_theme(self, theme_name: str) -> None:
        self._theme = theme_name
        self.editor.set_theme(theme_name)
        for p in self.panes:
            p.set_theme(theme_name)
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
        if theme_name == "light":
            if app is not None:
                app.setStyleSheet("")
            self.setStyleSheet("")
            if hasattr(self, "main_toolbar"):
                self.main_toolbar.setStyleSheet(
                    "QToolBar { background-color: #f6f8fa; color: #1f2328; border: none; spacing: 4px; padding: 2px 6px; }"
                    "QToolBar::separator { background-color: #d0d7de; width: 1px; margin: 4px 4px; }"
                    "QToolButton { background-color: transparent; color: #1f2328; padding: 3px 8px; border-radius: 3px; font-size: 11px; }"
                    "QToolButton:hover { background-color: #eaeef2; }"
                    "QToolButton:pressed { background-color: #dde3e9; }"
                    "QToolButton:checked { background-color: #1f6feb; color: #ffffff; }"
                    "QToolButton:disabled { color: #8c959f; }"
                )
            self.emacs_hint_bar.setStyleSheet(
                "background-color: #eef2ff; color: #1e293b; border-top: 1px solid #cbd5e1; font-size: 11px;"
            )
        elif theme_name == "high_contrast":
            hc_qss = (
                "QMainWindow, QDialog, QMessageBox, QInputDialog, QWidget { background-color: #000000; color: #ffffff; }"
                "QMenuBar, QStatusBar { background-color: #000000; color: #ffffff; }"
                "QMenuBar::item { background: transparent; color: #ffffff; padding: 4px 8px; }"
                "QMenuBar::item:selected, QMenu::item:selected { background-color: #005f87; color: #ffffff; }"
                "QMenu { background-color: #000000; color: #ffffff; border: 1px solid #00e5ff; }"
                "QPushButton { background-color: #111111; color: #ffffff; border: 1px solid #00e5ff; padding: 4px 10px; border-radius: 3px; }"
                "QPushButton:hover { background-color: #005f87; }"
                "QLabel, QCheckBox, QRadioButton { color: #ffffff; background: transparent; }"
                "QLineEdit, QTextEdit, QPlainTextEdit, QComboBox { background-color: #000000; color: #ffffff; border: 1px solid #00e5ff; selection-background-color: #005f87; selection-color: #ffffff; padding: 2px; }"
                "QTreeView, QListWidget, QAbstractItemView { background-color: #000000; color: #ffffff; border: 1px solid #00e5ff; selection-background-color: #005f87; selection-color: #ffffff; }"
                "QTreeView::item:selected, QListWidget::item:selected { background-color: #005f87; color: #ffffff; }"
                "QTabBar::tab { background-color: #0a0a0a; color: #cccccc; padding: 4px 10px; border: 1px solid #00e5ff; }"
                "QTabBar::tab:selected { background-color: #005f87; color: #ffffff; }"
                "QHeaderView::section { background-color: #000000; color: #ffffff; border: 1px solid #00e5ff; padding: 3px; }"
                "QToolTip { background-color: #000000; color: #ffffff; border: 1px solid #00e5ff; }"
            )
            if app is not None:
                app.setStyleSheet(hc_qss)
            self.setStyleSheet(hc_qss)
            if hasattr(self, "main_toolbar"):
                self.main_toolbar.setStyleSheet(
                    "QToolBar { background-color: #000000; color: #ffffff; border: none; spacing: 4px; padding: 2px 6px; }"
                    "QToolBar::separator { background-color: #00e5ff; width: 1px; margin: 4px 4px; }"
                    "QToolButton { background-color: transparent; color: #ffffff; padding: 3px 8px; border-radius: 3px; font-size: 11px; }"
                    "QToolButton:hover { background-color: #005f87; color: #ffffff; }"
                    "QToolButton:pressed { background-color: #0077a8; }"
                    "QToolButton:checked { background-color: #005f87; color: #ffffff; border: 1px solid #00e5ff; }"
                    "QToolButton:disabled { color: #7f7f7f; }"
                )
            self.emacs_hint_bar.setStyleSheet(
                "background-color: #0a0a0a; color: #00e5ff; border-top: 1px solid #00e5ff; font-size: 11px; font-weight: bold;"
            )
        else:  # dark, dracula, nord, solarized_dark, gruvbox_dark
            dark_qss = (
                "QMainWindow, QDialog, QMessageBox, QInputDialog, QWidget { background-color: #181825; color: #cdd6f4; }"
                "QMenuBar, QStatusBar { background-color: #181825; color: #cdd6f4; }"
                "QMenuBar::item { background: transparent; color: #cdd6f4; padding: 4px 8px; }"
                "QMenuBar::item:selected, QMenu::item:selected { background-color: #313244; color: #ffffff; }"
                "QMenu { background-color: #1e1e2e; color: #cdd6f4; border: 1px solid #45475a; }"
                "QMenu::item:disabled { color: #6c7086; }"
                "QPushButton { background-color: #313244; color: #cdd6f4; border: 1px solid #45475a; padding: 4px 10px; border-radius: 3px; }"
                "QPushButton:hover { background-color: #45475a; color: #ffffff; }"
                "QLabel, QCheckBox, QRadioButton { color: #cdd6f4; background: transparent; }"
                "QLineEdit, QTextEdit, QPlainTextEdit, QComboBox { background-color: #313244; color: #cdd6f4; border: 1px solid #45475a; selection-background-color: #585b70; selection-color: #ffffff; padding: 2px; }"
                "QComboBox QAbstractItemView { background-color: #1e1e2e; color: #cdd6f4; selection-background-color: #45475a; selection-color: #ffffff; }"
                "QTreeView, QListWidget, QAbstractItemView { background-color: #1e1e2e; color: #cdd6f4; border: 1px solid #313244; selection-background-color: #45475a; selection-color: #ffffff; }"
                "QTreeView::item:selected, QListWidget::item:selected { background-color: #45475a; color: #ffffff; }"
                "QTreeView::item:hover, QListWidget::item:hover { background-color: #313244; color: #ffffff; }"
                "QTabBar::tab { background-color: #181825; color: #a6adc8; padding: 4px 10px; border: 1px solid #313244; }"
                "QTabBar::tab:selected { background-color: #313244; color: #ffffff; }"
                "QHeaderView::section { background-color: #181825; color: #cdd6f4; border: 1px solid #313244; padding: 3px; }"
                "QToolTip { background-color: #1e1e2e; color: #cdd6f4; border: 1px solid #45475a; }"
            )
            if app is not None:
                app.setStyleSheet(dark_qss)
            self.setStyleSheet(dark_qss)
            if hasattr(self, "main_toolbar"):
                self.main_toolbar.setStyleSheet(
                    "QToolBar { background-color: #181825; color: #cdd6f4; border: none; spacing: 4px; padding: 2px 6px; }"
                    "QToolBar::separator { background-color: #45475a; width: 1px; margin: 4px 4px; }"
                    "QToolButton { background-color: transparent; color: #cdd6f4; padding: 3px 8px; border-radius: 3px; font-size: 11px; }"
                    "QToolButton:hover { background-color: #313244; color: #ffffff; }"
                    "QToolButton:pressed { background-color: #45475a; }"
                    "QToolButton:checked { background-color: #1f6feb; color: #ffffff; }"
                    "QToolButton:disabled { color: #6c7086; }"
                )
            self.emacs_hint_bar.setStyleSheet(
                "background-color: #11111b; color: #a6e3a1; border-top: 1px solid #313244; font-size: 11px;"
            )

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
        new_ed.highlighter = AgyHighlighter(new_ed.document())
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
        elif ext == ".py" and self.current_file:
            if self.save_file():
                self._on_minibuffer_run(f'"{sys.executable}" "{self.current_file.name}"')
        elif ext in (".md", ".html", ".htm", ".csv", ".tsv", ".json", ".xyz"):
            self.toggle_markdown_preview(True)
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

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.ShortcutOverride:
            mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
            if mods == Qt.KeyboardModifier.ControlModifier and (
                event.key() in (
                    Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down,
                    Qt.Key.Key_Tab, Qt.Key.Key_Return, Qt.Key.Key_Enter,
                )
                or (self.editor.mode == "emacs" and event.key() == Qt.Key.Key_X)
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
                    if self.current_file and self.current_file.suffix.lower() in (".md", ".markdown", ".html", ".htm", ".csv", ".tsv", ".json", ".xyz"):
                        self.toggle_markdown_preview(self.md_preview.isHidden())
                    else:
                        self.tex_compile_and_view()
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
        dlg = CommandPaletteDialog(commands, self)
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
        if snippet:
            src_text = (
                src.read_text(encoding="utf-8", errors="ignore")
                if (src is not None and src.exists() and (not self.current_file or src.resolve() != self.current_file.resolve()))
                else self.editor.toPlainText()
            )
            needle = snippet[:40].strip()
            for idx, ln in enumerate(src_text.splitlines(), start=1):
                if needle and needle in ln:
                    target_line = idx
                    break
        self._ensure_source_pane_for_visual_jump(src, line_num=target_line)
        msg = f"Source -> Line {target_line}" if target_line else "Switched to source pane"
        self.statusBar().showMessage(msg, 2000)

    def toggle_zen_mode(self, checked: bool) -> None:
        self.menuBar().setVisible(not checked)
        self.statusBar().setVisible(not checked)
        if hasattr(self, "main_toolbar"):
            self.main_toolbar.setVisible(False if checked else self.act_toolbar.isChecked())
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
        new_ed.highlighter = AgyHighlighter(new_ed.document())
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
                res = subprocess.run(["vale", "--output=JSON", str(self.current_file)], capture_output=True, text=True, timeout=15)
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
                res = subprocess.run(["proselint", str(self.current_file)], capture_output=True, text=True, timeout=15)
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

    def run_command_minibuffer(self) -> None:
        self.minibuffer.ask("Run:", "", self._on_minibuffer_run)

    def _on_minibuffer_run(self, cmd: str) -> None:
        cwd = str(self.current_file.parent) if self.current_file else str(Path.cwd())
        try:
            res = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True, timeout=15)
            output = (res.stdout or "") + (res.stderr or "")
            if not output.strip():
                self.statusBar().showMessage(f"Command exited ({res.returncode}): {cmd}", 3000)
            else:
                if len(self.panes) == 1:
                    self.split_pane(Qt.Orientation.Vertical)
                out_pane = self.panes[-1]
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
            new_ed.highlighter = AgyHighlighter(new_ed.document())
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
        if self.file_watcher.files():
            self.file_watcher.removePaths(self.file_watcher.files())
        if p.exists():
            self.file_watcher.addPath(str(p))
        self.editor.setFocus()
        self.statusBar().showMessage(f"Opened {p.name}", 2500)

    def _on_external_file_changed(self, path: str) -> None:
        if getattr(self, "_saving_self", False):
            return
        p = Path(path)
        if not p.exists() or self.editor.document().isModified():
            return
        try:
            new_text = p.read_text(encoding="utf-8")
            if new_text == self.editor.toPlainText():
                return
            pos = self.editor.textCursor().position()
            vpos = self.editor.verticalScrollBar().value()
            self.editor.setPlainText(new_text)
            c = self.editor.textCursor()
            c.setPosition(min(pos, len(new_text)))
            self.editor.setTextCursor(c)
            self.editor.verticalScrollBar().setValue(vpos)
            self.editor.document().setModified(False)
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
        self._saving_self = True
        try:
            self.current_file.write_text(self.editor.toPlainText(), encoding="utf-8")
        except OSError as exc:
            self._saving_self = False
            QMessageBox.critical(self, "Error", f"Could not save file:\n{exc}")
            return False
        QTimer.singleShot(300, lambda: setattr(self, "_saving_self", False))
        self.editor.document().setModified(False)
        self._update_title()
        self.statusBar().showMessage(f"Saved {self.current_file.name}", 2500)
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

    def _find_tailscale_bin(self) -> str | None:
        ts_bin = shutil.which("tailscale")
        if ts_bin:
            return ts_bin
        if sys.platform == "win32":
            for cand in (
                Path(r"C:\Program Files\Tailscale\tailscale.exe"),
                Path(r"C:\Program Files (x86)\Tailscale\tailscale.exe"),
            ):
                if cand.is_file():
                    return str(cand)
        elif sys.platform == "darwin":
            cand = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
            if cand.is_file():
                return str(cand)
        return None

    def _run_in_terminal_or_open(self, cmd: str, track_collab_term: bool = False) -> None:
        if sys.platform == "win32":
            subprocess.Popen(["cmd", "/k", cmd])
            return
        term = self.open_terminal_pane()
        if track_collab_term:
            self._collab_setup_term = term
        QTimer.singleShot(300, lambda: term._write_bytes((cmd + "\n").encode("utf-8")))

    def collab_tailscale_setup(self) -> None:
        """Check Tailscale installation and login state; install or sign in if needed."""
        ts_bin = self._find_tailscale_bin()
        if not ts_bin:
            reply = QMessageBox.question(
                self,
                "Install Tailscale",
                "Tailscale is not installed on this computer.\n"
                "Tailscale is required for encrypted, zero-config internet collaboration.\n\n"
                "Do you want to install Tailscale now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
            if sys.platform == "win32":
                if shutil.which("winget"):
                    self._run_in_terminal_or_open(
                        "winget install -e --id Tailscale.Tailscale --accept-source-agreements --accept-package-agreements"
                    )
                    QMessageBox.information(
                        self,
                        "Installing Tailscale",
                        "Tailscale installation started in the terminal below.\n"
                        "Once finished, sign in via the Tailscale tray icon, then click Tools -> Quick Connect Collab.",
                    )
                else:
                    from PyQt6.QtCore import QUrl
                    from PyQt6.QtGui import QDesktopServices
                    QDesktopServices.openUrl(QUrl("https://tailscale.com/download/windows"))
            elif sys.platform == "darwin":
                if shutil.which("brew"):
                    self._run_in_terminal_or_open("brew install --cask tailscale && open -a Tailscale")
                else:
                    from PyQt6.QtCore import QUrl
                    from PyQt6.QtGui import QDesktopServices
                    QDesktopServices.openUrl(QUrl("https://tailscale.com/download/mac"))
            else:
                self._run_in_terminal_or_open(
                    "echo 'Installing Tailscale and signing in (this pane closes once connected)...' && curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up && exit",
                    track_collab_term=True,
                )
            return

        ts_ip, _ = self._detect_collab_ips()
        if ts_ip:
            QMessageBox.information(
                self,
                "Tailscale Ready",
                f"Tailscale is installed and connected!\n\nYour Tailscale IP: {ts_ip}\n\n"
                "You can now use Tools -> Host Collab Server... or Tools -> Quick Connect Collab.",
            )
            return

        reply = QMessageBox.question(
            self,
            "Sign in to Tailscale",
            "Tailscale is installed, but not connected yet.\n\nDo you want to sign in / connect Tailscale now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        if sys.platform == "win32":
            gui = Path(r"C:\Program Files\Tailscale\tailscale-ipn.exe")
            if gui.is_file():
                subprocess.Popen([str(gui)])
            self._run_in_terminal_or_open(f'"{ts_bin}" up && exit')
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", "Tailscale"])
        else:
            self._run_in_terminal_or_open(
                "echo 'Enter your password and open the login URL below. This pane closes once connected.' && sudo tailscale up && exit",
                track_collab_term=True,
            )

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
        else:
            self.collab_button.setText("Collab: Off")
            self.collab_button.setStyleSheet("")
            self.collab_button.setToolTip("Click for Collab connection info or Quick Connect")
            if hasattr(self, "editor"):
                self.editor.clear_remote_cursors()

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
            ts_ip, lan_ip = self._detect_collab_ips()
            port = getattr(self, "_collab_port", 8765)
            share_host = f"{ts_ip}:{port}" if ts_ip and host_port.startswith(("127.0.0.1", "localhost")) else host_port
            info_lines = [
                "Status: Connected",
                f"Server (host:port): {host_port}",
                f"Room: {self.collab.room}",
                f"Your name: {self.collab.username}",
            ]
            if ts_ip:
                info_lines.append(f"Your Tailscale IP: {ts_ip}:{port}")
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

    def collab_set_relay_url(self) -> None:
        cur = getattr(self, "_collab_relay_url", "")
        url, ok = QInputDialog.getText(
            self,
            "Set Cloud Collab Relay URL",
            "Enter your Cloudflare Worker / WebSocket relay URL\n(e.g. wss://agemacs-collab.yourname.workers.dev)\nLeave empty to use local Tailscale/LAN mode:",
            text=cur,
        )
        if not ok:
            return
        cleaned = url.strip().rstrip("/")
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
        self.statusBar().showMessage(
            f"Cloud relay set to {cleaned}" if cleaned else "Cleared cloud relay (using local/Tailscale mode)",
            3500,
        )

    def _connect_collab_with(self, host_port: str, room: str, user: str) -> None:
        self._save_collab_prefs(host_port, room, user)
        self.collab.connect_to_target(host_port, room, user, self.editor.toPlainText())

    def collab_one_click_share(self) -> None:
        """Start collab session and copy a single invite code/URL in 1 click."""
        from PyQt6.QtWidgets import QApplication
        room = (self.current_file.name if self.current_file else "paper").replace("/", "_")
        user = getattr(self, "_last_collab_user", "") or os.environ.get("USER") or os.environ.get("USERNAME") or "host"
        relay = getattr(self, "_collab_relay_url", "").strip().rstrip("/")
        if relay:
            invite = f"{relay}/{room}"
            self._connect_collab_with(invite, room, user)
            QApplication.clipboard().setText(invite)
            self.statusBar().showMessage(f"Cloud share live! Invite copied: {invite}", 5000)
            QMessageBox.information(
                self,
                "1-Click Cloud Share Live",
                f"Session is live on your 24/7 Cloud Relay and invite URL is copied:\n\n"
                f"  {invite}\n\n"
                f"Send this URL to your collaborator — they just click 'Join' in agemacs (no Tailscale needed!).",
            )
            return

        port = getattr(self, "_collab_port", 8765)
        proc = getattr(self, "_collab_proc", None)
        if proc is None or proc.poll() is not None:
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

        room = (self.current_file.name if self.current_file else "paper").replace("/", "_")
        user = getattr(self, "_last_collab_user", "") or os.environ.get("USER") or os.environ.get("USERNAME") or "host"
        # Connect host locally (preserve Tailscale/LAN IP for sharing)
        self.collab.connect_to_room("127.0.0.1", port, room, user, self.editor.toPlainText())
        self._last_collab_host = f"127.0.0.1:{port}"
        self._last_collab_room = room
        self._last_collab_user = user

        ts_ip, lan_ip = self._detect_collab_ips()
        if not ts_ip:
            setup_ans = QMessageBox.question(
                self,
                "First-Time Internet Setup (Tailscale)",
                "Tailscale is not connected yet, so this share would only work on the same Wi-Fi/LAN.\n\n"
                "Do you want to set up / sign in to Tailscale now for internet sharing?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if setup_ans == QMessageBox.StandardButton.Yes:
                self.collab_tailscale_setup()
                return
        share_ip = ts_ip or lan_ip or "127.0.0.1"
        invite = f"{share_ip}:{port}/{room}"
        QApplication.clipboard().setText(invite)
        self.statusBar().showMessage(f"Sharing live! Invite copied: {invite}", 5000)

        note = (
            "Over-the-internet via Tailscale."
            if ts_ip
            else "Same Wi-Fi / LAN only (for internet, run Tools -> Collab Setup (Tailscale)...)."
        )
        QMessageBox.information(
            self,
            "1-Click Share Live",
            f"Session is live and invite code is copied to your clipboard:\n\n"
            f"  {invite}\n\n"
            f"({note})\n"
            f"Send this code to your collaborator — they just click 'Join' in agemacs.",
        )

    def collab_one_click_join(self) -> None:
        """Join a shared session using a single invite URL/code, auto-filled from clipboard."""
        from PyQt6.QtWidgets import QApplication
        clip = (QApplication.clipboard().text() or "").strip()
        is_clip_invite = (
            self.collab.is_ws_target(clip) or (":" in clip and "/" in clip and " " not in clip)
        )
        default_invite = clip if is_clip_invite else (
            getattr(self, "_last_collab_host", "")
            if self.collab.is_ws_target(getattr(self, "_last_collab_host", ""))
            else f"{getattr(self, '_last_collab_host', '')}/{getattr(self, '_last_collab_room', '')}".strip("/")
        )
        invite, ok = QInputDialog.getText(
            self,
            "1-Click Join Session",
            "Paste Invite URL or Code (wss://... or host:port/room):",
            text=default_invite,
        )
        if not ok or not invite.strip():
            return
        raw = invite.strip()
        user = getattr(self, "_last_collab_user", "") or os.environ.get("USER") or os.environ.get("USERNAME") or "guest"
        if self.collab.is_ws_target(raw):
            # Extract room name from URL path (e.g. wss://worker.dev/paper -> room='paper')
            from urllib.parse import urlparse
            parsed = urlparse(raw)
            room = parsed.path.strip("/").split("/")[-1] if parsed.path.strip("/") else (
                self.current_file.name if self.current_file else "paper"
            )
            self._connect_collab_with(raw, room, user)
            return

        if "/" in raw:
            host_port, _, room = raw.partition("/")
        else:
            host_port, room = raw, (self.current_file.name if self.current_file else "paper")
        host_only = host_port.strip().partition(":")[0]
        if host_only.startswith("100.") and not self._detect_collab_ips()[0]:
            self._save_collab_prefs(host_port.strip(), room.strip() or "paper", user)
            ans = QMessageBox.question(
                self,
                "First-Time Setup Needed (Tailscale)",
                "This invite uses a Tailscale address, and Tailscale is not connected on this computer yet.\n\n"
                "Do you want to install / sign in to Tailscale now? (Your invite code is saved — click 'Quick Connect Collab' once signed in.)",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self.collab_tailscale_setup()
                return
        self._connect_collab_with(host_port.strip(), room.strip() or "paper", user)

    def collab_quick_connect(self) -> None:
        """One-click connect using saved collab address/room, or prompt if not saved yet."""
        host_port = getattr(self, "_last_collab_host", "")
        room = getattr(self, "_last_collab_room", "")
        user = getattr(self, "_last_collab_user", "") or os.environ.get("USER") or os.environ.get("USERNAME") or "author"
        if host_port and room:
            self._connect_collab_with(host_port, room, user)
            return
        self.collab_connect_dialog()

    def _detect_collab_ips(self) -> tuple[str | None, str | None]:
        """Return (tailscale_ipv4, lan_ipv4) if available."""
        ts_ip = None
        ts_bin = self._find_tailscale_bin()
        if ts_bin:
            try:
                out = subprocess.check_output(
                    [ts_bin, "ip", "-4"], stderr=subprocess.DEVNULL, text=True, timeout=2
                ).strip()
                if out:
                    ts_ip = out.splitlines()[0].strip()
            except Exception:
                pass
        lan_ip = None
        try:
            import socket
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                lan_ip = s.getsockname()[0]
        except Exception:
            pass
        return ts_ip, lan_ip

    def collab_host_server(self) -> None:
        proc = getattr(self, "_collab_proc", None)
        if proc is not None and proc.poll() is None:
            ts_ip, lan_ip = self._detect_collab_ips()
            port = getattr(self, "_collab_port", 8765)
            lines = [f"Collab server is already running on port {port}."]
            if ts_ip:
                lines.append(f"Tailscale address to share: {ts_ip}:{port}")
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
        ts_ip, lan_ip = self._detect_collab_ips()
        lines = [f"Collab server started on port {port}."]
        if ts_ip:
            lines.append(f"\nShare this Tailscale address with collaborators:\n  {ts_ip}:{port}")
        else:
            lines.append("\n(Tailscale is not connected yet — run Tools -> Collab Setup (Tailscale)... if collaborating over the internet.)")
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
        self.statusBar().showMessage(f"Collab: {sender} @ Ln {line}, Col {col}", 2500)

    def _schedule_collab_cursor(self) -> None:
        if not self._applying_remote and self.collab.is_connected():
            self._collab_cursor_timer.start()

    def _send_collab_cursor(self) -> None:
        if self.collab.is_connected():
            c = self.editor.textCursor()
            self.collab.send_cursor(c.blockNumber() + 1, c.positionInBlock() + 1)

    def _on_collab_remote_cursor(self, sender: str, line: int, col: int) -> None:
        self.editor.set_remote_cursor(sender, line, col)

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
            self.statusBar().showMessage(f"Collab: {sender} @ Ln {line}, Col {col}", 2500)

    def _prefs_path(self) -> Path:
        if getattr(sys, "frozen", False):
            return Path.home() / ".config" / "agemacs" / "settings.json"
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
            self._collab_relay_url = str(data["collab_relay_url"])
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
        if hasattr(self, "_keybinding_registry"):
            self._apply_all_keybindings()
        self._session_file = data.get("last_file")
        self._session_line = data.get("last_line")
        self._recent_files = data.get("recent_files", [])
        self._refresh_recent_menu()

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
