"""Static regression checks for the unified AgyEditor (agemacs) Windows installers."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_install_agemacs_bat_invariants():
    text = (ROOT / "install-agemacs.bat").read_text(encoding="utf-8")
    assert "setlocal enabledelayedexpansion" in text
    # Inside delayed expansion, always use !errorlevel! instead of %errorlevel%
    assert "%errorlevel%" not in text.lower()
    # Dual-mode detection (local repo vs standalone web)
    assert 'exist "%~dp0editor.py"' in text
    assert "agemacs/archive/refs/heads/main.zip" in text
    # UNC / unextracted zip guard
    assert 'cd /d "%~dp0"' in text
    # Python detection + winget auto-install fallback
    assert "import sys, venv; assert sys.version_info >= (3, 9)" in text
    assert "%LOCALAPPDATA%\\Programs\\Python\\%%D\\python.exe" in text
    assert "winget install -e --id Python.Python.3.12" in text
    # No backslash-escaped quotes in cmd.exe set statements
    assert '\\"%LOCALAPPDATA%' not in text
    # Verification + VC++ hint + Desktop & Start Menu shortcuts + --no-pause
    assert "doctor.py" in text
    assert "vc_redist.x64.exe" in text
    assert "GetFolderPath('Desktop')" in text
    assert "GetFolderPath('Programs')" in text
    assert 'if "%NO_PAUSE%"=="0" pause' in text


def test_windows_installer_and_install_bat_delegate():
    win_bat = (ROOT / "windows-installer.bat").read_text(encoding="utf-8")
    assert 'call "%~dp0install-agemacs.bat" %*' in win_bat
    install_bat = (ROOT / "install.bat").read_text(encoding="utf-8")
    assert 'call "%~dp0windows-installer.bat" %*' in install_bat


if __name__ == "__main__":
    test_install_agemacs_bat_invariants()
    test_windows_installer_and_install_bat_delegate()
    print("OK: AgyEditor Windows installer checks passed.")
