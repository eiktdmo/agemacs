@echo off
title AgyEditor (agemacs) One-Click Launcher
setlocal enabledelayedexpansion

cd /d "%~dp0"

echo ========================================================
echo          AgyEditor (agemacs) Launcher (Windows)
echo ========================================================
echo.

set "PY_CMD="
python --version >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=python"
) else (
    py -3 --version >nul 2>&1
    if not errorlevel 1 (
        set "PY_CMD=py -3"
    ) else (
        py --version >nul 2>&1
        if not errorlevel 1 (
            set "PY_CMD=py"
        )
    )
)

if "%PY_CMD%"=="" (
    for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
        if exist "%%D\python.exe" (
            set "PY_CMD=%%D\python.exe"
        )
    )
)

if "%PY_CMD%"=="" (
    where winget >nul 2>&1
    if not errorlevel 1 (
        echo Installing Python 3.12 via winget...
        winget install -e --id Python.Python.3.12 --scope user --accept-source-agreements --accept-package-agreements
        for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
            if exist "%%D\python.exe" set "PY_CMD=%%D\python.exe"
        )
        if "%PY_CMD%"=="" (
            python --version >nul 2>&1 && set "PY_CMD=python"
        )
    )
)

if "%PY_CMD%"=="" (
    echo [ERROR] Python 3 was not detected on your system.
    echo Please install Python 3 from https://www.python.org/downloads/
    echo and check "Add Python to PATH" during setup.
    pause
    exit /b 1
)

echo Found Python engine: %PY_CMD%

set "WHL_FILE="
for %%f in (*.whl) do (
    set "WHL_FILE=%%f"
)

if "%WHL_FILE%"=="" (
    echo [ERROR] No .whl file found in this folder.
    pause
    exit /b 1
)

echo Package found: %WHL_FILE%
echo.

for %%I in ("%WHL_FILE%") do set "WHL_SIG=%%~nxI|%%~zI|%%~tI"
set "STAMP_FILE=agemacs_env\.installed_whl"

if not exist "agemacs_env\Scripts\python.exe" (
    echo [1/2] Setting up local isolated environment in .\agemacs_env...
    %PY_CMD% -m venv agemacs_env
    call agemacs_env\Scripts\activate.bat
    python -m pip install --upgrade pip >nul 2>&1
    echo [2/2] Installing AgyEditor, PyQt6, pyte, and pypdfium2...
    pip install "%WHL_FILE%"
    > "%STAMP_FILE%" echo !WHL_SIG!
) else (
    call agemacs_env\Scripts\activate.bat
    set "PREV_SIG="
    if exist "%STAMP_FILE%" set /p PREV_SIG=<"%STAMP_FILE%"
    if not "!WHL_SIG!"=="!PREV_SIG!" (
        echo Updating local environment...
        pip install --upgrade --force-reinstall --no-deps "%WHL_FILE%" >nul 2>&1
        > "%STAMP_FILE%" echo !WHL_SIG!
    )
)

echo.
echo Starting AgyEditor (agemacs)...
start "" agemacs_env\Scripts\agemacs.exe %*
exit /b 0
