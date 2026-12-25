"""Tests for single-instance IPC reuse and --new-window flag in agemacs."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from PyQt6.QtNetwork import QLocalServer
from PyQt6.QtWidgets import QApplication

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import editor
from companion_bridge import ipc_server_name


class TestAgemacsSingleInstance(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_parse_args_new_window_flag(self) -> None:
        args = editor.parse_args(["--new-window", "notes.tex"])
        self.assertTrue(args.new_window)
        self.assertEqual(args.files, ["notes.tex"])
        args2 = editor.parse_args(["notes.tex"])
        self.assertFalse(args2.new_window)

    def test_try_reuse_running_instance_roundtrip(self) -> None:
        name = ipc_server_name("agemacs_companion_ipc")
        QLocalServer.removeServer(name)
        srv = QLocalServer()
        self.assertTrue(srv.listen(name))
        received: list[dict] = []

        def _on_conn() -> None:
            while srv.hasPendingConnections():
                s = srv.nextPendingConnection()
                s.waitForReadyRead(500)
                raw = bytes(s.readAll()).decode("utf-8", errors="ignore").strip()
                if raw:
                    received.append(json.loads(raw))
                s.disconnectFromServer()
                s.deleteLater()

        srv.newConnection.connect(_on_conn)
        try:
            args = editor.parse_args([])
            self.assertTrue(editor._try_reuse_running_instance(args))
            self.app.processEvents()
            self.assertTrue(any(m.get("action") == "focus" for m in received))
        finally:
            srv.close()
            QLocalServer.removeServer(name)


if __name__ == "__main__":
    unittest.main()
