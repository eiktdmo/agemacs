"""Overleaf-style Project Chat panel for AgyEditor collaboration."""
from __future__ import annotations

import datetime
import html

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)


def format_chat_entry_html(msg: dict) -> str:
    """Format a single chat message dict ({user, text, ts}) as safe HTML."""
    user = html.escape(str(msg.get("user") or "User"))
    text = html.escape(str(msg.get("text") or "")).replace("\n", "<br>")
    ts_ms = msg.get("ts")
    t_str = ""
    if isinstance(ts_ms, (int, float)) and ts_ms > 0:
        try:
            dt = datetime.datetime.fromtimestamp(ts_ms / 1000.0)
            t_str = dt.strftime("%H:%M")
        except (OSError, ValueError, OverflowError):
            t_str = ""
    prefix = f"<span style='opacity:0.65;font-size:11px;'>[{t_str}]</span> " if t_str else ""
    return f"<div style='margin:3px 0;'>{prefix}<b>{user}:</b> {text}</div>"


class ChatPanel(QWidget):
    """Collapsible Overleaf-style project chat panel."""

    message_submitted = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._messages: list[dict] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        self.status_label = QLabel("Join a live shared session to chat with collaborators.")
        self.status_label.setWordWrap(True)
        lay.addWidget(self.status_label)

        self.history = QTextBrowser(self)
        self.history.setOpenExternalLinks(True)
        lay.addWidget(self.history, 1)

        row = QHBoxLayout()
        row.setSpacing(4)
        self.input_edit = QLineEdit(self)
        self.input_edit.setPlaceholderText("Message collaborators...")
        self.input_edit.returnPressed.connect(self._submit)
        self.btn_send = QPushButton("Send", self)
        self.btn_send.clicked.connect(self._submit)
        row.addWidget(self.input_edit, 1)
        row.addWidget(self.btn_send)
        lay.addLayout(row)
        self.set_connected(False)

    def set_connected(self, connected: bool, project_name: str = "") -> None:
        self.input_edit.setEnabled(connected)
        self.btn_send.setEnabled(connected)
        if connected:
            label = f"Connected to '{project_name}' chat" if project_name else "Connected to project chat"
            self.status_label.setText(label)
            self.input_edit.setPlaceholderText("Type a message and press Enter...")
        else:
            self.status_label.setText("Offline — join the shared session to send messages.")
            self.input_edit.setPlaceholderText("Join session to chat...")

    def set_history(self, messages: list[dict]) -> None:
        self._messages = [m for m in messages if isinstance(m, dict)]
        self._render()

    def append_message(self, msg: dict) -> None:
        if not isinstance(msg, dict) or not str(msg.get("text", "")).strip():
            return
        self._messages.append(msg)
        if len(self._messages) > 200:
            self._messages = self._messages[-200:]
        self._render()

    def _render(self) -> None:
        body = "".join(format_chat_entry_html(m) for m in self._messages)
        if not body:
            body = "<div style='opacity:0.6;'>No messages yet.</div>"
        self.history.setHtml(body)
        sb = self.history.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _submit(self) -> None:
        txt = self.input_edit.text().strip()
        if not txt:
            return
        self.input_edit.clear()
        self.message_submitted.emit(txt)
