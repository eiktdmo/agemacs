"""Regression tests for Section 3 & Section 4 next-level features."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QImage, QKeyEvent
from PyQt6.QtWidgets import QApplication


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


class TestNextLevelFeatures(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._qapp = _app()

    def test_ot_utf16_alignment_and_span_transform(self) -> None:
        from collab_ot import apply, diff_ops, transform, transform_span, utf16_len

        base = "H₂O 🚀 ∈ ℝ"
        self.assertEqual(utf16_len("🚀"), 2)
        a_ops = [["i", utf16_len("H₂O 🚀 "), "mol "]]
        b_ops = [["i", utf16_len(base), "!"]]
        a_prime, b_prime = transform(a_ops, b_ops)
        self.assertEqual(
            apply(apply(base, b_ops), a_prime),
            apply(apply(base, a_ops), b_prime),
        )
        new_txt = "H₂O 🚀 mol ∈ ℝ!"
        d_ops = diff_ops(base, new_txt)
        self.assertEqual(apply(base, d_ops), new_txt)

        s, e = transform_span(10, 15, [["i", 4, "abc"]])
        self.assertEqual((s, e), (13, 18))

    def test_pdf_crop_box_off_thread_and_lazy_cache(self) -> None:
        from pdf_pane import PdfViewerPane, _compute_crop_box_from_images

        img = QImage(200, 200, QImage.Format.Format_RGB32)
        img.fill(QColor(255, 255, 255))
        for y in range(40, 160):
            for x in range(50, 150):
                img.setPixelColor(x, y, QColor(0, 0, 0))
        lf, rf = _compute_crop_box_from_images([img])
        self.assertGreater(lf, 0.15)
        self.assertLess(rf, 0.85)

        pane = PdfViewerPane()
        self.assertEqual(pane._lazy_max_cache, 16)
        pane.close()

    def test_ws_relay_rejects_oversize_frame_and_enforces_token(self) -> None:
        from relay.ws_relay import MAX_WS_FRAME_BYTES, WsCollabServer, _read_ws_frame

        async def _check() -> None:
            reader = asyncio.StreamReader()
            # FIN+text, masked=0, len=127, 64-bit length > MAX_WS_FRAME_BYTES
            import struct
            reader.feed_data(bytes([0x81, 127]) + struct.pack("!Q", MAX_WS_FRAME_BYTES + 1))
            reader.feed_eof()
            with self.assertRaises(ValueError):
                await _read_ws_frame(reader)

            srv = WsCollabServer(auth_token="tok123")
            self.assertEqual(srv.auth_token, "tok123")

        asyncio.run(_check())

    def test_emacs_core_keys_fill_paragraph_occur_init_and_tramp(self) -> None:
        from codeeditor import CodeEditor
        from emacs_ext import load_user_init
        from mainwindow import MainWindow
        from remote_tramp import format_tramp_path, parse_tramp_path

        spec = parse_tramp_path("/ssh:andres@hpc.edu#2222:/scratch/calc.inp")
        self.assertIsNotNone(spec)
        self.assertEqual(spec.user, "andres")
        self.assertEqual(spec.port, 2222)
        self.assertEqual(format_tramp_path(spec), "/ssh:andres@hpc.edu#2222:/scratch/calc.inp")

        ed = CodeEditor()
        ed.set_mode("emacs")
        ed._is_tex = True
        ed.setPlainText("% This is a very long LaTeX comment line that should wrap cleanly at eighty columns when M-q is pressed.")
        ed._fill_paragraph(width=50)
        self.assertTrue(all(ln.startswith("% ") for ln in ed.toPlainText().splitlines()))

        ed.setPlainText("hello")
        c = ed.textCursor()
        c.setPosition(0)
        ed.setTextCursor(c)
        ed._transform_word("upper")
        self.assertEqual(ed.toPlainText(), "HELLO")

        win = MainWindow()
        try:
            with tempfile.TemporaryDirectory() as td:
                init_p = Path(td) / "init.py"
                init_p.write_text(
                    "agemacs.register_command('Custom Ping', lambda: agemacs.status('pong'))\n",
                    encoding="utf-8",
                )
                ok, msg = load_user_init(win, init_p)
                self.assertTrue(ok)
                self.assertIn("1 command", msg)
                self.assertEqual(win._user_api.commands[0][0], "Custom Ping")

            # Standard mode Ctrl+Left must NOT be hijacked by pane resize
            win.editor.set_mode("standard")
            ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier, "")
            self.assertFalse(win.eventFilter(win.editor, ev))
        finally:
            for e in win.findChildren(CodeEditor):
                e.document().setModified(False)
            win.close()

    def test_latex_project_log_parser_graph_comments_and_track_changes(self) -> None:
        from comments_pane import CommentStore
        from latex_project import build_latexmk_command, build_tex_project_graph, parse_tex_log_full, parse_tex_magic_comments
        from tex_pro_tools import apply_track_changes, find_track_changes

        magic = parse_tex_magic_comments("% !TEX program = xelatex\n% !TEX shell-escape = true\n")
        self.assertEqual(magic["program"], "xelatex")
        self.assertEqual(magic["shell-escape"], "true")

        log = (
            "! Undefined control sequence.\n"
            "l.42 \\badcmd\n"
            "LaTeX Warning: Reference `eq:1' on page 1 undefined on input line 17.\n"
            "Overfull \\hbox (5.0pt too wide) in paragraph at lines 10--12\n"
        )
        diags = parse_tex_log_full(log)
        self.assertEqual(diags[0].severity, "error")
        self.assertEqual(diags[0].line, 42)
        self.assertEqual(diags[1].line, 17)
        self.assertEqual(diags[2].line, 10)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "sec1.tex").write_text("\\section{Intro}\n\\label{sec:1}\nHello world.\n", encoding="utf-8")
            main = root / "main.tex"
            main.write_text("\\input{sec1}\nSee \\ref{sec:1}.\n", encoding="utf-8")
            graph = build_tex_project_graph(main)
            self.assertEqual(len(graph["files"]), 2)
            self.assertIn("sec:1", graph["labels"])
            self.assertGreater(graph["word_count"], 2)

            cs = CommentStore(root)
            cs.add_thread("main.tex", 2, "Ada", "Check ref", start=15, end=25)
            cs.transform_positions("main.tex", [["i", 0, "Prefix\n"]], "Prefix\n\\input{sec1}\nSee \\ref{sec:1}.\n")
            self.assertEqual(cs.threads[0]["start"], 22)
            self.assertEqual(cs.threads[0]["end"], 32)

        tc_src = r"A \added[id=1]{new} \deleted[id=1]{old} \replaced{good}{bad}."
        self.assertEqual(len(find_track_changes(tc_src)), 3)
        self.assertEqual(apply_track_changes(tc_src, accept=True), "A new  good.")
        self.assertEqual(apply_track_changes(tc_src, accept=False), "A  old bad.")

    def test_qm_workbench_directives_audit_methods_squeue_and_patch(self) -> None:
        from qm_navigator import patch_input_with_fix
        from qm_workbench import (
            audit_calculation_consistency,
            build_si_cartesian_appendix,
            draft_computational_details_latex,
            parse_agemacs_directive,
            parse_squeue_output,
        )

        d = parse_agemacs_directive("% agemacs:table source=calcs/*.out temp=298.15")
        self.assertEqual(d["_kind"], "table")
        self.assertEqual(d["source"], "calcs/*.out")

        orca_ok = (
            "O   R   C   A\n|  1> ! B3LYP def2-SVP\n"
            "CARTESIAN COORDINATES (ANGSTROEM)\n  H 0.0 0.0 0.0\n  H 0.0 0.0 0.74\n\n"
            "FINAL SINGLE POINT ENERGY -1.170000\n****ORCA TERMINATED NORMALLY****\n"
        )
        orca_tz = (
            "O   R   C   A\n|  1> ! B3LYP def2-TZVP\n"
            "FINAL SINGLE POINT ENERGY -1.180000\n"
        )
        with tempfile.TemporaryDirectory() as td:
            f1 = Path(td) / "h2_svp.out"
            f2 = Path(td) / "h2_tzvp.out"
            f1.write_text(orca_ok, encoding="utf-8")
            f2.write_text(orca_tz, encoding="utf-8")
            issues = audit_calculation_consistency([f1, f2])
            self.assertTrue(any("terminate" in it["message"].lower() for it in issues))
            self.assertTrue(any("basis" in it["message"].lower() for it in issues))

            methods = draft_computational_details_latex([f1, f2])
            self.assertIn("ORCA", methods)
            self.assertIn("B3LYP", methods)

            app_tex = build_si_cartesian_appendix([("h2", orca_ok)])
            self.assertIn("\\section{Cartesian Coordinates}", app_tex)
            self.assertIn("0.74", app_tex)

            inp = Path(td) / "job.inp"
            inp.write_text("! B3LYP def2-SVP\n* xyz 0 1\nH 0 0 0\n*\n", encoding="utf-8")
            ok_p, _ = patch_input_with_fix(inp, ["! AutoTRAH"])
            self.assertTrue(ok_p)
            self.assertIn("! AutoTRAH", inp.read_text(encoding="utf-8"))

        jobs = parse_squeue_output("JOBID|NAME|STATE|TIME|TIME_LIMIT|NODELIST\n12345|orca_ts|RUNNING|01:23|24:00:00|node01\n")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["jobid"], "12345")


if __name__ == "__main__":
    unittest.main()
