#!/usr/bin/env python3
"""Quick offscreen safeguard tests for AgyEditor."""

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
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
    ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_BraceLeft, Qt.KeyboardModifier.NoModifier, "{"))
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
    ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier, ""))
    assert ed._vim_state == "VISUAL_BLOCK"
    ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_J, Qt.KeyboardModifier.NoModifier, "j"))
    ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_L, Qt.KeyboardModifier.NoModifier, "l"))
    assert ed._rect_selection_bounds == (0, 1, 1, 3)
    assert len(ed._rect_selections()) == 2
    ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_D, Qt.KeyboardModifier.NoModifier, "d"))
    assert ed._vim_state == "NORMAL"
    assert ed.toPlainText() == "ade\n145\nvwxyz\n"
    assert ed._vim_register == "bc\n23"

    # Multi-line insert with I ... Esc
    c = ed.textCursor()
    c.setPosition(0)
    ed.setTextCursor(c)
    ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier, ""))
    ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_J, Qt.KeyboardModifier.NoModifier, "j"))
    ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_J, Qt.KeyboardModifier.NoModifier, "j"))
    ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_I, Qt.KeyboardModifier.ShiftModifier, "I"))
    assert ed._vim_state == "INSERT"
    ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_NumberSign, Qt.KeyboardModifier.NoModifier, "#"))
    ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier, ""))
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
        ev_enter = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier, "")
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
        ev_ctab = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier, "")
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
        assert abs(p_sizes[win.splitter.indexOf(win.editor_splitter)] - p_sizes[win.splitter.indexOf(win.pdf_preview)]) <= 2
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
    assert len(lint_chem_input("! B3LYP def2-SVP\n* xyz 0 1\nH 0 0 0\n", ext=".inp")) >= 1  # missing closing *
    assert lint_chem_input("! B3LYP def2-SVP\n* xyz 0 1\nH 0 0 0\n*\n", ext=".inp") == []
    assert len(lint_chem_input("#p B3LYP/6-31G Opt\n\nTitle\n\n0 1\nH 0 0 0", ext=".gjf")) >= 1  # missing trailing blank line
    assert lint_chem_input("#p B3LYP/6-31G Opt\n\nTitle\n\n0 1\nH 0 0 0\n\n", ext=".gjf") == []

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
    assert win.outline_list.count() == len(find_chem_outline_items(orca_out)) and win.outline_list.count() >= 3

    # 17. Chemistry format highlighters (.gjf, .pdb, .cif, .mol2, .molden, .bib), formula & TeX engine/assist
    from chem_tools import compute_molecular_formula
    for ext in (".gjf", ".pdb", ".cif", ".mol2", ".molden", ".bib"):
        ed.highlighter.set_extension(ext)
        assert len(ed.highlighter.rules) >= 2
    assert compute_molecular_formula("3\nwater\nO 0 0 0\nH 1 0 0\nH 0 1 0\n") == (3, "H2O")
    assert compute_molecular_formula("6\nbenzene\nC 0 0 0\nC 1 0 0\nH 0 1 0\nH 1 1 0\nH 2 0 0\nH 0 2 0\n") == (6, "C2H4")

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
    ed.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "\r"))
    assert "\\end{equation}" in ed.toPlainText()

    # 18. Relative energy & Boltzmann table, XYZ trajectory splitter, ghost-atom toggle, SLURM linter, folding & warnings
    from chem_tools import build_relative_energy_table, split_xyz_frames, toggle_ghost_atoms_text
    rel = build_relative_energy_table([
        ("conf_a", "FINAL SINGLE POINT ENERGY -100.0000\n"),
        ("conf_b", "FINAL SINGLE POINT ENERGY -99.9985\n"),
    ])
    assert len(rel["rows"]) == 2
    assert rel["rows"][0][2] == "0.00"
    assert abs(float(rel["rows"][0][4].rstrip("%")) + float(rel["rows"][1][4].rstrip("%")) - 100.0) < 0.2
    assert "\\begin{tabular}" in rel["latex_table"]

    traj = "2\nframe 1\nO 0 0 0\nH 1 0 0\n2\nframe 2\nO 0 0 0\nH 1.1 0 0\n"
    frames = split_xyz_frames(traj)
    assert len(frames) == 2 and "frame 2" in frames[-1]

    g_on = toggle_ghost_atoms_text("C 0.0 0.0 0.0\nH 1.0 0.0 0.0\n")
    assert "C-Bq" in g_on and "H-Bq" in g_on
    assert "C-Bq" not in toggle_ghost_atoms_text(g_on)

    with tempfile.TemporaryDirectory() as tmpd:
        inp_p = Path(tmpd) / "job.inp"
        inp_p.write_text("! B3LYP def2-SVP\n%pal nprocs 8 end\n* xyz 0 1\nH 0 0 0\n*\n", encoding="utf-8")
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
    win._on_tex_compile_done(Path("/tmp/fake.tex"), 0, "Overfull \\hbox (5.2pt too wide) in paragraph at lines 10--12\n")
    assert win.tex_log_list.isHidden() and win.tex_log_list.count() == 1
    win.toggle_tex_log_panel(True, remember=False)
    assert not win.tex_log_list.isHidden() and win.act_tex_log.isChecked()
    win._on_tex_compile_done(Path("/tmp/fake.tex"), 0, "Overfull \\hbox (5.2pt too wide) in paragraph at lines 10--12\n")
    assert not win.tex_log_list.isHidden() and win.tex_log_list.count() == 1
    win.toggle_tex_log_panel(False, remember=False)
    assert win.tex_log_list.isHidden() and not win.act_tex_log.isChecked()

    # 19. Keybindings Map, Emacs/Vim conflict detection & alternative suggestions
    from keybindings import KeybindingsDialog, check_keybinding_conflict, suggest_alternative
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
        tex_p.write_text("\\documentclass{article}\n\\begin{document}\nHello\n\\end{document}\n", encoding="utf-8")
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
        labels = [a.text().replace("&", "") for a in ctx_menu.actions() if not a.isSeparator()]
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
        dlg = CommandPaletteDialog([("Test Cmd", "Ctrl+T", "View", lambda: ran.append(1))], win)
        dlg._refresh("tst")
        assert dlg.list_widget.count() == 1
        dlg._execute_item(dlg.list_widget.currentItem())
        assert ran == [1]

        # 25. Project-local \cite / \ref completion across subdirectories
        sub = Path(tmpd) / "refs"
        sub.mkdir()
        (sub / "paper.bib").write_text("@article{einstein1905,\n  title={Relativity}\n}\n", encoding="utf-8")
        (sub / "sec1.tex").write_text("\\section{Intro}\\label{eq:rel}\n", encoding="utf-8")
        win.editor._tex_dir = tmpd
        win.editor._is_tex = True
        win.editor.setPlainText("\\citep{alpha, ein")
        c = win.editor.textCursor()
        c.movePosition(c.MoveOperation.End)
        win.editor.setTextCursor(c)
        ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_N, Qt.KeyboardModifier.NoModifier, "n")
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
            1 for i in range(1, win.pdf_preview.pdf_layout.count())
            if getattr(win.pdf_preview.pdf_layout.itemAt(i).widget(), "_scaled_w", 0) > 0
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

        tex_syms = extract_document_symbols("\\section{Intro}\n\\begin{frame}{Slide 1}\n", ".tex")
        assert tex_syms == [(1, "Intro", "section"), (2, "Slide 1", "frame")]
        md_syms = extract_document_symbols("# Top\n## Sub\n", ".md")
        assert md_syms == [(1, "Top", "H1"), (2, "Sub", "H2")]
        py_syms = extract_document_symbols("class Foo:\n    def bar(self):\n        pass\n", ".py")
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
        fake_pix = types.SimpleNamespace(width=4, height=4, stride=16, samples=bytes([255] * 64))
        fake_page = types.SimpleNamespace(get_pixmap=lambda matrix=None, alpha=True: fake_pix)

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
            assert isinstance(imgs, list) and len(imgs) == 1 and isinstance(imgs[0], QImage)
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

        # TeX Wrap Selection submenu exists
        tex_actions = [a for a in win.menuBar().actions() if "TeX" in a.text()]
        assert tex_actions and any("Wrap Selection" in a.text() for a in tex_actions[0].menu().actions())

        # 29. KeyModesMixin, Edit menu basics, Tools/Help menus, toolbar context, PDF page_label
        from keymodes import KeyModesMixin
        assert isinstance(win.editor, KeyModesMixin)

        top_menus = [a.text().replace("&", "") for a in win.menuBar().actions()]
        assert "Tools" in top_menus and "Help" in top_menus
        assert "Mode" not in top_menus and "Collab" not in top_menus

        edit_menu = next(a.menu() for a in win.menuBar().actions() if "Edit" in a.text())
        edit_labels = [a.text().replace("&", "") for a in edit_menu.actions() if not a.isSeparator()]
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
            m_deps = re.search(r"dependencies\s*=\s*\[(.*?)\]", pyproject_txt, re.DOTALL)
            py_modules = set(re.findall(r'"([^"]+)"', m_mods.group(1))) if m_mods else set()
            deps = re.findall(r'"([^"]+)"', m_deps.group(1)) if m_deps else []
        assert "collab_project" in py_modules
        runtime_mods = {
            p.stem for p in repo_root.glob("*.py")
            if p.name != "test_agemacs.py"
        }
        missing_from_pkg = runtime_mods - py_modules
        assert not missing_from_pkg, f"Modules missing from pyproject.toml py-modules: {missing_from_pkg}"
        assert "pypdfium2>=4.0" in deps

        # 31b. tex_compile_and_view gracefully invites 1-click LaTeX install when pdflatex is missing
        import shutil
        from PyQt6.QtWidgets import QMessageBox
        tex_tmp = Path(tmpd) / "missing_tex.tex"
        tex_tmp.write_text("\\documentclass{article}\n\\begin{document}\nHi\n\\end{document}\n", encoding="utf-8")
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
        dark_kw = next(f.foreground().color().name() for _, f in win.editor.highlighter.rules)
        win.set_theme("light")
        light_kw = next(f.foreground().color().name() for _, f in win.editor.highlighter.rules)
        assert dark_kw != light_kw

        pal_light = CommandPaletteDialog([("Test", "", "Cat", lambda: None)], win)
        assert "#ffffff" in pal_light.styleSheet()
        pal_light.close()
        pal_light.deleteLater()
        app.processEvents()

        from PyQt6.QtGui import QPalette
        from PyQt6.QtWidgets import QFileDialog, QSplitter, QToolButton
        for th in ("light", "dark", "high_contrast", "dracula", "nord", "solarized_dark", "gruvbox_dark"):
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
            tbtns = [b for b in fdlg.findChildren(QToolButton) if b.objectName().endswith("Button")]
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
        top_texts = [a.text().replace("&", "") for a in win.tools_menu.actions() if not a.isSeparator()]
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
        win.collab.connect_to_room = lambda h, p, r, u, t: captured_join.append((h, p, r, u))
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
        md_sync.write_text("# First Heading\n\nAlpha paragraph\n\n## Second Heading\n\nBeta target line\n", encoding="utf-8")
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
        assert "Beta target line" in win.md_preview.extraSelections()[0].cursor.block().text()
        assert win.md_preview.pos_label.text() == "Line 7"

        # Visual -> Source sync
        from preview_pane import find_source_line_for_preview_text
        assert find_source_line_for_preview_text(md_sync.read_text(), "Alpha paragraph", 0.3, ".md") == 3
        win.toggle_markdown_preview(False)

        # QM input format detection
        from qm_runner import detect_qm_input_code, save_qm_route, get_qm_route
        assert detect_qm_input_code("! B3LYP def2-SVP\n* xyz 0 1\nH 0 0 0\n*\n", Path("a.inp")) == "orca"
        assert detect_qm_input_code("%mem=2GB\n#p B3LYP/6-31G(d)\n\nTitle\n\n0 1\nH 0 0 0\n\n", Path("a.gjf")) == "gaussian"
        assert detect_qm_input_code("SYSTEM_DESCRIPTION='h2'\nGEOMETRY\nH 0 0 0\nEND GEOMETRY\nTASKS\nmethod = HF\nEND TASKS\n", Path("a.lowdin")) == "openlowdin"
        assert detect_qm_input_code("$molecule\n0 1\nH 0 0 0\n$end\n$rem\nMETHOD B3LYP\n$end\n", Path("a.in")) == "qchem"
        assert detect_qm_input_code("molecule h2 {\n0 1\nH 0 0 0\n}\nset basis cc-pvdz\nenergy('scf')\n", Path("a.dat")) == "psi4"
        assert detect_qm_input_code("from pyscf import gto\nmol = gto.M(atom='H 0 0 0')\n", Path("run_pyscf.py")) == "pyscf"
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
            orca_inp.write_text("! B3LYP def2-SVP\n* xyz 0 1\nH 0 0 0\nH 0 0 0.74\n*\n", encoding="utf-8")
            win.open_file(str(orca_inp))
            ev_qm = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier, "")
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
        win._on_collab_message({
            "type": "presence",
            "users": [
                {"cid": "me-cid", "name": "Me", "path": "doc.tex", "line": 1, "col": 1},
                {"cid": "alice-cid", "name": "Alice", "path": "doc.tex", "line": 3, "col": 2},
            ],
        })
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
        ev_nav = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier, "")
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
        xyz_step1 = extract_geometry_at_line(optts_txt, info_ts["steps"][0]["geom_line"])
        assert xyz_step1 is not None and "0.900000" in xyz_step1

        win.open_file(str(ts_out))
        assert win.qm_nav.steps_table.rowCount() == 2
        assert "Transition State" in win.qm_nav.verdict_label.text()
        win.qm_nav.steps_table.selectRow(0)
        win.qm_nav.btn_step_geom.click()
        assert win.editor.textCursor().blockNumber() + 1 == info_ts["steps"][0]["geom_line"]

        # 38. AgyMolden parity: Psi4/Q-Chem detection, HOMO/LUMO gap, Dipole, & QC Doctor diagnostics
        from qm_navigator import diagnose_qm_output
        assert detect_qm_program("Psi4: An Open-Source Ab Initio Electronic Structure Package", ".out") == "Psi4"
        assert detect_qm_program("Welcome to Q-Chem\nQ-Chem, Version 6.0", ".out") == "Q-Chem"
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
        assert win.editor.textCursor().blockNumber() + 1 == orb_info["orbitals"][1]["line"]

        assert len(info_ts["vibrations"]) == 2
        assert info_ts["vibrations"][0]["is_imag"] is True
        assert abs(info_ts["vibrations"][0]["freq"] - (-412.5)) < 0.01
        win.open_file(str(ts_out))
        win._refresh_qm_navigator(auto_toggle=True)
        assert win.qm_nav.vib_table.rowCount() == 2
        win.qm_nav._on_vib_row_clicked(0, 0)
        assert win.editor.textCursor().blockNumber() + 1 == info_ts["vibrations"][0]["line"]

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
            ev_so = QKeyEvent(QKeyEvent.Type.ShortcutOverride, k, Qt.KeyboardModifier.ControlModifier, "")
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
        assert f_info["steps"][0]["conv_passed"] == 2 and f_info["steps"][0]["conv_total"] == 2

        # 45. Windows F12 cmd.exe packaging & plain-pipe fallback line submission
        assert "pywinpty>=2.0; sys_platform == 'win32'" in Path("pyproject.toml").read_text(encoding="utf-8")
        assert not Path("bundle_template/Run_Windows.bat").exists()
        assert "--only-binary=:all: pywinpty" in Path("bundle_template/windows-installer.bat").read_text(encoding="utf-8")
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
            os.environ["PATH"] = f"/tmp/.mount_test/usr/bin{os.pathsep}{old_env.get('PATH', '')}"
            cleaned = build_clean_subprocess_env(sys.executable)
            assert "APPIMAGE" not in cleaned and "APPDIR" not in cleaned
            assert "PYTHONHOME" not in cleaned and "QT_PLUGIN_PATH" not in cleaned
            assert "/tmp/.mount_test" not in cleaned.get("LD_LIBRARY_PATH", "")
            assert "/tmp/.mount_test" not in cleaned.get("PATH", "")
            assert cleaned["PATH"].split(os.pathsep)[0] == os.path.dirname(os.path.abspath(sys.executable))

            # Simulate frozen/AppImage: detect_python_executable must not return sys.executable
            orig_frozen = getattr(sys, "frozen", False)
            sys.frozen = True
            try:
                py_info = detect_python_executable(script_dir=Path(tmpd))
                assert py_info.found
                assert os.path.normpath(py_info.resolved_path) != os.path.normpath(os.path.abspath(sys.executable))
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
        ev_py = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier, "")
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

    print("ALL SAFEGUARD TESTS PASSED")


if __name__ == "__main__":
    run_tests()
