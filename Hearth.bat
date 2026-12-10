@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Hearth has not been set up yet. Run "Install Hearth.bat" first.
  pause
  exit /b 1
)
if /i "%~1"=="debug" goto debug
start "" ".venv\Scripts\pythonw.exe" -m hearth %*
exit /b 0

:debug
echo Starting Hearth with its messages shown here. Leave this window open.
".venv\Scripts\python.exe" -m hearth
echo.
echo Hearth has closed. If it failed, the reason is above, and in
echo %APPDATA%\Hearth\hearth.log
pause
