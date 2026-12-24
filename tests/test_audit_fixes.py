"""Regression tests for bugs fixed during the agemacs audit."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent, QPixmap
from PyQt6.QtWidgets import QApplication


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


class TestAuditFixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._qapp = _app()

    def test_pdf_flash_band_after_render_pages_no_runtime_error(self) -> None:
        from pdf_pane import PdfViewerPane

        pane = PdfViewerPane()
        pm = QPixmap(200, 300)
        pm.fill(Qt.GlobalColor.white)
        pane.pixmaps = [pm]
        pane.render_pages()
        pane.flash_position(1, 0.5)
        self.assertIsNotNone(pane._flash_band)
        pane.render_pages()
        self.assertIsNone(pane._flash_band)
        pane._hide_flash_band()  # must not raise RuntimeError

    def test_tex_enter_no_duplicate_end_env(self) -> None:
        from codeeditor import CodeEditor

        ed = CodeEditor()
        ed._is_tex = True
        ed.setPlainText("\\begin{document}")
        c = ed.textCursor()
        c.movePosition(c.MoveOperation.End)
        ed.setTextCursor(c)
        ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "\r")
        ed.keyPressEvent(ev)
        self.assertEqual(ed.toPlainText().count("\\end{document}"), 0)

        ed.setPlainText("\\begin{equation}\n\\end{equation}")
        c = ed.textCursor()
        c.setPosition(len("\\begin{equation}"))
        ed.setTextCursor(c)
        ed.keyPressEvent(ev)
        self.assertEqual(ed.toPlainText().count("\\end{equation}"), 1)

    def test_apply_track_changes_nested_braces(self) -> None:
        from tex_pro_tools import apply_track_changes

        src = r"Keep \deleted{\textbf{old} text} and \added{\emph{new} \{word\}}."
        self.assertEqual(apply_track_changes(src, accept=True), r"Keep  and \emph{new} \{word\}.")
        self.assertEqual(apply_track_changes(src, accept=False), r"Keep \textbf{old} text and .")

    def test_parse_bib_file_latin1_tolerant(self) -> None:
        from bib_pandoc_tools import parse_bib_file

        with tempfile.TemporaryDirectory() as td:
            bib = Path(td) / "refs.bib"
            bib.write_bytes(b"@article{muller2024,\n  author = {M\xfcller, H.},\n  title = {Test}\n}\n")
            entries = parse_bib_file(bib)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0].key, "muller2024")

    def test_keymodes_bare_modifier_and_vim_splits(self) -> None:
        from codeeditor import CodeEditor

        ed = CodeEditor()
        ed.set_mode("emacs")
        cx = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier, "\x18")
        ed.keyPressEvent(cx)
        self.assertEqual(ed._prefix_state, "C-x")
        ctrl_only = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Control, Qt.KeyboardModifier.ControlModifier, "")
        ed.keyPressEvent(ctrl_only)
        self.assertEqual(ed._prefix_state, "C-x")

        ed.set_mode("vim")
        ed.setPlainText("hello world")
        splits: list[str] = []
        ed.split_v_requested.connect(lambda: splits.append("v"))
        ed.split_h_requested.connect(lambda: splits.append("h"))
        cw = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier, "\x17")
        ed.keyPressEvent(cw)
        ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Shift, Qt.KeyboardModifier.ShiftModifier, ""))
        self.assertEqual(ed._vim_pending, "C-w")
        ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_V, Qt.KeyboardModifier.NoModifier, "v"))
        ed.keyPressEvent(cw)
        ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_S, Qt.KeyboardModifier.NoModifier, "s"))
        self.assertEqual(splits, ["v", "h"])

    def test_project_search_literal_latex_and_rg_dash(self) -> None:
        from project_search import _search_with_ripgrep, replace_in_project

        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "paper.tex"
            f.write_text("Use oldmacro and oldmacro.\n", encoding="utf-8")
            res = replace_in_project(td, "oldmacro", r"\textbf{x} \1 \neq", use_regex=False)
            self.assertEqual(res["replacements"], 2)
            self.assertEqual(f.read_text(encoding="utf-8"), r"Use \textbf{x} \1 \neq and \textbf{x} \1 \neq." + "\n")

            with patch("project_search.shutil.which", return_value="/usr/bin/rg"), patch("project_search.subprocess.run") as m_run:
                m_run.return_value.stdout = ""
                _search_with_ripgrep(Path(td), "-O2", case_sensitive=False, use_regex=False, max_hits=10, globs=[])
                cmd = m_run.call_args[0][0]
                self.assertIn("--", cmd)
                self.assertLess(cmd.index("--"), cmd.index("-O2"))

    def test_session_backup_no_temp_file_no_cli_pass(self) -> None:
        from session_backup import export_encrypted_backup, import_encrypted_backup

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "backup.enc"
            with patch("session_backup.subprocess.run") as m_run:
                m_run.return_value.stdout = b'{"ok":true}'
                export_encrypted_backup(b'{"ok":true}', "s3cr3t", out)
                args, kwargs = m_run.call_args[0][0], m_run.call_args[1]
                self.assertFalse(out.with_suffix(".tmp_plain.json").exists())
                self.assertEqual(kwargs["input"], b'{"ok":true}')
                self.assertNotIn("pass:s3cr3t", " ".join(args))
                self.assertEqual(kwargs["env"]["AGEMACS_BACKUP_PASS"], "s3cr3t")

                got = import_encrypted_backup(out, "s3cr3t")
                self.assertEqual(got, b'{"ok":true}')

    def test_lsp_server_request_does_not_steal_pending_id(self) -> None:
        from lsp_client import LspJsonRpcClient, LspServerSpec

        cli = LspJsonRpcClient(LspServerSpec("python", ("ruff", "server"), "pip install ruff"), Path("."))
        cli._pending[1] = "initialize"
        sent: list[dict] = []
        cli._send_raw = lambda msg: sent.append(msg)  # type: ignore[method-assign]
        cli._dispatch_message({"jsonrpc": "2.0", "id": 1, "method": "client/registerCapability", "params": {}})
        self.assertIn(1, cli._pending)
        self.assertEqual(sent, [{"jsonrpc": "2.0", "id": 1, "result": None}])

    def test_collab_client_without_websockets_and_ot_guards(self) -> None:
        from collab_client import CollabClient
        from collab_ot import OTClient

        cli = CollabClient()
        cli.ws = None
        statuses: list[str] = []
        cli.status_changed.connect(statuses.append)
        cli.connect_to_target("wss://example.workers.dev/room", "room", "u", "")
        self.assertTrue(any("QtWebSockets" in s for s in statuses))
        self.assertFalse(cli.is_connected())
        cli.disconnect_room()

        ot = OTClient()
        ot.reset("hello", 1)
        self.assertIsNone(ot.local([["i", 0, "a"], ["d", 0, 1]]))
        self.assertIsNone(ot.inflight)

        emitted: list[tuple] = []
        cli.mode = "ot"
        cli.ot.reset("hello", 1)
        cli.remote_ops.connect(lambda *a: emitted.append(a))
        cli._send_json = lambda _obj: None  # type: ignore[method-assign]
        cli._on_ops({"rev": 2, "ops": [["i", 5, "!"]], "h": "0000000000000000", "sender": "p"})
        self.assertTrue(cli._resync_asked)
        self.assertEqual(emitted, [])

    def test_mainwindow_collab_isolation_comments_and_encoding(self) -> None:
        from mainwindow import MainWindow
        from qm_navigator import QMNavigatorPane

        win = MainWindow()
        with tempfile.TemporaryDirectory() as td:
            f_lat = Path(td) / "latin.out"
            f_lat.write_bytes(b"Temp = 298 \xb0C\n")
            win.open_file(str(f_lat))
            self.assertIn("298", win.editor.toPlainText())

            # _confirm_discard catches dirty background tab
            f_ok = Path(td) / "clean.txt"
            f_ok.write_text("clean\n", encoding="utf-8")
            win.editor.document().setModified(True)
            win.open_file(str(f_ok))
            self.assertFalse(win.editor.document().isModified())
            with patch("mainwindow.QMessageBox.question", return_value=0) as m_q:
                self.assertFalse(win._confirm_discard())
                self.assertTrue(m_q.called)

            # _jump_to_comment blocks path traversal and opens valid relative file
            win._comments_root = lambda: Path(td)  # type: ignore[method-assign]
            win._jump_to_comment("../escape.txt", 1)
            self.assertNotEqual(win.current_file.name, "escape.txt")
            win._jump_to_comment("latin.out", 1)
            self.assertEqual(win.current_file.resolve(), f_lat.resolve())

        nav = QMNavigatorPane()
        nav.load_text("ORCA\n", file_path=Path("/tmp/sample.out"))
        self.assertEqual(nav._file_path, Path("/tmp/sample.out"))
        for ed in win.findChildren(type(win.editor)):
            ed.document().setModified(False)
        win.close()


if __name__ == "__main__":
    unittest.main()
