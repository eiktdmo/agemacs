#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(grep -m1 '^version' "$ROOT/pyproject.toml" | cut -d'"' -f2)"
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

RPMTOP="$OUT_DIR/rpmbuild"
rm -rf "$RPMTOP"
mkdir -p "$RPMTOP"/{BUILD,RPMS,SOURCES,SPECS,SRPMS}

SRC_STAGE="$RPMTOP/agemacs-${VERSION}"
mkdir -p "$SRC_STAGE/relay" "$SRC_STAGE/assets" "$SRC_STAGE/packaging/desktop"
for pyfile in "$ROOT"/*.py; do
    base="$(basename "$pyfile")"
    case "$base" in
        test_*.py) continue ;;
    esac
    cp -f "$pyfile" "$SRC_STAGE/$base"
done
cp -f "$ROOT"/words_*.txt.gz "$ROOT/requirements.txt" "$ROOT/pyproject.toml" "$ROOT/README.md" "$SRC_STAGE/"
cp -f "$ROOT/relay/worker.js" "$ROOT/relay/wrangler.toml" "$ROOT/relay/ws_relay.py" "$SRC_STAGE/relay/"
cp -f "$ROOT/assets/icon-256.png" "$SRC_STAGE/assets/"
cp -f "$ROOT/packaging/desktop/org.agyapps.AgyEditor.desktop" "$ROOT/packaging/desktop/org.agyapps.AgyEditor.metainfo.xml" "$SRC_STAGE/packaging/desktop/"

tar -C "$RPMTOP" -czf "$RPMTOP/SOURCES/agemacs-${VERSION}.tar.gz" "agemacs-${VERSION}"
rm -rf "$SRC_STAGE"
sed "s/^Version:.*/Version:        $VERSION/" "$ROOT/packaging/agemacs.spec" > "$RPMTOP/SPECS/agemacs.spec"

if [ "$STAGE_ONLY" -eq 1 ]; then
    echo "Staged RPM build tree at: $RPMTOP"
    exit 0
fi

if ! command -v rpmbuild >/dev/null 2>&1; then
    echo "Error: rpmbuild is not installed (install 'rpm' / 'rpm-build'). Staged tree kept at $RPMTOP" >&2
    exit 1
fi

rpmbuild --define "_topdir $RPMTOP" -bb "$RPMTOP/SPECS/agemacs.spec"
find "$RPMTOP/RPMS" -name '*.rpm' -exec cp -f {} "$OUT_DIR/" \;
echo "Built RPM in $OUT_DIR"
