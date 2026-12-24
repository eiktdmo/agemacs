"""Lightweight Python extensibility (init.py) and Emacs Occur dialog for AgyEditor."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)


def default_init_path() -> Path:
    """Return user init.py path (~/.config/agemacs/init.py or %APPDATA%/agemacs/init.py)."""
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or (Path.home() / ".config"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "agemacs" / "init.py"


class AgemacsAPI:
    """Public scripting API exposed as `agemacs` inside user init.py."""

    def __init__(self, window: Any) -> None:
        self._win = window
        self.commands: list[tuple[str, str, str, Callable[[], Any]]] = []
        self.hooks: dict[str, list[Callable[..., Any]]] = {"open": [], "save": []}
        self._shortcuts: list[QShortcut] = []

    def register_command(
        self,
        name: str,
        callback: Callable[[], Any],
        shortcut: str = "",
        category: str = "User",
    ) -> None:
        clean_name = str(name).strip()
        if not clean_name or not callable(callback):
            return
        self.commands.append((clean_name, str(shortcut), str(category), callback))
        if shortcut:
            self.bind_key(shortcut, callback)

    def bind_key(self, shortcut: str, callback: Callable[[], Any]) -> None:
        if not shortcut or not callable(callback):
            return
        sc = QShortcut(QKeySequence(shortcut), self._win)
        sc.activated.connect(callback)
        self._shortcuts.append(sc)

    def on_open(self, callback: Callable[[Path], Any]) -> None:
        if callable(callback):
            self.hooks["open"].append(callback)

    def on_save(self, callback: Callable[[Path], Any]) -> None:
        if callable(callback):
            self.hooks["save"].append(callback)

    def current_editor(self) -> Any:
        return getattr(self._win, "editor", None)

    def current_file(self) -> Path | None:
        return getattr(self._win, "current_file", None)

    def status(self, msg: str, ms: int = 3000) -> None:
        sb = getattr(self._win, "statusBar", None)
        if callable(sb):
            sb().showMessage(str(msg), int(ms))

    def run_hook(self, event: str, *args: Any) -> None:
        for cb in list(self.hooks.get(event, ())):
            try:
                cb(*args)
            except Exception:
                pass


def load_user_init(window: Any, init_path: Path | None = None) -> tuple[bool, str]:
    """Load user init.py if present. Returns (loaded, status_message)."""
    path = Path(init_path) if init_path is not None else default_init_path()
    api = getattr(window, "_user_api", None)
    if api is None:
        api = AgemacsAPI(window)
        window._user_api = api
    else:
        api.commands.clear()
        api.hooks["open"].clear()
        api.hooks["save"].clear()
        for sc in api._shortcuts:
            sc.setEnabled(False)
            sc.deleteLater()
        api._shortcuts.clear()
    if not path.is_file():
        return False, f"No init.py at {path}"
    try:
        code = path.read_text(encoding="utf-8", errors="replace")
        ns: dict[str, Any] = {
            "agemacs": api,
            "__file__": str(path),
            "__name__": "agemacs_init",
        }
        exec(compile(code, str(path), "exec"), ns)
        return True, f"Loaded {path.name} ({len(api.commands)} command(s))"
    except Exception as exc:
        return False, f"init.py error: {exc}"


class OccurDialog(QDialog):
    """Non-modal Emacs-style `occur` (M-s o) dialog for matching lines in the active buffer."""

    def __init__(self, editor: Any, parent: Any = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Occur — Lines Matching Pattern (M-s o)")
        self.resize(620, 380)
        self._editor = editor

        lay = QVBoxLayout(self)
        self.query_edit = QLineEdit(self)
        self.query_edit.setPlaceholderText("Filter lines (substring, case-insensitive)...")
        self.query_edit.textChanged.connect(self._refresh)
        lay.addWidget(self.query_edit)

        self.results = QListWidget(self)
        self.results.itemActivated.connect(self._jump_to_item)
        self.results.itemClicked.connect(self._jump_to_item)
        lay.addWidget(self.results, 1)

        self.status_lbl = QLabel("", self)
        lay.addWidget(self.status_lbl)

        self.query_edit.returnPressed.connect(self._jump_first)
        self._refresh("")

    def _refresh(self, pattern: str) -> None:
        self.results.clear()
        q = (pattern or "").strip().lower()
        lines = self._editor.toPlainText().splitlines() if self._editor else []
        count = 0
        for idx, line in enumerate(lines, start=1):
            if not q or q in line.lower():
                item = QListWidgetItem(f"{idx:5d}: {line[:160]}")
                item.setData(Qt.ItemDataRole.UserRole, idx)
                self.results.addItem(item)
                count += 1
                if count >= 2000:
                    break
        self.status_lbl.setText(f"{count} matching line(s)")

    def _jump_to_item(self, item: QListWidgetItem) -> None:
        ln = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(ln, int) and self._editor is not None:
            self._editor.goto_line(ln)
            self._editor.setFocus()

    def _jump_first(self) -> None:
        if self.results.count() > 0:
            self._jump_to_item(self.results.item(0))
