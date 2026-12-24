"""Regression tests for bugs fixed during the agemacs review."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt6.QtNetwork import QLocalSocket
from PyQt6.QtWidgets import QApplication


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


class TestReviewFixes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._qapp = _app()

    def test_companion_bridge_not_shadowed_and_insert_figure_ipc(self) -> None:
        from companion_bridge import CompanionBridgeMixin
        from mainwindow import MainWindow

        self.assertIs(MainWindow._start_companion_ipc, CompanionBridgeMixin._start_companion_ipc)
        self.assertIs(MainWindow._on_companion_connection, CompanionBridgeMixin._on_companion_connection)

        win = MainWindow()
        try:
            with tempfile.TemporaryDirectory() as td:
                tex = Path(td) / "paper.tex"
                tex.write_text("\\documentclass{article}\n\\begin{document}\n\n\\end{document}\n", encoding="utf-8")
                fig = Path(td) / "figures" / "ts_3d.png"
                fig.parent.mkdir(parents=True)
                fig.write_bytes(b"PNG")
                win.open_file(str(tex), line=3)
                win._companion_server.close()
                from PyQt6.QtNetwork import QLocalServer
                QLocalServer.removeServer("agemacs_companion_ipc")
                win._companion_server.listen("agemacs_companion_ipc")

                sock = QLocalSocket()
                sock.connectToServer("agemacs_companion_ipc")
                self.assertTrue(sock.waitForConnected(1000))
                payload = json.dumps({
                    "action": "insert_figure",
                    "file": str(fig),
                    "caption": "TS geometry",
                }).encode("utf-8")
                sock.write(payload)
                sock.flush()
                sock.waitForBytesWritten(1000)
                sock.disconnectFromServer()
                sock.deleteLater()

                for _ in range(20):
                    self._qapp.processEvents()
                    if "\\includegraphics" in win.editor.toPlainText():
                        break
                    time.sleep(0.02)
                self.assertIn("\\includegraphics[width=0.85\\linewidth]{figures/ts_3d.png}", win.editor.toPlainText())
                self.assertIn("\\caption{TS geometry}", win.editor.toPlainText())
        finally:
            for ed in win.findChildren(type(win.editor)):
                ed.document().setModified(False)
            win.close()

    def test_export_figure_ignores_latex_log_and_focus_fallback(self) -> None:
        from mainwindow import MainWindow

        win = MainWindow()
        try:
            with tempfile.TemporaryDirectory() as td:
                tex = Path(td) / "paper.tex"
                log = Path(td) / "paper.log"
                tex.write_text("\\documentclass{article}\n", encoding="utf-8")
                log.write_text("This is pdfTeX\n", encoding="utf-8")
                win.open_file(str(tex))
                sent: list[dict] = []
                with patch.object(win, "send_agymolden_ipc", side_effect=lambda p: sent.append(p) or True):
                    self.assertTrue(win.export_figure_from_agymolden())
                self.assertEqual(len(sent), 1)
                self.assertEqual(sent[0]["file"], "")

                qm_out = Path(td) / "calc.out"
                qm_out.write_text("ORCA\n", encoding="utf-8")
                with patch.object(win, "send_agymolden_ipc", return_value=False), \
                     patch.object(win, "_launch_or_send_agymolden", return_value=True) as m_launch:
                    self.assertTrue(win.focus_in_agymolden({"file": str(qm_out), "mo": 1}))
                    self.assertTrue(m_launch.called)
        finally:
            for ed in win.findChildren(type(win.editor)):
                ed.document().setModified(False)
            win.close()

    def test_si_table_escapes_percent_tracks_nimag_and_skips_broken_cleanly(self) -> None:
        from chem_tools import build_qm_si_table_block, build_relative_energy_table

        ts_out = (
            "FINAL SINGLE POINT ENERGY -76.300000\n"
            "VIBRATIONAL FREQUENCIES\n"
            "   6:   -412.50 cm**-1 ***imaginary mode***\n"
            "   7:   1650.00 cm**-1\n"
            "****ORCA TERMINATED NORMALLY****\n"
        )
        broken_out = "No energy here\n"
        min_out = (
            "FINAL SINGLE POINT ENERGY -76.350000\n"
            "****ORCA TERMINATED NORMALLY****\n"
        )
        rel = build_relative_energy_table([("ts_1", ts_out), ("bad", broken_out), ("min_1", min_out)])
        self.assertEqual(len(rel["rows"]), 2)
        self.assertEqual(rel["nimag"], [1, 0])
        self.assertIn("\\%", rel["latex_table"])
        self.assertNotIn("0.0%", rel["latex_table"])

        blk = build_qm_si_table_block([("ts_1", ts_out), ("bad", broken_out), ("min_1", min_out)], "calcs/*.out")
        self.assertIn("ts\\_1", blk)
        self.assertIn("E\\_elec", blk)
        self.assertIn("\\%", blk)
        self.assertIn("& 1 &", blk)
        self.assertIn("& 0 &", blk)

    def test_qc_doctor_rules_valid_orca_keywords(self) -> None:
        from qm_navigator import _DOCTOR_RULES

        all_fixes = "\n".join(" ".join(r[5]) for r in _DOCTOR_RULES)
        self.assertIn("TolLinDep", all_fixes)
        self.assertIn("! COPT", all_fixes)
        self.assertIn("! Direct", all_fixes)
        self.assertNotIn("OverlapTol", all_fixes)
        self.assertNotIn("OptCart", all_fixes)

    def test_tex_pro_imports_and_collab_pr_reject_tuple(self) -> None:
        import tex_pro_tools
        from collab_pr import reject_push_request

        self.assertTrue(hasattr(tex_pro_tools, "os"))
        self.assertTrue(hasattr(tex_pro_tools, "tempfile"))
        with tempfile.TemporaryDirectory() as td:
            res = reject_push_request(td, "../evil", "owner")
            self.assertEqual(len(res), 2)
            self.assertFalse(res[0])

    def test_collab_runtime_qinputdialog_pr_traversal_and_live_paths(self) -> None:
        import collab_runtime
        from mainwindow import MainWindow

        self.assertTrue(hasattr(collab_runtime, "QInputDialog"))
        win = MainWindow()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                (root / "a.tex").write_text("A", encoding="utf-8")
                (root / "b.tex").write_text("B", encoding="utf-8")
                win.project_sync.is_active = lambda: True  # type: ignore[method-assign]
                win._collab_project = {"root": root, "id": "proj1", "server": "127.0.0.1:8765"}
                with patch.object(win.collab, "connect_to_room"):
                    win.open_file(str(root / "a.tex"))
                    win._collab_follow_current_file()
                    self.assertIn("a.tex", win.project_sync.live_paths)
                    win.open_file(str(root / "b.tex"))
                    win._collab_follow_current_file()
                    self.assertNotIn("a.tex", win.project_sync.live_paths)
                    self.assertIn("b.tex", win.project_sync.live_paths)
        finally:
            for ed in win.findChildren(type(win.editor)):
                ed.document().setModified(False)
            win.close()

    def test_detect_bib_tool_biber_mtime(self) -> None:
        from tex_tools import detect_bib_tool

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tex = root / "paper.tex"
            tex.write_text("\\documentclass{article}\n", encoding="utf-8")
            bcf = root / "paper.bcf"
            bcf.write_text("<bcf/>", encoding="utf-8")
            with patch("tex_tools.find_tex_executable", return_value="/usr/bin/biber"):
                self.assertEqual(detect_bib_tool(tex), "biber")
                bbl = root / "paper.bbl"
                bbl.write_text("bib", encoding="utf-8")
                now = time.time()
                os.utime(bcf, (now - 10, now - 10))
                os.utime(bbl, (now, now))
                self.assertIsNone(detect_bib_tool(tex, "Output written on paper.pdf"))

    def test_keymodes_comment_tokens_and_yank_pop_guard(self) -> None:
        from codeeditor import CodeEditor

        ed = CodeEditor()
        ed.set_mode("emacs")
        ed._file_path = Path("paper.tex")
        ed._is_tex = True
        ed.setPlainText("hello")
        ed.toggle_comment()
        self.assertEqual(ed.toPlainText(), "% hello")

        ed._is_tex = False
        ed._file_path = Path("main.rs")
        ed.setPlainText("let x = 1;")
        ed.toggle_comment()
        self.assertEqual(ed.toPlainText(), "// let x = 1;")

        ed._kill_ring = ["first", "second"]
        ed.setPlainText("abc")
        c = ed.textCursor()
        c.setPosition(3)
        ed.setTextCursor(c)
        ed._yank()
        self.assertEqual(ed.toPlainText(), "abcsecond")
        c = ed.textCursor()
        c.setPosition(0)
        ed.setTextCursor(c)
        ed._yank_pop()  # cursor moved away -> must not corrupt text
        self.assertEqual(ed.toPlainText(), "abcsecond")

    def test_project_search_invalid_regex_does_not_hang(self) -> None:
        from project_search import ProjectSearchDialog

        with tempfile.TemporaryDirectory() as td:
            dlg = ProjectSearchDialog(td)
            dlg.query_edit.setText("[unclosed")
            dlg.chk_regex.setChecked(True)
            dlg.run_search()
            if dlg._worker is not None:
                dlg._worker.wait(3000)
                self._qapp.processEvents()
            self.assertIn("Invalid regex", dlg.status_lbl.text())
            dlg.close()


if __name__ == "__main__":
    unittest.main()
