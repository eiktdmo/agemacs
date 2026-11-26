@echo off
title AgyEditor (agemacs) Windows Installer
setlocal enabledelayedexpansion

cd /d "%~dp0"

echo ========================================================
echo         AgyEditor (agemacs) Installer (Windows)
echo ========================================================
echo.

set "PY_EXE="
set "PY_ARG="
python --version >nul 2>&1
if not errorlevel 1 (
    set "PY_EXE=python"
) else (
    py -3 --version >nul 2>&1
    if not errorlevel 1 (
        set "PY_EXE=py"
        set "PY_ARG=-3"
    )
)

if "!PY_EXE!"=="" (
    for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
        if exist "%%D\python.exe" set "PY_EXE=%%D\python.exe"
    )
)

if "!PY_EXE!"=="" (
    where winget >nul 2>&1
    if not errorlevel 1 (
        echo Installing Python 3.12 via winget...
        winget install -e --id Python.Python.3.12 --scope user --accept-source-agreements --accept-package-agreements
        for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
            if exist "%%D\python.exe" set "PY_EXE=%%D\python.exe"
        )
    )
)

if "!PY_EXE!"=="" (
    echo [ERROR] Python 3 was not detected on your system.
    echo Please install Python 3 from https://www.python.org/downloads/
    echo and check "Add Python to PATH" during setup.
    pause
    exit /b 1
)

echo Found Python engine: !PY_EXE! !PY_ARG!

set "WHL_FILE="
for %%f in (*.whl) do set "WHL_FILE=%%f"
if "!WHL_FILE!"=="" (
    echo [ERROR] No .whl file found in this folder. Extract the whole ZIP first.
    pause
    exit /b 1
)
echo Package found: !WHL_FILE!
echo.

for %%I in ("!WHL_FILE!") do set "WHL_SIG=%%~nxI|%%~zI|%%~tI"
set "STAMP_FILE=agemacs_env\.installed_whl"
set "ENV_PY=agemacs_env\Scripts\python.exe"
set "FRESH_INSTALL=0"

if not exist "agemacs_env\Scripts\agemacs.exe" (
    set "FRESH_INSTALL=1"
    echo [1/2] Setting up local isolated environment in .\agemacs_env...
    if exist agemacs_env rmdir /s /q agemacs_env
    "!PY_EXE!" !PY_ARG! -m venv agemacs_env
    if errorlevel 1 (
        echo [ERROR] Could not create the Python virtual environment.
        pause
        exit /b 1
    )
    "!ENV_PY!" -m pip install --upgrade pip >nul 2>&1
    echo [2/2] Installing AgyEditor, PyQt6, pyte, and pypdfium2 ^(needs internet, ~1 min^)...
    "!ENV_PY!" -m pip install "!WHL_FILE!"
    if errorlevel 1 (
        echo [ERROR] Installation failed. Check your internet connection and run again.
        pause
        exit /b 1
    )
    "!ENV_PY!" -m pip install --only-binary=:all: pywinpty >nul 2>&1
    > "!STAMP_FILE!" echo !WHL_SIG!
) else (
    set "PREV_SIG="
    if exist "!STAMP_FILE!" set /p PREV_SIG=<"!STAMP_FILE!"
    if not "!WHL_SIG!"=="!PREV_SIG!" (
        echo Updating local environment...
        "!ENV_PY!" -m pip install --upgrade --force-reinstall "!WHL_FILE!" >nul 2>&1
        "!ENV_PY!" -m pip install --only-binary=:all: pywinpty >nul 2>&1
        > "!STAMP_FILE!" echo !WHL_SIG!
    )
)

if not exist "agemacs_env\Scripts\agemacs.exe" (
    echo [ERROR] agemacs was not installed correctly. Delete the agemacs_env folder and run again.
    pause
    exit /b 1
)

if "!FRESH_INSTALL!"=="1" (
    echo.
    set "MAKE_ICON=Y"
    set /p MAKE_ICON="Create a Desktop icon for AgyEditor (agemacs)? [Y/n]: "
    if /I not "!MAKE_ICON!"=="N" (
        powershell -NoProfile -Command "$d = [Environment]::GetFolderPath('Desktop'); $ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut((Join-Path $d 'AgyEditor (agemacs).lnk')); $s.TargetPath = '%CD%\agemacs_env\Scripts\agemacs.exe'; $s.WorkingDirectory = '%CD%'; $s.Description = 'AgyEditor (agemacs)'; $s.Save()" >nul 2>&1
        if not errorlevel 1 (
            echo Desktop shortcut created: AgyEditor ^(agemacs^)
        ) else (
            echo Could not create .lnk shortcut; you can create one anytime from Tools -^> Create Desktop Shortcut...
        )
    )
)

echo.
echo Starting AgyEditor (agemacs)...
start "" "agemacs_env\Scripts\agemacs.exe" %*
exit /b 0
