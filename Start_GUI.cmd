@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" if exist ".venv\.pdf-factory-setup" goto launch
call "%~dp0Install.cmd" --full --unattended
if errorlevel 1 (
  pause
  exit /b 1
)
:launch
start "" ".venv\Scripts\pythonw.exe" -m pdf_factory.gui
