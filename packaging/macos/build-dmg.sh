#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION="$(grep -m1 '^version' "$ROOT/pyproject.toml" | cut -d'"' -f2)"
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

APP_BUNDLE="$OUT_DIR/AgyEditor.app"
CONTENTS="$APP_BUNDLE/Contents"
MACOS_DIR="$CONTENTS/MacOS"
RES_DIR="$CONTENTS/Resources"
APP_SRC="$RES_DIR/app"

rm -rf "$APP_BUNDLE"
mkdir -p "$MACOS_DIR" "$APP_SRC/relay" "$APP_SRC/assets"

for pyfile in "$ROOT"/*.py; do
    base="$(basename "$pyfile")"
    case "$base" in
        test_*.py) continue ;;
    esac
    cp -f "$pyfile" "$APP_SRC/$base"
done
cp -f "$ROOT"/words_*.txt.gz "$ROOT/requirements.txt" "$ROOT/pyproject.toml" "$ROOT/README.md" "$APP_SRC/"
cp -f "$ROOT/relay/worker.js" "$ROOT/relay/wrangler.toml" "$ROOT/relay/ws_relay.py" "$APP_SRC/relay/"
cp -f "$ROOT/assets/icon-256.png" "$APP_SRC/assets/icon-256.png"
cp -f "$ROOT/assets/icon-256.png" "$RES_DIR/icon-256.png"

if [ "$BUNDLE_RUNTIME" -eq 1 ] && [ "$STAGE_ONLY" -eq 0 ]; then
    if ! command -v uv >/dev/null 2>&1; then
        echo "Error: 'uv' is required to bundle the standalone macOS Python runtime." >&2
        echo "Install uv via: curl -LsSf https://astral.sh/uv/install.sh | sh (or brew install uv)" >&2
        exit 1
    fi
    echo "==> Provisioning standalone uv Python 3.11 runtime inside .app bundle..."
    uv python install 3.11
    uv venv --python 3.11 --relocatable "$RES_DIR/runtime"
    uv pip install --python "$RES_DIR/runtime/bin/python" -r "$ROOT/requirements.txt"
fi

if command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
    ICONSET="$OUT_DIR/AgyEditor.iconset"
    rm -rf "$ICONSET"
    mkdir -p "$ICONSET"
    sips -z 16 16     "$ROOT/assets/icon-256.png" --out "$ICONSET/icon_16x16.png" >/dev/null
    sips -z 32 32     "$ROOT/assets/icon-256.png" --out "$ICONSET/icon_16x16@2x.png" >/dev/null
    sips -z 32 32     "$ROOT/assets/icon-256.png" --out "$ICONSET/icon_32x32.png" >/dev/null
    sips -z 64 64     "$ROOT/assets/icon-256.png" --out "$ICONSET/icon_32x32@2x.png" >/dev/null
    sips -z 128 128   "$ROOT/assets/icon-256.png" --out "$ICONSET/icon_128x128.png" >/dev/null
    sips -z 256 256   "$ROOT/assets/icon-256.png" --out "$ICONSET/icon_128x128@2x.png" >/dev/null
    sips -z 256 256   "$ROOT/assets/icon-256.png" --out "$ICONSET/icon_256x256.png" >/dev/null
    iconutil -c icns "$ICONSET" -o "$RES_DIR/AppIcon.icns"
    rm -rf "$ICONSET"
fi

cat > "$CONTENTS/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleDisplayName</key>
  <string>AgyEditor</string>
  <key>CFBundleExecutable</key>
  <string>agemacs</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>org.agyapps.AgyEditor</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>AgyEditor</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${VERSION}</string>
  <key>CFBundleVersion</key>
  <string>${VERSION}</string>
  <key>LSMinimumSystemVersion</key>
  <string>12.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>CFBundleDocumentTypes</key>
  <array>
    <dict>
      <key>CFBundleTypeExtensions</key>
      <array>
        <string>tex</string>
        <string>typ</string>
        <string>md</string>
        <string>bib</string>
        <string>py</string>
        <string>txt</string>
      </array>
      <key>CFBundleTypeName</key>
      <string>Scientific Text Document</string>
      <key>CFBundleTypeRole</key>
      <string>Editor</string>
    </dict>
  </array>
</dict>
</plist>
EOF

cat > "$MACOS_DIR/agemacs" <<'EOF'
#!/usr/bin/env bash
set -e
CONTENTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RES_DIR="$CONTENTS_DIR/Resources"
APP_SRC="$RES_DIR/app"
RUNTIME_PY="$RES_DIR/runtime/bin/python"

if [ -x "$RUNTIME_PY" ]; then
    exec "$RUNTIME_PY" "$APP_SRC/editor.py" "$@"
fi
exec python3 "$APP_SRC/editor.py" "$@"
EOF
chmod 0755 "$MACOS_DIR/agemacs"

if [ "$STAGE_ONLY" -eq 1 ]; then
    echo "Staged macOS .app bundle at: $APP_BUNDLE"
    exit 0
fi

if ! command -v hdiutil >/dev/null 2>&1; then
    echo "Error: hdiutil is only available on macOS. Staged .app kept at $APP_BUNDLE" >&2
    exit 1
fi

DMG_STAGE="$OUT_DIR/dmg_stage"
DMG_PATH="$OUT_DIR/AgyEditor-${VERSION}-macOS.dmg"
rm -rf "$DMG_STAGE" "$DMG_PATH"
mkdir -p "$DMG_STAGE"
cp -R "$APP_BUNDLE" "$DMG_STAGE/AgyEditor.app"
ln -s /Applications "$DMG_STAGE/Applications"

hdiutil create \
    -volname "AgyEditor ${VERSION}" \
    -srcfolder "$DMG_STAGE" \
    -ov \
    -format UDZO \
    "$DMG_PATH"

rm -rf "$DMG_STAGE"
echo "Built: $DMG_PATH"
