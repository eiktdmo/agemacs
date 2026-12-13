"""Fuzzy Command Palette dialog for AgyEditor (agemacs)."""

from __future__ import annotations

import re
from typing import Callable

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import (
    QDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)


def fuzzy_match(query: str, text: str) -> tuple[bool, int]:
    """Return (matched, score) where higher score means a better match."""
    q = query.strip().lower()
    if not q:
        return True, 0
    t = text.lower()
    if q in t:
        idx = t.index(q)
        return True, 1000 - idx * 2 - len(t)
    qi = 0
    score = 0
    last_idx = -1
    for ti, ch in enumerate(t):
        if ch == q[qi]:
            score += 10 if last_idx == ti - 1 else 1
            last_idx = ti
            qi += 1
            if qi == len(q):
                return True, score - len(t)
    return False, -1


def extract_document_symbols(text: str, suffix: str = "") -> list[tuple[int, str, str]]:
    """Extract outline symbols as (line_num, label, category) for LaTeX, Markdown, or Python."""
    ext = suffix.lower()
    symbols: list[tuple[int, str, str]] = []
    lines = text.splitlines()
    is_tex = ext == ".tex" or (not ext and ("\\section" in text or "\\begin{frame}" in text))
    is_md = ext in (".md", ".markdown")
    is_typ = ext == ".typ"
    is_py = ext == ".py"

    for idx, line in enumerate(lines, start=1):
        if is_tex or not ext:
            m_sec = re.search(r"\\(section|subsection|subsubsection)\*?\{([^}]*)\}", line)
            if m_sec:
                symbols.append((idx, m_sec.group(2).strip(), m_sec.group(1)))
                continue
            m_frm = re.search(r"\\begin\{frame\}(?:\[[^\]]*\])?\{([^}]*)\}", line)
            if m_frm:
                symbols.append((idx, m_frm.group(1).strip(), "frame"))
                continue
            m_ft = re.search(r"\\frametitle\{([^}]*)\}", line)
            if m_ft:
                symbols.append((idx, m_ft.group(1).strip(), "frame"))
                continue
        if is_typ:
            m_typ = re.match(r"^\s*(=+)\s+(.+?)\s*$", line)
            if m_typ:
                symbols.append((idx, m_typ.group(2).strip(), f"H{len(m_typ.group(1))}"))
                continue
        if is_md or not ext:
            m_md = re.match(r"^(#{1,6})\s+(.+?)\s*#*$", line)
            if m_md:
                symbols.append((idx, m_md.group(2).strip(), f"H{len(m_md.group(1))}"))
                continue
        if is_py or not ext:
            m_py = re.match(r"^(\s*)(?:async\s+)?(def|class)\s+([A-Za-z_]\w*)", line)
            if m_py:
                indent = "  " if m_py.group(1) else ""
                symbols.append((idx, f"{indent}{m_py.group(3)}", m_py.group(2)))
                continue
    return symbols


class CommandPaletteDialog(QDialog):
    """Quick fuzzy-search command palette bound to Alt+X / Ctrl+Alt+P."""

    def __init__(
        self,
        commands: list[tuple[str, str, str, Callable[[], None]]],
        parent=None,
        *,
        title: str = "Command Palette",
        placeholder: str = "Type a command (e.g., compile, pdf, fold, chem)...",
        theme: dict | None = None,
        ui_scale: float = 1.0,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.FramelessWindowHint)
        self._commands = commands

        if theme is None and parent is not None and hasattr(parent, "_theme"):
            from codeeditor import THEMES
            theme = THEMES.get(parent._theme)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.search = QLineEdit(self)
        self.search.setPlaceholderText(placeholder)
        self.search.textChanged.connect(self._refresh)
        self.search.installEventFilter(self)
        layout.addWidget(self.search)

        self.list_widget = QListWidget(self)
        self.list_widget.itemActivated.connect(self._execute_item)
        layout.addWidget(self.list_widget)

        if theme is not None:
            dlg_bg = theme["gutter_bg"]
            inp_bg = theme["bg"]
            fg = theme["fg"]
            border = theme["gutter_fg"]
            sel_bg = theme["sel_bg"]
            sel_fg = fg
        else:
            dlg_bg, inp_bg, fg, border, sel_bg, sel_fg = (
                "#161b22", "#0d1117", "#e6edf3", "#30363d", "#1f6feb", "#ffffff",
            )

        scale = max(0.8, min(2.0, float(ui_scale)))
        inp_px = max(12, int(round(13 * scale)))
        list_px = max(11, int(round(12 * scale)))
        self.setStyleSheet(
            f"QDialog {{ background: {dlg_bg}; border: 1px solid {border}; border-radius: 6px; }}"
            f"QLineEdit {{ background: {inp_bg}; color: {fg}; border: 1px solid {border};"
            f" padding: 6px 8px; border-radius: 4px; font-size: {inp_px}px; }}"
            f"QListWidget {{ background: {inp_bg}; color: {fg}; border: 1px solid {border};"
            f" border-radius: 4px; font-size: {list_px}px; }}"
            "QListWidget::item { padding: 5px 8px; }"
            f"QListWidget::item:selected {{ background: {sel_bg}; color: {sel_fg}; }}"
        )
        from theme_manager import fit_dialog_to_screen
        fit_dialog_to_screen(self, 520, 360, ui_scale=scale)

        self._refresh("")
        self.search.setFocus()

    def _refresh(self, query: str) -> None:
        self.list_widget.clear()
        scored: list[tuple[int, str, str, str, Callable[[], None]]] = []
        for label, shortcut, category, cb in self._commands:
            haystack = f"{category}: {label} {shortcut}"
            ok, score = fuzzy_match(query, haystack)
            if ok:
                scored.append((score, label, shortcut, category, cb))
        scored.sort(key=lambda x: (-x[0], x[3], x[1]))
        for _score, label, shortcut, category, cb in scored[:80]:
            sc_txt = f"   [{shortcut}]" if shortcut else ""
            item = QListWidgetItem(f"{category}: {label}{sc_txt}")
            item.setData(Qt.ItemDataRole.UserRole, cb)
            self.list_widget.addItem(item)
        if self.list_widget.count() > 0:
            self.list_widget.setCurrentRow(0)

    def _execute_item(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        cb = item.data(Qt.ItemDataRole.UserRole)
        self.accept()
        if callable(cb):
            cb()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.search and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Down:
                row = self.list_widget.currentRow()
                if row < self.list_widget.count() - 1:
                    self.list_widget.setCurrentRow(row + 1)
                return True
            if key == Qt.Key.Key_Up:
                row = self.list_widget.currentRow()
                if row > 0:
                    self.list_widget.setCurrentRow(row - 1)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._execute_item(self.list_widget.currentItem())
                return True
            if key == Qt.Key.Key_Escape:
                self.reject()
                return True
        return super().eventFilter(obj, event)
