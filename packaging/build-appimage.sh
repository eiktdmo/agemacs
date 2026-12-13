#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(grep -m1 '^version' "$ROOT/pyproject.toml" | cut -d'"' -f2)"
ARCH="$(uname -m)"
OUT_DIR="$ROOT/dist"
STAGE_ONLY=0
BUNDLE_RUNTIME=1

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
        --no-runtime)
            BUNDLE_RUNTIME=0
            shift
            ;;
        -h|--help)
            echo "Usage: $0 [--out-dir DIR] [--stage-only] [--no-runtime]"
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

APPDIR="$OUT_DIR/AgyEditor.AppDir"
rm -rf "$APPDIR"
mkdir -p \
    "$APPDIR/usr/bin" \
    "$APPDIR/usr/lib/agemacs/relay" \
    "$APPDIR/usr/lib/agemacs/assets" \
    "$APPDIR/usr/share/applications" \
    "$APPDIR/usr/share/metainfo" \
    "$APPDIR/usr/share/icons/hicolor/256x256/apps"

for pyfile in "$ROOT"/*.py; do
    base="$(basename "$pyfile")"
    case "$base" in
        test_*.py) continue ;;
    esac
    cp -f "$pyfile" "$APPDIR/usr/lib/agemacs/$base"
done

cp -f "$ROOT"/words_*.txt.gz "$APPDIR/usr/lib/agemacs/"
cp -f "$ROOT/requirements.txt" "$ROOT/pyproject.toml" "$ROOT/README.md" "$APPDIR/usr/lib/agemacs/"
cp -f "$ROOT/relay/worker.js" "$ROOT/relay/wrangler.toml" "$ROOT/relay/ws_relay.py" "$APPDIR/usr/lib/agemacs/relay/"
cp -f "$ROOT/assets/icon-256.png" "$APPDIR/usr/lib/agemacs/assets/icon-256.png"

if [ "$BUNDLE_RUNTIME" -eq 1 ] && [ "$STAGE_ONLY" -eq 0 ] && command -v uv >/dev/null 2>&1; then
    echo "==> Provisioning standalone uv Python runtime inside AppDir..."
    uv python install 3.11 >/dev/null 2>&1 || true
    uv venv --python 3.11 --relocatable "$APPDIR/usr/runtime"
    uv pip install --python "$APPDIR/usr/runtime/bin/python" -r "$ROOT/requirements.txt"
fi

cat > "$APPDIR/AppRun" <<'EOF'
#!/usr/bin/env bash
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export QT_PLUGIN_PATH="${HERE}/usr/runtime/lib/python3.11/site-packages/PyQt6/Qt6/plugins${QT_PLUGIN_PATH:+:$QT_PLUGIN_PATH}"
if [ -x "$HERE/usr/runtime/bin/python" ]; then
    exec "$HERE/usr/runtime/bin/python" "$HERE/usr/lib/agemacs/editor.py" "$@"
fi
if [ -x /usr/bin/python3 ] && /usr/bin/python3 -c "import PyQt6" 2>/dev/null; then
    exec /usr/bin/python3 "$HERE/usr/lib/agemacs/editor.py" "$@"
fi
exec python3 "$HERE/usr/lib/agemacs/editor.py" "$@"
EOF
chmod 0755 "$APPDIR/AppRun"

ln -sf ../../AppRun "$APPDIR/usr/bin/agemacs"
cp -f "$ROOT/assets/icon-256.png" "$APPDIR/org.agyapps.AgyEditor.png"
cp -f "$ROOT/assets/icon-256.png" "$APPDIR/.DirIcon"
cp -f "$ROOT/assets/icon-256.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/org.agyapps.AgyEditor.png"
cp -f "$ROOT/packaging/desktop/org.agyapps.AgyEditor.desktop" "$APPDIR/org.agyapps.AgyEditor.desktop"
cp -f "$ROOT/packaging/desktop/org.agyapps.AgyEditor.desktop" "$APPDIR/usr/share/applications/org.agyapps.AgyEditor.desktop"
cp -f "$ROOT/packaging/desktop/org.agyapps.AgyEditor.metainfo.xml" "$APPDIR/usr/share/metainfo/org.agyapps.AgyEditor.metainfo.xml"

if [ "$STAGE_ONLY" -eq 1 ]; then
    echo "Staged AppDir at: $APPDIR"
    exit 0
fi

TOOL="${APPIMAGETOOL:-$(command -v appimagetool || true)}"
if [ -z "$TOOL" ]; then
    echo "Error: appimagetool not found. Install appimagetool or set APPIMAGETOOL=/path/to/appimagetool." >&2
    echo "Staged AppDir kept at: $APPDIR" >&2
    exit 1
fi

mkdir -p "$OUT_DIR"
OUT_APPIMAGE="$OUT_DIR/AgyEditor-${VERSION}-${ARCH}.AppImage"
ARCH="$ARCH" "$TOOL" "$APPDIR" "$OUT_APPIMAGE"
chmod 0755 "$OUT_APPIMAGE"
echo "Built: $OUT_APPIMAGE"
