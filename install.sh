#!/usr/bin/env bash
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "Installing agemacs..."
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

if [ -f "$DIR/assets/icon-256.png" ]; then
    mkdir -p "$HOME/.local/share/icons/hicolor/256x256/apps"
    cp -f "$DIR/assets/icon-256.png" "$HOME/.local/share/icons/hicolor/256x256/apps/agemacs.png"
fi

mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/agemacs.desktop" <<EOF
[Desktop Entry]
Name=agemacs
Comment=LaTeX, Markdown & Quantum Chemistry Companion Editor
Exec=$DIR/agemacs %F
Icon=agemacs
Terminal=false
Type=Application
Categories=Utility;TextEditor;Development;Science;Chemistry;
StartupWMClass=agemacs
EOF

if [ -d "$HOME/Desktop" ]; then
    cp -f "$HOME/.local/share/applications/agemacs.desktop" "$HOME/Desktop/agemacs.desktop"
    chmod +x "$HOME/Desktop/agemacs.desktop"
fi

gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true

if [ -x "$DIR/.venv/bin/python" ]; then
    "$DIR/.venv/bin/python" "$DIR/doctor.py" || true
else
    python3 "$DIR/doctor.py" || true
fi
echo "Done! Run 'agemacs' from any terminal (ensure ~/.local/bin is in your PATH)."
