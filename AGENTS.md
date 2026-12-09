# AgyEditor (`agemacs`) Project Rules

## 1. Purpose & Ecosystem Role

- **AgyEditor (`agemacs`)** is a scientific text, LaTeX, Markdown, and Quantum Chemistry (QM) companion editor with a QM Output Navigator, QM Runner, and real-time/async collaboration.
- Its independent companion application is **AgyMolden (`agymol`)** (`/home/andres/Programs/agymolden`). Keep the two repositories separate, but treat **cross-app compatibility** as a first-class contract: never change IPC payloads, CLI invocation, bundle discovery, or QM diagnostic conventions without checking how `agymol` interacts with them.

## 2. Codebase Map

- **Core editor & UI**:
  - `editor.py`, `mainwindow.py`, `codeeditor.py`, `editor_widgets.py`, `highlighter.py`, `keybindings.py`, `keymodes.py`, `command_palette.py`, `ribbon_bar.py` (context-aware Action Ribbon with theme-aware glyph icons), `annotation_overlay.py` (full-window `F8` Pen/Annotate overlay with offscreen cache & hold-Space passthrough).
- **Companion & QM modules**:
  - `chem_tools.py`: `find_agymolden_command()`, `_resolve_agymolden_in_dir()`, `agymol` discovery (`PATH`, AppImage, Windows bundle `agymolden_env/Scripts/agymolden.exe`, `AGYMOLDEN_DIR`).
  - `mainwindow.py`: `agemacs_companion_ipc` (`QLocalServer`) listener, `open_calculation_in_agymolden`, `_open_xyz_text_in_agymolden`, `_resolve_agymolden_calc_file`.
  - `qm_navigator.py`: QM Output Navigator (ORCA, openLOWDIN, PySCF/newBRORSEN, Gaussian, Psi4, Q-Chem) + QC Doctor diagnostic parity with `agymol`.
  - `qm_runner.py`: Async QM/Python execution (`Ctrl+Enter`).
- **LaTeX, preview & terminal**:
  - `tex_tools.py` (auto-BibTeX when `.aux`/`.bib` need it, `csv_to_latex_table` / `tex_paste_as_table`), `tex_pro_tools.py` (`TexProMixin`: `.build/` dir, journal templates, named snapshots & `latexdiff`, document outline, math hover tooltip, track changes), `pdf_pane.py` (zero-Pillow `pypdfium2`, color inversion, Save PDF), `preview_pane.py`, `terminal_pane.py`, `comments_pane.py` (Overleaf-style inline comment threads in `.agemacs_comments.json`).
- **Collaboration**:
  - `collab_client.py`, `collab_project.py` (`SKIP_DIRS` excludes `.agemacs_snapshots`, `.build`, `.obsidian`; `fetch_offline_presence`), `collab_server.py`, `collab_ot.py` (operational transform for simultaneous typing; `relay/worker.js` holds a JS copy of `transform()`, keep both in step), `chat_pane.py` (Overleaf-style Project Chat), `relay/` (Cloudflare Worker + Durable Object `/presence` & `chat_history` + local WebSocket relay).
- **Installers & verification**:
  - `install.sh`, `install-agemacs.bat` (standalone 1-file Windows installer mirroring `agymol`'s `install-agymol.bat`), `windows-installer.bat`, `install.bat`, `agemacs`, `agemacs.bat`, `agemacs.command`, `doctor.py`, `test_agemacs.py`, `pyproject.toml`, `scripts/make_oneclick_bundle.sh`.

## 3. Non-Negotiable Invariants ("Never Break These")

1. **No Conda / Anaconda**:
   - All installers must work with standard Python `>=3.9` and `.venv` — never require Conda or Anaconda. Never hardcode `Desktop` or `Insync` paths in source files.
2. **Python >= 3.10 Syntax Compatibility**:
   - Never put backslashes inside `{...}` in f-strings (breaks Python 3.10 on Ubuntu 22.04 / WSL).
3. **Qt6 Dark & Light Themes, Wayland HiDPI & Non-Modal Dialogs**:
   - Style `QApplication.instance()` in `MainWindow.set_theme()` with explicit readable foreground, background, and selection colors across all widgets (`QToolBar`, `QToolButton`, `QMenu`, `QDialog`, `QTreeView`, `QListWidget`, `QComboBox`, `QHeaderView::section`, `QToolTip`, `QPlainTextEdit`).
   - Always test both dark and light modes so buttons, icons, and labels never disappear.
   - Keep Wayland/HiDPI scaling clean and prefer non-modal dialogs where users may need to inspect the editor/PDF alongside the dialog.
4. **File Safety & Encoding**:
   - Never silently revert a file changed on disk by another program.
   - Never crash on non-UTF-8 output from LaTeX or QM tools.
   - Use `sys.executable` (quoted) when running `.py` scripts.
5. **Companion Compatibility with `agymol`**:
   - Any change to `agemacs_companion_ipc`, CLI arguments, `chem_tools.py`, `qm_navigator.py`, `qm_runner.py`, or bundle paths MUST be checked against `/home/andres/Programs/agymolden` (`agymolden/companion.py`, `agymolden/calc_runner/diagnostics.py`).
6. **Uninstalled QM Codes Rule**:
   - When updating `qm_navigator.py` or `qm_runner.py` for QM codes not installed locally, cross-check authoritative companion reference codes (`cclib`, `ASE`, `QCEngine`, official documentation) and add fixture-based tests in `test_agemacs.py`.
7. **Unified Distribution & One-Click Launchers**:
   - Share consistent `.zip` naming structure and internal layout/features with `agymol`.
   - Every OS installer must create both a **Desktop one-click launcher** and an **Applications / Start Menu entry** so users can launch directly after installing.
8. **Proactive Self-Service Notices**:
   - Anticipate missing tools/dependencies (e.g., LaTeX, MPI/`mpirun`, QM binaries, `agymol` companion) and present clear, actionable in-app notices with 1-click install/fix prompts or exact OS commands so students can resolve issues themselves without messaging the maintainer.
9. **Clean, Low-Usage GitHub & Explicit-Only Bundling/Committing/Pushing**:
   - Keep CI lightweight and manual-only (`workflow_dispatch`) for heavy/cross-OS builds to stay well under the 0.5 GB Actions storage limit.
   - Store rules (`AGENTS.md`) and skills (`.agents/skills/*/SKILL.md`) inside the Git repo so `git pull` / `git push` syncs them across all machines.
   - Only generate, update, or upload distribution `.zip` files—or commit/push to GitHub—when the user explicitly requests it.
10. **Stringent Testing, Non-Regression & Safeguards (Verify Exact Behavior Before Reporting)**:
    - **New additions must never break existing functionality**: before adding any feature, shortcut, UI control, or layout change, inspect existing keybindings, signals, layout indices, and workflows to preserve backward compatibility.
    - Never report a fix or feature as working until you have actually executed and verified the **exact user-requested end-to-end behavior** (not just AST checks or partial helpers).
    - For UI/layout/preview changes (e.g., PDF centered fit-width on LaTeX compile, scrollbars, geometry, themes), run a headless Qt (`QT_QPA_PLATFORM=offscreen`) end-to-end check asserting the actual widget geometry, alignment, and scrollbar bounds with realistic saved settings before reporting success.
    - Whenever a bug or issue is found and fixed, **add a targeted regression test** (with isolated state/`QSettings`) so it never recurs.
11. **Clean, Extensible Architecture (Refactor Early)**:
    - Keep code modular and easily extensible; do not wait to refactor when files, mixins, or dialogs become entangled.
12. **Anti-Clutter, Small-Screen & Intuitive Menu Policy**:
    - Proactively prevent UI clutter—especially on small/laptop screens (predict responsive layouts, collapsible panes, clean spacing, UI scaling/font controls).
    - Keep menus intuitive and user-configurable so each user can tailor how the app looks and persist preferences cleanly.
13. **Depth Over Bloat & Top-Tier Benchmarking**:
    - `agemacs` already covers a wide feature set—avoid adding disconnected features; instead polish and strengthen existing workflows, benchmarking against top web/standalone tools (e.g., Overleaf, VS Code, Emacs) and checking GitHub/reference ecosystems.
14. **Ample, Sufficient User Guides**:
    - Keep `README.md` (and in-app `F1` help) thorough, clear, and updated whenever user-facing behavior changes.
15. **Cost-Effective Model & Token-Saving Guidance (Pro Plan)**:
    - Proactively recommend the most cost-effective model tier when a task is over- or under-powered for the user's current setup (Orchestrator Gemini 4 Neon Medium + Hydrogen Medium):
      - **Fast / Low-Cost (Flash / Flash-Lite)**: `git pull`/`push`, running tests, doc/typo edits, log checks, simple Q&A, single-file tweaks.
      - **Balanced (Medium orchestrator)**: everyday multi-file features, bug fixes + regression tests, UI/theme polish, `agymol` ↔ `agemacs` updates.
      - **High / Deep (or `/boost`)**: only for complex architectural refactors, hard Qt/Collab/IPC/QM bugs, or full 7-pillar audits.
    - Keep token usage low: batch tool calls, use `flash`/`flash_lite` for trivial subagent lookups, suggest `/compact` on long threads, and suggest a fresh chat when switching topics (`AGENTS.md` + `.agents/skills/` preserve project memory).

## 4. Verification Commands (Light Audit vs. Full Audit)

- **Light Audit** (after routine code changes): run `doctor.py`, Python 3.10 AST check, and targeted tests.
- **Full Audit** (before releases or when requested): run the full `test_agemacs.py` suite plus `agy-full-audit`.

Run after code changes before declaring work complete:

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python test_agemacs.py
.venv/bin/python doctor.py
python3 -c "import ast, pathlib; [ast.parse(p.read_text(), filename=str(p), feature_version=(3,10)) for p in pathlib.Path('.').rglob('*.py') if '.venv' not in p.parts]"
```

## 5. Repo Skills (`.agents/skills/`)

- `agemacs-workflow`: Maintainer runbook, launchers, Python 3.10+/Qt themes, collaboration, self-service notices, and on-request `.zip` checklist.
- `agy-companion-ecosystem`: `agymol` ↔ `agemacs` compatibility contract and uninstalled QM code reference-verification protocol.
- `agy-full-audit`: 7-pillar audit runbook (say *"run a full audit on agemacs"* to activate).
