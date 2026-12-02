@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo The project environment is missing. Run uv sync --locked in this folder.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m pdf_factory.gui
