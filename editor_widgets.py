"""Extracted UI widgets for MainWindow: Minibuffer, FindBar, and EditorPane."""

from __future__ import annotations

import os
from pathlib import Path

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut, QTextDocument
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from codeeditor import CodeEditor



_CHROME_THEMES = {
    "dark": {"hdr_active": "#2e3440", "hdr": "#242933", "accent": "#5e81ac", "border": "#3b4252",
             "title_active": "#eceff4", "title": "#8892a0", "tab_sel": "#3b4252", "muted": "#9aa5b1"},
    "light": {"hdr_active": "#ffffff", "hdr": "#f6f8fa", "accent": "#0969da", "border": "#d0d7de",
              "title_active": "#1f2328", "title": "#57606a", "tab_sel": "#ddf4ff", "muted": "#24292f"},
}
CHROME = {**_CHROME_THEMES["dark"], "ui_scale": 1.0}


def set_chrome_theme(light: bool, theme: dict | None = None, ui_scale: float | None = None) -> None:
    prev_scale = float(CHROME.get("ui_scale", 1.0))
    CHROME.clear()
    if light:
        CHROME.update(_CHROME_THEMES["light"])
    elif theme is not None:
        CHROME.update({
            "hdr_active": theme["line_hl"],
            "hdr": theme["gutter_bg"],
            "accent": theme["gutter_active"],
            "border": theme["sel_bg"],
            "title_active": theme["fg"],
            "title": theme["gutter_fg"],
            "tab_sel": theme["sel_bg"],
            "muted": theme["gutter_fg"],
        })
    else:
        CHROME.update(_CHROME_THEMES["dark"])
    CHROME["ui_scale"] = max(0.8, min(2.0, float(ui_scale if ui_scale is not None else prev_scale)))


def _chrome_small_px() -> int:
    return max(10, int(round(11 * float(CHROME.get("ui_scale", 1.0)))))


def _tab_qss() -> str:
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is not None and app.style().objectName().lower() == "breeze":
        return ""
    c = CHROME
    px = _chrome_small_px()
    pad_v = max(2, int(round(2 * float(CHROME.get("ui_scale", 1.0)))))
    pad_h = max(6, int(round(8 * float(CHROME.get("ui_scale", 1.0)))))
    return (
        f"QTabBar::tab {{ padding: {pad_v}px {pad_h}px; margin: 1px 2px; border-radius: 3px; font-size: {px}px; }}"
        f"QTabBar::tab:selected {{ background: {c['tab_sel']}; color: {c['title_active']}; font-weight: bold; }}"
        f"QTabBar::tab:!selected {{ background: transparent; color: {c['muted']}; }}"
    )


def _btn_qss() -> str:
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is not None and app.style().objectName().lower() == "breeze":
        return ""
    c = CHROME
    px = _chrome_small_px()
    pad_v = max(1, int(round(1 * float(CHROME.get("ui_scale", 1.0)))))
    pad_h = max(4, int(round(5 * float(CHROME.get("ui_scale", 1.0)))))
    return (
        f"QPushButton {{ background: transparent; color: {c['muted']}; border: none; "
        f"padding: {pad_v}px {pad_h}px; font-size: {px}px; border-radius: 3px; }}"
        f"QPushButton:hover {{ background: {c['tab_sel']}; color: {c['title_active']}; }}"
    )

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

        sc_esc = QShortcut(QKeySequence("Escape"), self, self.cancel)
        sc_esc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc_cg = QShortcut(QKeySequence("Ctrl+G"), self, self.cancel)
        sc_cg.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)

        row.addWidget(self.prompt_label)
        row.addWidget(self.input)
        btn_cancel = QPushButton("✕ Close")
        btn_cancel.setMinimumWidth(68)
        btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancel.setStyleSheet("padding: 2px 8px;")
        btn_cancel.setToolTip("Close minibuffer and completions (Esc / Ctrl+G)")
        btn_cancel.clicked.connect(self.cancel)
        self.btn_cancel = btn_cancel
        row.addWidget(btn_cancel)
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
        p = self.parent()
        if p is not None:
            if hasattr(p, "editor"):
                p.editor.setFocus()
            else:
                p.setFocus()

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
        btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_next.clicked.connect(self.find_next)

        btn_prev = QPushButton("Prev")
        btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_prev.clicked.connect(self.find_prev)

        btn_close = QPushButton("✕")
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.setMinimumWidth(30)
        btn_close.setStyleSheet("padding: 2px 6px;")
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
        btn_rep.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_rep.clicked.connect(self.replace_one)
        btn_rep_all = QPushButton("Replace All")
        btn_rep_all.setCursor(Qt.CursorShape.PointingHandCursor)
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
            cursor = self.editor.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.editor.setTextCursor(cursor)
            self.editor.find(query, flags)


class EditorPane(QWidget):
    """A single split pane with a file-title header, per-pane tab bar, and stacked CodeEditors."""

    split_h_clicked = pyqtSignal()
    split_v_clicked = pyqtSignal()
    close_pane_clicked = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.header = QWidget()
        self.header.setMinimumWidth(0)
        self.header.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.header.setFixedHeight(26)
        hlay = QHBoxLayout(self.header)
        hlay.setContentsMargins(8, 0, 4, 0)
        hlay.setSpacing(4)

        self.title_label = QLabel("Untitled")
        self.title_label.setMinimumWidth(0)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title_label.setStyleSheet("font-weight: bold; font-size: 11px;")
        hlay.addWidget(self.title_label)

        self.tab_bar = QTabBar()
        self.tab_bar.setMinimumWidth(0)
        self.tab_bar.setUsesScrollButtons(True)
        self.tab_bar.setTabsClosable(True)
        self.tab_bar.setMovable(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setDrawBase(False)
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideRight)
        self.tab_bar.setStyleSheet(_tab_qss())
        self.tab_bar.hide()
        hlay.addWidget(self.tab_bar, 1)

        btn_style = _btn_qss()
        self.btn_split_h = QPushButton("⬌")
        self.btn_split_h.setToolTip("Split Side-by-Side (C-x 3)")
        self.btn_split_h.setFixedSize(24, 24)
        self.btn_split_h.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_split_h.setStyleSheet(btn_style)
        self.btn_split_h.clicked.connect(self.split_h_clicked.emit)

        self.btn_split_v = QPushButton("⬍")
        self.btn_split_v.setToolTip("Split Top/Bottom (C-x 2)")
        self.btn_split_v.setFixedSize(24, 24)
        self.btn_split_v.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_split_v.setStyleSheet(btn_style)
        self.btn_split_v.clicked.connect(self.split_v_clicked.emit)

        self.btn_close_pane = QPushButton("×")
        self.btn_close_pane.setToolTip("Close Pane (C-x 0)")
        self.btn_close_pane.setFixedSize(24, 24)
        self.btn_close_pane.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close_pane.setStyleSheet(btn_style)
        self.btn_close_pane.clicked.connect(self.close_pane_clicked.emit)

        hlay.addWidget(self.btn_split_h)
        hlay.addWidget(self.btn_split_v)
        hlay.addWidget(self.btn_close_pane)

        lay.addWidget(self.header)

        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)

        self.tab_bar.currentChanged.connect(self._on_tab_switched)
        self.tab_bar.tabMoved.connect(self._on_tab_moved)
        self.apply_chrome()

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
        c = CHROME
        px = _chrome_small_px()
        if is_active:
            self.header.setStyleSheet(f"background: {c['hdr_active']}; border-bottom: 1px solid {c['accent']};")
            self.title_label.setStyleSheet(f"color: {c['title_active']}; font-weight: bold; font-size: {px}px;")
        else:
            self.header.setStyleSheet(f"background: {c['hdr']}; border-bottom: 1px solid {c['border']};")
            self.title_label.setStyleSheet(f"color: {c['title']}; font-weight: normal; font-size: {px}px;")

    def apply_chrome(self) -> None:
        """Re-apply tab/button colours and scaled header sizes after set_chrome_theme()."""
        scale = max(0.8, min(2.0, float(CHROME.get("ui_scale", 1.0))))
        self.header.setFixedHeight(max(26, int(round(28 * scale))))
        btn_sz = max(24, int(round(24 * scale)))
        self.tab_bar.setStyleSheet(_tab_qss())
        for b in (self.btn_split_h, self.btn_split_v, self.btn_close_pane):
            b.setFixedSize(btn_sz, btn_sz)
            b.setStyleSheet(_btn_qss())
