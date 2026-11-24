@echo off
set "DIR=%~dp0"
echo Installing AgyEditor (agemacs)...
python -c "import PyQt6, pyte, pypdfium2" 2>nul
if errorlevel 1 (
    echo Installing dependencies (PyQt6, pyte, pypdfium2) into local .venv...
    python -m venv "%DIR%.venv" 2>nul
    if exist "%DIR%.venv\Scripts\pip.exe" (
        "%DIR%.venv\Scripts\pip.exe" install -r "%DIR%requirements.txt"
    ) else (
        pip install --user -r "%DIR%requirements.txt" || pip install -r "%DIR%requirements.txt"
    )
)
if exist "%DIR%.venv\Scripts\python.exe" (
    "%DIR%.venv\Scripts\python.exe" "%DIR%doctor.py"
) else (
    python "%DIR%doctor.py"
)
echo.
echo Done! You can now double-click agemacs.bat or add "%DIR%" to your Windows PATH to run 'agemacs' from any terminal.
pause
