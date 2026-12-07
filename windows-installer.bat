@echo off
setlocal enabledelayedexpansion
rem ==============================================================================
rem AgyEditor (agemacs) Automated 1-Command Installer (Windows — no conda required)
rem ==============================================================================
cd /d "%~dp0" 2>nul
if errorlevel 1 (
    echo [ERROR] Could not enter the installer folder: "%~dp0"
    echo If you opened this file directly inside a .zip archive, extract the .zip first!
    pause
    exit /b 1
)
set "AGY_ROOT=%~dp0"
if "%AGY_ROOT:~-1%"=="\" set "AGY_ROOT=%AGY_ROOT:~0,-1%"

set "NO_PAUSE=0"
if /i "%~1"=="--no-pause" set "NO_PAUSE=1"

echo ==========================================================
echo          AgyEditor (agemacs) Automatic Source Installer
echo ==========================================================
echo.

rem 1. Detect Python 3.9+ (prefer Windows 'py -3' launcher, then 'python')
set "PY_CMD="
py -3 -c "import sys, venv; assert sys.version_info >= (3, 9)" >nul 2>&1
if !errorlevel! equ 0 (
    set "PY_CMD=py -3"
) else (
    python -c "import sys, venv; assert sys.version_info >= (3, 9)" >nul 2>&1
    if !errorlevel! equ 0 (
        set "PY_CMD=python"
    )
)

if "%PY_CMD%"=="" (
    echo [ERROR] Python 3.9 or newer was not found.
    echo Download Python 3.11+ from https://www.python.org/downloads/windows/
    echo Make sure to check "Add python.exe to PATH" during installation.
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

for /f "delims=" %%V in ('%PY_CMD% -c "import sys; print(sys.version.split()[0])"') do set "PY_VER=%%V"
echo [OK] Found Python %PY_VER% (%PY_CMD%)

rem 2. Create isolated .venv
echo.
echo Setting up isolated virtual environment in .venv...
if not exist ".venv\Scripts\python.exe" (
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv virtual environment.
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )
)

rem 3. Install core dependencies first (must succeed), then optional terminal extra
echo Upgrading pip...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1

echo Installing core AgyEditor dependencies...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Core installation failed. Check your internet connection and try again.
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

echo Installing optional native Windows terminal extra (best-effort)...
".venv\Scripts\python.exe" -m pip install --only-binary=:all: pywinpty >nul 2>&1 && echo   [OK] pywinpty || echo   [--] pywinpty skipped ^(optional^)

rem 4. Verify installation
echo.
".venv\Scripts\python.exe" doctor.py
if errorlevel 1 (
    echo [ERROR] Verification failed.
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

rem 5. Create Desktop and Start Menu shortcuts (handles spaces in folder paths safely)
echo.
echo Creating Desktop and Start Menu shortcuts...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$root = $env:AGY_ROOT; $ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut([System.IO.Path]::Combine([Environment]::GetFolderPath('Desktop'), 'AgyEditor.lnk')); $s.TargetPath = [System.IO.Path]::Combine($root, '.venv', 'Scripts', 'pythonw.exe'); $s.Arguments = '\"' + [System.IO.Path]::Combine($root, 'editor.py') + '\"'; $s.WorkingDirectory = $root; $s.Description = 'AgyEditor (agemacs) Scientific LaTeX, Markdown and QM Editor'; $s.Save()" >nul 2>&1
if !errorlevel! equ 0 (
    echo [OK] Desktop shortcut created: AgyEditor.lnk
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$root = $env:AGY_ROOT; $ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut([System.IO.Path]::Combine([Environment]::GetFolderPath('Programs'), 'AgyEditor.lnk')); $s.TargetPath = [System.IO.Path]::Combine($root, '.venv', 'Scripts', 'pythonw.exe'); $s.Arguments = '\"' + [System.IO.Path]::Combine($root, 'editor.py') + '\"'; $s.WorkingDirectory = $root; $s.Description = 'AgyEditor (agemacs) Scientific LaTeX, Markdown and QM Editor'; $s.Save()" >nul 2>&1
if !errorlevel! equ 0 (
    echo [OK] Start Menu shortcut created: AgyEditor.lnk
)

echo.
echo ==========================================================
echo [OK] Installation completed successfully!
echo.
echo Launch AgyEditor anytime with:
echo    agemacs.bat
echo    .venv\Scripts\pythonw.exe editor.py
echo    (or double-click the AgyEditor Desktop / Start Menu shortcut)
echo ==========================================================
echo.
if "%NO_PAUSE%"=="0" pause
