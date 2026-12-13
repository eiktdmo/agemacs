#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ "${1:-}" = "--uninstall" ]; then
    rm -f "$HOME/.local/bin/agemacs" \
          "$HOME/.local/share/icons/hicolor/256x256/apps/agemacs.png" \
          "$HOME/.local/share/icons/hicolor/256x256/apps/org.agyapps.AgyEditor.png" \
          "$HOME/.local/share/applications/agemacs.desktop" \
          "$HOME/Desktop/agemacs.desktop"
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
    command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
    command -v kbuildsycoca6 >/dev/null 2>&1 && kbuildsycoca6 >/dev/null 2>&1 || true
    echo "Uninstalled agemacs."
    exit 0
fi

echo "Installing agemacs..."
if python3 -c "import PyQt6, pyte, pypdfium2" 2>/dev/null; then
    echo "[OK] PyQt6, pyte, and pypdfium2 available in active python3"
elif [ -x /usr/bin/python3 ] && /usr/bin/python3 -c "import PyQt6, pyte, pypdfium2" 2>/dev/null; then
    echo "[OK] PyQt6, pyte, and pypdfium2 available in /usr/bin/python3"
elif [ -x /usr/bin/python3 ] && /usr/bin/python3 -c "import PyQt6" 2>/dev/null; then
    echo "[OK] System PyQt6 detected — creating --system-site-packages .venv for native KDE Breeze..."
    /usr/bin/python3 -m venv --system-site-packages "$DIR/.venv"
    "$DIR/.venv/bin/pip" install --upgrade pip >/dev/null 2>&1 || true
    "$DIR/.venv/bin/pip" install pyte pypdfium2
elif command -v uv >/dev/null 2>&1; then
    echo "[OK] uv detected — provisioning isolated .venv..."
    uv venv --python 3.11 "$DIR/.venv"
    uv pip install --python "$DIR/.venv/bin/python" -r "$DIR/requirements.txt"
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

if [ -f "$DIR/assets/icon-256.png" ]; then
    mkdir -p "$HOME/.local/share/icons/hicolor/256x256/apps"
    cp -f "$DIR/assets/icon-256.png" "$HOME/.local/share/icons/hicolor/256x256/apps/agemacs.png"
    cp -f "$DIR/assets/icon-256.png" "$HOME/.local/share/icons/hicolor/256x256/apps/org.agyapps.AgyEditor.png"
fi

if [ "$(uname -s)" = "Linux" ]; then
    mkdir -p "$HOME/.local/share/applications"
    cat > "$HOME/.local/share/applications/agemacs.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.5
Name=AgyEditor (agemacs)
GenericName=Scientific Text & LaTeX Editor
Comment=LaTeX, Typst, Markdown & Quantum Chemistry Companion Editor
Exec=$DIR/agemacs %F
Icon=agemacs
Terminal=false
Categories=Utility;TextEditor;Chemistry;
MimeType=text/plain;text/x-tex;text/markdown;text/x-bibtex;text/x-python;
Keywords=latex;typst;markdown;editor;emacs;vim;chemistry;agymolden;lsp;
StartupNotify=true
StartupWMClass=agemacs
EOF

    command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
    command -v kbuildsycoca6 >/dev/null 2>&1 && kbuildsycoca6 >/dev/null 2>&1 || true
fi

if [ -x "$DIR/.venv/bin/python" ]; then
    "$DIR/.venv/bin/python" "$DIR/doctor.py" || true
else
    python3 "$DIR/doctor.py" || true
fi

case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) echo "Note: Add \$HOME/.local/bin to your PATH to launch 'agemacs' from any terminal." ;;
esac
echo "Done! Run 'agemacs' from any terminal."
