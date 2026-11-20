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
import urllib.request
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
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from chem_tools import ChemToolsMixin
from codeeditor import CodeEditor, THEMES
from collab_client import CollabClient
from highlighter import AgyHighlighter
from terminal_pane import TerminalPane


class _PdfPageLabel(QLabel):
    """QLabel for a rendered PDF page that emits normalized coordinates on double-click."""

    double_clicked = pyqtSignal(int, float, float)

    def __init__(self, page_num: int, orig_w: int, orig_h: int, parent=None):
        super().__init__(parent)
        self.page_num = page_num
        self.orig_w = orig_w
        self.orig_h = orig_h

    def mouseDoubleClickEvent(self, event) -> None:
        w = max(1, self.width())
        h = max(1, self.height())
        self.double_clicked.emit(self.page_num, event.position().x() / w, event.position().y() / h)
        super().mouseDoubleClickEvent(event)


class _MinibufferLineEdit(QLineEdit):
    """QLineEdit that intercepts Tab before Qt focus navigation."""

    def __init__(self, on_tab, parent=None):
        super().__init__(parent)
        self._on_tab = on_tab

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Tab:
            self._on_tab()
            return True
        return super().event(event)


class Minibuffer(QWidget):
    """Emacs-style bottom minibuffer for inline file open / save-as with Tab completion."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._callback = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 3, 6, 3)
        outer.setSpacing(2)

        self.completions_label = QLabel("")
        self.completions_label.setWordWrap(True)
        self.completions_label.setTextFormat(Qt.TextFormat.RichText)

        self.completions_scroll = QScrollArea()
        self.completions_scroll.setWidgetResizable(True)
        self.completions_scroll.setMaximumHeight(120)
        self.completions_scroll.setWidget(self.completions_label)
        self.completions_scroll.hide()

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.prompt_label = QLabel("")
        self.input = _MinibufferLineEdit(self._tab_complete)
        self.input.returnPressed.connect(self._submit)

        QShortcut(QKeySequence("Escape"), self, self.cancel)
        QShortcut(QKeySequence("Ctrl+G"), self, self.cancel)

        row.addWidget(self.prompt_label)
        row.addWidget(self.input)
        outer.addWidget(self.completions_scroll)
        outer.addLayout(row)
        self.hide()

    def ask(self, prompt: str, initial: str, callback) -> None:
        self.prompt_label.setText(prompt)
        self.input.setText(initial)
        self.completions_scroll.hide()
        self._callback = callback
        self.show()
        self.input.setFocus()
        self.input.end(False)

    def _submit(self) -> None:
        text = self.input.text().strip()
        cb = self._callback
        self.completions_scroll.hide()
        self.hide()
        if cb and text:
            cb(text)

    def cancel(self) -> None:
        self._callback = None
        self.completions_scroll.hide()
        self.hide()
        if self.parent():
            self.parent().setFocus()

    def _tab_complete(self) -> None:
        raw = os.path.expanduser(self.input.text())
        p = Path(raw)
        directory = p if raw.endswith(os.sep) else p.parent
        prefix = "" if raw.endswith(os.sep) else p.name
        if not directory.is_dir():
            return
        matches = sorted(
            str(item) + (os.sep if item.is_dir() else "")
            for item in directory.iterdir()
            if item.name.startswith(prefix)
        )
        if len(matches) == 1:
            self.input.setText(matches[0])
            self.completions_scroll.hide()
        elif len(matches) > 1:
            common = os.path.commonprefix(matches)
            if len(common) > len(raw):
                self.input.setText(common)
                self.completions_scroll.hide()
            else:
                styled = []
                for m in matches:
                    is_dir = m.endswith(os.sep)
                    name = Path(m.rstrip(os.sep)).name + (os.sep if is_dir else "")
                    ext = Path(m).suffix.lower()
                    if is_dir:
                        styled.append(f'<span style="color:#61afef;font-weight:bold;">{name}</span>')
                    elif ext == ".py":
                        styled.append(f'<span style="color:#98c379;">{name}</span>')
                    elif ext in (".tex", ".sty", ".md"):
                        styled.append(f'<span style="color:#c678dd;">{name}</span>')
                    elif ext in (".inp", ".xyz", ".zmat", ".out", ".log", ".json"):
                        styled.append(f'<span style="color:#e5c07b;">{name}</span>')
                    else:
                        styled.append(name)
                self.completions_label.setText("<b>Completions:</b> " + "&nbsp;&nbsp;".join(styled))
                self.completions_scroll.show()


class FindBar(QWidget):
    """Lightweight inline find & replace bar."""

    def __init__(self, editor: CodeEditor, parent=None):
        super().__init__(parent)
        self.editor = editor

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)
        outer.setSpacing(4)

        row1 = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("Find... (Ctrl+S next, Ctrl+R prev, Esc close)")
        self.input.returnPressed.connect(self.find_next)

        QShortcut(QKeySequence("Ctrl+S"), self, self.find_next)
        QShortcut(QKeySequence("Ctrl+R"), self, self.find_prev)
        QShortcut(QKeySequence("Escape"), self, self._close_and_focus_editor)

        btn_next = QPushButton("Next")
        btn_next.clicked.connect(self.find_next)

        btn_prev = QPushButton("Prev")
        btn_prev.clicked.connect(self.find_prev)

        btn_close = QPushButton("✕")
        btn_close.setFixedWidth(28)
        btn_close.clicked.connect(self.hide)

        row1.addWidget(QLabel("Find:"))
        row1.addWidget(self.input)
        row1.addWidget(btn_next)
        row1.addWidget(btn_prev)
        row1.addWidget(btn_close)

        self.replace_row = QWidget()
        row2 = QHBoxLayout(self.replace_row)
        row2.setContentsMargins(0, 0, 0, 0)
        self.replace_input = QLineEdit()
        self.replace_input.setPlaceholderText("Replace with...")
        btn_rep = QPushButton("Replace")
        btn_rep.clicked.connect(self.replace_one)
        btn_rep_all = QPushButton("Replace All")
        btn_rep_all.clicked.connect(self.replace_all)
        row2.addWidget(QLabel("Replace:"))
        row2.addWidget(self.replace_input)
        row2.addWidget(btn_rep)
        row2.addWidget(btn_rep_all)
        self.replace_row.hide()

        outer.addLayout(row1)
        outer.addWidget(self.replace_row)
        self.hide()

    def _close_and_focus_editor(self) -> None:
        self.hide()
        self.editor.setFocus()

    def open_and_focus(self, replace: bool = False, backward: bool = False) -> None:
        selected = self.editor.textCursor().selectedText()
        if selected and "\u2029" not in selected:
            self.input.setText(selected)
        self.replace_row.setVisible(replace)
        self.show()
        self.input.setFocus()
        self.input.selectAll()
        if backward and self.input.text():
            self.find_prev()

    def replace_one(self) -> None:
        query = self.input.text()
        if not query:
            return
        c = self.editor.textCursor()
        if c.hasSelection() and c.selectedText() == query:
            c.insertText(self.replace_input.text())
        self.find_next()

    def replace_all(self) -> None:
        query = self.input.text()
        if not query:
            return
        rep = self.replace_input.text()
        text = self.editor.toPlainText()
        count = text.count(query)
        if count:
            self.editor.setPlainText(text.replace(query, rep))

    def find_next(self) -> None:
        query = self.input.text()
        if not query:
            return
        if not self.editor.find(query):
            # Wrap around to start
            cursor = self.editor.textCursor()
            cursor.movePosition(cursor.MoveOperation.Start)
            self.editor.setTextCursor(cursor)
            self.editor.find(query)

    def find_prev(self) -> None:
        query = self.input.text()
        if not query:
            return
        flags = QTextDocument.FindFlag.FindBackward
        if not self.editor.find(query, flags):
            # Wrap around to end
            cursor = self.editor.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.editor.setTextCursor(cursor)
            self.editor.find(query, flags)


class EditorPane(QWidget):
    """A single split pane with a file-title header, per-pane tab bar, and stacked CodeEditors."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.header = QWidget()
        self.header.setFixedHeight(26)
        hlay = QHBoxLayout(self.header)
        hlay.setContentsMargins(8, 0, 4, 0)
        hlay.setSpacing(6)

        self.title_label = QLabel("Untitled")
        self.title_label.setStyleSheet("font-weight: bold; font-size: 11px;")
        hlay.addWidget(self.title_label)

        self.tab_bar = QTabBar()
        self.tab_bar.setTabsClosable(True)
        self.tab_bar.setMovable(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setDrawBase(False)
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideRight)
        self.tab_bar.setStyleSheet(
            "QTabBar::tab { padding: 2px 8px; margin: 1px 2px; border-radius: 3px; font-size: 11px; }"
            "QTabBar::tab:selected { background: #3b4252; color: #eceff4; font-weight: bold; }"
            "QTabBar::tab:!selected { background: transparent; color: #9aa5b1; }"
        )
        self.tab_bar.hide()
        hlay.addWidget(self.tab_bar, 1)

        lay.addWidget(self.header)

        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)

        self.tab_bar.currentChanged.connect(self._on_tab_switched)
        self.tab_bar.tabMoved.connect(self._on_tab_moved)

    def _on_tab_switched(self, idx: int) -> None:
        if 0 <= idx < self.stack.count():
            self.stack.setCurrentIndex(idx)

    def _on_tab_moved(self, from_idx: int, to_idx: int) -> None:
        w = self.stack.widget(from_idx)
        if w is not None:
            self.stack.removeWidget(w)
            self.stack.insertWidget(to_idx, w)
            self.stack.setCurrentIndex(self.tab_bar.currentIndex())

    def current_editor(self) -> CodeEditor:
        return self.stack.currentWidget()

    def editors(self) -> list[CodeEditor]:
        return [self.stack.widget(i) for i in range(self.stack.count())]

    def add_editor(self, ed: CodeEditor, title: str = "Untitled") -> int:
        if not hasattr(ed, "_file_path"):
            ed._file_path = None
        self.stack.addWidget(ed)
        idx = self.tab_bar.addTab(title)
        self.tab_bar.setCurrentIndex(idx)
        self.stack.setCurrentIndex(idx)
        self.update_header(is_active=True)
        return idx

    def remove_editor_at(self, idx: int) -> CodeEditor | None:
        if not (0 <= idx < self.stack.count()):
            return None
        ed = self.stack.widget(idx)
        self.stack.removeWidget(ed)
        self.tab_bar.removeTab(idx)
        self.update_header(is_active=True)
        return ed

    def update_header(self, is_active: bool = False) -> None:
        cur = self.current_editor()
        if cur is not None:
            fp = getattr(cur, "_file_path", None)
            name = fp.name if fp else "Untitled"
            mod = "*" if cur.document().isModified() else ""
            self.title_label.setText(f"{name}{mod}")
            self.title_label.setToolTip(str(fp) if fp else "Untitled")
        for i in range(self.stack.count()):
            ed = self.stack.widget(i)
            fp = getattr(ed, "_file_path", None)
            tname = fp.name if fp else "Untitled"
            tmod = "*" if ed.document().isModified() else ""
            self.tab_bar.setTabText(i, f"{tname}{tmod}")
            if fp:
                self.tab_bar.setTabToolTip(i, str(fp))
        self.tab_bar.setVisible(self.tab_bar.count() > 1)
        if is_active:
            self.header.setStyleSheet("background: #2e3440; border-bottom: 1px solid #5e81ac;")
            self.title_label.setStyleSheet("color: #eceff4; font-weight: bold; font-size: 11px;")
        else:
            self.header.setStyleSheet("background: #242933; border-bottom: 1px solid #3b4252;")
            self.title_label.setStyleSheet("color: #8892a0; font-weight: normal; font-size: 11px;")


class MainWindow(QMainWindow, ChemToolsMixin):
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

        self.pdf_preview = QScrollArea()
        self.pdf_preview.setWidgetResizable(True)
        self._pdf_pixmaps: list[QPixmap] = []
        self._pdf_zoom: float = 1.0
        self.pdf_container = QWidget()
        self.pdf_layout = QVBoxLayout(self.pdf_container)
        self.pdf_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        pdf_toolbar = QHBoxLayout()
        btn_pdf_out = QPushButton("-")
        btn_pdf_out.setFixedWidth(28)
        btn_pdf_out.clicked.connect(lambda: self._zoom_pdf(0.85))
        btn_pdf_fit = QPushButton("Fit")
        btn_pdf_fit.setFixedWidth(40)
        btn_pdf_fit.clicked.connect(lambda: self._zoom_pdf(0.0))
        btn_pdf_in = QPushButton("+")
        btn_pdf_in.setFixedWidth(28)
        btn_pdf_in.clicked.connect(lambda: self._zoom_pdf(1.18))
        pdf_toolbar.addWidget(btn_pdf_out)
        pdf_toolbar.addWidget(btn_pdf_fit)
        pdf_toolbar.addWidget(btn_pdf_in)
        pdf_toolbar.addStretch()
        self.pdf_layout.addLayout(pdf_toolbar)

        self.pdf_preview.setWidget(self.pdf_container)
        self.pdf_preview.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.pdf_preview.installEventFilter(self)
        self.pdf_preview.viewport().installEventFilter(self)
        self.pdf_preview.hide()
        self._pdf_dpi = 200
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
        self.collab.remote_update.connect(self._on_collab_remote_update)
        self.collab.remote_delta.connect(self._on_collab_remote_delta)
        self.collab.status_changed.connect(lambda m: self.statusBar().showMessage(m, 4000))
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

        # Mode menu
        mode_menu = menu_bar.addMenu("&Mode")
        self.act_toggle_mode = QAction("Cycle &Mode (Standard / Emacs / Vim)", self)
        self.act_toggle_mode.setShortcut(QKeySequence("Ctrl+Shift+E"))
        self.act_toggle_mode.triggered.connect(self.editor.toggle_mode)
        mode_menu.addAction(self.act_toggle_mode)

        # View menu
        view_menu = menu_bar.addMenu("&View")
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

        act_term = QAction("Open &Terminal Pane", self)
        act_term.setShortcut(QKeySequence("F12"))
        act_term.triggered.connect(self.open_terminal_pane)
        view_menu.addAction(act_term)

        view_menu.addSeparator()
        act_font = QAction("&Font...", self)
        act_font.triggered.connect(self.choose_font)
        view_menu.addAction(act_font)

        act_keybindings = QAction("&Keybindings Map...", self)
        act_keybindings.triggered.connect(self.open_keybindings_dialog)
        view_menu.addAction(act_keybindings)

        # TeX menu
        tex_menu = menu_bar.addMenu("&TeX")
        act_tex_compile = QAction("&Compile && View PDF", self)
        act_tex_compile.setShortcuts([QKeySequence("Ctrl+Shift+B"), QKeySequence("Ctrl+Return")])
        act_tex_compile.triggered.connect(self.smart_compile_or_run)
        tex_menu.addAction(act_tex_compile)

        act_tex_slide = QAction("Compile Current &Slide (Beamer)", self)
        act_tex_slide.setShortcut(QKeySequence("Ctrl+Shift+L"))
        act_tex_slide.triggered.connect(self.tex_compile_current_slide)
        tex_menu.addAction(act_tex_slide)

        act_toggle_pdf = QAction("Toggle &PDF Pane", self)
        act_toggle_pdf.setShortcut(QKeySequence("Ctrl+Shift+P"))
        act_toggle_pdf.triggered.connect(self.toggle_pdf_pane)
        tex_menu.addAction(act_toggle_pdf)

        act_tex_full = QAction("&Full Build (pdflatex + bibtex)", self)
        act_tex_full.triggered.connect(self.tex_full_build)
        tex_menu.addAction(act_tex_full)

        act_tex_outline = QAction("Toggle &Outline", self)
        act_tex_outline.setCheckable(True)
        act_tex_outline.triggered.connect(self.toggle_tex_outline)
        tex_menu.addAction(act_tex_outline)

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

        act_eq_prev = QAction("Preview &Equation / \\ce{...}", self)
        act_eq_prev.setShortcut(QKeySequence("Ctrl+Shift+Q"))
        act_eq_prev.triggered.connect(self.tex_preview_equation)
        tex_menu.addAction(act_eq_prev)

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

        act_wrap_ce = QAction("Wrap Selection as \\&ce{...}", self)
        act_wrap_ce.triggered.connect(lambda: self._wrap_selection("\\ce{", "}"))
        tex_menu.addAction(act_wrap_ce)

        act_wrap_num = QAction("Wrap Selection as \\&num{...}", self)
        act_wrap_num.triggered.connect(lambda: self._wrap_selection("\\num{", "}"))
        tex_menu.addAction(act_wrap_num)

        act_wrap_bf = QAction("Wrap Selection as \\textbf{...}", self)
        act_wrap_bf.triggered.connect(lambda: self._wrap_selection("\\textbf{", "}"))
        tex_menu.addAction(act_wrap_bf)

        act_wrap_it = QAction("Wrap Selection as \\textit{...}", self)
        act_wrap_it.triggered.connect(lambda: self._wrap_selection("\\textit{", "}"))
        tex_menu.addAction(act_wrap_it)

        act_wrap_math = QAction("Wrap Selection as $...$", self)
        act_wrap_math.triggered.connect(lambda: self._wrap_selection("$", "$"))
        tex_menu.addAction(act_wrap_math)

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

        act_proj_tree = QAction("Toggle &Project File Tree", self)
        act_proj_tree.setCheckable(True)
        act_proj_tree.triggered.connect(self.toggle_project_tree)
        view_menu.addAction(act_proj_tree)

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

        # Collab menu
        collab_menu = menu_bar.addMenu("&Collab")
        act_collab_conn = QAction("&Connect to Room...", self)
        act_collab_conn.triggered.connect(self.collab_connect_dialog)
        collab_menu.addAction(act_collab_conn)

        act_collab_disc = QAction("&Disconnect", self)
        act_collab_disc.triggered.connect(self.collab.disconnect_room)
        collab_menu.addAction(act_collab_disc)

        self._setup_chem_menu(menu_bar)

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
            {"id": "view.next_tab", "category": "View", "label": "Cycle Tabs in Active Pane", "default": "Ctrl+Tab", "obj": act_next_tab},
            {"id": "view.next_pane", "category": "View", "label": "Switch Window / Pane", "default": "Ctrl+Shift+Tab", "obj": act_next_win},
            {"id": "view.pdf_focus", "category": "View", "label": "Switch Focus: Editor <-> PDF", "default": "F6", "obj": act_pdf_focus},
            {"id": "view.md_preview", "category": "View", "label": "Toggle Live Preview", "default": "Ctrl+Shift+M", "obj": self.act_md_preview},
            {"id": "view.zen", "category": "View", "label": "Toggle Zen Mode", "default": "Ctrl+Shift+Z", "obj": self.act_zen},
            {"id": "view.terminal", "category": "View", "label": "Open Terminal Pane", "default": "F12", "obj": act_term},
            {"id": "view.run_cmd", "category": "View", "label": "Run Shell Command...", "default": "Ctrl+Shift+R", "obj": act_run_cmd},
            {"id": "view.switch_buf", "category": "View", "label": "Switch Buffer / Recent", "default": "Ctrl+B", "obj": sc_buf},
            {"id": "view.new_tab", "category": "View", "label": "New Tab", "default": "Ctrl+T", "obj": sc_ntab},
            {"id": "view.close_tab", "category": "View", "label": "Close Tab", "default": "Ctrl+Shift+W", "obj": sc_ctab},
            {"id": "tex.compile", "category": "TeX", "label": "Compile & View PDF", "default": "Ctrl+Shift+B", "obj": act_tex_compile},
            {"id": "tex.slide", "category": "TeX", "label": "Compile Current Slide (Beamer)", "default": "Ctrl+Shift+L", "obj": act_tex_slide},
            {"id": "tex.toggle_pdf", "category": "TeX", "label": "Toggle PDF Pane", "default": "Ctrl+Shift+P", "obj": act_toggle_pdf},
            {"id": "tex.eq_preview", "category": "TeX", "label": "Preview Equation / \\ce{...}", "default": "Ctrl+Shift+Q", "obj": act_eq_prev},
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

        sb.addPermanentWidget(self.pos_label)
        sb.addPermanentWidget(self.visual_button)
        sb.addPermanentWidget(self.theme_button)
        sb.addPermanentWidget(self.mode_button)

    def _connect_editor_signals(self, ed: CodeEditor) -> None:
        ed.cursorPositionChanged.connect(self._update_cursor_status)
        ed.cursorPositionChanged.connect(self._on_cursor_moved_for_sync)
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

    def _connect_pane_signals(self, pane: EditorPane) -> None:
        pane.tab_bar.currentChanged.connect(lambda _idx, p=pane: self._on_pane_tab_changed(p))
        pane.tab_bar.tabCloseRequested.connect(lambda idx, p=pane: self._on_pane_tab_close_requested(p, idx))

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
        w = self.focusWidget()
        if w is self.pdf_preview.viewport():
            w = self.pdf_preview
        while w:
            p = w.parentWidget()
            if isinstance(p, QSplitter) and p.orientation() == orient:
                vis = [i for i in range(p.count()) if p.widget(i).isVisible()]
                idx = p.indexOf(w)
                if idx in vis:
                    pos = vis.index(idx) + step
                    if 0 <= pos < len(vis):
                        nxt = p.widget(vis[pos])
                        if isinstance(nxt, EditorPane):
                            ed = nxt.current_editor()
                            ed.setFocus()
                            self.editor = ed
                            self.find_bar.editor = ed
                            self._sync_panes_list()
                            self._update_title()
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

    def toggle_markdown_preview(self, checked: bool) -> None:
        if checked:
            self.pdf_preview.hide()
            self._consolidate_vertical_panes_to_tabs()
        self.md_preview.setVisible(checked)
        if hasattr(self, "act_md_preview"):
            self.act_md_preview.setChecked(checked)
        if checked:
            self._apply_markdown_theme()
            self._render_preview()
            self._set_preview_half_window(self.md_preview)
            QTimer.singleShot(0, lambda: self._set_preview_half_window(self.md_preview))

    def _update_markdown_preview(self) -> None:
        if self.md_preview.isVisible():
            self._render_preview()

    def _render_preview(self) -> None:
        self._current_preview_source = self.current_file
        text = self.editor.toPlainText()
        ext = self.current_file.suffix.lower() if self.current_file else ".md"
        if ext in (".html", ".htm"):
            self.md_preview.setHtml(text)
        elif ext in (".csv", ".tsv"):
            delim = "\t" if ext == ".tsv" else ","
            rows = list(csv.reader(io.StringIO(text), delimiter=delim))
            trs = "".join(
                "<tr>" + "".join(f"<td style='padding:4px 8px;border:1px solid #666;'>{html.escape(c)}</td>" for c in r) + "</tr>"
                for r in rows[:500]
            )
            self.md_preview.setHtml(f"<table style='border-collapse:collapse;'>{trs}</table>")
        elif ext == ".json":
            try:
                pretty = json.dumps(json.loads(text), indent=2)
            except json.JSONDecodeError as exc:
                pretty = f"JSON Error: {exc}\n\n{text}"
            self.md_preview.setPlainText(pretty)
        elif ext == ".xyz":
            lines = text.splitlines()
            trs = ["<tr><th>#</th><th>Atom</th><th>X</th><th>Y</th><th>Z</th></tr>"]
            for idx, line in enumerate(lines[2:], start=1):
                parts = line.split()
                if len(parts) >= 4:
                    trs.append("<tr>" + "".join(f"<td style='padding:2px 8px;'>{html.escape(v)}</td>" for v in (str(idx), parts[0], parts[1], parts[2], parts[3])) + "</tr>")
            self.md_preview.setHtml(f"<table style='border-collapse:collapse;'>{''.join(trs)}</table>")
        elif ext == ".tex":
            body = html.escape(text)
            body = re.sub(r"\\section\*?\{([^}]*)\}", r"<h2>\1</h2>", body)
            body = re.sub(r"\\subsection\*?\{([^}]*)\}", r"<h3>\1</h3>", body)
            body = re.sub(r"\\textbf\{([^}]*)\}", r"<b>\1</b>", body)
            body = re.sub(r"\\textit\{([^}]*)\}", r"<i>\1</i>", body)
            body = body.replace("\n\n", "<br><br>")
            self.md_preview.setHtml(body)
        else:
            self.md_preview.setMarkdown(text)

    def toggle_markdown_theme(self) -> None:
        self._md_theme = "dark" if self._md_theme == "light" else "light"
        self._apply_markdown_theme()

    def _apply_markdown_theme(self) -> None:
        t = THEMES[self._md_theme]
        self.md_preview.setStyleSheet(
            f"QTextBrowser {{ background-color: {t['bg']}; color: {t['fg']}; "
            f"border-left: 1px solid {t['gutter_fg']}; padding: 12px; }}"
        )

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

        if theme_name == "light":
            self.setStyleSheet("")
            self.emacs_hint_bar.setStyleSheet(
                "background-color: #eef2ff; color: #1e293b; border-top: 1px solid #cbd5e1; font-size: 11px;"
            )
        elif theme_name == "dark":
            self.setStyleSheet(
                "QMainWindow, QMenuBar, QStatusBar { background-color: #181825; color: #cdd6f4; }"
                "QMenuBar::item:selected, QMenu::item:selected { background-color: #313244; }"
                "QMenu { background-color: #1e1e2e; color: #cdd6f4; border: 1px solid #45475a; }"
                "QPushButton, QLabel { color: #cdd6f4; }"
                "QLineEdit { background-color: #313244; color: #cdd6f4; border: 1px solid #45475a; padding: 2px; }"
            )
            self.emacs_hint_bar.setStyleSheet(
                "background-color: #11111b; color: #a6e3a1; border-top: 1px solid #313244; font-size: 11px;"
            )
        else:  # high_contrast
            self.setStyleSheet(
                "QMainWindow, QMenuBar, QStatusBar { background-color: #000000; color: #ffffff; }"
                "QMenuBar::item:selected, QMenu::item:selected { background-color: #005f87; }"
                "QMenu { background-color: #000000; color: #ffffff; border: 1px solid #00e5ff; }"
                "QPushButton, QLabel { color: #ffffff; }"
                "QLineEdit { background-color: #000000; color: #ffffff; border: 1px solid #00e5ff; padding: 2px; }"
            )
            self.emacs_hint_bar.setStyleSheet(
                "background-color: #0a0a0a; color: #00e5ff; border-top: 1px solid #00e5ff; font-size: 11px; font-weight: bold;"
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

    def _resolve_tex_root(self) -> Path | None:
        if not self.current_file or not self.current_file.parent.exists():
            return None
        for line in self.editor.toPlainText().splitlines()[:10]:
            m = re.match(r"%\s*!TEX\s+root\s*=\s*(.+)", line.strip(), re.IGNORECASE)
            if m:
                root_p = (self.current_file.parent / m.group(1).strip()).resolve()
                if root_p.exists():
                    return root_p
        return self.current_file

    def smart_compile_or_run(self) -> None:
        ext = self.current_file.suffix.lower() if self.current_file else ""
        if ext == ".tex":
            self.tex_compile_and_view()
        elif ext == ".py" and self.current_file:
            if self.save_file():
                self._on_minibuffer_run(f"python3 {self.current_file.name}")
        elif ext in (".md", ".html", ".htm", ".csv", ".tsv", ".json", ".xyz"):
            self.toggle_markdown_preview(True)
        else:
            self.tex_compile_and_view()

    def tex_compile_current_slide(self) -> None:
        text = self.editor.toPlainText()
        pos = self.editor.textCursor().position()
        start = text.rfind("\\begin{frame}", 0, pos + 13)
        end = text.find("\\end{frame}", pos)
        if start == -1 or end == -1:
            self.statusBar().showMessage("Place cursor inside a \\begin{frame}...\\end{frame}", 3000)
            return
        frame_src = text[start : end + len("\\end{frame}")]
        doc_idx = text.find("\\begin{document}")
        preamble = text[:doc_idx] if doc_idx != -1 else "\\documentclass{beamer}\n"
        env = os.environ.copy()
        if self.current_file:
            env["TEXINPUTS"] = f"{self.current_file.parent}{os.pathsep}{env.get('TEXINPUTS', '')}"
        self.statusBar().showMessage("Compiling current slide...", 2000)
        tmpdir = tempfile.mkdtemp()
        tex_p = Path(tmpdir) / "slide.tex"
        tex_p.write_text(f"{preamble}\n\\begin{{document}}\n{frame_src}\n\\end{{document}}\n", encoding="utf-8")
        try:
            res = subprocess.run(["pdflatex", "-interaction=nonstopmode", "slide.tex"], cwd=tmpdir, env=env, capture_output=True, text=True)
        except OSError as exc:
            shutil.rmtree(tmpdir, ignore_errors=True)
            self.statusBar().showMessage(f"Slide compile failed: {exc}", 4000)
            return
        pdf_p = Path(tmpdir) / "slide.pdf"
        if not pdf_p.exists():
            self._populate_tex_errors(res.stdout + "\n" + res.stderr)
            shutil.rmtree(tmpdir, ignore_errors=True)
            self.statusBar().showMessage("Slide compile failed (see errors below)", 4000)
            return
        self.tex_log_list.hide()
        if shutil.which("pdftoppm"):
            self._show_pdf_in_pane(pdf_p, cleanup_source_dir=tmpdir)
        else:
            shutil.rmtree(tmpdir, ignore_errors=True)
        self.statusBar().showMessage("Compiled current slide", 2500)

    def set_tex_engine(self, engine: str) -> None:
        if engine not in ("pdflatex", "xelatex", "lualatex"):
            return
        self._tex_engine = engine
        for eng, act in getattr(self, "_tex_engine_actions", {}).items():
            act.setChecked(eng == engine)
        self.statusBar().showMessage(f"TeX engine: {engine}", 2000)

    def tex_compile_and_view(self, _from_auto: bool = False) -> None:
        target = self._resolve_tex_root()
        if not target or target.suffix.lower() != ".tex":
            self.statusBar().showMessage("Open or save a .tex file first", 2500)
            return
        if not _from_auto and not self.save_file():
            return
        if getattr(self, "_tex_worker", None) and self._tex_worker.isRunning():
            self.statusBar().showMessage("Already compiling...", 2000)
            return
        cwd = str(target.parent)
        engine = getattr(self, "_tex_engine", "pdflatex")
        self.statusBar().showMessage(f"Compiling {target.name} ({engine})...", 0)
        if hasattr(self, "emacs_modeline"):
            self.emacs_modeline.setText(f"-UUU:----F1  {target.name}   [Compiling...]")

        class _Worker(QThread):
            done = pyqtSignal(int, str)

            def run(self_w) -> None:
                try:
                    res = subprocess.run(
                        [engine, "-synctex=1", "-interaction=nonstopmode", target.name],
                        cwd=cwd,
                        capture_output=True,
                        text=True,
                    )
                    self_w.done.emit(res.returncode, res.stdout + "\n" + res.stderr)
                except OSError as exc:
                    self_w.done.emit(1, str(exc))

        self._tex_worker = _Worker(self)
        self._tex_worker.done.connect(lambda rc, out: self._on_tex_compile_done(target, rc, out))
        self._tex_worker.start()

    def _on_tex_compile_done(self, target: Path, returncode: int, output: str) -> None:
        if returncode != 0:
            self._populate_tex_errors(output)
            self.statusBar().showMessage("pdflatex failed (click an error below to jump)", 4000)
            return
        warnings = [
            ln.strip()
            for ln in output.splitlines()
            if any(tok in ln for tok in ("Overfull \\hbox", "Underfull \\hbox", "Citation `", "Reference `", "undefined"))
        ]
        if warnings:
            self.tex_log_list.clear()
            for w in warnings[:30]:
                self.tex_log_list.addItem(QListWidgetItem(w))
            self.tex_log_list.show()
        else:
            self.tex_log_list.hide()
        pdf_path = target.with_suffix(".pdf")
        if pdf_path.exists():
            if shutil.which("pdftoppm"):
                self._show_pdf_in_pane(pdf_path)
            elif sys.platform.startswith("linux"):
                subprocess.Popen(["xdg-open", str(pdf_path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(pdf_path)])
            elif os.name == "nt":
                os.startfile(str(pdf_path))
        self.statusBar().showMessage(f"Compiled {target.name}", 2500)
        self.statusBar().showMessage(f"Compiled {pdf_path.name}", 3000)
        self._save_compile_snapshot()

    def _show_pdf_in_pane(self, pdf_path: Path, consolidate: bool = True, cleanup_source_dir: str | None = None) -> None:
        self._current_pdf_path = pdf_path
        self.md_preview.hide()
        if consolidate:
            self._consolidate_vertical_panes_to_tabs()
        dpi = self._pdf_dpi
        tmpdir = tempfile.mkdtemp()
        prefix = os.path.join(tmpdir, "page")

        class _PdfWorker(QThread):
            done = pyqtSignal(list)

            def run(self_w) -> None:
                subprocess.run(["pdftoppm", "-png", "-r", str(dpi), str(pdf_path), prefix], check=False)
                paths = [str(p) for p in sorted(Path(tmpdir).glob("page-*.png"))]
                self_w.done.emit(paths)

        def _on_rendered(paths: list[str]) -> None:
            self._pdf_pixmaps = [QPixmap(p) for p in paths]
            shutil.rmtree(tmpdir, ignore_errors=True)
            if cleanup_source_dir:
                shutil.rmtree(cleanup_source_dir, ignore_errors=True)
            self.pdf_preview.show()
            self._set_preview_half_window(self.pdf_preview)
            self._render_pdf_pages()
            QTimer.singleShot(0, lambda: (self._set_preview_half_window(self.pdf_preview), self._render_pdf_pages()))

        self._pdf_worker = _PdfWorker(self)
        self._pdf_worker.done.connect(_on_rendered)
        self._pdf_worker.start()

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

    def _handle_pdf_key(self, event) -> bool:
        vbar = self.pdf_preview.verticalScrollBar()
        hbar = self.pdf_preview.horizontalScrollBar()
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        step = 60
        page_step = max(100, self.pdf_preview.viewport().height() - 40)

        if getattr(self, "_pdf_cx_prefix", False):
            self._pdf_cx_prefix = False
            if key == Qt.Key.Key_0:
                self.close_current_pane()
                return True
            if key == Qt.Key.Key_1:
                self.close_other_panes()
                return True
            if key == Qt.Key.Key_2:
                self.split_pane(Qt.Orientation.Vertical)
                return True
            if key == Qt.Key.Key_3:
                self.split_pane(Qt.Orientation.Horizontal)
                return True
            if key == Qt.Key.Key_O:
                self.focus_next_pane()
                return True
        if ctrl and key == Qt.Key.Key_X:
            self._pdf_cx_prefix = True
            self.statusBar().showMessage("C-x-", 2000)
            return True

        # Vim & Emacs vertical/horizontal motion
        if (not ctrl and not alt and key == Qt.Key.Key_J) or (ctrl and key == Qt.Key.Key_N):
            vbar.setValue(vbar.value() + step)
            return True
        if (not ctrl and not alt and key == Qt.Key.Key_K) or (ctrl and key == Qt.Key.Key_P):
            vbar.setValue(vbar.value() - step)
            return True
        if not ctrl and not alt and key == Qt.Key.Key_H:
            hbar.setValue(hbar.value() - step)
            return True
        if not ctrl and not alt and key == Qt.Key.Key_L:
            hbar.setValue(hbar.value() + step)
            return True

        # Half-page / full-page motion (Vim C-d/C-u/C-f/C-b/Space, Emacs C-v/M-v)
        if ctrl and key == Qt.Key.Key_D:
            vbar.setValue(vbar.value() + page_step // 2)
            return True
        if ctrl and key == Qt.Key.Key_U:
            vbar.setValue(vbar.value() - page_step // 2)
            return True
        if (ctrl and key in (Qt.Key.Key_V, Qt.Key.Key_F)) or (not ctrl and not alt and key == Qt.Key.Key_Space):
            vbar.setValue(vbar.value() + page_step)
            return True
        if (alt and key == Qt.Key.Key_V) or (ctrl and key == Qt.Key.Key_B) or (not ctrl and not alt and key == Qt.Key.Key_Backspace):
            vbar.setValue(vbar.value() - page_step)
            return True

        # Top / Bottom (Vim g/G, Emacs M-</M->)
        if (not ctrl and not alt and not shift and key == Qt.Key.Key_G) or (alt and key == Qt.Key.Key_Less) or key == Qt.Key.Key_Home:
            vbar.setValue(vbar.minimum())
            return True
        if (not ctrl and not alt and shift and key == Qt.Key.Key_G) or (alt and key == Qt.Key.Key_Greater) or key == Qt.Key.Key_End:
            vbar.setValue(vbar.maximum())
            return True

        # Zoom shortcuts
        if not ctrl and not alt and key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self._zoom_pdf(1.18)
            return True
        if not ctrl and not alt and key == Qt.Key.Key_Minus:
            self._zoom_pdf(0.85)
            return True
        if not ctrl and not alt and key == Qt.Key.Key_0:
            self._zoom_pdf(0.0)
            return True
        if not ctrl and not alt and key in (Qt.Key.Key_Escape, Qt.Key.Key_Q):
            self.editor.setFocus()
            return True
        return False

    def _on_splitter_resized(self, _pos: int = 0, _index: int = 0) -> None:
        if self.pdf_preview.isVisible() and self._pdf_pixmaps:
            self._render_pdf_pages()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._on_splitter_resized()

    def _zoom_pdf(self, factor: float) -> None:
        self._pdf_zoom = 1.0 if factor == 0.0 else max(0.3, min(3.0, self._pdf_zoom * factor))
        self._render_pdf_pages()

    def _render_pdf_pages(self) -> None:
        # Keep index 0 (the zoom toolbar), remove old page labels
        while self.pdf_layout.count() > 1:
            item = self.pdf_layout.takeAt(1)
            if item.widget():
                item.widget().deleteLater()
        target_w = max(200, int((self.pdf_preview.viewport().width() - 28) * self._pdf_zoom))
        for idx, pm in enumerate(self._pdf_pixmaps, start=1):
            lbl = _PdfPageLabel(idx, pm.width(), pm.height())
            lbl.setPixmap(pm.scaledToWidth(target_w, Qt.TransformationMode.SmoothTransformation))
            lbl.double_clicked.connect(self._on_pdf_double_clicked)
            self.pdf_layout.addWidget(lbl)

    def tex_full_build(self) -> None:
        if not self.current_file or self.current_file.suffix.lower() != ".tex" or not self.save_file():
            return
        cwd = str(self.current_file.parent)
        stem = self.current_file.stem
        engine = getattr(self, "_tex_engine", "pdflatex")
        for cmd in (
            [engine, "-interaction=nonstopmode", self.current_file.name],
            ["bibtex", stem],
            [engine, "-interaction=nonstopmode", self.current_file.name],
            [engine, "-interaction=nonstopmode", self.current_file.name],
        ):
            res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
            if res.returncode != 0 and cmd[0] == engine:
                self._populate_tex_errors(res.stdout + "\n" + res.stderr)
                self.statusBar().showMessage("Full build failed (click an error below)", 4000)
                return
        self.tex_log_list.hide()
        pdf_path = self.current_file.with_suffix(".pdf")
        if pdf_path.exists() and shutil.which("pdftoppm"):
            self._show_pdf_in_pane(pdf_path)
        self.statusBar().showMessage(f"Full build complete: {pdf_path.name}", 3000)

    def _populate_tex_errors(self, log_text: str) -> None:
        self.tex_log_list.clear()
        lines = log_text.splitlines()
        for idx, line in enumerate(lines):
            if line.startswith("!") or re.match(r"^l\.\d+", line):
                m = re.match(r"^l\.(\d+)", line)
                line_num = int(m.group(1)) if m else None
                item = QListWidgetItem(line)
                item.setData(Qt.ItemDataRole.UserRole, line_num)
                self.tex_log_list.addItem(item)
        if self.tex_log_list.count() == 0:
            self.tex_log_list.addItem(QListWidgetItem(lines[-1] if lines else "pdflatex error"))
        self.tex_log_list.show()

    def _on_tex_error_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, tuple) and len(data) == 2:
            fpath, line_num = data
            if fpath and (not self.current_file or Path(fpath) != self.current_file):
                if self._confirm_discard():
                    self.open_file(fpath, line=line_num)
                    return
            self.editor.goto_line(line_num)
            self.editor.setFocus()
        elif isinstance(data, int):
            self.editor.goto_line(data)
            self.editor.setFocus()

    def find_in_project(self) -> None:
        query, ok = QInputDialog.getText(self, "Find in Project", "Search text:")
        if not ok or not query.strip():
            return
        q = query.strip()
        base = self.current_file.parent if self.current_file else Path.cwd()
        self.tex_log_list.clear()
        for p in sorted(base.rglob("*")):
            if p.is_file() and p.suffix.lower() in (".tex", ".bib", ".py", ".inp", ".md"):
                try:
                    for idx, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
                        if q in line:
                            item = QListWidgetItem(f"{p.name}:{idx}: {line.strip()[:80]}")
                            item.setData(Qt.ItemDataRole.UserRole, (str(p), idx))
                            self.tex_log_list.addItem(item)
                except OSError:
                    pass
        if self.tex_log_list.count():
            self.tex_log_list.show()
        else:
            self.statusBar().showMessage(f"No matches for '{q}'", 2500)

    def tex_list_comments(self) -> None:
        self.tex_log_list.clear()
        for idx, line in enumerate(self.editor.toPlainText().splitlines(), start=1):
            if re.search(r"%\s*(?:TODO|FIXME|@comment)", line, re.IGNORECASE):
                item = QListWidgetItem(f"Line {idx}: {line.strip()}")
                item.setData(Qt.ItemDataRole.UserRole, idx)
                self.tex_log_list.addItem(item)
        if self.tex_log_list.count():
            self.tex_log_list.show()
        else:
            self.statusBar().showMessage("No TODO / @comment notes found", 2500)

    def tex_fetch_doi(self) -> None:
        doi, ok = QInputDialog.getText(self, "Fetch BibTeX", "Enter DOI (e.g. 10.1021/...):")
        if not ok or not doi.strip():
            return
        url = f"https://doi.org/{doi.strip()}"
        req = urllib.request.Request(url, headers={"Accept": "application/x-bibtex"})
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                bib = resp.read().decode("utf-8").strip()
            self.editor.textCursor().insertText(bib + "\n\n")
            self.statusBar().showMessage("Inserted BibTeX from DOI", 2500)
        except Exception as exc:
            self.statusBar().showMessage(f"DOI fetch failed: {exc}", 4000)

    def toggle_tex_outline(self, checked: bool) -> None:
        self.outline_list.setVisible(checked)
        if checked:
            self._refresh_outline()

    def _refresh_outline(self) -> None:
        self.outline_list.clear()
        text = self.editor.toPlainText()
        for idx, line in enumerate(text.splitlines(), start=1):
            m = re.search(r"\\(section|subsection|subsubsection|label)\*?\{([^}]*)\}", line)
            if m:
                kind, title = m.group(1), m.group(2)
                indent = "  " * {"section": 0, "subsection": 1, "subsubsection": 2, "label": 1}[kind]
                item = QListWidgetItem(f"{indent}{kind}: {title} (L{idx})")
                item.setData(Qt.ItemDataRole.UserRole, idx)
                self.outline_list.addItem(item)
        if self.outline_list.count() == 0:
            from chem_tools import find_chem_outline_items
            for idx, label in find_chem_outline_items(text):
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, idx)
                self.outline_list.addItem(item)

    def _on_outline_clicked(self, item: QListWidgetItem) -> None:
        line_num = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(line_num, int):
            self.editor.goto_line(line_num)
            self.editor.setFocus()

    def toggle_project_tree(self, checked: bool) -> None:
        self.file_tree.setVisible(checked)

    def _on_tree_double_clicked(self, index) -> None:
        path = self.file_model.filePath(index)
        if Path(path).is_file() and self._confirm_discard():
            self.open_file(path)

    def _on_cursor_moved_for_sync(self) -> None:
        if self._sync_guard:
            return
        if self.pdf_preview.isVisible() and self.current_file and self.current_file.suffix.lower() == ".tex":
            if not self._src_to_pdf_timer.isActive():
                self._src_to_pdf_timer.start(80)

    def _auto_sync_source_to_pdf(self) -> None:
        if self._sync_guard or not self.pdf_preview.isVisible():
            return
        target = self._resolve_tex_root()
        if not target or target.suffix.lower() != ".tex" or not shutil.which("synctex"):
            return
        pdf_path = target.with_suffix(".pdf")
        if not pdf_path.exists():
            return
        self._sync_guard = True
        try:
            self.tex_synctex_jump()
        finally:
            QTimer.singleShot(100, lambda: setattr(self, "_sync_guard", False))

    def set_pdf_dpi(self, dpi: int) -> None:
        self._pdf_dpi = dpi
        self.statusBar().showMessage(f"PDF Render Quality: {dpi} DPI", 2500)

    def _auto_sync_pdf_to_source(self) -> None:
        if self._sync_guard or not self.pdf_preview.isVisible():
            return
        target = self._resolve_tex_root()
        if not target or target.suffix.lower() != ".tex" or not shutil.which("synctex"):
            return
        pdf_path = target.with_suffix(".pdf")
        if not pdf_path.exists() or self.pdf_layout.count() <= 1:
            return
        vp_center_y = self.pdf_preview.verticalScrollBar().value() + self.pdf_preview.viewport().height() // 2
        best_page = 1
        for i in range(1, self.pdf_layout.count()):
            w = self.pdf_layout.itemAt(i).widget()
            if w and w.y() <= vp_center_y <= w.y() + w.height():
                best_page = i
                break
            if w and w.y() <= vp_center_y:
                best_page = i
        lbl = self.pdf_layout.itemAt(best_page).widget()
        if not isinstance(lbl, _PdfPageLabel):
            return
        x_pt = 0.5 * lbl.orig_w * 72.0 / self._pdf_dpi
        y_pt = 0.5 * lbl.orig_h * 72.0 / self._pdf_dpi
        res = subprocess.run(
            ["synctex", "edit", "-o", f"{best_page}:{x_pt:.1f}:{y_pt:.1f}:{pdf_path}"],
            capture_output=True,
            text=True,
        )
        m_line = re.search(r"Line:(\d+)", res.stdout)
        if m_line:
            self._sync_guard = True
            try:
                self.editor.goto_line(int(m_line.group(1)))
            finally:
                QTimer.singleShot(100, lambda: setattr(self, "_sync_guard", False))

    def tex_synctex_jump(self, line: int | None = None, col: int = 1) -> None:
        target = self._resolve_tex_root()
        if not target or target.suffix.lower() != ".tex":
            return
        pdf_path = target.with_suffix(".pdf")
        if not pdf_path.exists() or not shutil.which("synctex"):
            self.statusBar().showMessage("Compile with SyncTeX first", 2500)
            return
        if line is None:
            line = self.editor.textCursor().blockNumber() + 1
        res = subprocess.run(
            ["synctex", "view", "-i", f"{line}:{col}:{self.current_file.resolve()}", "-o", str(pdf_path)],
            capture_output=True,
            text=True,
        )
        m = re.search(r"Page:(\d+)", res.stdout)
        if m and self.pdf_layout.count() > 1:
            page_idx = max(1, min(int(m.group(1)), self.pdf_layout.count() - 1))
            w = self.pdf_layout.itemAt(page_idx).widget()
            if w:
                y_offset = 0
                m_y = re.search(r"y:([\d.]+)", res.stdout)
                if m_y and isinstance(w, _PdfPageLabel) and w.orig_h > 0:
                    page_h_pt = w.orig_h * 72.0 / self._pdf_dpi
                    y_ratio = max(0.0, min(1.0, float(m_y.group(1)) / page_h_pt))
                    y_offset = int(y_ratio * w.height())
                vbar = self.pdf_preview.verticalScrollBar()
                target_y = w.y() + y_offset - self.pdf_preview.viewport().height() // 3
                vbar.setValue(max(vbar.minimum(), min(vbar.maximum(), target_y)))
                self.statusBar().showMessage(f"SyncTeX -> Page {page_idx}", 2000)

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

    def _on_pdf_double_clicked(self, page_num: int, xr: float, yr: float) -> None:
        target = self._resolve_tex_root()
        pdf_path = getattr(self, "_current_pdf_path", None) or (target.with_suffix(".pdf") if target else None)
        if pdf_path is None or not pdf_path.exists():
            return
        if shutil.which("synctex"):
            item = self.pdf_layout.itemAt(page_num)
            lbl = item.widget() if item else None
            if isinstance(lbl, _PdfPageLabel):
                x_pt = xr * lbl.orig_w * 72.0 / self._pdf_dpi
                y_pt = yr * lbl.orig_h * 72.0 / self._pdf_dpi
                res = subprocess.run(
                    ["synctex", "edit", "-o", f"{page_num}:{x_pt:.1f}:{y_pt:.1f}:{pdf_path}"],
                    capture_output=True,
                    text=True,
                )
                m_input = re.search(r"Input:(.+)", res.stdout)
                m_line = re.search(r"Line:(\d+)", res.stdout)
                if m_line:
                    line_num = max(1, int(m_line.group(1)))
                    input_path = Path(m_input.group(1).strip()) if m_input else target
                    self._ensure_source_pane_for_visual_jump(input_path, line_num=line_num)
                    self.statusBar().showMessage(f"SyncTeX -> Line {line_num}", 2000)
                    return
        fallback_tex = pdf_path.with_suffix(".tex")
        if fallback_tex.exists():
            self._ensure_source_pane_for_visual_jump(fallback_tex)
            self.statusBar().showMessage(f"Opened {fallback_tex.name}", 2000)
        else:
            self.statusBar().showMessage("SyncTeX: no matching source line", 2000)

    def tex_selection_to_table(self) -> None:
        c = self.editor.textCursor()
        raw = c.selectedText().replace("\u2029", "\n").strip()
        if not raw:
            self.statusBar().showMessage("Select table rows first", 2000)
            return
        rows = []
        for line in raw.splitlines():
            parts = [p.strip() for p in (line.split(",") if "," in line else line.split())]
            if parts:
                rows.append(parts)
        if not rows:
            return
        cols = max(len(r) for r in rows)
        col_spec = "c" * cols
        body = "\n".join("        " + " & ".join(r) + r" \\" for r in rows)
        latex = (
            "\\begin{table}[htbp]\n    \\centering\n"
            f"    \\begin{{tabular}}{{{col_spec}}}\n        \\hline\n"
            f"{body}\n        \\hline\n    \\end{{tabular}}\n"
            "    \\caption{}\n    \\label{tab:}\n\\end{table}\n"
        )
        c.insertText(latex)

    def tex_spellcheck(self) -> None:
        checker = shutil.which("hunspell") or shutil.which("aspell")
        if not checker:
            self.statusBar().showMessage("Install hunspell or aspell for spellcheck", 3000)
            return
        text = re.sub(r"%[^\n]*", "", self.editor.toPlainText())
        text = re.sub(r"\$[^$]*\$", " ", text)
        text = re.sub(r"\\[a-zA-Z@]+\*?(\[[^\]]*\])?(\{[^}]*\})?", " ", text)
        args = [checker, "-l"] if "hunspell" in checker else [checker, "list"]
        res = subprocess.run(args, input=text, capture_output=True, text=True)
        words = sorted(set(w for w in res.stdout.splitlines() if w.strip()))
        if not words:
            self.statusBar().showMessage("Spellcheck: no typos found", 3000)
        else:
            self.statusBar().showMessage("Misspelled: " + ", ".join(words[:15]) + (" ..." if len(words) > 15 else ""), 6000)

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

    def _save_compile_snapshot(self) -> None:
        if not self.current_file or not self.current_file.parent.exists():
            return
        import time as _time
        hist_dir = self.current_file.parent / ".agemacs_history"
        if hist_dir.is_file():
            hist_dir = self.current_file.parent / ".agemacs_snapshots"
        hist_dir.mkdir(exist_ok=True)
        stamp = _time.strftime("%Y%m%d_%H%M%S")
        snap = hist_dir / f"{self.current_file.name}.{stamp}.bak"
        snap.write_text(self.editor.toPlainText(), encoding="utf-8")
        snaps = sorted(hist_dir.glob(f"{self.current_file.name}.*.bak"))
        for old in snaps[:-20]:
            old.unlink(missing_ok=True)

    def tex_check_refs_cites(self) -> None:
        text = self.editor.toPlainText()
        labels = set(re.findall(r"\\label\{([^}]+)\}", text))
        refs = set(re.findall(r"\\ref\{([^}]+)\}", text))
        missing_refs = sorted(refs - labels)

        bib_keys: set[str] = set()
        if self.current_file:
            for bib in self.current_file.parent.glob("*.bib"):
                bib_keys.update(re.findall(r"@\w+\{([^,\s]+)", bib.read_text(encoding="utf-8", errors="ignore")))
        cites = {k.strip() for grp in re.findall(r"\\cite\{([^}]+)\}", text) for k in grp.split(",")}
        missing_cites = sorted(cites - bib_keys) if bib_keys else []

        if not missing_refs and not missing_cites:
            self.statusBar().showMessage("All \\ref and \\cite keys are valid!", 3500)
        else:
            msg = []
            if missing_refs:
                msg.append("Missing \\ref: " + ", ".join(missing_refs))
            if missing_cites:
                msg.append("Missing \\cite: " + ", ".join(missing_cites))
            self.statusBar().showMessage(" | ".join(msg), 6000)

    def tex_preview_equation(self) -> None:
        c = self.editor.textCursor()
        snippet = c.selectedText().replace("\u2029", "\n").strip() or c.block().text().strip()
        if not snippet:
            return
        fig_m = re.search(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", snippet)
        if fig_m:
            self.tex_preview_figures(only_path=fig_m.group(1).strip())
            return
        if "\n" not in snippet and not snippet.startswith("$") and "\\" in snippet and "\\begin{" not in snippet:
            snippet = f"${snippet}$"
        full_text = self.editor.toPlainText()
        doc_idx = full_text.find("\\begin{document}")
        if doc_idx != -1:
            preamble = full_text[:doc_idx]
            if "\\usepackage" in preamble and "preview" not in preamble:
                preamble += "\n\\usepackage[active,tightpage]{preview}\n"
        else:
            preamble = (
                "\\documentclass[12pt]{article}\n"
                "\\usepackage{amsmath,amssymb,xcolor,colortbl}\n"
                "\\usepackage[version=4]{mhchem}\n"
                "\\usepackage[active,tightpage]{preview}\n"
            )
        env = os.environ.copy()
        if self.current_file:
            env["TEXINPUTS"] = f"{self.current_file.parent}{os.pathsep}{env.get('TEXINPUTS', '')}"
        with tempfile.TemporaryDirectory() as tmpdir:
            tex_p = Path(tmpdir) / "eq.tex"
            tex_p.write_text(
                f"{preamble}\n\\begin{{document}}\n\\begin{{preview}}\n{snippet}\n\\end{{preview}}\n\\end{{document}}\n",
                encoding="utf-8",
            )
            res = subprocess.run(["pdflatex", "-interaction=nonstopmode", "eq.tex"], cwd=tmpdir, env=env, capture_output=True)
            if not (Path(tmpdir) / "eq.pdf").exists() and doc_idx != -1:
                # Fallback without user preamble if it failed
                tex_p.write_text(
                    "\\documentclass[12pt]{article}\n\\usepackage{amsmath,amssymb,xcolor,colortbl}\n"
                    "\\usepackage[version=4]{mhchem}\n\\usepackage[active,tightpage]{preview}\n"
                    f"\\begin{{document}}\n\\begin{{preview}}\n{snippet}\n\\end{{preview}}\n\\end{{document}}\n",
                    encoding="utf-8",
                )
                subprocess.run(["pdflatex", "-interaction=nonstopmode", "eq.tex"], cwd=tmpdir, env=env, capture_output=True)
            if not (Path(tmpdir) / "eq.pdf").exists() or not shutil.which("pdftoppm"):
                self.statusBar().showMessage("Could not render equation snippet", 3000)
                return
            subprocess.run(["pdftoppm", "-png", "-r", "220", "eq.pdf", "eq"], cwd=tmpdir, check=False)
            imgs = sorted(Path(tmpdir).glob("eq*.png"))
            if imgs:
                dlg = QDialog(self)
                dlg.setWindowTitle("Equation Preview")
                lay = QVBoxLayout(dlg)
                lbl = QLabel()
                lbl.setPixmap(QPixmap(str(imgs[0])))
                lay.addWidget(lbl)
                dlg.exec()

    def tex_view_all_equations(self) -> None:
        text = self.editor.toPlainText()
        pattern = re.compile(
            r"(\\begin\{(?:equation|align)\*?\}.*?\\end\{(?:equation|align)\*?\}|\$\$[^$]+\$\$|\$[^$\n]+\$)",
            re.DOTALL,
        )
        matches: list[tuple[int, str]] = []
        for m in pattern.finditer(text):
            line_num = text[: m.start()].count("\n") + 1
            matches.append((line_num, m.group(1).strip()))
        if not matches:
            self.statusBar().showMessage("No equations found in document", 2500)
            return

        body = "\n".join(f"\\begin{{preview}}\n{eq}\n\\end{{preview}}" for _, eq in matches)
        preamble_lines = [
            ln for ln in text.splitlines()
            if ln.strip().startswith(("\\usepackage", "\\newcommand", "\\renewcommand", "\\DeclareMathOperator"))
            and "geometry" not in ln and "hyperref" not in ln
        ]
        extra_pre = "\n".join(preamble_lines)
        with tempfile.TemporaryDirectory() as tmpdir:
            tex_p = Path(tmpdir) / "all_eq.tex"
            tex_p.write_text(
                "\\documentclass[12pt]{article}\n"
                "\\usepackage{amsmath,amssymb}\n\\usepackage[version=4]{mhchem}\n"
                "\\usepackage[active,tightpage]{preview}\n"
                f"{extra_pre}\n"
                f"\\begin{{document}}\n{body}\n\\end{{document}}\n",
                encoding="utf-8",
            )
            cmd = ["pdflatex", "-interaction=nonstopmode", "all_eq.tex"]
            res = subprocess.run(cmd, cwd=tmpdir, capture_output=True)
            if not (Path(tmpdir) / "all_eq.pdf").exists() and extra_pre:
                tex_p.write_text(
                    "\\documentclass[12pt]{article}\n"
                    "\\usepackage{amsmath,amssymb}\n\\usepackage[version=4]{mhchem}\n"
                    "\\usepackage[active,tightpage]{preview}\n"
                    f"\\begin{{document}}\n{body}\n\\end{{document}}\n",
                    encoding="utf-8",
                )
                subprocess.run(cmd, cwd=tmpdir, capture_output=True)
            if not (Path(tmpdir) / "all_eq.pdf").exists() or not shutil.which("pdftoppm"):
                self.statusBar().showMessage("Could not render equations", 3000)
                return
            subprocess.run(["pdftoppm", "-png", "-r", "180", "all_eq.pdf", "eq"], cwd=tmpdir, check=False)
            imgs = sorted(Path(tmpdir).glob("eq*.png"))
            if not imgs:
                return
            dlg = QDialog(self)
            dlg.setWindowTitle(f"All Equations ({len(imgs)})")
            dlg.resize(650, 500)
            scroll = QScrollArea(dlg)
            scroll.setWidgetResizable(True)
            container = QWidget()
            lay = QVBoxLayout(container)
            for (line_num, _), img_p in zip(matches, imgs):
                btn = QPushButton(f"Line {line_num} (click to jump)")
                btn.setFlat(True)
                btn.clicked.connect(lambda _c=False, ln=line_num, d=dlg: (self.editor.goto_line(ln), d.accept()))
                lbl = QLabel()
                lbl.setPixmap(QPixmap(str(img_p)))
                lay.addWidget(btn)
                lay.addWidget(lbl)
            scroll.setWidget(container)
            outer = QVBoxLayout(dlg)
            outer.addWidget(scroll)
            dlg.exec()

    def tex_preview_figures(self, only_path: str | None = None) -> None:
        text = self.editor.toPlainText()
        base_dir = self.current_file.parent if self.current_file else Path.cwd()
        matches: list[tuple[int, str]] = []
        if only_path:
            matches = [(self.editor.textCursor().blockNumber() + 1, only_path)]
        else:
            for m in re.finditer(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", text):
                line_num = text[: m.start()].count("\n") + 1
                matches.append((line_num, m.group(1).strip()))
        if not matches:
            self.statusBar().showMessage("No \\includegraphics found", 2500)
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Figures ({len(matches)})")
        dlg.resize(650, 520)
        scroll = QScrollArea(dlg)
        scroll.setWidgetResizable(True)
        container = QWidget()
        lay = QVBoxLayout(container)

        search_dirs = [base_dir]
        clean_text = re.sub(r"%[^\n]*", "", text)
        gp = re.search(r"\\graphicspath\s*\{((?:[^{}]|\{[^}]*\})*)\}", clean_text, re.DOTALL)
        if gp:
            for d in re.findall(r"\{([^}]+)\}", gp.group(1)):
                d_exp = os.path.expanduser(d.strip())
                p_dir = Path(d_exp) if os.path.isabs(d_exp) else (base_dir / d_exp).resolve()
                if p_dir not in search_dirs:
                    search_dirs.append(p_dir)

        with tempfile.TemporaryDirectory() as tmpdir:
            for idx, (line_num, raw_path) in enumerate(matches):
                img_path = base_dir / raw_path
                if not img_path.exists():
                    found = None
                    for sdir in search_dirs:
                        for cand in (raw_path, *(raw_path + ext for ext in (".png", ".jpg", ".jpeg", ".pdf"))):
                            p = sdir / cand
                            if p.exists():
                                found = p
                                break
                        if found:
                            break
                    if not found:
                        stem = Path(raw_path).name
                        for root in (base_dir, base_dir.parent):
                            for cand_p in root.rglob(f"{stem}*"):
                                if cand_p.is_file() and cand_p.suffix.lower() in (".png", ".jpg", ".jpeg", ".pdf", ""):
                                    found = cand_p
                                    break
                            if found:
                                break
                    if found:
                        img_path = found
                btn = QPushButton(f"Line {line_num}: {raw_path} (click to jump)")
                btn.setFlat(True)
                btn.clicked.connect(lambda _c=False, ln=line_num, d=dlg: (self.editor.goto_line(ln), d.accept()))
                lay.addWidget(btn)
                lbl = QLabel()
                if not img_path.exists():
                    lbl.setText(f"  [Missing file: {img_path}]")
                elif img_path.suffix.lower() == ".pdf" and shutil.which("pdftoppm"):
                    out_p = Path(tmpdir) / f"fig_{idx}"
                    subprocess.run(["pdftoppm", "-png", "-singlefile", "-r", "120", str(img_path), str(out_p)], check=False)
                    png_p = out_p.with_suffix(".png")
                    if png_p.exists():
                        lbl.setPixmap(QPixmap(str(png_p)).scaledToWidth(560, Qt.TransformationMode.SmoothTransformation))
                else:
                    pm = QPixmap(str(img_path))
                    if not pm.isNull():
                        lbl.setPixmap(pm.scaledToWidth(min(560, pm.width()), Qt.TransformationMode.SmoothTransformation))
                    else:
                        lbl.setText(f"  [Cannot preview: {img_path.name}]")
                lay.addWidget(lbl)

        scroll.setWidget(container)
        outer = QVBoxLayout(dlg)
        outer.addWidget(scroll)
        dlg.exec()

    def tex_word_count(self) -> None:
        text = re.sub(r"%[^\n]*", "", self.editor.toPlainText())
        text = re.sub(r"\\[a-zA-Z@]+\*?(\[[^\]]*\])?(\{[^}]*\})?", " ", text)
        words = re.findall(r"\b\w+\b", text)
        self.statusBar().showMessage(f"TeX Word Count: {len(words)} words", 4000)

    def tex_clean_aux(self) -> None:
        if not self.current_file or not self.current_file.parent.exists():
            return
        exts = (".aux", ".log", ".out", ".toc", ".bbl", ".blg", ".fls", ".fdb_latexmk")
        removed = 0
        for ext in exts:
            p = self.current_file.with_suffix(ext)
            if p.exists():
                p.unlink()
                removed += 1
        self.statusBar().showMessage(f"Cleaned {removed} aux file(s)", 2500)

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
            res = subprocess.run(["vale", "--output=JSON", str(self.current_file)], capture_output=True, text=True)
            try:
                data = json.loads(res.stdout or "{}")
                for alerts in data.values():
                    for a in alerts:
                        items.append((int(a.get("Line", 1)), f"[vale] {a.get('Message', '')}"))
            except json.JSONDecodeError:
                pass
        elif shutil.which("proselint") and self.current_file and self.current_file.exists():
            res = subprocess.run(["proselint", str(self.current_file)], capture_output=True, text=True)
            for line in res.stdout.splitlines():
                m = re.match(r".*?:(\d+):\d+:\s*(.+)", line)
                if m:
                    items.append((int(m.group(1)), f"[proselint] {m.group(2)}"))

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

    def open_terminal_pane(self) -> None:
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
        path, _ = QFileDialog.getSaveFileName(self, "Save File As")
        if not path:
            return False
        self.current_file = Path(path)
        if hasattr(self.editor, "highlighter"):
            self.editor.highlighter.set_extension(self.current_file.suffix)
        return self.save_file()

    def collab_connect_dialog(self) -> None:
        host_port, ok1 = QInputDialog.getText(self, "Collab Host", "Server (host:port):", text="127.0.0.1:8765")
        if not ok1 or not host_port.strip():
            return
        host, _, port_s = host_port.strip().partition(":")
        port = int(port_s) if port_s.isdigit() else 8765
        room, ok2 = QInputDialog.getText(self, "Collab Room", "Room name:", text=self.current_file.name if self.current_file else "paper")
        if not ok2 or not room.strip():
            return
        user, ok3 = QInputDialog.getText(self, "Collab Name", "Your name:", text=os.environ.get("USER", "author"))
        if not ok3 or not user.strip():
            return
        self.collab.connect_to_room(host, port, room.strip(), user.strip(), self.editor.toPlainText())

    def _on_local_contents_change(self, pos: int, removed: int, added: int) -> None:
        if self._applying_remote:
            return
        if self.collab.socket.state() != self.collab.socket.SocketState.ConnectedState:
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
        if data.get("mode") in ("standard", "emacs", "vim"):
            self.editor.set_mode(data["mode"])
        if data.get("theme"):
            self.set_theme(data["theme"])
        if data.get("font_family") and data.get("font_size"):
            font = QFont(data["font_family"], int(data["font_size"]))
            for pane in self.panes:
                pane.set_editor_font(font)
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

    def closeEvent(self, event) -> None:
        if self._confirm_discard():
            try:
                p = self._prefs_path()
                data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            except (OSError, json.JSONDecodeError):
                data = {}
            data["mode"] = self.editor.mode
            data["theme"] = self._theme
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
