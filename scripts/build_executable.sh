#!/usr/bin/env bash
# ====================================================================
# Build standalone executable for AgyEditor (agemacs) using pure Python
# (No Conda / Anaconda)
# ====================================================================
set -euo pipefail

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
cd "$DIR"

# Find pure system Python, explicitly avoiding conda/anaconda
PYTHON_BIN=""
for cand in /usr/bin/python3 /usr/local/bin/python3; do
    if [ -x "$cand" ]; then
        PYTHON_BIN="$cand"
        break
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    echo "[ERROR] No pure system Python found at /usr/bin/python3 or /usr/local/bin/python3."
    exit 1
fi

echo "==> Using pure system Python: $PYTHON_BIN ($("$PYTHON_BIN" --version))"

VENV_DIR="$DIR/.venv-build"
if [ ! -d "$VENV_DIR" ]; then
    echo "==> Creating isolated build virtual environment at $VENV_DIR..."
    "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

echo "==> Installing dependencies and PyInstaller..."
"$VENV_DIR/bin/python" -m pip install --upgrade pip
"$VENV_DIR/bin/pip" install -r requirements.txt pyinstaller

echo "==> Building standalone executable with PyInstaller..."
"$VENV_DIR/bin/pyinstaller" --noconfirm --onedir --windowed \
    --name agemacs \
    --add-data "words_en.txt.gz:." \
    --add-data "words_es.txt.gz:." \
    --add-data "words_pt.txt.gz:." \
    --add-data "relay/worker.js:relay" \
    --add-data "relay/wrangler.toml:relay" \
    editor.py

echo "==> Build complete!"
echo "Executable: $DIR/dist/agemacs/agemacs"
