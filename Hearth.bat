@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Hearth has not been set up yet. Run "Install Hearth.bat" first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m hearth %*
