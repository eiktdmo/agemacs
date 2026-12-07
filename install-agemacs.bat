@echo off
setlocal enabledelayedexpansion
rem ==============================================================================
rem AgyEditor (agemacs) Standalone 1-File Windows Installer
rem Downloads the latest AgyEditor from GitHub into %USERPROFILE%\AgyEditor,
rem creates an isolated .venv, installs dependencies, and adds Desktop/Start Menu
rem shortcuts. No Conda or Git required.
rem ==============================================================================

set "INSTALL_DIR=%USERPROFILE%\AgyEditor"
set "ZIP_URL=https://github.com/eiktdmo/agemacs/archive/refs/heads/main.zip"
set "ZIP_FILE=%TEMP%\agemacs-main.zip"
set "EXTRACT_DIR=%TEMP%\agemacs-extract"

set "NO_PAUSE=0"
if /i "%~1"=="--no-pause" set "NO_PAUSE=1"

echo ==========================================================
echo        AgyEditor (agemacs) Standalone Windows Installer
echo ==========================================================
echo.
echo Install folder: "%INSTALL_DIR%"
echo.

rem 1. Verify Python 3.9+ is installed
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

rem 2. Download latest AgyEditor source archive from GitHub
echo.
echo Downloading latest AgyEditor from GitHub...
if exist "%ZIP_FILE%" del /f /q "%ZIP_FILE%" >nul 2>&1
if exist "%EXTRACT_DIR%" rmdir /s /q "%EXTRACT_DIR%" >nul 2>&1

powershell -NoProfile -ExecutionPolicy Bypass -Command "try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri '%ZIP_URL%' -OutFile '%ZIP_FILE%' -UseBasicParsing } catch { Write-Error $_; exit 1 }"
if !errorlevel! neq 0 (
    echo [ERROR] Failed to download AgyEditor from GitHub.
    echo Check your internet connection and try again.
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

rem 3. Extract archive and sync into %USERPROFILE%\AgyEditor
echo Extracting files...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Expand-Archive -Path '%ZIP_FILE%' -DestinationPath '%EXTRACT_DIR%' -Force } catch { Write-Error $_; exit 1 }"
if !errorlevel! neq 0 (
    echo [ERROR] Failed to extract "%ZIP_FILE%".
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

if not exist "%INSTALL_DIR%" mkdir "%INSTALL_DIR%"
robocopy "%EXTRACT_DIR%\agemacs-main" "%INSTALL_DIR%" /E /XD .venv .git __pycache__ /NFL /NDL /NJH /NJS /NC /NS >nul
if !errorlevel! geq 8 (
    echo [ERROR] Failed to copy files into "%INSTALL_DIR%".
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

rem Clean up temporary download/extract files
del /f /q "%ZIP_FILE%" >nul 2>&1
rmdir /s /q "%EXTRACT_DIR%" >nul 2>&1

rem 4. Run the repo's windows-installer.bat
echo.
if not exist "%INSTALL_DIR%\windows-installer.bat" (
    echo [ERROR] windows-installer.bat was not found in "%INSTALL_DIR%".
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

call "%INSTALL_DIR%\windows-installer.bat" %1
exit /b !errorlevel!
