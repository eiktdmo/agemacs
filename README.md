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

- **Automatic discovery**: Place `agemacs` and `agymolden` (`newagy`) as sibling folders (e.g., `~/Programs/agemacs` and `~/Programs/agymolden`, or `~/agemacs` and `~/agymolden`), or add both to `PATH`.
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

---

## 5. Real-Time & Asynchronous Collaboration (Overleaf Replacement)

`agemacs` supports **Overleaf-style multi-user cursors** (colored vertical carets + floating name badges) and both **synchronous** (live) and **asynchronous** (24/7 cloud-saved) editing.

### A. 1-Click Cloud Relay (`wss://` via Cloudflare Workers — $0/month, No VPN)
1. **One-time deploy** *(requires a free [Cloudflare](https://dash.cloudflare.com/sign-up) account and [Node.js](https://nodejs.org/en/download))*.
   The easiest way: **Tools → Set Cloud Relay URL (wss://)...** shows these steps for your OS and has a **Run Setup in Terminal** button.
   - **Install Node.js**
     - Windows: `winget install OpenJS.NodeJS.LTS` (or the nodejs.org installer), then reopen agemacs.
     - macOS: `brew install node` (or the nodejs.org installer).
     - Linux: Fedora `sudo dnf install nodejs`, Debian/Ubuntu `sudo apt install nodejs npm`, Arch `sudo pacman -S nodejs npm` (if your distribution's Node.js is too old for wrangler, use the current LTS from nodejs.org).
   - **Deploy the relay** (same commands on every OS, from the `relay` folder of agemacs):
     ```bash
     cd relay
     npx wrangler login
     npx wrangler deploy
     ```
     Copy the printed URL (e.g., `https://agemacs-collab.<your-subdomain>.workers.dev`).
2. **Save in `agemacs`** *(one time)*: **Tools → Set Cloud Relay URL (wss://)...** → paste the URL → **Save** (`https://` is converted to `wss://`).
3. **Host**: Open your `.tex` file and click **Tools → 1-Click Share Document**. If the folder holds other project files, agemacs offers **Share Folder** (recommended) or **Only This Document**. The invite URL (e.g., `wss://.../paper-3fa9c1/main.tex`) is copied to your clipboard.
4. **Collaborator (Windows / macOS / Linux / WSL)**: Copy the invite URL, click **Tools → 1-Click Join Session...**, and press **Enter**. For a shared folder, agemacs downloads the project (default `~/agemacs-shared/<project>`), opens the document, and you can compile right away.
5. **Who is here**: coloured initials appear in the status bar for each collaborator. Hover to see their file and line; **click to jump to their cursor** (opening their file if needed).
6. **Asynchronous workflow**:
   - Collaborators can edit anytime even when the host is offline; Cloudflare Durable Objects persist the latest text 24/7.
   - When you return later, open the file and click **Tools → Quick Connect Collab** (or **Tools → 1-Click Share Document** on that file) to pull the latest cloud edits. If you have unsaved local edits, `agemacs` opens the cloud version side-by-side in a right pane so nothing is overwritten.

### B. Same Wi-Fi / LAN Mode (No Cloud Account Needed)
- **Tools → 1-Click Share Document** without a relay URL offers **Share on LAN Only**: it starts `collab_server.py` locally and copies a `<lan-ip>:8765/<room>` invite code.
- Collaborators on the same network join with **Tools → 1-Click Join Session...**. Folder sharing and presence work the same as with the relay (while the host's agemacs is open).
- Your firewall must allow incoming TCP port 8765 (e.g. Fedora: `sudo firewall-cmd --add-port=8765/tcp --permanent && sudo firewall-cmd --reload`; Windows asks on first use).

---

## 6. Handling Multi-File Projects with Figures & Folders

Organize larger LaTeX papers cleanly in subfolders:
```text
my-paper/
├── main.tex
├── references.bib
├── sections/
│   ├── intro.tex
│   └── methods.tex
└── figures/
    ├── scheme1.pdf
    └── spectrum.png
```

- **Relative paths**: Reference figures and sub-files relative to `main.tex`:
  ```latex
  \includegraphics[width=0.8\linewidth]{figures/scheme1.pdf}
  \input{sections/intro.tex}
  ```
- **Compile from any sub-file**: Add this magic comment as line 1 of `sections/intro.tex` (and other sub-files):
  ```latex
  % !TEX root = ../main.tex
  ```
  Pressing `Ctrl+Enter` (or **Compile**) inside `sections/intro.tex` automatically compiles `main.tex`.
- **Browse files & figures**: Use **View → Toggle Project File Tree** to toggle the project directory tree.
- **Sharing figures & folders with collaborators**: choose **Share Folder** in **1-Click Share Document**.
  - Shared: `.tex`, `.bib`, `.bst`, `.cls`, `.sty`, figures (`.png .jpg .pdf .eps .svg ...`), data (`.csv .dat .txt ...`) and subfolders, on Windows, macOS and Linux alike. Not shared: build files (`.aux`, `.log`, `.synctex.gz`, the compiled `main.pdf`), hidden folders. Limits: 25 MB per file, 150 MB per project.
  - The document you have open is edited live; every other file syncs both ways when saved (and every ~15 s). If the same file changed on both sides, nothing is overwritten: the other person's copy is saved next to yours as `name.<user>-conflict.ext`.
  - The project id is kept in `.agemacs-collab.json` in the project folder, so sharing again later reuses the same invite. Switching to another `.tex` of the project moves the live session to that file.
  - Older agemacs versions can still join a single document's live session, but not the folder sync.
- **Upgrading an existing relay**: folder sharing and presence need the updated relay. Redeploy once with **Tools → Set Cloud Relay URL → Run Setup in Terminal** (or `cd relay && npx wrangler deploy`); the URL does not change.

---

## 7. Version Control (Git & GitHub)

Use Git inside `agemacs`'s embedded terminal (`F12`) to keep full Overleaf-style revision history for your papers and sync folders/figures across computers.

### A. Initialize Git in a LaTeX Project
1. Press `F12` in `agemacs` to open the embedded terminal inside your project folder.
2. Create a `.gitignore` so generated LaTeX build files aren't committed:
   ```bash
   cat > .gitignore <<'EOF'
   *.aux
   *.log
   *.out
   *.pdf
   *.synctex.gz
   *.toc
   *.bbl
   *.blg
   *.fls
   *.fdb_latexmk
   EOF
   ```
3. Initialize and push to a GitHub repository:
   ```bash
   git init
   git add .
   git commit -m "Initial paper draft"
   git branch -M main
   git remote add origin https://github.com/<your-user>/<your-paper>.git
   git push -u origin main
   ```

### B. Daily Sync Workflow
- **Before editing (pull collaborator changes & figures):**
  ```bash
  git pull origin main
  ```
- **After editing (save a version checkpoint):**
  ```bash
  git status
  git add -A
  git commit -m "Update methods section and Fig 2"
  git push origin main
  ```

### C. Building the Cross-Platform Shareable Bundle (`< 1 MB`)
To package `agemacs` itself for sharing with Windows, macOS, Linux, or WSL users without GitHub:
```bash
./scripts/make_oneclick_bundle.sh
```
This creates `Agemacs_OneClick_Bundle.zip` (~540 KB), which users extract and launch with `Run_Windows.bat` or `Run_Mac_or_Linux.sh`.
