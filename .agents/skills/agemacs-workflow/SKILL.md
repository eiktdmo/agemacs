---
name: agemacs-workflow
description: >-
  Maintainer runbook and cross-OS checklist for AgyEditor (agemacs). Use when
  setting up local/global agemacs executables and Desktop/Applications launchers,
  updating real-time/async collaboration (Cloudflare WebSocket relay or Tailscale),
  fixing Qt6 dark/light mode or Python 3.10+ compatibility issues, adding proactive
  self-service dependency notices, or packaging/uploading distribution .zip bundles
  on explicit user request.
---

# AgyEditor (`agemacs`) Maintainer & Cross-OS Workflow

## 1. Canonical Location & Global Install
- **Canonical repo**: `/home/andres/Programs/agemacs` (branch `main`).
- Never hardcode `Desktop` or `Insync` paths in source files (`chem_tools.py`, `README.md`).
- **No Conda / Anaconda**: Use standard Python `>=3.9` and `.venv`.
- **Global CLI & Launchers (Linux/macOS/Windows)**:
  - `./install.sh` links `~/.local/bin/agemacs -> <repo>/agemacs`, creates `~/.local/share/applications/agemacs.desktop`, and ensures `~/.local/bin` is in `PATH`.
  - Every OS installer (`install.sh`, `windows-installer.bat`, `install-agemacs.bat`) must create both a **Desktop one-click runner** and an **Applications / Start Menu entry**; keep `install-agemacs.bat` and `windows-installer.bat` in parity with `agymol`'s `install-agymol.bat` and `windows-installer.bat`.

## 2. Cross-OS Compatibility & Safety Rules
1. **Python >= 3.10 Syntax**:
   - Never put backslashes inside `{...}` in f-strings (breaks Python 3.10 on Ubuntu 22.04 / WSL).
   - Verify before every release:
     ```bash
     python3 -c "import ast, pathlib; [ast.parse(p.read_text(), filename=str(p), feature_version=(3,10)) for p in pathlib.Path('.').rglob('*.py') if '.venv' not in p.parts]"
     ```
2. **Qt6 Dark & Light Themes**:
   - Style `QApplication.instance()` in `MainWindow.set_theme()` with explicit `color`, `background-color`, `selection-background-color`, `selection-color`, `QToolBar`, `QToolButton`, `QMenu`, `QDialog`, `QTreeView`, `QListWidget`, `QComboBox`, `QHeaderView::section`, and `QToolTip`.
   - Always set `selection-color` on `QPlainTextEdit` in `CodeEditor.set_theme()`.
   - Test both dark and light modes so buttons/icons/labels never become invisible; keep `Share` and `Join` near the left of the toolbar so they never clip behind `>>`.
3. **Subprocess, Encoding & File Safety**:
   - Use `sys.executable` (quoted) rather than bare `python3` when running `.py` scripts.
   - Never silently revert a file changed on disk by another program; never crash on non-UTF-8 output from LaTeX or QM tools.
   - Pre-fill `<room>.tex` / `document.tex` in `save_file_as()` so LaTeX compilation works immediately after saving from an untitled/collab buffer.

## 3. Proactive Self-Service Dependency Notices
- Anticipate missing tools (e.g., LaTeX/`pdflatex`, `mpirun`, QM binaries, `agymol` companion) and present clear, actionable in-app notices with 1-click install prompts or exact OS commands so students can resolve issues themselves without messaging the maintainer.

## 4. Collaboration Architecture (Overleaf Replacement)
- **Primary (1-Click Cloud Relay — `wss://`, no Tailscale needed)**:
  - Cloudflare Worker + Durable Objects in `relay/worker.js` & `relay/wrangler.toml` persists rooms 24/7 for synchronous/asynchronous editing, `GET /presence?room=...` (offline collaborator banner), and `chat_history` (last 100 messages for `chat_pane.py`).
  - Deploy updates to Cloudflare (only when `relay/worker.js` changes): `cd relay && npx wrangler deploy` (existing connected Durable Object rooms recycle onto new code once users reconnect).
  - Never use `QTimer.singleShot(0, ...)` from a Python `threading.Thread` to update Qt widgets—always emit a `pyqtSignal` on a `QObject` (e.g., `_offline_presence_ready`).
  - Keep `.wrangler/` in `.gitignore`.
- **Local / Tailscale Fallback**:
  - `collab_server.py` (TCP) and `relay/ws_relay.py` (local stdlib WebSocket).
  - `Tools -> Collab Setup (Tailscale)...` uses `TerminalPane` on Linux/macOS (`&& exit`) and `cmd /k` on Windows.
- **Multi-User Cursors**:
  - `CodeEditor.paintEvent()` draws Overleaf-style 2px colored vertical carets + floating name badges; `CollabClient` broadcasts throttled `cursor` messages (100 ms).

## 5. On-Request Packaging & Verification Checklist
- Run after code changes before pushing:
  ```bash
  QT_QPA_PLATFORM=offscreen .venv/bin/python test_agemacs.py
  .venv/bin/python doctor.py
  ```
- **Only** run `./scripts/make_oneclick_bundle.sh` or upload distribution `.zip` bundles to GitHub when the user **explicitly requests** it.
- Keep zip naming/layout unified with `agymol`, keep CI manual-only (`workflow_dispatch`) for heavy builds, and ensure `README.md` stays in `pyproject.toml` `[tool.setuptools.data-files]`.

## 6. Quality, Anti-Clutter & Full Audits
- **End-to-end GUI/geometry verification**: Never report a UI, layout, or preview fix (e.g., PDF centered fit-width after LaTeX compile, pane sizing, scrollbars) as done until you execute a headless Qt (`QT_QPA_PLATFORM=offscreen`) end-to-end check verifying actual widget geometry, centering, and scrollbar bounds under realistic saved preferences.
- **Regression tests**: Always add an isolated regression test (using temporary `QSettings` / temp dirs) in `test_agemacs.py` whenever fixing a bug.
- **Refactor early**: Keep `mainwindow.py` mixins, `theme_manager.py`, `collab_dialogs.py`, and QM modules modular and extensible—do not wait to refactor when code becomes entangled.
- **Anti-clutter & depth over bloat**: Optimize for small/laptop screens, keep menus intuitive and user-configurable, strengthen existing workflows against top web/standalone tools (Overleaf, VS Code, Emacs) rather than adding disconnected features, and keep `README.md` / `F1` help ample and up to date.
- **Full audits**: Load `agy-full-audit` when asked to "run a full audit on agemacs".
- **LaTeX Pro, Obsidian, Pen Overlay & Collab**: `tex_pro_tools.py` (`TexProMixin`) and `tex_tools.py` (`csv_to_latex_table`, `count_latex_words`) provide Overleaf/TeXstudio workflows; preserve both source and visual/PDF scroll positions on recompile/preview; keep bottom 15 s idle `Auto-Compile` toggle for `.tex`; keep local LaTeX hotkeys unified under collision-free `Ctrl+Alt+...` (`Ctrl+Alt+Enter` for Beamer current slide); keep `annotation_overlay.py` (`F8` + `GlobalAnnotationShortcutFilter` hold-Space passthrough) using offscreen stroke caching & incremental pixel-eraser; keep `File → Join Shared Project / My Shared Projects...` and `Tools → Set Collaboration Display Name...`; keep `.agemacs_snapshots`, `.build`, and `.obsidian` in `collab_project.SKIP_DIRS`; preserve multi-tab session restore (`session_tabs`) and AST duplicate-method safeguard (`test_agemacs.py` #71).
- **Windows VM Testing**: Run `vwindows` (`/home/andres/.local/bin/vwindows` → `/home/andres/VMs/windows-11/windows-11.sh`) to launch the local QEMU Windows 11 VM.
