@echo off
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "%~dp0editor.py" %*
) else (
    python "%~dp0editor.py" %*
)
