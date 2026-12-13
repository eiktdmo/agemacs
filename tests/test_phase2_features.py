"""Targeted regression tests for Phase 2 features (EMACS-1..4)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QMouseEvent, QTextCharFormat
from PyQt6.QtWidgets import QApplication


def _get_app() -> QApplication:
    return QApplication.instance() or QApplication([])


class TestPhase2Features(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _get_app()

    def test_emacs1_typst_highlighting_symbols_and_watch_controller(self) -> None:
        from bib_pandoc_tools import build_typst_command
        from command_palette import extract_document_symbols
        from highlighter import AgyHighlighter
        from PyQt6.QtGui import QTextDocument
        from wiki_typst_tools import (
            TypstWatchController,
            build_typst_watch_command,
            detect_typst_tools,
        )

        # Preserve bib_pandoc_tools.build_typst_command unchanged
        self.assertEqual(
            build_typst_command("paper.typ", "paper.pdf"),
            ["typst", "compile", "paper.typ", "paper.pdf"],
        )

        # Typst syntax highlighting & symbols
        doc = QTextDocument("= Introduction\n#let x = 1\n@einstein1905 $E = m c^2$\n// comment\n")
        hl = AgyHighlighter(doc, ext=".typ", theme_name="dark")
        self.assertGreater(len(hl.rules), 5)
        syms = extract_document_symbols("= Intro\n== Methods\n", ".typ")
        self.assertEqual(syms, [(1, "Intro", "H1"), (2, "Methods", "H2")])

        # build_typst_watch_command
        with patch("wiki_typst_tools.shutil.which", return_value="/usr/bin/typst"):
            self.assertEqual(
                build_typst_watch_command("a.typ", "a.pdf"),
                ["/usr/bin/typst", "watch", "a.typ", "a.pdf"],
            )
        with patch("wiki_typst_tools.shutil.which", return_value=None):
            with self.assertRaises(RuntimeError):
                build_typst_watch_command("a.typ", "a.pdf")
            tools = detect_typst_tools()
            self.assertIsNone(tools["typst"])

        # TypstWatchController missing tool signal & PDF mtime update signal
        with tempfile.TemporaryDirectory() as tmpd:
            typ_f = Path(tmpd) / "doc.typ"
            pdf_f = Path(tmpd) / "doc.pdf"
            typ_f.write_text("= Hello\n", encoding="utf-8")
            ctrl = TypstWatchController()
            missing_msgs: list[str] = []
            ctrl.missing_tool.connect(missing_msgs.append)
            with patch("wiki_typst_tools.shutil.which", return_value=None):
                ok = ctrl.start_watch(typ_f, pdf_f)
            self.assertFalse(ok)
            self.assertEqual(len(missing_msgs), 1)

            updated: list[str] = []
            ctrl.pdf_updated.connect(updated.append)
            ctrl._output_path = pdf_f
            ctrl._last_mtime = 0.0
            pdf_f.write_bytes(b"%PDF-1.4\n%%EOF\n")
            ctrl._check_pdf_update()
            self.assertEqual(len(updated), 1)
            ctrl.stop()

    def test_emacs2_lsp_framing_dispatch_and_merged_extra_selections(self) -> None:
        from codeeditor import CodeEditor
        from lsp_client import (
            SUPPORTED_SERVERS,
            LspJsonRpcClient,
            decode_lsp_messages,
            detect_lsp_server,
            encode_lsp_message,
            language_for_path,
            path_to_uri,
        )

        self.assertIn("typst", SUPPORTED_SERVERS)
        self.assertIn("rust", SUPPORTED_SERVERS)
        self.assertEqual(language_for_path("main.typ"), "typst")
        self.assertEqual(language_for_path("lib.rs"), "rust")
        self.assertEqual(language_for_path("paper.tex"), "latex")
        self.assertEqual(language_for_path("app.py"), "python")

        with patch("lsp_client.shutil.which", return_value=None):
            cmd, hint = detect_lsp_server("typst")
            self.assertIsNone(cmd)
            self.assertIn("tinymist", hint)

        # Chunked Content-Length decode
        f1 = encode_lsp_message({"jsonrpc": "2.0", "id": 1, "result": {"capabilities": {}}})
        f2 = encode_lsp_message({"jsonrpc": "2.0", "method": "textDocument/publishDiagnostics", "params": {"uri": "file:///a.py", "diagnostics": []}})
        combined = f1 + f2
        msgs1, rem1 = decode_lsp_messages(combined[:20])
        self.assertEqual(msgs1, [])
        msgs2, rem2 = decode_lsp_messages(rem1 + combined[20:])
        self.assertEqual(len(msgs2), 2)
        self.assertEqual(rem2, b"")

        # LspJsonRpcClient message dispatch
        with tempfile.TemporaryDirectory() as tmpd:
            sample = Path(tmpd) / "test.py"
            sample.write_text("def foo():\n    return 1\n", encoding="utf-8")
            client = LspJsonRpcClient("python", tmpd)
            events: dict[str, list] = {"init": [], "diag": [], "defn": [], "hover": [], "comp": []}
            client.initialized.connect(lambda lang: events["init"].append(lang))
            client.diagnostics_received.connect(lambda fp, d: events["diag"].append((fp, d)))
            client.definition_received.connect(lambda fp, l, c: events["defn"].append((fp, l, c)))
            client.hover_received.connect(lambda txt: events["hover"].append(txt))
            client.completion_received.connect(lambda items: events["comp"].append(items))

            client._pending[1] = "initialize"
            client._pending[2] = "textDocument/definition"
            client._pending[3] = "textDocument/hover"
            client._pending[4] = "textDocument/completion"

            uri = path_to_uri(sample)
            payload = (
                encode_lsp_message({"jsonrpc": "2.0", "id": 1, "result": {"capabilities": {}}})
                + encode_lsp_message({
                    "jsonrpc": "2.0",
                    "method": "textDocument/publishDiagnostics",
                    "params": {
                        "uri": uri,
                        "diagnostics": [{
                            "range": {"start": {"line": 0, "character": 4}, "end": {"line": 0, "character": 7}},
                            "severity": 1,
                            "message": "Undefined name",
                            "source": "ruff",
                        }],
                    },
                })
                + encode_lsp_message({
                    "jsonrpc": "2.0",
                    "id": 2,
                    "result": {"uri": uri, "range": {"start": {"line": 1, "character": 4}, "end": {"line": 1, "character": 10}}},
                })
                + encode_lsp_message({
                    "jsonrpc": "2.0",
                    "id": 3,
                    "result": {"contents": {"kind": "markdown", "value": "Function foo"}},
                })
                + encode_lsp_message({
                    "jsonrpc": "2.0",
                    "id": 4,
                    "result": {"items": [{"label": "foo_bar", "detail": "fn"}]},
                })
            )
            client._feed_stdout_bytes(payload)
            self.assertEqual(events["init"], ["python"])
            self.assertEqual(len(events["diag"]), 1)
            self.assertEqual(events["defn"][0][1:], (2, 5))
            self.assertEqual(events["hover"], ["Function foo"])
            self.assertEqual(events["comp"][0][0]["label"], "foo_bar")

            # CodeEditor extraSelections merging (diagnostics + brace + remote cursor + rect + inline diff)
            ed = CodeEditor()
            ed.setPlainText("def foo():\n    return (1 + 2)\n")
            ed.set_remote_cursor("bob", 2, 1)
            ed._rect_selection_bounds = (0, 1, 0, 2)
            ed.show_inline_diff("def old():\n    return 0\n", "def foo():\n    return (1 + 2)\n")
            ed.set_lsp_diagnostics(events["diag"][0][1])

            sels = ed.extraSelections()
            has_wave = any(
                s.format.underlineStyle() == QTextCharFormat.UnderlineStyle.WaveUnderline
                for s in sels
            )
            self.assertTrue(has_wave)
            # Remote cursor + rect + diff + current line + wave underline all preserved together
            self.assertGreaterEqual(len(sels), 5)

            # Offline BibTeX citation lookup via bib_pandoc_tools
            bib_f = Path(tmpd) / "refs.bib"
            bib_f.write_text(
                "@article{curie1898,\n  author={Marie Curie},\n  title={Polonium},\n  year={1898},\n}\n",
                encoding="utf-8",
            )
            ed._tex_dir = tmpd
            ed._is_typst = True
            self.assertIn("curie1898", ed._collect_bib_keys("cur"))

    def test_emacs3_project_search_and_atomic_replace(self) -> None:
        from project_search import (
            ProjectSearchDialog,
            preview_replace_in_project,
            replace_in_project,
            search_project,
        )

        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            f1 = root / "a.tex"
            f2 = root / "b.typ"
            f1.write_text("Hello alpha world\nSecond alpha line\n", encoding="utf-8")
            f2.write_text("Typst ALPHA sample\n", encoding="utf-8")

            hits, _ = search_project(root, "alpha", case_sensitive=False, backend="python")
            self.assertEqual(len(hits), 3)

            hits_cs, _ = search_project(root, "alpha", case_sensitive=True, file_glob="*.tex", backend="python")
            self.assertEqual(len(hits_cs), 2)

            # Preview without modifying disk
            previews = preview_replace_in_project(root, "alpha", "beta", case_sensitive=True)
            self.assertEqual(len(previews), 1)
            self.assertEqual(previews[0].match_count, 2)
            self.assertIn("alpha", f1.read_text(encoding="utf-8"))

            # Atomic replace
            res = replace_in_project([f1, f2], "alpha", "beta", case_sensitive=False)
            self.assertEqual(res["files_changed"], 2)
            self.assertEqual(res["replacements"], 3)
            self.assertEqual(f1.read_text(encoding="utf-8"), "Hello beta world\nSecond beta line\n")
            self.assertEqual(f2.read_text(encoding="utf-8"), "Typst beta sample\n")

            # Dialog smoke check
            dlg = ProjectSearchDialog(root)
            dlg.query_edit.setText("beta")
            dlg.replace_edit.setText("gamma")
            dlg._on_hits_ready(search_project(root, "beta", backend="python")[0], False)
            self.assertEqual(dlg.results_tree.topLevelItemCount(), 2)
            self.assertIn("L1 - Hello beta world", dlg.preview_box.toPlainText())
            self.assertIn("L1 + Hello gamma world", dlg.preview_box.toPlainText())
            dlg.close()

    def test_emacs4_workspaces_git_gutter_and_settings(self) -> None:
        from codeeditor import CodeEditor
        from git_gutter import compute_git_line_changes
        from keybindings import KeybindingsDialog
        from mainwindow import MainWindow
        from project_config import WorkspaceManager

        with tempfile.TemporaryDirectory() as tmpd:
            root = Path(tmpd)
            cfg_home = root / "xdg_cfg"
            repo = root / "repo"
            repo.mkdir()

            # Real git repo diff check
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
            gfile = repo / "main.py"
            gfile.write_text("line1\nline2\nline3\nline4\n", encoding="utf-8")
            subprocess.run(["git", "add", "main.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

            # Modify line 2, delete line 4, add line 5
            gfile.write_text("line1\nline2_mod\nline3\nline5_add\n", encoding="utf-8")
            changes = compute_git_line_changes(gfile)
            self.assertEqual(changes.get(2), "modified")
            self.assertTrue(len(changes) >= 2)

            # CodeEditor gutter paint with git changes
            ed = CodeEditor()
            ed.setPlainText(gfile.read_text(encoding="utf-8"))
            ed.set_git_gutter_changes(changes)
            ed.resize(300, 200)
            ed.line_number_area.repaint()

            # WorkspaceManager persistence
            ws_mgr = WorkspaceManager(root / "workspaces.json")
            ws_mgr.save_workspace(
                "chem-paper",
                root_dir=str(repo),
                tabs=[{"path": str(gfile), "line": 3, "active": True}],
                split_orientation="horizontal",
                terminal_cwd=str(repo),
            )
            self.assertEqual([w["name"] for w in ws_mgr.list_workspaces()], ["chem-paper"])
            self.assertTrue(ws_mgr.rename_workspace("chem-paper", "chem-v2"))
            self.assertEqual(ws_mgr.get_workspace("chem-v2")["tabs"][0]["line"], 3)
            self.assertTrue(ws_mgr.delete_workspace("chem-v2"))
            self.assertEqual(ws_mgr.list_workspaces(), [])

            # MainWindow end-to-end Workspace save/restore + Settings persistence in isolated XDG_CONFIG_HOME
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(cfg_home)}):
                win = MainWindow()
                f_a = repo / "alpha.typ"
                f_b = repo / "beta.py"
                f_a.write_text("= Alpha\nLine 2\nLine 3\n", encoding="utf-8")
                f_b.write_text("x = 1\ny = 2\n", encoding="utf-8")

                win.open_file(str(f_a), line=2)
                self.assertTrue(win.editor._is_typst)
                win.open_file(str(f_b), line=2)
                win.save_workspace("work1")

                # Open another file, then restore workspace
                f_c = repo / "other.txt"
                f_c.write_text("other\n", encoding="utf-8")
                win.open_file(str(f_c))
                self.assertTrue(win.restore_workspace("work1"))
                open_paths = [
                    str(getattr(e, "_file_path", ""))
                    for p in win._all_editor_panes()
                    for e in p.editors()
                ]
                self.assertTrue(any("alpha.typ" in p for p in open_paths))
                self.assertTrue(any("beta.py" in p for p in open_paths))

                # Settings & KeybindingsDialog Feature tab
                kb_dlg = KeybindingsDialog(win, initial_tab=1)
                kb_dlg.chk_typst_watch.setChecked(False)
                kb_dlg.chk_git_gutter.setChecked(False)
                kb_dlg.chk_lsp_enabled.setChecked(False)
                kb_dlg.lsp_override_edits["typst"].setText("tinymist --custom")
                kb_dlg._apply_feature_settings()
                kb_dlg.close()

                saved_json = json.loads((cfg_home / "agemacs" / "settings.json").read_text(encoding="utf-8"))
                self.assertFalse(saved_json["typst_auto_watch"])
                self.assertFalse(saved_json["git_gutter_enabled"])
                self.assertFalse(saved_json["lsp_enabled"])
                self.assertEqual(saved_json["lsp_server_overrides"]["typst"], "tinymist --custom")

                win2 = MainWindow()
                self.assertFalse(win2._typst_auto_watch)
                self.assertFalse(win2._git_gutter_enabled)
                self.assertFalse(win2._lsp_enabled)
                self.assertEqual(win2._lsp_server_overrides["typst"], "tinymist --custom")

                # Cleanly stop watchers/clients
                win._typst_watcher.stop()
                win._stop_all_lsp_clients()
                win2._typst_watcher.stop()
                win2._stop_all_lsp_clients()

    def test_double_click_saved_file_no_nameerror(self) -> None:
        from codeeditor import CodeEditor

        with tempfile.TemporaryDirectory() as tmpd:
            for fname, text, is_tex in [
                ("sample.py", "def alpha():\n    return 42\n", False),
                ("paper.tex", "\\section{Intro}\nHello world\n", True),
            ]:
                fpath = Path(tmpd) / fname
                fpath.write_text(text, encoding="utf-8")

                editor = CodeEditor()
                editor.resize(400, 200)
                editor.setPlainText(text)
                editor._file_path = str(fpath)
                editor._is_tex = is_tex

                synctex_hits: list[tuple[int, int]] = []
                editor.synctex_forward_requested.connect(
                    lambda line, col: synctex_hits.append((line, col))
                )

                pos = QPointF(10.0, 10.0)
                event = QMouseEvent(
                    QEvent.Type.MouseButtonDblClick,
                    pos,
                    pos,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                editor.mouseDoubleClickEvent(event)
                if is_tex:
                    self.assertEqual(len(synctex_hits), 1)
                else:
                    self.assertEqual(synctex_hits, [])
                editor.close()


if __name__ == "__main__":
    unittest.main()
