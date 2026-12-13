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
from PyQt6.QtCore import (
    QEvent,
    QFileSystemWatcher,
    QSettings,
    QThread,
    QTimer,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QColor,
    QFileSystemModel,
    QFont,
    QIcon,
    QKeySequence,
    QPalette,
    QPixmap,
    QShortcut,
    QTextDocument,
)
from PyQt6.QtNetwork import QLocalServer
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFontDialog,
    QFrame,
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
from collab_dialogs import CollabDialogsMixin
from command_palette import CommandPaletteDialog, extract_document_symbols
from editor_widgets import EditorPane, FindBar, Minibuffer
from highlighter import AgyHighlighter
from pdf_pane import PdfViewerPane, _PdfPageLabel
from preview_pane import (
    LivePreviewMixin,
    VisualPreviewPane,
    find_source_line_for_preview_text,
)
from qm_navigator import QMNavigatorPane, detect_qm_program
from qm_runner import QM_CODE_DISPLAY, detect_qm_input_code
from terminal_pane import TerminalPane
from tex_tools import TexToolsMixin
from tex_pro_tools import TexProMixin
from theme_manager import ThemeManagerMixin, build_theme_qss

_build_theme_qss = build_theme_qss


def _is_ctrl_enter_event(event, platform_name: str | None = None) -> bool:
    """Return True if event is Ctrl+Enter/Return (or Cmd+Enter/Return on macOS), including numpad."""
    if event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        return False
    mods = event.modifiers() & ~(
        Qt.KeyboardModifier.KeypadModifier | Qt.KeyboardModifier.GroupSwitchModifier
    )
    if mods == Qt.KeyboardModifier.ControlModifier:
        return True
    plat = platform_name or sys.platform
    return plat == "darwin" and mods == Qt.KeyboardModifier.MetaModifier


class MainWindow(
    QMainWindow,
    ChemToolsMixin,
    LivePreviewMixin,
    TexToolsMixin,
    TexProMixin,
    ThemeManagerMixin,
    CollabDialogsMixin,
):
    _offline_presence_ready = pyqtSignal(str, list)
    """Main application window for AgyEditor."""

    @property
    def current_file(self) -> Path | None:
        return (
            getattr(self.editor, "_file_path", None)
            if hasattr(self, "editor")
            else None
        )

    @current_file.setter
    def current_file(self, value: Path | None) -> None:
        if hasattr(self, "editor") and self.editor is not None:
            self.editor._file_path = value

    def __init__(self, file_path: str | None = None, line: int | None = None):
        super().__init__()
        _icon_path = Path(__file__).resolve().parent / "assets" / "icon-256.png"
        if _icon_path.exists():
            from PyQt6.QtGui import QIcon

            self.setWindowIcon(QIcon(str(_icon_path)))
        self._ui_scale: float = 1.0

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.file_model = QFileSystemModel()
        self.file_model.setRootPath(str(Path.cwd()))
        self.file_tree = QTreeView()
        self.file_tree.setModel(self.file_model)
        self.file_tree.setRootIndex(self.file_model.index(str(Path.cwd())))
        self.file_tree.hideColumn(2)
        self.file_tree.setSortingEnabled(True)
        self.file_tree.sortByColumn(0, Qt.SortOrder.AscendingOrder)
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
            lambda ln: (
                self.editor.goto_line(ln),
                self.editor.centerCursor(),
                self.editor.setFocus(),
            )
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
        self.editor._image_paste_handler = self.paste_clipboard_image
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
        self._md_to_src_timer.timeout.connect(
            lambda: self._auto_sync_md_to_source(from_cursor=False)
        )
        self.md_preview.verticalScrollBar().valueChanged.connect(
            lambda _v: (
                self._md_to_src_timer.start(200)
                if (not self._sync_guard and self.md_preview.isVisible())
                else None
            )
        )
        self.md_preview.cursorPositionChanged.connect(
            lambda: (
                self._auto_sync_md_to_source(from_cursor=True)
                if (
                    not self._sync_guard
                    and self.md_preview.isVisible()
                    and self.md_preview.hasFocus()
                )
                else None
            )
        )
        self.pdf_preview.verticalScrollBar().valueChanged.connect(
            lambda _v: (
                self._pdf_to_src_timer.start(250)
                if (not self._sync_guard and getattr(self, "_auto_sync_nav", True))
                else None
            )
        )
        self.splitter.addWidget(self.pdf_preview)
        if hasattr(self.pdf_preview, "btn_autosync"):
            self.pdf_preview.btn_autosync.toggled.connect(self.toggle_auto_sync_nav)
        self.splitter.splitterMoved.connect(self._on_splitter_resized)
        self._pane_close_prefix = ""
        self._attach_pane_close_button(
            self.file_tree, lambda: (self.file_tree.hide(), self.editor.setFocus())
        )
        self._attach_pane_close_button(
            self.outline_list,
            lambda: (self.outline_list.hide(), self.editor.setFocus()),
        )
        self._attach_pane_close_button(
            self.qm_nav,
            lambda: (
                self.qm_nav.hide(),
                setattr(self, "_qm_nav_user_hidden", True),
                self.editor.setFocus(),
            ),
        )
        self._attach_pane_close_button(
            self.md_preview,
            lambda: (self.toggle_markdown_preview(False), self.editor.setFocus()),
        )
        self._attach_pane_close_button(
            self.pdf_preview, lambda: (self.pdf_preview.hide(), self.editor.setFocus())
        )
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
        self.collab.want_ot = True  # numbered edits when the server supports them (collab_ot)
        self.collab.remote_ops.connect(self._on_collab_remote_ops)
        self.collab.legacy_mode.connect(self._on_collab_legacy_mode)
        self._collab_base_timer = QTimer(self)
        self._collab_base_timer.setSingleShot(True)
        self._collab_base_timer.setInterval(1500)
        self._collab_base_timer.timeout.connect(self._save_collab_base)
        self.collab.remote_cursor.connect(self._on_collab_remote_cursor)
        self.collab.status_changed.connect(self._on_collab_status_changed)
        self.collab.message.connect(self._on_collab_message)
        from collab_project import ProjectSync

        self.project_sync = ProjectSync(self)
        self.project_sync.status.connect(
            lambda m: self.statusBar().showMessage(m, 6000)
        )
        self.project_sync.presence.connect(self._on_project_presence)
        self.project_sync.chat_received.connect(self._on_project_chat)
        self.project_sync.chat_history_received.connect(self._on_project_chat_history)
        self._offline_online_users: dict[str, list[str]] = {}
        self._offline_presence_last_poll: dict[str, float] = {}
        self._offline_presence_ready.connect(self._apply_offline_presence)
        self._chat_unread = 0
        self._offline_presence_timer = QTimer(self)
        self._offline_presence_timer.setInterval(30000)
        self._offline_presence_timer.timeout.connect(self._poll_offline_presence)
        self._offline_presence_timer.start()
        self.project_sync.file_updated.connect(self._on_project_file_updated)
        self.project_sync.initial_sync_done.connect(self._open_pending_project_doc)
        self.project_sync.sync_alert.connect(self._on_project_sync_alert)
        self._known_project_users: set[str] = set()
        self._collab_project = None
        self._pending_project_open = None
        self._collab_followed_rel = ""
        self._follow_collaborator_name = ""
        self._active_collab_invite: str = ""
        self.file_watcher = QFileSystemWatcher(self)
        self.file_watcher.fileChanged.connect(self._on_external_file_changed)

        # Phase 2 feature state (EMACS-1..4)
        self._typst_auto_watch: bool = True
        self._typst_missing_notified: bool = False
        self._lsp_enabled: bool = True
        self._lsp_server_overrides: dict[str, str] = {}
        self._lsp_clients: dict[tuple[str, str], object] = {}
        self._lsp_missing_notified: set[str] = set()
        self._pending_lsp_hover_gpos = None
        self._lsp_change_timer = QTimer(self)
        self._lsp_change_timer.setSingleShot(True)
        self._lsp_change_timer.setInterval(350)
        self._lsp_change_timer.timeout.connect(self._flush_lsp_did_change)
        self._git_gutter_enabled: bool = True
        self._project_search_dlg = None

        from wiki_typst_tools import TypstWatchController
        from project_config import WorkspaceManager

        self._typst_watcher = TypstWatchController(self)
        self._typst_watcher.pdf_updated.connect(self._on_typst_pdf_updated)
        self._typst_watcher.compile_error.connect(self._on_typst_compile_error)
        self._typst_watcher.status_message.connect(self.statusBar().showMessage)
        self._typst_watcher.missing_tool.connect(self._on_typst_missing_tool)
        self._workspace_manager = WorkspaceManager()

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

        self._collab_file_links: dict[str, dict] = {}
        layout.addWidget(self.splitter, 1)
        self.tex_log_list = QListWidget()
        self.tex_log_list.setMaximumHeight(130)
        self.tex_log_list.itemClicked.connect(self._on_tex_error_clicked)
        self.tex_log_list.hide()
        layout.addWidget(self.tex_log_list)
        self._attach_pane_close_button(
            self.tex_log_list,
            lambda: (self.toggle_tex_log_panel(False), self.editor.setFocus()),
        )
        self._main_layout = layout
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
        self.set_theme("system")
        from native_style import polish_kde_hig_window
        polish_kde_hig_window(self)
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
        elif getattr(self, "_session_tabs", None):
            restored = [
                t
                for t in self._session_tabs
                if isinstance(t, dict) and t.get("file") and Path(t["file"]).exists()
            ]
            for idx, t in enumerate(restored):
                if idx > 0:
                    self.new_tab()
                self.open_file(t["file"], line=t.get("line"))
            if getattr(self, "_session_file", None):
                p = Path(self._session_file)
                if p.exists():
                    self.open_file(str(p), line=getattr(self, "_session_line", None))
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
            sock.waitForReadyRead(1000)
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
                target_line = msg.get("line")
                opened = []
                for idx, f in enumerate(files):
                    p = Path(f)
                    if p.is_file():
                        self.open_file(str(p), line=target_line if idx == 0 else None)
                        opened.append(p.name)
                if opened:
                    self.statusBar().showMessage(
                        f"Opened from companion: {', '.join(opened)}", 3000
                    )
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

        self.act_quick_open = QAction("&Quick Open / Find File...", self)
        self.act_quick_open.setShortcut(QKeySequence("Ctrl+P"))
        self.act_quick_open.triggered.connect(self.quick_open_minibuffer)
        file_menu.addAction(self.act_quick_open)

        act_file_search_proj = QAction("Open / &Search in Project...", self)
        act_file_search_proj.triggered.connect(self.find_in_project)
        file_menu.addAction(act_file_search_proj)

        act_file_join_shared = QAction("&Join Shared Project...", self)
        act_file_join_shared.setStatusTip(
            "Join a shared document or project using an invite link"
        )
        act_file_join_shared.triggered.connect(self.collab_one_click_join)
        file_menu.addAction(act_file_join_shared)

        act_file_my_shared = QAction("My Shared &Projects...", self)
        act_file_my_shared.setStatusTip(
            "List all local shared projects and open or join them in one click"
        )
        act_file_my_shared.triggered.connect(self.show_shared_projects_dialog)
        file_menu.addAction(act_file_my_shared)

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

        self.act_revert = QAction("&Revert / Reload from Disk", self)
        self.act_revert.setShortcut(QKeySequence("F5"))
        self.act_revert.triggered.connect(self.revert_file)
        file_menu.addAction(self.act_revert)

        act_history = QAction("Version &History && Diff...", self)
        act_history.triggered.connect(self.show_history_viewer)
        file_menu.addAction(act_history)

        self.recent_menu = file_menu.addMenu("&Recent Files")
        self._recent_files: list[str] = []

        self.workspaces_menu = file_menu.addMenu("&Workspaces")
        self.workspaces_menu.aboutToShow.connect(self._rebuild_workspaces_menu)
        self.act_save_workspace = QAction("&Save Workspace As...", self)
        self.act_save_workspace.triggered.connect(self.save_workspace_dialog)
        self.act_switch_workspace = QAction("S&witch Workspace...", self)
        self.act_switch_workspace.setShortcut(QKeySequence("Ctrl+Alt+W"))
        self.act_switch_workspace.triggered.connect(self.switch_workspace_dialog)
        self.act_delete_workspace = QAction("&Delete Workspace...", self)
        self.act_delete_workspace.triggered.connect(self.delete_workspace_dialog)
        self._rebuild_workspaces_menu()

        file_menu.addSeparator()
        act_preferences = QAction("&Preferences / Settings...", self)
        act_preferences.triggered.connect(self.open_preferences_dialog)
        file_menu.addAction(act_preferences)
        act_save_prefs = QAction("Save &Preferences", self)
        act_save_prefs.triggered.connect(self.save_preferences)
        file_menu.addAction(act_save_prefs)
        act_proj_cfg = QAction("Project Settings (.agemacs.json)...", self)
        act_proj_cfg.triggered.connect(self.open_project_settings_dialog)
        file_menu.addAction(act_proj_cfg)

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

        act_paste_img = QAction("Paste &Image from Clipboard", self)
        act_paste_img.triggered.connect(self.paste_clipboard_image)
        edit_menu.addAction(act_paste_img)

        act_sel_all = QAction("Select &All", self)
        act_sel_all.triggered.connect(lambda: self.editor.selectAll())
        edit_menu.addAction(act_sel_all)

        act_sel_next = QAction("Select &Next Occurrence", self)
        act_sel_next.setShortcut(QKeySequence("Ctrl+Shift+D"))
        act_sel_next.triggered.connect(lambda: self.editor.select_next_occurrence())
        edit_menu.addAction(act_sel_next)

        act_py_cell_run = QAction("Run Python Cell && Advance", self)
        act_py_cell_run.triggered.connect(self.run_python_cell_and_advance)
        edit_menu.addAction(act_py_cell_run)

        act_py_cell_ins = QAction("Insert Python Cell (# %%)", self)
        act_py_cell_ins.triggered.connect(self.insert_python_cell_marker)
        edit_menu.addAction(act_py_cell_ins)

        edit_menu.addSeparator()
        self.act_find = QAction("&Find...", self)
        self.act_find.setShortcut(QKeySequence("Ctrl+F"))
        self.act_find.triggered.connect(
            lambda: self.find_bar.open_and_focus(replace=False)
        )
        edit_menu.addAction(self.act_find)

        self.act_replace = QAction("&Replace...", self)
        self.act_replace.setShortcut(QKeySequence("Ctrl+H"))
        self.act_replace.triggered.connect(
            lambda: self.find_bar.open_and_focus(replace=True)
        )
        edit_menu.addAction(self.act_replace)

        self.act_goto = QAction("&Go to Line...", self)
        self.act_goto.setShortcut(QKeySequence("Ctrl+G"))
        self.act_goto.triggered.connect(self.goto_line_dialog)
        edit_menu.addAction(self.act_goto)

        self.act_find_proj = QAction("Find && Replace in &Project...", self)
        self.act_find_proj.setShortcut(QKeySequence("Ctrl+Shift+F"))
        self.act_find_proj.triggered.connect(self.find_in_project)
        edit_menu.addAction(self.act_find_proj)

        self.act_symbol_outline = QAction("Go to &Symbol / Outline...", self)
        self.act_symbol_outline.setShortcut(QKeySequence("Ctrl+Shift+O"))
        self.act_symbol_outline.triggered.connect(self.open_symbol_outline)
        edit_menu.addAction(self.act_symbol_outline)

        self.act_goto_definition = QAction("Go to &Definition (LSP)", self)
        self.act_goto_definition.setShortcut(QKeySequence("Alt+."))
        self.act_goto_definition.triggered.connect(self.lsp_goto_definition)
        edit_menu.addAction(self.act_goto_definition)

        self.act_hover_docs = QAction("Show &Hover Documentation (LSP)", self)
        self.act_hover_docs.setShortcut(QKeySequence("Alt+Shift+D"))
        self.act_hover_docs.triggered.connect(self.lsp_hover_docs)
        edit_menu.addAction(self.act_hover_docs)

        # View menu
        view_menu = menu_bar.addMenu("&View")
        mode_menu = view_menu.addMenu("Keybinding &Mode")
        self.act_toggle_mode = QAction("Cycle &Mode (Standard / Emacs / Vim)", self)
        self.act_toggle_mode.setShortcut(QKeySequence("Ctrl+Shift+E"))
        self.act_toggle_mode.triggered.connect(self.toggle_mode)
        mode_menu.addAction(self.act_toggle_mode)
        mode_menu.addSeparator()
        self._mode_actions: dict[str, QAction] = {}
        for m_key, m_label in (
            ("standard", "Standard"),
            ("emacs", "Emacs"),
            ("vim", "Vim"),
        ):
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

        scale_menu = view_menu.addMenu("UI &Scale / Font Size")
        act_scale_up = QAction("Increase Everything (UI + Text)", self)
        act_scale_up.setShortcuts(
            [QKeySequence("Ctrl+Alt+="), QKeySequence("Ctrl+Alt++")]
        )
        act_scale_up.triggered.connect(lambda: self.adjust_ui_scale(0.15))
        scale_menu.addAction(act_scale_up)

        act_scale_down = QAction("Decrease Everything (UI + Text)", self)
        act_scale_down.setShortcut(QKeySequence("Ctrl+Alt+-"))
        act_scale_down.triggered.connect(lambda: self.adjust_ui_scale(-0.15))
        scale_menu.addAction(act_scale_down)

        act_scale_reset = QAction("Reset UI Scale (100%)", self)
        act_scale_reset.setShortcut(QKeySequence("Ctrl+Alt+0"))
        act_scale_reset.triggered.connect(lambda: self.set_ui_scale(1.0))
        scale_menu.addAction(act_scale_reset)
        scale_menu.addSeparator()

        self._ui_scale_actions: dict[int, QAction] = {}
        for pct, lbl in (
            (100, "100% (Default)"),
            (115, "115% (Medium)"),
            (130, "130% (Large)"),
            (150, "150% (Extra Large)"),
            (175, "175% (Small Screen)"),
            (200, "200% (Presentation)"),
        ):
            act_sc = QAction(lbl, self)
            act_sc.setCheckable(True)
            act_sc.setChecked(pct == 100)
            act_sc.triggered.connect(
                lambda _c=False, p=pct: self.set_ui_scale(p / 100.0)
            )
            scale_menu.addAction(act_sc)
            self._ui_scale_actions[pct] = act_sc

        act_keybindings = QAction("&Keybindings Map...", self)
        act_keybindings.triggered.connect(self.open_keybindings_dialog)
        view_menu.addAction(act_keybindings)

        # TeX menu
        tex_menu = menu_bar.addMenu("&TeX")
        self.act_tex_compile = QAction("&Compile && View PDF", self)
        self.act_tex_compile.setShortcuts(
            [
                QKeySequence("Ctrl+Shift+B"),
                QKeySequence("Ctrl+Return"),
                QKeySequence("Ctrl+Enter"),
            ]
        )
        self.act_tex_compile.triggered.connect(self.smart_compile_or_run)
        tex_menu.addAction(self.act_tex_compile)

        act_tex_slide = QAction("Compile Current &Slide (Beamer)", self)
        act_tex_slide.setShortcuts(
            [
                QKeySequence("Ctrl+Alt+Return"),
                QKeySequence("Ctrl+Alt+Enter"),
                QKeySequence("Ctrl+Shift+L"),
            ]
        )
        act_tex_slide.triggered.connect(self.tex_compile_current_slide)
        tex_menu.addAction(act_tex_slide)

        act_tex_sel = QAction("Compile Selected &Region", self)
        act_tex_sel.triggered.connect(self.tex_compile_selection)
        tex_menu.addAction(act_tex_sel)

        act_tex_sec = QAction("Compile Current &Section / Pinned Region", self)
        act_tex_sec.triggered.connect(self.tex_compile_current_region)
        tex_menu.addAction(act_tex_sec)

        self._live_region_timer = QTimer(self)
        self._live_region_timer.setSingleShot(True)
        self._live_region_timer.setInterval(2500)
        self._live_region_timer.timeout.connect(self._on_live_region_tick)
        self.act_live_region = QAction("&Live Section Auto-Compile (on pause)", self)
        self.act_live_region.setCheckable(True)
        self.act_live_region.triggered.connect(self.toggle_live_region_compile)
        tex_menu.addAction(self.act_live_region)

        self.act_toggle_pdf = QAction("Toggle &PDF Pane", self)
        self.act_toggle_pdf.setShortcut(QKeySequence("Ctrl+Shift+P"))
        self.act_toggle_pdf.triggered.connect(self.toggle_pdf_pane)
        tex_menu.addAction(self.act_toggle_pdf)

        act_tex_full = QAction("&Full Build (pdflatex + bibtex)", self)
        act_tex_full.triggered.connect(self.tex_full_build)
        tex_menu.addAction(act_tex_full)

        act_synctex = QAction("&Jump to PDF Page (SyncTeX)", self)
        act_synctex.triggered.connect(self.tex_synctex_jump)
        tex_menu.addAction(act_synctex)

        tex_menu.addSeparator()
        tex_build_menu = tex_menu.addMenu("&Build && Auto-Compile")
        tex_insert_menu = tex_menu.addMenu("&Insert && Format")
        tex_inspect_menu = tex_menu.addMenu("I&nspect && Preview")
        tex_review_menu = tex_menu.addMenu("&Review && Grammar")

        self.act_tex_outline = QAction("Toggle &Outline", self)
        self.act_tex_outline.setCheckable(True)
        self.act_tex_outline.triggered.connect(self.toggle_tex_outline)
        tex_inspect_menu.addAction(self.act_tex_outline)

        act_tex_wc = QAction("&Word Count", self)
        act_tex_wc.triggered.connect(self.tex_word_count)
        tex_inspect_menu.addAction(act_tex_wc)

        self.act_visual_mode = QAction("Toggle &Code / Visual", self)
        self.act_visual_mode.setCheckable(True)
        self.act_visual_mode.triggered.connect(self.toggle_visual_mode)
        tex_inspect_menu.addAction(self.act_visual_mode)

        self.act_auto_compile = QAction("&Auto-Compile on Save", self)
        self.act_auto_compile.setCheckable(True)
        tex_build_menu.addAction(self.act_auto_compile)

        self._periodic_compile_timer = QTimer(self)
        self._periodic_compile_timer.timeout.connect(self._on_periodic_compile_tick)
        periodic_menu = tex_build_menu.addMenu("Periodic Auto-Com&pile")
        self._periodic_compile_actions: dict[int, QAction] = {}
        for mins, label in (
            (0, "Off"),
            (1, "Every 1 minute"),
            (2, "Every 2 minutes"),
            (5, "Every 5 minutes"),
            (10, "Every 10 minutes"),
        ):
            act_p = QAction(label, self)
            act_p.setCheckable(True)
            act_p.setChecked(mins == 0)
            act_p.triggered.connect(
                lambda _c=False, m=mins: self.set_periodic_auto_compile(m)
            )
            periodic_menu.addAction(act_p)
            self._periodic_compile_actions[mins] = act_p

        act_to_table = QAction("Selection to LaTeX &Table", self)
        act_to_table.triggered.connect(self.tex_selection_to_table)
        tex_insert_menu.addAction(act_to_table)

        act_paste_table = QAction("&Paste Clipboard as LaTeX Table", self)
        act_paste_table.triggered.connect(self.tex_paste_as_table)
        tex_insert_menu.addAction(act_paste_table)

        act_tex_outline = QAction("Document &Outline (Sections/Labels/TODOs)", self)
        act_tex_outline.triggered.connect(self.tex_show_outline)
        tex_inspect_menu.addAction(act_tex_outline)

        act_tex_tpl = QAction("New from &Journal Template...", self)
        act_tex_tpl.triggered.connect(self.tex_new_from_template)
        tex_insert_menu.addAction(act_tex_tpl)

        snap_menu = tex_review_menu.addMenu("Version &Snapshots / Track Changes")
        act_snap_save = QAction("Save Named &Snapshot...", self)
        act_snap_save.triggered.connect(self.save_tex_snapshot)
        snap_menu.addAction(act_snap_save)
        act_snap_cmp = QAction("&Compare with Snapshot (latexdiff / diff)...", self)
        act_snap_cmp.triggered.connect(self.compare_tex_snapshot)
        snap_menu.addAction(act_snap_cmp)
        snap_menu.addSeparator()
        act_tc_add = QAction("Mark Selection as \\&added{...}", self)
        act_tc_add.triggered.connect(self.tex_track_insert)
        snap_menu.addAction(act_tc_add)
        act_tc_del = QAction("Mark Selection as \\&deleted{...}", self)
        act_tc_del.triggered.connect(self.tex_track_delete)
        snap_menu.addAction(act_tc_del)
        act_tc_acc = QAction("&Accept All Tracked Changes", self)
        act_tc_acc.triggered.connect(self.tex_accept_all_changes)
        snap_menu.addAction(act_tc_acc)
        act_tc_rej = QAction("&Reject All Tracked Changes", self)
        act_tc_rej.triggered.connect(self.tex_reject_all_changes)
        snap_menu.addAction(act_tc_rej)

        act_build_dir = QAction("Use Isolated .&build/ Output Directory", self)
        act_build_dir.setCheckable(True)
        act_build_dir.setChecked(self._tex_use_build_dir())
        act_build_dir.toggled.connect(self.toggle_tex_build_dir)
        tex_build_menu.addAction(act_build_dir)

        self.act_spell = QAction("&Spellcheck Document", self)
        self.act_spell.triggered.connect(self.tex_spellcheck)
        tex_review_menu.addAction(self.act_spell)

        act_math_tip = QAction("Show &Math Expression at Cursor (Tooltip)", self)
        act_math_tip.triggered.connect(self.tex_math_hover_tooltip)
        tex_inspect_menu.addAction(act_math_tip)

        self.act_eq_prev = QAction("Preview &Equation / \\ce{...}", self)
        self.act_eq_prev.setShortcut(QKeySequence("Ctrl+Shift+Q"))
        self.act_eq_prev.triggered.connect(self.tex_preview_equation)
        tex_inspect_menu.addAction(self.act_eq_prev)

        act_all_eq = QAction("View &All Equations", self)
        act_all_eq.triggered.connect(self.tex_view_all_equations)
        tex_inspect_menu.addAction(act_all_eq)

        act_figs = QAction("Preview &Figures", self)
        act_figs.triggered.connect(self.tex_preview_figures)
        tex_inspect_menu.addAction(act_figs)

        act_check_refs = QAction("Check &Refs && Cites", self)
        act_check_refs.triggered.connect(self.tex_check_refs_cites)
        tex_inspect_menu.addAction(act_check_refs)

        act_comments = QAction("Review &Comments / TODOs", self)
        act_comments.triggered.connect(self.tex_list_comments)
        tex_inspect_menu.addAction(act_comments)

        act_doi = QAction("Fetch BibTeX from &DOI...", self)
        act_doi.triggered.connect(self.tex_fetch_doi)
        tex_insert_menu.addAction(act_doi)

        wrap_menu = tex_insert_menu.addMenu("&Wrap Selection")
        for w_label, w_pre, w_suf in (
            ("As \\ce{...}", "\\ce{", "}"),
            ("As \\num{...}", "\\num{", "}"),
            ("As \\textbf{...}", "\\textbf{", "}"),
            ("As \\textit{...}", "\\textit{", "}"),
            ("As $...$", "$", "$"),
        ):
            act_w = QAction(w_label, self)
            act_w.triggered.connect(
                lambda _c=False, p=w_pre, s=w_suf: self._wrap_selection(p, s)
            )
            wrap_menu.addAction(act_w)

        act_fold = QAction("&Fold / Unfold Block at Cursor", self)
        act_fold.setShortcut(QKeySequence("Ctrl+Alt+F"))
        act_fold.triggered.connect(lambda: self.editor.toggle_fold_current_block())
        tex_insert_menu.addAction(act_fold)

        bib_menu = tex_insert_menu.addMenu("Insert &BibTeX")
        for b_label, b_tmpl in (
            (
                "@article",
                "@article{key,\n  author = {},\n  title = {},\n  journal = {},\n  year = {},\n}\n",
            ),
            (
                "@book",
                "@book{key,\n  author = {},\n  title = {},\n  publisher = {},\n  year = {},\n}\n",
            ),
            (
                "@inproceedings",
                "@inproceedings{key,\n  author = {},\n  title = {},\n  booktitle = {},\n  year = {},\n}\n",
            ),
        ):
            act_b = QAction(b_label, self)
            act_b.triggered.connect(
                lambda _c=False, t=b_tmpl: self.editor.textCursor().insertText(t)
            )
            bib_menu.addAction(act_b)

        self.act_proj_tree = QAction("Toggle &Project File Tree", self)
        self.act_proj_tree.setCheckable(True)
        self.act_proj_tree.triggered.connect(self.toggle_project_tree)
        view_menu.addAction(self.act_proj_tree)

        self.act_zen = QAction("Toggle &Zen Mode", self)
        self.act_zen.setShortcut(QKeySequence("Ctrl+Shift+Z"))
        self.act_zen.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        self.act_zen.setCheckable(True)
        self.act_zen.triggered.connect(self.toggle_zen_mode)
        self.addAction(self.act_zen)
        view_menu.addAction(self.act_zen)

        self.act_toggle_ribbon = QAction("Toggle Action &Ribbon", self)
        self.act_toggle_ribbon.setCheckable(True)
        show_ribbon = bool(
            QSettings("AgyEditor", "agemacs").value("ui/show_ribbon", False, type=bool)
        )
        self.act_toggle_ribbon.setChecked(show_ribbon)
        self.act_toggle_ribbon.toggled.connect(self.toggle_action_ribbon)
        view_menu.addAction(self.act_toggle_ribbon)

        act_cust_ribbon = QAction("&Customize Action Ribbon...", self)
        act_cust_ribbon.triggered.connect(self.customize_action_ribbon)
        view_menu.addAction(act_cust_ribbon)

        self.act_annotate = QAction("Toggle &Pen / Annotate Overlay", self)
        self.act_annotate.setCheckable(True)
        self.act_annotate.setShortcuts([QKeySequence("F8"), QKeySequence("Ctrl+Alt+A")])
        self.act_annotate.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        self.act_annotate.toggled.connect(self.toggle_annotation_overlay)
        view_menu.addAction(self.act_annotate)
        self._ribbon_tex_acts = {
            "tex_outline": act_tex_outline,
            "tex_table": act_paste_table,
            "tex_snapshot": act_snap_save,
            "tex_synctex": act_synctex,
        }

        snip_menu = tex_insert_menu.addMenu("Insert &Snippet")
        for label, snippet in (
            ("Equation", "\\begin{equation}\n    \n\\end{equation}\n"),
            (
                "Figure",
                "\\begin{figure}[htbp]\n    \\centering\n    \\includegraphics[width=0.8\\textwidth]{}\n    \\caption{}\n    \\label{fig:}\n\\end{figure}\n",
            ),
            (
                "Table",
                "\\begin{table}[htbp]\n    \\centering\n    \\begin{tabular}{cc}\n        \\hline\n        A & B \\\\\n        \\hline\n    \\end{tabular}\n    \\caption{}\n    \\label{tab:}\n\\end{table}\n",
            ),
            ("Section", "\\section{}\n"),
        ):
            act_s = QAction(label, self)
            act_s.triggered.connect(
                lambda _c=False, s=snippet: self.editor.textCursor().insertText(s)
            )
            snip_menu.addAction(act_s)

        dpi_menu = tex_build_menu.addMenu("PDF Render &Quality")
        for dpi, label in (
            (150, "150 DPI (Fast)"),
            (200, "200 DPI (Balanced)"),
            (300, "300 DPI (Sharp)"),
        ):
            act_d = QAction(label, self)
            act_d.triggered.connect(lambda _c=False, d=dpi: self.set_pdf_dpi(d))
            dpi_menu.addAction(act_d)

        self._tex_engine = "pdflatex"
        engine_menu = tex_build_menu.addMenu("TeX &Engine")
        self._tex_engine_actions: dict[str, QAction] = {}
        for eng in ("pdflatex", "xelatex", "lualatex"):
            act_e = QAction(eng, self)
            act_e.setCheckable(True)
            act_e.setChecked(eng == "pdflatex")
            act_e.triggered.connect(lambda _c=False, e=eng: self.set_tex_engine(e))
            engine_menu.addAction(act_e)
            self._tex_engine_actions[eng] = act_e

        tex_review_menu.addSeparator()
        act_gram_light = QAction("Grammar & Prose Check (&Lightweight)", self)
        act_gram_light.triggered.connect(self.grammar_check_lightweight)
        tex_review_menu.addAction(act_gram_light)

        act_gram_lt = QAction("Deep Grammar Check (&LanguageTool API)", self)
        act_gram_lt.triggered.connect(self.grammar_check_languagetool)
        tex_review_menu.addAction(act_gram_lt)

        act_gram_prose = QAction("Academic Prose Check (&proselint Offline)", self)
        act_gram_prose.triggered.connect(self.grammar_check_proselint)
        tex_review_menu.addAction(act_gram_prose)

        act_gram_info = QAction("Grammar Checker &Help / Comparison...", self)
        act_gram_info.triggered.connect(self.show_grammar_help_dialog)
        tex_review_menu.addAction(act_gram_info)

        tex_build_menu.addSeparator()
        act_tex_clean = QAction("Clean &Aux Files", self)
        act_tex_clean.triggered.connect(self.tex_clean_aux)
        tex_build_menu.addAction(act_tex_clean)

        # Tools menu (Terminal, Shell, Collab)
        tools_menu = menu_bar.addMenu("&Tools")
        self.tools_menu = tools_menu
        tools_menu.addAction(self.act_term)
        tools_menu.addAction(act_run_cmd)

        lsp_typst_menu = tools_menu.addMenu("&LSP && Typst")
        lsp_typst_menu.addAction(self.act_goto_definition)
        lsp_typst_menu.addAction(self.act_hover_docs)
        act_lsp_restart = QAction("&Restart Active LSP Server", self)
        act_lsp_restart.triggered.connect(self.lsp_restart_active)
        lsp_typst_menu.addAction(act_lsp_restart)
        lsp_typst_menu.addSeparator()
        act_typst_compile = QAction("&Compile Typst && Preview PDF", self)
        act_typst_compile.triggered.connect(lambda: self.compile_typst_and_view())
        lsp_typst_menu.addAction(act_typst_compile)
        self.act_typst_auto_watch = QAction("Typst &Auto-Watch on Open/Save", self)
        self.act_typst_auto_watch.setCheckable(True)
        self.act_typst_auto_watch.setChecked(True)
        self.act_typst_auto_watch.setShortcut(QKeySequence("Ctrl+Alt+Shift+T"))
        self.act_typst_auto_watch.toggled.connect(self.toggle_typst_auto_watch)
        lsp_typst_menu.addAction(self.act_typst_auto_watch)

        tools_menu.addSeparator()

        act_collab_share = QAction("&Share Document / Project...", self)
        act_collab_share.setStatusTip(
            "Share this document or project folder and copy the invite link"
        )
        act_collab_share.triggered.connect(self.collab_one_click_share)
        tools_menu.addAction(act_collab_share)
        self.act_collab_share = act_collab_share

        act_collab_join = QAction("&Join Shared Session...", self)
        act_collab_join.setStatusTip(
            "Join a shared document or project using an invite link"
        )
        act_collab_join.triggered.connect(self.collab_one_click_join)
        tools_menu.addAction(act_collab_join)
        self.act_collab_join = act_collab_join

        act_pr_send = QAction("Send Push &Request (PR)...", self)
        act_pr_send.triggered.connect(self.collab_submit_push_request)
        tools_menu.addAction(act_pr_send)

        act_pr_review = QAction("Re&view Push Requests...", self)
        act_pr_review.triggered.connect(self.open_review_pr_dialog)
        tools_menu.addAction(act_pr_review)

        act_clear_diff = QAction("Clear &Diff Highlights", self)
        act_clear_diff.triggered.connect(lambda: self.editor.clear_inline_diff())
        tools_menu.addAction(act_clear_diff)

        act_collab_cfg = QAction("Collaboration &Settings...", self)
        act_collab_cfg.triggered.connect(self.open_collab_settings_dialog)
        tools_menu.addAction(act_collab_cfg)

        act_shared_list = QAction("My Shared &Projects...", self)
        act_shared_list.setStatusTip(
            "List all local shared projects and open or join them in one click"
        )
        act_shared_list.triggered.connect(self.show_shared_projects_dialog)
        tools_menu.addAction(act_shared_list)

        act_collab_name = QAction("Set Collaboration Display &Name...", self)
        act_collab_name.setStatusTip("Change the name shown to collaborators online")
        act_collab_name.triggered.connect(self.set_collab_display_name)
        tools_menu.addAction(act_collab_name)

        act_collab_copy = QAction("&Copy Invite Link", self)
        act_collab_copy.setStatusTip(
            "Copy the active collaboration invite link to the clipboard"
        )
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
        act_add_comment = QAction("Add &Comment at Line...", self)
        act_add_comment.setShortcut("Ctrl+Alt+M")
        act_add_comment.triggered.connect(self.add_comment_at_cursor)
        tools_menu.addAction(act_add_comment)
        act_toggle_chat = QAction("Project C&hat", self)
        act_toggle_chat.triggered.connect(self.toggle_chat_panel)
        tools_menu.addAction(act_toggle_chat)

        act_toggle_comments = QAction("Toggle Co&mments Panel", self)
        act_toggle_comments.setShortcut("Ctrl+Alt+C")
        act_toggle_comments.triggered.connect(self.toggle_comments_panel)
        tools_menu.addAction(act_toggle_comments)

        self.collab_adv_menu = tools_menu.addMenu("&Advanced Collaboration")

        self._auto_push_on_compile = True
        self.act_auto_push_compile = QAction(
            "Auto-&Push Shared Project on Successful Compile", self
        )
        self.act_auto_push_compile.setCheckable(True)
        self.act_auto_push_compile.setChecked(True)
        self.act_auto_push_compile.triggered.connect(self.toggle_auto_push_on_compile)
        self.collab_adv_menu.addAction(self.act_auto_push_compile)

        act_collab_relay = QAction("Cloud Sharing &Setup (LAN only)...", self)
        act_collab_relay.setStatusTip(
            "Configure your free 24/7 Cloudflare Worker relay for internet collab"
        )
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
        act_desktop_icon.setStatusTip("Create a Desktop launcher icon for agemacs")
        act_desktop_icon.triggered.connect(
            lambda _c=False: self.create_desktop_shortcut()
        )
        tools_menu.addAction(act_desktop_icon)
        self.act_desktop_icon = act_desktop_icon

        self._setup_chem_menu(menu_bar)

        # Help menu
        help_menu = menu_bar.addMenu("&Help")
        act_guide = QAction("&User Guide && Workflows (README)...", self)
        act_guide.setShortcut(QKeySequence("F1"))
        act_guide.setStatusTip(
            "Open full instructions for Collab, Figures/Folders, Git, and OS setup (F1)"
        )
        act_guide.triggered.connect(self.open_user_guide_dialog)
        help_menu.addAction(act_guide)

        act_help_keys = QAction("&Keybindings Map...", self)
        act_help_keys.triggered.connect(self.open_keybindings_dialog)
        help_menu.addAction(act_help_keys)

        act_doctor = QAction("Run Environment &Doctor...", self)
        act_doctor.triggered.connect(self.open_doctor_dialog)
        help_menu.addAction(act_doctor)

        help_menu.addSeparator()
        act_about = QAction("&About agemacs", self)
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
        sc_h_dec.activated.connect(
            lambda: self.resize_active_pane(-40, Qt.Orientation.Vertical)
        )

        sc_h_inc = QShortcut(QKeySequence("Ctrl+Down"), self)
        sc_h_inc.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_h_inc.activated.connect(
            lambda: self.resize_active_pane(40, Qt.Orientation.Vertical)
        )

        sc_buf = QShortcut(QKeySequence("Ctrl+B"), self)
        sc_buf.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_buf.activated.connect(self.switch_buffer_dialog)

        sc_ntab = QShortcut(QKeySequence("Ctrl+T"), self)
        sc_ntab.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_ntab.activated.connect(self.new_tab)

        sc_ctab = QShortcut(QKeySequence("Ctrl+Shift+W"), self)
        sc_ctab.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_ctab.activated.connect(
            lambda: self.close_tab(self._active_pane().tab_bar.currentIndex())
        )

        sc_ptab = QShortcut(QKeySequence("Ctrl+PageUp"), self)
        sc_ptab.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_ptab.activated.connect(self.prev_tab)

        sc_nxtab = QShortcut(QKeySequence("Ctrl+PageDown"), self)
        sc_nxtab.setContext(Qt.ShortcutContext.ApplicationShortcut)
        sc_nxtab.activated.connect(self.next_tab)

        view_menu.addSeparator()
        self.act_md_preview = QAction(
            "Toggle &Live Preview (.md/.html/.csv/.json/.tex/.xyz)", self
        )
        self.act_md_preview.setShortcut(QKeySequence("Ctrl+Shift+M"))
        self.act_md_preview.setCheckable(True)
        self.act_md_preview.triggered.connect(self.toggle_markdown_preview)
        view_menu.addAction(self.act_md_preview)

        from ribbon_bar import ActionRibbon

        act_ribbon_split = QAction("Split", self)
        act_ribbon_split.triggered.connect(
            lambda: self.split_pane(Qt.Orientation.Horizontal)
        )
        act_ribbon_qm = QAction("Run QM/Py", self)
        act_ribbon_qm.triggered.connect(self.smart_compile_or_run)
        act_ribbon_agymol = QAction("AgyMolden", self)
        act_ribbon_agymol.triggered.connect(self.open_calculation_in_agymolden)
        act_ribbon_pdf = QAction("View PDF", self)
        act_ribbon_pdf.triggered.connect(self.tex_view_or_compile_pdf)
        act_tex_bold = QAction("Bold (\\textbf{})", self)
        act_tex_bold.setShortcut(QKeySequence("Ctrl+Alt+B"))
        act_tex_bold.triggered.connect(lambda: self._wrap_selection("\\textbf{", "}"))
        act_tex_italic = QAction("Italic (\\textit{})", self)
        act_tex_italic.setShortcut(QKeySequence("Ctrl+Alt+I"))
        act_tex_italic.triggered.connect(lambda: self._wrap_selection("\\textit{", "}"))
        act_tex_underline = QAction("Underline (\\underline{})", self)
        act_tex_underline.setShortcut(QKeySequence("Ctrl+Alt+U"))
        act_tex_underline.triggered.connect(
            lambda: self._wrap_selection("\\underline{", "}")
        )
        act_tex_code = QAction("Code (\\texttt{})", self)
        act_tex_code.triggered.connect(lambda: self._wrap_selection("\\texttt{", "}"))
        act_tex_sec = QAction("Section (\\section{})", self)
        act_tex_sec.setShortcut(QKeySequence("Ctrl+Alt+S"))
        act_tex_sec.triggered.connect(lambda: self._wrap_selection("\\section{", "}"))
        act_tex_inline_math = QAction("Inline Math ($...$)", self)
        act_tex_inline_math.setShortcut(QKeySequence("Ctrl+Alt+4"))
        act_tex_inline_math.triggered.connect(lambda: self._wrap_selection("$", "$"))
        act_tex_eq = QAction("Equation", self)
        act_tex_eq.setShortcut(QKeySequence("Ctrl+Alt+E"))
        act_tex_eq.triggered.connect(
            lambda: self._wrap_selection(
                "\\begin{equation}\n    ", "\n\\end{equation}\n"
            )
        )
        act_tex_frac = QAction("Fraction (\\frac{}{})", self)
        act_tex_frac.triggered.connect(lambda: self._wrap_selection("\\frac{", "}{}"))
        act_tex_symbols = QAction("Insert Math/Greek Symbol...", self)
        act_tex_symbols.setShortcut(QKeySequence("Ctrl+Alt+Y"))
        act_tex_symbols.triggered.connect(self._show_tex_symbols_menu)
        act_tex_figure = QAction("Insert Figure Environment", self)
        act_tex_figure.setShortcut(QKeySequence("Ctrl+Alt+G"))
        act_tex_figure.triggered.connect(self._insert_tex_figure)
        act_tex_itemize = QAction("Bullet List (itemize)", self)
        act_tex_itemize.triggered.connect(
            lambda: self._wrap_selection(
                "\\begin{itemize}\n    \\item ", "\n\\end{itemize}\n"
            )
        )
        act_tex_enumerate = QAction("Numbered List (enumerate)", self)
        act_tex_enumerate.triggered.connect(
            lambda: self._wrap_selection(
                "\\begin{enumerate}\n    \\item ", "\n\\end{enumerate}\n"
            )
        )
        act_tex_cite = QAction("Cite (\\cite{})", self)
        act_tex_cite.setShortcut(QKeySequence("Ctrl+Alt+K"))
        act_tex_cite.triggered.connect(lambda: self._wrap_selection("\\cite{", "}"))
        act_tex_ref = QAction("Ref (\\ref{})", self)
        act_tex_ref.setShortcut(QKeySequence("Ctrl+Alt+R"))
        act_tex_ref.triggered.connect(lambda: self._wrap_selection("\\ref{", "}"))
        act_tex_label = QAction("Label (\\label{})", self)
        act_tex_label.setShortcut(QKeySequence("Ctrl+Alt+L"))
        act_tex_label.triggered.connect(lambda: self._wrap_selection("\\label{", "}"))
        act_tex_comment = QAction("Toggle LaTeX Comment (%)", self)
        act_tex_comment.setShortcut(QKeySequence("Ctrl+Alt+/"))
        act_tex_comment.triggered.connect(self._toggle_tex_comment)
        if "tex_table" in self._ribbon_tex_acts:
            self._ribbon_tex_acts["tex_table"].setShortcut(QKeySequence("Ctrl+Alt+T"))
        for _a in (
            act_tex_bold,
            act_tex_italic,
            act_tex_underline,
            act_tex_sec,
            act_tex_inline_math,
            act_tex_eq,
            act_tex_symbols,
            act_tex_figure,
            act_tex_cite,
            act_tex_ref,
            act_tex_label,
            act_tex_comment,
        ):
            self.addAction(_a)
        ribbon_map = {
            "save": self.act_save,
            "undo": self.act_undo,
            "redo": self.act_redo,
            "find": self.act_find,
            "split": act_ribbon_split,
            "terminal": self.act_term,
            "annotate": self.act_annotate,
            "tex_compile": self.act_tex_compile,
            "tex_view_pdf": act_ribbon_pdf,
            "tex_bold": act_tex_bold,
            "tex_italic": act_tex_italic,
            "tex_underline": act_tex_underline,
            "tex_code": act_tex_code,
            "tex_section": act_tex_sec,
            "tex_inline_math": act_tex_inline_math,
            "tex_eq": act_tex_eq,
            "tex_frac": act_tex_frac,
            "tex_symbols": act_tex_symbols,
            "tex_figure": act_tex_figure,
            "tex_itemize": act_tex_itemize,
            "tex_enumerate": act_tex_enumerate,
            "tex_cite": act_tex_cite,
            "tex_ref": act_tex_ref,
            "tex_label": act_tex_label,
            "tex_comment": act_tex_comment,
            "tex_eq_preview": self.act_eq_prev,
            "tex_spell": self.act_spell,
            **self._ribbon_tex_acts,
            "qm_run": act_ribbon_qm,
            "qm_agymol": act_ribbon_agymol,
            "qm_nav": self.act_qm_nav,
            "py_run": act_ribbon_qm,
            "md_preview": self.act_md_preview,
        }
        self.action_ribbon = ActionRibbon(ribbon_map, self)
        self.action_ribbon.setVisible(
            bool(
                QSettings("AgyEditor", "agemacs").value(
                    "ui/show_ribbon", False, type=bool
                )
            )
        )
        self._main_layout.insertWidget(0, self.action_ribbon)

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

        self.act_auto_sync_nav = QAction(
            "Automatic &Navigation (Source \u2194 PDF/Preview)", self
        )
        self.act_auto_sync_nav.setCheckable(True)
        self.act_auto_sync_nav.setChecked(True)
        self.act_auto_sync_nav.setToolTip(
            "Follow the cursor between the source and the PDF / preview automatically"
        )
        self.act_auto_sync_nav.toggled.connect(self.toggle_auto_sync_nav)
        view_menu.addAction(self.act_auto_sync_nav)

        self.act_tex_log = QAction("Toggle &Compilation Log", self)
        self.act_tex_log.setCheckable(True)
        self.act_tex_log.setChecked(False)
        self.act_tex_log.triggered.connect(self.toggle_tex_log_panel)
        view_menu.addAction(self.act_tex_log)
        view_menu.aboutToShow.connect(
            lambda: self.act_tex_log.setChecked(not self.tex_log_list.isHidden())
        )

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
            act_sl.triggered.connect(
                lambda _c=False, c=code: self.set_spellcheck_language(c)
            )
            spell_lang_menu.addAction(act_sl)
            self._spell_lang_actions[code] = act_sl

        self._custom_keybindings: dict[str, str] = {}
        self._keybinding_registry: list[dict] = [
            {
                "id": "file.new",
                "category": "File",
                "label": "New File",
                "default": "Ctrl+N",
                "obj": self.act_new,
            },
            {
                "id": "file.open",
                "category": "File",
                "label": "Open File...",
                "default": "Ctrl+O",
                "obj": self.act_open,
            },
            {
                "id": "file.quick_open",
                "category": "File",
                "label": "Quick Open...",
                "default": "Ctrl+P",
                "obj": self.act_quick_open,
            },
            {
                "id": "file.save",
                "category": "File",
                "label": "Save",
                "default": "Ctrl+S",
                "obj": self.act_save,
            },
            {
                "id": "edit.find",
                "category": "Edit",
                "label": "Find...",
                "default": "Ctrl+F",
                "obj": self.act_find,
            },
            {
                "id": "edit.replace",
                "category": "Edit",
                "label": "Replace...",
                "default": "Ctrl+H",
                "obj": self.act_replace,
            },
            {
                "id": "edit.goto",
                "category": "Edit",
                "label": "Go to Line...",
                "default": "Ctrl+G",
                "obj": self.act_goto,
            },
            {
                "id": "edit.symbol_outline",
                "category": "Edit",
                "label": "Go to Symbol / Outline...",
                "default": "Ctrl+Shift+O",
                "obj": self.act_symbol_outline,
            },
            {
                "id": "view.next_tab",
                "category": "View",
                "label": "Cycle Tabs in Active Pane",
                "default": "Ctrl+Tab",
                "obj": act_next_tab,
            },
            {
                "id": "view.next_pane",
                "category": "View",
                "label": "Switch Window / Pane",
                "default": "Ctrl+Shift+Tab",
                "obj": act_next_win,
            },
            {
                "id": "view.pdf_focus",
                "category": "View",
                "label": "Switch Focus: Editor <-> PDF",
                "default": "F6",
                "obj": act_pdf_focus,
            },
            {
                "id": "view.md_preview",
                "category": "View",
                "label": "Toggle Live Preview",
                "default": "Ctrl+Shift+M",
                "obj": self.act_md_preview,
            },
            {
                "id": "view.zen",
                "category": "View",
                "label": "Toggle Zen Mode",
                "default": "Ctrl+Shift+Z",
                "obj": self.act_zen,
            },
            {
                "id": "view.annotate",
                "category": "View",
                "label": "Toggle Pen / Annotate Overlay",
                "default": "F8",
                "obj": self.act_annotate,
            },
            {
                "id": "view.terminal",
                "category": "View",
                "label": "Open Terminal Pane",
                "default": "F12",
                "obj": self.act_term,
            },
            {
                "id": "view.run_cmd",
                "category": "View",
                "label": "Run Shell Command...",
                "default": "Ctrl+Shift+R",
                "obj": act_run_cmd,
            },
            {
                "id": "view.switch_buf",
                "category": "View",
                "label": "Switch Buffer / Recent",
                "default": "Ctrl+B",
                "obj": sc_buf,
            },
            {
                "id": "view.new_tab",
                "category": "View",
                "label": "New Tab",
                "default": "Ctrl+T",
                "obj": sc_ntab,
            },
            {
                "id": "view.close_tab",
                "category": "View",
                "label": "Close Tab",
                "default": "Ctrl+Shift+W",
                "obj": sc_ctab,
            },
            {
                "id": "tex.compile",
                "category": "TeX",
                "label": "Compile & View PDF",
                "default": "Ctrl+Shift+B",
                "obj": self.act_tex_compile,
            },
            {
                "id": "tex.slide",
                "category": "TeX",
                "label": "Compile Current Slide (Beamer)",
                "default": "Ctrl+Alt+Return",
                "obj": act_tex_slide,
            },
            {
                "id": "tex.toggle_pdf",
                "category": "TeX",
                "label": "Toggle PDF Pane",
                "default": "Ctrl+Shift+P",
                "obj": self.act_toggle_pdf,
            },
            {
                "id": "tex.eq_preview",
                "category": "TeX",
                "label": "Preview Equation / \\ce{...}",
                "default": "Ctrl+Shift+Q",
                "obj": self.act_eq_prev,
            },
            {
                "id": "tex.fold",
                "category": "TeX",
                "label": "Fold / Unfold Block",
                "default": "Ctrl+Alt+F",
                "obj": act_fold,
            },
            {
                "id": "tex.bold",
                "category": "TeX",
                "label": "Bold (\\textbf{})",
                "default": "Ctrl+Alt+B",
                "obj": act_tex_bold,
            },
            {
                "id": "tex.italic",
                "category": "TeX",
                "label": "Italic (\\textit{})",
                "default": "Ctrl+Alt+I",
                "obj": act_tex_italic,
            },
            {
                "id": "tex.underline",
                "category": "TeX",
                "label": "Underline (\\underline{})",
                "default": "Ctrl+Alt+U",
                "obj": act_tex_underline,
            },
            {
                "id": "tex.section",
                "category": "TeX",
                "label": "Section (\\section{})",
                "default": "Ctrl+Alt+S",
                "obj": act_tex_sec,
            },
            {
                "id": "tex.inline_math",
                "category": "TeX",
                "label": "Inline Math ($...$)",
                "default": "Ctrl+Alt+4",
                "obj": act_tex_inline_math,
            },
            {
                "id": "tex.equation",
                "category": "TeX",
                "label": "Equation Environment",
                "default": "Ctrl+Alt+E",
                "obj": act_tex_eq,
            },
            {
                "id": "tex.figure",
                "category": "TeX",
                "label": "Insert Figure Environment",
                "default": "Ctrl+Alt+G",
                "obj": act_tex_figure,
            },
            {
                "id": "tex.symbols",
                "category": "TeX",
                "label": "Insert Math/Greek Symbol...",
                "default": "Ctrl+Alt+Y",
                "obj": act_tex_symbols,
            },
            {
                "id": "tex.cite",
                "category": "TeX",
                "label": "Cite (\\cite{})",
                "default": "Ctrl+Alt+K",
                "obj": act_tex_cite,
            },
            {
                "id": "tex.ref",
                "category": "TeX",
                "label": "Ref (\\ref{})",
                "default": "Ctrl+Alt+R",
                "obj": act_tex_ref,
            },
            {
                "id": "tex.label",
                "category": "TeX",
                "label": "Label (\\label{})",
                "default": "Ctrl+Alt+L",
                "obj": act_tex_label,
            },
            {
                "id": "tex.comment",
                "category": "TeX",
                "label": "Toggle LaTeX Comment (%)",
                "default": "Ctrl+Alt+/",
                "obj": act_tex_comment,
            },
            {
                "id": "edit.find_in_project",
                "category": "Edit",
                "label": "Find & Replace in Project...",
                "default": "Ctrl+Shift+F",
                "obj": self.act_find_proj,
            },
            {
                "id": "lsp.goto_definition",
                "category": "LSP",
                "label": "Go to Definition",
                "default": "Alt+.",
                "obj": self.act_goto_definition,
            },
            {
                "id": "lsp.hover_docs",
                "category": "LSP",
                "label": "Show Hover Documentation",
                "default": "Alt+Shift+D",
                "obj": self.act_hover_docs,
            },
            {
                "id": "workspace.switch",
                "category": "Workspaces",
                "label": "Switch Workspace...",
                "default": "Ctrl+Alt+W",
                "obj": self.act_switch_workspace,
            },
            {
                "id": "typst.toggle_watch",
                "category": "Typst",
                "label": "Toggle Typst Auto-Watch",
                "default": "Ctrl+Alt+Shift+T",
                "obj": self.act_typst_auto_watch,
            },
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

        KeybindingsDialog(self, initial_tab=0).exec()

    def open_preferences_dialog(self) -> None:
        from keybindings import KeybindingsDialog

        KeybindingsDialog(self, initial_tab=1).exec()

    def apply_feature_settings(
        self,
        *,
        typst_auto_watch: bool | None = None,
        git_gutter_enabled: bool | None = None,
        lsp_enabled: bool | None = None,
        lsp_server_overrides: dict[str, str] | None = None,
    ) -> None:
        if typst_auto_watch is not None:
            self.toggle_typst_auto_watch(typst_auto_watch, remember=False)
        if git_gutter_enabled is not None:
            self._git_gutter_enabled = bool(git_gutter_enabled)
            for pane in self._all_editor_panes():
                for ed in pane.editors():
                    ed.set_git_gutter_enabled(self._git_gutter_enabled)
        if lsp_server_overrides is not None:
            self._lsp_server_overrides = {
                str(k): str(v) for k, v in lsp_server_overrides.items() if str(v).strip()
            }
        if lsp_enabled is not None:
            self._lsp_enabled = bool(lsp_enabled)
            if not self._lsp_enabled:
                self._stop_all_lsp_clients()
                for pane in self._all_editor_panes():
                    for ed in pane.editors():
                        ed.clear_lsp_diagnostics()
            elif self.current_file is not None:
                self._lsp_open_buffer(self.editor, self.current_file)
        self.save_preferences()

    def open_doctor_dialog(self) -> None:
        from doctor import check_environment

        checks = check_environment()
        lines = [
            f"{'OK' if ok else 'MISSING'}  {name}: {detail}"
            for name, ok, detail in checks
        ]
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
            QMessageBox.information(
                self, "User Guide", "README.md was not found in this installation."
            )
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("agemacs — User Guide & Workflows")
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
            "About agemacs",
            "<b>agemacs</b><br>"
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
        self.statusBar().showMessage(
            f"Live spellcheck {'enabled' if checked else 'disabled'}", 2000
        )

    def toggle_spell_hover(self, checked: bool) -> None:
        self._spell_hover_enabled = checked
        for pane in self._all_editor_panes():
            for ed in pane.editors():
                ed._spell_hover_enabled = checked
                if not checked and hasattr(ed, "_spell_hover_timer"):
                    ed._spell_hover_timer.stop()
        self.statusBar().showMessage(
            f"Spellcheck hover suggestions {'enabled' if checked else 'disabled'}", 2000
        )

    def toggle_auto_sync_nav(self, checked: bool, remember: bool = True) -> None:
        """Turn automatic source <-> PDF/preview navigation on or off (manual SyncTeX still works)."""
        self._auto_sync_nav = bool(checked)
        self._last_synced_line = None
        for w in (
            getattr(self, "act_auto_sync_nav", None),
            getattr(self.pdf_preview, "btn_autosync", None),
        ):
            if w is not None and w.isChecked() != bool(checked):
                w.blockSignals(True)
                w.setChecked(bool(checked))
                w.blockSignals(False)
        if not checked:
            for tname in (
                "_src_to_pdf_timer",
                "_pdf_to_src_timer",
                "_src_to_md_timer",
                "_md_to_src_timer",
            ):
                if hasattr(self, tname):
                    getattr(self, tname).stop()
        if remember:
            self._save_pref("auto_sync_nav", bool(checked))
            self.statusBar().showMessage(
                f"Automatic navigation {'on' if checked else 'off'}", 2000
            )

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
        """Adapt the TeX menu and bottom statusbar buttons to the current file type."""
        comp_act = getattr(self, "act_tex_compile", None)
        ext = self.current_file.suffix.lower() if self.current_file else ""
        qm_code = (
            detect_qm_input_code(self.editor.toPlainText(), self.current_file)
            if hasattr(self, "editor")
            else None
        )
        is_qm_out = self._is_qm_output_buffer()
        is_chem_struct = ext in (
            ".xyz",
            ".molden",
            ".mol",
            ".mol2",
            ".sdf",
            ".pdb",
            ".cif",
            ".cube",
            ".cub",
            ".fchk",
            ".wfn",
            ".wfx",
            ".zmat",
        )
        is_tex = ext in (".tex", ".ltx", ".dtx") or (
            not ext
            and hasattr(self, "editor")
            and "\\documentclass" in self.editor.toPlainText()[:500]
        )
        is_previewable = ext in (
            ".md",
            ".markdown",
            ".html",
            ".htm",
            ".csv",
            ".tsv",
            ".json",
        )

        run_label: str | None = None
        if qm_code:
            run_label = f"▶ Run {QM_CODE_DISPLAY.get(qm_code, qm_code.upper())}"
            if comp_act is not None:
                comp_act.setText(
                    f"&Run {QM_CODE_DISPLAY.get(qm_code, qm_code.upper())} Job"
                )
            other_enabled = False
        elif is_qm_out:
            run_label = "QM Analyzer"
            if comp_act is not None:
                comp_act.setText("Toggle &QM Smart Analyzer")
            other_enabled = False
        elif ext == ".py":
            run_label = "▶ Run Script"
            if comp_act is not None:
                comp_act.setText("&Run Script")
            other_enabled = False
        elif is_previewable:
            run_label = "👁 Preview"
            if comp_act is not None:
                comp_act.setText("&Preview")
            other_enabled = False
        elif ext == ".typ":
            run_label = "▶ Compile Typst"
            if comp_act is not None:
                comp_act.setText("&Compile Typst && View PDF")
            other_enabled = True
        elif is_tex:
            run_label = "▶ Compile PDF"
            if comp_act is not None:
                comp_act.setText("&Compile && View PDF")
            other_enabled = True
        else:
            if comp_act is not None:
                comp_act.setText("&Compile && View PDF")
            other_enabled = False

        for act in (
            getattr(self, "act_toggle_pdf", None),
            getattr(self, "act_eq_prev", None),
        ):
            if act is not None:
                act.setEnabled(other_enabled)

        # Context-sensitive bottom statusbar buttons (anti-clutter)
        if hasattr(self, "run_button"):
            if run_label:
                self.run_button.setText(run_label)
                self.run_button.show()
            else:
                self.run_button.hide()
        if hasattr(self, "live_section_button"):
            self.live_section_button.setVisible(bool(is_tex))
        if hasattr(self, "auto_compile_button"):
            self.auto_compile_button.setVisible(bool(is_tex))
        if hasattr(self, "agymolden_button"):
            self.agymolden_button.setVisible(
                bool(qm_code or is_qm_out or is_chem_struct)
            )
        if hasattr(self, "visual_button"):
            self.visual_button.setVisible(bool(is_tex or ext in (".md", ".markdown")))
        if hasattr(self, "comments_button"):
            is_shared = self._shared_info_for_path(self.current_file) is not None
            self.comments_button.setVisible(
                bool(is_tex or is_shared or ext in (".md", ".markdown"))
            )

    def _setup_statusbar(self) -> None:
        from PyQt6.QtWidgets import QSizePolicy

        sb = self.statusBar()
        sb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.pos_label = QLabel("Ln 1, Col 1")
        self.visual_button = QPushButton("View: Code")
        self.visual_button.setFlat(True)
        self.visual_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.visual_button.setToolTip("Click to toggle between Code and Visual view")
        self.visual_button.clicked.connect(
            lambda: self.toggle_visual_mode(self.visual_button.text() == "View: Code")
        )

        self.ui_scale_button = QPushButton("UI: 100%")
        self.ui_scale_button.setFlat(True)
        self.ui_scale_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ui_scale_button.setToolTip(
            "Click to increase/cycle UI & font scale for small screens"
        )
        self.ui_scale_button.clicked.connect(self.cycle_ui_scale)

        self.theme_button = QPushButton("Theme: Light")
        self.theme_button.setFlat(True)
        self.theme_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_button.setToolTip("Click to cycle Light / Dark / High-Contrast Dark")
        self.theme_button.clicked.connect(self.cycle_theme)

        self.mode_button = QPushButton("Mode: Standard")
        self.mode_button.setFlat(True)
        self.mode_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mode_button.setToolTip("Click to cycle Standard / Emacs / Vim keybindings")
        self.mode_button.clicked.connect(self.toggle_mode)

        self.collab_button = QPushButton("Collab: Off")
        self.collab_button.setFlat(True)
        self.collab_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.collab_button.setToolTip(
            "Click for Collab connection info or Quick Connect"
        )
        self.collab_button.clicked.connect(self.show_collab_info_dialog)

        self.comments_button = QPushButton("Comments")
        self.comments_button.setFlat(True)
        self.comments_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.comments_button.setToolTip("Toggle Comments Panel (Ctrl+Alt+C)")
        self.comments_button.clicked.connect(self.toggle_comments_panel)

        self.agymolden_button = QPushButton("AgyMolden")
        self.agymolden_button.setFlat(True)
        self.agymolden_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.agymolden_button.setToolTip(
            "Open current calculation/structure in AgyMolden (Ctrl+Shift+M)"
        )
        self.agymolden_button.clicked.connect(
            lambda: self.open_calculation_in_agymolden() or self.open_in_agymolden()
        )

        self.run_button = QPushButton("▶ Run")
        self.run_button.setFlat(True)
        self.run_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_button.setToolTip(
            "Run / Compile / Preview active document (Ctrl+Enter)"
        )
        self.run_button.clicked.connect(self._on_run_button_clicked)

        self.live_section_button = QPushButton("⚡ Live Section")
        self.live_section_button.setFlat(True)
        self.live_section_button.setCheckable(True)
        self.live_section_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.live_section_button.setToolTip(
            "Auto-compile only the current LaTeX section (or % agemacs:start ... % agemacs:end) when you pause typing (local only, never pushes)"
        )
        self.live_section_button.toggled.connect(self.toggle_live_region_compile)
        self.live_section_button.hide()

        self.auto_compile_button = QPushButton("Auto-Compile: Off")
        self.auto_compile_button.setFlat(True)
        self.auto_compile_button.setCheckable(True)
        self.auto_compile_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_compile_button.setToolTip(
            "Auto-compile LaTeX PDF on save or 15s after you stop typing"
        )
        self.auto_compile_button.toggled.connect(self._on_auto_compile_toggled)
        if hasattr(self, "act_auto_compile"):
            self.act_auto_compile.toggled.connect(self._on_auto_compile_toggled)
        self.auto_compile_button.hide()

        from collab_project import PresenceBar

        self.presence_bar = PresenceBar(self)
        self.presence_bar.user_clicked.connect(self._jump_to_collaborator)
        sb.addPermanentWidget(self.presence_bar)

        # Compact inline Shared Project controls in the bottom bar (zero vertical overhead)
        self.shared_doc_banner = QFrame()
        self.shared_doc_banner.setObjectName("SharedDocBanner")
        sb_lay = QHBoxLayout(self.shared_doc_banner)
        sb_lay.setContentsMargins(6, 1, 6, 1)
        sb_lay.setSpacing(5)
        self.shared_banner_label = QLabel("")
        sb_lay.addWidget(self.shared_banner_label)
        self.btn_shared_join = QPushButton("⚡ Join")
        self.btn_shared_join.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_shared_join.clicked.connect(self.collab_join_current_shared)
        sb_lay.addWidget(self.btn_shared_join)
        self.btn_shared_push = QPushButton("↑ Push")
        self.btn_shared_push.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_shared_push.clicked.connect(self.collab_push_current_shared)
        sb_lay.addWidget(self.btn_shared_push)
        self.btn_shared_copy = QPushButton("Invite")
        self.btn_shared_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_shared_copy.clicked.connect(self.show_collab_info_dialog)
        sb_lay.addWidget(self.btn_shared_copy)
        self.btn_shared_chat = QPushButton("Chat")
        self.btn_shared_chat.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_shared_chat.setToolTip("Open Overleaf-style Project Chat")
        self.btn_shared_chat.clicked.connect(self.toggle_chat_panel)
        sb_lay.addWidget(self.btn_shared_chat)
        self.btn_shared_leave = QPushButton("Leave")
        self.btn_shared_leave.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_shared_leave.clicked.connect(self.collab_disconnect_all)
        sb_lay.addWidget(self.btn_shared_leave)
        self.shared_doc_banner.hide()
        sb.addPermanentWidget(self.shared_doc_banner)

        sb.addPermanentWidget(self.run_button)
        sb.addPermanentWidget(self.live_section_button)
        sb.addPermanentWidget(self.auto_compile_button)
        sb.addPermanentWidget(self.agymolden_button)
        sb.addPermanentWidget(self.collab_button)
        sb.addPermanentWidget(self.comments_button)
        sb.addPermanentWidget(self.pos_label)
        sb.addPermanentWidget(self.visual_button)
        sb.addPermanentWidget(self.ui_scale_button)
        sb.addPermanentWidget(self.theme_button)
        sb.addPermanentWidget(self.mode_button)

    def _connect_editor_signals(self, ed: CodeEditor) -> None:
        ed.cursorPositionChanged.connect(self._update_cursor_status)
        ed.cursorPositionChanged.connect(self._on_cursor_moved_for_sync)
        ed.cursorPositionChanged.connect(self._schedule_collab_cursor)
        ed.modificationChanged.connect(self._update_title)
        ed.textChanged.connect(
            lambda: (
                self._live_region_timer.start()
                if getattr(self, "act_live_region", None)
                and self.act_live_region.isChecked()
                else None
            )
        )
        ed.textChanged.connect(self._schedule_auto_compile_idle)
        ed.textChanged.connect(self._schedule_tex_word_count)
        ed.mode_changed.connect(self._on_mode_changed)
        ed.status_message.connect(self.statusBar().showMessage)
        ed.save_requested.connect(self.save_file)
        ed.save_as_requested.connect(self.save_file_as_minibuffer)
        ed.open_requested.connect(self.open_file_minibuffer)
        ed.find_requested.connect(lambda: self.find_bar.open_and_focus(replace=False))
        ed.find_prev_requested.connect(
            lambda: self.find_bar.open_and_focus(replace=False, backward=True)
        )
        ed.replace_requested.connect(lambda: self.find_bar.open_and_focus(replace=True))
        ed.goto_line_requested.connect(self.goto_line_dialog)
        ed.split_h_requested.connect(lambda: self.split_pane(Qt.Orientation.Vertical))
        ed.split_v_requested.connect(lambda: self.split_pane(Qt.Orientation.Horizontal))
        ed.next_pane_requested.connect(self.focus_next_pane)
        ed.close_other_panes_requested.connect(self.close_other_panes)
        ed.close_current_pane_requested.connect(self.close_current_pane)
        ed.synctex_forward_requested.connect(self.tex_synctex_jump)
        ed.preview_selection_requested.connect(self.tex_preview_equation)
        ed.wikilink_clicked.connect(self._open_obsidian_wikilink)
        ed.image_dropped.connect(self._on_editor_image_dropped)
        ed.goto_definition_requested.connect(self.lsp_goto_definition)
        ed.hover_docs_requested.connect(self._on_editor_hover_requested)
        ed.completion_requested.connect(self._on_editor_completion_requested)
        ed.textChanged.connect(self._schedule_lsp_did_change)
        ed.textChanged.connect(self._update_markdown_preview)
        ed.document().contentsChange.connect(self._on_local_contents_change)

    def _connect_signals(self) -> None:
        self._connect_editor_signals(self.editor)

    def goto_line_dialog(self) -> None:
        line, ok = QInputDialog.getInt(
            self, "Go to Line", "Line number:", 1, 1, max(1, self.editor.blockCount())
        )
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
        pane.tab_bar.currentChanged.connect(
            lambda _idx, p=pane: self._on_pane_tab_changed(p)
        )
        pane.tab_bar.tabCloseRequested.connect(
            lambda idx, p=pane: self._on_pane_tab_close_requested(p, idx)
        )
        pane.split_h_clicked.connect(
            lambda p=pane: self._focus_pane_and(
                p, lambda: self.split_pane(Qt.Orientation.Horizontal)
            )
        )
        pane.split_v_clicked.connect(
            lambda p=pane: self._focus_pane_and(
                p, lambda: self.split_pane(Qt.Orientation.Vertical)
            )
        )
        pane.close_pane_clicked.connect(
            lambda p=pane: self._focus_pane_and(p, self.close_current_pane)
        )

    def _pane_for_editor(self, widget: QWidget | None) -> EditorPane | None:
        w = widget
        while w is not None:
            if isinstance(w, EditorPane):
                return w
            w = w.parentWidget()
        return None

    def _active_pane(self) -> EditorPane:
        return (
            self._pane_for_editor(self.editor)
            or self._pane_for_editor(self.focusWidget())
            or self.findChildren(EditorPane)[0]
        )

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
            elif fp.suffix.lower() == ".typ":
                pdf_path = fp.with_suffix(".pdf")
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
        if (
            checked
            and hasattr(self, "outline_list")
            and not self.outline_list.isHidden()
        ):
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
            elif (
                not is_qm_output
                and not self.qm_nav.isHidden()
                and not self._qm_nav_user_pinned
            ):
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
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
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
            if (
                isinstance(parent_sp, QSplitter)
                and parent_sp.orientation() == Qt.Orientation.Horizontal
            ):
                for ed in list(other_pane.editors()):
                    idx = other_pane.stack.indexOf(ed)
                    if idx >= 0:
                        other_pane.remove_editor_at(idx)
                    fp = getattr(ed, "_file_path", None)
                    has_content = (
                        fp is not None
                        or ed.document().isModified()
                        or ed.document().characterCount() > 1
                    )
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
        out_w = (
            self.outline_list.width() or 200 if not self.outline_list.isHidden() else 0
        )
        nav_w = (
            self.qm_nav.width() or 230
            if hasattr(self, "qm_nav") and not self.qm_nav.isHidden()
            else 0
        )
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
        cur_ed = (
            self.editor
            if self.editor in self.panes
            else (
                self.focusWidget()
                if self.focusWidget() in self.panes
                else self.panes[0]
            )
        )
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
                parent_splitter.insertWidget(
                    parent_splitter.indexOf(cur_pane) + 1, new_pane
                )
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

    def resize_active_pane(
        self, delta: int, orientation: Qt.Orientation = Qt.Orientation.Horizontal
    ) -> None:
        w = self.focusWidget()
        if w is self.pdf_preview.viewport():
            w = self.pdf_preview
        while w:
            p = w.parentWidget()
            if (
                isinstance(p, QSplitter)
                and p.orientation() == orientation
                and p.count() >= 2
            ):
                sp = p
                break
            w = p
        else:
            return
        idx = sp.indexOf(w)
        sizes = sp.sizes()
        visible_others = [
            i
            for i in range(sp.count())
            if i != idx and sp.widget(i).isVisible() and sizes[i] > 0
        ]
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
                sizes = [
                    1000 if sp.widget(i).isVisible() else 0 for i in range(sp.count())
                ]
                sp.setSizes(sizes)
        self._on_splitter_resized()

    def focus_pane_direction(self, d: str) -> None:
        orient = (
            Qt.Orientation.Horizontal if d in ("h", "l") else Qt.Orientation.Vertical
        )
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
                            c_vis = [
                                j
                                for j in range(nxt.count())
                                if not nxt.widget(j).isHidden()
                            ]
                            if not c_vis:
                                return
                            # Pick topmost/leftmost (index 0) when entering a perpendicular split;
                            # pick nearest edge when entering a parallel split.
                            pick = (
                                c_vis[-1]
                                if (nxt.orientation() == orient and step < 0)
                                else c_vis[0]
                            )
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
        orient = (
            Qt.Orientation.Horizontal if d in ("H", "L") else Qt.Orientation.Vertical
        )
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
        keep_ed = (
            self.editor
            if self.editor in self.panes
            else (
                self.focusWidget()
                if self.focusWidget() in self.panes
                else self.panes[0]
            )
        )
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
        if fw is self.qm_nav or (fw is not None and self.qm_nav.isAncestorOf(fw)):
            self.qm_nav.hide()
            self._qm_nav_user_hidden = True
            self.editor.setFocus()
            return
        if fw is self.file_tree or (fw is not None and self.file_tree.isAncestorOf(fw)):
            self.file_tree.hide()
            self.editor.setFocus()
            return
        if fw is self.outline_list or (
            fw is not None and self.outline_list.isAncestorOf(fw)
        ):
            self.outline_list.hide()
            self.editor.setFocus()
            return
        if fw is self.tex_log_list or (
            fw is not None and self.tex_log_list.isAncestorOf(fw)
        ):
            self.toggle_tex_log_panel(False)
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
        cur_ed = (
            self.editor
            if self.editor in self.panes
            else (fw if fw in self.panes else self.panes[-1])
        )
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
        for pane in (
            self._all_editor_panes() if hasattr(self, "editor_splitter") else []
        ):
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
        tip = self._close_pane_tooltip(mode)
        for pane in (
            self._all_editor_panes() if hasattr(self, "editor_splitter") else []
        ):
            pane.btn_close_pane.setToolTip(tip)
        for w in getattr(self, "_closable_side_panes", ()):
            btn = getattr(w, "_pane_close_btn", None)
            if btn is not None:
                btn.setToolTip(tip)
        if hasattr(self, "_keybinding_registry"):
            self._apply_all_keybindings(mode=mode)

    def toggle_visual_mode(self, visual: bool) -> None:
        if (
            not visual
            and self.md_preview.isVisible()
            and self.md_preview.document().isModified()
        ):
            ext = self.current_file.suffix.lower() if self.current_file else ".md"
            new_text = (
                self.md_preview.toMarkdown()
                if ext == ".md"
                else self.md_preview.toPlainText()
            )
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

    def _set_run_button_running(self, running: bool) -> None:
        btn = getattr(self, "run_button", None)
        if btn is None:
            return
        if running:
            btn.setText("■ Stop")
            btn.setToolTip("Stop running job (Chem -> Stop Running QM Job)")
        else:
            btn.setText("▶ Run")
            btn.setToolTip("Run / Compile / Preview active document (Ctrl+Enter)")

    def _schedule_auto_compile_idle(self) -> None:
        if (
            not getattr(self, "act_auto_compile", None)
            or not self.act_auto_compile.isChecked()
        ):
            return
        if self.current_file is None or self.current_file.suffix.lower() not in (
            ".tex",
            ".ltx",
            ".dtx",
        ):
            return
        if not hasattr(self, "_auto_compile_idle_timer"):
            self._auto_compile_idle_timer = QTimer(self)
            self._auto_compile_idle_timer.setSingleShot(True)
            self._auto_compile_idle_timer.setInterval(15000)
            self._auto_compile_idle_timer.timeout.connect(
                self._on_auto_compile_idle_tick
            )
        self._auto_compile_idle_timer.start()

    def _on_auto_compile_idle_tick(self) -> None:
        if (
            not getattr(self, "act_auto_compile", None)
            or not self.act_auto_compile.isChecked()
        ):
            return
        if self.current_file is None or self.current_file.suffix.lower() not in (
            ".tex",
            ".ltx",
            ".dtx",
        ):
            return
        if not self.editor.document().isModified():
            return
        self.tex_compile_and_view(_from_auto=True)

    def _on_auto_compile_toggled(self, checked: bool) -> None:
        checked = bool(checked)
        if not checked and hasattr(self, "_auto_compile_idle_timer"):
            self._auto_compile_idle_timer.stop()
        if (
            hasattr(self, "act_auto_compile")
            and self.act_auto_compile.isChecked() != checked
        ):
            self.act_auto_compile.blockSignals(True)
            self.act_auto_compile.setChecked(checked)
            self.act_auto_compile.blockSignals(False)
        if hasattr(self, "auto_compile_button"):
            if self.auto_compile_button.isChecked() != checked:
                self.auto_compile_button.blockSignals(True)
                self.auto_compile_button.setChecked(checked)
                self.auto_compile_button.blockSignals(False)
            self.auto_compile_button.setText(
                "Auto-Compile: On" if checked else "Auto-Compile: Off"
            )

    def _on_run_button_clicked(self) -> None:
        from PyQt6.QtCore import QProcess

        proc = getattr(self, "_qm_process", None)
        if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
            self.stop_qm_job()
        else:
            self.smart_compile_or_run()

    def _schedule_tex_word_count(self) -> None:
        if not hasattr(self, "_tex_wc_timer"):
            self._tex_wc_timer = QTimer(self)
            self._tex_wc_timer.setSingleShot(True)
            self._tex_wc_timer.setInterval(400)
            self._tex_wc_timer.timeout.connect(self._refresh_tex_word_count)
        self._tex_wc_timer.start()

    def _refresh_tex_word_count(self) -> None:
        if self.current_file is not None and self.current_file.suffix.lower() in (
            ".tex",
            ".ltx",
        ):
            from tex_tools import count_latex_words

            wc = count_latex_words(self.editor.toPlainText())
            self.pos_label.setToolTip(f"LaTeX prose word count: ~{wc} words")
        else:
            self.pos_label.setToolTip("")

    def _update_cursor_status(self) -> None:
        cursor = self.editor.textCursor()
        line = cursor.blockNumber() + 1
        col = cursor.positionInBlock() + 1
        self.pos_label.setText(f"Ln {line}, Col {col}")
        mod = "**" if self.editor.document().isModified() else "--"
        fname = self.current_file.name if self.current_file else "*scratch*"
        mode_str = self.editor.mode.capitalize()
        self.emacs_modeline.setText(
            f"-UUU:{mod}--F1  {fname}   ({line},{col - 1})  ({mode_str})"
        )

    def _update_title(self) -> None:
        if hasattr(self, "action_ribbon"):
            self.action_ribbon.refresh(self.current_file)
        self._schedule_tex_word_count()
        name = self.current_file.name if self.current_file else "Untitled"
        mod = "*" if self.editor.document().isModified() else ""
        shared_info = self._shared_info_for_path(self.current_file)
        prefix = ""
        if shared_info is not None:
            prefix = (
                "● "
                if (self.collab.is_connected() or self.project_sync.is_active())
                else "☁ "
            )
        self.setWindowTitle(f"{prefix}{name}{mod} - agemacs")
        active = self._active_pane() if hasattr(self, "panes") else None
        for pane in self._all_editor_panes() if hasattr(self, "panes") else []:
            pane.update_header(is_active=(pane is active))
        self._sync_toolbar_context()
        self._collab_follow_current_file()
        self._update_shared_doc_banner()

    def new_file(self) -> None:
        pane = self._active_pane()
        cur = pane.current_editor()
        if (
            cur is not None
            and getattr(cur, "_file_path", None) is None
            and not cur.document().isModified()
            and cur.document().characterCount() <= 1
        ):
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
        from qm_runner import has_python_shebang, is_runnable_script

        ext = self.current_file.suffix.lower() if self.current_file else ""
        text = self.editor.toPlainText()
        if ext in (".tex", ".ltx", ".dtx") or (
            ext == "" and ("\\documentclass" in text or "\\begin{document}" in text)
        ):
            self.tex_compile_and_view()
        elif ext == ".typ":
            self.compile_typst_and_view()
        elif ext in (
            ".md",
            ".markdown",
            ".html",
            ".htm",
            ".xhtml",
            ".svg",
            ".csv",
            ".tsv",
            ".json",
            ".xyz",
        ):
            self.toggle_markdown_preview(self.md_preview.isHidden())
        elif detect_qm_input_code(text, self.current_file):
            self.run_qm_input()
        elif self._is_qm_output_buffer():
            self.toggle_qm_navigator(self.qm_nav.isHidden())
        elif ext in (".py", ".pyw") or (ext == "" and has_python_shebang(text)):
            self.run_python_script()
        elif is_runnable_script(self.current_file, text):
            self.run_script_document()
        else:
            self.toggle_markdown_preview(self.md_preview.isHidden())

    def _show_pdf_in_pane(
        self,
        pdf_path: Path,
        consolidate: bool = True,
        cleanup_source_dir: str | None = None,
    ) -> None:
        self.md_preview.hide()
        same_pdf_open = (
            self.pdf_preview.isVisible()
            and self.pdf_preview.current_pdf_path is not None
            and Path(self.pdf_preview.current_pdf_path).resolve()
            == Path(pdf_path).resolve()
        )
        saved_pdf_v = (
            self.pdf_preview.verticalScrollBar().value() if same_pdf_open else None
        )
        saved_pdf_h = (
            self.pdf_preview.horizontalScrollBar().value() if same_pdf_open else None
        )
        saved_ed_v = (
            self.editor.verticalScrollBar().value() if hasattr(self, "editor") else None
        )
        if consolidate:
            self._consolidate_vertical_panes_to_tabs()

        def _on_loaded() -> None:
            if cleanup_source_dir:
                shutil.rmtree(cleanup_source_dir, ignore_errors=True)
            self.pdf_preview.show()
            self._set_preview_half_window(self.pdf_preview)
            self._render_pdf_pages()

            def _after_layout() -> None:
                self._set_preview_half_window(self.pdf_preview)
                self._render_pdf_pages()
                # Preserve source editor scroll position
                if saved_ed_v is not None and hasattr(self, "editor"):
                    ed_sb = self.editor.verticalScrollBar()
                    ed_sb.setValue(min(saved_ed_v, ed_sb.maximum()))
                # Preserve PDF/visual scroll position when recompiling the same PDF;
                # only jump via SyncTeX when opening a PDF for the first time.
                if same_pdf_open and saved_pdf_v is not None:
                    sb = self.pdf_preview.verticalScrollBar()
                    sb.setValue(min(saved_pdf_v, sb.maximum()))
                    if saved_pdf_h is not None:
                        hsb = self.pdf_preview.horizontalScrollBar()
                        hsb.setValue(min(saved_pdf_h, hsb.maximum()))
                elif (
                    hasattr(self, "editor")
                    and self.current_file
                    and self.current_file.suffix.lower() in (".tex", ".ltx", ".dtx")
                ):
                    c = self.editor.textCursor()
                    if not cleanup_source_dir and hasattr(self, "tex_synctex_jump"):
                        self.tex_synctex_jump(
                            c.blockNumber() + 1, c.positionInBlock() + 1
                        )
                    else:
                        sb = self.pdf_preview.verticalScrollBar()
                        total_blocks = max(1, self.editor.blockCount())
                        frac = min(1.0, max(0.0, c.blockNumber() / total_blocks))
                        if sb.maximum() > 0:
                            sb.setValue(int(frac * sb.maximum()))

            QTimer.singleShot(50, _after_layout)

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
            QTimer.singleShot(
                0,
                lambda s=sp, sw=side_w, d=dlg: s.setSizes(
                    [sw, max(460, d.width() - sw - 24)]
                ),
            )

    @staticmethod
    def _close_pane_tooltip(mode: str) -> str:
        if mode == "vim":
            return "Close Pane (C-w c / C-w q)"
        if mode == "standard":
            return "Close Pane (Ctrl+W)"
        return "Close Pane (C-x 0)"

    def _attach_pane_close_button(self, pane: QWidget, on_close) -> None:
        btn = QPushButton("✕", pane)
        btn.setFixedSize(20, 20)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(self._close_pane_tooltip(getattr(self.editor, "mode", "emacs")))
        btn.setStyleSheet(
            "QPushButton { background: rgba(128,128,128,0.22); border: 1px solid rgba(128,128,128,0.35); "
            "border-radius: 3px; font-size: 11px; font-weight: bold; padding: 0; }"
            "QPushButton:hover { background: rgba(220,60,60,0.85); color: white; }"
        )
        btn.clicked.connect(on_close)
        btn.move(max(0, pane.width() - 24), 4)
        btn.raise_()
        pane._pane_close_btn = btn
        if not hasattr(self, "_closable_side_panes"):
            self._closable_side_panes: list[QWidget] = []
        self._closable_side_panes.append(pane)
        pane.installEventFilter(self)
        if hasattr(pane, "viewport") and callable(pane.viewport):
            pane.viewport().installEventFilter(self)

    def _handle_side_pane_close_key(self, event) -> bool:
        mode = getattr(self.editor, "mode", "emacs")
        key = event.key()
        mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)

        if key == Qt.Key.Key_Escape or (
            ctrl and not shift and not alt and key == Qt.Key.Key_G
        ):
            if hasattr(self, "minibuffer") and not self.minibuffer.isHidden():
                self.minibuffer.cancel()
                return True

        if mode == "standard":
            if ctrl and not shift and not alt and key == Qt.Key.Key_W:
                self.close_current_pane()
                return True
            return False

        if mode == "emacs":
            if self._pane_close_prefix == "C-x":
                self._pane_close_prefix = ""
                if not ctrl and not alt and key == Qt.Key.Key_0:
                    self.close_current_pane()
                    return True
                return False
            if ctrl and not shift and not alt and key == Qt.Key.Key_X:
                self._pane_close_prefix = "C-x"
                self.statusBar().showMessage("C-x-", 2000)
                return True
            return False

        if mode == "vim":
            if self._pane_close_prefix == "C-w":
                self._pane_close_prefix = ""
                if not ctrl and not alt and key in (Qt.Key.Key_C, Qt.Key.Key_Q):
                    self.close_current_pane()
                    return True
                return False
            if ctrl and not shift and not alt and key == Qt.Key.Key_W:
                self._pane_close_prefix = "C-w"
                self.statusBar().showMessage("C-w-", 2000)
                return True
            return False
        return False

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.Resize and hasattr(obj, "_pane_close_btn"):
            btn = obj._pane_close_btn
            btn.move(max(0, obj.width() - 24), 4)
            btn.raise_()
        if isinstance(obj, QFileDialog) and event.type() == QEvent.Type.Show:
            self._polish_file_dialog(obj)
        if event.type() == QEvent.Type.ShortcutOverride:
            is_own_window = (not isinstance(obj, QWidget)) or (obj.window() is self)
            if is_own_window and _is_ctrl_enter_event(event):
                event.accept()
                return True
            mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
            key = event.key()
            if mods == Qt.KeyboardModifier.ControlModifier and key in (
                Qt.Key.Key_Left,
                Qt.Key.Key_Right,
                Qt.Key.Key_Up,
                Qt.Key.Key_Down,
                Qt.Key.Key_Tab,
            ):
                event.accept()
                return True
            if isinstance(obj, CodeEditor):
                if obj.mode == "emacs":
                    if mods == Qt.KeyboardModifier.ControlModifier and key in (
                        Qt.Key.Key_A,
                        Qt.Key.Key_B,
                        Qt.Key.Key_D,
                        Qt.Key.Key_E,
                        Qt.Key.Key_F,
                        Qt.Key.Key_G,
                        Qt.Key.Key_H,
                        Qt.Key.Key_K,
                        Qt.Key.Key_L,
                        Qt.Key.Key_N,
                        Qt.Key.Key_O,
                        Qt.Key.Key_P,
                        Qt.Key.Key_R,
                        Qt.Key.Key_S,
                        Qt.Key.Key_T,
                        Qt.Key.Key_V,
                        Qt.Key.Key_W,
                        Qt.Key.Key_X,
                        Qt.Key.Key_Y,
                        Qt.Key.Key_Space,
                        Qt.Key.Key_Slash,
                        Qt.Key.Key_Underscore,
                    ):
                        event.accept()
                        return True
                    if mods == Qt.KeyboardModifier.AltModifier and key in (
                        Qt.Key.Key_B,
                        Qt.Key.Key_D,
                        Qt.Key.Key_F,
                        Qt.Key.Key_V,
                        Qt.Key.Key_W,
                        Qt.Key.Key_Y,
                        Qt.Key.Key_G,
                        Qt.Key.Key_Q,
                        Qt.Key.Key_M,
                        Qt.Key.Key_U,
                        Qt.Key.Key_L,
                        Qt.Key.Key_C,
                        Qt.Key.Key_Less,
                        Qt.Key.Key_Greater,
                        Qt.Key.Key_Percent,
                        Qt.Key.Key_Backspace,
                    ):
                        event.accept()
                        return True
                elif obj.mode == "vim":
                    if mods == Qt.KeyboardModifier.ControlModifier and key in (
                        Qt.Key.Key_B,
                        Qt.Key.Key_D,
                        Qt.Key.Key_F,
                        Qt.Key.Key_R,
                        Qt.Key.Key_U,
                        Qt.Key.Key_V,
                        Qt.Key.Key_W,
                        Qt.Key.Key_A,
                        Qt.Key.Key_X,
                        Qt.Key.Key_O,
                        Qt.Key.Key_I,
                        Qt.Key.Key_N,
                        Qt.Key.Key_P,
                    ):
                        event.accept()
                        return True
            if mods == (
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
            ) and event.key() in (
                Qt.Key.Key_Tab,
                Qt.Key.Key_Backtab,
            ):
                event.accept()
                return True
        if event.type() == QEvent.Type.KeyPress:
            is_own_window = (not isinstance(obj, QWidget)) or (obj.window() is self)
            if is_own_window and _is_ctrl_enter_event(event):
                self.smart_compile_or_run()
                return True
            mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
            key = event.key()
            if mods == (
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
            ):
                if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                    self.focus_next_pane()
                    return True
            if mods == Qt.KeyboardModifier.ControlModifier:
                if key == Qt.Key.Key_Left:
                    self.resize_active_pane(40, Qt.Orientation.Horizontal)
                    return True
                if key == Qt.Key.Key_Right:
                    self.resize_active_pane(-40, Qt.Orientation.Horizontal)
                    return True
                if key == Qt.Key.Key_Up:
                    self.resize_active_pane(40, Qt.Orientation.Vertical)
                    return True
                if key == Qt.Key.Key_Down:
                    self.resize_active_pane(-40, Qt.Orientation.Vertical)
                    return True
                if key == Qt.Key.Key_Tab:
                    self.next_tab()
                    return True
        md_p = getattr(self, "md_preview", None)
        if (
            md_p is not None
            and obj in (md_p, md_p.viewport())
            and event.type() == QEvent.Type.MouseButtonDblClick
        ):
            self._on_md_preview_double_clicked(event)
            return True
        if event.type() == QEvent.Type.KeyPress:
            for sp in getattr(self, "_closable_side_panes", ()):
                vp = (
                    sp.viewport()
                    if hasattr(sp, "viewport") and callable(sp.viewport)
                    else None
                )
                if obj is sp or (vp is not None and obj is vp):
                    if self._handle_side_pane_close_key(event):
                        return True
                    break
        pdf_p = getattr(self, "pdf_preview", None)
        if pdf_p is not None and obj in (pdf_p, pdf_p.viewport()):
            if event.type() == QEvent.Type.Wheel and (
                event.modifiers() & Qt.KeyboardModifier.ControlModifier
            ):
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
        for menu in (
            self.menuBar().findChildren(type(self.menuBar()).__mro__[0])
            if False
            else []
        ):
            pass
        for act in self.findChildren(QAction):
            if id(act) in seen or act.isSeparator() or not act.text().strip():
                continue
            seen.add(id(act))
            label = act.text().replace("&", "").strip()
            commands.append((label, act.shortcut().toString(), "Menu", act.trigger))
        dlg = CommandPaletteDialog(
            commands,
            self,
            theme=THEMES[self._theme],
            ui_scale=getattr(self, "_ui_scale", 1.0),
        )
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
            ui_scale=getattr(self, "_ui_scale", 1.0),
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
        from project_search import ProjectSearchDialog

        base = self.current_file.parent if self.current_file else Path.cwd()
        dlg = getattr(self, "_project_search_dlg", None)
        if dlg is None:
            dlg = ProjectSearchDialog(base, self)
            dlg.jump_requested.connect(self._jump_to_project_search_hit)
            dlg.files_modified.connect(self._reload_files_after_project_replace)
            self._project_search_dlg = dlg
        else:
            dlg.root_edit.setText(str(base))
        sel = self.editor.textCursor().selectedText() if hasattr(self, "editor") else ""
        if sel and "\u2029" not in sel:
            dlg.query_edit.setText(sel)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        dlg.query_edit.setFocus()
        dlg.query_edit.selectAll()

    def _jump_to_project_search_hit(self, fpath: str, line_no: int) -> None:
        p = Path(fpath)
        if not p.is_file():
            return
        if not self.current_file or p.resolve() != self.current_file.resolve():
            if not self._confirm_discard():
                return
            self.open_file(str(p), line=line_no)
        else:
            self.editor.goto_line(line_no)
            self.editor.setFocus()

    def _reload_files_after_project_replace(self, modified_paths: list[str]) -> None:
        resolved_targets = {str(Path(p).resolve()): Path(p) for p in modified_paths}
        for pane in self._all_editor_panes():
            for ed in pane.editors():
                efp = getattr(ed, "_file_path", None)
                if efp is None:
                    continue
                key = str(Path(efp).resolve())
                if key not in resolved_targets or ed.document().isModified():
                    continue
                try:
                    new_text = resolved_targets[key].read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                pos = ed.textCursor().position()
                vpos = ed.verticalScrollBar().value()
                ed.setPlainText(new_text)
                c = ed.textCursor()
                c.setPosition(min(pos, len(new_text)))
                ed.setTextCursor(c)
                ed.verticalScrollBar().setValue(vpos)
                ed.document().setModified(False)
                self._remember_disk(resolved_targets[key])
                ed.refresh_git_gutter()
        self._update_title()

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
                skip_dirs = {
                    ".git",
                    ".venv",
                    "venv",
                    "__pycache__",
                    "node_modules",
                    ".mypy_cache",
                    ".pytest_cache",
                }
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
                                for idx, line in enumerate(
                                    p.read_text(
                                        encoding="utf-8", errors="ignore"
                                    ).splitlines(),
                                    start=1,
                                ):
                                    if q in line:
                                        matches.append(
                                            (
                                                str(p),
                                                idx,
                                                f"{p.name}:{idx}: {line.strip()[:80]}",
                                            )
                                        )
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

    def _on_project_search_done(
        self, q: str, matches: list[tuple[str, int, str]]
    ) -> None:
        self.tex_log_list.clear()
        for fpath, idx, display in matches:
            item = QListWidgetItem(display)
            item.setData(Qt.ItemDataRole.UserRole, (fpath, idx))
            self.tex_log_list.addItem(item)
        if self.tex_log_list.count():
            self.tex_log_list.show()
            self.statusBar().showMessage(
                f"Found {len(matches)} match(es) for '{q}'", 3000
            )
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
        if hasattr(self, "save_preferences"):
            self.save_preferences()
        self.statusBar().showMessage(f"PDF Render Quality: {dpi} DPI", 2500)
        cur_pdf = getattr(self.pdf_preview, "current_pdf_path", None)
        if cur_pdf and Path(cur_pdf).exists() and not self.pdf_preview.isHidden():
            self._show_pdf_in_pane(Path(cur_pdf))

    def _ensure_source_pane_for_visual_jump(
        self, src_path: Path | None, line_num: int | None = None
    ) -> None:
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
                if (
                    src is not None
                    and src.exists()
                    and (
                        not self.current_file
                        or src.resolve() != self.current_file.resolve()
                    )
                )
                else self.editor.toPlainText()
            )
            ext = src.suffix.lower() if src is not None else ".md"
            ratio = c.block().blockNumber() / float(
                max(1, self.md_preview.document().blockCount() - 1)
            )
            target_line = find_source_line_for_preview_text(
                src_text, snippet, ratio=ratio, ext=ext
            )
        self._ensure_source_pane_for_visual_jump(src, line_num=target_line)
        msg = (
            f"Source -> Line {target_line}"
            if target_line
            else "Switched to source pane"
        )
        self.statusBar().showMessage(msg, 2000)

    def toggle_annotation_overlay(self, checked: bool) -> None:
        """Toggle the full-window transparent Pen / Annotate overlay (from AgyMolden)."""
        if getattr(self, "annotation_overlay", None) is None:
            from PyQt6.QtWidgets import QApplication
            from annotation_overlay import (
                AnnotationOverlay,
                GlobalAnnotationShortcutFilter,
            )

            target = self.centralWidget() or self
            self.annotation_overlay = AnnotationOverlay(target)
            self.annotation_overlay.drawing_mode_changed.connect(
                self._sync_annotate_action
            )
            app = QApplication.instance()
            if app is not None and not getattr(app, "_agemacs_annot_filter", None):
                flt = GlobalAnnotationShortcutFilter(app)
                app.installEventFilter(flt)
                app._agemacs_annot_filter = flt
        self.annotation_overlay.set_drawing_enabled(bool(checked))

    def _sync_annotate_action(self, enabled: bool) -> None:
        if hasattr(self, "act_annotate") and self.act_annotate.isChecked() != bool(
            enabled
        ):
            self.act_annotate.blockSignals(True)
            self.act_annotate.setChecked(bool(enabled))
            self.act_annotate.blockSignals(False)

    def toggle_action_ribbon(self, checked: bool) -> None:
        QSettings("AgyEditor", "agemacs").setValue("ui/show_ribbon", bool(checked))
        if hasattr(self, "action_ribbon"):
            self.action_ribbon.setVisible(bool(checked))
            if checked:
                self.action_ribbon.refresh(self.current_file)

    def customize_action_ribbon(self) -> None:
        from ribbon_bar import CustomizeRibbonDialog

        if not hasattr(self, "action_ribbon"):
            return
        dlg = CustomizeRibbonDialog(self.action_ribbon._enabled_ids, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.action_ribbon.set_enabled_ids(dlg.selected_ids(), self.current_file)

    def toggle_zen_mode(self, checked: bool) -> None:
        self.menuBar().setVisible(not checked)
        self.statusBar().setVisible(not checked)
        if not hasattr(self, "zen_exit_btn"):
            self.zen_exit_btn = QPushButton("Exit Zen Mode (Ctrl+Shift+Z)", self)
            self.zen_exit_btn.setFlat(True)
            self.zen_exit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.zen_exit_btn.clicked.connect(
                lambda: (self.act_zen.setChecked(False), self.toggle_zen_mode(False))
            )
            self._main_layout.addWidget(self.zen_exit_btn)
        self.zen_exit_btn.setVisible(bool(checked))
        if hasattr(self, "action_ribbon"):
            if checked:
                self.action_ribbon.hide()
            else:
                self.action_ribbon.setVisible(
                    bool(
                        QSettings("AgyEditor", "agemacs").value(
                            "ui/show_ribbon", False, type=bool
                        )
                    )
                )
        if checked:
            self.file_tree.hide()
            self.outline_list.hide()
            self.emacs_hint_bar.hide()
            self.editor.setViewportMargins(
                self.editor.line_number_area_width() + 80, 20, 80, 20
            )
        else:
            self.editor.update_line_number_area_width(0)
            self.emacs_hint_bar.hide()

    def _on_editor_image_dropped(self, img_path: str) -> None:
        """Copy/convert a dropped figure into the project and insert the format-appropriate snippet."""
        from tex_pro_tools import import_dropped_figure

        try:
            _, snippet, notice = import_dropped_figure(
                img_path,
                self.current_file,
                self.editor.toPlainText(),
            )
        except OSError as exc:
            self.statusBar().showMessage(
                f"Could not import dropped figure: {exc}", 4000
            )
            return
        self.editor.textCursor().insertText(snippet)
        self.statusBar().showMessage(notice, 4500)

    def _open_obsidian_wikilink(self, target: str) -> None:
        """Open (or create) an Obsidian [[WikiLink]] target relative to the current file/vault."""
        from preview_pane import resolve_obsidian_target

        base_dir = (
            self.current_file.parent if self.current_file is not None else Path.cwd()
        )
        resolved = resolve_obsidian_target(target, base_dir)
        if resolved is not None:
            self.open_file(str(resolved))
            self.statusBar().showMessage(f"Opened WikiLink: {resolved.name}", 3000)
            return
        clean = target.split("#", 1)[0].split("|", 1)[0].strip()
        if not clean:
            return
        new_path = base_dir / (clean if Path(clean).suffix else f"{clean}.md")
        try:
            new_path.parent.mkdir(parents=True, exist_ok=True)
            if not new_path.exists():
                new_path.write_text(f"# {Path(clean).stem}\n\n", encoding="utf-8")
            self.open_file(str(new_path))
            self.statusBar().showMessage(
                f"Created WikiLink note: {new_path.name}", 3000
            )
        except OSError as exc:
            self.statusBar().showMessage(
                f"Could not open WikiLink '{target}': {exc}", 4000
            )

    def _wrap_selection(self, prefix: str, suffix: str) -> None:
        c = self.editor.textCursor()
        text = c.selectedText().replace("\u2029", "\n")
        c.insertText(f"{prefix}{text}{suffix}")

    def _insert_tex_figure(self) -> None:
        c = self.editor.textCursor()
        sel = c.selectedText().replace("\u2029", "\n").strip() or "figure.png"
        snippet = (
            "\\begin{figure}[htbp]\n"
            "    \\centering\n"
            f"    \\includegraphics[width=0.8\\linewidth]{{{sel}}}\n"
            "    \\caption{Caption}\n"
            "    \\label{fig:label}\n"
            "\\end{figure}\n"
        )
        c.insertText(snippet)

    def _toggle_tex_comment(self) -> None:
        from PyQt6.QtGui import QTextCursor

        c = self.editor.textCursor()
        doc = self.editor.document()
        start_blk = doc.findBlock(c.selectionStart()).blockNumber()
        end_blk = doc.findBlock(c.selectionEnd()).blockNumber()
        lines = [doc.findBlockByNumber(i).text() for i in range(start_blk, end_blk + 1)]
        all_commented = all(
            ln.lstrip().startswith("%") for ln in lines if ln.strip()
        ) and any(ln.strip() for ln in lines)
        c.beginEditBlock()
        for i in range(start_blk, end_blk + 1):
            blk = doc.findBlockByNumber(i)
            txt = blk.text()
            lc = self.editor.textCursor()
            lc.setPosition(blk.position())
            if all_commented:
                idx = txt.find("%")
                if idx >= 0:
                    lc.setPosition(blk.position() + idx)
                    n_del = 2 if txt[idx : idx + 2] == "% " else 1
                    lc.setPosition(
                        blk.position() + idx + n_del, QTextCursor.MoveMode.KeepAnchor
                    )
                    lc.removeSelectedText()
            else:
                lc.insertText("% ")
        c.endEditBlock()

    def _show_tex_symbols_menu(self) -> None:
        from PyQt6.QtGui import QCursor

        menu = QMenu(self)
        groups = [
            (
                "Greek",
                [
                    ("α  \\alpha", "\\alpha"),
                    ("β  \\beta", "\\beta"),
                    ("γ  \\gamma", "\\gamma"),
                    ("δ  \\delta", "\\delta"),
                    ("ε  \\varepsilon", "\\varepsilon"),
                    ("θ  \\theta", "\\theta"),
                    ("λ  \\lambda", "\\lambda"),
                    ("μ  \\mu", "\\mu"),
                    ("π  \\pi", "\\pi"),
                    ("σ  \\sigma", "\\sigma"),
                    ("φ  \\phi", "\\phi"),
                    ("ω  \\omega", "\\omega"),
                    ("Δ  \\Delta", "\\Delta"),
                    ("Ω  \\Omega", "\\Omega"),
                ],
            ),
            (
                "Relations && Operators",
                [
                    ("±  \\pm", "\\pm"),
                    ("×  \\times", "\\times"),
                    ("·  \\cdot", "\\cdot"),
                    ("≤  \\le", "\\le"),
                    ("≥  \\ge", "\\ge"),
                    ("≠  \\neq", "\\neq"),
                    ("≈  \\approx", "\\approx"),
                    ("≡  \\equiv", "\\equiv"),
                    ("∞  \\infty", "\\infty"),
                ],
            ),
            (
                "Calculus && Arrows",
                [
                    ("∂  \\partial", "\\partial"),
                    ("∇  \\nabla", "\\nabla"),
                    ("∑  \\sum", "\\sum"),
                    ("∫  \\int", "\\int"),
                    ("√  \\sqrt{}", "\\sqrt{}"),
                    ("→  \\to", "\\to"),
                    ("⇒  \\Rightarrow", "\\Rightarrow"),
                    ("↔  \\leftrightarrow", "\\leftrightarrow"),
                ],
            ),
        ]
        for group_name, items in groups:
            sub = menu.addMenu(group_name)
            for label, cmd in items:
                act = sub.addAction(label)
                act.triggered.connect(
                    lambda _chk=False, s=cmd: self.editor.textCursor().insertText(s)
                )
        menu.exec(QCursor.pos())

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
        lst.itemDoubleClicked.connect(
            lambda it: (self.open_file(it.text()), dlg.accept())
        )
        lay.addWidget(lst)
        if dlg.exec() and lst.currentItem():
            self.open_file(lst.currentItem().text())

    def show_history_viewer(self) -> None:
        import difflib

        if not self.current_file:
            QMessageBox.information(
                self, "Version History", "Open or save a file first."
            )
            return
        hist_dir = self.current_file.parent / ".agemacs_history"
        if not hist_dir.is_dir():
            hist_dir = self.current_file.parent / ".agemacs_snapshots"
        snaps = (
            sorted(hist_dir.glob(f"{self.current_file.name}.*.bak"), reverse=True)
            if hist_dir.is_dir()
            else []
        )
        if not snaps:
            QMessageBox.information(
                self,
                "Version History",
                f"No snapshots found yet for {self.current_file.name}.\nSnapshots are saved automatically when compiling.",
            )
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Version History & Diff — {self.current_file.name}")
        dlg.resize(820, 520)
        lay = QVBoxLayout(dlg)
        split = QSplitter(Qt.Orientation.Horizontal)
        lst = QListWidget()
        diff_view = QPlainTextEdit()
        diff_view.setReadOnly(True)
        diff_view.setFont(self.editor.font())
        for s in snaps:
            parts = s.stem.split(".")
            stamp = parts[-1] if len(parts) >= 2 else s.name
            label = (
                f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]} {stamp[9:11]}:{stamp[11:13]}:{stamp[13:15]}"
                if len(stamp) >= 15 and "_" in stamp
                else stamp
            )
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, str(s))
            lst.addItem(it)
        split.addWidget(lst)
        split.addWidget(diff_view)
        split.setSizes([220, 580])
        lay.addWidget(split, 1)

        cur_lines = self.editor.toPlainText().splitlines(keepends=True)

        def _on_select(it: QListWidgetItem) -> None:
            p = Path(str(it.data(Qt.ItemDataRole.UserRole)))
            snap_lines = p.read_text(encoding="utf-8", errors="replace").splitlines(
                keepends=True
            )
            diff = list(
                difflib.unified_diff(
                    snap_lines, cur_lines, fromfile=it.text(), tofile="Current"
                )
            )
            diff_view.setPlainText(
                "".join(diff) if diff else "(No differences from current version)"
            )

        def _restore() -> None:
            it = lst.currentItem()
            if not it:
                return
            p = Path(str(it.data(Qt.ItemDataRole.UserRole)))
            self.editor.setPlainText(p.read_text(encoding="utf-8", errors="replace"))
            self.statusBar().showMessage(f"Restored snapshot {it.text()}", 3000)
            dlg.accept()

        btn_row = QHBoxLayout()
        btn_restore = QPushButton("Restore Selected Version")
        btn_restore.clicked.connect(_restore)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(dlg.reject)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_restore)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)
        lst.itemClicked.connect(_on_select)
        if lst.count() > 0:
            lst.setCurrentRow(0)
            _on_select(lst.item(0))
        dlg.exec()

    def _show_grammar_results(
        self, title: str, items: list[tuple[int, str]], fixes: list[dict] | None = None
    ) -> None:
        self._highlight_grammar_lines(items)
        if not items:
            QMessageBox.information(self, title, "No grammar or prose issues found.")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"{title} ({len(items)} issue(s))")
        dlg.resize(660, 420)
        lay = QVBoxLayout(dlg)
        lst = QListWidget()
        for idx, (line_no, msg) in enumerate(items):
            it = QListWidgetItem(f"Line {line_no}: {msg}")
            it.setData(Qt.ItemDataRole.UserRole, (line_no, idx))
            lst.addItem(it)
        lay.addWidget(lst)

        fix_row = QHBoxLayout()
        fix_combo = QComboBox()
        btn_apply = QPushButton("Apply Fix")
        btn_apply.setEnabled(False)
        fix_row.addWidget(QLabel("Suggestion:"))
        fix_row.addWidget(fix_combo, 1)
        fix_row.addWidget(btn_apply)
        lay.addLayout(fix_row)

        def _on_select(it: QListWidgetItem) -> None:
            line_no, idx = it.data(Qt.ItemDataRole.UserRole)
            self.editor.goto_line(int(line_no))
            fix_combo.clear()
            f = fixes[idx] if fixes and idx < len(fixes) else None
            repls = f.get("replacements", []) if f else []
            if repls and not f.get("applied"):
                fix_combo.addItems(repls)
                btn_apply.setEnabled(True)
            else:
                btn_apply.setEnabled(False)

        def _apply_fix() -> None:
            it = lst.currentItem()
            if not it or not fixes:
                return
            _line_no, idx = it.data(Qt.ItemDataRole.UserRole)
            f = fixes[idx]
            repl = fix_combo.currentText()
            if not repl or f.get("applied"):
                return
            start = int(f["start"])
            length = int(f["length"])
            c = self.editor.textCursor()
            c.setPosition(start)
            c.setPosition(start + length, c.MoveMode.KeepAnchor)
            c.insertText(repl)
            self.editor.setTextCursor(c)
            delta = len(repl) - length
            f["applied"] = True
            for other in fixes:
                if not other.get("applied") and int(other["start"]) > start:
                    other["start"] = int(other["start"]) + delta
            it.setText(f"[Fixed] {it.text()}")
            btn_apply.setEnabled(False)

        lst.itemClicked.connect(_on_select)
        lst.itemDoubleClicked.connect(lambda _it: dlg.accept())
        btn_apply.clicked.connect(_apply_fix)
        dlg.exec()

    def grammar_check_lightweight(self) -> None:
        text = self.editor.toPlainText()
        items: list[tuple[int, str]] = []
        ext = self.current_file.suffix.lower() if self.current_file else ".txt"

        # 1. Optional external lightweight linters (vale or proselint)
        if shutil.which("vale") and self.current_file and self.current_file.exists():
            try:
                res = subprocess.run(
                    ["vale", "--output=JSON", str(self.current_file)],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=15,
                )
            except (OSError, subprocess.TimeoutExpired):
                res = None
            if res is not None:
                try:
                    data = json.loads(res.stdout or "{}")
                    for alerts in data.values():
                        for a in alerts:
                            items.append(
                                (
                                    int(a.get("Line", 1)),
                                    f"[vale] {a.get('Message', '')}",
                                )
                            )
                except json.JSONDecodeError:
                    pass
        elif (
            shutil.which("proselint")
            and self.current_file
            and self.current_file.exists()
        ):
            try:
                res = subprocess.run(
                    ["proselint", str(self.current_file)],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=15,
                )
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
                    items.append(
                        (
                            idx,
                            "Use '~' before \\cite/\\ref to prevent awkward line breaks",
                        )
                    )
                if '"' in line and not stripped.startswith("\\"):
                    items.append(
                        (idx, "Straight double quote '\"' in TeX (prefer ``...'' )")
                    )

        self._show_grammar_results("Lightweight Grammar & Prose Check", items)

    @staticmethod
    def _strip_latex_for_grammar(text: str) -> str:
        """Replace common LaTeX commands/math with spaces while preserving line numbers."""

        def _blank(m: re.Match) -> str:
            return re.sub(r"[^\n]", " ", m.group(0))

        cleaned = re.sub(r"%[^\n]*", _blank, text)
        cleaned = re.sub(r"\$\$[\s\S]*?\$\$|\$[^$\n]+\$", _blank, cleaned)
        cleaned = re.sub(
            r"\\(?:cite|ref|eqref|label|usepackage|documentclass|begin|end)\b(?:\[[^\]]*\])?(?:\{[^}]*\})?",
            _blank,
            cleaned,
        )
        cleaned = re.sub(r"\\[a-zA-Z]+\*?", " ", cleaned)
        return cleaned

    def grammar_check_languagetool(self, selection_only: bool = False) -> None:
        import urllib.parse
        import urllib.request
        from PyQt6.QtCore import QThread, pyqtSignal

        cursor = self.editor.textCursor()
        line_offset = 0
        char_offset = 0
        if selection_only and cursor.hasSelection():
            raw_text = cursor.selectedText().replace("\u2029", "\n")
            char_offset = cursor.selectionStart()
            c_start = self.editor.textCursor()
            c_start.setPosition(char_offset)
            line_offset = c_start.blockNumber()
        else:
            raw_text = self.editor.toPlainText()
        if not raw_text.strip():
            return
        text = self._strip_latex_for_grammar(raw_text)
        if len(text) > 20000:
            text = text[:20000]
            self.statusBar().showMessage(
                "LanguageTool API: checking first 20,000 characters", 3000
            )
        self.statusBar().showMessage(
            "Checking grammar with LanguageTool API (async)...", 5000
        )

        class _LtWorker(QThread):
            done = pyqtSignal(object, str)

            def run(self_w) -> None:
                payload = urllib.parse.urlencode(
                    {"text": text, "language": "auto"}
                ).encode("utf-8")
                req = urllib.request.Request(
                    "https://api.languagetool.org/v2/check",
                    data=payload,
                    headers={
                        "Content-Type": "application/x-www-form-urlencoded",
                        "User-Agent": "agemacs/1.0",
                    },
                )
                try:
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                    self_w.done.emit(data, "")
                except Exception as exc:
                    self_w.done.emit(None, str(exc))

        def _on_done(data, err: str) -> None:
            if err or data is None:
                QMessageBox.warning(
                    self,
                    "LanguageTool API Error",
                    f"Could not reach LanguageTool API:\n{err}",
                )
                return
            items: list[tuple[int, str]] = []
            fixes: list[dict] = []
            for m in data.get("matches", []):
                offset = int(m.get("offset", 0))
                length = int(m.get("length", 0))
                line_no = line_offset + text[:offset].count("\n") + 1
                msg = m.get("message", "Grammar issue")
                repls = [
                    r.get("value", "")
                    for r in m.get("replacements", [])[:3]
                    if r.get("value")
                ]
                hint = f" (Suggestions: {', '.join(repls)})" if repls else ""
                items.append((line_no, f"{msg}{hint}"))
                fixes.append(
                    {
                        "start": char_offset + offset,
                        "length": length,
                        "replacements": repls,
                    }
                )
            self._show_grammar_results(
                "LanguageTool API Grammar Check (LaTeX-stripped)", items, fixes=fixes
            )

        self._lt_worker = _LtWorker(self)
        self._lt_worker.done.connect(_on_done)
        self._lt_worker.start()

    def grammar_check_proselint(self, selection_only: bool = False) -> None:
        cursor = self.editor.textCursor()
        line_offset = 0
        char_offset = 0
        if selection_only and cursor.hasSelection():
            raw_text = cursor.selectedText().replace("\u2029", "\n")
            char_offset = cursor.selectionStart()
            c_start = self.editor.textCursor()
            c_start.setPosition(char_offset)
            line_offset = c_start.blockNumber()
        else:
            raw_text = self.editor.toPlainText()
        if not raw_text.strip():
            return
        try:
            import proselint  # type: ignore[import-not-found]
        except ImportError:
            QMessageBox.information(
                self,
                "proselint Not Installed",
                "Install proselint in your environment:\n\n.venv/bin/pip install proselint",
            )
            return
        import tempfile

        cleaned = self._strip_latex_for_grammar(raw_text)
        with tempfile.NamedTemporaryFile(
            "w", suffix=".txt", encoding="utf-8", delete=False
        ) as tf:
            tf.write(cleaned)
            tmp_path = tf.name
        try:
            res = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "proselint",
                    "check",
                    "--output-format",
                    "json",
                    tmp_path,
                ],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            QMessageBox.warning(self, "proselint Error", str(exc))
            return
        finally:
            Path(tmp_path).unlink(missing_ok=True)
        try:
            data = json.loads(res.stdout or "{}")
        except json.JSONDecodeError:
            data = {}
        items: list[tuple[int, str]] = []
        fixes: list[dict] = []
        for file_res in (data.get("result") or {}).values():
            for d in file_res.get("diagnostics") or []:
                pos = d.get("pos") or [1, 1]
                line_no = line_offset + int(pos[0])
                msg = str(d.get("message") or "Prose issue")
                span = d.get("span") or [0, 0]
                repl = d.get("replacements")
                repls = (
                    [str(repl)]
                    if isinstance(repl, str) and repl
                    else (
                        [str(r) for r in repl[:3] if r]
                        if isinstance(repl, list)
                        else []
                    )
                )
                items.append((line_no, msg))
                fixes.append(
                    {
                        "start": char_offset + int(span[0]),
                        "length": max(0, int(span[1]) - int(span[0])),
                        "replacements": repls,
                    }
                )
        self._show_grammar_results(
            "proselint Academic Prose Check (Offline)", items, fixes=fixes
        )

    def show_grammar_help_dialog(self) -> None:
        QMessageBox.information(
            self,
            "Grammar & Prose Checkers in agemacs",
            "<h3>Available Grammar & Prose Checkers</h3>"
            "<p><b>1. LanguageTool API (LaTeX-stripped, Async)</b><br>"
            "• <i>Pros:</i> Zero extra install, full grammar/spelling rules, strips LaTeX commands/math.<br>"
            "• <i>Cons:</i> Requires internet, 20,000-char limit per check, sends text to languagetool.org.</p>"
            "<p><b>2. proselint (Offline)</b><br>"
            "• <i>Pros:</i> 100% offline/private, instant, catches academic prose issues (clichés, wordiness, consistency).<br>"
            "• <i>Cons:</i> Focuses on style/prose rather than full spelling/grammar.</p>"
            "<p><b>3. Lightweight Check</b><br>"
            "• Built-in fast regex check for repeated words and common typos.</p>",
        )

    def show_about_dialog(self) -> None:
        """Show the About agemacs dialog (matching agymol's style)."""
        from PyQt6.QtWidgets import QDialogButtonBox, QTextBrowser

        dlg = QDialog(self)
        dlg.setWindowTitle("About agemacs")
        dlg.setMinimumSize(460, 360)
        dlg.resize(560, 480)
        layout = QVBoxLayout(dlg)
        browser = QTextBrowser(dlg)
        browser.setOpenExternalLinks(True)
        browser.setHtml(
            "<h3>agemacs</h3>"
            "<p>Created in <b>Antigravity</b> by <b>Prof. Andrés Reyes</b>,<br>"
            "Department of Chemistry, <b>Universidad Nacional de Colombia</b>.</p>"
            "<p><b>agemacs</b> is a lightweight, cross-platform scientific text, LaTeX, "
            "Markdown, and Quantum Chemistry companion editor built for teaching and research:</p>"
            "<ul>"
            "<li><b>Multi-Mode Editing:</b> Emacs, Vim, and Standard keybindings with split panes, "
            "per-pane tabs, rectangle/visual-block editing, and a customizable Action Ribbon.</li>"
            "<li><b>Pro LaTeX &amp; Live PDF:</b> Native <code>pypdfium2</code> viewer with auto-cropped "
            "Fit-Width rendering, bidirectional SyncTeX with 2.5s highlight, clickable error logs, "
            "<code>\\cite{}</code>/<code>\\ref{}</code> autocomplete, journal templates, named snapshots "
            "&amp; <code>latexdiff</code>, Track Changes, CSV/TSV-to-LaTeX table paste, and isolated "
            "<code>.build/</code> output.</li>"
            "<li><b>Real-Time &amp; Async Collaboration:</b> Overleaf-style multi-user cursors, "
            "shared project folders, and inline comment threads over Cloudflare Workers or LAN.</li>"
            "<li><b>Quantum Chemistry &amp; agymol Companion:</b> Two-way IPC with <b>agymol</b>, "
            "QM Output Navigator &amp; QC Doctor diagnostics, and async QM/Python execution "
            "(<code>Ctrl+Enter</code>).</li>"
            "<li><b>Built-in Productivity:</b> Embedded VT100 terminal (<code>F12</code>), live "
            "Markdown/HTML/CSV/JSON/XYZ preview, and distraction-free Zen Mode (<code>Ctrl+Shift+Z</code>).</li>"
            "</ul>"
            "<p>Licensed under the <b>MIT License</b>.</p>"
        )
        layout.addWidget(browser)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, dlg)
        btns.rejected.connect(dlg.close)
        layout.addWidget(btns)
        dlg.exec()

    def create_desktop_shortcut(
        self, target_dir: Path | None = None, silent: bool = False
    ) -> Path | None:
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
                        [
                            "powershell",
                            "-NoProfile",
                            "-Command",
                            "[Environment]::GetFolderPath('Desktop')",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=4,
                    )
                    if (
                        ps.returncode == 0
                        and ps.stdout.strip()
                        and Path(ps.stdout.strip()).is_dir()
                    ):
                        desk_dir = Path(ps.stdout.strip())
                except Exception:
                    pass
            exe_cand = Path(sys.prefix) / "Scripts" / "agemacs.exe"
            lnk_path = desk_dir / "agemacs.lnk"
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
                f"$s = $ws.CreateShortcut('{str(lnk_path).replace(chr(39), chr(39) * 2)}'); "
                f"$s.TargetPath = '{target_exe.replace(chr(39), chr(39) * 2)}'; "
                f"$s.Arguments = '{args_str.replace(chr(39), chr(39) * 2)}'; "
                f"$s.WorkingDirectory = '{workdir.replace(chr(39), chr(39) * 2)}'; "
                "$s.Description = 'agemacs'; $s.Save()"
            )
            try:
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", ps_script],
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                if res.returncode == 0 and lnk_path.is_file():
                    if not silent:
                        QMessageBox.information(
                            self,
                            "Desktop Shortcut Created",
                            f"Created Desktop shortcut:\n{lnk_path}",
                        )
                    return lnk_path
            except Exception:
                pass
            bat_path = desk_dir / "AgyEditor.bat"
            try:
                cmd_line = f'"{target_exe}" {args_str}'.strip()
                bat_path.write_text(
                    f'@echo off\nstart "" {cmd_line} %*\n', encoding="utf-8"
                )
                if not silent:
                    QMessageBox.information(
                        self,
                        "Desktop Shortcut Created",
                        f"Created Desktop launcher:\n{bat_path}",
                    )
                return bat_path
            except OSError as exc:
                if not silent:
                    QMessageBox.warning(
                        self,
                        "Shortcut Error",
                        f"Could not create Desktop shortcut: {exc}",
                    )
                return None

        if sys.platform == "darwin":
            desk_dir = (
                Path(target_dir)
                if target_dir is not None
                else (Path.home() / "Desktop")
            )
            cmd_path = desk_dir / "AgyEditor.command"
            bin_cand = Path(sys.prefix) / "bin" / "agemacs"
            exec_cmd = (
                f'"{bin_cand}"'
                if bin_cand.is_file()
                else f'"{sys.executable}" "{editor_py}"'
            )
            try:
                cmd_path.write_text(
                    f'#!/bin/bash\nexec {exec_cmd} "$@"\n', encoding="utf-8"
                )
                os.chmod(
                    cmd_path, os.stat(cmd_path).st_mode | stat.S_IXUSR | stat.S_IRUSR
                )
                if not silent:
                    QMessageBox.information(
                        self,
                        "Desktop Shortcut Created",
                        f"Created Desktop launcher:\n{cmd_path}",
                    )
                return cmd_path
            except OSError as exc:
                if not silent:
                    QMessageBox.warning(
                        self,
                        "Shortcut Error",
                        f"Could not create Desktop shortcut: {exc}",
                    )
                return None

        desk_dir = (
            Path(target_dir) if target_dir is not None else (Path.home() / "Desktop")
        )
        if not desk_dir.is_dir():
            desk_dir = Path.home()
        bin_cand = Path(sys.prefix) / "bin" / "agemacs"
        if appimage and Path(appimage).is_file():
            exec_line = f'"{appimage}" %F'
        elif bin_cand.is_file():
            exec_line = f'"{bin_cand}" %F'
        else:
            exec_line = f'"{sys.executable}" "{editor_py}" %F'
        _icon_src = Path(__file__).resolve().parent / "assets" / "icon-256.png"
        icon_val = "accessories-text-editor"
        if _icon_src.is_file():
            try:
                import shutil

                _icon_dst = Path.home() / ".local" / "share" / "icons" / "hicolor" / "256x256" / "apps" / "agemacs.png"
                _icon_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(_icon_src, _icon_dst)
                icon_val = "agemacs"
            except OSError:
                icon_val = str(_icon_src)
        content = (
            "[Desktop Entry]\nVersion=1.0\nType=Application\nName=agemacs\n"
            "Comment=Scientific LaTeX, Markdown & Quantum Chemistry Editor\n"
            f"Exec={exec_line}\nIcon={icon_val}\nTerminal=false\n"
            "Categories=Utility;TextEditor;Science;Chemistry;\nStartupNotify=true\n"
            "StartupWMClass=agemacs\n"
        )
        desktop_file = desk_dir / "agemacs.desktop"
        try:
            desktop_file.write_text(content, encoding="utf-8")
            os.chmod(
                desktop_file,
                os.stat(desktop_file).st_mode | stat.S_IXUSR | stat.S_IRUSR,
            )
            if target_dir is None:
                app_menu_dir = Path.home() / ".local" / "share" / "applications"
                app_menu_dir.mkdir(parents=True, exist_ok=True)
                menu_file = app_menu_dir / "agemacs.desktop"
                menu_file.write_text(content, encoding="utf-8")
                os.chmod(
                    menu_file, os.stat(menu_file).st_mode | stat.S_IXUSR | stat.S_IRUSR
                )
            if not silent:
                QMessageBox.information(
                    self,
                    "Desktop Shortcut Created",
                    f"Created Desktop shortcut:\n{desktop_file}",
                )
            return desktop_file
        except OSError as exc:
            if not silent:
                QMessageBox.warning(
                    self, "Shortcut Error", f"Could not create Desktop shortcut: {exc}"
                )
            return None

    def open_terminal_pane(self) -> TerminalPane:
        ws_cwd = getattr(self, "_workspace_terminal_cwd", "")
        if ws_cwd and Path(ws_cwd).is_dir():
            cwd = ws_cwd
        elif self.current_file:
            cwd = str(self.current_file.parent)
        else:
            cwd = str(Path.cwd())
        term = TerminalPane(cwd, self)
        term._initial_cwd = cwd
        visible_count = (
            len(self.panes)
            + (1 if not self.pdf_preview.isHidden() else 0)
            + (1 if not self.md_preview.isHidden() else 0)
        )
        orientation = (
            Qt.Orientation.Horizontal if visible_count == 1 else Qt.Orientation.Vertical
        )
        cur_ed = (
            self.editor
            if self.editor in self.panes
            else (
                self.focusWidget()
                if self.focusWidget() in self.panes
                else self.panes[0]
            )
        )
        cur_pane = self._pane_for_editor(cur_ed) or self._active_pane()
        parent_splitter = cur_pane.parentWidget()
        if isinstance(parent_splitter, QSplitter):
            if parent_splitter.count() == 1:
                parent_splitter.setOrientation(orientation)
                parent_splitter.addWidget(term)
                term.show()
                parent_splitter.setSizes([1000, 1000])
            elif parent_splitter.orientation() == orientation:
                parent_splitter.insertWidget(
                    parent_splitter.indexOf(cur_pane) + 1, term
                )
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
                if (
                    ed0 is not None
                    and getattr(ed0, "_file_path", None) is None
                    and not ed0.document().isModified()
                    and not ed0.toPlainText()
                ):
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
            new_ed.highlighter = AgyHighlighter(
                new_ed.document(), theme_name=self._theme
            )
            self._connect_editor_signals(new_ed)
            right_pane.add_editor(new_ed, title or "Output")
            self._sync_panes_list()
            if title:
                right_pane.title_label.setText(title)
            return new_ed

        resolved_out = output_file.resolve() if output_file.exists() else output_file
        for idx, ed in enumerate(right_pane.editors()):
            efp = getattr(ed, "_file_path", None)
            if (
                efp is not None
                and (efp.resolve() if efp.exists() else efp) == resolved_out
            ):
                right_pane.tab_bar.setCurrentIndex(idx)
                right_pane.update_header()
                if title:
                    right_pane.title_label.setText(title)
                return ed

        if right_pane.tab_bar.count() == 1:
            ed0 = right_pane.current_editor()
            if (
                ed0 is not None
                and getattr(ed0, "_file_path", None) is None
                and not ed0.document().isModified()
                and not ed0.toPlainText()
            ):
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
            res = subprocess.run(
                cmd,
                shell=True,
                cwd=cwd,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=15,
            )
            output = (res.stdout or "") + (res.stderr or "")
            if not output.strip():
                self.statusBar().showMessage(
                    f"Command exited ({res.returncode}): {cmd}", 3000
                )
            else:
                out_pane = self._get_or_create_right_pane()
                out_pane.setPlainText(f"$ {cmd}\n{output}")
                self.statusBar().showMessage(
                    f"Command finished ({res.returncode})", 3000
                )
        except Exception as exc:
            self.statusBar().showMessage(f"Command error: {exc}", 3000)
        self.editor.setFocus()

    def open_file_minibuffer(self) -> None:
        start_dir = (
            str(self.current_file.parent if self.current_file else Path.cwd()) + os.sep
        )
        self.minibuffer.ask("Find file:", start_dir, self._on_minibuffer_open)

    def _on_minibuffer_open(self, path: str) -> None:
        self.open_file(os.path.expanduser(path))
        self.editor.setFocus()

    def save_file_as_minibuffer(self) -> None:
        initial = (
            str(self.current_file) if self.current_file else str(Path.cwd()) + os.sep
        )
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
            new_ed.highlighter = AgyHighlighter(
                new_ed.document(), theme_name=self._theme
            )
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
                if not ext and p.name.upper() in (
                    "POSCAR",
                    "CONTCAR",
                    "INCAR",
                    "KPOINTS",
                ):
                    ext = f".{p.name.lower()}"
                self.editor.highlighter.set_extension(ext)
        self.editor._is_tex = p.suffix.lower() == ".tex"
        self.editor._is_typst = p.suffix.lower() == ".typ"
        self.editor._tex_dir = str(p.parent)
        self.editor.set_git_gutter_enabled(getattr(self, "_git_gutter_enabled", True))
        self.editor.refresh_git_gutter()
        self.file_tree.setRootIndex(self.file_model.index(str(p.parent)))
        if self.outline_list.isVisible():
            self._refresh_outline()
        self.editor.document().setModified(False)
        self._sync_panes_list()
        self._update_title()
        self._sync_preview_for_current_file()
        self._sync_typst_watch_for_file(p)
        self._lsp_open_buffer(self.editor, p)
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
            if not hasattr(self, "_disk_text"):
                self._disk_text = {}
            try:
                self._disk_text[str(Path(p).resolve())] = Path(p).read_text(
                    encoding="utf-8"
                )
            except (OSError, UnicodeDecodeError):
                pass

    def _apply_text_edits(self, new_text: str) -> None:
        """Turn the buffer into new_text with minimal edits (one undo step). The edits go
        through the normal typing path, so live collaborators receive them as deltas."""
        from textmerge import char_edits

        doc = self.editor.document()
        cur = self.editor.textCursor()
        cur.beginEditBlock()
        try:
            for pos, removed, inserted in char_edits(
                self.editor.toPlainText(), new_text
            ):
                cur.setPosition(pos)
                cur.setPosition(pos + removed, cur.MoveMode.KeepAnchor)
                cur.insertText(inserted)
        finally:
            cur.endEditBlock()
        if self.editor.toPlainText() != new_text:  # safety net; should not happen
            self.editor.setPlainText(new_text)
            if self.collab.is_connected():
                self._send_collab_update()
        _ = doc

    def _merge_from_disk(self, p: Path) -> bool:
        """Merge a changed file on disk into the open buffer (Overleaf-like, no dialog).
        Disk wins where both changed the same lines; the buffer is then backed up."""
        from textmerge import merge3

        try:
            disk = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return False
        mine = self.editor.toPlainText()
        key = str(p.resolve())
        if disk == mine:
            self._remember_disk(p)
            self.editor.document().setModified(False)
            self._update_title()
            return True
        base = getattr(self, "_disk_text", {}).get(key)
        if base is None:
            base = disk if self.editor.document().isModified() else mine
        merged, conflict = merge3(base, mine, disk)
        backup = self._collab_backup(mine, "mine") if conflict else None
        self._apply_text_edits(merged)
        self._remember_disk(p)
        self.editor.document().setModified(merged != disk)
        self._update_title()
        if backup is not None:
            self.statusBar().showMessage(
                f"{p.name} changed on disk; merged (same lines edited: disk kept, yours saved as {backup.name})",
                10000,
            )
        else:
            self.statusBar().showMessage(f"Merged changes to {p.name} from disk", 3000)
        return True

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

    def revert_file(self) -> None:
        """Reload the current file from disk, prompting if there are unsaved changes."""
        if self.current_file is None or not self.current_file.exists():
            self.statusBar().showMessage("No file on disk to reload", 3000)
            return
        if self.editor.document().isModified():
            ans = QMessageBox.question(
                self,
                "Revert File",
                f"Discard unsaved changes and reload {self.current_file.name} from disk?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        self._reload_from_disk(self.current_file)
        self.statusBar().showMessage(f"Reloaded {self.current_file.name} from disk", 3000)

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
        # Our own saves are recognised by content hash (_remember_disk), not a time window,
        # so an agent writing right after a save is not missed.
        p = Path(path)
        if (
            not p.exists()
            or self.current_file is None
            or Path(path).resolve() != self.current_file.resolve()
        ):
            return
        if not self._disk_changed_externally(p):
            return
        vpos = self.editor.verticalScrollBar().value()
        self._merge_from_disk(p)
        self.editor.verticalScrollBar().setValue(vpos)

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
        diff = "\n".join(
            difflib.unified_diff(
                other_lines,
                cur_lines,
                fromfile=Path(other).name,
                tofile="Current",
                lineterm="",
            )
        )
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
            path_obj = Path(p)
            shared = self._shared_info_for_path(path_obj)
            prefix = "☁ " if shared is not None else ""
            act = QAction(f"{prefix}{path_obj.name}  ({p})", self)
            act.triggered.connect(lambda _c=False, fp=p: self.open_file(fp))
            self.recent_menu.addAction(act)

    def toggle_pdf_pane(self) -> None:
        self.pdf_preview.setVisible(self.pdf_preview.isHidden())
        if self.pdf_preview.isVisible() and self._pdf_pixmaps:
            QTimer.singleShot(0, self._render_pdf_pages)

    def save_file(self) -> bool:
        if self.current_file is None:
            return self.save_file_as()
        if self.current_file.exists() and self._disk_changed_externally(
            self.current_file
        ):
            # Someone else (an AI agent, another editor) changed the file: merge, then save.
            if not self._merge_from_disk(self.current_file):
                return False
            if not self.editor.document().isModified():
                return True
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
        if (
            self.act_auto_compile.isChecked()
            and self.current_file.suffix.lower() == ".tex"
        ):
            self.tex_compile_and_view(_from_auto=True)
        elif self.current_file.suffix.lower() == ".typ" and getattr(self, "_typst_auto_watch", True):
            if not self._typst_watcher.is_watching:
                self.compile_typst_and_view(_from_auto=True)
        self.editor.refresh_git_gutter()
        self._lsp_save_buffer(self.editor, self.current_file)
        return True

    def save_file_as(self) -> bool:
        default_dir = ""
        if self.current_file is not None:
            default_dir = str(self.current_file)
        elif self.collab.is_connected() and self.collab.room:
            r = self.collab.room
            default_dir = r if "." in r else f"{r}.tex"
        elif (
            "\\documentclass" in self.editor.toPlainText()
            or "\\begin{document}" in self.editor.toPlainText()
        ):
            default_dir = "document.tex"
        path, _ = QFileDialog.getSaveFileName(self, "Save File As", default_dir)
        if not path:
            return False
        self.current_file = Path(path)
        self.editor._is_tex = self.current_file.suffix.lower() == ".tex"
        self.editor._is_typst = self.current_file.suffix.lower() == ".typ"
        self.editor._tex_dir = str(self.current_file.parent)
        if hasattr(self.editor, "highlighter"):
            self.editor.highlighter.set_extension(self.current_file.suffix)
        ok = self.save_file()
        if ok:
            self._sync_typst_watch_for_file(self.current_file)
            self._lsp_open_buffer(self.editor, self.current_file)
        return ok

    def _run_in_terminal_or_open(
        self, cmd: str, track_collab_term: bool = False
    ) -> None:
        if sys.platform == "win32":
            subprocess.Popen(["cmd", "/k", cmd])
            return
        term = self.open_terminal_pane()
        if track_collab_term:
            self._collab_setup_term = term
        QTimer.singleShot(300, lambda: term._write_bytes((cmd + "\n").encode("utf-8")))

    def _shared_info_for_path(self, path: Path | None) -> dict | None:
        """Return shared-project or per-file WSS metadata for *path*, or None."""
        if path is None:
            return None
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        from collab_project import find_project_root, load_state

        root = find_project_root(resolved)
        if root is not None:
            state = load_state(root)
            proj_id = state.get("project") or root.name
            server = state.get("server") or ""
            try:
                rel = resolved.relative_to(root.resolve()).as_posix()
            except ValueError:
                rel = resolved.name
            return {
                "kind": "project",
                "root": root,
                "project": proj_id,
                "server": server,
                "room": f"{proj_id}/{rel}",
                "state": state,
            }
        links = getattr(self, "_collab_file_links", {})
        link = links.get(str(resolved)) or links.get(str(path))
        if isinstance(link, dict) and (link.get("server") or link.get("room")):
            return {
                "kind": "file",
                "root": resolved.parent,
                "project": link.get("project") or link.get("room") or resolved.name,
                "server": link.get("server", ""),
                "room": link.get("room", ""),
                "state": {},
            }
        return None

    def _update_shared_doc_banner(self) -> None:
        """Show/update compact shared-project controls in the bottom statusbar."""
        banner = getattr(self, "shared_doc_banner", None)
        if banner is None:
            return
        info = self._shared_info_for_path(self.current_file)
        if info is None:
            banner.hide()
            if hasattr(self, "collab_button"):
                self.collab_button.show()
            return
        if hasattr(self, "collab_button"):
            self.collab_button.hide()
        is_light = getattr(self, "_theme", "dark") == "light"
        live = self.collab.is_connected() or self.project_sync.is_active()
        proj_name = info["project"]
        if info["kind"] == "project" and info.get("root") is not None:
            known = getattr(self, "_known_shared_projects", [])
            r_str = str(info["root"])
            if r_str not in known:
                known.append(r_str)
                self._known_shared_projects = known
        server = info["server"] or getattr(self, "_last_collab_host", "")
        short_srv = (
            server.replace("wss://", "").replace("ws://", "").split("/")[0]
            if server
            else "relay"
        )

        from collab_project import unpushed_files

        dirty = (
            unpushed_files(info["root"], info["state"])
            if info["kind"] == "project"
            else []
        )
        if (
            self.editor.document().isModified()
            and self.current_file
            and self.current_file.name not in dirty
        ):
            dirty.append(self.current_file.name)
        has_changes = bool(dirty)

        if live:
            bg = "#dafbe1" if is_light else "#102a1c"
            fg = "#116329" if is_light else "#7ee787"
            bdr = "#4ac26b" if is_light else "#238636"
            btn_bg = "#2da44e" if is_light else "#238636"
            self.shared_banner_label.setText(f"<b>● Live: {proj_name}</b>")
            tip = (
                f"Live shared project '{proj_name}' ({short_srv}).\n"
                "Remember to push local changes when finished so collaborators stay in sync."
            )
            self.shared_banner_label.setToolTip(tip)
            self.btn_shared_join.hide()
            self.btn_shared_push.setText("↑ Push")
            self.btn_shared_push.setEnabled(has_changes)
            self.btn_shared_push.setToolTip(
                "Save and push local changes to avoid version conflicts"
                if has_changes
                else "All changes synced — nothing to push"
            )
            self.btn_shared_push.show()
            self.btn_shared_copy.show()
            unread = getattr(self, "_chat_unread", 0)
            self.btn_shared_chat.setText(f"Chat ({unread})" if unread > 0 else "Chat")
            self.btn_shared_chat.show()
            self.btn_shared_leave.show()
            if getattr(self, "_chat_panel", None) is not None:
                self._chat_panel.set_connected(True, proj_name)
        else:
            bg = "#fff8c5" if is_light else "#332609"
            fg = "#6f4900" if is_light else "#f2cc60"
            bdr = "#d4a72c" if is_light else "#9e6a03"
            btn_bg = "#bf8700" if is_light else "#9e6a03"
            warn_tag = " · ⚠ Unpushed edits" if dirty else ""
            online_names = getattr(self, "_offline_online_users", {}).get(proj_name, [])
            if online_names:
                preview_names = ", ".join(online_names[:3]) + (
                    "…" if len(online_names) > 3 else ""
                )
                online_tag = f" · 👤 {len(online_names)} online: {preview_names}"
            else:
                online_tag = ""
            self.shared_banner_label.setText(
                f"<b>☁ Shared: {proj_name}</b> (Offline{online_tag}{warn_tag})"
            )
            tip = (
                f"Shared project '{proj_name}' (Offline · {short_srv}).\n"
                + (
                    f"Currently online: {', '.join(online_names)}\n"
                    if online_names
                    else ""
                )
                + (f"Unpushed local changes: {', '.join(dirty[:5])}\n" if dirty else "")
                + "Click Join to collaborate live, and push local changes when finished to avoid version conflicts."
            )
            self.shared_banner_label.setToolTip(tip)
            self.btn_shared_join.setToolTip(f"Join live session on {short_srv}")
            self.btn_shared_join.show()
            self.btn_shared_push.setText("↑ Push")
            self.btn_shared_push.setEnabled(has_changes)
            self.btn_shared_push.setToolTip(
                "Join and push local changes to avoid version conflicts"
                if has_changes
                else "All changes synced — nothing to push"
            )
            self.btn_shared_push.show()
            self.btn_shared_copy.hide()
            self.btn_shared_chat.hide()
            self.btn_shared_leave.hide()
            if getattr(self, "_chat_panel", None) is not None:
                self._chat_panel.set_connected(False, proj_name)
            self._poll_offline_presence(throttled=True)

        # Match the active theme; the live/offline colour is only a thin accent (left edge + label).
        from codeeditor import THEMES as _THEMES

        t = _THEMES.get(getattr(self, "_theme", "dark"), _THEMES["dark"])
        tbg, tfg, panel, hover, muted = (
            t["bg"],
            t["fg"],
            t["gutter_bg"],
            t["sel_bg"],
            t["gutter_fg"],
        )
        banner.setStyleSheet(
            f"#SharedDocBanner {{ background-color: {panel}; border: 1px solid {hover}; "
            f"border-left: 3px solid {bdr}; border-radius: 5px; }}"
            f"#SharedDocBanner QLabel {{ color: {fg}; background: transparent; padding: 0 2px; }}"
            f"#SharedDocBanner QPushButton {{ background-color: {tbg}; color: {tfg}; "
            f"border: 1px solid {hover}; border-radius: 4px; padding: 1px 8px; min-height: 18px; }}"
            f"#SharedDocBanner QPushButton:hover {{ background-color: {hover}; border-color: {bdr}; }}"
            f"#SharedDocBanner QPushButton:pressed {{ background-color: {bdr}; color: {tbg}; }}"
            f"#SharedDocBanner QPushButton:disabled {{ background-color: {panel}; color: {muted}; "
            f"border: 1px solid {panel}; }}"
        )
        _ = (btn_bg, bg)
        banner.show()

    def collab_join_current_shared(self) -> None:
        """One-click join for the currently open shared project or WSS-linked file."""
        info = self._shared_info_for_path(self.current_file)
        if info is None:
            self.collab_one_click_join()
            return
        server = info["server"] or getattr(self, "_last_collab_host", "")
        if not server:
            self.collab_one_click_join()
            return
        user = self._collab_user()
        if info["kind"] == "project":
            self._collab_project = {
                "id": info["project"],
                "root": info["root"],
                "server": server,
                "invite_base": server,
            }
            self.project_sync.start(server, info["project"], info["root"], user)
            self._connect_collab_with(server, info["room"], user)
        else:
            self._connect_collab_with(
                server, info["room"] or self.current_file.name, user
            )
        self._update_shared_doc_banner()

    def toggle_live_region_compile(self, checked: bool) -> None:
        """Toggle automatic re-compilation of the current LaTeX section/pinned region on typing pause."""
        enabled = bool(checked)
        if (
            hasattr(self, "act_live_region")
            and self.act_live_region.isChecked() != enabled
        ):
            self.act_live_region.setChecked(enabled)
        if hasattr(self, "live_section_button"):
            if self.live_section_button.isChecked() != enabled:
                self.live_section_button.setChecked(enabled)
            if enabled:
                self.live_section_button.setText("⚡ Live Section: ON")
                self.live_section_button.setStyleSheet(
                    "background-color: #238636; color: #ffffff; border: 1px solid #2ea043; "
                    "border-radius: 4px; padding: 1px 7px; font-weight: bold;"
                )
            else:
                self.live_section_button.setText("⚡ Live Section")
                self.live_section_button.setStyleSheet("")
        if enabled:
            self.statusBar().showMessage(
                "Live Section Auto-Compile ON — compiles current section (or % agemacs:start..end) on pause (no auto-push)",
                4000,
            )
            self.tex_compile_current_region()
        else:
            self._live_region_timer.stop()
            self.statusBar().showMessage("Live Section Auto-Compile OFF", 2500)

    def _on_live_region_tick(self) -> None:
        if getattr(self, "act_live_region", None) and self.act_live_region.isChecked():
            if self.current_file and self.current_file.suffix.lower() in (
                ".tex",
                ".ltx",
                ".dtx",
            ):
                self.tex_compile_current_region()

    def set_periodic_auto_compile(self, minutes: int) -> None:
        """Enable or disable periodic background LaTeX compilation (never auto-pushes)."""
        for m, act in getattr(self, "_periodic_compile_actions", {}).items():
            act.setChecked(m == minutes)
        if minutes <= 0:
            self._periodic_compile_timer.stop()
            self.statusBar().showMessage("Periodic auto-compile disabled", 2500)
        else:
            self._periodic_compile_timer.start(minutes * 60 * 1000)
            self.statusBar().showMessage(
                f"Periodic auto-compile set to every {minutes} min (local only, no auto-push)",
                3500,
            )

    def _on_periodic_compile_tick(self) -> None:
        if self.current_file and self.current_file.suffix.lower() in (
            ".tex",
            ".ltx",
            ".dtx",
        ):
            if self.editor.document().isModified():
                self.save_file()
            self.tex_compile_and_view(_from_auto=True)

    def toggle_auto_push_on_compile(self, checked: bool, remember: bool = True) -> None:
        self._auto_push_on_compile = bool(checked)
        if hasattr(self, "act_auto_push_compile"):
            self.act_auto_push_compile.setChecked(self._auto_push_on_compile)
        if remember:
            self._save_pref("auto_push_on_compile", self._auto_push_on_compile)
        self.statusBar().showMessage(
            f"Auto-push shared project on compile {'enabled' if self._auto_push_on_compile else 'disabled'}",
            2500,
        )

    def _maybe_auto_push_after_compile(self) -> None:
        """If enabled, push changed files in a shared project after a clean LaTeX compile."""
        if not getattr(self, "_auto_push_on_compile", True):
            return
        info = self._shared_info_for_path(self.current_file)
        if info is None or info["kind"] != "project":
            return
        if not self._unpushed_local_changes():
            return
        if self.project_sync.is_active():
            self.project_sync.push_local_changes()
            self._update_shared_doc_banner()
            self.statusBar().showMessage(
                "Compiled & auto-pushed changes to shared project", 4000
            )
        else:
            self.collab_push_current_shared()

    def collab_push_current_shared(self) -> None:
        """Save and push local changes for the current shared project to prevent conflicts."""
        if self.current_file is not None and not self.save_file():
            return
        proj = getattr(self, "_collab_project", None)
        if proj and proj.get("root"):
            from collab_project import load_state

            st = load_state(proj["root"])
            if st.get("mode") == "review" and st.get("owner") and self._collab_user() != st.get("owner"):
                self.collab_submit_push_request()
                return
        if self.project_sync.is_active():
            self.project_sync.push_local_changes()
            self._update_shared_doc_banner()
            self.statusBar().showMessage("Pushed local changes to shared project", 4000)
            return
        info = self._shared_info_for_path(self.current_file)
        if info is not None:
            self.collab_join_current_shared()

            def _finish_push() -> None:
                if self.project_sync.is_active():
                    self.project_sync.push_local_changes()
                    self._update_shared_doc_banner()

            QTimer.singleShot(1200, _finish_push)
            self.statusBar().showMessage(
                "Joining shared project to push local changes...", 4000
            )

    def _save_collab_prefs(self, host_port: str, room: str, user: str) -> None:
        self._last_collab_host = host_port
        self._last_collab_room = room
        self._last_collab_user = user
        if self.current_file is not None:
            try:
                key = str(self.current_file.resolve())
            except OSError:
                key = str(self.current_file)
            links = getattr(self, "_collab_file_links", {})
            links[key] = {
                "server": host_port,
                "room": room,
                "project": (self._collab_project or {}).get("id", "")
                if getattr(self, "_collab_project", None)
                else "",
            }
            self._collab_file_links = links
        try:
            p = self._prefs_path()
            data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            data["collab_host"] = host_port
            data["collab_room"] = room
            data["collab_user"] = user
            if getattr(self, "_collab_file_links", None):
                data["collab_file_links"] = self._collab_file_links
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
            self.collab_button.setToolTip(
                "Click for Collab connection info or Quick Connect"
            )
            if hasattr(self, "editor"):
                self.editor.clear_remote_cursors()
        self._sync_collab_menu_state()
        self._update_shared_doc_banner()

    def _sync_collab_menu_state(self) -> None:
        if not hasattr(self, "act_collab_disc"):
            return
        connected = self.collab.is_connected() or self.project_sync.is_active()
        lan_running = bool(
            getattr(self, "_collab_proc", None) and self._collab_proc.poll() is None
        )
        invite = getattr(self, "_active_collab_invite", "").strip()
        relay = getattr(self, "_collab_relay_url", "").strip()
        last_room = getattr(self, "_last_collab_room", "").strip()
        self.act_collab_copy_invite.setEnabled(bool(invite) and connected)
        self.act_collab_disc.setEnabled(connected)
        self.act_collab_stop.setEnabled(lan_running)
        self.act_collab_relay.setText(
            "Cloud Sharing &Setup (Configured)..."
            if relay
            else "Cloud Sharing &Setup (LAN only)..."
        )
        self.act_collab_quick.setText(
            f"&Reconnect Last Session ({last_room})"
            if last_room
            else "&Reconnect Last Session"
        )

    def collab_copy_invite(self) -> None:
        from PyQt6.QtWidgets import QApplication

        invite = getattr(self, "_active_collab_invite", "").strip()
        if invite:
            QApplication.clipboard().setText(invite)
            self.statusBar().showMessage(f"Invite link copied: {invite}", 3500)
        else:
            self.statusBar().showMessage("No active invite link to copy", 2500)

    def _on_local_contents_change(self, pos: int, removed: int, added: int) -> None:
        if self._applying_remote:
            return
        if not self.collab.is_connected():
            return
        mode = self.collab.mode
        if mode == "pending" or (mode == "ot" and (not self.collab.ot.ready or getattr(self, "_collab_reconciling", False))):
            # Not synced yet: the join merge picks this edit up from the buffer.
            self._collab_pending_edit = True
            return
        added_text = self.editor.toPlainText()[pos : pos + added] if added > 0 else ""
        c = self.editor.textCursor()
        if mode == "ot":
            from collab_ot import from_delta
            self.collab.send_ops(from_delta(pos, removed, added_text), c.blockNumber() + 1, c.positionInBlock() + 1)
        else:
            self.collab.send_delta(pos, removed, added_text, c.blockNumber() + 1, c.positionInBlock() + 1)
            self._collab_shared = self.editor.toPlainText()
        self._collab_base_timer.start()

    def _on_collab_remote_ops(self, ops: list, sender: str, line: int, col: int) -> None:
        """Someone else's edits, already shifted past ours (collab_ot)."""
        if getattr(self, "_collab_reconciling", False):
            return  # the join merge in progress folds them in from the server text
        from PyQt6.QtGui import QTextCursor
        self._applying_remote = True
        try:
            doc = self.editor.document()
            cur = QTextCursor(doc)
            for kind, pos, arg in ops:
                end = doc.characterCount() - 1
                cur.setPosition(max(0, min(pos, end)))
                if kind == "d":
                    cur.setPosition(max(0, min(pos + arg, end)), QTextCursor.MoveMode.KeepAnchor)
                    cur.removeSelectedText()
                else:
                    cur.insertText(arg)
        finally:
            self._applying_remote = False
        self._collab_base_timer.start()
        self.editor.set_remote_cursor(sender, line, col)
        self._note_remote_peer(sender, line, col)
        self.statusBar().showMessage(f"Collab: {sender} @ Ln {line}, Col {col}", 2500)

    def _on_collab_legacy_mode(self) -> None:
        """The server does not number edits; send what was typed before we knew that."""
        if getattr(self, "_collab_pending_edit", False):
            self._collab_pending_edit = False
            if self.collab.synced or self.editor.toPlainText() != getattr(self, "_collab_shared", None):
                self._send_collab_update()

    # ---- base text: what this editor and the shared room last agreed on (per server + room).
    # Saved to disk so a later Join/Push can tell who changed what and merge without asking.
    def _collab_base_file(self) -> Path | None:
        key = getattr(self.collab, "target_key", "")
        if not key:
            return None
        import hashlib
        return self._prefs_path().parent / "collab_base" / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:24] + ".txt")

    def _collab_agreed_text(self) -> str | None:
        if self.collab.mode == "ot":
            return self.collab.ot.shadow
        if self.collab.mode == "legacy":
            # Without numbered edits nothing we send is confirmed: only text the server itself
            # sent counts (a slightly old base just merges the same change on both sides).
            return getattr(self, "_collab_server_text", None)
        return None

    def _save_collab_base(self) -> None:
        self._collab_base_timer.stop()
        f, text = self._collab_base_file(), self._collab_agreed_text()
        if f is None or text is None:
            return
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, f)
        except OSError:
            pass

    def _load_collab_base(self) -> str | None:
        f = self._collab_base_file()
        try:
            return f.read_text(encoding="utf-8") if f is not None and f.is_file() else None
        except OSError:
            return None

    def _project_base_guess(self, local: str, room_text: str) -> str | None:
        """No saved base yet: in a shared project, the last synced file version tells
        which side is unchanged."""
        rel = self._project_rel(self.current_file)
        if not rel:
            return None
        sha = (self.project_sync.state.get("base") or {}).get(rel)
        if not sha:
            return None
        import hashlib

        def h(t: str) -> str:
            return hashlib.sha256(t.encode("utf-8")).hexdigest()

        if h(room_text) == sha:
            return room_text
        if h(local) == sha:
            return local
        return None

    def _on_collab_remote_delta(
        self, pos: int, removed: int, added: str, sender: str, line: int, col: int
    ) -> None:
        self._applying_remote = True
        try:
            doc = self.editor.document()
            c = self.editor.textCursor()
            cur_pos = c.position()
            edit_c = self.editor.textCursor()
            safe_pos = max(0, min(pos, doc.characterCount() - 1))
            edit_c.setPosition(safe_pos)
            if removed > 0:
                edit_c.setPosition(
                    min(safe_pos + removed, doc.characterCount() - 1),
                    edit_c.MoveMode.KeepAnchor,
                )
            edit_c.insertText(added)
            if cur_pos > safe_pos:
                cur_pos = max(safe_pos, cur_pos + len(added) - removed)
            c.setPosition(min(cur_pos, doc.characterCount() - 1))
            self.editor.setTextCursor(c)
        finally:
            self._applying_remote = False
        self._collab_shared = self.editor.toPlainText()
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
                self.project_sync.send_focus(
                    rel, c.blockNumber() + 1, c.positionInBlock() + 1
                )

    def _on_collab_remote_cursor(self, sender: str, line: int, col: int) -> None:
        self.editor.set_remote_cursor(sender, line, col)
        self._note_remote_peer(sender, line, col)

    def _schedule_collab_update(self) -> None:
        if not self._applying_remote:
            self._collab_timer.start()

    def _send_collab_update(self) -> None:
        """Make the shared room hold exactly this editor's text."""
        c = self.editor.textCursor()
        text = self.editor.toPlainText()
        if self.collab.ot_active:
            from collab_ot import diff_ops
            ops = diff_ops(self.collab.ot.local_view(), text)
            if ops:
                self.collab.send_ops(ops, c.blockNumber() + 1, c.positionInBlock() + 1)
        else:
            self.collab.send_update(text, c.blockNumber() + 1, c.positionInBlock() + 1)
        self._collab_shared = text

    def _on_collab_remote_update(self, text: str, sender: str, line: int, col: int) -> None:
        if sender == "server":
            # Joining (Join, Push, following a project file) or re-syncing after a hiccup.
            self._collab_server_text = text
            if text == self.editor.toPlainText():
                self._collab_shared = text
                self._save_collab_base()
                return
            self._collab_reconcile(text)
            return
        # A whole-text update from an older agemacs peer.
        local = self.editor.toPlainText()
        if text != local:
            from textmerge import merge3
            shared = getattr(self, "_collab_shared", None)
            merged = text
            if local.strip() and shared is not None and local != shared:
                # This buffer holds text the room never received: keep it alongside theirs.
                merged, conflict = merge3(shared, local, text)
                if conflict:
                    self._collab_backup(local, "mine")
            self._set_buffer_quietly(merged)
            self._collab_shared = text
            self._collab_server_text = text
            if merged != text:
                self._send_collab_update()
            self._collab_base_timer.start()
        self.editor.set_remote_cursor(sender, line, col)
        self._note_remote_peer(sender, line, col)
        self.statusBar().showMessage(f"Collab: {sender} @ Ln {line}, Col {col}", 2500)

    def _set_buffer_quietly(self, text: str) -> None:
        """Turn the buffer into text with minimal edits, without sending them anywhere."""
        if text == self.editor.toPlainText():
            return
        self._applying_remote = True
        try:
            self._apply_text_edits(text)
        finally:
            self._applying_remote = False

    def _collab_reconcile(self, room_text: str) -> None:
        """The room holds different text than this editor: merge, Overleaf-like.

        Against the base (what both sides last agreed on): if only one side changed, that side
        wins with no question; if both changed different lines, both changes are kept. Only
        when both changed the same lines is the user asked."""
        from textmerge import merge3
        local = self.editor.toPlainText()
        ot = self.collab.mode == "ot"
        base = None
        if ot and self.collab.last_sync_resync and self.collab.sync_base is not None:
            base = self.collab.sync_base
        if base is None:
            base = self._load_collab_base()
        if base is None:
            base = self._project_base_guess(local, room_text)
        msg = ""
        self._collab_reconciling = True
        try:
            if not local.strip():
                merged, msg = room_text, "Collab: loaded the shared version"
            elif base is not None:
                merged, conflict = merge3(base, local, room_text)
                if not conflict:
                    if merged == local:
                        msg = "Collab: your changes were sent to the shared document"
                    elif merged == room_text:
                        msg = "Collab: updated to the shared version (you had no unsent changes)"
                    else:
                        msg = "Collab: your changes and the shared changes were merged"
                else:
                    choice = self._ask_collab_conflict(room_text, can_merge=True)
                    if choice == "mine":
                        merged = local
                    elif choice == "shared":
                        merged = room_text
                    msg = self._collab_conflict_backup(choice, local, room_text)
            elif self._project_disk_is_newer(room_text):
                merged, msg = local, "Collab: room updated from the newer shared file"
            else:
                choice = self._ask_collab_conflict(room_text, can_merge=False)
                merged = local if choice == "mine" else room_text
                msg = self._collab_conflict_backup(choice, local, room_text)
            server_now = self.collab.ot.shadow if ot else room_text
            if ot and server_now is not None and server_now != room_text:
                merged = merge3(room_text, merged, server_now)[0]  # edits that arrived meanwhile
            self._set_buffer_quietly(merged)
            self._collab_shared = merged
            if merged != server_now:
                self._send_collab_update()
        finally:
            self._collab_reconciling = False
        self._save_collab_base()
        self.statusBar().showMessage(msg, 8000)

    def _collab_conflict_backup(self, choice: str, local: str, room_text: str) -> str:
        if choice == "mine":
            saved, msg = self._collab_backup(room_text, "shared"), "Collab: your version was sent to everyone"
        elif choice == "shared":
            saved, msg = self._collab_backup(local, "mine"), "Collab: using the shared version"
        else:
            saved, msg = self._collab_backup(local, "mine"), "Collab: merged; on lines you both changed the shared text was kept"
        if saved is not None:
            msg += f"; the replaced version is saved as {saved.name}"
        return msg

    def _ask_collab_conflict(self, room_text: str, can_merge: bool) -> str:
        """Both sides changed the same lines (can_merge) or there is no base to compare with.
        Returns "merge", "mine" or "shared"."""
        import time as _time
        room_ms = int(getattr(self.collab, "last_sync_ts", 0) or 0)
        local_ms = 0
        if self.editor.document().isModified():
            local_ms = int(_time.time() * 1000)
        elif self.current_file is not None:
            try:
                local_ms = int(self.current_file.stat().st_mtime * 1000)
            except OSError:
                local_ms = 0
        mine_newer = local_ms >= room_ms

        def when(ms: int) -> str:
            return _time.strftime("%Y-%m-%d %H:%M:%S", _time.localtime(ms / 1000)) if ms else "unknown"

        name = self.current_file.name if self.current_file else "this document"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Different Version in Shared Session")
        if can_merge:
            box.setText(
                f"You and a collaborator changed the same lines of {name} while you were not joined.\n\n"
                "Merge keeps every change that does not overlap; on the overlapping lines the shared "
                "text is kept. Whatever is replaced is saved as a backup copy next to the file."
            )
        else:
            box.setText(
                f"The shared session has a different version of {name} than yours.\n\n"
                f"Yours: last changed {when(local_ms)}\n"
                f"Shared session: last changed {when(room_ms)}\n\n"
                f"The {'yours' if mine_newer else 'shared'} version is newer. "
                "Whichever version you do not keep is saved as a backup copy next to the file."
            )
        merge_btn = box.addButton("Merge Both", QMessageBox.ButtonRole.AcceptRole) if can_merge else None
        keep_btn = box.addButton("Keep Mine (send to everyone)", QMessageBox.ButtonRole.AcceptRole)
        use_btn = box.addButton("Use Shared Version", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(merge_btn or (keep_btn if mine_newer else use_btn))
        box.exec()
        clicked = box.clickedButton() or box.defaultButton()
        box.deleteLater()
        if merge_btn is not None and clicked is merge_btn:
            return "merge"
        return "shared" if clicked is use_btn else "mine"

    def _apply_collab_text(self, text: str) -> None:
        old_text = self.editor.toPlainText()
        self._applying_remote = True
        try:
            c = self.editor.textCursor()
            pos = c.position()
            self.editor.setPlainText(text)
            c.setPosition(min(pos, len(text)))
            self.editor.setTextCursor(c)
        finally:
            self._applying_remote = False
        if old_text and old_text != text:
            added, removed = self.editor.show_inline_diff(old_text, text)
            self.statusBar().showMessage(
                f"Updated from collaborator (+{added} / -{removed} lines) — Tools -> Clear Diff Highlights to dismiss",
                5000,
            )

    def collab_submit_push_request(self) -> dict | None:
        """Create a push request (PR) for the current file without overwriting main."""
        from collab_pr import create_push_request
        from collab_project import find_project_root

        if self.current_file is None:
            self.statusBar().showMessage("Save or open a file in a project first", 3000)
            return None
        proj = getattr(self, "_collab_project", None)
        root = Path(proj["root"]) if (proj and proj.get("root")) else (find_project_root(self.current_file) or self.current_file.parent)
        rel = self.current_file.resolve().relative_to(root.resolve()).as_posix()
        summary, ok = QInputDialog.getText(self, "Send Push Request", "Short summary of your changes:", text="Proposed changes")
        if not ok:
            return None
        base_text = getattr(self, "_collab_shared", None)
        if base_text is None:
            base_text = self.current_file.read_text(encoding="utf-8", errors="replace") if self.current_file.exists() else ""
        proposed_text = self.editor.toPlainText()
        author = self._collab_user("guest")
        pr = create_push_request(root, rel, author, base_text, proposed_text, summary)
        if self.project_sync.is_active():
            self.project_sync.push_local_changes()
        self.statusBar().showMessage(f"Sent Push Request ({pr['id']}) for {rel}", 4500)
        return pr

    def open_review_pr_dialog(self) -> QDialog:
        """Open a non-modal dialog for the owner to review, preview, approve, or reject push requests."""
        from collab_pr import approve_push_request, list_push_requests, reject_push_request
        from collab_project import find_project_root
        from PyQt6.QtWidgets import QListWidget, QListWidgetItem, QPlainTextEdit

        proj = getattr(self, "_collab_project", None)
        cur = getattr(self, "current_file", None)
        root = Path(proj["root"]) if (proj and proj.get("root")) else (find_project_root(cur) if cur else Path.cwd())
        if root is None and cur is not None:
            root = cur.parent

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Review Push Requests — {root.name}")
        dlg.setModal(False)
        dlg.resize(620, 420)
        lay = QVBoxLayout(dlg)

        lst = QListWidget(dlg)
        diff_view = QPlainTextEdit(dlg)
        diff_view.setReadOnly(True)
        lay.addWidget(QLabel("Pending Push Requests:", dlg))
        lay.addWidget(lst, 1)
        lay.addWidget(QLabel("Unified Diff:", dlg))
        lay.addWidget(diff_view, 2)

        def _reload() -> None:
            lst.clear()
            diff_view.clear()
            for pr in list_push_requests(root, "pending"):
                it = QListWidgetItem(f"{pr['rel_path']} — {pr['author']}: {pr['summary']} ({pr['id']})")
                it.setData(Qt.ItemDataRole.UserRole, pr)
                lst.addItem(it)
            if lst.count() > 0:
                lst.setCurrentRow(0)

        def _on_sel() -> None:
            it = lst.currentItem()
            pr = it.data(Qt.ItemDataRole.UserRole) if it else None
            diff_view.setPlainText(pr.get("diff", "(no diff)") if pr else "")

        lst.currentItemChanged.connect(lambda *_: _on_sel())

        row_btns = QHBoxLayout()
        btn_preview = QPushButton("Preview Diff in File", dlg)
        btn_approve = QPushButton("Approve & Merge", dlg)
        btn_reject = QPushButton("Reject", dlg)
        btn_close = QPushButton("Close", dlg)
        row_btns.addWidget(btn_preview)
        row_btns.addWidget(btn_approve)
        row_btns.addWidget(btn_reject)
        row_btns.addStretch(1)
        row_btns.addWidget(btn_close)
        lay.addLayout(row_btns)

        def _current_pr() -> dict | None:
            it = lst.currentItem()
            return it.data(Qt.ItemDataRole.UserRole) if it else None

        def _preview() -> None:
            pr = _current_pr()
            if not pr:
                return
            target = (root / pr["rel_path"]).resolve()
            if target.exists():
                self.open_file(str(target))
            self.editor.show_inline_diff(pr.get("base_text", ""), pr.get("proposed_text", ""))

        def _approve() -> None:
            pr = _current_pr()
            if not pr:
                return
            ok, msg, target = approve_push_request(root, pr["id"], self._collab_user("owner"))
            self.statusBar().showMessage(msg, 4500)
            if ok and target is not None and self.current_file and self.current_file.resolve() == target.resolve():
                old_t = self.editor.toPlainText()
                new_t = target.read_text(encoding="utf-8", errors="replace")
                self.editor.setPlainText(new_t)
                self.editor.show_inline_diff(old_t, new_t)
            if ok and self.project_sync.is_active():
                self.project_sync.push_local_changes()
            _reload()

        def _reject() -> None:
            pr = _current_pr()
            if not pr:
                return
            _, msg = reject_push_request(root, pr["id"], self._collab_user("owner"))
            self.statusBar().showMessage(msg, 3500)
            _reload()

        btn_preview.clicked.connect(_preview)
        btn_approve.clicked.connect(_approve)
        btn_reject.clicked.connect(_reject)
        btn_close.clicked.connect(dlg.close)

        _reload()
        self._pr_review_dlg = dlg
        dlg.show()
        return dlg

    def _collab_backup(self, text: str, label: str) -> Path | None:
        """Save text that is about to be replaced, next to the document (never shared)."""
        import time as _time

        stamp = _time.strftime("%Y%m%d-%H%M%S")
        f = self.current_file
        if f is not None:
            dest = f.with_name(f"{f.stem}.agemacs-conflict-{label}-{stamp}{f.suffix}")
        else:
            dest = Path.home() / f"agemacs-unsaved.agemacs-conflict-{label}-{stamp}.txt"
        try:
            dest.write_text(text, encoding="utf-8")
        except OSError:
            return None
        return dest

    # ------------------------------------------------ project collab helpers
    def _project_rel(self, path) -> str | None:
        proj = getattr(self, "_collab_project", None)
        if not proj or path is None or not self.project_sync.is_active():
            return None
        try:
            return (
                Path(path)
                .resolve()
                .relative_to(Path(proj["root"]).resolve())
                .as_posix()
            )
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
        return (
            hashlib.sha256(disk).hexdigest() == meta.get("sha")
            and disk.decode("utf-8", "replace") != server_text
        )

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
            self._save_collab_base()
            self._collab_pending_edit = False
            self._collab_server_text = None
            self.editor.clear_remote_cursors()
            if CollabClient.is_ws_target(server):
                self.collab.connect_to_target(
                    f"{server}/{room}",
                    room,
                    self._collab_user(),
                    self.editor.toPlainText(),
                )
            else:
                host, _, port = server.partition(":")
                self.collab.connect_to_room(
                    host,
                    int(port) if port.isdigit() else 8765,
                    room,
                    self._collab_user(),
                    self.editor.toPlainText(),
                )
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
                if (
                    fp
                    and Path(fp).resolve() == path.resolve()
                    and not ed.document().isModified()
                    and rel not in self.project_sync.live_paths
                ):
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
            if u.get("cid") in own or (
                not u.get("cid") and u.get("name") == self.collab.username
            ):
                continue
            key = u.get("cid") or u.get("name")
            if key in seen:
                continue
            seen.add(key)
            out.append(u)
        return out

    def _unpushed_local_changes(self) -> list[str]:
        """Return list of locally modified/unpushed files in the active shared project."""
        from collab_project import unpushed_files

        info = self._shared_info_for_path(self.current_file)
        dirty: list[str] = []
        if info is not None and info["kind"] == "project":
            dirty = unpushed_files(info["root"], info["state"])
        if (
            hasattr(self, "editor")
            and self.editor.document().isModified()
            and self.current_file is not None
        ):
            name = self.current_file.name
            if name not in dirty:
                dirty.append(name)
        return dirty

    def _on_project_presence(self, users: list) -> None:
        self._proj_users = self._visible_collaborators(users)
        self._refresh_presence()
        cur_names = {
            str(u.get("name", "")).strip() for u in self._proj_users if u.get("name")
        }
        prev = getattr(self, "_known_project_users", set())
        new_names = sorted(n for n in (cur_names - prev) if n)
        self._known_project_users = cur_names
        if new_names:
            dirty = self._unpushed_local_changes()
            if dirty:
                # Notify ALL collaborators in the room to hold off until we push
                self.project_sync.send_sync_alert("hold", dirty)
                who = ", ".join(new_names)
                files_str = ", ".join(dirty[:5])
                self.statusBar().showMessage(
                    f"⚠ {who} joined while you have unpushed changes ({files_str}) — push now to sync!",
                    8000,
                )
                if not getattr(self, "_suppress_sync_dialogs", False):
                    box = QMessageBox(self)
                    box.setIcon(QMessageBox.Icon.Warning)
                    box.setWindowTitle("Push Local Changes Before Collaborator Edits")
                    box.setText(
                        f"<b>{who}</b> just joined the shared project while you have unpushed local changes "
                        f"in: <b>{files_str}</b>."
                    )
                    box.setInformativeText(
                        "An alert has been sent to all collaborators asking them to wait until synchronization finishes.\n\n"
                        "Click 'Push Now' to upload your changes immediately and avoid version conflicts."
                    )
                    btn_push = box.addButton(
                        "↑ Push Now", QMessageBox.ButtonRole.AcceptRole
                    )
                    box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
                    box.exec()
                    if box.clickedButton() is btn_push:
                        self.collab_push_current_shared()

    def _on_project_sync_alert(self, msg: dict) -> None:
        """Handle broadcast sync_alert messages from collaborators (hold / synced)."""
        sender = str(msg.get("user") or "A collaborator")
        my_name = (
            getattr(self.project_sync.client, "username", "") or self._collab_user()
        )
        if sender == my_name:
            return
        action = str(msg.get("action") or "")
        files = [str(f) for f in (msg.get("files") or []) if f]
        files_str = ", ".join(files[:5]) if files else "the shared project"
        if action == "hold":
            self.statusBar().showMessage(
                f"⚠ WAIT: {sender} has unpushed changes in {files_str} — wait for sync before editing!",
                10000,
            )
            if not getattr(self, "_suppress_sync_dialogs", False):
                QMessageBox.warning(
                    self,
                    "Wait for Synchronization",
                    f"<b>{sender}</b> has unpushed local changes in <b>{files_str}</b>.\n\n"
                    "Please wait until synchronization completes before editing to avoid version conflicts.",
                )
        elif action == "synced":
            self.statusBar().showMessage(
                f"✓ {sender} finished pushing changes ({files_str}) — safe to edit!",
                6000,
            )

    def _refresh_presence(self) -> None:
        """Project-room users plus doc-room-only users (e.g. older agemacs clients)."""
        proj = list(
            getattr(self, "_proj_users", []) if self.project_sync.is_active() else []
        )
        keys = {u.get("cid") or u.get("name") for u in proj} | {
            u.get("name") for u in proj
        }
        for u in getattr(self, "_doc_users", []):
            if (u.get("cid") or u.get("name")) not in keys and u.get(
                "name"
            ) not in keys:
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
            users.append(
                {"cid": "", "name": sender, "path": rel, "line": line, "col": col}
            )
            self.statusBar().showMessage(f"Collab: {sender} connected", 3000)
        self._doc_users = users
        self._refresh_presence()

    def _on_collab_message(self, msg: dict) -> None:
        if msg.get("type") != "presence":
            return
        prev_names = {
            str(u.get("name")) for u in getattr(self, "_doc_users", []) if u.get("name")
        }
        users = self._visible_collaborators(
            [u for u in msg.get("users", []) if isinstance(u, dict)]
        )
        names = {u.get("name") for u in users}
        for gone in [n for n in list(self.editor._remote_cursors) if n not in names]:
            self.editor._remote_cursors.pop(gone, None)
        self.editor.viewport().update()
        rel = self.collab.path or self.collab.room
        for u in users:
            u["path"] = rel  # doc-room users are always in this document
        self._doc_users = users
        self._refresh_presence()
        follow_name = getattr(self, "_follow_collaborator_name", "")
        if follow_name:
            for u in getattr(self, "_doc_users", []) + getattr(self, "_proj_users", []):
                if str(u.get("name", "")) == follow_name:
                    self._follow_collaborator_step(u)
                    break
        joined = [
            str(u.get("name"))
            for u in users
            if u.get("name") and str(u.get("name")) not in prev_names
        ]
        if joined:
            self.statusBar().showMessage(f"Collab: {', '.join(joined)} connected", 3000)

    def _follow_collaborator_step(self, user: dict) -> tuple[int, int]:
        name = str(user.get("name", ""))
        line, col = int(user.get("line") or 1), int(user.get("col") or 1)
        proj = getattr(self, "_collab_project", None)
        rel = str(user.get("path") or "")
        cur_rel = (
            self._project_rel(self.current_file) if proj else (self.collab.path or "")
        )
        if proj and rel and rel != cur_rel:
            target = Path(proj["root"]) / rel
            if target.exists():
                self.open_file(str(target), line=line)
                return line, col
        live = self.editor._remote_cursors.get(name)
        if live:
            line, col = live
        doc = self.editor.document()
        block = doc.findBlockByNumber(max(0, min(line - 1, doc.blockCount() - 1)))
        c = self.editor.textCursor()
        c.setPosition(block.position() + max(0, min(col - 1, block.length() - 1)))
        self.editor.setTextCursor(c)
        self.editor.centerCursor()
        return line, col

    def _jump_to_collaborator(self, user: dict) -> None:
        name = str(user.get("name", ""))
        if getattr(self, "_follow_collaborator_name", "") == name and name:
            self._follow_collaborator_name = ""
            self.statusBar().showMessage(f"Stopped following {name}", 3000)
            return
        self._follow_collaborator_name = name
        line, col = self._follow_collaborator_step(user)
        self.editor.setFocus()
        self.statusBar().showMessage(
            f"Following {name} (Ln {line}, Col {col}) — click again to stop", 3000
        )

    def collab_disconnect_all(self) -> None:
        self.project_sync.stop()
        self._collab_project = None
        self._collab_followed_rel = ""
        self._follow_collaborator_name = ""
        self._active_collab_invite = ""
        self._save_collab_base()
        self.collab.disconnect_room()
        self._doc_users, self._proj_users = [], []
        self.presence_bar.set_users([])
        self._sync_collab_menu_state()
        self._update_shared_doc_banner()

    def open_project_settings_dialog(self) -> QDialog:
        """Open a non-modal dialog to edit per-project `.agemacs.json` settings."""
        from PyQt6.QtWidgets import QCheckBox, QComboBox, QDialogButtonBox
        from project_config import load_project_config, save_project_config

        cur = getattr(self, "current_file", None)
        found_root, cfg = load_project_config(cur)
        root_dir = found_root or (cur.parent if cur else Path.cwd())

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Project Settings — {root_dir.name}/.agemacs.json")
        dlg.setModal(False)
        dlg.resize(420, 200)
        layout = QVBoxLayout(dlg)

        row_eng = QHBoxLayout()
        row_eng.addWidget(QLabel("TeX Engine:"))
        cmb_eng = QComboBox(dlg)
        cmb_eng.addItem("(Global default)", "")
        for eng in ("pdflatex", "xelatex", "lualatex"):
            cmb_eng.addItem(eng, eng)
        idx = cmb_eng.findData(cfg.get("tex_engine", ""))
        if idx >= 0:
            cmb_eng.setCurrentIndex(idx)
        row_eng.addWidget(cmb_eng, 1)
        layout.addLayout(row_eng)

        row_main = QHBoxLayout()
        row_main.addWidget(QLabel("Main .tex file:"))
        ed_main = QLineEdit(str(cfg.get("tex_main_file", "")), dlg)
        ed_main.setPlaceholderText("e.g. main.tex (optional)")
        row_main.addWidget(ed_main, 1)
        layout.addLayout(row_main)

        chk_build = QCheckBox("Use isolated .build/ output directory", dlg)
        chk_build.setChecked(bool(cfg.get("tex_use_build_dir", False)))
        layout.addWidget(chk_build)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Close,
            dlg,
        )

        def _save() -> None:
            new_cfg = dict(cfg)
            eng_val = cmb_eng.currentData()
            if eng_val:
                new_cfg["tex_engine"] = eng_val
            else:
                new_cfg.pop("tex_engine", None)
            main_val = ed_main.text().strip()
            if main_val:
                new_cfg["tex_main_file"] = main_val
            else:
                new_cfg.pop("tex_main_file", None)
            new_cfg["tex_use_build_dir"] = bool(chk_build.isChecked())
            saved_p = save_project_config(root_dir, new_cfg)
            self.statusBar().showMessage(f"Saved {saved_p}", 3000)

        btns.accepted.connect(_save)
        btns.rejected.connect(dlg.close)
        layout.addWidget(btns)
        self._project_settings_dlg = dlg
        dlg.show()
        return dlg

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
        data.update(
            {
                "mode": self.editor.mode,
                "theme": self._theme,
                "font_family": self.editor.font().family(),
                "font_size": self.editor.font().pointSize(),
                "ui_scale": round(float(getattr(self, "_ui_scale", 1.0)), 2),
                "pdf_zoom": self._pdf_zoom,
                "pdf_dpi": int(self._pdf_dpi),
                "pdf_invert_colors": bool(
                    getattr(self.pdf_preview, "invert_colors", False)
                ),
                "tex_engine": getattr(self, "_tex_engine", "pdflatex"),
                "keybindings": getattr(self, "_custom_keybindings", {}),
                "show_compile_log": bool(getattr(self, "_show_compile_log", False)),
                "known_shared_projects": list(
                    getattr(self, "_known_shared_projects", [])
                ),
                "auto_sync_nav": bool(getattr(self, "_auto_sync_nav", True)),
                "typst_auto_watch": bool(getattr(self, "_typst_auto_watch", True)),
                "lsp_enabled": bool(getattr(self, "_lsp_enabled", True)),
                "lsp_server_overrides": dict(
                    getattr(self, "_lsp_server_overrides", {}) or {}
                ),
                "git_gutter_enabled": bool(getattr(self, "_git_gutter_enabled", True)),
            }
        )
        if getattr(self, "_last_collab_host", ""):
            data["collab_host"] = str(self._last_collab_host)
        if getattr(self, "_last_collab_room", ""):
            data["collab_room"] = str(self._last_collab_room)
        if getattr(self, "_last_collab_user", ""):
            data["collab_user"] = str(self._last_collab_user)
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
            self._custom_keybindings = {
                str(k): str(v) for k, v in data["keybindings"].items()
            }
        if data.get("collab_host"):
            self._last_collab_host = str(data["collab_host"])
        if data.get("collab_room"):
            self._last_collab_room = str(data["collab_room"])
        if data.get("collab_user"):
            self._last_collab_user = str(data["collab_user"])
        if data.get("collab_relay_url"):
            self._collab_relay_url = CollabClient.normalize_target(
                str(data["collab_relay_url"])
            )
        if data.get("mode") in ("standard", "emacs", "vim"):
            self.editor.set_mode(data["mode"])
        if data.get("ui_scale"):
            self.set_ui_scale(
                float(data["ui_scale"]), scale_editor=False, remember=False
            )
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
                self.pdf_preview.zoom_label.setText(
                    f"{int(round(self._pdf_zoom * 100))}%"
                )
        if data.get("pdf_dpi") in (150, 200, 300):
            self._pdf_dpi = int(data["pdf_dpi"])
        if isinstance(data.get("pdf_invert_colors"), bool) and hasattr(
            self.pdf_preview, "set_invert_colors"
        ):
            self.pdf_preview.set_invert_colors(data["pdf_invert_colors"])
        if hasattr(self.pdf_preview, "btn_invert"):
            self.pdf_preview.btn_invert.toggled.connect(
                lambda _c: self.save_preferences()
            )
        if data.get("tex_engine") in ("pdflatex", "xelatex", "lualatex"):
            self.set_tex_engine(data["tex_engine"])
        if isinstance(data.get("auto_sync_nav"), bool):
            self.toggle_auto_sync_nav(data["auto_sync_nav"], remember=False)
        if isinstance(data.get("show_compile_log"), bool):
            self.toggle_tex_log_panel(data["show_compile_log"], remember=False)
        if isinstance(data.get("auto_push_on_compile"), bool):
            self.toggle_auto_push_on_compile(
                data["auto_push_on_compile"], remember=False
            )
        if isinstance(data.get("typst_auto_watch"), bool):
            self.toggle_typst_auto_watch(data["typst_auto_watch"], remember=False)
        if isinstance(data.get("lsp_enabled"), bool):
            self._lsp_enabled = data["lsp_enabled"]
        if isinstance(data.get("lsp_server_overrides"), dict):
            self._lsp_server_overrides = {
                str(k): str(v) for k, v in data["lsp_server_overrides"].items() if str(v).strip()
            }
        if isinstance(data.get("git_gutter_enabled"), bool):
            self._git_gutter_enabled = data["git_gutter_enabled"]
            for pane in self._all_editor_panes():
                for ed in pane.editors():
                    ed.set_git_gutter_enabled(self._git_gutter_enabled)
        if hasattr(self, "_keybinding_registry"):
            self._apply_all_keybindings()
        self._session_file = data.get("last_file")
        self._session_line = data.get("last_line")
        self._session_tabs = (
            data.get("session_tabs", [])
            if isinstance(data.get("session_tabs"), list)
            else []
        )
        wg = data.get("window_geometry")
        if (
            isinstance(wg, list)
            and len(wg) == 4
            and all(isinstance(v, int) for v in wg)
        ):
            if wg[2] >= 400 and wg[3] >= 300:
                self.resize(wg[2], wg[3])
        if isinstance(data.get("collab_user"), str) and data["collab_user"].strip():
            self._last_collab_user = data["collab_user"].strip()
        if isinstance(data.get("collab_file_links"), dict):
            self._collab_file_links = dict(data["collab_file_links"])
        if isinstance(data.get("known_shared_projects"), list):
            self._known_shared_projects = [
                str(x) for x in data["known_shared_projects"]
            ]
        else:
            self._known_shared_projects = []
        self._recent_files = data.get("recent_files", [])
        self._refresh_recent_menu()
        self._sync_collab_menu_state()
        self._update_shared_doc_banner()

    def set_collab_display_name(self) -> None:
        """Prompt the user to set the display name shown to collaborators online."""
        cur = self._collab_user()
        name, ok = QInputDialog.getText(
            self,
            "Collaboration Display Name",
            "Name shown to collaborators online:",
            text=cur,
        )
        if not ok:
            return
        name = name.strip()
        if not name:
            return
        self._last_collab_user = name
        try:
            p = self._prefs_path()
            data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            data["collab_user"] = name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass
        if self.collab.is_connected() or self.project_sync.is_active():
            self.statusBar().showMessage(
                f"Display name set to '{name}' (re-join session to broadcast new name)",
                5000,
            )
        else:
            self.statusBar().showMessage(
                f"Collaboration display name set to '{name}'", 4000
            )

    def _discover_shared_projects(self) -> list[dict]:
        """Discover all local shared project folders from saved list, recent files, and collab links."""
        from collab_project import find_project_root, load_state, unpushed_files

        candidates: list[Path] = []
        default_shared_dir = Path.home() / "agemacs-shared"
        if default_shared_dir.is_dir():
            try:
                candidates.extend(
                    p for p in sorted(default_shared_dir.iterdir()) if p.is_dir()
                )
            except OSError:
                pass
        for r in getattr(self, "_known_shared_projects", []):
            candidates.append(Path(r))
        for rf in getattr(self, "_recent_files", []):
            candidates.append(Path(rf))
        for k in getattr(self, "_collab_file_links", {}).keys():
            candidates.append(Path(k))
        if self.current_file is not None:
            candidates.append(self.current_file)

        seen_roots: set[str] = set()
        projects: list[dict] = []
        for cand in candidates:
            if cand.is_dir() and (cand / ".agemacs-collab.json").is_file():
                root = cand
            else:
                root = find_project_root(cand)
            if root is None:
                continue
            r_key = str(root.resolve())
            if r_key in seen_roots:
                continue
            seen_roots.add(r_key)
            st = load_state(root)
            proj_id = str(st.get("project") or root.name)
            server = str(st.get("server") or getattr(self, "_last_collab_host", ""))
            dirty = unpushed_files(root, st)
            # Pick a sensible entry file to open (.tex -> .md -> any file)
            main_file: Path | None = None
            for pat in ("main.tex", "*.tex", "*.md", "*"):
                matches = sorted(
                    p
                    for p in root.glob(pat)
                    if p.is_file() and not p.name.startswith(".")
                )
                if matches:
                    main_file = matches[0]
                    break
            projects.append(
                {
                    "project": proj_id,
                    "root": root,
                    "server": server,
                    "dirty": dirty,
                    "main_file": main_file,
                }
            )
        return projects

    def show_shared_projects_dialog(self) -> None:
        """Show a non-modal list of all discovered local shared projects."""
        from PyQt6.QtWidgets import (
            QDialog,
            QHBoxLayout,
            QLabel,
            QListWidget,
            QListWidgetItem,
            QPushButton,
            QVBoxLayout,
        )
        from collab_project import format_project_invite

        projects = self._discover_shared_projects()
        dlg = QDialog(self)
        dlg.setWindowTitle("My Shared Projects")
        dlg.resize(600, 360)
        lay = QVBoxLayout(dlg)
        lay.addWidget(
            QLabel(
                "Shared projects found on this computer (double-click to open & join live):"
            )
        )

        lw = QListWidget(dlg)
        for item in projects:
            status = f"⚠ {len(item['dirty'])} unpushed" if item["dirty"] else "Synced"
            url_str = (
                format_project_invite(item["server"], item["project"])
                if item.get("server")
                else "(no server URL)"
            )
            lbl = f"☁  {item['project']}   [{status}]\n     URL:    {url_str}\n     Folder: {item['root']}"
            li = QListWidgetItem(lbl)
            li.setData(Qt.ItemDataRole.UserRole, item)
            lw.addItem(li)
        if not projects:
            li = QListWidgetItem(
                "No shared projects found yet. Use Tools → Share Document / Project... or Join Shared Session..."
            )
            li.setFlags(Qt.ItemFlag.NoItemFlags)
            lw.addItem(li)
        lay.addWidget(lw, 1)

        def _selected():
            cur = lw.currentItem()
            return cur.data(Qt.ItemDataRole.UserRole) if cur else None

        def _open_selected(join_live: bool = False) -> None:
            info = _selected()
            if not info:
                return
            target = info.get("main_file")
            if target is not None and target.exists():
                self.open_file(str(target))
                if join_live:
                    self.collab_join_current_shared()
            dlg.close()

        def _copy_invite() -> None:
            info = _selected()
            if not info or not info.get("server"):
                return
            inv = format_project_invite(info["server"], info["project"])
            QApplication.clipboard().setText(inv)
            self.statusBar().showMessage(
                f"Copied invite link for {info['project']}", 3500
            )

        lw.itemDoubleClicked.connect(lambda _it: _open_selected(join_live=True))

        btns = QHBoxLayout()
        b_open = QPushButton("Open", dlg)
        b_open.clicked.connect(lambda: _open_selected(join_live=False))
        b_join = QPushButton("⚡ Open && Join Live", dlg)
        b_join.clicked.connect(lambda: _open_selected(join_live=True))
        b_inv = QPushButton("Copy Invite", dlg)
        b_inv.clicked.connect(_copy_invite)
        b_close = QPushButton("Close", dlg)
        b_close.clicked.connect(dlg.close)
        for b in (b_open, b_join, b_inv):
            b.setEnabled(bool(projects))
            btns.addWidget(b)
        btns.addStretch()
        btns.addWidget(b_close)
        lay.addLayout(btns)
        dlg.show()

    def _ensure_chat_dock(self):
        if getattr(self, "_chat_dock", None) is not None:
            return self._chat_dock
        from PyQt6.QtWidgets import QDockWidget
        from chat_pane import ChatPanel

        dock = QDockWidget("Project Chat", self)
        panel = ChatPanel(dock)
        panel.message_submitted.connect(self._send_project_chat)
        dock.setWidget(panel)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        self._chat_dock = dock
        self._chat_panel = panel
        live = self.project_sync.is_active()
        info = self._shared_info_for_path(self.current_file)
        panel.set_connected(live, info["project"] if info else "")
        return dock

    def toggle_chat_panel(self) -> None:
        dock = self._ensure_chat_dock()
        if dock.isVisible():
            dock.hide()
        else:
            self._chat_unread = 0
            dock.show()
            dock.raise_()
            self._update_shared_doc_banner()

    def _send_project_chat(self, text: str) -> None:
        if not self.project_sync.send_chat(text):
            self.statusBar().showMessage(
                "Join a live shared session to send chat messages", 3500
            )

    def _on_project_chat_history(self, messages: list) -> None:
        if getattr(self, "_chat_panel", None) is None and messages:
            self._ensure_chat_dock().hide()
        if getattr(self, "_chat_panel", None) is not None:
            self._chat_panel.set_history(messages)

    def _on_project_chat(self, msg: dict) -> None:
        dock = self._ensure_chat_dock()
        self._chat_panel.append_message(msg)
        if not dock.isVisible():
            self._chat_unread = getattr(self, "_chat_unread", 0) + 1
            self._update_shared_doc_banner()

    def _poll_offline_presence(self, throttled: bool = False) -> None:
        """Check in background if collaborators are online in the current shared project while offline."""
        if self.collab.is_connected() or self.project_sync.is_active():
            return
        info = self._shared_info_for_path(self.current_file)
        if info is None or info["kind"] != "project":
            return
        proj = info["project"]
        server = info["server"] or getattr(self, "_last_collab_host", "")
        if not server or not proj:
            return
        import time as _time

        now = _time.monotonic()
        last = getattr(self, "_offline_presence_last_poll", {}).get(proj, 0.0)
        if throttled and (now - last) < 25.0:
            return
        self._offline_presence_last_poll[proj] = now

        import threading
        from collab_project import fetch_offline_presence

        def _worker() -> None:
            users = fetch_offline_presence(server, proj, timeout=3.0)
            names = sorted(
                {str(u.get("name", "")).strip() for u in users if u.get("name")}
            )
            self._offline_presence_ready.emit(proj, names)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_offline_presence(self, proj: str, names: list[str]) -> None:
        prev = self._offline_online_users.get(proj, [])
        if prev != names:
            self._offline_online_users[proj] = names
            self._update_shared_doc_banner()

    def _comments_root(self) -> Path | None:
        if getattr(self, "project_root", None):
            return Path(self.project_root)
        if getattr(self, "current_file", None):
            return Path(self.current_file).parent
        return None

    def _ensure_comments_dock(self):
        if getattr(self, "_comments_dock", None) is not None:
            return self._comments_dock
        from PyQt6.QtWidgets import QDockWidget
        from comments_pane import CommentsPanel

        dock = QDockWidget("Comments", self)
        panel = CommentsPanel(dock)
        panel.set_author_provider(
            lambda: getattr(self, "_collab_username", "") or os.getenv("USER", "User")
        )
        panel.jump_requested.connect(self._jump_to_comment)
        panel.threads_changed.connect(self._refresh_comment_highlights)
        dock.setWidget(panel)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        self._comments_dock = dock
        self._comments_panel = panel
        panel.set_root(self._comments_root())
        return dock

    def _jump_to_comment(
        self, rel_file: str, line: int, start: int = -1, end: int = -1
    ) -> None:
        root = self._comments_root()
        if root and rel_file:
            target = (root / rel_file).resolve()
            if target.exists() and target != getattr(self, "current_file", None):
                self.load_file(target)
        if hasattr(self, "editor"):
            cursor = self.editor.textCursor()
            max_pos = max(0, self.editor.document().characterCount() - 1)
            if start >= 0 and end > start and start <= max_pos:
                cursor.setPosition(start)
                cursor.setPosition(min(end, max_pos), cursor.MoveMode.KeepAnchor)
                self.editor.setTextCursor(cursor)
                self.editor.centerCursor()
            else:
                block = self.editor.document().findBlockByLineNumber(max(0, line - 1))
                if block.isValid():
                    cursor.setPosition(block.position())
                    self.editor.setTextCursor(cursor)
                    self.editor.centerCursor()

    def toggle_comments_panel(self) -> None:
        dock = self._ensure_comments_dock()
        if dock.isVisible():
            dock.hide()
        else:
            self._comments_panel.set_root(self._comments_root())
            dock.show()
            dock.raise_()

    def _refresh_comment_highlights(self) -> None:
        if not hasattr(self, "editor") or not hasattr(
            self.editor, "set_comment_highlights"
        ):
            return
        panel = getattr(self, "_comments_panel", None)
        cur_file = getattr(self, "current_file", None)
        if not panel or not cur_file:
            self.editor.set_comment_highlights([])
            return
        root = self._comments_root()
        try:
            rel_file = (
                str(Path(cur_file).relative_to(root)) if root else Path(cur_file).name
            )
        except ValueError:
            rel_file = Path(cur_file).name
        ranges: list[tuple[int, int, int]] = []
        for t in panel.store.threads:
            if t.get("resolved"):
                continue
            if t.get("file") != rel_file:
                continue
            ranges.append(
                (int(t.get("line", 1)), int(t.get("start", -1)), int(t.get("end", -1)))
            )
        self.editor.set_comment_highlights(ranges)

    def add_comment_at_cursor(self) -> None:
        if not getattr(self, "current_file", None):
            self.statusBar().showMessage(
                "Open or save a file first to add a comment", 2500
            )
            return
        from PyQt6.QtWidgets import QInputDialog

        dock = self._ensure_comments_dock()
        root = self._comments_root()
        self._comments_panel.set_root(root)
        cursor = self.editor.textCursor()
        has_sel = cursor.hasSelection()
        if has_sel:
            start = cursor.selectionStart()
            end = cursor.selectionEnd()
            c_line = self.editor.textCursor()
            c_line.setPosition(start)
            line_num = c_line.blockNumber() + 1
            quote = cursor.selectedText().replace("\u2029", "\n").strip()
            title = f"Add Comment on Selection (Line {line_num})"
        else:
            start, end = None, None
            line_num = cursor.blockNumber() + 1
            quote = cursor.block().text().strip()
            title = f"Add Comment (Line {line_num})"
        text, ok = QInputDialog.getMultiLineText(
            self,
            title,
            "Comment:",
            "",
        )
        if not ok or not text.strip():
            return
        try:
            rel_file = (
                str(Path(self.current_file).relative_to(root))
                if root
                else Path(self.current_file).name
            )
        except ValueError:
            rel_file = Path(self.current_file).name
        author = getattr(self, "_collab_username", "") or os.getenv("USER", "User")
        self._comments_panel.store.add_thread(
            rel_file, line_num, author, text.strip(), quote=quote, start=start, end=end
        )
        self._comments_panel.refresh()
        self._refresh_comment_highlights()
        dock.show()
        dock.raise_()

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
            if hasattr(self, "_typst_watcher"):
                self._typst_watcher.stop()
            self._stop_all_lsp_clients()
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
            data["pdf_dpi"] = int(self._pdf_dpi)
            data["pdf_invert_colors"] = bool(
                getattr(self.pdf_preview, "invert_colors", False)
            )
            data["tex_engine"] = getattr(self, "_tex_engine", "pdflatex")
            data["recent_files"] = self._recent_files
            data["known_shared_projects"] = list(
                getattr(self, "_known_shared_projects", [])
            )
            if getattr(self, "_last_collab_host", ""):
                data["collab_host"] = str(self._last_collab_host)
            if getattr(self, "_last_collab_room", ""):
                data["collab_room"] = str(self._last_collab_room)
            if getattr(self, "_last_collab_user", ""):
                data["collab_user"] = str(self._last_collab_user)
            if self.current_file:
                data["last_file"] = str(self.current_file)
                data["last_line"] = self.editor.textCursor().blockNumber() + 1
            session_tabs: list[dict] = []
            seen_paths: set[str] = set()
            for ed in self.findChildren(CodeEditor):
                fp = getattr(ed, "_file_path", None)
                if fp:
                    s = str(fp)
                    if s not in seen_paths:
                        seen_paths.add(s)
                        session_tabs.append(
                            {"file": s, "line": ed.textCursor().blockNumber() + 1}
                        )
            data["session_tabs"] = session_tabs
            g = self.geometry()
            data["window_geometry"] = [g.x(), g.y(), g.width(), g.height()]
            data["window_maximized"] = bool(self.isMaximized())
            try:
                p = self._prefs_path()
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(data, indent=2), encoding="utf-8")
            except OSError:
                pass
            event.accept()
        else:
            event.ignore()

    # ------------------------------------------------------------------
    # Typst Watch & Live Preview (EMACS-1)
    # ------------------------------------------------------------------
    def toggle_typst_auto_watch(self, checked: bool, remember: bool = True) -> None:
        self._typst_auto_watch = bool(checked)
        if hasattr(self, "act_typst_auto_watch"):
            self.act_typst_auto_watch.blockSignals(True)
            self.act_typst_auto_watch.setChecked(self._typst_auto_watch)
            self.act_typst_auto_watch.blockSignals(False)
        if self._typst_auto_watch and self.current_file and self.current_file.suffix.lower() == ".typ":
            self._sync_typst_watch_for_file(self.current_file)
        elif not self._typst_auto_watch and hasattr(self, "_typst_watcher"):
            self._typst_watcher.stop()
        if remember:
            self._save_pref("typst_auto_watch", self._typst_auto_watch)

    def _sync_typst_watch_for_file(self, path: Path | None) -> None:
        if not hasattr(self, "_typst_watcher"):
            return
        if path is not None and path.suffix.lower() == ".typ" and path.exists() and getattr(self, "_typst_auto_watch", True):
            self._typst_watcher.start_watch(path, path.with_suffix(".pdf"))
        else:
            self._typst_watcher.stop()

    def compile_typst_and_view(self, _from_auto: bool = False) -> bool:
        if not self.current_file:
            if not self.save_file_as():
                return False
        elif self.editor.document().isModified() and not _from_auto:
            if not self.save_file():
                return False
        if not self.current_file or self.current_file.suffix.lower() != ".typ":
            return False
        pdf_path = self.current_file.with_suffix(".pdf")
        ok, info = self._typst_watcher.compile_once(self.current_file, pdf_path)
        if ok:
            if getattr(self, "_typst_auto_watch", True) and not self._typst_watcher.is_watching:
                self._typst_watcher.start_watch(self.current_file, pdf_path)
            return True
        if not _from_auto:
            self.statusBar().showMessage(info, 5000)
        return False

    def _on_typst_pdf_updated(self, pdf_path: str) -> None:
        p = Path(pdf_path)
        if not p.exists():
            return
        if self.current_file and self.current_file.suffix.lower() == ".typ":
            if self.current_file.with_suffix(".pdf").resolve() == p.resolve():
                self._show_pdf_in_pane(p, consolidate=False)
                self.statusBar().showMessage(f"Typst preview updated: {p.name}", 2500)

    def _on_typst_compile_error(self, msg: str) -> None:
        first_line = msg.splitlines()[0] if msg else "Typst error"
        self.statusBar().showMessage(f"Typst: {first_line}", 5000)

    def _on_typst_missing_tool(self, hint: str) -> None:
        if not getattr(self, "_typst_missing_notified", False):
            self._typst_missing_notified = True
            self.statusBar().showMessage(hint, 7000)

    # ------------------------------------------------------------------
    # Lightweight JSON-RPC LSP Integration (EMACS-2)
    # ------------------------------------------------------------------
    def _lsp_workspace_root(self, file_path: Path) -> Path:
        from project_config import find_project_config_root

        cfg_root = find_project_config_root(file_path)
        if cfg_root is not None:
            return cfg_root
        for parent in (file_path.parent, *file_path.parent.parents):
            if (parent / ".git").exists():
                return parent
        return file_path.parent

    def _lsp_client_for(self, language: str, root: Path, create: bool = True):
        from lsp_client import LspJsonRpcClient

        key = (language, str(root.resolve()))
        client = self._lsp_clients.get(key)
        if client is not None:
            return client
        if not create or not getattr(self, "_lsp_enabled", True):
            return None
        client = LspJsonRpcClient(language, root, self)
        client.diagnostics_received.connect(self._on_lsp_diagnostics)
        client.definition_received.connect(self._on_lsp_definition)
        client.hover_received.connect(self._on_lsp_hover)
        client.completion_received.connect(self._on_lsp_completions)
        client.server_missing.connect(self._on_lsp_server_missing)
        override = (getattr(self, "_lsp_server_overrides", {}) or {}).get(language)
        if not client.start(override_cmd=override):
            client.deleteLater()
            return None
        self._lsp_clients[key] = client
        return client

    def _stop_all_lsp_clients(self) -> None:
        for client in list(self._lsp_clients.values()):
            try:
                client.stop()
            except Exception:
                pass
        self._lsp_clients.clear()

    def _lsp_open_buffer(self, ed: CodeEditor, file_path: Path | None) -> None:
        if not getattr(self, "_lsp_enabled", True) or file_path is None:
            return
        from lsp_client import language_for_path

        lang = language_for_path(file_path)
        if not lang:
            return
        root = self._lsp_workspace_root(file_path)
        client = self._lsp_client_for(lang, root, create=True)
        if client is not None:
            client.did_open(file_path, ed.toPlainText(), language_id=lang)

    def _schedule_lsp_did_change(self) -> None:
        if getattr(self, "_lsp_enabled", True) and self.current_file is not None:
            self._lsp_change_timer.start()

    def _flush_lsp_did_change(self) -> None:
        if not getattr(self, "_lsp_enabled", True) or self.current_file is None:
            return
        from lsp_client import language_for_path

        lang = language_for_path(self.current_file)
        if not lang:
            return
        root = self._lsp_workspace_root(self.current_file)
        client = self._lsp_client_for(lang, root, create=False)
        if client is not None and client.is_running:
            client.did_change(self.current_file, self.editor.toPlainText())

    def _lsp_save_buffer(self, ed: CodeEditor, file_path: Path | None) -> None:
        if not getattr(self, "_lsp_enabled", True) or file_path is None:
            return
        from lsp_client import language_for_path

        lang = language_for_path(file_path)
        if not lang:
            return
        root = self._lsp_workspace_root(file_path)
        client = self._lsp_client_for(lang, root, create=False)
        if client is not None and client.is_running:
            client.did_save(file_path, ed.toPlainText())

    def lsp_restart_active(self) -> None:
        if self.current_file is None:
            return
        from lsp_client import language_for_path

        lang = language_for_path(self.current_file)
        if not lang:
            self.statusBar().showMessage("No LSP server configured for this file type", 2500)
            return
        root = self._lsp_workspace_root(self.current_file)
        key = (lang, str(root.resolve()))
        old = self._lsp_clients.pop(key, None)
        if old is not None:
            old.stop()
        self._lsp_missing_notified.discard(lang)
        self._lsp_open_buffer(self.editor, self.current_file)

    def lsp_goto_definition(self) -> None:
        if self.current_file is None:
            return
        from lsp_client import language_for_path

        lang = language_for_path(self.current_file)
        c = self.editor.textCursor()
        if lang and getattr(self, "_lsp_enabled", True):
            root = self._lsp_workspace_root(self.current_file)
            client = self._lsp_client_for(lang, root, create=True)
            if client is not None and client.is_running:
                client.request_definition(self.current_file, c.blockNumber(), c.positionInBlock())
                return
        # Offline fallback: jump to citation key in workspace .bib if cursor is on \cite{key} or @key
        line_txt = c.block().text()
        col = c.positionInBlock()
        for m in re.finditer(r"\\cite[a-zA-Z*]*\{([^}]+)\}|@([A-Za-z0-9_:-]+)", line_txt):
            if m.start() <= col <= m.end():
                raw = (m.group(1) or m.group(2) or "").split(",")[0].strip()
                if raw:
                    for bib in sorted(self.current_file.parent.glob("*.bib")):
                        for idx, bline in enumerate(bib.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
                            if re.search(rf"@\w+\{{\s*{re.escape(raw)}\b", bline):
                                self.open_file(str(bib), line=idx)
                                return

    def lsp_hover_docs(self) -> None:
        if self.current_file is None:
            return
        c = self.editor.textCursor()
        gpos = self.editor.viewport().mapToGlobal(self.editor.cursorRect().bottomRight())
        self._on_editor_hover_requested(c.blockNumber(), c.positionInBlock(), gpos)

    def _on_editor_hover_requested(self, line: int, col: int, gpos) -> None:
        if not getattr(self, "_lsp_enabled", True) or self.current_file is None:
            return
        from lsp_client import language_for_path

        lang = language_for_path(self.current_file)
        if not lang:
            return
        root = self._lsp_workspace_root(self.current_file)
        client = self._lsp_client_for(lang, root, create=False)
        if client is not None and client.is_running:
            self._pending_lsp_hover_gpos = gpos
            client.request_hover(self.current_file, line, col)

    def _on_editor_completion_requested(self, line: int, col: int) -> None:
        if not getattr(self, "_lsp_enabled", True) or self.current_file is None:
            return
        from lsp_client import language_for_path

        lang = language_for_path(self.current_file)
        if not lang:
            return
        root = self._lsp_workspace_root(self.current_file)
        client = self._lsp_client_for(lang, root, create=False)
        if client is not None and client.is_running:
            client.request_completion(self.current_file, line, col)

    def _on_lsp_diagnostics(self, fpath: str, diags: list) -> None:
        try:
            target = str(Path(fpath).resolve()) if fpath else ""
        except OSError:
            target = fpath
        for pane in self._all_editor_panes():
            for ed in pane.editors():
                efp = getattr(ed, "_file_path", None)
                if efp is None:
                    continue
                try:
                    ekey = str(Path(efp).resolve())
                except OSError:
                    ekey = str(efp)
                if ekey == target:
                    ed.set_lsp_diagnostics(diags)

    def _on_lsp_definition(self, fpath: str, line: int, col: int) -> None:
        if not fpath:
            return
        p = Path(fpath)
        if p.is_file():
            self.open_file(str(p), line=line)
            c = self.editor.textCursor()
            blk = c.block()
            if blk.isValid():
                c.setPosition(blk.position() + min(max(0, col - 1), len(blk.text())))
                self.editor.setTextCursor(c)

    def _on_lsp_hover(self, text: str) -> None:
        from PyQt6.QtWidgets import QToolTip

        gpos = self._pending_lsp_hover_gpos or self.editor.viewport().mapToGlobal(
            self.editor.cursorRect().bottomRight()
        )
        QToolTip.showText(gpos, text[:1000], self.editor)

    def _on_lsp_completions(self, items: list) -> None:
        if hasattr(self, "editor") and self.editor is not None:
            self.editor.set_lsp_completions(items)

    def _on_lsp_server_missing(self, language: str, hint: str) -> None:
        if language not in self._lsp_missing_notified:
            self._lsp_missing_notified.add(language)
            msg = f"LSP ({language}) not installed — offline mode active."
            if hint:
                msg += f" Install: {hint}"
            self.statusBar().showMessage(msg, 6000)

    # ------------------------------------------------------------------
    # Named Workspaces / Sessions (EMACS-4)
    # ------------------------------------------------------------------
    def _rebuild_workspaces_menu(self) -> None:
        if not hasattr(self, "workspaces_menu"):
            return
        self.workspaces_menu.clear()
        self.workspaces_menu.addAction(self.act_save_workspace)
        self.workspaces_menu.addAction(self.act_switch_workspace)
        self.workspaces_menu.addAction(self.act_delete_workspace)
        workspaces = self._workspace_manager.list_workspaces()
        if workspaces:
            self.workspaces_menu.addSeparator()
            for ws in workspaces:
                wname = str(ws.get("name", ""))
                if not wname:
                    continue
                act = QAction(wname, self)
                act.triggered.connect(lambda _c=False, n=wname: self.restore_workspace(n))
                self.workspaces_menu.addAction(act)

    def _current_terminal_cwd(self) -> str:
        for term in self.findChildren(TerminalPane):
            pid = getattr(term, "_pid", None)
            if pid:
                proc_cwd = Path(f"/proc/{pid}/cwd")
                if proc_cwd.exists():
                    try:
                        return str(proc_cwd.resolve())
                    except OSError:
                        pass
            init_cwd = getattr(term, "_initial_cwd", "")
            if init_cwd:
                return str(init_cwd)
        if self.current_file:
            return str(self.current_file.parent)
        return str(Path.cwd())

    def _current_split_orientation(self) -> str:
        panes = self._all_editor_panes()
        if len(panes) <= 1:
            return "single"
        sp = getattr(self, "editor_splitter", None)
        if sp is not None and sp.orientation() == Qt.Orientation.Vertical:
            return "vertical"
        return "horizontal"

    def save_workspace(self, name: str) -> dict:
        tabs: list[dict] = []
        seen: set[str] = set()
        for pane in self._all_editor_panes():
            for ed in pane.editors():
                fp = getattr(ed, "_file_path", None)
                if not fp:
                    continue
                s = str(fp)
                if s in seen:
                    continue
                seen.add(s)
                tabs.append(
                    {
                        "path": s,
                        "line": ed.textCursor().blockNumber() + 1,
                        "active": ed is self.editor,
                    }
                )
        root_dir = str(self.current_file.parent) if self.current_file else str(Path.cwd())
        entry = self._workspace_manager.save_workspace(
            name,
            root_dir=root_dir,
            tabs=tabs,
            split_orientation=self._current_split_orientation(),
            terminal_cwd=self._current_terminal_cwd(),
        )
        self.statusBar().showMessage(f"Saved workspace '{entry['name']}'", 3000)
        return entry

    def restore_workspace(self, name: str) -> bool:
        ws = self._workspace_manager.get_workspace(name)
        if ws is None:
            self.statusBar().showMessage(f"Workspace '{name}' not found", 3000)
            return False
        if not self._confirm_discard():
            return False

        self.close_other_panes()
        pane = self._active_pane()
        while pane.tab_bar.count() > 1:
            idx = pane.tab_bar.count() - 1
            ed = pane.stack.widget(idx)
            pane.tab_bar.removeTab(idx)
            pane.stack.removeWidget(ed)
            ed.deleteLater()
        if pane.tab_bar.count() == 1:
            ed0 = pane.stack.widget(0)
            ed0._file_path = None
            ed0.clear()
            ed0.document().setModified(False)
            pane.tab_bar.setTabText(0, "Untitled")

        tabs = [
            t
            for t in ws.get("tabs", [])
            if isinstance(t, dict) and t.get("path") and Path(t["path"]).exists()
        ]
        active_path = None
        active_line = None
        for idx, t in enumerate(tabs):
            if idx > 0 and ws.get("split_orientation") in ("horizontal", "vertical") and idx == len(tabs) - 1 and len(self._all_editor_panes()) == 1:
                ori = (
                    Qt.Orientation.Vertical
                    if ws.get("split_orientation") == "vertical"
                    else Qt.Orientation.Horizontal
                )
                self.split_pane(ori)
            self.open_file(t["path"], line=t.get("line"))
            if t.get("active"):
                active_path = t["path"]
                active_line = t.get("line")

        if active_path:
            self.open_file(active_path, line=active_line)

        term_cwd = str(ws.get("terminal_cwd") or ws.get("root_dir") or "")
        self._workspace_terminal_cwd = term_cwd
        if term_cwd and Path(term_cwd).is_dir():
            import shlex

            for term in self.findChildren(TerminalPane):
                try:
                    quoted = f"cd {shlex.quote(term_cwd)}\n"
                    term._write_bytes(quoted.encode("utf-8"))
                except Exception:
                    pass

        self.statusBar().showMessage(f"Restored workspace '{name}'", 3000)
        return True

    def save_workspace_dialog(self) -> None:
        default_name = self.current_file.parent.name if self.current_file else Path.cwd().name
        name, ok = QInputDialog.getText(
            self, "Save Workspace As", "Workspace name:", text=default_name
        )
        if ok and name.strip():
            self.save_workspace(name.strip())

    def switch_workspace_dialog(self) -> None:
        workspaces = self._workspace_manager.list_workspaces()
        if not workspaces:
            self.statusBar().showMessage("No saved workspaces yet (use File -> Workspaces -> Save Workspace As...)", 3500)
            return
        names = [str(w["name"]) for w in workspaces if w.get("name")]
        chosen, ok = QInputDialog.getItem(
            self, "Switch Workspace", "Select workspace:", names, 0, False
        )
        if ok and chosen:
            self.restore_workspace(chosen)

    def delete_workspace_dialog(self) -> None:
        workspaces = self._workspace_manager.list_workspaces()
        if not workspaces:
            self.statusBar().showMessage("No saved workspaces to delete", 2500)
            return
        names = [str(w["name"]) for w in workspaces if w.get("name")]
        chosen, ok = QInputDialog.getItem(
            self, "Delete Workspace", "Select workspace to delete:", names, 0, False
        )
        if ok and chosen:
            self._workspace_manager.delete_workspace(chosen)
            self.statusBar().showMessage(f"Deleted workspace '{chosen}'", 2500)
