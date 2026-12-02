@echo off
setlocal
cd /d "%~dp0"
set "UV_CACHE_DIR=%CD%\.uv-cache"
set "UV_PYTHON_INSTALL_DIR=%CD%\.python"
set "UV_TOOL_DIR=%CD%\.tools\envs"
set "UV_TOOL_BIN_DIR=%CD%\.tools\bin"
set "PDF_FACTORY_UV=%UV_TOOL_BIN_DIR%\uv.exe"
if exist "%PDF_FACTORY_UV%" goto sync
where uv.exe >nul 2>nul
if not errorlevel 1 (
  set "PDF_FACTORY_UV=uv.exe"
  goto sync
)
echo Installing uv into the project...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Setup_Runtime.ps1" -Uv
if errorlevel 1 goto failed
:sync
echo Installing Python 3.12, PDF Factory, and RapidOCR...
"%PDF_FACTORY_UV%" sync --locked
if errorlevel 1 goto failed
if not exist "input\" mkdir "input"
if /i "%~1"=="--core-only" goto finished
echo Installing MinerU 4.1 basic...
"%PDF_FACTORY_UV%" tool install --python ".venv\Scripts\python.exe" "mineru==4.1.7"
if errorlevel 1 goto failed
where xelatex.exe >nul 2>nul
if not errorlevel 1 goto full_finished
if exist "%LOCALAPPDATA%\Programs\MiKTeX\miktex\bin\x64\xelatex.exe" goto full_finished
echo Installing MiKTeX and XeLaTeX for the current user...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Setup_Runtime.ps1"
if errorlevel 1 goto failed
:full_finished
type nul > ".venv\.pdf-factory-setup"
:finished
echo Setup finished. Open Start_GUI.cmd to use PDF Factory.
if /i "%~2"=="--unattended" exit /b 0
pause
exit /b 0
:failed
echo Setup failed. See the error above and rerun Install.cmd.
if /i "%~2"=="--unattended" exit /b 1
pause
exit /b 1
