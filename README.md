# AgyEditor (`agemacs`)

Lightweight, cross-platform PyQt6 scientific text editor with **Emacs / Vim / Standard** modes, **per-pane file titles & tabs**, **LaTeX + Live PDF + SyncTeX**, **Markdown / HTML / CSV / JSON / XYZ live preview**, **Real-Time Collaboration**, **Embedded Terminal (`F12`)**, and two-way **AgyMolden** quantum chemistry companion integration.

---

## 1. Installation Instructions (Linux, macOS, Windows)

### A. Linux (Ubuntu / Debian / Fedora / Classroom PCs)
1. **Install Python & optional LaTeX / PDF / Spellcheck tools** (recommended for full classroom experience):
   ```bash
   # Ubuntu / Debian:
   sudo apt update
   sudo apt install -y python3 python3-venv python3-pip python3-pyqt6 \
       texlive-latex-base texlive-latex-extra poppler-utils aspell
   ```
2. **Run the installer**:
   ```bash
   cd /path/to/agemacs
   ./install.sh
   ```
   - Automatically verifies `PyQt6` (creating a local `.venv` if needed on PEP 668 systems).
   - Links `~/.local/bin/agemacs` and creates a desktop application entry (`~/.local/share/applications/agemacs.desktop`).
3. **Run `agemacs`**:
   ```bash
   agemacs [file1 file2 ...] [--line N]
   ```

---

### B. macOS (Intel & Apple Silicon)
1. **Install Python 3 & optional LaTeX / PDF tools** (via [Homebrew](https://brew.sh)):
   ```bash
   brew install python poppler aspell
   brew install --cask mactex-no-gui   # or full mactex for pdflatex & synctex
   ```
2. **Run the installer**:
   ```bash
   cd /path/to/agemacs
   ./install.sh
   ```
3. **Launch on macOS**:
   - **From Finder**: Double-click **`agemacs.command`**.
   - **From Terminal**: Run `./agemacs [file1 file2 ...]` (or `agemacs` if `~/.local/bin` is in your `PATH`).

---

### C. Windows (10 / 11)
1. **Prerequisites**:
   - Install [Python 3.10+](https://www.python.org/downloads/windows/) (check **"Add python.exe to PATH"** during setup).
   - *(Optional for LaTeX & in-app PDF preview)*:
     - Install [MiKTeX](https://miktex.org/download) or TeX Live (provides `pdflatex` and `synctex`).
     - Install Poppler for Windows (e.g. `winget install oschwartz10612.Poppler` or via Conda `conda install -c conda-forge poppler`) so `pdftoppm` is in `PATH`.
2. **Run the installer**:
   - Double-click **`install.bat`** (or run `install.bat` in Command Prompt / PowerShell).
   - This installs `PyQt6` (into a local `.venv` or user site-packages) and runs `doctor.py` to verify your setup.
3. **Launch on Windows**:
   - Double-click **`agemacs.bat`**, or run from Command Prompt / PowerShell:
     ```cmd
     agemacs.bat [file1 file2 ...] [--line N]
     ```
   - *(Optional)*: Add the `agemacs` folder to your Windows User `PATH` to run `agemacs` from any directory.

---

## 2. Two-Way Companion Setup with AgyMolden

`agemacs` and `AgyMolden` communicate via local IPC sockets (`agemacs_companion_ipc` and `agymolden_companion_ipc`) so switching back and forth reuses your open windows without spawning duplicates:

- **Automatic discovery**: Place `agemacs` and `newagy` (`agymolden`) as sibling folders (e.g., `~/Desktop/agyprojects/agemacs` and `~/Desktop/newagy`, or `~/agemacs` and `~/agymolden`), or add both to `PATH`.
- **Custom directory override**: If installed in custom locations on classroom machines, set environment variables:
  - `AGYMOLDEN_DIR=/path/to/newagy`
  - `AGEMACS_DIR=/path/to/agemacs`
- **From `agemacs` → `AgyMolden`**:
  - Use **Chem → Open in AgyMolden** to open the active structure/output file in AgyMolden.
  - Highlight any XYZ coordinates in the editor and click **Chem → Send Selection to AgyMolden** to inspect those coordinates immediately in 3D.
- **From `AgyMolden` → `agemacs`**:
  - Click **🚀 Open in agemacs** in AgyMolden's Job Monitor to open input/output files as tabs in your running `agemacs` window.

---

## 3. Essential Keybindings

| Action | Shortcut |
| :--- | :--- |
| **Compile LaTeX & View PDF / Toggle `.md` Live Preview** | `Ctrl+Enter` |
| **Cycle Tabs in Active Split Pane** | `Ctrl+Tab` (or `Ctrl+PageDown` / `Ctrl+PageUp`) |
| **Switch Focus Across Split Panes** | `Ctrl+Shift+Tab` |
| **New Tab in Active Pane** | `Ctrl+T` |
| **Close Active Tab** | `Ctrl+Shift+W` |
| **Switch Buffer / Recent Files** | `Ctrl+B` |
| **Resize Active Split Pane** | `Ctrl+Left` / `Ctrl+Right` / `Ctrl+Up` / `Ctrl+Down` |
| **Toggle Embedded Terminal** | `F12` |
| **Toggle Editor <-> PDF Focus** | `F6` |
| **Cycle Keybinding Mode (Emacs / Vim / Standard)** | Click **Mode** button in status bar (or **View → Toggle Keybinding Mode**) |
| **Emacs Split Panes** | `C-x 2` (below), `C-x 3` (right), `C-x 0` (close pane), `C-x 1` (keep only active) |
| **Vim Split Panes** | `C-w s` (below), `C-w v` (right), `C-w w` (next pane), `C-w c` (close pane) |
| **Vim Visual Block (Multi-Line Edit)** | `Ctrl+V` → move with `h/j/k/l` → `d`/`x` (delete), `y` (yank), `I`/`A`/`c` + text + `Esc` (multi-line insert) |

---

## 4. Diagnostics & Automated Safeguard Tests

To verify an installation on any Linux, macOS, or Windows computer:

```bash
python3 doctor.py          # Check Python, PyQt6, LaTeX/PDF tools, Spellcheck, and AgyMolden companion
python3 doctor.py --fix    # Automatically install missing PyQt6
python3 test_agemacs.py    # Run all 13 offscreen automated safeguard test suites
```
