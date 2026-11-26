#!/usr/bin/env bash
# ====================================================================
# Package AgyEditor (agemacs) into wheel and One-Click Bundle
# ====================================================================
set -e

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
cd "$DIR"

CANDIDATE_PYTHONS=(
    "$VIRTUAL_ENV/bin/python"
    ".venv/bin/python"
    "venv/bin/python"
    "$(command -v python3 2>/dev/null || true)"
    "$(command -v python 2>/dev/null || true)"
)

PYTHON_BIN=""
for py in "${CANDIDATE_PYTHONS[@]}"; do
    if [ -n "$py" ] && [ -x "$py" ]; then
        PYTHON_BIN="$py"
        break
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    echo "[ERROR] No usable Python interpreter found!"
    exit 1
fi

echo "==> Building agemacs wheel using $PYTHON_BIN..."
mkdir -p dist
rm -f dist/*.whl
if "$PYTHON_BIN" -m build --version &>/dev/null; then
    "$PYTHON_BIN" -m build --wheel --outdir dist/
else
    "$PYTHON_BIN" -m pip wheel --no-deps . -w dist/
fi

WHL=$(ls -t dist/agemacs-*.whl 2>/dev/null | head -n 1)
if [ ! -f "$WHL" ]; then
    echo "[ERROR] Expected wheel was not produced!"
    exit 1
fi
echo "==> Built: $WHL"

BUNDLE_DIR="dist/Agemacs_OneClick_Bundle"
rm -rf "$BUNDLE_DIR"
mkdir -p "$BUNDLE_DIR"

cp bundle_template/README.txt "$BUNDLE_DIR/"
cp bundle_template/Run_Mac_or_Linux.sh "$BUNDLE_DIR/"
cp bundle_template/windows-installer.bat "$BUNDLE_DIR/"
chmod +x "$BUNDLE_DIR/Run_Mac_or_Linux.sh"
cp "$WHL" "$BUNDLE_DIR/"

echo "==> Packaging Agemacs_OneClick_Bundle.zip..."
rm -f Agemacs_OneClick_Bundle.zip dist/Agemacs_OneClick_Bundle.zip
(cd dist && zip -r ../Agemacs_OneClick_Bundle.zip Agemacs_OneClick_Bundle)
cp -f Agemacs_OneClick_Bundle.zip dist/Agemacs_OneClick_Bundle.zip

echo "==> Successfully created Agemacs_OneClick_Bundle.zip!"
ls -lh Agemacs_OneClick_Bundle.zip
