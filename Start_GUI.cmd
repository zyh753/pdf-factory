@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" if exist ".venv\.pdf-factory-setup" goto launch
set "PDF_FACTORY_SETUP=--full"
if /i "%~1"=="--core-only" set "PDF_FACTORY_SETUP=--core-only"
call "%~dp0Install.cmd" %PDF_FACTORY_SETUP% --unattended
if errorlevel 1 (
  pause
  exit /b 1
)
:launch
start "" ".venv\Scripts\pythonw.exe" -m pdf_factory.gui
