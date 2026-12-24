"""Overleaf-style inline comment threads and replies for AgyEditor (agemacs)."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

COMMENTS_FILENAME = ".agemacs_comments.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


class CommentStore:
    """Persists comment threads in ``.agemacs_comments.json`` inside a project root."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root
        self.threads: list[dict[str, Any]] = []
        if root is not None:
            self.load()

    @property
    def store_path(self) -> Path | None:
        if self.root is None:
            return None
        return self.root / COMMENTS_FILENAME

    def set_root(self, root: Path | None) -> None:
        self.root = root
        self.threads = []
        if root is not None:
            self.load()

    def load(self) -> None:
        path = self.store_path
        if not path or not path.exists():
            self.threads = []
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, list):
                self.threads = data
            elif isinstance(data, dict) and isinstance(data.get("threads"), list):
                self.threads = data["threads"]
            else:
                self.threads = []
        except (OSError, json.JSONDecodeError):
            self.threads = []

    def save(self) -> None:
        path = self.store_path
        if not path:
            return
        try:
            path.write_text(
                json.dumps({"threads": self.threads}, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    def add_thread(
        self,
        rel_file: str,
        line: int,
        author: str,
        text: str,
        quote: str = "",
        start: int | None = None,
        end: int | None = None,
    ) -> dict[str, Any]:
        thread: dict[str, Any] = {
            "id": uuid.uuid4().hex[:8],
            "file": str(rel_file).replace("\\", "/"),
            "line": max(1, int(line)),
            "quote": quote.strip()[:120],
            "resolved": False,
            "messages": [
                {
                    "author": author.strip() or "Anonymous",
                    "text": text.strip(),
                    "ts": _now_iso(),
                }
            ],
        }
        if start is not None and end is not None and end > start:
            thread["start"] = int(start)
            thread["end"] = int(end)
        self.threads.append(thread)
        self.save()
        return thread

    def add_reply(self, thread_id: str, author: str, text: str) -> bool:
        for t in self.threads:
            if t.get("id") == thread_id:
                t.setdefault("messages", []).append(
                    {
                        "author": author.strip() or "Anonymous",
                        "text": text.strip(),
                        "ts": _now_iso(),
                    }
                )
                self.save()
                return True
        return False

    def set_resolved(self, thread_id: str, resolved: bool) -> bool:
        for t in self.threads:
            if t.get("id") == thread_id:
                t["resolved"] = bool(resolved)
                self.save()
                return True
        return False

    def delete_thread(self, thread_id: str) -> bool:
        before = len(self.threads)
        self.threads = [t for t in self.threads if t.get("id") != thread_id]
        if len(self.threads) != before:
            self.save()
            return True
        return False

    def transform_positions(self, rel_file: str, ops: list[list], doc_text: str = "") -> bool:
        """Shift anchored comment (start, end, line) for *rel_file* across OT ops."""
        from collab_ot import transform_span

        norm_rel = str(rel_file).replace("\\", "/")
        changed = False
        for t in self.threads:
            if str(t.get("file", "")).replace("\\", "/") != norm_rel:
                continue
            if "start" in t and "end" in t:
                ns, ne = transform_span(int(t["start"]), int(t["end"]), ops)
                if ns != t["start"] or ne != t["end"]:
                    t["start"], t["end"] = ns, ne
                    if doc_text:
                        t["line"] = doc_text[:ns].count("\n") + 1
                    changed = True
        if changed:
            self.save()
        return changed


class CommentsPanel(QWidget):
    """Compact panel for viewing, replying to, and resolving inline comments."""

    jump_requested = pyqtSignal(str, int, int, int)
    threads_changed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = CommentStore()
        self._author_fn = lambda: "User"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.addWidget(QLabel("Comments"))
        self.filter_combo = QComboBox()
        self.filter_combo.addItems(["Open", "All", "Resolved"])
        self.filter_combo.currentIndexChanged.connect(self.refresh)
        hdr.addWidget(self.filter_combo)
        layout.addLayout(hdr)

        self.thread_list = QListWidget()
        self.thread_list.currentItemChanged.connect(self._on_select_thread)
        self.thread_list.itemClicked.connect(self._on_click_thread)
        self.thread_list.itemDoubleClicked.connect(self._on_click_thread)
        layout.addWidget(self.thread_list, 2)

        self.thread_view = QTextEdit()
        self.thread_view.setReadOnly(True)
        self.thread_view.setPlaceholderText("Select a comment thread to view replies...")
        layout.addWidget(self.thread_view, 2)

        reply_row = QHBoxLayout()
        self.reply_input = QLineEdit()
        self.reply_input.setPlaceholderText("Write a reply...")
        self.reply_input.returnPressed.connect(self._on_reply)
        reply_row.addWidget(self.reply_input, 1)
        self.reply_btn = QPushButton("Reply")
        self.reply_btn.clicked.connect(self._on_reply)
        reply_row.addWidget(self.reply_btn)
        layout.addLayout(reply_row)

        act_row = QHBoxLayout()
        self.resolve_btn = QPushButton("Resolve")
        self.resolve_btn.clicked.connect(self._on_toggle_resolve)
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.clicked.connect(self._on_delete)
        act_row.addWidget(self.resolve_btn)
        act_row.addWidget(self.delete_btn)
        layout.addLayout(act_row)

    def set_author_provider(self, fn: Any) -> None:
        self._author_fn = fn

    def set_root(self, root: Path | None) -> None:
        self.store.set_root(root)
        self.refresh()

    def _current_thread_id(self) -> str | None:
        item = self.thread_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _get_thread(self, thread_id: str | None) -> dict[str, Any] | None:
        if not thread_id:
            return None
        for t in self.store.threads:
            if t.get("id") == thread_id:
                return t
        return None

    def refresh(self) -> None:
        cur_id = self._current_thread_id()
        self.thread_list.clear()
        mode = self.filter_combo.currentText()
        for t in self.store.threads:
            resolved = bool(t.get("resolved", False))
            if mode == "Open" and resolved:
                continue
            if mode == "Resolved" and not resolved:
                continue
            msgs = t.get("messages") or []
            first = msgs[0] if msgs else {}
            author = first.get("author", "User")
            preview = first.get("text", "").replace("\n", " ")[:45]
            tag = "[Resolved] " if resolved else ""
            label = f"{tag}{t.get('file', '?')}:{t.get('line', 1)} — {author}: {preview} ({len(msgs)})"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, t.get("id"))
            self.thread_list.addItem(item)
            if t.get("id") == cur_id:
                self.thread_list.setCurrentItem(item)
        self._render_current_thread()

    def _on_select_thread(self, *_args: Any) -> None:
        self._render_current_thread()

    def _on_click_thread(self, item: QListWidgetItem) -> None:
        t = self._get_thread(item.data(Qt.ItemDataRole.UserRole))
        if t:
            self.jump_requested.emit(
                str(t.get("file", "")),
                int(t.get("line", 1)),
                int(t.get("start", -1)),
                int(t.get("end", -1)),
            )

    def _render_current_thread(self) -> None:
        t = self._get_thread(self._current_thread_id())
        if not t:
            self.thread_view.clear()
            self.resolve_btn.setText("Resolve")
            return
        self.resolve_btn.setText("Reopen" if t.get("resolved") else "Resolve")
        lines = [f"File: {t.get('file', '?')}:{t.get('line', 1)}"]
        if t.get("quote"):
            lines.append(f"> {t['quote']}")
        lines.append("-" * 32)
        for m in t.get("messages") or []:
            lines.append(f"{m.get('author', 'User')} ({m.get('ts', '')}):\n{m.get('text', '')}\n")
        self.thread_view.setPlainText("\n".join(lines))

    def _on_reply(self) -> None:
        tid = self._current_thread_id()
        text = self.reply_input.text().strip()
        if not tid or not text:
            return
        self.store.add_reply(tid, self._author_fn(), text)
        self.reply_input.clear()
        self.refresh()

    def _on_toggle_resolve(self) -> None:
        t = self._get_thread(self._current_thread_id())
        if not t:
            return
        self.store.set_resolved(t["id"], not bool(t.get("resolved")))
        self.refresh()
        self.threads_changed.emit()

    def _on_delete(self) -> None:
        tid = self._current_thread_id()
        if not tid:
            return
        self.store.delete_thread(tid)
        self.refresh()
        self.threads_changed.emit()
