# Packaging & Distribution (`agemacs`)

## Local Installers
- **Linux / macOS (Native KDE Plasma 6 / `.venv`):**
  - Run `./install.sh` (prefers `/usr/bin/python3` `--system-site-packages` when `PyQt6` is available so `breeze6.so` / `KDEPlasmaPlatformTheme6.so` load natively, or falls back to `uv` / `python3 -m venv`).
  - Uninstall with `./install.sh --uninstall`.
- **Windows (10 / 11):**
  - Run `powershell -ExecutionPolicy Bypass -File .\install.ps1` (prefers `uv` standalone Python 3.11, falls back to `py -3` / `python`).
  - Uninstall with `.\install.ps1 -Uninstall`.

## Cross-OS Packaging Templates & Scripts
- **Linux (`INST-1`):**
  - Desktop & AppStream metadata: `packaging/desktop/org.agyapps.AgyEditor.desktop`, `packaging/desktop/org.agyapps.AgyEditor.metainfo.xml`
  - Debian `.deb`: `./packaging/build-deb.sh [--out-dir DIR] [--stage-only]`
  - AppImage: `./packaging/build-appimage.sh [--out-dir DIR] [--stage-only]`
  - RPM: `./packaging/build-rpm.sh [--out-dir DIR] [--stage-only]` (`packaging/agemacs.spec`)
  - Flatpak: `packaging/flatpak/org.agyapps.AgyEditor.yaml`
- **macOS (`INST-2`):**
  - `.app` + `.dmg` (with standalone `uv` runtime): `./packaging/macos/build-dmg.sh [--out-dir DIR] [--stage-only]`
  - Homebrew Cask template: `packaging/macos/agemacs.rb`
- **Windows (`INST-3`):**
  - Inno Setup (with standalone `uv` runtime): `packaging/windows/agemacs.iss`
  - MSIX manifest: `packaging/windows/AppxManifest.xml`
  - Winget manifest template: `packaging/windows/agemacs.winget.yaml`
