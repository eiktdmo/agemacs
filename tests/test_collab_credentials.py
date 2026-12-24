"""Regression tests for shared document remembering and secure credential storage."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


class TestCollabCredentials(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._qapp = _app()

    def test_parse_invite_credentials_strips_token_cleanly(self) -> None:
        from collab_credentials import parse_invite_credentials

        clean, tok = parse_invite_credentials(
            "wss://relay.workers.dev/proj-abc/main.tex?token=sec123"
        )
        self.assertEqual(clean, "wss://relay.workers.dev/proj-abc/main.tex")
        self.assertEqual(tok, "sec123")

        clean2, tok2 = parse_invite_credentials("wss://relay.workers.dev/proj-abc/main.tex")
        self.assertEqual(clean2, "wss://relay.workers.dev/proj-abc/main.tex")
        self.assertEqual(tok2, "")

    def test_credential_store_permissions_scoping_and_delete(self) -> None:
        from collab_credentials import (
            delete_collab_token,
            load_collab_token,
            save_collab_token,
        )

        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "collab_credentials.json"
            self.assertTrue(
                save_collab_token(
                    "wss://relay.example.dev", "srv-tok", store_path=store, use_keyring=False
                )
            )
            self.assertTrue(
                save_collab_token(
                    "wss://relay.example.dev",
                    "room-tok",
                    scope="proj-1/main.tex",
                    store_path=store,
                    use_keyring=False,
                )
            )
            if os.name != "nt":
                mode = stat.S_IMODE(store.stat().st_mode)
                self.assertEqual(mode, 0o600)

            self.assertEqual(
                load_collab_token(
                    "wss://relay.example.dev",
                    scope="proj-1/main.tex",
                    store_path=store,
                    use_keyring=False,
                ),
                "room-tok",
            )
            self.assertEqual(
                load_collab_token(
                    "wss://relay.example.dev",
                    scope="other-room",
                    store_path=store,
                    use_keyring=False,
                ),
                "srv-tok",
            )

            delete_collab_token(
                "wss://relay.example.dev", scope="proj-1/main.tex", store_path=store
            )
            self.assertEqual(
                load_collab_token(
                    "wss://relay.example.dev",
                    scope="proj-1/main.tex",
                    store_path=store,
                    use_keyring=False,
                ),
                "srv-tok",
            )

    def test_collab_client_and_server_token_auth(self) -> None:
        from collab_client import CollabClient
        from collab_server import CollabServer

        cli = CollabClient()
        cli.ws = None
        cli.connect_to_room("127.0.0.1", 8765, "r1", "andres", "", token="tok-xyz")
        self.assertEqual(cli.auth_token, "tok-xyz")
        self.assertEqual(cli._last_connect_args[-1], "tok-xyz")
        sent: list[dict] = []
        cli._send_json = lambda obj: sent.append(obj)  # type: ignore[method-assign]
        cli._on_connected()
        self.assertEqual(sent[0]["token"], "tok-xyz")
        cli.disconnect_room()

        async def _check_server() -> None:
            srv = CollabServer(auth_token="secret-42")
            server = await asyncio.start_server(srv.handle_client, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            try:
                r1, w1 = await asyncio.open_connection("127.0.0.1", port)
                w1.write((json.dumps({"type": "join", "room": "r", "sender": "a", "token": "wrong"}) + "\n").encode())
                await w1.drain()
                resp = json.loads((await r1.readline()).decode())
                self.assertEqual(resp["type"], "error")
                w1.close()

                r2, w2 = await asyncio.open_connection("127.0.0.1", port)
                w2.write((json.dumps({"type": "join", "room": "r", "sender": "a", "token": "secret-42"}) + "\n").encode())
                await w2.drain()
                resp2 = json.loads((await r2.readline()).decode())
                self.assertEqual(resp2["type"], "hello")
                w2.close()
            finally:
                server.close()
                await server.wait_closed()

        asyncio.run(_check_server())

    def test_mainwindow_remembers_shared_docs_and_credentials(self) -> None:
        from collab_credentials import delete_collab_token, load_collab_token, save_collab_token
        from mainwindow import MainWindow

        orig_del = delete_collab_token

        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "creds.json"
            prefs = Path(td) / "settings.json"
            doc = Path(td) / "paper.tex"
            doc.write_text("\\documentclass{article}\n", encoding="utf-8")

            with patch("collab_credentials.default_credentials_path", return_value=store), \
                 patch("collab_credentials.save_collab_token", side_effect=lambda s, t, scope="", **kw: save_collab_token(s, t, scope=scope, store_path=store, use_keyring=False)), \
                 patch("collab_credentials.load_collab_token", side_effect=lambda s, scope="", **kw: load_collab_token(s, scope=scope, store_path=store, use_keyring=False)), \
                 patch("collab_credentials.delete_collab_token", side_effect=lambda s, scope="", **kw: orig_del(s, scope=scope, store_path=store)):
                win = MainWindow()
                win._prefs_path = lambda: prefs  # type: ignore[method-assign]
                win.open_file(str(doc))
                win.join_invite("wss://relay.example.workers.dev/paper-room?token=mysecret", user="andres")

                self.assertEqual(
                    load_collab_token("wss://relay.example.workers.dev", scope="paper-room", store_path=store, use_keyring=False),
                    "mysecret",
                )
                prefs_txt = prefs.read_text(encoding="utf-8")
                self.assertNotIn("mysecret", prefs_txt)

                info = win._shared_info_for_path(doc)
                self.assertIsNotNone(info)
                self.assertEqual(info["user"], "andres")
                self.assertEqual(info["token"], "mysecret")
                self.assertTrue(info["has_token"])

                discovered = win._discover_shared_projects()
                self.assertTrue(any(d["kind"] == "file" and d["has_token"] for d in discovered))

                for ed in win.findChildren(type(win.editor)):
                    ed.document().setModified(False)
                win.close()

    def test_restart_persistence_single_doc_and_project_plus_cred_management(self) -> None:
        from collab_credentials import delete_collab_token, load_collab_token, save_collab_token
        from mainwindow import MainWindow

        orig_del = delete_collab_token

        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "creds.json"
            prefs = Path(td) / "settings.json"
            doc = Path(td) / "paper.tex"
            doc.write_text("\\documentclass{article}\n", encoding="utf-8")

            proj_dir = Path(td) / "my_proj"
            proj_dir.mkdir()
            (proj_dir / "main.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
            (proj_dir / ".agemacs-collab.json").write_text(
                json.dumps({
                    "project": "proj-42",
                    "server": "wss://relay.example.workers.dev",
                    "user": "andres",
                    "base": {},
                }),
                encoding="utf-8",
            )

            with patch("collab_credentials.default_credentials_path", return_value=store), \
                 patch("collab_credentials.save_collab_token", side_effect=lambda s, t, scope="", **kw: save_collab_token(s, t, scope=scope, store_path=store, use_keyring=False)), \
                 patch("collab_credentials.load_collab_token", side_effect=lambda s, scope="", **kw: load_collab_token(s, scope=scope, store_path=store, use_keyring=False)), \
                 patch("collab_credentials.delete_collab_token", side_effect=lambda s, scope="", **kw: orig_del(s, scope=scope, store_path=store)):
                # Window 1: join single doc with ?token=mysecret and remember project
                win1 = MainWindow()
                win1._prefs_path = lambda: prefs  # type: ignore[method-assign]
                win1.open_file(str(doc))
                with patch.object(win1.collab, "connect_to_target"):
                    win1.join_invite("wss://relay.example.workers.dev/paper-room?token=mysecret", user="andres")
                win1._known_shared_projects = [str(proj_dir)]
                save_collab_token("wss://relay.example.workers.dev", "proj-tok", scope="proj-42", store_path=store, use_keyring=False)
                win1.save_preferences()

                prefs_data = json.loads(prefs.read_text(encoding="utf-8"))
                self.assertNotIn("mysecret", json.dumps(prefs_data))
                self.assertNotIn("proj-tok", json.dumps(prefs_data))
                link_entry = prefs_data["collab_file_links"][str(doc.resolve())]
                self.assertEqual(link_entry["server"], "wss://relay.example.workers.dev")
                self.assertEqual(link_entry["room"], "paper-room")
                for ed in win1.findChildren(type(win1.editor)):
                    ed.document().setModified(False)
                win1.close()

                # Window 2 (simulated restart): loads prefs + credentials
                win2 = MainWindow()
                win2._prefs_path = lambda: prefs  # type: ignore[method-assign]
                win2.load_preferences()
                win2.open_file(str(doc))

                info = win2._shared_info_for_path(doc)
                self.assertIsNotNone(info)
                self.assertEqual(info["server"], "wss://relay.example.workers.dev")
                self.assertEqual(info["room"], "paper-room")
                self.assertEqual(info["user"], "andres")
                self.assertEqual(info["token"], "mysecret")

                # Quick-connect reconnects without doubling room path and passes token
                with patch.object(win2.collab, "connect_to_target") as m_conn:
                    win2.collab_quick_connect()
                    m_conn.assert_called_once()
                    args, kwargs = m_conn.call_args
                    self.assertEqual(args[0], "wss://relay.example.workers.dev/paper-room")
                    self.assertEqual(args[1], "paper-room")
                    self.assertEqual(args[2], "andres")
                    self.assertEqual(kwargs.get("token"), "mysecret")

                # Project discovery works without UnboundLocalError and finds token
                discovered = win2._discover_shared_projects()
                proj_items = [d for d in discovered if d["kind"] == "project" and d["project"] == "proj-42"]
                self.assertEqual(len(proj_items), 1)
                self.assertTrue(proj_items[0]["has_token"])
                self.assertEqual(proj_items[0]["user"], "andres")

                # Update & forget credentials
                win2._update_shared_entry_credentials(info, "ada", "new-secret")
                self.assertEqual(
                    load_collab_token("wss://relay.example.workers.dev", scope="paper-room", store_path=store, use_keyring=False),
                    "new-secret",
                )
                win2._forget_shared_entry(info)
                self.assertIsNone(win2._shared_info_for_path(doc))
                self.assertNotIn(
                    "wss://relay.example.workers.dev|paper-room",
                    json.loads(store.read_text(encoding="utf-8")),
                )

                for ed in win2.findChildren(type(win2.editor)):
                    ed.document().setModified(False)
                win2.close()


if __name__ == "__main__":
    unittest.main()
