@echo off
title AgyEditor (agemacs) One-Click Windows Installer
setlocal enabledelayedexpansion

set "NO_PAUSE=0"
if /i "%~1"=="--no-pause" set "NO_PAUSE=1"

REM Guard against UNC paths or running directly from inside an unextracted .zip
cd /d "%~dp0" || (
    echo [ERROR] Could not change directory to "%~dp0".
    echo If you are running from a network/UNC path or inside a .zip, extract to a local folder first.
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

set "SCRIPT_DIR=%~dp0"
if "!SCRIPT_DIR:~-1!"=="\" set "SCRIPT_DIR=!SCRIPT_DIR:~0,-1!"

echo ========================================================
echo     AgyEditor (agemacs) One-Click Windows Installer
echo ========================================================
echo.

REM ------------------------------------------------------------------
REM 1. Detect Mode: Local Repo Mode vs. Standalone 1-File Web Mode
REM ------------------------------------------------------------------
set "INSTALL_DIR="
if exist "%~dp0editor.py" (
    set "INSTALL_DIR=!SCRIPT_DIR!"
    echo [MODE] Local repository detected: "!INSTALL_DIR!"
) else (
    set "INSTALL_DIR=%USERPROFILE%\AgyEditor"
    echo [MODE] Standalone web installer mode.
    echo Target directory: "!INSTALL_DIR!"
    echo.

    if not exist "!INSTALL_DIR!" mkdir "!INSTALL_DIR!"
    set "ZIP_FILE=%TEMP%\agemacs_main.zip"
    set "EXTRACT_TMP=%TEMP%\agemacs_extract"

    echo Downloading latest AgyEditor from GitHub...
    set "REPO_URL=https://github.com/eiktdmo/agemacs/archive/refs/heads/main.zip"
    set "DL_OK=0"
    where curl.exe >nul 2>&1
    if !errorlevel! equ 0 (
        curl.exe -fSL --progress-bar --connect-timeout 30 --retry 3 --retry-delay 2 -o "!ZIP_FILE!" "!REPO_URL!"
        if !errorlevel! equ 0 set "DL_OK=1"
    )
    if "!DL_OK!"=="0" (
        echo Trying PowerShell download fallback...
        powershell -NoProfile -ExecutionPolicy Bypass -Command ^
            "$ProgressPreference = 'SilentlyContinue'; " ^
            "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; " ^
            "Invoke-WebRequest -Uri $env:REPO_URL -OutFile $env:ZIP_FILE -UseBasicParsing"
        if !errorlevel! equ 0 set "DL_OK=1"
    )
    if "!DL_OK!"=="0" (
        echo.
        echo [ERROR] Failed to download AgyEditor from GitHub.
        echo Please check your internet connection and try again.
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )

    if exist "!EXTRACT_TMP!" rmdir /s /q "!EXTRACT_TMP!"
    mkdir "!EXTRACT_TMP!" >nul 2>&1
    echo Extracting archive...
    set "EXT_OK=0"
    where tar.exe >nul 2>&1
    if !errorlevel! equ 0 (
        tar.exe -xf "!ZIP_FILE!" -C "!EXTRACT_TMP!" >nul 2>&1
        if !errorlevel! equ 0 set "EXT_OK=1"
    )
    if "!EXT_OK!"=="0" (
        powershell -NoProfile -ExecutionPolicy Bypass -Command ^
            "$ProgressPreference = 'SilentlyContinue'; " ^
            "Expand-Archive -Path $env:ZIP_FILE -DestinationPath $env:EXTRACT_TMP -Force"
        if !errorlevel! equ 0 set "EXT_OK=1"
    )
    if "!EXT_OK!"=="0" (
        echo.
        echo [ERROR] Failed to extract "!ZIP_FILE!".
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )

    if exist "!EXTRACT_TMP!\agemacs-main\editor.py" (
        robocopy "!EXTRACT_TMP!\agemacs-main" "!INSTALL_DIR!" /E /XD .venv .git __pycache__ /NFL /NDL /NJH /NJS /NC /NS /NP >nul
        if !errorlevel! geq 8 (
            echo [ERROR] Failed to copy extracted files to "!INSTALL_DIR!".
            if "%NO_PAUSE%"=="0" pause
            exit /b 1
        )
    ) else (
        echo [ERROR] Unexpected archive layout in downloaded zip.
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )

    del /f /q "!ZIP_FILE!" >nul 2>&1
    rmdir /s /q "!EXTRACT_TMP!" >nul 2>&1
    echo [OK] Source downloaded to "!INSTALL_DIR!".
)

cd /d "!INSTALL_DIR!" || (
    echo [ERROR] Could not enter "!INSTALL_DIR!".
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)
echo.

REM ------------------------------------------------------------------
REM 2. Detect real Python 3.9+ (avoids Windows Microsoft Store stub)
REM ------------------------------------------------------------------
set "PY_CMD="
set "PY_IS_EXE=0"

py -3 -c "import sys, venv; assert sys.version_info >= (3, 9)" >nul 2>&1
if !errorlevel! equ 0 (
    set "PY_CMD=py -3"
) else (
    python -c "import sys, venv; assert sys.version_info >= (3, 9)" >nul 2>&1
    if !errorlevel! equ 0 (
        set "PY_CMD=python"
    )
)

REM Probe standard per-user and system install paths if not in PATH
if "!PY_CMD!"=="" (
    for /f "delims=" %%D in ('dir /b /ad "%LOCALAPPDATA%\Programs\Python\Python3*" 2^>nul') do (
        if exist "%LOCALAPPDATA%\Programs\Python\%%D\python.exe" (
            "%LOCALAPPDATA%\Programs\Python\%%D\python.exe" -c "import sys, venv; assert sys.version_info >= (3, 9)" >nul 2>&1
            if !errorlevel! equ 0 (
                set "PY_CMD=%LOCALAPPDATA%\Programs\Python\%%D\python.exe"
                set "PY_IS_EXE=1"
            )
        )
    )
)
if "!PY_CMD!"=="" (
    for /d %%D in ("%ProgramFiles%\Python3*") do (
        if exist "%%D\python.exe" (
            "%%D\python.exe" -c "import sys, venv; assert sys.version_info >= (3, 9)" >nul 2>&1
            if !errorlevel! equ 0 (
                set "PY_CMD=%%D\python.exe"
                set "PY_IS_EXE=1"
            )
        )
    )
)

REM Auto-install Python 3.12 via winget if still missing
if "!PY_CMD!"=="" (
    echo [NOTICE] Python 3.9+ was not detected on your system.
    echo Attempting automatic installation via Windows Package Manager (winget)...
    echo.
    where winget >nul 2>&1
    if !errorlevel! equ 0 (
        echo Installing official Python 3.12...
        winget install -e --id Python.Python.3.12 --source winget --scope user --accept-source-agreements --accept-package-agreements
        if !errorlevel! equ 0 (
            echo [SUCCESS] Python 3.12 installed!
            for /f "delims=" %%D in ('dir /b /ad "%LOCALAPPDATA%\Programs\Python\Python3*" 2^>nul') do (
                if exist "%LOCALAPPDATA%\Programs\Python\%%D\python.exe" (
                    "%LOCALAPPDATA%\Programs\Python\%%D\python.exe" -c "import sys, venv; assert sys.version_info >= (3, 9)" >nul 2>&1
                    if !errorlevel! equ 0 (
                        set "PY_CMD=%LOCALAPPDATA%\Programs\Python\%%D\python.exe"
                        set "PY_IS_EXE=1"
                    )
                )
            )
        )
    )
)

if "!PY_CMD!"=="" (
    echo [ERROR] Python 3.9 or newer was not detected on your system.
    echo.
    echo Please install Python 3.12 from:
    echo   https://www.python.org/downloads/windows/
    echo.
    echo [IMPORTANT] Check the box "Add Python to PATH" during setup, then double-click this file again!
    echo.
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

echo [OK] Found Python: !PY_CMD!
echo.

REM ------------------------------------------------------------------
REM 3. Create .venv & Install AgyEditor Dependencies
REM ------------------------------------------------------------------
set "VENV_DIR=!INSTALL_DIR!\.venv"
set "VENV_PY=!VENV_DIR!\Scripts\python.exe"
set "VENV_PYW=!VENV_DIR!\Scripts\pythonw.exe"
set "EDITOR_PY=!INSTALL_DIR!\editor.py"

if not exist "!VENV_PY!" (
    echo Creating virtual environment in ".venv"...
    if "!PY_IS_EXE!"=="1" (
        "!PY_CMD!" -m venv "!VENV_DIR!"
    ) else (
        !PY_CMD! -m venv "!VENV_DIR!"
    )
    if !errorlevel! neq 0 (
        echo [ERROR] Failed to create virtual environment.
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )
) else (
    echo [OK] Using existing virtual environment in ".venv".
)

echo Upgrading pip...
"!VENV_PY!" -m pip install --disable-pip-version-check --retries 3 --timeout 30 --upgrade pip
if !errorlevel! neq 0 (
    echo [WARNING] Could not upgrade pip; continuing with existing version...
)

echo Installing core AgyEditor dependencies...
"!VENV_PY!" -m pip install --disable-pip-version-check --retries 3 --timeout 30 -r "!INSTALL_DIR!\requirements.txt"
if !errorlevel! neq 0 (
    echo.
    echo [ERROR] Failed to install AgyEditor dependencies.
    echo Please check your internet connection and try again.
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

echo Installing optional native Windows terminal extra (best-effort)...
"!VENV_PY!" -m pip install --disable-pip-version-check --only-binary=:all: pywinpty >nul 2>&1 && echo   [OK] pywinpty || echo   [--] pywinpty skipped ^(optional^)
echo.

REM ------------------------------------------------------------------
REM 4. Verify Installation (with VC++ Redistributable Hint)
REM ------------------------------------------------------------------
echo Verifying installation...
"!VENV_PY!" "!INSTALL_DIR!\doctor.py"
if !errorlevel! neq 0 (
    echo.
    echo [ERROR] Verification failed.
    echo If PyQt6 failed to load DLLs, install the Microsoft Visual C++ Redistributable:
    echo   https://aka.ms/vs/17/release/vc_redist.x64.exe
    echo.
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)
echo.

REM ------------------------------------------------------------------
REM 5. Register CLI Launcher (agemacs) & Create Shortcuts
REM ------------------------------------------------------------------
set "BIN_DIR=%LOCALAPPDATA%\Programs\AgyApps"
if not exist "!BIN_DIR!" mkdir "!BIN_DIR!" >nul 2>&1
(
    echo @echo off
    echo start "" "!VENV_PYW!" "!EDITOR_PY!" %%*
) > "!BIN_DIR!\agemacs.bat"

echo Creating Desktop and Start Menu shortcuts...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$Wsh = New-Object -ComObject WScript.Shell; " ^
    "$Desktop = [Environment]::GetFolderPath('Desktop'); " ^
    "$StartMenu = [Environment]::GetFolderPath('Programs'); " ^
    "foreach ($Dir in @($Desktop, $StartMenu)) { " ^
    "  if ($Dir -and (Test-Path $Dir)) { " ^
    "    $Lnk = $Wsh.CreateShortcut((Join-Path $Dir 'AgyEditor.lnk')); " ^
    "    $Lnk.TargetPath = $env:VENV_PYW; " ^
    "    $Lnk.Arguments = '\"' + $env:EDITOR_PY + '\"'; " ^
    "    $Lnk.WorkingDirectory = $env:INSTALL_DIR; " ^
    "    $Lnk.Description = 'AgyEditor (agemacs) Scientific LaTeX, Typst, Markdown and QM Editor'; " ^
    "    $Lnk.Save(); " ^
    "  } " ^
    "}; " ^
    "$UserPath = [Environment]::GetEnvironmentVariable('Path', 'User'); " ^
    "if (-not $UserPath) { [Environment]::SetEnvironmentVariable('Path', $env:BIN_DIR, 'User'); } " ^
    "elseif (($UserPath -split ';') -notcontains $env:BIN_DIR) { [Environment]::SetEnvironmentVariable('Path', ($UserPath + ';' + $env:BIN_DIR), 'User'); }"
if !errorlevel! neq 0 (
    echo [WARNING] Could not create one or more shortcuts. You can still launch via:
    echo   "!VENV_PYW!" "!EDITOR_PY!"
) else (
    echo [OK] Desktop and Start Menu shortcuts created ("AgyEditor").
)

echo.
echo ========================================================
echo   Installation Complete! You can now launch "AgyEditor"
echo   from your Desktop, Start Menu, or terminal ("agemacs").
echo ========================================================
echo.
if "%NO_PAUSE%"=="0" pause
exit /b 0
