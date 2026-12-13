#!/usr/bin/env bash
# ====================================================================
# AgyEditor (agemacs) One-Click Launcher for macOS and Linux
# ====================================================================

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
cd "$DIR"

if [ ! -t 0 ] && [ -z "$AGY_SPAWNED_TERM" ]; then
    export AGY_SPAWNED_TERM=1
    if command -v gnome-terminal &>/dev/null; then
        gnome-terminal -- bash "$DIR/Run_Mac_or_Linux.sh" "$@"
        exit 0
    elif command -v x-terminal-emulator &>/dev/null; then
        x-terminal-emulator -e bash "$DIR/Run_Mac_or_Linux.sh" "$@"
        exit 0
    elif command -v konsole &>/dev/null; then
        konsole -e bash "$DIR/Run_Mac_or_Linux.sh" "$@"
        exit 0
    elif command -v xfce4-terminal &>/dev/null; then
        xfce4-terminal -e "bash '$DIR/Run_Mac_or_Linux.sh' $@"
        exit 0
    elif command -v xterm &>/dev/null; then
        xterm -e bash "$DIR/Run_Mac_or_Linux.sh" "$@"
        exit 0
    elif [ "$(uname)" = "Darwin" ]; then
        osascript -e "tell application \"Terminal\" to do script \"bash '$DIR/Run_Mac_or_Linux.sh'\""
        exit 0
    fi
fi

echo "========================================================"
echo "         AgyEditor (agemacs) Launcher (macOS / Linux)"
echo "========================================================"

PY_CMD=""
for cand in python3 python python3.14 python3.13 python3.12 python3.11 python3.10 python3.9; do
    if command -v "$cand" &>/dev/null; then
        VER=$("$cand" -c "import sys; print(sys.version_info[0])" 2>/dev/null || true)
        if [ "$VER" = "3" ]; then
            PY_CMD="$cand"
            break
        fi
    fi
done

if [ -z "$PY_CMD" ]; then
    echo "[ERROR] Python 3 was not found on your system."
    echo "Please install Python 3 (e.g. sudo apt install python3 or https://www.python.org/)"
    read -p "Press Enter to exit..."
    exit 1
fi

echo "Found Python: $("$PY_CMD" --version)"

WHL_FILE=$(ls -t *.whl 2>/dev/null | head -n 1)
if [ -z "$WHL_FILE" ]; then
    echo "[ERROR] No .whl file found in directory: $DIR"
    read -p "Press Enter to exit..."
    exit 1
fi
echo "Using package: $WHL_FILE"

NEED_INSTALL=0
if [ ! -d "agemacs_env" ] || [ ! -f "agemacs_env/bin/agemacs" ]; then
    NEED_INSTALL=1
    echo ""
    echo "[1/2] Setting up local isolated environment in ./agemacs_env..."
    rm -rf agemacs_env
    VENV_FLAGS=""
    if "$PY_CMD" -c "import PyQt6" >/dev/null 2>&1; then
        VENV_FLAGS="--system-site-packages"
    fi
    if ! "$PY_CMD" -m venv $VENV_FLAGS agemacs_env 2>/dev/null; then
        if command -v virtualenv &>/dev/null; then
            virtualenv -p "$PY_CMD" agemacs_env
        else
            echo "[ERROR] Could not create virtual environment."
            echo "On Debian/Ubuntu, please run: sudo apt install python3-venv"
            read -p "Press Enter to exit..."
            exit 1
        fi
    fi
fi

source agemacs_env/bin/activate

WHL_SIG="$(basename "$WHL_FILE"):$(stat -c %Y "$WHL_FILE" 2>/dev/null || stat -f %m "$WHL_FILE" 2>/dev/null || echo 0)"
STAMP_FILE="agemacs_env/.installed_whl"

if [ "$NEED_INSTALL" -eq 1 ]; then
    echo "[2/2] Installing AgyEditor (PyQt6, pyte, pypdfium2)..."
    if command -v uv &>/dev/null; then
        uv pip install --python agemacs_env/bin/python "$WHL_FILE" || pip install "$WHL_FILE"
    else
        pip install --upgrade pip >/dev/null 2>&1 || true
        if ! pip install "$WHL_FILE"; then
            echo "[ERROR] Failed to install $WHL_FILE."
            read -p "Press Enter to exit..."
            exit 1
        fi
    fi
    echo "$WHL_SIG" > "$STAMP_FILE"
    echo "Installation complete!"
else
    PREV_SIG="$(cat "$STAMP_FILE" 2>/dev/null || true)"
    if [ "$WHL_SIG" != "$PREV_SIG" ]; then
        if command -v uv &>/dev/null; then
            uv pip install --python agemacs_env/bin/python --reinstall "$WHL_FILE" >/dev/null 2>&1 || true
        else
            pip install --upgrade --force-reinstall "$WHL_FILE" >/dev/null 2>&1 || true
        fi
        echo "$WHL_SIG" > "$STAMP_FILE"
    fi
fi

echo ""
echo "Starting AgyEditor (agemacs)..."
agemacs "$@"
RET=$?

if [ $RET -ne 0 ]; then
    echo ""
    echo "[INFO] agemacs exited with code $RET."
    read -p "Press Enter to close this window..."
fi
exit $RET
