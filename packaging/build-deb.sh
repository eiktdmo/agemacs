#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(grep -m1 '^version' "$ROOT/pyproject.toml" | cut -d'"' -f2)"
ARCH="all"
OUT_DIR="$ROOT/dist"
STAGE_ONLY=0

while [ $# -gt 0 ]; do
    case "$1" in
        --out-dir)
            OUT_DIR="$2"
            shift 2
            ;;
        --stage-only)
            STAGE_ONLY=1
            shift
            ;;
        -h|--help)
            echo "Usage: $0 [--out-dir DIR] [--stage-only]"
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

PKG="$OUT_DIR/agemacs_${VERSION}_${ARCH}"
rm -rf "$PKG"
mkdir -p \
    "$PKG/DEBIAN" \
    "$PKG/usr/bin" \
    "$PKG/usr/lib/agemacs/relay" \
    "$PKG/usr/lib/agemacs/assets" \
    "$PKG/usr/share/applications" \
    "$PKG/usr/share/metainfo" \
    "$PKG/usr/share/icons/hicolor/256x256/apps"

for pyfile in "$ROOT"/*.py; do
    base="$(basename "$pyfile")"
    case "$base" in
        test_*.py) continue ;;
    esac
    cp -f "$pyfile" "$PKG/usr/lib/agemacs/$base"
done

cp -f "$ROOT"/words_*.txt.gz "$PKG/usr/lib/agemacs/"
cp -f "$ROOT/requirements.txt" "$ROOT/pyproject.toml" "$ROOT/README.md" "$PKG/usr/lib/agemacs/"
cp -f "$ROOT/relay/worker.js" "$ROOT/relay/wrangler.toml" "$ROOT/relay/ws_relay.py" "$PKG/usr/lib/agemacs/relay/"
cp -f "$ROOT/assets/icon-256.png" "$PKG/usr/lib/agemacs/assets/icon-256.png"

cat > "$PKG/usr/bin/agemacs" <<'EOF'
#!/usr/bin/env bash
set -e
APP_DIR="/usr/lib/agemacs"
if [ -x "$APP_DIR/.venv/bin/python" ]; then
    exec "$APP_DIR/.venv/bin/python" "$APP_DIR/editor.py" "$@"
fi
if command -v python3 >/dev/null 2>&1; then
    exec python3 "$APP_DIR/editor.py" "$@"
fi
exec /usr/bin/python3 "$APP_DIR/editor.py" "$@"
EOF
chmod 0755 "$PKG/usr/bin/agemacs"

cp -f "$ROOT/assets/icon-256.png" "$PKG/usr/share/icons/hicolor/256x256/apps/org.agyapps.AgyEditor.png"
cp -f "$ROOT/assets/icon-256.png" "$PKG/usr/share/icons/hicolor/256x256/apps/agemacs.png"
cp -f "$ROOT/packaging/desktop/org.agyapps.AgyEditor.desktop" "$PKG/usr/share/applications/org.agyapps.AgyEditor.desktop"
cp -f "$ROOT/packaging/desktop/org.agyapps.AgyEditor.metainfo.xml" "$PKG/usr/share/metainfo/org.agyapps.AgyEditor.metainfo.xml"

cat > "$PKG/DEBIAN/control" <<EOF
Package: agemacs
Version: $VERSION
Section: editors
Priority: optional
Architecture: $ARCH
Depends: python3 (>= 3.10), python3-pyqt6, libgl1, libxkbcommon-x11-0
Recommends: poppler-utils, aspell
Suggests: texlive-latex-base, typst, ripgrep
Maintainer: AgyApps <maintainers@agyapps.org>
Description: Scientific LaTeX, Typst, Markdown & Quantum Chemistry Companion Editor
 AgyEditor (agemacs) is a lightweight PyQt6 scientific text editor with
 Emacs/Vim/Standard keybindings, live LaTeX and Typst PDF preview,
 JSON-RPC LSP integration, project-wide search/replace, named workspaces,
 Git gutter indicators, real-time collaboration, and AgyMolden integration.
EOF

cat > "$PKG/DEBIAN/postinst" <<'EOF'
#!/usr/bin/env bash
set -e
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
EOF
chmod 0755 "$PKG/DEBIAN/postinst"

if [ "$STAGE_ONLY" -eq 1 ]; then
    echo "Staged .deb package tree at: $PKG"
    exit 0
fi

if ! command -v dpkg-deb >/dev/null 2>&1; then
    echo "Error: dpkg-deb is not installed. Staged directory kept at $PKG" >&2
    exit 1
fi

mkdir -p "$OUT_DIR"
DEB_PATH="$OUT_DIR/agemacs_${VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group --build "$PKG" "$DEB_PATH"
echo "Built: $DEB_PATH"
