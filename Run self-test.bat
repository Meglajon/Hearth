@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Hearth has not been set up yet. Run "Install Hearth.bat" first.
  pause
  exit /b 1
)
if not exist selftest_output mkdir selftest_output
".venv\Scripts\python.exe" -m hearth --selftest
echo.
echo Report and screenshots are in the selftest_output folder.
pause
