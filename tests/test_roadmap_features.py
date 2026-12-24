"""Regression tests for Point 3 & Point 4 roadmap features in agemacs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QProcess
from PyQt6.QtWidgets import QApplication


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


class TestRoadmapFeatures(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._qapp = _app()

    def test_collab_project_chunk_token_and_pr_sync(self) -> None:
        from collab_project import CHUNK, ProjectSync, new_project_id, scan_project

        self.assertEqual(CHUNK, 65536)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "my_paper"
            root.mkdir()
            pid = new_project_id(root)
            token_part = pid.split("-")[-1]
            self.assertEqual(len(token_part), 24)

            pr_dir = root / ".agemacs_pr"
            pr_dir.mkdir()
            pr_file = pr_dir / "pr_1.json"
            pr_file.write_text('{"id":"pr_1","status":"pending"}', encoding="utf-8")
            (root / "main.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
            scanned = scan_project(root)
            self.assertIn(".agemacs_pr/pr_1.json", scanned)
            self.assertIn("main.tex", scanned)

            sync = ProjectSync()
            sync.root = root
            sync.state = {"base": {"main.tex": sync._local_sha("main.tex", root / "main.tex")}}
            deleted: list[str] = []
            sync.file_deleted.connect(deleted.append)
            sync._on_message({"type": "file_deleted", "path": "main.tex"})
            self.assertEqual(deleted, ["main.tex"])
            self.assertFalse((root / "main.tex").exists())

    def test_collab_pr_rejects_unsafe_pr_id(self) -> None:
        from collab_pr import approve_push_request

        with tempfile.TemporaryDirectory() as td:
            ok, msg, _ = approve_push_request(td, "../evil", "owner")
            self.assertFalse(ok)
            self.assertIn("invalid", msg.lower())

    def test_collab_client_reconnect_and_heartbeat(self) -> None:
        from collab_client import CollabClient

        cli = CollabClient()
        cli.ws = None
        cli.connect_to_room("127.0.0.1", 8765, "room1", "alice", "")
        cli._on_disconnected()
        self.assertTrue(cli._reconnect_timer.isActive())
        cli.disconnect_room()
        self.assertFalse(cli._reconnect_timer.isActive())
        self.assertFalse(cli._ping_timer.isActive())

    def test_tex_tools_bib_rerun_and_file_line_error(self) -> None:
        from tex_tools import detect_bib_tool, needs_latex_rerun, parse_tex_log_diagnostics

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tex = root / "paper.tex"
            tex.write_text("\\documentclass{article}\n", encoding="utf-8")
            (root / "paper.bcf").write_text("<bcf/>", encoding="utf-8")
            with patch("tex_tools.find_tex_executable", return_value="/usr/bin/biber"):
                self.assertEqual(detect_bib_tool(tex), "biber")

            self.assertTrue(needs_latex_rerun("LaTeX Warning: Label(s) may have changed. Rerun to get cross-references right."))
            self.assertFalse(needs_latex_rerun("Output written on paper.pdf (1 page)."))

            log = (
                "sections/intro.tex:42: Undefined control sequence.\n"
                "LaTeX Warning: Citation `foo' on page 1 undefined.\n"
                "Overfull \\hbox (12.0pt too wide) in paragraph\n"
            )
            diag = parse_tex_log_diagnostics(log, base_dir=root)
            self.assertEqual(len(diag["errors"]), 1)
            self.assertEqual(diag["errors"][0]["line"], 42)
            self.assertEqual(diag["errors"][0]["file"], str((root / "sections/intro.tex").resolve()))
            self.assertEqual(diag["warning_count"], 2)

    def test_chem_tools_si_table_upsert_and_process_group_kill(self) -> None:
        from chem_tools import _terminate_process_tree, build_qm_si_table_block, upsert_marked_tex_table

        orca_out = (
            "HURRAY\n"
            "FINAL SINGLE POINT ENERGY      -76.345678\n"
            "****ORCA TERMINATED NORMALLY****\n"
        )
        blk = build_qm_si_table_block([("water", orca_out)], source_spec="calcs/*.out")
        self.assertIn("% agemacs:table-start source=calcs/*.out", blk)
        self.assertIn("-76.345678", blk)
        self.assertIn("% agemacs:table-end", blk)

        doc = "\\section{SI}\n" + blk + "\n\\end{document}\n"
        blk2 = blk.replace("-76.345678", "-76.999999")
        updated, replaced = upsert_marked_tex_table(doc, "calcs/*.out", blk2)
        self.assertTrue(replaced)
        self.assertIn("-76.999999", updated)
        self.assertNotIn("-76.345678", updated)

        if os.name != "nt":
            proc = QProcess()
            shim = "import os,sys\ntry: os.setsid()\nexcept OSError: pass\nos.execvp(sys.argv[1], sys.argv[1:])"
            proc.start(sys.executable, ["-c", shim, sys.executable, "-c", "import time; time.sleep(30)"])
            self.assertTrue(proc.waitForStarted(3000))
            pid = proc.processId()
            self.assertGreater(pid, 0)
            _terminate_process_tree(proc)
            self.assertEqual(proc.state(), QProcess.ProcessState.NotRunning)

    def test_snapshot_manifest_and_mainwindow_mixins(self) -> None:
        from collab_runtime import CollabRuntimeMixin
        from companion_bridge import CompanionBridgeMixin
        from mainwindow import MainWindow

        self.assertTrue(issubclass(MainWindow, CompanionBridgeMixin))
        self.assertTrue(issubclass(MainWindow, CollabRuntimeMixin))

        win = MainWindow()
        with tempfile.TemporaryDirectory() as td:
            tex = Path(td) / "paper.tex"
            tex.write_text("\\documentclass{article}\n", encoding="utf-8")
            win.open_file(str(tex))
            fig = Path(td) / "figures" / "mol_3d.png"
            fig.parent.mkdir(parents=True)
            fig.write_bytes(b"PNG")
            win._insert_figure_snippet(fig, "Optimized TS")
            self.assertIn("\\includegraphics[width=0.85\\linewidth]{figures/mol_3d.png}", win.editor.toPlainText())
            self.assertIn("\\caption{Optimized TS}", win.editor.toPlainText())

            with patch("tex_pro_tools.QInputDialog.getText", return_value=("r1", True)):
                win.save_tex_snapshot()
            manifest = Path(td) / ".agemacs_snapshots" / "paper" / "manifest.json"
            self.assertTrue(manifest.is_file())
            data = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(data[0]["label"], "r1")

        for ed in win.findChildren(type(win.editor)):
            ed.document().setModified(False)
        win.close()


if __name__ == "__main__":
    unittest.main()
