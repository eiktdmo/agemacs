#!/usr/bin/env python3
"""Quick offscreen safeguard tests for AgyEditor."""

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if "XDG_CONFIG_HOME" not in os.environ:
    _tmp_xdg_cfg = tempfile.mkdtemp(prefix="agemacs_test_cfg_")
    os.environ["XDG_CONFIG_HOME"] = _tmp_xdg_cfg
    atexit.register(shutil.rmtree, _tmp_xdg_cfg, True)
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication

from mainwindow import MainWindow


def run_tests() -> None:
    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    ed = win.editor

    # 1. Mode cycling
    ed.set_mode("emacs")
    assert ed.mode == "emacs"
    ed.toggle_mode()
    assert ed.mode == "vim"
    ed.toggle_mode()
    assert ed.mode == "standard"
    ed.toggle_mode()
    assert ed.mode == "emacs"

    # 2. Rectangle kill & yank
    ed.setPlainText("C  1.0  2.0\nH  3.0  4.0\n")
    ed._mark_pos = 3
    c = ed.textCursor()
    c.setPosition(ed.document().findBlockByNumber(1).position() + 6)
    ed.setTextCursor(c)
    ed._copy_rectangle()
    c.setPosition(0)
    ed.setTextCursor(c)
    ed._yank_rectangle()
    assert ed.toPlainText().startswith("1.0C")

    # 3. Auto-pair
    ed.setPlainText("")
    ed.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_BraceLeft,
            Qt.KeyboardModifier.NoModifier,
            "{",
        )
    )
    assert ed.toPlainText() == "{}"

    # 4. TeX outline & ref check
    ed.setPlainText("\\section{Intro}\n\\label{eq:1}\n\\ref{eq:1}\n")
    win.toggle_tex_outline(True)
    assert win.outline_list.count() == 2
    win.tex_check_refs_cites()

    # 5. Chem XYZ formatting & remote cursor highlight
    ed.setPlainText("2\nwater\nO 0 0 0\nH 1 0 0\n")
    win.format_xyz_columns()
    assert "0.000000" in ed.toPlainText()
    ed.set_remote_cursor("alice", 3, 1)
    assert len(ed._remote_cursor_selections()) == 1

    # 6. Split panes (C-x 2, C-x 0, C-x 3, C-x 1)
    win.split_pane(Qt.Orientation.Vertical)
    assert len(win.panes) == 2
    win.close_current_pane()
    assert len(win.panes) == 1
    win.split_pane(Qt.Orientation.Horizontal)
    assert len(win.panes) == 2
    win.close_other_panes()
    assert len(win.panes) == 1

    # 7. Pane title & per-pane tabs
    import tempfile

    with tempfile.TemporaryDirectory() as tmpd:
        f1 = Path(tmpd) / "alpha.md"
        f2 = Path(tmpd) / "beta.tex"
        f1.write_text("# Alpha\n", encoding="utf-8")
        f2.write_text("\\section{Beta}\n", encoding="utf-8")

        win.new_file()
        win.open_file(str(f1))
        pane = win._active_pane()
        assert pane.title_label.text().startswith("alpha.md")
        assert pane.tab_bar.count() == 1

        win.open_file(str(f2))
        assert pane.tab_bar.count() == 2
        assert pane.title_label.text().startswith("beta.tex")

        # Re-opening f1 switches to existing tab instead of duplicating
        win.open_file(str(f1))
        assert pane.tab_bar.count() == 2
        assert pane.title_label.text().startswith("alpha.md")

        # Tab cycling & closing
        win.next_tab()
        assert pane.title_label.text().startswith("beta.tex")
        win.close_tab(pane.tab_bar.currentIndex())
        assert pane.tab_bar.count() == 1
        assert pane.title_label.text().startswith("alpha.md")

    # 8. Vim Visual Block (Ctrl+V): selection highlight, block delete, and multi-line insert (I)
    ed = win.editor
    ed.set_mode("vim")
    ed.setPlainText("abcde\n12345\nvwxyz\n")
    c = ed.textCursor()
    c.setPosition(1)  # col 1 on line 0 ('b')
    ed.setTextCursor(c)
    ed.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_V,
            Qt.KeyboardModifier.ControlModifier,
            "",
        )
    )
    assert ed._vim_state == "VISUAL_BLOCK"
    ed.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_J, Qt.KeyboardModifier.NoModifier, "j"
        )
    )
    ed.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_L, Qt.KeyboardModifier.NoModifier, "l"
        )
    )
    assert ed._rect_selection_bounds == (0, 1, 1, 3)
    assert len(ed._rect_selections()) == 2
    ed.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_D, Qt.KeyboardModifier.NoModifier, "d"
        )
    )
    assert ed._vim_state == "NORMAL"
    assert ed.toPlainText() == "ade\n145\nvwxyz\n"
    assert ed._vim_register == "bc\n23"

    # Multi-line insert with I ... Esc
    c = ed.textCursor()
    c.setPosition(0)
    ed.setTextCursor(c)
    ed.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_V,
            Qt.KeyboardModifier.ControlModifier,
            "",
        )
    )
    ed.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_J, Qt.KeyboardModifier.NoModifier, "j"
        )
    )
    ed.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_J, Qt.KeyboardModifier.NoModifier, "j"
        )
    )
    ed.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_I,
            Qt.KeyboardModifier.ShiftModifier,
            "I",
        )
    )
    assert ed._vim_state == "INSERT"
    ed.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_NumberSign,
            Qt.KeyboardModifier.NoModifier,
            "#",
        )
    )
    ed.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_Escape,
            Qt.KeyboardModifier.NoModifier,
            "",
        )
    )
    assert ed._vim_state == "NORMAL"
    assert ed.toPlainText() == "#ade\n#145\n#vwxyz\n"

    # 9. PDF preview updates when switching to a document with a compiled PDF,
    #    and C-x 0 (close_current_pane) closes the PDF pane
    win._current_pdf_path = Path("/tmp/stale.pdf")
    win.pdf_preview.show()
    win.close_current_pane()
    assert win.pdf_preview.isHidden() is True

    # 10. Menu actions remain enabled for mouse access in Emacs & Vim modes
    for m in ("emacs", "vim", "standard"):
        win.editor.set_mode(m)
        assert win.act_new.isEnabled()
        assert win.act_open.isEnabled()
        assert win.act_save.isEnabled()
        assert win.act_find.isEnabled()

    # 11. Ctrl+Enter converts .md even when PDF pane is open
    with tempfile.TemporaryDirectory() as tmpd:
        md_file = Path(tmpd) / "notes.md"
        md_file.write_text("# Classroom Notes\n", encoding="utf-8")
        win.open_file(str(md_file))
        win.pdf_preview.show()
        ev_enter = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_Return,
            Qt.KeyboardModifier.ControlModifier,
            "",
        )
        assert win.eventFilter(win.editor, ev_enter) is True
        assert win.md_preview.isHidden() is False
        assert win.pdf_preview.isHidden() is True
        win.toggle_markdown_preview(False)

    # 12. Ctrl+Tab cycles tabs in active pane; Ctrl+Shift+Tab switches panes
    pane = win._active_pane()
    for e in pane.editors():
        e.document().setModified(False)
    while pane.tab_bar.count() > 1:
        win.close_tab(0)
    win.close_tab(0)  # reset single tab to clean Untitled
    with tempfile.TemporaryDirectory() as tmpd:
        t1 = Path(tmpd) / "one.txt"
        t2 = Path(tmpd) / "two.txt"
        t1.write_text("one", encoding="utf-8")
        t2.write_text("two", encoding="utf-8")
        win.open_file(str(t1))
        win.open_file(str(t2))
        assert pane.tab_bar.count() == 2
        assert pane.title_label.text().startswith("two.txt")
        ev_ctab = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_Tab,
            Qt.KeyboardModifier.ControlModifier,
            "",
        )
        assert win.eventFilter(win.editor, ev_ctab) is True
        assert pane.title_label.text().startswith("one.txt")

        win.split_pane(Qt.Orientation.Horizontal)
        assert len(win.panes) == 2
        # Cycling tabs in pane 0 while in double-pane mode must keep both panes open
        win.editor = pane.current_editor()
        pane.current_editor().setFocus()
        assert win.eventFilter(win.editor, ev_ctab) is True
        assert len(win.panes) == 2
        assert len(win._all_editor_panes()) == 2
        ev_cstab = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_Backtab,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
            "",
        )
        assert win.eventFilter(win.editor, ev_cstab) is True
        assert len(win.panes) == 2
        win.close_other_panes()

    # 13. Companion IPC & multi-file CLI parser
    from chem_tools import find_agymolden_command
    from editor import parse_args

    assert win._companion_server.isListening()
    assert find_agymolden_command() is not None
    parsed = parse_args(["job.inp", "job.out", "--line", "5"])
    assert parsed.files == ["job.inp", "job.out"] and parsed.line == 5

    # 14. Compiling/previewing consolidates side-by-side panes to tabs & gives visual pane half window;
    #     splitting source pane horizontally (top/bottom) maintains full visual pane
    with tempfile.TemporaryDirectory() as tmpd:
        s1 = Path(tmpd) / "main.md"
        s2 = Path(tmpd) / "aux.txt"
        s1.write_text("# Main Doc\n", encoding="utf-8")
        s2.write_text("Aux notes\n", encoding="utf-8")
        pane0 = win._active_pane()
        for e in pane0.editors():
            e.document().setModified(False)
        while pane0.tab_bar.count() > 1:
            win.close_tab(0)
        win.close_tab(0)
        win.open_file(str(s1))
        win.split_pane(Qt.Orientation.Horizontal)
        assert len(win.panes) == 2
        win.open_file(str(s2))
        # Focus pane0 and trigger preview compilation (Ctrl+Enter)
        win.editor = pane0.current_editor()
        win.toggle_markdown_preview(True)
        assert len(win.panes) == 1
        assert pane0.tab_bar.count() == 2
        assert not win.md_preview.isHidden()
        sizes = win.splitter.sizes()
        ed_sz = sizes[win.splitter.indexOf(win.editor_splitter)]
        md_sz = sizes[win.splitter.indexOf(win.md_preview)]
        assert ed_sz > 0 and abs(ed_sz - md_sz) <= 2

        # Divide source pane horizontally (top/bottom) while keeping full visual pane
        win.split_pane(Qt.Orientation.Vertical)
        assert len(win.panes) == 2
        assert not win.md_preview.isHidden()
        sizes_after = win.splitter.sizes()
        ed_after = sizes_after[win.splitter.indexOf(win.editor_splitter)]
        md_after = sizes_after[win.splitter.indexOf(win.md_preview)]
        assert md_after > 0 and abs(ed_after - md_after) <= 2
        win.close_current_pane()
        assert len(win.panes) == 1
        win.toggle_markdown_preview(False)

        # Also test with LaTeX PDF preview + opening terminal console on source pane + C-x 0 closing PDF
        from PyQt6.QtGui import QPixmap

        win.pdf_preview.show()
        win._current_pdf_path = Path(tmpd) / "main.pdf"
        win._pdf_pixmaps = [QPixmap(100, 100)]
        win._set_preview_half_window(win.pdf_preview)
        win.open_terminal_pane()
        assert not win.pdf_preview.isHidden()
        assert len(win._pdf_pixmaps) == 1
        assert win.editor_splitter.orientation() == Qt.Orientation.Vertical
        p_sizes = win.splitter.sizes()
        assert p_sizes[win.splitter.indexOf(win.pdf_preview)] > 0
        assert (
            abs(
                p_sizes[win.splitter.indexOf(win.editor_splitter)]
                - p_sizes[win.splitter.indexOf(win.pdf_preview)]
            )
            <= 2
        )
        # First C-x 0 closes terminal pane; second C-x 0 closes PDF pane
        win.close_current_pane()
        assert not win.pdf_preview.isHidden()
        win.close_current_pane()
        assert win.pdf_preview.isHidden()

    # 15. Lightweight live spellchecker & click-to-fix replacement
    from highlighter import SPELL_CHECKER, find_misspelled_spans

    assert SPELL_CHECKER.is_misspelled("teh") is True
    assert "the" in SPELL_CHECKER.suggest("teh")
    assert "The" in SPELL_CHECKER.suggest("Teh")
    assert SPELL_CHECKER.is_misspelled("Hamiltonian") is False
    # LaTeX commands and math spans are skipped
    spans = find_misspelled_spans("\\section{Teh} $x_1$ normal text")
    assert len(spans) == 1 and spans[0][2] == "Teh"
    ed = win.editor
    ed.setPlainText("Teh quantum state")
    c = ed.textCursor()
    c.setPosition(1)
    hit = ed._misspelled_at_cursor(c)
    assert hit == (0, 3, "Teh")
    ed._replace_span(hit[0], hit[1], "The")
    assert ed.toPlainText() == "The quantum state"

    # Spanish & Portuguese dictionaries
    assert SPELL_CHECKER.is_misspelled("química") is False
    assert SPELL_CHECKER.is_misspelled("español") is False
    assert SPELL_CHECKER.is_misspelled("coração") is False
    assert SPELL_CHECKER.is_misspelled("informação") is False
    assert "canción" in SPELL_CHECKER.suggest("cancion")
    assert "não" in SPELL_CHECKER.suggest("nao")
    win.set_spellcheck_language("es")
    assert SPELL_CHECKER.is_misspelled("química") is False
    win.set_spellcheck_language("pt")
    assert SPELL_CHECKER.is_misspelled("coração") is False
    win.set_spellcheck_language("all")

    # Hover spellcheck toggle & timeout popup
    assert ed._spell_hover_enabled is True
    win.toggle_spell_hover(False)
    assert ed._spell_hover_enabled is False
    win.toggle_spell_hover(True)
    assert ed._spell_hover_enabled is True

    # 16. Computational chemistry toolkit (linter, geometry extractor, thermochem summary, unit converter, outline)
    from chem_tools import (
        convert_energy_units,
        extract_final_geometry_xyz,
        find_chem_outline_items,
        lint_chem_input,
        parse_chem_output,
    )

    assert (
        len(lint_chem_input("! B3LYP def2-SVP\n* xyz 0 1\nH 0 0 0\n", ext=".inp")) >= 1
    )  # missing closing *
    assert (
        lint_chem_input("! B3LYP def2-SVP\n* xyz 0 1\nH 0 0 0\n*\n", ext=".inp") == []
    )
    assert (
        len(lint_chem_input("#p B3LYP/6-31G Opt\n\nTitle\n\n0 1\nH 0 0 0", ext=".gjf"))
        >= 1
    )  # missing trailing blank line
    assert (
        lint_chem_input("#p B3LYP/6-31G Opt\n\nTitle\n\n0 1\nH 0 0 0\n\n", ext=".gjf")
        == []
    )

    orca_out = (
        "CARTESIAN COORDINATES (ANGSTROEM)\n"
        "---------------------------------\n"
        "  O   0.000000   0.000000   0.000000\n"
        "  H   0.000000   0.757000   0.586000\n"
        "---------------------------------\n"
        "FINAL SINGLE POINT ENERGY     -76.38451234\n"
        "Zero point energy                ...      0.021345 Eh\n"
        "Total Enthalpy                   ...    -76.359000 Eh\n"
        "Final Gibbs free energy          ...    -76.380123 Eh\n"
        "VIBRATIONAL FREQUENCIES\n"
        "   6:  -42.50 cm**-1 ***imaginary mode***\n"
        "   7: 1620.10 cm**-1\n"
        "ORCA TERMINATED NORMALLY\n"
    )
    xyz = extract_final_geometry_xyz(orca_out)
    assert xyz is not None and xyz.startswith("2\n") and "0.757000" in xyz
    parsed_out = parse_chem_output(orca_out)
    assert parsed_out["last_energy"] == "-76.38451234"
    assert parsed_out["normal_termination"] is True
    assert len(parsed_out["imaginary"]) == 1
    assert "\\begin{tabular}" in parsed_out["latex_table"]
    assert "| Property | Value |" in parsed_out["markdown_table"]

    conv = convert_energy_units(1.0, "Eh")
    assert abs(conv["kcal/mol"] - 627.509474) < 1e-4
    assert abs(conv["eV"] - 27.211386) < 1e-4

    ed.setPlainText(orca_out)
    win._refresh_outline()
    assert (
        win.outline_list.count() == len(find_chem_outline_items(orca_out))
        and win.outline_list.count() >= 3
    )

    # 17. Chemistry format highlighters (.gjf, .pdb, .cif, .mol2, .molden, .bib), formula & TeX engine/assist
    from chem_tools import compute_molecular_formula

    for ext in (".gjf", ".pdb", ".cif", ".mol2", ".molden", ".bib"):
        ed.highlighter.set_extension(ext)
        assert len(ed.highlighter.rules) >= 2
    assert compute_molecular_formula("3\nwater\nO 0 0 0\nH 1 0 0\nH 0 1 0\n") == (
        3,
        "H2O",
    )
    assert compute_molecular_formula(
        "6\nbenzene\nC 0 0 0\nC 1 0 0\nH 0 1 0\nH 1 1 0\nH 2 0 0\nH 0 2 0\n"
    ) == (6, "C2H4")

    win.set_tex_engine("xelatex")
    assert win._tex_engine == "xelatex"
    win.set_tex_engine("pdflatex")

    # TeX \begin{env} auto-close works in Standard mode too
    ed._is_tex = True
    ed.set_mode("standard")
    ed.setPlainText("\\begin{equation}")
    c = ed.textCursor()
    c.movePosition(c.MoveOperation.End)
    ed.setTextCursor(c)
    ed.keyPressEvent(
        QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_Return,
            Qt.KeyboardModifier.NoModifier,
            "\r",
        )
    )
    assert "\\end{equation}" in ed.toPlainText()

    # 18. Relative energy & Boltzmann table, XYZ trajectory splitter, ghost-atom toggle, SLURM linter, folding & warnings
    from chem_tools import (
        build_relative_energy_table,
        split_xyz_frames,
        toggle_ghost_atoms_text,
    )

    rel = build_relative_energy_table(
        [
            ("conf_a", "FINAL SINGLE POINT ENERGY -100.0000\n"),
            ("conf_b", "FINAL SINGLE POINT ENERGY -99.9985\n"),
        ]
    )
    assert len(rel["rows"]) == 2
    assert rel["rows"][0][2] == "0.00"
    assert (
        abs(
            float(rel["rows"][0][4].rstrip("%"))
            + float(rel["rows"][1][4].rstrip("%"))
            - 100.0
        )
        < 0.2
    )
    assert "\\begin{tabular}" in rel["latex_table"]

    traj = "2\nframe 1\nO 0 0 0\nH 1 0 0\n2\nframe 2\nO 0 0 0\nH 1.1 0 0\n"
    frames = split_xyz_frames(traj)
    assert len(frames) == 2 and "frame 2" in frames[-1]

    g_on = toggle_ghost_atoms_text("C 0.0 0.0 0.0\nH 1.0 0.0 0.0\n")
    assert "C-Bq" in g_on and "H-Bq" in g_on
    assert "C-Bq" not in toggle_ghost_atoms_text(g_on)

    with tempfile.TemporaryDirectory() as tmpd:
        inp_p = Path(tmpd) / "job.inp"
        inp_p.write_text(
            "! B3LYP def2-SVP\n%pal nprocs 8 end\n* xyz 0 1\nH 0 0 0\n*\n",
            encoding="utf-8",
        )
        slurm_txt = "#!/bin/bash\n#SBATCH --cpus-per-task=4\n#SBATCH --mem=8G\norca job.inp > job.out\n"
        issues = lint_chem_input(slurm_txt, ext=".slurm", base_dir=Path(tmpd))
        assert any("CPU mismatch" in msg for _, msg in issues)

    for ext in (".sh", ".slurm", ".poscar", ".incar", ".pwin"):
        ed.highlighter.set_extension(ext)
        assert len(ed.highlighter.rules) >= 2

    ed.highlighter.set_extension(".tex")
    ed.setPlainText("\\begin{equation}\n  E = mc^2\n\\end{equation}\nNext line\n")
    c = ed.textCursor()
    c.setPosition(0)
    ed.setTextCursor(c)
    assert ed.toggle_fold_current_block() is True
    assert ed.document().findBlockByNumber(1).isVisible() is False
    assert ed.toggle_fold_current_block() is True
    assert ed.document().findBlockByNumber(1).isVisible() is True

    win.toggle_tex_log_panel(False, remember=False)
    win._on_tex_compile_done(
        Path("/tmp/fake.tex"),
        0,
        "Overfull \\hbox (5.2pt too wide) in paragraph at lines 10--12\n",
    )
    assert win.tex_log_list.isHidden() and win.tex_log_list.count() == 1
    win.toggle_tex_log_panel(True, remember=False)
    assert not win.tex_log_list.isHidden() and win.act_tex_log.isChecked()
    win._on_tex_compile_done(
        Path("/tmp/fake.tex"),
        0,
        "Overfull \\hbox (5.2pt too wide) in paragraph at lines 10--12\n",
    )
    assert not win.tex_log_list.isHidden() and win.tex_log_list.count() == 1
    win.toggle_tex_log_panel(False, remember=False)
    assert win.tex_log_list.isHidden() and not win.act_tex_log.isChecked()

    # 19. Keybindings Map, Emacs/Vim conflict detection & alternative suggestions
    from keybindings import (
        KeybindingsDialog,
        check_keybinding_conflict,
        suggest_alternative,
    )

    _, reason_s = check_keybinding_conflict("Ctrl+S", mode="emacs")
    assert reason_s is not None and "Emacs" in reason_s
    _, reason_v = check_keybinding_conflict("Ctrl+V", mode="vim")
    assert reason_v is not None and "Vim" in reason_v
    alt = suggest_alternative("Ctrl+S", {"Ctrl+S"}, mode="all")
    assert check_keybinding_conflict(alt, mode="all")[1] is None
    dlg = KeybindingsDialog(win)
    assert dlg.table.rowCount() >= 20
    # Ensure no two registered actions share the same default shortcut
    defaults = [e["default"] for e in win._keybinding_registry if e["default"]]
    assert len(defaults) == len(set(defaults))
    orig_kb = dict(win._custom_keybindings)
    win._custom_keybindings["file.save"] = alt
    win._apply_all_keybindings()
    assert win.act_save.shortcut().toString() == alt
    win._custom_keybindings = orig_kb
    win._apply_all_keybindings()

    # 20. Double-click on visual preview / PDF jumps to source document in the other pane (or opens tab)
    with tempfile.TemporaryDirectory() as tmpd:
        md_p = Path(tmpd) / "guide.md"
        md_p.write_text("# Title\n\nTarget paragraph here\n", encoding="utf-8")
        win.open_file(str(md_p))
        win.toggle_visual_mode(True)
        assert win.editor_splitter.isHidden() is True
        win._ensure_source_pane_for_visual_jump(md_p, line_num=3)
        assert win.editor_splitter.isHidden() is False
        assert win.current_file.resolve() == md_p.resolve()
        assert win.editor.textCursor().blockNumber() + 1 == 3
        win.toggle_markdown_preview(False)

        tex_p = Path(tmpd) / "paper.tex"
        pdf_p = Path(tmpd) / "paper.pdf"
        tex_p.write_text(
            "\\documentclass{article}\n\\begin{document}\nHello\n\\end{document}\n",
            encoding="utf-8",
        )
        pdf_p.write_bytes(b"%PDF-1.4\n")
        win._current_pdf_path = pdf_p
        win.pdf_preview.show()
        win._on_pdf_double_clicked(1, 0.5, 0.5)
        assert win.current_file.resolve() == tex_p.resolve()
        win.pdf_preview.hide()

        # 21. Saving with Vim :w preserves cursor position (file_watcher self-save does not reset cursor)
        win.editor.set_mode("vim")
        win.open_file(str(md_p))
        c = win.editor.textCursor()
        c.setPosition(len(win.editor.toPlainText()) - 2)
        win.editor.setTextCursor(c)
        saved_pos = win.editor.textCursor().position()
        assert saved_pos > 5
        win.editor._execute_vim_command("w")
        win._on_external_file_changed(str(md_p))
        assert win.editor.textCursor().position() == saved_pos

        # 22. Context menu intuitive ordering (Spellcheck -> Standard Edit -> Contextual Tools)
        win.editor.setPlainText("Teh equation $E=mc^2$")
        win.editor._is_tex = True
        c = win.editor.textCursor()
        c.setPosition(0)
        c.setPosition(3, c.MoveMode.KeepAnchor)
        win.editor.setTextCursor(c)
        from PyQt6.QtCore import QPoint

        ctx_menu = win.editor.build_context_menu(QPoint(2, 2))
        labels = [
            a.text().replace("&", "") for a in ctx_menu.actions() if not a.isSeparator()
        ]
        assert labels[0].startswith("✓  The")
        assert "Preview Selection (LaTeX)" in labels
        assert "Jump to PDF Page (SyncTeX)" in labels
        sel_all_idx = next(i for i, l in enumerate(labels) if "Select All" in l)
        assert labels.index("Preview Selection (LaTeX)") > sel_all_idx

        # 23. Opening terminal (F12) on right pane in 2-pane split preserves pane widths
        win.close_other_panes()
        win.split_pane(Qt.Orientation.Horizontal)
        assert len(win.panes) == 2
        win.editor_splitter.setSizes([450, 450])
        before_widths = win.editor_splitter.sizes()
        win.editor = win.panes[1]
        win.open_terminal_pane()
        after_widths = win.editor_splitter.sizes()
        assert after_widths == before_widths
        win.close_other_panes()

        # 24. Fuzzy Command Palette & PdfViewerPane extraction
        from command_palette import CommandPaletteDialog, fuzzy_match
        from pdf_pane import PdfViewerPane

        assert isinstance(win.pdf_preview, PdfViewerPane)
        ok, score_sub = fuzzy_match("comp", "TeX: Compile & View PDF")
        assert ok and score_sub > 0
        ok_no, _ = fuzzy_match("zzzz", "TeX: Compile & View PDF")
        assert not ok_no
        ran = []
        dlg = CommandPaletteDialog(
            [("Test Cmd", "Ctrl+T", "View", lambda: ran.append(1))], win
        )
        dlg._refresh("tst")
        assert dlg.list_widget.count() == 1
        dlg._execute_item(dlg.list_widget.currentItem())
        assert ran == [1]

        # 25. Project-local \cite / \ref completion across subdirectories
        sub = Path(tmpd) / "refs"
        sub.mkdir()
        (sub / "paper.bib").write_text(
            "@article{einstein1905,\n  title={Relativity}\n}\n", encoding="utf-8"
        )
        (sub / "sec1.tex").write_text(
            "\\section{Intro}\\label{eq:rel}\n", encoding="utf-8"
        )
        win.editor._tex_dir = tmpd
        win.editor._is_tex = True
        win.editor.setPlainText("\\citep{alpha, ein")
        c = win.editor.textCursor()
        c.movePosition(c.MoveOperation.End)
        win.editor.setTextCursor(c)
        ev = QKeyEvent(
            QKeyEvent.Type.KeyPress, Qt.Key.Key_N, Qt.KeyboardModifier.NoModifier, "n"
        )
        win.editor._handle_tex_assist(ev)
        assert "einstein1905" in win.editor._completer.model().stringList()
        win.editor.setPlainText("\\eqref{eq:")
        c = win.editor.textCursor()
        c.movePosition(c.MoveOperation.End)
        win.editor.setTextCursor(c)
        win.editor._handle_tex_assist(ev)
        assert "eq:rel" in win.editor._completer.model().stringList()

        # 26. mtime cache for \cite/\ref, LivePreviewMixin, and lazy PDF page scaling
        assert (str(sub / "paper.bib"), "bib") in win.editor._tex_index_cache
        assert (str(sub / "sec1.tex"), "tex") in win.editor._tex_index_cache
        win.editor.setPlainText("# Title\n\nHello **world**")
        win.current_file = Path(tmpd) / "note.md"
        win.toggle_markdown_preview(True)
        assert "Title" in win.md_preview.toPlainText()
        win.toggle_markdown_preview(False)
        win.pdf_preview.pixmaps = [QPixmap(400, 600) for _ in range(10)]
        win.pdf_preview.resize(400, 300)
        win.pdf_preview.render_pages()
        scaled_count = sum(
            1
            for i in range(1, win.pdf_preview.pdf_layout.count())
            if getattr(win.pdf_preview.pdf_layout.itemAt(i).widget(), "_scaled_w", 0)
            > 0
        )
        assert 1 <= scaled_count < 10

        # 27. TexToolsMixin, Symbol Jump (Ctrl+Shift+O), Async find_in_project, In-memory PDF backend
        from tex_tools import TexToolsMixin
        from command_palette import extract_document_symbols
        from pdf_pane import _render_pdf_in_memory, has_pdf_backend
        from PyQt6.QtGui import QImage
        import types

        assert isinstance(win, TexToolsMixin)
        assert win.act_symbol_outline.shortcut().toString() == "Ctrl+Shift+O"

        tex_syms = extract_document_symbols(
            "\\section{Intro}\n\\begin{frame}{Slide 1}\n", ".tex"
        )
        assert tex_syms == [(1, "Intro", "section"), (2, "Slide 1", "frame")]
        md_syms = extract_document_symbols("# Top\n## Sub\n", ".md")
        assert md_syms == [(1, "Top", "H1"), (2, "Sub", "H2")]
        py_syms = extract_document_symbols(
            "class Foo:\n    def bar(self):\n        pass\n", ".py"
        )
        assert py_syms == [(1, "Foo", "class"), (2, "  bar", "def")]

        win.current_file = Path(tmpd) / "demo.py"
        win.editor.setPlainText("class Foo:\n    def bar(self):\n        pass\n")
        sym_cmds = win._build_symbol_commands()
        assert len(sym_cmds) == 2
        sym_cmds[1][3]()  # jump to '  bar' on line 2
        assert win.editor.textCursor().blockNumber() + 1 == 2

        # Async find_in_project
        win._start_project_search(Path(tmpd), "einstein1905")
        assert win._project_search_worker is not None
        win._project_search_worker.wait(3000)
        app.processEvents()
        assert win.tex_log_list.count() >= 1
        assert "paper.bib" in win.tex_log_list.item(0).text()

        # In-memory PDF backend (mocked PyMuPDF / fitz)
        fake_pix = types.SimpleNamespace(
            width=4, height=4, stride=16, samples=bytes([255] * 64)
        )
        fake_page = types.SimpleNamespace(
            get_pixmap=lambda matrix=None, alpha=True: fake_pix
        )

        class _FakeDoc:
            def __iter__(self):
                return iter([fake_page])

            def close(self):
                pass

        fake_fitz = types.SimpleNamespace(
            Matrix=lambda sx, sy: (sx, sy),
            open=lambda path: _FakeDoc(),
        )
        orig_fitz = sys.modules.get("fitz")
        sys.modules["fitz"] = fake_fitz
        try:
            assert has_pdf_backend() is True
            imgs = _render_pdf_in_memory(Path(tmpd) / "dummy.pdf", 144)
            assert (
                isinstance(imgs, list)
                and len(imgs) == 1
                and isinstance(imgs[0], QImage)
            )
        finally:
            if orig_fitz is None:
                sys.modules.pop("fitz", None)
            else:
                sys.modules["fitz"] = orig_fitz

        # 28. Usability & layout: single menu row, pinned PDF toolbar, EditorPane buttons, Wrap Selection submenu, modeline visibility
        from editor_widgets import EditorPane, FindBar, Minibuffer

        assert isinstance(win.find_bar, FindBar)
        assert isinstance(win.minibuffer, Minibuffer)
        # Single top row: the menu bar is the only toolbar-like row
        from PyQt6.QtWidgets import QToolBar

        assert not [t for t in win.findChildren(QToolBar) if t.parent() is win]

        # Zen mode hides and restores the menu bar
        win.toggle_zen_mode(True)
        assert win.menuBar().isHidden() is True
        win.toggle_zen_mode(False)
        assert win.menuBar().isHidden() is False

        # Pinned PDF toolbar stays at top and updates zoom_label
        win.pdf_preview.zoom(0.0)
        win.pdf_preview.zoom(1.18)
        assert win.pdf_preview.zoom_label.text() == "118%"
        win.pdf_preview.zoom(0.0)
        assert win.pdf_preview.zoom_label.text() == "100%"
        assert win.pdf_preview._toolbar_widget.pos().y() == 0

        # EditorPane split/close buttons work
        win.close_other_panes()
        pane = win._active_pane()
        assert isinstance(pane, EditorPane)
        pane.btn_split_h.click()
        assert len(win.panes) == 2
        win._active_pane().btn_close_pane.click()
        assert len(win.panes) == 1

        # emacs_modeline hidden in standard mode, visible in emacs/vim
        win.editor.set_mode("standard")
        assert win.emacs_modeline.isHidden() is True
        win.editor.set_mode("emacs")
        assert win.emacs_modeline.isHidden() is False

        # TeX Wrap Selection submenu exists (under TeX or its Insert & Format submenu)
        tex_actions = [a for a in win.menuBar().actions() if "TeX" in a.text()]

        def _all_menu_texts(m):
            out = []
            for a in m.actions():
                out.append(a.text())
                if a.menu() is not None:
                    out.extend(_all_menu_texts(a.menu()))
            return out

        assert tex_actions and any(
            "Wrap Selection" in t for t in _all_menu_texts(tex_actions[0].menu())
        )

        # 29. KeyModesMixin, Edit menu basics, Tools/Help menus, toolbar context, PDF page_label
        from keymodes import KeyModesMixin

        assert isinstance(win.editor, KeyModesMixin)

        top_menus = [a.text().replace("&", "") for a in win.menuBar().actions()]
        assert "Tools" in top_menus and "Help" in top_menus
        assert "Mode" not in top_menus and "Collab" not in top_menus

        edit_menu = next(
            a.menu() for a in win.menuBar().actions() if "Edit" in a.text()
        )
        edit_labels = [
            a.text().replace("&", "")
            for a in edit_menu.actions()
            if not a.isSeparator()
        ]
        for req in ("Undo", "Redo", "Cut", "Copy", "Paste", "Select All"):
            assert req in edit_labels

        win.current_file = Path(tmpd) / "script.py"
        win._update_title()
        assert win.act_tex_compile.text().replace("&", "") == "Run Script"
        assert win.act_toggle_pdf.isEnabled() is False
        assert win.act_eq_prev.isEnabled() is False

        win.current_file = Path(tmpd) / "readme.md"
        win._update_title()
        assert win.act_tex_compile.text().replace("&", "") == "Preview"

        win.current_file = Path(tmpd) / "paper.tex"
        win._update_title()
        assert win.act_tex_compile.text().startswith("&Compile")
        assert win.act_toggle_pdf.isEnabled() is True
        assert win.act_eq_prev.isEnabled() is True

        assert win.pdf_preview.page_label.text() == "Page 1 / 10"

        # 30. Remember font size & PDF zoom, Vim C-w divided-section priority, and :q panel-close
        # 30a. Font size & PDF zoom persistence (using temp prefs file)
        prefs_file = Path(tmpd) / "settings.json"
        orig_prefs_path = win._prefs_path
        win._prefs_path = lambda: prefs_file
        try:
            orig_sz = win.editor.font().pointSize()
            win.adjust_font_size(4)
            target_sz = win.editor.font().pointSize()
            win._pdf_zoom = 1.5
            from PyQt6.QtGui import QCloseEvent

            ev_close = QCloseEvent()
            win.closeEvent(ev_close)
            assert ev_close.isAccepted()
            win.adjust_font_size(-4)
            win._pdf_zoom = 1.0
            win.load_preferences()
            assert win.editor.font().pointSize() == target_sz
            assert abs(win._pdf_zoom - 1.5) < 0.01
            assert win.pdf_preview.zoom_label.text() == "150%"
            # Restore original font size
            win.adjust_font_size(orig_sz - win.editor.font().pointSize())
        finally:
            win._prefs_path = orig_prefs_path
            if not win._companion_server.isListening():
                win._start_companion_ipc()

        # 30b. Vim C-w movement into divided section: Diagram 1 (1 | 2/3 -> l goes to 2)
        win.close_other_panes()
        ed1 = win.editor
        win.split_pane(Qt.Orientation.Horizontal)
        ed2 = win.editor
        win.split_pane(Qt.Orientation.Vertical)
        ed3 = win.editor
        assert len(win.panes) == 3
        win.editor = ed1
        ed1.setFocus()
        win.focus_pane_direction("l")
        assert win.editor is ed2

        # Diagram 2 (1 / 2|3 -> j goes to 2)
        win.close_other_panes()
        ed1 = win.editor
        win.split_pane(Qt.Orientation.Vertical)
        ed2 = win.editor
        win.split_pane(Qt.Orientation.Horizontal)
        ed3 = win.editor
        assert len(win.panes) == 3
        win.editor = ed1
        ed1.setFocus()
        win.focus_pane_direction("j")
        assert win.editor is ed2

        # 30c. Vim :q closes active pane first, and only closes window when 1 pane left
        win.editor.set_mode("vim")
        closed_win = []
        orig_close = win.close
        win.close = lambda: closed_win.append(1) or True
        try:
            win.editor._execute_vim_command("q")
            assert len(win.panes) == 2 and closed_win == []
            win.editor._execute_vim_command("q")
            assert len(win.panes) == 1 and closed_win == []
            win.editor._execute_vim_command("q")
            assert closed_win == [1]
        finally:
            win.close = orig_close

        # 31. Audit safeguards: packaging, missing-LaTeX guard, theme cohesion, user-config prefs, doctor deps
        # 31a. pyproject.toml py-modules includes every runtime top-level .py module (esp. collab_project)
        import re

        repo_root = Path(__file__).resolve().parent
        pyproject_txt = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
        try:
            import tomllib

            pyproject_data = tomllib.loads(pyproject_txt)
            py_modules = set(pyproject_data["tool"]["setuptools"]["py-modules"])
            deps = pyproject_data["project"]["dependencies"]
        except ImportError:
            m_mods = re.search(r"py-modules\s*=\s*\[(.*?)\]", pyproject_txt, re.DOTALL)
            m_deps = re.search(
                r"dependencies\s*=\s*\[(.*?)\]", pyproject_txt, re.DOTALL
            )
            py_modules = (
                set(re.findall(r'"([^"]+)"', m_mods.group(1))) if m_mods else set()
            )
            deps = re.findall(r'"([^"]+)"', m_deps.group(1)) if m_deps else []
        assert "collab_project" in py_modules
        runtime_mods = {
            p.stem for p in repo_root.glob("*.py") if p.name != "test_agemacs.py"
        }
        missing_from_pkg = runtime_mods - py_modules
        assert not missing_from_pkg, (
            f"Modules missing from pyproject.toml py-modules: {missing_from_pkg}"
        )
        assert "pypdfium2>=4.0" in deps

        # 31b. tex_compile_and_view gracefully invites 1-click LaTeX install when pdflatex is missing
        import shutil
        from PyQt6.QtWidgets import QMessageBox

        tex_tmp = Path(tmpd) / "missing_tex.tex"
        tex_tmp.write_text(
            "\\documentclass{article}\n\\begin{document}\nHi\n\\end{document}\n",
            encoding="utf-8",
        )
        win.open_file(str(tex_tmp))
        prompted = []
        orig_which = shutil.which
        orig_prompt = win._prompt_install_latex
        shutil.which = lambda _cmd: None
        win._prompt_install_latex = lambda eng: prompted.append(eng)
        try:
            win.tex_compile_and_view()
            assert prompted == ["pdflatex"]
        finally:
            shutil.which = orig_which
            win._prompt_install_latex = orig_prompt

        # 31c. Theme-aware syntax highlighting, CommandPaletteDialog, PdfViewerPane, and all 7 themes
        from command_palette import CommandPaletteDialog

        win.set_theme("dark")
        dark_kw = next(
            f.foreground().color().name() for _, f in win.editor.highlighter.rules
        )
        win.set_theme("light")
        light_kw = next(
            f.foreground().color().name() for _, f in win.editor.highlighter.rules
        )
        assert dark_kw != light_kw

        pal_light = CommandPaletteDialog([("Test", "", "Cat", lambda: None)], win)
        assert "#ffffff" in pal_light.styleSheet()
        pal_light.close()
        pal_light.deleteLater()
        app.processEvents()

        from PyQt6.QtGui import QPalette
        from PyQt6.QtWidgets import QFileDialog, QSplitter, QToolButton

        for th in (
            "light",
            "dark",
            "high_contrast",
            "dracula",
            "nord",
            "solarized_dark",
            "gruvbox_dark",
        ):
            win.set_theme(th)
            assert win._theme == th
            assert "QPushButton" in win.pdf_preview._toolbar_widget.styleSheet()
            assert "QToolButton { background-color:" in win.styleSheet()
            assert "QLineEdit QToolButton" in win.styleSheet()
            pal_bt = app.palette().color(QPalette.ColorRole.ButtonText)
            pal_bg = app.palette().color(QPalette.ColorRole.Button)
            if th == "light":
                assert pal_bt.lightness() < 80
                assert pal_bg.lightness() > 200
                assert "QPushButton:disabled" in win.styleSheet()
                assert "QStatusBar QPushButton" in win.styleSheet()
            else:
                assert pal_bt.lightness() > 180
                assert pal_bg.lightness() < 80
        for th in ("light", "dark"):
            win.set_theme(th)
            fdlg = QFileDialog(win, "Audit Open")
            fdlg.setOption(QFileDialog.Option.DontUseNativeDialog, True)
            fdlg.show()
            app.processEvents()
            tbtns = [
                b
                for b in fdlg.findChildren(QToolButton)
                if b.objectName().endswith("Button")
            ]
            assert len(tbtns) >= 6
            assert all(b.width() >= 22 and not b.icon().isNull() for b in tbtns)
            fsp = fdlg.findChild(QSplitter)
            assert fsp is not None and fsp.handleWidth() >= 5
            assert fsp.widget(0).width() >= 150 and fsp.sizes()[0] >= 150
            fdlg.close()
        win.set_theme("dark")

        # 31d. _prefs_path() resolves outside repo root & load_preferences falls back to legacy settings.json
        real_prefs = MainWindow._prefs_path(win)
        assert real_prefs.parent != repo_root
        assert real_prefs.name == "settings.json"

        cfg_prefs = Path(tmpd) / "xdg_cfg" / "agemacs" / "settings.json"
        leg_prefs = Path(tmpd) / "legacy_settings.json"
        leg_prefs.write_text('{"font_size": 17, "theme": "nord"}', encoding="utf-8")
        orig_pp, orig_lp = win._prefs_path, win._legacy_prefs_path
        win._prefs_path = lambda: cfg_prefs
        win._legacy_prefs_path = lambda: leg_prefs
        try:
            win.load_preferences()
            assert win._theme == "nord"
            assert win.editor.font().pointSize() == 17
        finally:
            win._prefs_path = orig_pp
            win._legacy_prefs_path = orig_lp
            win.set_theme("dark")

        # 31e. doctor.py checks pyte and pypdfium2
        doctor_src = (repo_root / "doctor.py").read_text(encoding="utf-8")
        assert '"pyte"' in doctor_src and '"pypdfium2"' in doctor_src

        # 32. Streamlined Tools menu, dynamic collab state, Copy Invite Link, Join display name & Relay probe
        top_texts = [
            a.text().replace("&", "")
            for a in win.tools_menu.actions()
            if not a.isSeparator()
        ]
        assert "Share Document / Project..." in top_texts
        assert "Join Shared Session..." in top_texts
        assert "Copy Invite Link" in top_texts
        assert "Disconnect Session" in top_texts
        assert "Advanced Collaboration" in top_texts
        assert "Keybindings Map..." not in top_texts
        assert not win.act_collab_copy_invite.isEnabled()
        assert not win.act_collab_disc.isEnabled()
        assert not win.act_collab_stop.isEnabled()

        # 32b. _sync_collab_menu_state + collab_copy_invite
        orig_is_conn = win.collab.is_connected
        win.collab.is_connected = lambda: True
        win._active_collab_invite = "wss://example.workers.dev/proj-123/main.tex"
        win._collab_relay_url = "wss://example.workers.dev"
        win._last_collab_room = "main.tex"
        win._sync_collab_menu_state()
        assert win.act_collab_copy_invite.isEnabled()
        assert win.act_collab_disc.isEnabled()
        assert "Configured" in win.act_collab_relay.text()
        assert "main.tex" in win.act_collab_quick.text()
        win.collab_copy_invite()
        assert app.clipboard().text() == "wss://example.workers.dev/proj-123/main.tex"
        win.collab.is_connected = orig_is_conn
        win.collab_disconnect_all()
        assert not win.act_collab_copy_invite.isEnabled()

        # 32c. join_invite accepts explicit user display name
        orig_conn_room = win.collab.connect_to_room
        captured_join = []
        win.collab.connect_to_room = lambda h, p, r, u, t="", **kw: captured_join.append(
            (h, p, r, u)
        )
        try:
            win.join_invite("127.0.0.1:8765/paper", user="Dr. Ada")
            assert captured_join and captured_join[0][3] == "Dr. Ada"
            assert win._last_collab_user == "Dr. Ada"
        finally:
            win.collab.connect_to_room = orig_conn_room
            win._active_collab_invite = ""
            win._collab_relay_url = ""
            win._sync_collab_menu_state()

        # 32d. _probe_relay_url handles empty input cleanly
        ok_probe, msg_probe = win._probe_relay_url("")
        assert ok_probe is False and "Enter" in msg_probe

        # 33. QM Output Navigator (openLOWDIN, ORCA, PySCF/newBRORSEN, Gaussian)
        from qm_navigator import detect_qm_program, index_qm_output

        samples = {
            "ORCA": (
                "O   R   C   A\nGEOMETRY OPTIMIZATION CYCLE   1\nTOTAL SCF ENERGY\n"
                "RI-MP2 CORRELATION ENERGY: -0.251234\nORBITAL ENERGIES\n"
                "FINAL SINGLE POINT ENERGY -76.3456789\nVIBRATIONAL FREQUENCIES\n"
                "***imaginary mode***\nTHE OPTIMIZATION HAS CONVERGED\n****ORCA TERMINATED NORMALLY****\n"
            ),
            "Gaussian": (
                "Entering Gaussian System\nStep number 1\nSCF Done:  E(RB3LYP) = -76.412345\n"
                "Alpha  occ. eigenvalues -- -0.50\nHarmonic frequencies\n"
                "Frequencies -- -120.5 1650.2\nNormal termination of Gaussian 16.\n"
            ),
            "PySCF": (
                "# PySCF calculation\ncycle 1\nconverged SCF energy = -76.123456\n"
                "Freq [cm^-1]  1650.1  3750.2\n"
            ),
            "newBRORSEN": (
                "=== newBRORSEN NEO-DFT ===\n=== Stage 1 ===\nE(EPC) = -0.0123\n"
                "converged SCF energy = -76.543210\n[CHELPG] charges\n"
            ),
            "openLOWDIN": (
                "OPENLOWDIN APMO\nSYSTEM_DESCRIPTION\nSPECIES: E-\nORBITAL ENERGIES\n"
                "TOTAL ENERGY = -76.222333\nEND OF LOWDIN\n"
            ),
        }
        for expected_prog, sample_txt in samples.items():
            assert detect_qm_program(sample_txt, ".out") == expected_prog
            idx_info = index_qm_output(sample_txt, ".out")
            assert idx_info["program"] == expected_prog
            assert idx_info["final_energy"] is not None
            assert idx_info["quick_jumps"]["final_e"] is not None

        # 33b. Opening .out with sibling .inp/.xyz auto-shows qm_nav, filters, and jumps
        qm_dir = Path(tmpd) / "qm_job"
        qm_dir.mkdir(exist_ok=True)
        (qm_dir / "water.inp").write_text("! B3LYP def2-SVP\n", encoding="utf-8")
        (qm_dir / "water.xyz").write_text("1\nH\nH 0 0 0\n", encoding="utf-8")
        out_p = qm_dir / "water.out"
        out_p.write_text(samples["ORCA"], encoding="utf-8")
        win.open_file(str(out_p))
        assert not win.qm_nav.isHidden()
        assert win.qm_nav._jump_buttons["final_e"].isEnabled()
        assert win.qm_nav._jump_buttons["e_parts"].isEnabled()
        assert win.qm_nav._jump_buttons["mos"].isEnabled()
        assert not win.qm_nav._sibling_widget.isHidden()
        win.qm_nav.filter_input.setText("IMAGINARY")
        assert win.qm_nav.section_list.count() == 1
        win.qm_nav.filter_input.setText("")
        win.qm_nav._jump_buttons["final_e"].click()
        assert win.editor.textCursor().blockNumber() + 1 == 6

        # 33c. Switching to .tex auto-hides qm_nav & theme switching works
        from codeeditor import THEMES

        win.open_file(str(tex_tmp))
        assert win.qm_nav.isHidden()
        win.qm_nav.apply_theme(THEMES["light"], light=True)
        win.qm_nav.apply_theme(THEMES["dark"], light=False)

        # 34. VisualPreviewPane zoom, bidirectional source <-> visual sync, and QM Ctrl+Enter runner
        md_sync = Path(tmpd) / "sync_test.md"
        md_sync.write_text(
            "# First Heading\n\nAlpha paragraph\n\n## Second Heading\n\nBeta target line\n",
            encoding="utf-8",
        )
        win.open_file(str(md_sync))
        win.toggle_markdown_preview(True)
        assert abs(win.md_preview.zoom_factor - 1.0) < 1e-6
        win.md_preview.zoom(1.18)
        assert win.md_preview.zoom_factor > 1.1
        assert win.md_preview.zoom_label.text() != "100%"
        win.md_preview.zoom(0.0)
        assert abs(win.md_preview.zoom_factor - 1.0) < 1e-6

        # Source -> Visual sync
        win.editor.goto_line(7)
        win._sync_guard = False
        win._auto_sync_source_to_md()
        assert len(win.md_preview.extraSelections()) == 1
        assert (
            "Beta target line"
            in win.md_preview.extraSelections()[0].cursor.block().text()
        )
        assert win.md_preview.pos_label.text() == "Line 7"

        # Visual -> Source sync
        from preview_pane import find_source_line_for_preview_text

        assert (
            find_source_line_for_preview_text(
                md_sync.read_text(), "Alpha paragraph", 0.3, ".md"
            )
            == 3
        )
        win.toggle_markdown_preview(False)

        # QM input format detection
        from qm_runner import detect_qm_input_code, save_qm_route, get_qm_route

        assert (
            detect_qm_input_code(
                "! B3LYP def2-SVP\n* xyz 0 1\nH 0 0 0\n*\n", Path("a.inp")
            )
            == "orca"
        )
        assert (
            detect_qm_input_code(
                "%mem=2GB\n#p B3LYP/6-31G(d)\n\nTitle\n\n0 1\nH 0 0 0\n\n",
                Path("a.gjf"),
            )
            == "gaussian"
        )
        assert (
            detect_qm_input_code(
                "SYSTEM_DESCRIPTION='h2'\nGEOMETRY\nH 0 0 0\nEND GEOMETRY\nTASKS\nmethod = HF\nEND TASKS\n",
                Path("a.lowdin"),
            )
            == "openlowdin"
        )
        assert (
            detect_qm_input_code(
                "$molecule\n0 1\nH 0 0 0\n$end\n$rem\nMETHOD B3LYP\n$end\n",
                Path("a.in"),
            )
            == "qchem"
        )
        assert (
            detect_qm_input_code(
                "molecule h2 {\n0 1\nH 0 0 0\n}\nset basis cc-pvdz\nenergy('scf')\n",
                Path("a.dat"),
            )
            == "psi4"
        )
        assert (
            detect_qm_input_code(
                "from pyscf import gto\nmol = gto.M(atom='H 0 0 0')\n",
                Path("run_pyscf.py"),
            )
            == "pyscf"
        )
        assert detect_qm_input_code("print('hello')\n", Path("plain.py")) is None
        assert detect_qm_input_code("\\section{Intro}\n", Path("paper.tex")) is None

        # Ctrl+Enter on QM input creates right pane and streams output asynchronously
        win.close_other_panes()
        assert len(win._all_editor_panes()) == 1
        mock_orca = Path(tmpd) / "mock_orca.py"
        mock_orca.write_text(
            "import sys\nprint('ORCA_MOCK_OK', sys.argv[1])\nprint('ORCA TERMINATED NORMALLY')\n",
            encoding="utf-8",
        )
        old_orca_route = get_qm_route("orca")
        save_qm_route("orca", f"{sys.executable} {mock_orca}")
        try:
            orca_inp = Path(tmpd) / "h2_test.inp"
            orca_inp.write_text(
                "! B3LYP def2-SVP\n* xyz 0 1\nH 0 0 0\nH 0 0 0.74\n*\n",
                encoding="utf-8",
            )
            win.open_file(str(orca_inp))
            ev_qm = QKeyEvent(
                QKeyEvent.Type.KeyPress,
                Qt.Key.Key_Return,
                Qt.KeyboardModifier.ControlModifier,
                "",
            )
            assert win.eventFilter(win.editor, ev_qm) is True
            assert win._qm_process is not None
            win._qm_process.waitForFinished(5000)
            app.processEvents()
            assert len(win._all_editor_panes()) == 2
            out_file = Path(tmpd) / "h2_test.out"
            assert out_file.is_file()
            assert "ORCA TERMINATED NORMALLY" in out_file.read_text(encoding="utf-8")
            right_ed = win._all_editor_panes()[-1].current_editor()
            assert "ORCA TERMINATED NORMALLY" in right_ed.toPlainText()
        finally:
            save_qm_route("orca", old_orca_route)

        # 35. Collab connected peers appear as clickable named buttons at the bottom
        from PyQt6.QtWidgets import QToolButton

        win.editor.setPlainText("line1\nline2\nline3\nline4\n")
        win.collab.username = "Me"
        win.collab.cid = "me-cid"
        win._on_collab_message(
            {
                "type": "presence",
                "users": [
                    {
                        "cid": "me-cid",
                        "name": "Me",
                        "path": "doc.tex",
                        "line": 1,
                        "col": 1,
                    },
                    {
                        "cid": "alice-cid",
                        "name": "Alice",
                        "path": "doc.tex",
                        "line": 3,
                        "col": 2,
                    },
                ],
            }
        )
        assert not win.presence_bar.isHidden()
        btns = win.presence_bar.findChildren(QToolButton)
        assert len(btns) == 1
        assert "Alice" in btns[0].text()
        btns[0].click()
        assert win.editor.textCursor().blockNumber() + 1 == 3

        # Fallback peer discovery via remote_cursor (for relays without presence)
        win._on_collab_remote_cursor("Bob", 4, 1)
        btns = win.presence_bar.findChildren(QToolButton)
        assert len(btns) == 2
        assert any("Bob" in b.text() for b in btns)
        win.collab_disconnect_all()
        assert win.presence_bar.isHidden()

        # 36. Toggle QM Output Navigator (menu click + Ctrl+Enter in output pane) & 1-click LaTeX helper
        win.open_file(str(out_p))
        win.toggle_qm_navigator(False)
        assert win.qm_nav.isHidden()
        # Simulate clicking Chem -> Toggle QM Output Navigator
        win.act_qm_nav.trigger()
        assert not win.qm_nav.isHidden()
        # Simulate focus returning to same editor after menu closes -> stays visible
        win._on_app_focus_changed(None, win.editor)
        assert not win.qm_nav.isHidden()
        # Ctrl+Enter in QM output pane toggles smart analyzer off and back on
        ev_nav = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_Return,
            Qt.KeyboardModifier.ControlModifier,
            "",
        )
        assert win.eventFilter(win.editor, ev_nav) is True
        assert win.qm_nav.isHidden()
        assert win.eventFilter(win.editor, ev_nav) is True
        assert not win.qm_nav.isHidden()

        from tex_tools import find_tex_executable, get_latex_install_command

        for plat in ("linux", "darwin", "win32"):
            os_lbl, alt, cmd = get_latex_install_command(plat)
            assert os_lbl and alt and "tinytex" in cmd.lower()
        assert find_tex_executable("nonexistent_tex_engine_xyz") is None

        # 37. Smart QM OptTS + Freq Steps Explorer, Convergence, & Final Results
        from qm_navigator import extract_geometry_at_line

        optts_txt = (
            "O   R   C   A\n"
            "! B3LYP def2-SVP OptTS Freq\n"
            "GEOMETRY OPTIMIZATION CYCLE 1\n"
            "CARTESIAN COORDINATES (ANGSTROEM)\n"
            "---------------------------------\n"
            "  H     0.000000    0.000000    0.000000\n"
            "  H     0.000000    0.000000    0.900000\n\n"
            "FINAL SINGLE POINT ENERGY      -1.100000000\n"
            "Geometry convergence\n"
            "  Energy change     0.0100   0.000005  NO\n"
            "  RMS gradient      0.0100   0.000100  NO\n\n"
            "GEOMETRY OPTIMIZATION CYCLE 2\n"
            "CARTESIAN COORDINATES (ANGSTROEM)\n"
            "---------------------------------\n"
            "  H     0.000000    0.000000    0.000000\n"
            "  H     0.000000    0.000000    0.740000\n\n"
            "FINAL SINGLE POINT ENERGY      -1.120000000\n"
            "Geometry convergence\n"
            "  Energy change     0.000001 0.000005  YES\n"
            "  RMS gradient      0.000010 0.000100  YES\n"
            "  MAX gradient      0.000020 0.000300  YES\n"
            "  RMS step          0.000100 0.002000  YES\n"
            "  MAX step          0.000200 0.004000  YES\n\n"
            "THE OPTIMIZATION HAS CONVERGED\n"
            "VIBRATIONAL FREQUENCIES\n"
            "  0:     0.00 cm**-1\n"
            "  6:  -412.50 cm**-1 ***imaginary mode***\n"
            "  7:  3200.10 cm**-1\n"
            "Zero point energy ... 0.010100 Eh\n"
            "Final Gibbs free energy ... -1.115000 Eh\n"
            "ORCA TERMINATED NORMALLY\n"
        )
        ts_out = Path(tmpd) / "ts_job.out"
        ts_out.write_text(optts_txt, encoding="utf-8")
        info_ts = index_qm_output(optts_txt, ".out")
        assert info_ts["job_type"] == "OptTS + Freq"
        assert info_ts["exploration_ended"] is True
        assert info_ts["convergence_line"] is not None
        assert "Transition State" in info_ts["verdict"]
        assert len(info_ts["steps"]) == 2
        assert info_ts["steps"][1]["conv_passed"] == 5
        assert info_ts["steps"][1]["delta_e_kcal"] < 0
        assert info_ts["final_results"]["gibbs"] == "-1.115000"
        xyz_step1 = extract_geometry_at_line(
            optts_txt, info_ts["steps"][0]["geom_line"]
        )
        assert xyz_step1 is not None and "0.900000" in xyz_step1

        win.open_file(str(ts_out))
        assert win.qm_nav.steps_table.rowCount() == 2
        assert "Transition State" in win.qm_nav.verdict_label.text()
        win.qm_nav.steps_table.selectRow(0)
        win.qm_nav.btn_step_geom.click()
        assert (
            win.editor.textCursor().blockNumber() + 1
            == info_ts["steps"][0]["geom_line"]
        )

        # 38. AgyMolden parity: Psi4/Q-Chem detection, HOMO/LUMO gap, Dipole, & QC Doctor diagnostics
        from qm_navigator import diagnose_qm_output

        assert (
            detect_qm_program(
                "Psi4: An Open-Source Ab Initio Electronic Structure Package", ".out"
            )
            == "Psi4"
        )
        assert (
            detect_qm_program("Welcome to Q-Chem\nQ-Chem, Version 6.0", ".out")
            == "Q-Chem"
        )
        orb_log = (
            "O   R   C   A\n"
            "ORBITAL ENERGIES\n"
            "  0   2.0000    -0.500000    -13.6057\n"
            "  1   0.0000     0.100000      2.7211\n"
            "Magnitude (Debye) : 1.8543\n"
            "SCF NOT CONVERGED\n"
            "Error termination\n"
        )
        orb_info = index_qm_output(orb_log, ".out")
        assert abs(orb_info["final_results"]["gap_ev"] - 16.3268) < 0.01
        assert abs(orb_info["final_results"]["dipole_debye"] - 1.8543) < 0.001
        assert len(orb_info["diagnoses"]) >= 1
        assert orb_info["diagnoses"][0]["type"] == "SCF Convergence Failure"
        win.qm_nav.load_text(orb_log, Path(tmpd) / "fail.out")
        assert win.qm_nav.doctor_list.count() >= 1
        assert "SCF" in win.qm_nav.doctor_list.item(0).text()

        # 39. MOs and Vibrational Modes tables in QMNavigatorPane
        assert len(orb_info["orbitals"]) == 2
        assert orb_info["orbitals"][0]["tag"] == "HOMO"
        assert orb_info["orbitals"][1]["tag"] == "LUMO"
        assert win.qm_nav.mo_table.rowCount() == 2
        win.qm_nav._on_mo_row_clicked(1, 0)
        assert (
            win.editor.textCursor().blockNumber() + 1 == orb_info["orbitals"][1]["line"]
        )

        assert len(info_ts["vibrations"]) == 2
        assert info_ts["vibrations"][0]["is_imag"] is True
        assert abs(info_ts["vibrations"][0]["freq"] - (-412.5)) < 0.01
        win.open_file(str(ts_out))
        win._refresh_qm_navigator(auto_toggle=True)
        assert win.qm_nav.vib_table.rowCount() == 2
        win.qm_nav._on_vib_row_clicked(0, 0)
        assert (
            win.editor.textCursor().blockNumber() + 1
            == info_ts["vibrations"][0]["line"]
        )

        # 40. Emacs & Vim mode switching across new tabs/panes + ShortcutOverride protection
        win.new_tab()
        win.split_pane(Qt.Orientation.Horizontal)
        assert len(win.panes) >= 2
        win.set_mode("standard")
        win.mode_button.click()
        assert all(ed.mode == "emacs" for ed in win.panes)
        for k, m in (
            (Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier),
            (Qt.Key.Key_E, Qt.KeyboardModifier.ControlModifier),
            (Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier),
            (Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier),
            (Qt.Key.Key_F, Qt.KeyboardModifier.AltModifier),
            (Qt.Key.Key_V, Qt.KeyboardModifier.AltModifier),
        ):
            ev_so = QKeyEvent(QKeyEvent.Type.ShortcutOverride, k, m, "")
            assert win.eventFilter(win.editor, ev_so) is True and ev_so.isAccepted()
        win.act_toggle_mode.trigger()
        assert all(ed.mode == "vim" for ed in win.panes)
        for k in (Qt.Key.Key_R, Qt.Key.Key_D, Qt.Key.Key_U, Qt.Key.Key_V, Qt.Key.Key_W):
            ev_so = QKeyEvent(
                QKeyEvent.Type.ShortcutOverride,
                k,
                Qt.KeyboardModifier.ControlModifier,
                "",
            )
            assert win.eventFilter(win.editor, ev_so) is True and ev_so.isAccepted()
        win.set_mode("standard")
        win.close_other_panes()

        # 41. Load Calculation in AgyMolden resolves sibling .out from .inp
        win.open_file(str(Path(tmpd) / "h2_test.inp"))
        resolved_calc = win._resolve_agymolden_calc_file()
        assert resolved_calc is not None and resolved_calc.name == "h2_test.out"
        assert "AgyMolden" in win.qm_nav.btn_load_calc.text()

        # 42. LCAO (MO Coefficients) detection & per-MO jump
        lcao_log = (
            "O   R   C   A\n"
            "ORBITAL ENERGIES\n"
            "  0   2.0000    -0.500000    -13.6057\n"
            "  6   0.0000     0.450000     12.2451\n"
            "MOLECULAR ORBITALS\n"
            "----------------------\n"
            "                      0         1         2         3         4         5\n"
            "  0C   1s         0.990306  0.000000\n"
            "                      6         7\n"
            "  0C   2s         0.123456  0.654321\n"
        )
        lcao_p = Path(tmpd) / "lcao_test.out"
        lcao_p.write_text(lcao_log, encoding="utf-8")
        lcao_info = index_qm_output(lcao_log, ".out")
        assert lcao_info["quick_jumps"]["lcao"] == 5
        assert lcao_info["orbitals"][0]["lcao_line"] == 7
        assert lcao_info["orbitals"][1]["lcao_line"] == 9
        win.open_file(str(lcao_p))
        win.qm_nav.mo_table.selectRow(1)
        win.qm_nav.btn_mo_lcao.click()
        assert win.editor.textCursor().blockNumber() + 1 == 9

        # 43. Cross-OS QM setup guide and QMEnginesDialog Folder/Browse buttons
        from qm_runner import QMEnginesDialog, get_qm_setup_guide

        for plat in ("win32", "darwin", "linux"):
            guide = get_qm_setup_guide(plat)
            assert "Folder" in guide and "Browse" in guide
        qm_dlg = QMEnginesDialog(win)
        assert qm_dlg.table.columnCount() == 5
        assert qm_dlg.table.rowCount() == 11

        # 44. Audit regressions: ORCA framed Geometry convergence, Opt vs OptTS, Gaussian binary name
        from qm_runner import detect_qm_executable

        g_info = detect_qm_executable("gaussian")
        assert not g_info.resolved_path.endswith("grate")
        framed_orca = (
            "O   R   C   A\n"
            "  Transition state theory citation\n"
            "GEOMETRY OPTIMIZATION CYCLE 1\n"
            "FINAL SINGLE POINT ENERGY      -40.00267\n"
            "          ----------------------|Geometry convergence|-------------------------\n"
            "          Energy change                0.00000100   0.00000500      YES\n"
            "          RMS gradient                 0.00001000   0.00010000      YES\n"
            "THE OPTIMIZATION HAS CONVERGED\n"
        )
        f_info = index_qm_output(framed_orca, ".out")
        assert f_info["job_type"] == "Opt"
        assert (
            f_info["steps"][0]["conv_passed"] == 2
            and f_info["steps"][0]["conv_total"] == 2
        )

        # 45. Windows F12 cmd.exe packaging & plain-pipe fallback line submission
        assert "pywinpty>=2.0; sys_platform == 'win32'" in Path(
            "pyproject.toml"
        ).read_text(encoding="utf-8")
        assert not Path("bundle_template/Run_Windows.bat").exists()
        assert "--only-binary=:all: pywinpty" in Path(
            "bundle_template/windows-installer.bat"
        ).read_text(encoding="utf-8")
        term = win.open_terminal_pane()
        written_pipe: list[bytes] = []

        class _DummyWinProc:
            def write(self, payload: bytes) -> None:
                written_pipe.append(payload)

        term._proc = _DummyWinProc()
        term._write_win_pipe(b"dirx")
        term._write_win_pipe(b"\x7f")
        term._write_win_pipe(b"\x1b[A")
        term._write_win_pipe(b"\r")
        assert written_pipe == [b"dir\r\n"]
        assert term._win_pipe_buf == ""
        term._proc = None
        term._close_self()

        # 46. AppImage/frozen-safe env cleanup, Python discovery, & Ctrl+Enter on .py
        from qm_runner import build_clean_subprocess_env, detect_python_executable

        old_env = os.environ.copy()
        try:
            os.environ["APPIMAGE"] = "/tmp/AgyEditor.AppImage"
            os.environ["APPDIR"] = "/tmp/.mount_test"
            os.environ["PYTHONHOME"] = "/tmp/.mount_test/usr"
            os.environ["QT_PLUGIN_PATH"] = "/tmp/.mount_test/plugins"
            os.environ["LD_LIBRARY_PATH"] = "/tmp/.mount_test/usr/lib:/usr/local/lib"
            os.environ["PATH"] = (
                f"/tmp/.mount_test/usr/bin{os.pathsep}{old_env.get('PATH', '')}"
            )
            cleaned = build_clean_subprocess_env(sys.executable)
            assert "APPIMAGE" not in cleaned and "APPDIR" not in cleaned
            assert "PYTHONHOME" not in cleaned and "QT_PLUGIN_PATH" not in cleaned
            assert "/tmp/.mount_test" not in cleaned.get("LD_LIBRARY_PATH", "")
            assert "/tmp/.mount_test" not in cleaned.get("PATH", "")
            assert cleaned["PATH"].split(os.pathsep)[0] == os.path.dirname(
                os.path.abspath(sys.executable)
            )

            # Simulate frozen/AppImage: detect_python_executable must not return sys.executable
            orig_frozen = getattr(sys, "frozen", False)
            sys.frozen = True
            try:
                py_info = detect_python_executable(script_dir=Path(tmpd))
                assert py_info.found
                assert os.path.normpath(py_info.resolved_path) != os.path.normpath(
                    os.path.abspath(sys.executable)
                )
            finally:
                if orig_frozen:
                    sys.frozen = orig_frozen
                elif hasattr(sys, "frozen"):
                    delattr(sys, "frozen")
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        # Ctrl+Enter on plain .py streams asynchronously to right pane without creating .out
        win.close_other_panes()
        py_script = Path(tmpd) / "hello_run.py"
        py_script.write_text("print('PYTHON_CTRL_ENTER_OK')\n", encoding="utf-8")
        win.open_file(str(py_script))
        ev_py = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_Return,
            Qt.KeyboardModifier.ControlModifier,
            "",
        )
        assert win.eventFilter(win.editor, ev_py) is True
        assert win._qm_process is not None
        win._qm_process.waitForFinished(5000)
        app.processEvents()
        assert len(win._all_editor_panes()) == 2
        right_py_ed = win._all_editor_panes()[-1].current_editor()
        assert "PYTHON_CTRL_ENTER_OK" in right_py_ed.toPlainText()
        assert not (Path(tmpd) / "hello_run.out").exists()
        win.close_other_panes()

        # 47. AgyMolden Windows bundle discovery, Output Navigator calc resolution, & Desktop shortcut
        from chem_tools import _resolve_agymolden_in_dir

        fake_molden_bundle = Path(tmpd) / "AgyMolden_OneClick_Bundle"
        fake_molden_dir = fake_molden_bundle / "agymolden_env" / "Scripts"
        fake_molden_dir.mkdir(parents=True, exist_ok=True)
        fake_molden_exe = fake_molden_dir / "agymolden.exe"
        fake_molden_exe.write_text("", encoding="utf-8")
        found_molden = _resolve_agymolden_in_dir(fake_molden_bundle)
        assert found_molden is not None and Path(found_molden[0]) == fake_molden_exe

        win.open_file(str(ts_out))
        win.toggle_qm_navigator(True)
        win.new_tab()
        win.qm_nav._file_path = ts_out
        win.qm_nav.show()
        nav_resolved = win._resolve_agymolden_calc_file()
        assert nav_resolved is not None and nav_resolved.resolve() == ts_out.resolve()

        desk_dir = Path(tmpd) / "desk_test"
        desk_dir.mkdir(exist_ok=True)
        shortcut = win.create_desktop_shortcut(target_dir=desk_dir, silent=True)
        assert shortcut is not None and shortcut.is_file()

        # 48. Cross-OS / cross-environment Ctrl+Enter for every document type
        from PyQt6.QtWidgets import QDialog
        from mainwindow import _is_ctrl_enter_event
        from qm_runner import build_script_command
        from tex_tools import find_tex_executable

        # Key event matching across Return, numpad Key_Enter, KeypadModifier, GroupSwitchModifier, macOS Meta
        assert _is_ctrl_enter_event(
            QKeyEvent(
                QKeyEvent.Type.KeyPress,
                Qt.Key.Key_Return,
                Qt.KeyboardModifier.ControlModifier,
                "",
            )
        )
        assert _is_ctrl_enter_event(
            QKeyEvent(
                QKeyEvent.Type.KeyPress,
                Qt.Key.Key_Enter,
                Qt.KeyboardModifier.ControlModifier
                | Qt.KeyboardModifier.KeypadModifier,
                "",
            )
        )
        assert _is_ctrl_enter_event(
            QKeyEvent(
                QKeyEvent.Type.KeyPress,
                Qt.Key.Key_Return,
                Qt.KeyboardModifier.ControlModifier
                | Qt.KeyboardModifier.GroupSwitchModifier,
                "",
            )
        )
        assert _is_ctrl_enter_event(
            QKeyEvent(
                QKeyEvent.Type.KeyPress,
                Qt.Key.Key_Return,
                Qt.KeyboardModifier.MetaModifier,
                "",
            ),
            platform_name="darwin",
        )
        assert not _is_ctrl_enter_event(
            QKeyEvent(
                QKeyEvent.Type.KeyPress,
                Qt.Key.Key_Return,
                Qt.KeyboardModifier.ShiftModifier,
                "",
            )
        )
        assert not _is_ctrl_enter_event(
            QKeyEvent(
                QKeyEvent.Type.KeyPress,
                Qt.Key.Key_Return,
                Qt.KeyboardModifier.NoModifier,
                "",
            )
        )
        assert not _is_ctrl_enter_event(
            QKeyEvent(
                QKeyEvent.Type.KeyPress,
                Qt.Key.Key_Return,
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
                "",
            )
        )

        # Separate dialog must not be hijacked by MainWindow.eventFilter
        dlg = QDialog()
        assert (
            win.eventFilter(
                dlg,
                QKeyEvent(
                    QKeyEvent.Type.KeyPress,
                    Qt.Key.Key_Return,
                    Qt.KeyboardModifier.ControlModifier,
                    "",
                ),
            )
            is False
        )

        # Ctrl+Enter works in Standard, Emacs, and Vim modes (both Key_Return and Key_Enter)
        win.toggle_markdown_preview(False)
        for mode_name in ("standard", "emacs", "vim"):
            win.editor.set_mode(mode_name)
            txt_p = Path(tmpd) / f"doc_{mode_name}.txt"
            txt_p.write_text(f"# Heading {mode_name}\nBody\n", encoding="utf-8")
            win.open_file(str(txt_p))
            ev_open = QKeyEvent(
                QKeyEvent.Type.KeyPress,
                Qt.Key.Key_Enter,
                Qt.KeyboardModifier.ControlModifier
                | Qt.KeyboardModifier.KeypadModifier,
                "",
            )
            assert win.eventFilter(win.editor, ev_open) is True
            assert not win.md_preview.isHidden()
            ev_close = QKeyEvent(
                QKeyEvent.Type.KeyPress,
                Qt.Key.Key_Return,
                Qt.KeyboardModifier.ControlModifier,
                "",
            )
            assert win.eventFilter(win.editor, ev_close) is True
            assert win.md_preview.isHidden()
        win.editor.set_mode("emacs")

        # Ctrl+Enter on .yaml, .svg, and untitled buffer opens Live Preview and toggles closed
        yaml_p = Path(tmpd) / "config.yaml"
        yaml_p.write_text("# comment\nname: agemacs\n", encoding="utf-8")
        win.open_file(str(yaml_p))
        assert (
            win.eventFilter(
                win.editor,
                QKeyEvent(
                    QKeyEvent.Type.KeyPress,
                    Qt.Key.Key_Return,
                    Qt.KeyboardModifier.ControlModifier,
                    "",
                ),
            )
            is True
        )
        assert not win.md_preview.isHidden()
        assert "agemacs" in win.md_preview.toPlainText()
        win.toggle_markdown_preview(False)

        svg_p = Path(tmpd) / "icon.svg"
        svg_p.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>',
            encoding="utf-8",
        )
        win.open_file(str(svg_p))
        assert (
            win.eventFilter(
                win.editor,
                QKeyEvent(
                    QKeyEvent.Type.KeyPress,
                    Qt.Key.Key_Return,
                    Qt.KeyboardModifier.ControlModifier,
                    "",
                ),
            )
            is True
        )
        assert not win.md_preview.isHidden()
        assert "data:image/svg+xml;base64," in win.md_preview.toHtml()
        win.toggle_markdown_preview(False)

        win.new_tab()
        win.editor.setPlainText("Untitled scratch notes")
        assert (
            win.eventFilter(
                win.editor,
                QKeyEvent(
                    QKeyEvent.Type.KeyPress,
                    Qt.Key.Key_Return,
                    Qt.KeyboardModifier.ControlModifier,
                    "",
                ),
            )
            is True
        )
        assert not win.md_preview.isHidden()
        win.toggle_markdown_preview(False)

        # Ctrl+Enter on .sh script streams stdout asynchronously to right pane
        win.close_other_panes()
        sh_p = Path(tmpd) / "hello_script.sh"
        sh_p.write_text(
            "#!/usr/bin/env bash\necho 'SH_CTRL_ENTER_OK'\n", encoding="utf-8"
        )
        win.open_file(str(sh_p))
        assert (
            win.eventFilter(
                win.editor,
                QKeyEvent(
                    QKeyEvent.Type.KeyPress,
                    Qt.Key.Key_Return,
                    Qt.KeyboardModifier.ControlModifier,
                    "",
                ),
            )
            is True
        )
        assert win._qm_process is not None
        win._qm_process.waitForFinished(5000)
        app.processEvents()
        assert len(win._all_editor_panes()) == 2
        right_sh_ed = win._all_editor_panes()[-1].current_editor()
        assert "SH_CTRL_ENTER_OK" in right_sh_ed.toPlainText()
        win.close_other_panes()

        # Cross-OS build_script_command checks
        bat_p = Path(tmpd) / "build.bat"
        bat_p.write_text("@echo off\necho hi\n", encoding="utf-8")
        exe_win, args_win, _, err_win = build_script_command(
            bat_p, platform_name="win32"
        )
        assert (
            exe_win == "cmd.exe" and args_win == ["/c", str(bat_p)] and err_win is None
        )
        exe_lin, _, _, err_lin = build_script_command(bat_p, platform_name="linux")
        assert exe_lin is None and err_lin is not None

        ps_p = Path(tmpd) / "run.ps1"
        ps_p.write_text("Write-Output 'hi'\n", encoding="utf-8")
        exe_ps, args_ps, _, err_ps = build_script_command(ps_p, platform_name="win32")
        assert exe_ps is not None and "-File" in args_ps and err_ps is None

        exe_sh, args_sh, _, err_sh = build_script_command(sh_p, platform_name="darwin")
        assert exe_sh is not None and args_sh == [str(sh_p)] and err_sh is None

        shebang_p = Path(tmpd) / "custom_tool"
        shebang_p.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
        exe_sb, args_sb, _, err_sb = build_script_command(
            shebang_p, shebang_p.read_text(encoding="utf-8"), platform_name="linux"
        )
        assert exe_sb is not None and args_sb == [str(shebang_p)] and err_sb is None

        # find_tex_executable discovers custom binary via user search path
        tex_bin_dir = Path(tmpd) / "custom_tex_bin"
        tex_bin_dir.mkdir(exist_ok=True)
        fake_pdflatex = tex_bin_dir / (
            "pdflatex.exe" if os.name == "nt" else "pdflatex"
        )
        fake_pdflatex.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_pdflatex.chmod(0o755)
        old_path = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = str(tex_bin_dir)
            import qm_runner

            qm_runner._USER_SEARCH_PATH_CACHE = None
            found_tex = find_tex_executable("pdflatex")
            assert (
                found_tex is not None
                and Path(found_tex).resolve() == fake_pdflatex.resolve()
            )
        finally:
            os.environ["PATH"] = old_path
            qm_runner._USER_SEARCH_PATH_CACHE = None

        # 49. Bulletproof QM runner (no Conda/Anaconda, LD_PRELOAD restore, ORCA spaces/stale cleanup, Gaussian env)
        from qm_runner import (
            _gaussian_env,
            _is_conda_path,
            build_qm_command,
            cleanup_orca_stale_files,
            detect_qm_executable,
            get_qm_route,
            save_qm_route,
        )

        # _is_conda_path catches all conda/anaconda/mamba variants
        for c_path in (
            "/home/user/anaconda3/bin/python",
            "/opt/miniconda3/envs/qm/bin/xtb",
            "/home/user/miniforge3/bin/psi4",
            "/home/user/mambaforge/envs/chem/bin/orca",
            "/home/user/.conda/envs/test/bin/python",
            "C:\\Users\\u\\anaconda3\\python.exe",
        ):
            assert _is_conda_path(c_path) is True
        assert _is_conda_path("/usr/bin/python3") is False
        assert _is_conda_path("/home/user/Programs/agemacs/.venv/bin/python") is False

        # build_clean_subprocess_env strips Conda/Anaconda paths, vars, and restores _AGYMOLDEN_ORIG_LD_PRELOAD
        old_env_qm = os.environ.copy()
        try:
            os.environ["CONDA_PREFIX"] = "/home/user/anaconda3"
            os.environ["CONDA_DEFAULT_ENV"] = "base"
            os.environ["_AGYMOLDEN_ORIG_LD_PRELOAD"] = ""
            os.environ["LD_PRELOAD"] = "/usr/lib/x86_64-linux-gnu/libstdc++.so.6"
            os.environ["PATH"] = (
                f"/home/user/anaconda3/bin{os.pathsep}/home/user/miniconda3/condabin{os.pathsep}{old_env_qm.get('PATH', '')}"
            )
            os.environ["LD_LIBRARY_PATH"] = (
                f"/home/user/anaconda3/lib{os.pathsep}/usr/local/lib"
            )
            os.environ["PYTHONPATH"] = (
                f"/home/user/anaconda3/lib/python3.11{os.pathsep}/tmp/userlib"
            )
            qm_runner._USER_SEARCH_PATH_CACHE = None

            cleaned_qm = build_clean_subprocess_env(sys.executable)
            assert (
                "CONDA_PREFIX" not in cleaned_qm
                and "CONDA_DEFAULT_ENV" not in cleaned_qm
            )
            assert "LD_PRELOAD" not in cleaned_qm
            assert "_AGYMOLDEN_ORIG_LD_PRELOAD" not in cleaned_qm
            assert "anaconda3" not in cleaned_qm.get("PATH", "").lower()
            assert "miniconda3" not in cleaned_qm.get("PATH", "").lower()
            assert "anaconda3" not in cleaned_qm.get("LD_LIBRARY_PATH", "").lower()
            assert "anaconda3" not in cleaned_qm.get("PYTHONPATH", "").lower()

            # detect_python_executable never picks a Conda python even if CONDA_PREFIX is set
            py_no_conda = detect_python_executable(script_dir=Path(tmpd))
            assert py_no_conda.found and not _is_conda_path(py_no_conda.resolved_path)
        finally:
            os.environ.clear()
            os.environ.update(old_env_qm)
            qm_runner._USER_SEARCH_PATH_CACHE = None

        # ORCA command in directory with spaces uses relative filename and absolute executable
        space_dir = Path(tmpd) / "dir with spaces"
        space_dir.mkdir(exist_ok=True)
        fake_orca = space_dir / ("orca.exe" if os.name == "nt" else "orca")
        fake_orca.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_orca.chmod(0o755)
        orca_inp = space_dir / "water job.inp"
        orca_inp.write_text(
            "! HF def2-SVP\n* xyz 0 1\nH 0 0 0\nH 0 0 0.74\n*\n", encoding="utf-8"
        )
        exe_o, args_o, out_o, stdin_o, _env_o, fmode_o = build_qm_command(
            "orca", orca_inp, custom_route=str(fake_orca)
        )
        assert os.path.isabs(exe_o) and Path(exe_o).resolve() == fake_orca.resolve()
        assert args_o == ["water job.inp"]
        assert out_o == space_dir / "water job.out"
        assert stdin_o is False and fmode_o is False

        # cleanup_orca_stale_files removes stale .gbw/.ges/.tmp unless MORead is present
        gbw_p = space_dir / "water job.gbw"
        ges_p = space_dir / "water job.ges"
        tmp_p = space_dir / "water job.int.tmp"
        gbw_p.write_text("stale", encoding="utf-8")
        ges_p.write_text("stale", encoding="utf-8")
        tmp_p.write_text("stale", encoding="utf-8")
        cleanup_orca_stale_files(orca_inp)
        assert not gbw_p.exists() and not ges_p.exists() and not tmp_p.exists()

        orca_inp.write_text(
            '! HF def2-SVP MORead\n%moinp "water job.gbw"\n* xyz 0 1\nH 0 0 0\nH 0 0 0.74\n*\n',
            encoding="utf-8",
        )
        gbw_p.write_text("keep", encoding="utf-8")
        cleanup_orca_stale_files(orca_inp)
        assert gbw_p.exists()

        # _gaussian_env sets PGI_TERM and does not leak Conda LD_LIBRARY_PATH
        fake_g16_dir = Path(tmpd) / "g16"
        fake_g16_dir.mkdir(exist_ok=True)
        fake_g16 = fake_g16_dir / ("g16.exe" if os.name == "nt" else "g16")
        fake_g16.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_g16.chmod(0o755)
        old_ld = os.environ.get("LD_LIBRARY_PATH")
        try:
            os.environ["LD_LIBRARY_PATH"] = "/home/user/anaconda3/lib"
            g_env = _gaussian_env(str(fake_g16), str(space_dir))
            assert g_env.get("PGI_TERM") == "trace,abort"
            assert "anaconda3" not in g_env.get("LD_LIBRARY_PATH", "").lower()
        finally:
            if old_ld is None:
                os.environ.pop("LD_LIBRARY_PATH", None)
            else:
                os.environ["LD_LIBRARY_PATH"] = old_ld

        # Stale/Conda QSettings route falls back cleanly instead of blocking detection
        prev_xtb_route = get_qm_route("xtb")
        try:
            save_qm_route("xtb", "/home/user/anaconda3/envs/chem/bin/xtb")
            xtb_info = detect_qm_executable("xtb")
            assert not _is_conda_path(xtb_info.resolved_path)
        finally:
            save_qm_route("xtb", prev_xtb_route)

        # 50. Global UI scale & cross-theme/OS clickable choice styling
        from PyQt6.QtGui import QFont
        from command_palette import CommandPaletteDialog

        orig_ui_scale = win._ui_scale
        orig_ed_pt = win.editor.font().pointSize()
        try:
            win.set_ui_scale(1.5, remember=False)
            assert win._ui_scale == 1.5
            assert win.ui_scale_button.text() == "UI: 150%"
            assert app.font().pointSize() >= 15
            assert win.editor.font().pointSize() >= 18
            assert "font-size: 20px;" in win.styleSheet()
            assert "font-size: 16px;" in win.pdf_preview._toolbar_widget.styleSheet()
            assert "font-size: 16px;" in win.qm_nav.styleSheet()

            win.cycle_ui_scale()
            assert win._ui_scale == 1.75
            assert win.ui_scale_button.text() == "UI: 175%"

            win.set_ui_scale(1.0, remember=False)
            assert win._ui_scale == 1.0
            assert win.ui_scale_button.text() == "UI: 100%"

            # Verify save_preferences / load_preferences persists ui_scale
            prefs_file_ui = Path(tmpd) / "settings_ui.json"
            orig_pp = win._prefs_path
            win._prefs_path = lambda: prefs_file_ui
            try:
                win.set_ui_scale(1.3, remember=False)
                win.save_preferences()
                win.set_ui_scale(1.0, remember=False)
                win.load_preferences()
                assert abs(win._ui_scale - 1.3) < 0.01
                assert win.ui_scale_button.text() == "UI: 130%"
            finally:
                win._prefs_path = orig_pp

            # Every theme must style all interactive choices explicitly
            for th_name in (
                "light",
                "dark",
                "high_contrast",
                "dracula",
                "nord",
                "solarized_dark",
                "gruvbox_dark",
            ):
                win.set_theme(th_name)
                qss = win.styleSheet()
                for token in (
                    "QMenu::item",
                    "QMenu::indicator",
                    "QCheckBox::indicator",
                    "QRadioButton::indicator",
                    "QComboBox QAbstractItemView",
                    "QPushButton:hover",
                    "QPushButton:pressed",
                ):
                    assert token in qss, f"Missing {token} in theme {th_name}"

            dlg_cp = CommandPaletteDialog(
                [("Test Cmd", "Ctrl+T", "Test", lambda: None)], win, ui_scale=1.5
            )
            assert "font-size: 20px;" in dlg_cp.styleSheet()
        finally:
            win.set_ui_scale(orig_ui_scale, scale_editor=False, remember=False)
            f_restore = QFont(win.editor.font())
            f_restore.setPointSize(orig_ed_pt)
            for p_ed in win.panes:
                p_ed.set_editor_font(f_restore)

        # 51. ORCA MPI single-core fallback/retry & bidirectional Agemacs <-> AgyMolden IPC
        import json
        from PyQt6.QtNetwork import QLocalServer, QLocalSocket
        from chem_tools import _find_agymolden_appimage
        from qm_runner import (
            is_mpi_failure_output,
            orca_requested_nprocs,
            rewrite_orca_input_single_core,
        )

        # ORCA core-count parsing & single-core rewrite
        assert (
            orca_requested_nprocs(
                "! B3LYP def2-SVP\n%pal nprocs 4 end\n* xyz 0 1\nH 0 0 0\n*\n"
            )
            == 4
        )
        assert (
            orca_requested_nprocs(
                "! B3LYP\n%pal\n  nprocs 8\nend\n* xyz 0 1\nH 0 0 0\n*\n"
            )
            == 8
        )
        assert orca_requested_nprocs("! B3LYP PAL4 Opt\n* xyz 0 1\nH 0 0 0\n*\n") == 4
        assert orca_requested_nprocs("! B3LYP Opt\n* xyz 0 1\nH 0 0 0\n*\n") == 1

        rewritten = rewrite_orca_input_single_core(
            "! B3LYP PAL4 Opt\n%pal nprocs 4 end\n* xyz 0 1\nH 0 0 0\n*\n"
        )
        assert (
            "PAL4" not in rewritten and "nprocs 1" in rewritten and "B3LYP" in rewritten
        )
        assert orca_requested_nprocs(rewritten) == 1

        # MPI failure detection
        assert is_mpi_failure_output(
            "ORCA finished by error termination in Startup\nmpirun: not found\n"
        )
        assert is_mpi_failure_output(
            "There are not enough slots available in the system to satisfy the 4 slots"
        )
        assert is_mpi_failure_output(
            "error while loading shared libraries: libmpi.so.40"
        )
        assert not is_mpi_failure_output(
            "SCF CONVERGED AFTER 7 CYCLES\nFINAL SINGLE POINT ENERGY -76.123456\n"
        )

        # Bidirectional IPC: AgyMolden -> Agemacs
        ipc_test_file = Path(tmpd) / "from_agymolden.inp"
        ipc_test_file.write_text("! HF def2-SVP\nline2\n", encoding="utf-8")
        sock_to_ag = QLocalSocket()
        from companion_bridge import ipc_server_name
        sock_to_ag.connectToServer(ipc_server_name("agemacs_companion_ipc"))
        assert sock_to_ag.waitForConnected(1000)
        sock_to_ag.write(
            json.dumps(
                {"action": "open", "files": [str(ipc_test_file)], "line": 2}
            ).encode("utf-8")
        )
        sock_to_ag.flush()
        sock_to_ag.waitForBytesWritten(1000)
        sock_to_ag.disconnectFromServer()
        for _ in range(10):
            app.processEvents()
        assert (
            win.current_file is not None
            and win.current_file.resolve() == ipc_test_file.resolve()
        )

        # Bidirectional IPC: Agemacs -> AgyMolden
        mock_srv_name = "agymolden_companion_ipc_test"
        QLocalServer.removeServer(mock_srv_name)
        mock_srv = QLocalServer()
        assert mock_srv.listen(mock_srv_name)
        received_msgs: list[dict] = []

        def _on_mock_conn() -> None:
            while mock_srv.hasPendingConnections():
                cs = mock_srv.nextPendingConnection()
                if cs is not None:
                    cs.waitForReadyRead(500)
                    raw_msg = (
                        bytes(cs.readAll()).decode("utf-8", errors="ignore").strip()
                    )
                    cs.disconnectFromServer()
                    if raw_msg:
                        received_msgs.append(json.loads(raw_msg))

        mock_srv.newConnection.connect(_on_mock_conn)
        try:
            assert (
                win._launch_or_send_agymolden(
                    ipc_test_file, prompt_if_missing=False, _server_name=mock_srv_name
                )
                is True
            )
            for _ in range(10):
                app.processEvents()
            assert len(received_msgs) == 1
            assert received_msgs[0]["action"] == "open"
            assert Path(received_msgs[0]["file"]).resolve() == ipc_test_file.resolve()
        finally:
            mock_srv.close()
            QLocalServer.removeServer(mock_srv_name)

        # AppImage discovery for AgyMolden
        appimg_dir = Path(tmpd) / "appimg_dir"
        appimg_dir.mkdir(exist_ok=True)
        fake_appimg = appimg_dir / "AgyMolden-x86_64.AppImage"
        fake_appimg.write_text("", encoding="utf-8")
        if os.name != "nt":
            assert (
                Path(_find_agymolden_appimage([appimg_dir])).resolve()
                == fake_appimg.resolve()
            )

        # 52. Dynamic UI scaling of chrome, clickability cursors, 1-click Run/Stop button, & theme_manager
        import theme_manager

        assert hasattr(theme_manager, "ThemeManagerMixin")
        assert '"theme_manager"' in (repo_root / "pyproject.toml").read_text(
            encoding="utf-8"
        )

        orig_s52 = win._ui_scale
        try:
            win.set_ui_scale(1.5, scale_editor=False, remember=False)
            pane_s52 = win._active_pane()
            assert pane_s52.header.height() >= 36
            assert pane_s52.btn_split_h.width() >= 32
            assert win.emacs_modeline.height() >= 32
            assert win.emacs_hint_bar.height() >= 36
            assert win.pdf_preview._toolbar_height >= 50
            assert win.md_preview._toolbar_height >= 50
            assert win.qm_nav.maximumWidth() >= 480
            assert win.file_tree.maximumWidth() >= 340

            assert (
                pane_s52.btn_split_h.cursor().shape()
                == Qt.CursorShape.PointingHandCursor
            )
            assert win.run_button.cursor().shape() == Qt.CursorShape.PointingHandCursor
            assert (
                win.agymolden_button.cursor().shape()
                == Qt.CursorShape.PointingHandCursor
            )
            assert (
                win.qm_nav.btn_load_calc.cursor().shape()
                == Qt.CursorShape.PointingHandCursor
            )
        finally:
            win.set_ui_scale(orig_s52, scale_editor=False, remember=False)

        # 1-click Run button triggers preview and script execution, returning to ▶ Run after finish
        win.toggle_markdown_preview(False)
        btn_txt = Path(tmpd) / "btn_preview.txt"
        btn_txt.write_text("Hello 1-click run\n", encoding="utf-8")
        win.open_file(str(btn_txt))
        win.run_button.click()
        assert not win.md_preview.isHidden()
        win.toggle_markdown_preview(False)

        win.close_other_panes()
        btn_py = Path(tmpd) / "btn_run.py"
        btn_py.write_text("print('RUN_BTN_OK')\n", encoding="utf-8")
        win.open_file(str(btn_py))
        win.run_button.click()
        assert win._qm_process is not None
        win._qm_process.waitForFinished(5000)
        for _ in range(10):
            app.processEvents()
        assert win.run_button.text().startswith("▶ Run")
        assert (
            "RUN_BTN_OK" in win._all_editor_panes()[-1].current_editor().toPlainText()
        )
        win.close_other_panes()

        # Disabled QMNavigatorPane buttons carry explanatory tooltips
        win.qm_nav._update_step_buttons(-1)
        assert "Select an optimization step" in win.qm_nav.btn_step_geom.toolTip()
        win.qm_nav._update_mo_buttons(-1)
        assert "Select a molecular orbital" in win.qm_nav.btn_mo_energy.toolTip()

        # 53. Screen-safe dialogs, scaled split panes, QM Run/Stop sync, & collab_dialogs
        import collab_dialogs
        from PyQt6.QtWidgets import QDialog, QPushButton as _QPB, QVBoxLayout as _QVBL
        from keybindings import KeybindingsDialog
        from qm_runner import QMEnginesDialog
        from theme_manager import fit_dialog_to_screen

        assert hasattr(collab_dialogs, "CollabDialogsMixin")
        assert '"collab_dialogs"' in (repo_root / "pyproject.toml").read_text(
            encoding="utf-8"
        )

        test_dlg = QDialog(win)
        dl_lay = _QVBL(test_dlg)
        dl_btn = _QPB("OK", test_dlg)
        dl_lay.addWidget(dl_btn)
        tw, th = fit_dialog_to_screen(test_dlg, 460, 170, ui_scale=1.5)
        assert tw >= 460 and th >= 170
        assert dl_btn.cursor().shape() == Qt.CursorShape.PointingHandCursor

        # Newly split pane inherits active ui_scale immediately
        orig_s53 = win._ui_scale
        try:
            win.set_ui_scale(1.5, scale_editor=False, remember=False)
            win.split_pane(Qt.Orientation.Horizontal)
            new_split_pane = win._all_editor_panes()[-1]
            assert new_split_pane.header.height() >= 36
            assert new_split_pane.btn_split_h.width() >= 32
            win.close_other_panes()
        finally:
            win.set_ui_scale(orig_s53, scale_editor=False, remember=False)

        qm_dlg = QMEnginesDialog(win)
        assert (
            qm_dlg.findChildren(_QPB)[0].cursor().shape()
            == Qt.CursorShape.PointingHandCursor
        )
        kb_dlg = KeybindingsDialog(win)
        assert (
            kb_dlg.findChildren(_QPB)[0].cursor().shape()
            == Qt.CursorShape.PointingHandCursor
        )

        # run_qm_input uses _start_streaming_process and resets Run button after finish
        fake_orca_53 = Path(tmpd) / ("orca.exe" if os.name == "nt" else "orca")
        fake_orca_53.write_text(
            "#!/bin/sh\necho 'ORCA TERMINATED NORMALLY'\n", encoding="utf-8"
        )
        fake_orca_53.chmod(0o755)
        qm_inp_53 = Path(tmpd) / "qm_btn_test.inp"
        qm_inp_53.write_text("! HF def2-SVP\n* xyz 0 1\nH 0 0 0\n*\n", encoding="utf-8")
        win.open_file(str(qm_inp_53))
        from qm_runner import get_qm_route as _gqr, save_qm_route as _sqr

        prev_orca_53 = _gqr("orca")
        try:
            _sqr("orca", str(fake_orca_53))
            assert win.run_qm_input(forced_code="orca") is True
            assert win._qm_process is not None
            win._qm_process.waitForFinished(5000)
            app.processEvents()
            assert win.run_button.text().startswith("▶ Run")
        finally:
            _sqr("orca", prev_orca_53)
            win.close_other_panes()

        # 54. Every pane has an X close button and mode-specific close key
        from PyQt6.QtTest import QTest as _QTest54

        for side_w in (
            win.file_tree,
            win.outline_list,
            win.qm_nav,
            win.md_preview,
            win.pdf_preview,
            win.tex_log_list,
        ):
            assert hasattr(side_w, "_pane_close_btn")
            side_w.show()
            app.processEvents()
            assert side_w.isVisible()
            side_w._pane_close_btn.click()
            app.processEvents()
            assert side_w.isHidden()

        # Standard mode: Ctrl+W closes split pane and updates tooltip
        win.set_mode("standard")
        assert "Ctrl+W" in win._all_editor_panes()[0].btn_close_pane.toolTip()
        win.split_pane(Qt.Orientation.Horizontal)
        assert len(win._all_editor_panes()) == 2
        _QTest54.keyClick(win.editor, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
        app.processEvents()
        assert len(win._all_editor_panes()) == 1

        # Emacs mode: C-x 0 closes split pane
        win.set_mode("emacs")
        assert "C-x 0" in win._all_editor_panes()[0].btn_close_pane.toolTip()
        win.split_pane(Qt.Orientation.Horizontal)
        assert len(win._all_editor_panes()) == 2
        _QTest54.keyClick(win.editor, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier)
        _QTest54.keyClick(win.editor, Qt.Key.Key_0)
        app.processEvents()
        assert len(win._all_editor_panes()) == 1

        # Vim mode: C-w c closes split pane
        win.set_mode("vim")
        assert "C-w c" in win._all_editor_panes()[0].btn_close_pane.toolTip()
        win.split_pane(Qt.Orientation.Horizontal)
        assert len(win._all_editor_panes()) == 2
        _QTest54.keyClick(win.editor, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
        _QTest54.keyClick(win.editor, Qt.Key.Key_C)
        app.processEvents()
        assert len(win._all_editor_panes()) == 1
        win.set_mode("emacs")

    # 55. Auto-BibTeX detection (_needs_bibtex)
    with tempfile.TemporaryDirectory() as tmpdir:
        from tex_tools import _needs_bibtex

        p = Path(tmpdir)
        tex = p / "main.tex"
        tex.write_text(
            "\\documentclass{article}\\begin{document}\\cite{a}\\bibliography{refs}\\end{document}",
            encoding="utf-8",
        )
        assert not _needs_bibtex(tex), "no .aux yet -> False"
        (p / "main.aux").write_text(
            "\\citation{a}\n\\bibdata{refs}\n", encoding="utf-8"
        )
        assert _needs_bibtex(tex), "missing .bbl with citation -> True"
        (p / "refs.bib").write_text("@article{a, title={X}}\n", encoding="utf-8")
        (p / "main.bbl").write_text(
            "\\begin{thebibliography}{1}\\end{thebibliography}\n", encoding="utf-8"
        )
        assert not _needs_bibtex(tex), "up-to-date .bbl -> False"

    # 56. Overleaf-style inline comments & replies (CommentStore)
    with tempfile.TemporaryDirectory() as tmpdir:
        from comments_pane import CommentStore

        root = Path(tmpdir)
        store = CommentStore(root)
        t = store.add_thread(
            "main.tex", 42, "Alice", "Check this citation", quote="\\cite{a}"
        )
        assert len(store.threads) == 1
        assert store.add_reply(t["id"], "Bob", "Fixed!")
        assert store.set_resolved(t["id"], True)
        reloaded = CommentStore(root)
        assert len(reloaded.threads) == 1
        assert len(reloaded.threads[0]["messages"]) == 2
        assert reloaded.threads[0]["resolved"] is True
        assert reloaded.delete_thread(t["id"])
        assert len(CommentStore(root).threads) == 0

    # 57. Session preferences persistence (pdf_dpi, pdf_invert_colors, tex_engine)
    win.set_pdf_dpi(300)
    win.pdf_preview.set_invert_colors(True)
    win.set_tex_engine("xelatex")
    win.save_preferences()
    win._pdf_dpi = 150
    win.pdf_preview.invert_colors = False
    win._tex_engine = "pdflatex"
    win.load_preferences()
    assert win._pdf_dpi == 300, f"expected 300, got {win._pdf_dpi}"
    assert win.pdf_preview.invert_colors is True, "expected invert_colors True"
    assert win._tex_engine == "xelatex", f"expected xelatex, got {win._tex_engine}"

    # 58. LaTeX error list deduplication & header summary
    dup_log = "! File ended while scanning use of \\@writefile.\n" + (
        "! Text line contains an invalid character.\nl.1 ...@^^@\n" * 10
    )
    win._populate_tex_errors(dup_log)
    assert not win.tex_log_list.isHidden(), (
        "expected tex_log_list to be visible on error"
    )
    assert win.tex_log_list.count() >= 3, (
        f"expected header + distinct entries, got {win.tex_log_list.count()}"
    )
    assert any("×10" in win.tex_log_list.item(i).text() for i in range(win.tex_log_list.count())), (
        "expected repeat count ×10 in tex_log_list"
    )

    # 59. Shared project banner, per-file WSS memory, and Recent Files indicator
    with tempfile.TemporaryDirectory() as td:
        proj_dir = Path(td) / "paper-demo"
        proj_dir.mkdir()
        (proj_dir / ".agemacs-collab.json").write_text(
            json.dumps(
                {
                    "project": "paper-demo-abc123",
                    "server": "wss://relay.example.dev",
                    "base": {},
                }
            ),
            encoding="utf-8",
        )
        tex_f = proj_dir / "main.tex"
        tex_f.write_text(
            "\\documentclass{article}\n\\begin{document}Hi\\end{document}\n",
            encoding="utf-8",
        )
        win.open_file(str(tex_f))
        assert not win.shared_doc_banner.isHidden(), (
            "expected shared_doc_banner visible for shared project"
        )
        assert "paper-demo-abc123" in win.shared_banner_label.text()
        assert not win.btn_shared_push.isEnabled(), (
            "expected Push disabled when shared project has no modifications"
        )
        # Disk modification relative to synced base enables Push
        (proj_dir / ".agemacs-collab.json").write_text(
            json.dumps(
                {
                    "project": "paper-demo-abc123",
                    "server": "wss://relay.example.dev",
                    "base": {"main.tex": "0" * 64},
                }
            ),
            encoding="utf-8",
        )
        win._update_shared_doc_banner()
        assert win.btn_shared_push.isEnabled(), (
            "expected Push enabled when main.tex differs from synced base"
        )
        # When project files match synced base and editor is clean, Push must be disabled
        import hashlib

        base_hash = hashlib.sha256(tex_f.read_bytes()).hexdigest()
        (proj_dir / ".agemacs-collab.json").write_text(
            json.dumps(
                {
                    "project": "paper-demo-abc123",
                    "server": "wss://relay.example.dev",
                    "base": {"main.tex": base_hash},
                }
            ),
            encoding="utf-8",
        )
        win._update_shared_doc_banner()
        assert not win.btn_shared_push.isEnabled(), (
            "expected Push disabled when shared project matches synced base"
        )
        win.editor.document().setModified(True)
        assert win.btn_shared_push.isEnabled(), (
            "expected Push enabled when editor document is modified"
        )
        win.editor.document().setModified(False)
        assert not win.btn_shared_push.isEnabled(), (
            "expected Push disabled again when editor modification is cleared"
        )
        assert win.windowTitle().startswith("☁ "), (
            f"expected cloud prefix in title, got {win.windowTitle()}"
        )
        win._save_collab_prefs(
            "wss://relay.example.dev", "paper-demo-abc123/main.tex", "Tester"
        )
        assert str(tex_f.resolve()) in win._collab_file_links
        assert (
            win._collab_file_links[str(tex_f.resolve())]["server"]
            == "wss://relay.example.dev"
        )
        # Recent files should mark shared file with cloud icon
        win._refresh_recent_menu()
        assert any(a.text().startswith("☁ ") for a in win.recent_menu.actions())

    # 60. CSV/TSV to LaTeX table helper & Paste Clipboard as LaTeX Table
    from tex_tools import csv_to_latex_table

    tsv_tbl = csv_to_latex_table(
        "Method\tE_rel (kcal/mol)\tErr%\nHF\t0.0\t12.3\nCCSD(T)\t-4.2\t0.5"
    )
    assert tsv_tbl is not None
    assert (
        "\\toprule" in tsv_tbl and "\\midrule" in tsv_tbl and "\\bottomrule" in tsv_tbl
    )
    assert "E\\_rel (kcal/mol)" in tsv_tbl and "Err\\%" in tsv_tbl
    assert "\\begin{tabular}{lcc}" in tsv_tbl
    csv_tbl = csv_to_latex_table('"A, 1",B\n10,20', use_booktabs=False)
    assert csv_tbl is not None and "\\hline" in csv_tbl and "A, 1 & B \\\\" in csv_tbl
    assert csv_to_latex_table("   \n  ") is None
    win.new_tab()
    QApplication.clipboard().setText("X\tY\n1\t2")
    win.tex_paste_as_table()
    assert (
        "\\toprule" in win.editor.toPlainText()
        and "1 & 2 \\\\" in win.editor.toPlainText()
    )

    # 61. TexProMixin: outline, math hover extraction, track changes, templates, snapshots/diff, .build/ toggle
    from tex_pro_tools import (
        TEX_TEMPLATES,
        apply_track_changes,
        diff_tex_texts,
        extract_math_at_pos,
        extract_tex_outline,
    )

    assert len(TEX_TEMPLATES) >= 7 and "ACS (achemso)" in TEX_TEMPLATES
    sample_tex = "\\section{Intro}\n\\label{sec:intro}\n% TODO: add refs\n\\subsection{Sub}\n$E = mc^2$\n"
    outline = extract_tex_outline(sample_tex)
    assert [e["kind"] for e in outline] == ["section", "label", "todo", "subsection"]
    assert outline[0]["line"] == 1 and outline[3]["line"] == 4
    math_pos = sample_tex.index("mc^2")
    assert extract_math_at_pos(sample_tex, math_pos) == "$E = mc^2$"
    assert extract_math_at_pos(sample_tex, 0) is None
    tc_src = "Hello \\added{new }\\deleted{old }world"
    assert apply_track_changes(tc_src, accept=True) == "Hello new world"
    assert apply_track_changes(tc_src, accept=False) == "Hello old world"
    assert "+new line" in diff_tex_texts("a\n", "a\nnew line\n")
    from PyQt6.QtCore import QSettings as _QSettings

    _qs = _QSettings("AgyEditor", "agemacs")
    _saved_qs = {
        k: _qs.value(k)
        for k in ("tex/use_build_dir", "ui/show_ribbon", "ui/ribbon_actions")
    }
    try:
        win.toggle_tex_build_dir(True)
        assert win._tex_use_build_dir() is True
        win.toggle_tex_build_dir(False)
        assert win._tex_use_build_dir() is False

        # 62. Toggleable, context-aware, customizable ActionRibbon (isolated QSettings)
        from ribbon_bar import CustomizeRibbonDialog, category_for_path

        assert category_for_path(Path("paper.tex")) == "tex"
        assert category_for_path(Path("calc.inp")) == "qm"
        assert category_for_path(Path("script.py")) == "py"
        assert category_for_path(Path("notes.md")) == "md"
        assert category_for_path(None) == "common"
        win.toggle_action_ribbon(True)
        assert win.action_ribbon.isHidden() is False
        dlg_def = CustomizeRibbonDialog(set(), win)
        dlg_def._reset_defaults()
        win.action_ribbon.set_enabled_ids(dlg_def.selected_ids(), Path("paper.tex"))
        assert win.act_tex_compile in [
            b.defaultAction() for b in win.action_ribbon._buttons
        ]
        assert win.action_ribbon._action_map["tex_spell"] is win.act_spell
        # Overleaf/TeXstudio ribbon additions: default-on (Math $, Figure, Symbols) & customizable actions
        for aid in (
            "tex_inline_math",
            "tex_figure",
            "tex_symbols",
            "tex_underline",
            "tex_code",
            "tex_frac",
            "tex_itemize",
            "tex_enumerate",
            "tex_label",
            "tex_comment",
        ):
            assert aid in win.action_ribbon._action_map, f"missing ribbon action {aid}"
        assert {"tex_inline_math", "tex_figure", "tex_symbols"}.issubset(
            dlg_def.selected_ids()
        )
        win.new_tab()
        win.editor.setPlainText("plot.png")
        win.editor.selectAll()
        win._insert_tex_figure()
        assert (
            "\\includegraphics[width=0.8\\linewidth]{plot.png}"
            in win.editor.toPlainText()
        )
        win.editor.setPlainText("line 1\nline 2")
        win.editor.selectAll()
        win._toggle_tex_comment()
        assert win.editor.toPlainText() == "% line 1\n% line 2"
        win.editor.selectAll()
        win._toggle_tex_comment()
        assert win.editor.toPlainText() == "line 1\nline 2"
        win.resize(1280, 720)
        app.processEvents()
        assert win.minimumSizeHint().width() <= 1280
        win.toggle_zen_mode(True)
        assert (
            win.action_ribbon.isHidden() is True
            and win.zen_exit_btn.isHidden() is False
        )
        win.zen_exit_btn.click()
        assert (
            win.action_ribbon.isHidden() is False
            and win.zen_exit_btn.isHidden() is True
        )
        win.action_ribbon.set_enabled_ids({"save", "tex_synctex"}, Path("paper.tex"))
        assert [b.defaultAction() for b in win.action_ribbon._buttons] == [
            win.act_save,
            win._ribbon_tex_acts["tex_synctex"],
        ]
        dlg = CustomizeRibbonDialog({"save"}, win)
        dlg._reset_defaults()
        assert "tex_compile" in dlg.selected_ids()
        win.toggle_action_ribbon(False)
        assert win.action_ribbon.isHidden() is True

        # 63. PDF Fit Width default cropping, centering (zero horizontal overflow), Fit vs Fit W toggle, SyncTeX xr mapping
        from PyQt6.QtGui import QImage as _QImage, QColor as _QColor

        _img = _QImage(800, 1000, _QImage.Format.Format_RGB32)
        _img.fill(_QColor(255, 255, 255))
        for _y in range(100, 900, 10):
            for _x in range(200, 650, 4):
                _img.setPixelColor(_x, _y, _QColor(0, 0, 0))
        win.resize(1200, 800)
        win.pdf_preview.show()
        win._set_preview_half_window(win.pdf_preview)
        app.processEvents()
        win.pdf_preview.pixmaps = [QPixmap.fromImage(_img)]
        win.pdf_preview.btn_fit_width.click()
        for _ in range(5):
            app.processEvents()
        _lf, _rf = win.pdf_preview._crop_box
        assert (
            win.pdf_preview.fit_width_mode is True
            and win.pdf_preview.btn_fit_width.isChecked() is True
        )
        assert 0.21 <= _lf <= 0.25 and 0.81 <= _rf <= 0.86
        assert win.pdf_preview.horizontalScrollBar().maximum() == 0
        assert abs(win.pdf_preview._map_click_xr(0.5) - ((_lf + _rf) / 2.0)) < 1e-6
        win.pdf_preview.zoom(0.0)
        assert (
            win.pdf_preview.fit_width_mode is False
            and win.pdf_preview._crop_box == (0.0, 1.0)
        )
        win.pdf_preview.hide()

        # 64. Non-modal Document Outline jump + flash_line + isolated .build/ end-to-end compile
        win.new_tab()
        win.editor.setPlainText(
            "\\documentclass{article}\n\\begin{document}\n\\section{First}\nText\n\\subsection{Second}\nMore\n\\end{document}\n"
        )
        win.tex_show_outline()
        assert (
            hasattr(win, "_outline_dialog") and win._outline_dialog.isModal() is False
        )
        _ol_list = win._outline_dialog.findChild(type(win.tex_log_list))
        assert _ol_list is not None and _ol_list.count() == 2
        _ol_list.setCurrentRow(1)
        _ol_list.itemClicked.emit(_ol_list.item(1))
        assert win.editor.textCursor().blockNumber() + 1 == 5
        win._outline_dialog.close()

        import shutil as _shutil

        if _shutil.which("pdflatex"):
            with tempfile.TemporaryDirectory() as _btd:
                _btex = Path(_btd) / "btest.tex"
                _btex.write_text(
                    "\\documentclass{article}\n\\begin{document}\nHello build dir.\n\\end{document}\n",
                    encoding="utf-8",
                )
                win.open_file(str(_btex))
                win.toggle_tex_build_dir(True)
                win.tex_compile_and_view()
                if getattr(win, "_tex_worker", None):
                    win._tex_worker.wait(30000)
                for _ in range(5):
                    app.processEvents()
                assert (Path(_btd) / ".build" / "btest.aux").exists()
                assert not (Path(_btd) / "btest.aux").exists()
                assert (Path(_btd) / "btest.pdf").exists()
                win.tex_clean_aux()
                assert not (Path(_btd) / ".build" / "btest.aux").exists()
                win.toggle_tex_build_dir(False)

                # 65. Regression: default centered fit-width overrides stale saved pdf_zoom
                win.pdf_preview.fit_width_mode = True
                win._pdf_zoom = 1.35
                win._show_pdf_in_pane(Path(_btd) / "btest.pdf")
                if getattr(win.pdf_preview, "_worker", None):
                    win.pdf_preview._worker.wait(10000)
                for _ in range(10):
                    app.processEvents()
                _p = win.pdf_preview
                assert _p.fit_width_mode is True
                assert abs(_p.zoom_factor - 1.0) < 1e-6
                assert _p.horizontalScrollBar().maximum() == 0
                assert _p.pdf_layout.count() > 1
                _lbl = _p.pdf_layout.itemAt(1).widget()
                _vp_w = _p.viewport().width()
                assert _lbl.width() == max(200, _vp_w - 20)
                _left_gap = _lbl.x()
                _right_gap = _vp_w - (_lbl.x() + _lbl.width())
                assert abs(_left_gap - _right_gap) <= 2, (
                    f"Not centered: {_left_gap} vs {_right_gap}"
                )
                _p.hide()

        # 66. Obsidian Vault Compatibility (SKIP_DIRS, YAML frontmatter, ![[embeds]], [[WikiLinks]], callouts, Ctrl+Click nav)
        from collab_project import SKIP_DIRS as _SKIP_DIRS
        from preview_pane import preprocess_obsidian_markdown, resolve_obsidian_target

        assert ".obsidian" in _SKIP_DIRS
        with tempfile.TemporaryDirectory() as _vtd:
            _vroot = Path(_vtd)
            (_vroot / ".obsidian").mkdir()
            (_vroot / "notes").mkdir()
            (_vroot / "assets").mkdir()
            _img = _vroot / "assets" / "plot.png"
            _img.write_bytes(b"PNG")
            _sub = _vroot / "notes" / "SubNote.md"
            _sub.write_text("# SubNote\nBody\n", encoding="utf-8")
            _main = _vroot / "Index.md"
            _md_src = (
                "---\ntitle: Lab Log\ntags: qm, dft\n---\n"
                "See [[SubNote|My Alias]] and ![[plot.png|320]].\n"
                "> [!TIP] Quick Hint\n> Use tight SCF.\n"
            )
            _main.write_text(_md_src, encoding="utf-8")
            _pp = preprocess_obsidian_markdown(_md_src, base_dir=_vroot)
            assert "**title:** Lab Log" in _pp and "---" not in _pp.splitlines()[0]
            assert "[My Alias](obsidian://SubNote)" in _pp
            assert "width='320'" in _pp and _img.as_uri() in _pp
            assert "> **💡 Quick Hint**" in _pp
            assert resolve_obsidian_target("SubNote#Sec|Alias", _vroot) == _sub
            win.open_file(str(_main))
            win._open_obsidian_wikilink("SubNote")
            assert (
                win.current_file is not None
                and win.current_file.resolve() == _sub.resolve()
            )
            win.open_file(str(_main))
            win._open_obsidian_wikilink("BrandNewNote")
            assert (_vroot / "BrandNewNote.md").is_file()

        # 67. Phase 2 LaTeX Ergonomics (count_latex_words, \begin{env} auto-close, image drop)
        from PyQt6.QtCore import QEvent as _QEvent
        from PyQt6.QtGui import QKeyEvent as _QKeyEvent
        from tex_tools import count_latex_words

        _tex_wc_src = (
            "\\documentclass{article}\n\\usepackage{amsmath}\n"
            "\\begin{document}\n"
            "% ignored comment words\n"
            "\\section{Hello World}\n"
            "This is \\textbf{bold} text with $x^2 + y^2 = z^2$ and \\cite{ref1}.\n"
            "\\end{document}\n"
        )
        assert count_latex_words(_tex_wc_src) == 8, (
            f"unexpected word count: {count_latex_words(_tex_wc_src)}"
        )
        win.new_tab()
        win.editor.set_mode("standard")
        win.editor.setPlainText("  \\begin{equation}")
        _c = win.editor.textCursor()
        _c.movePosition(_c.MoveOperation.End)
        win.editor.setTextCursor(_c)
        win.editor.keyPressEvent(
            _QKeyEvent(
                _QEvent.Type.KeyPress,
                Qt.Key.Key_Return,
                Qt.KeyboardModifier.NoModifier,
                "\r",
            )
        )
        assert (
            win.editor.toPlainText() == "  \\begin{equation}\n      \n  \\end{equation}"
        )
        assert win.editor.textCursor().blockNumber() == 1
        with tempfile.TemporaryDirectory() as _itd:
            _ip = Path(_itd)
            (_ip / "figs").mkdir()
            _img_f = _ip / "figs" / "spectrum.png"
            _img_f.write_bytes(b"PNG")
            _tf = _ip / "paper.tex"
            _tf.write_text("", encoding="utf-8")
            win.open_file(str(_tf))
            win._on_editor_image_dropped(str(_img_f))
            assert (
                "\\includegraphics[width=0.8\\linewidth]{figs/spectrum.png}"
                in win.editor.toPlainText()
            )
            _mf = _ip / "notes.md"
            _mf.write_text("", encoding="utf-8")
            win.open_file(str(_mf))
            win._on_editor_image_dropped(str(_img_f))
            assert "![spectrum](figs/spectrum.png)" in win.editor.toPlainText()

        # 68. Phase 3 Scientific Scripting (# %% Jupyter-style Python cell extraction)
        from qm_runner import extract_python_cell

        assert extract_python_cell("x = 1\nprint(x)\n", 1) is None
        _cell_src = "# %% Cell 1\na = 10\nprint(a)\n# %% Cell 2\nb = 20\nprint(b)\n"
        _c1 = extract_python_cell(_cell_src, 2)
        assert (
            _c1 is not None
            and _c1[0] == "a = 10\nprint(a)"
            and (_c1[1], _c1[2]) == (1, 3)
        )
        _c2 = extract_python_cell(_cell_src, 5)
        assert (
            _c2 is not None
            and _c2[0] == "b = 20\nprint(b)"
            and (_c2[1], _c2[2]) == (4, 6)
        )

        # 69. Unified Ctrl+Alt+... LaTeX hotkeys (zero conflict across Standard/Emacs/Vim) + Ctrl+Alt+Return for Beamer slide
        from keybindings import check_keybinding_conflict

        _reg = {e["id"]: e["default"] for e in win._keybinding_registry}
        assert _reg["tex.slide"] == "Ctrl+Alt+Return"
        for _tid in (
            "tex.bold",
            "tex.italic",
            "tex.underline",
            "tex.section",
            "tex.inline_math",
            "tex.equation",
            "tex.figure",
            "tex.symbols",
            "tex.cite",
            "tex.ref",
            "tex.label",
            "tex.comment",
        ):
            assert _tid in _reg and _reg[_tid].startswith("Ctrl+Alt+"), (
                f"expected Ctrl+Alt+ for {_tid}, got {_reg.get(_tid)}"
            )
            for _m in ("standard", "emacs", "vim"):
                _, _reason = check_keybinding_conflict(_reg[_tid], mode=_m)
                assert not _reason, (
                    f"unexpected conflict for {_tid} ({_reg[_tid]}) in {_m}: {_reason}"
                )

        # 70. Multi-tab session persistence (session_tabs + active file + window_geometry)
        with tempfile.TemporaryDirectory() as _std:
            _sp = Path(_std)
            _f1 = _sp / "one.tex"
            _f2 = _sp / "two.md"
            _f1.write_text("line1\nline2\nline3\n", encoding="utf-8")
            _f2.write_text("# Note\nline2\n", encoding="utf-8")
            _prefs_p = win._prefs_path()
            _orig_prefs = (
                _prefs_p.read_text(encoding="utf-8") if _prefs_p.exists() else None
            )
            try:
                _prefs_p.parent.mkdir(parents=True, exist_ok=True)
                _prefs_p.write_text(
                    json.dumps(
                        {
                            "session_tabs": [
                                {"file": str(_f1), "line": 3},
                                {"file": str(_f2), "line": 2},
                            ],
                            "last_file": str(_f1),
                            "last_line": 3,
                            "window_geometry": [10, 10, 1180, 740],
                        }
                    ),
                    encoding="utf-8",
                )
                _win2 = MainWindow()
                from codeeditor import CodeEditor as _CodeEditor

                _opened = {
                    str(getattr(ed, "_file_path", ""))
                    for ed in _win2.findChildren(_CodeEditor)
                    if getattr(ed, "_file_path", None)
                }
                assert str(_f1) in _opened and str(_f2) in _opened, (
                    f"expected both session tabs restored, got {_opened}"
                )
                assert (
                    _win2.current_file is not None
                    and _win2.current_file.resolve() == _f1.resolve()
                )
                assert _win2.editor.textCursor().blockNumber() + 1 == 3
                _win2.close()
            finally:
                if _orig_prefs is None:
                    _prefs_p.unlink(missing_ok=True)
                else:
                    _prefs_p.write_text(_orig_prefs, encoding="utf-8")

        # 71. Code-quality safeguard: no duplicate non-property methods in MainWindow
        import ast as _ast
        from collections import Counter as _Counter

        _mw_tree = _ast.parse(
            (Path(__file__).parent / "mainwindow.py").read_text(encoding="utf-8")
        )
        for _node in _mw_tree.body:
            if isinstance(_node, _ast.ClassDef) and _node.name == "MainWindow":
                _mc = _Counter(
                    n.name
                    for n in _node.body
                    if isinstance(n, _ast.FunctionDef) and not n.decorator_list
                )
                _dups = {k: v for k, v in _mc.items() if v > 1}
                assert not _dups, f"Duplicate MainWindow methods found: {_dups}"

        # 72. Offline presence banner & Overleaf-style Project Chat panel
        from chat_pane import format_chat_entry_html

        _ch_html = format_chat_entry_html(
            {"user": "Alice", "text": "Ready to submit!", "ts": 1700000000000}
        )
        assert "Alice" in _ch_html and "Ready to submit!" in _ch_html
        with tempfile.TemporaryDirectory() as _ctd:
            _cp = Path(_ctd) / "chat-proj"
            _cp.mkdir()
            (_cp / ".agemacs-collab.json").write_text(
                json.dumps(
                    {
                        "project": "chat-proj-xyz",
                        "server": "wss://relay.example.dev",
                        "base": {},
                    }
                ),
                encoding="utf-8",
            )
            _cf = _cp / "main.tex"
            _cf.write_text("hi\n", encoding="utf-8")
            win.open_file(str(_cf))
            win._apply_offline_presence("chat-proj-xyz", ["Alice", "Bob"])
            assert "2 online: Alice, Bob" in win.shared_banner_label.text()
            win._on_project_chat_history(
                [{"user": "Alice", "text": "Hello", "ts": 1700000000000}]
            )
            win._on_project_chat(
                {"user": "Bob", "text": "Hi Alice", "ts": 1700000060000}
            )
            assert win._chat_unread == 1
            win.toggle_chat_panel()
            assert win._chat_unread == 0 and win._chat_dock.isVisible()
            assert "Hi Alice" in win._chat_panel.history.toPlainText()
            win.toggle_chat_panel()

        # 73. Full-window Pen / Annotate overlay (ported from AgyMolden)
        win.toggle_annotation_overlay(True)
        assert win.annotation_overlay is not None
        assert win.annotation_overlay.parentWidget() is win.centralWidget()
        assert not win.annotation_overlay.testAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )
        win.toggle_annotation_overlay(False)
        assert win.annotation_overlay.testAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents
        )

        # 74. My Shared Projects discovery list
        with tempfile.TemporaryDirectory() as _spd:
            _sp_root = Path(_spd) / "my-shared-paper"
            _sp_root.mkdir()
            (_sp_root / ".agemacs-collab.json").write_text(
                json.dumps(
                    {
                        "project": "my-shared-paper-999",
                        "server": "wss://relay.example.dev",
                        "base": {},
                    }
                ),
                encoding="utf-8",
            )
            (_sp_root / "main.tex").write_text(
                "\\documentclass{article}\n", encoding="utf-8"
            )
            win._known_shared_projects = [str(_sp_root)]
            _found = win._discover_shared_projects()
            assert any(
                p["project"] == "my-shared-paper-999"
                and p["main_file"] == _sp_root / "main.tex"
                for p in _found
            )

            # 74b. Joining a shared project persists project folder & credentials
            from unittest.mock import patch as _mock_patch

            with (
                _mock_patch.object(
                    win, "_choose_project_folder", return_value=_sp_root
                ),
                _mock_patch.object(win.project_sync, "start"),
            ):
                win._known_shared_projects = []
                win.join_invite(
                    "wss://relay.example.dev/my-shared-paper-999/main.tex", user="Alice"
                )
                assert str(_sp_root) in win._known_shared_projects
                assert win._last_collab_host == "wss://relay.example.dev"
                assert win._last_collab_room == "my-shared-paper-999/main.tex"
                assert win._last_collab_user == "Alice"
                _saved = json.loads(win._prefs_path().read_text(encoding="utf-8"))
                assert str(_sp_root) in _saved.get("known_shared_projects", [])
                assert _saved.get("collab_host") == "wss://relay.example.dev"
                assert _saved.get("collab_room") == "my-shared-paper-999/main.tex"
                assert _saved.get("collab_user") == "Alice"

        # 75. PDF pane: Open External, In-PDF Search, and Clickable Links (non-regression)
        from PyQt6.QtGui import QDesktopServices, QPixmap
        from unittest.mock import patch as _mock_patch
        from pdf_pane import PdfViewerPane

        _pdf_pane = PdfViewerPane()
        _pdf_pane.resize(640, 800)
        _pdf_pane.show()
        _pdf_pane.apply_theme(None, light=True)
        _pdf_pane.apply_theme(None, light=False)
        assert _pdf_pane.open_external() is False
        with tempfile.TemporaryDirectory() as _pd:
            _dummy_pdf = Path(_pd) / "sample.pdf"
            _dummy_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
            _pdf_pane.current_pdf_path = _dummy_pdf
            with _mock_patch.object(
                QDesktopServices, "openUrl", return_value=True
            ) as _m_open:
                assert _pdf_pane.open_external() is True
                assert _m_open.called
                assert _m_open.call_args[0][0].toLocalFile() == str(
                    _dummy_pdf.resolve()
                )
        _pm1 = QPixmap(600, 800)
        _pm1.fill(Qt.GlobalColor.white)
        _pm2 = QPixmap(600, 800)
        _pm2.fill(Qt.GlobalColor.white)
        _pdf_pane.pixmaps = [_pm1, _pm2]
        _pdf_pane.fit_width_mode = False
        _pdf_pane.render_pages()
        _pdf_pane._page_texts = [
            "Introduction to Hartree-Fock and density functional theory.",
            "Second page mentions Hartree-Fock energy convergence.",
        ]
        _pdf_pane._page_links = {
            1: [
                {"rect": (0.1, 0.1, 0.3, 0.2), "dest_page": 2},
                {"rect": (0.5, 0.1, 0.8, 0.2), "uri": "https://example.org/paper"},
            ]
        }
        _pdf_pane.toggle_search_bar(True)
        assert _pdf_pane._search_bar_widget.isVisible()
        _matches = _pdf_pane.search_text("hartree-fock")
        assert len(_matches) == 2 and _matches[0][0] == 1 and _matches[1][0] == 2
        assert _pdf_pane.search_status.text() == "1 / 2"
        _pdf_pane.find_next()
        assert _pdf_pane.search_status.text() == "2 / 2"
        _pdf_pane.find_prev()
        assert _pdf_pane.search_status.text() == "1 / 2"
        assert _pdf_pane.search_text("nonexistent-token-xyz") == []
        assert _pdf_pane.search_status.text() == "No matches"
        _pdf_pane.toggle_search_bar(False)
        assert not _pdf_pane._search_bar_widget.isVisible()
        _synctex_clicks = []
        _pdf_pane.clicked.connect(lambda p, x, y: _synctex_clicks.append((p, x, y)))
        with _mock_patch.object(
            QDesktopServices, "openUrl", return_value=True
        ) as _m_uri:
            _pdf_pane._handle_page_click(1, 0.6, 0.15)  # external link
            assert (
                _m_uri.called
                and _m_uri.call_args[0][0].toString() == "https://example.org/paper"
            )
            assert len(_synctex_clicks) == 0
        _pdf_pane._handle_page_click(1, 0.2, 0.15)  # internal link -> page 2
        assert len(_synctex_clicks) == 0
        _pdf_pane._handle_page_click(1, 0.5, 0.5)  # normal click -> SyncTeX preserved
        assert len(_synctex_clicks) == 1 and _synctex_clicks[0][0] == 1
        _pdf_pane.close()
    finally:
        for _k, _v in _saved_qs.items():
            if _v is None:
                _qs.remove(_k)
            else:
                _qs.setValue(_k, _v)

    # Regression: Markdown visual mode LaTeX rendering (nested frac, sqrt, equation env, code-span protection)
    from PyQt6.QtWidgets import QTextEdit
    from preview_pane import _render_md_latex

    _md_latex_sample = (
        "# Heading\n"
        "Inline: $E = mc^2$, $\\alpha + \\beta_1$, $\\sqrt{\\frac{a}{b}}$, $\\bra{\\psi}\\hat{H}\\ket{\\psi}$, and `$not_math$`.\n\n"
        "$$\n\\frac{\\partial f}{\\partial x} = \\sum_{i=1}^n x_i\n$$\n\n"
        "\\begin{equation}\n\\left(\\frac{a}{b}\\right) \\approx \\hat{x}\n\\end{equation}\n\n"
        "$$\n\\begin{cases} x & x \\ge 0 \\\\ -x & x < 0 \\end{cases}\n$$\n\n"
        "Text: \\textbf{bold} and \\emph{italic}.\n"
    )
    _md_rendered = _render_md_latex(_md_latex_sample)
    assert "(∂ f)/(∂ x)" in _md_rendered
    assert "√((a)/(b))" in _md_rendered
    assert "⟨ψ|H\u0302|ψ⟩" in _md_rendered
    assert "`$not_math$`" in _md_rendered
    assert "x\u0302" in _md_rendered
    assert "**bold**" in _md_rendered and "*italic*" in _md_rendered
    _md_te = QTextEdit()
    _md_te.setMarkdown(_md_rendered)
    _md_plain = _md_te.toPlainText()
    assert "α + β1" in _md_plain
    assert "(∂ f)/(∂ x) = ∑i=1n xi" in _md_plain
    assert "$not_math$" in _md_plain
    assert "bold and italic." in _md_plain

    # 73. Batch 1-4: .agemacs.json, DOI/arXiv BibTeX, cite hover, clipboard image paste, word count, multi-cursor, follow mode, Python cells
    from project_config import save_project_config, load_project_config
    from tex_tools import (
        parse_doi_or_arxiv,
        build_arxiv_bibtex,
        extract_bibtex_key,
        lookup_bib_entry_summary,
    )
    from tex_pro_tools import save_clipboard_image_snippet
    from qm_runner import next_python_cell_line, prev_python_cell_line
    from PyQt6.QtGui import QImage

    with tempfile.TemporaryDirectory() as _btd:
        _root = Path(_btd)
        _sub = _root / "chapters"
        _sub.mkdir()
        _main_tex = _root / "main.tex"
        _main_tex.write_text(
            "\\documentclass{article}\n\\begin{document}Hi\\end{document}\n",
            encoding="utf-8",
        )
        _ch_tex = _sub / "ch1.tex"
        _ch_tex.write_text("Hello \\cite{einstein1905} world.\n", encoding="utf-8")
        (_root / "refs.bib").write_text(
            "@article{einstein1905,\n  author={Albert Einstein},\n  title={On the Electrodynamics},\n  year={1905}\n}\n",
            encoding="utf-8",
        )
        save_project_config(
            _root,
            {
                "tex_use_build_dir": True,
                "tex_engine": "xelatex",
                "tex_main_file": "main.tex",
            },
        )
        _fr, _fcfg = load_project_config(_ch_tex)
        assert _fr == _root and _fcfg["tex_engine"] == "xelatex"

        _mw = MainWindow()
        _mw.current_file = _ch_tex
        assert _mw._effective_tex_engine() == "xelatex"
        assert _mw._resolve_tex_root() == _main_tex.resolve()
        assert _mw._tex_use_build_dir() is True
        _dlg = _mw.open_project_settings_dialog()
        assert _dlg.isModal() is False
        _dlg.close()

        # BibTeX helpers & cite lookup
        assert parse_doi_or_arxiv("https://arxiv.org/abs/2301.12345v2") == (
            "arxiv",
            "2301.12345v2",
        )
        assert parse_doi_or_arxiv("https://doi.org/10.1021/jacs.0c01234") == (
            "doi",
            "10.1021/jacs.0c01234",
        )
        _atom = (
            '<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
            "<title>Quantum Test</title><published>2023-01-30T00:00:00Z</published>"
            "<author><name>Jane Doe</name></author></entry></feed>"
        )
        _abib = build_arxiv_bibtex(_atom, "2301.12345")
        assert extract_bibtex_key(_abib) == "doe2023arxiv"
        _summary = lookup_bib_entry_summary(_sub, "einstein1905")
        assert (
            _summary is not None
            and "Albert Einstein" in _summary
            and "1905" in _summary
        )

        # Clipboard image paste (.tex -> figures/, Obsidian .md -> assets/)
        _img = QImage(4, 4, QImage.Format.Format_RGB32)
        _img.fill(0xFFFFFFFF)
        _dest_tex, _snip_tex = save_clipboard_image_snippet(
            _img, _ch_tex, is_tex=True, stamp="test1"
        )
        assert _dest_tex.exists() and _dest_tex.parent.name == "figures"
        assert "\\includegraphics" in _snip_tex and "figures/img_test1.png" in _snip_tex
        (_root / ".obsidian").mkdir()
        _md_note = _root / "note.md"
        _dest_md, _snip_md = save_clipboard_image_snippet(
            _img, _md_note, is_tex=False, stamp="test2"
        )
        assert _dest_md.exists() and _dest_md.parent.name == "assets"
        assert _snip_md == "![img_test2](assets/img_test2.png)"

        # LaTeX-aware word count
        _mw.editor.setPlainText(
            "\\documentclass{article}\n\\begin{document}\nHello world % comment\n\\end{document}\n"
        )
        _mw.tex_word_count()
        assert "2 words" in _mw.statusBar().currentMessage()

        # Multi-cursor select_next_occurrence
        _mw.editor.setPlainText("atom H\natom O\natom H\n")
        _c = _mw.editor.textCursor()
        _c.setPosition(5)
        _mw.editor.setTextCursor(_c)
        assert _mw.editor.select_next_occurrence() is True
        assert _mw.editor.select_next_occurrence() is True
        _mw.editor._apply_multi_cursor_edit("insert", "He")
        assert _mw.editor.toPlainText() == "atom He\natom O\natom He\n"
        _mw.editor.clear_multi_cursors()

        # Collaborator follow mode toggle
        _mw._jump_to_collaborator({"name": "Alice", "line": 2, "col": 1})
        assert _mw._follow_collaborator_name == "Alice"
        _mw._jump_to_collaborator({"name": "Alice", "line": 2, "col": 1})
        assert _mw._follow_collaborator_name == ""

        # Python cell navigation
        _py_src = "# %%\na = 1\n# %%\nb = 2\n"
        assert next_python_cell_line(_py_src, 2) == 3
        assert prev_python_cell_line(_py_src, 4) == 3

    # 74. Drag-and-drop figure import (copy/convert into project + format-aware snippets)
    from tex_pro_tools import import_dropped_figure

    with tempfile.TemporaryDirectory() as _ftd:
        _proj = Path(_ftd) / "paper"
        _ext_dir = Path(_ftd) / "downloads"
        _proj.mkdir()
        _ext_dir.mkdir()
        _tex_f = _proj / "paper.tex"
        _tex_f.write_text(
            "\\documentclass{article}\n\\begin{document}\n\\end{document}\n",
            encoding="utf-8",
        )

        _ext_png = _ext_dir / "my plot.png"
        _qimg = QImage(4, 4, QImage.Format.Format_RGB32)
        _qimg.fill(0xFF0000FF)
        _qimg.save(str(_ext_png), "PNG")

        _d1, _s1, _n1 = import_dropped_figure(
            _ext_png, _tex_f, "\\documentclass{article}"
        )
        assert (
            _d1.exists()
            and _d1.parent == _proj / "figures"
            and _d1.name == "my_plot.png"
        )
        assert "\\includegraphics[width=0.8\\linewidth]{figures/my_plot.png}" in _s1
        assert "graphicx" in _n1

        _local_pdf = _proj / "existing.pdf"
        _local_pdf.write_bytes(b"%PDF-1.4")
        _d2, _s2, _ = import_dropped_figure(
            _local_pdf, _tex_f, "\\usepackage{graphicx}"
        )
        assert _d2 == _local_pdf.resolve()
        assert "{existing.pdf}" in _s2

        _ext_bmp = _ext_dir / "raw.bmp"
        _qimg.save(str(_ext_bmp), "BMP")
        _d3, _s3, _ = import_dropped_figure(_ext_bmp, _tex_f, "\\usepackage{graphicx}")
        assert _d3.suffix == ".png" and _d3.exists() and _d3.parent == _proj / "figures"
        assert "figures/raw.png" in _s3

        _ext_svg = _ext_dir / "vec.svg"
        _ext_svg.write_text(
            "<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10'></svg>",
            encoding="utf-8",
        )
        _d4, _s4, _ = import_dropped_figure(_ext_svg, _tex_f, "\\usepackage{svg}")
        assert _d4.suffix == ".svg" and "\\includesvg" in _s4

        (_proj / ".obsidian").mkdir()
        _md_f = _proj / "note.md"
        _d5, _s5, _ = import_dropped_figure(_ext_png, _md_f)
        assert _d5.parent == _proj / "assets" and _s5.startswith(
            "![my plot](assets/my_plot"
        )

        _d6, _s6, _ = import_dropped_figure(_ext_png, _proj / "index.html")
        assert _s6.startswith('<img src="figures/')
        _d7, _s7, _ = import_dropped_figure(_ext_png, _proj / "doc.rst")
        assert _s7.startswith(".. figure:: figures/")

    # 75. 1-Click LaTeX share detection, inline diff highlights, and Push Request (PR) safeguards
    from collab_dialogs import is_latex_project_dir
    from collab_pr import (
        approve_push_request,
        compute_line_diff_marks,
        create_push_request,
        list_push_requests,
        reject_push_request,
    )

    with tempfile.TemporaryDirectory() as _ptd:
        _proot = Path(_ptd) / "tex_proj"
        _plain = Path(_ptd) / "plain_proj"
        _proot.mkdir()
        _plain.mkdir()
        _ptex = _proot / "main.tex"
        _ptex.write_text("line1\nline2\nline3\n", encoding="utf-8")
        _pnote = _plain / "notes.txt"
        _pnote.write_text("hello", encoding="utf-8")
        assert is_latex_project_dir(_ptex) is True
        assert is_latex_project_dir(_pnote) is False

        # Inline diff highlights (light & dark)
        _added, _removed = compute_line_diff_marks("a\nb\nc\n", "a\nb2\nc\nd\n")
        assert 1 in _added and 3 in _added and 1 in _removed
        _mw2 = MainWindow()
        _mw2.editor.setPlainText("a\nb2\nc\nd\n")
        _a_cnt, _r_cnt = _mw2.editor.show_inline_diff("a\nb\nc\n", "a\nb2\nc\nd\n")
        assert _a_cnt == 2 and _r_cnt == 1 and len(_mw2.editor.extraSelections()) >= 2
        _mw2.editor.set_theme("dark")
        _mw2.editor._refresh_diff_highlights()
        _mw2.editor.clear_inline_diff()
        assert _mw2.editor._diff_added_lines == set()

        # Push Request: create, 3-way merge approve, path-traversal block, reject
        _pr1 = create_push_request(_proot, "main.tex", "alice", "line1\nline2\nline3\n", "line1\nline2\nline3_alice\n", "Update line 3")
        assert len(list_push_requests(_proot, "pending")) == 1
        # Owner edits line 1 simultaneously -> 3-way merge should succeed cleanly
        _ptex.write_text("line1_owner\nline2\nline3\n", encoding="utf-8")
        _ok, _, _target = approve_push_request(_proot, _pr1["id"], "owner")
        assert _ok is True and _target == _ptex.resolve()
        _merged_disk = _ptex.read_text(encoding="utf-8")
        assert "line1_owner" in _merged_disk and "line3_alice" in _merged_disk

        # Path traversal safeguard
        _pr_bad = create_push_request(_proot, "../escape.txt", "mallory", "", "pwned")
        _ok_bad, _msg_bad, _ = approve_push_request(_proot, _pr_bad["id"], "owner")
        assert _ok_bad is False and "unsafe path" in _msg_bad.lower()

        # Reject leaves target untouched
        _pr2 = create_push_request(_proot, "main.tex", "bob", _merged_disk, "wiped")
        _ok_rej, _ = reject_push_request(_proot, _pr2["id"], "owner", "No thanks")
        assert _ok_rej is True
        assert _ptex.read_text(encoding="utf-8") == _merged_disk

        # Non-modal dialogs
        _mw2.current_file = _ptex
        _d_pr = _mw2.open_review_pr_dialog()
        _d_cfg = _mw2.open_collab_settings_dialog()
        assert _d_pr.isModal() is False and _d_cfg.isModal() is False
        _d_pr.close()
        _d_cfg.close()

    # 76. External LaTeX reference detection & 1-click copy into project
    from collab_dialogs import find_external_latex_refs, copy_external_refs_into_project

    with tempfile.TemporaryDirectory() as _etd:
        _eproj = Path(_etd) / "paper"
        _eext = Path(_etd) / "outside_figs"
        _eproj.mkdir()
        _eext.mkdir()
        _ext_fig = _eext / "spectrum.png"
        _ext_fig.write_bytes(b"PNGDATA")
        _etex = _eproj / "main.tex"
        _etex.write_text("\\includegraphics{../outside_figs/spectrum.png}\n", encoding="utf-8")
        _refs = find_external_latex_refs(_eproj)
        assert len(_refs) == 1 and _refs[0][1] == "../outside_figs/spectrum.png"
        _copied = copy_external_refs_into_project(_eproj, _refs)
        assert _copied == 1
        assert (_eproj / "figures" / "spectrum.png").is_file()
        assert "figures/spectrum.png" in _etex.read_text(encoding="utf-8")
        assert find_external_latex_refs(_eproj) == []

    print("ALL SAFEGUARD TESTS PASSED", flush=True)
    if __name__ == "__main__":
        # All checks passed. Exit now, before this function's Qt objects are freed:
        # PyQt's teardown of the many widgets/sockets created above crashes
        # (SIGSEGV 139 / abort 134) on Python 3.14 + PyQt 6.11, turning a passing run
        # into a failing exit code. The app itself exits cleanly; only this test is affected.
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)


if __name__ == "__main__":
    run_tests()
