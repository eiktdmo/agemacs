#!/usr/bin/env bash
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "Installing AgyEditor (agemacs)..."
if python3 -c "import PyQt6, pyte, pypdfium2" 2>/dev/null; then
    echo "[OK] PyQt6, pyte, and pypdfium2 available in active python3"
elif [ -x /usr/bin/python3 ] && /usr/bin/python3 -c "import PyQt6, pyte, pypdfium2" 2>/dev/null; then
    echo "[OK] PyQt6, pyte, and pypdfium2 available in /usr/bin/python3"
else
    echo "Installing dependencies (PyQt6, pyte, pypdfium2) into local .venv..."
    if python3 -m venv "$DIR/.venv" 2>/dev/null; then
        "$DIR/.venv/bin/pip" install --upgrade pip >/dev/null 2>&1 || true
        "$DIR/.venv/bin/pip" install -r "$DIR/requirements.txt"
    else
        pip install --user -r "$DIR/requirements.txt" || pip install --user --break-system-packages -r "$DIR/requirements.txt"
    fi
fi

chmod +x "$DIR/agemacs" "$DIR/editor.py" "$DIR/agemacs.command"

mkdir -p "$HOME/.local/bin"
ln -sf "$DIR/agemacs" "$HOME/.local/bin/agemacs"

if [[ ":$PATH:" != *":$HOME/.local/bin:"* ]]; then
    for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
        if [ -f "$rc" ] && ! grep -q '\.local/bin' "$rc"; then
            echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$rc"
        fi
    done
fi

if [ -d "$HOME/.local/share/applications" ]; then
    cat > "$HOME/.local/share/applications/agemacs.desktop" <<EOF
[Desktop Entry]
Name=AgyEditor (agemacs)
Comment=LaTeX, Markdown & Quantum Chemistry Companion Editor
Exec=$DIR/agemacs %F
Terminal=false
Type=Application
Categories=Utility;TextEditor;Development;Science;Chemistry;
EOF
fi

if [ -x "$DIR/.venv/bin/python" ]; then
    "$DIR/.venv/bin/python" "$DIR/doctor.py" || true
else
    python3 "$DIR/doctor.py" || true
fi
echo "Done! Run 'agemacs' from any terminal (ensure ~/.local/bin is in your PATH)."
