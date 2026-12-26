"""Companion IPC bridge mixin for AgyEditor (agemacs <-> AgyMolden)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from PyQt6.QtNetwork import QLocalServer, QLocalSocket


def ipc_server_name(base: str) -> str:
    if hasattr(os, "getuid"):
        return f"{base}_{os.getuid()}"
    return base


class CompanionBridgeMixin:
    """Handles QLocalServer IPC for AgyMolden / AgyFiles / AgyDesk -> agemacs."""

    def _start_companion_ipc(self) -> None:
        """Listen for companion IPC messages (e.g. from AgyMolden) to open files in this window."""
        server_name = ipc_server_name("agemacs_companion_ipc")
        probe = QLocalSocket(self)
        probe.connectToServer(server_name)
        live = probe.waitForConnected(80)
        probe.abort()
        probe.deleteLater()
        if not live:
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
            sock.deleteLater()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                msg = {"action": "open", "files": [raw]}
            if not isinstance(msg, dict):
                continue
            action = msg.get("action")
            if action == "open":
                files = msg.get("files") or ([msg["file"]] if msg.get("file") else [])
                target_line = msg.get("line")
                cite_key = str(msg.get("cite_key") or "").strip()
                opened = []
                for idx, f in enumerate(files):
                    p = Path(f)
                    if p.is_file() or (not p.exists() and p.parent.is_dir()):
                        self.open_file(str(p), line=target_line if idx == 0 else None)
                        opened.append(p.name)
                if cite_key and hasattr(self, "editor"):
                    cur = getattr(self, "current_file", None)
                    ext = cur.suffix.lower() if cur else ".tex"
                    if ext == ".typ":
                        cite_txt = f"@{cite_key}"
                    elif ext in (".md", ".qmd", ".rmd"):
                        cite_txt = f"[@{cite_key}]"
                    else:
                        cite_txt = f"\\cite{{{cite_key}}}"
                    c = self.editor.textCursor()
                    c.beginEditBlock()
                    c.insertText(cite_txt)
                    c.endEditBlock()
                    if self.isMinimized():
                        self.showNormal()
                    self.raise_()
                    self.activateWindow()
                    self.statusBar().showMessage(
                        f"Inserted citation from AgyPDF: {cite_txt}", 3500
                    )
                elif opened:
                    if self.isMinimized():
                        self.showNormal()
                    self.raise_()
                    self.activateWindow()
                    source = str(msg.get("source") or "companion")
                    self.statusBar().showMessage(
                        f"Opened from {source}: {', '.join(opened)}", 3500
                    )
            elif action == "open_dir":
                d = str(msg.get("dir") or "").strip()
                if d and Path(d).is_dir():
                    if hasattr(self, "file_model") and hasattr(self.file_model, "setRootPath"):
                        try:
                            idx = self.file_model.setRootPath(d)
                            if hasattr(self, "file_tree") and hasattr(self.file_tree, "setRootIndex"):
                                self.file_tree.setRootIndex(idx)
                        except Exception:
                            pass
                    if hasattr(self, "file_tree") and hasattr(self.file_tree, "setVisible"):
                        try:
                            self.file_tree.setVisible(True)
                        except Exception:
                            pass
                    if self.isMinimized():
                        self.showNormal()
                    self.raise_()
                    self.activateWindow()
                    self.statusBar().showMessage(f"Folder from AgyFiles: {d}", 3500)
            elif action in ("focus", "show"):
                if self.isMinimized():
                    self.showNormal()
                self.raise_()
                self.activateWindow()
            elif action == "insert_figure":
                fig_path = str(msg.get("file") or "").strip()
                caption = str(msg.get("caption") or "").strip()
                if fig_path and Path(fig_path).is_file() and hasattr(self, "editor"):
                    self._insert_figure_snippet(Path(fig_path), caption)
                    if self.isMinimized():
                        self.showNormal()
                    self.raise_()
                    self.activateWindow()

    def _insert_figure_snippet(self, fig_path: Path, caption: str = "") -> None:
        """Insert a LaTeX figure environment for *fig_path* as a single undoable edit."""
        cur = getattr(self, "current_file", None)
        rel_str = str(fig_path)
        if cur is not None:
            try:
                rel_str = os.path.relpath(fig_path, cur.parent).replace("\\", "/")
            except ValueError:
                rel_str = str(fig_path).replace("\\", "/")
        cap_txt = caption or fig_path.stem.replace("_", " ")
        label_slug = "".join(
            ch if (ch.isalnum() or ch in "-_") else "_" for ch in fig_path.stem
        )
        snippet = (
            "\n\\begin{figure}[htbp]\n"
            "  \\centering\n"
            f"  \\includegraphics[width=0.85\\linewidth]{{{rel_str}}}\n"
            f"  \\caption{{{cap_txt}}}\n"
            f"  \\label{{fig:{label_slug}}}\n"
            "\\end{figure}\n"
        )
        c = self.editor.textCursor()
        c.beginEditBlock()
        c.insertText(snippet)
        c.endEditBlock()
        self.statusBar().showMessage(f"Inserted figure: {fig_path.name}", 3500)
