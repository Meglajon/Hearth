@echo off
setlocal
title Hearth installer
cd /d "%~dp0"
echo.
echo  Hearth - one-time setup
echo  ---------------------------
echo  This creates a private Python environment in this folder (.venv) and
echo  downloads the libraries Hearth needs. Nothing else on the PC is changed.
echo.

rem Unzipped? Running straight from inside the ZIP puts everything in a temporary folder.
echo "%~dp0" | find /i "\AppData\Local\Temp\" >nul && (
  echo  This is running from inside the ZIP file. Right-click the ZIP, choose
  echo  "Extract All...", pick a folder such as C:\Users\%USERNAME%\Hearth,
  echo  then run "Install Hearth.bat" from the extracted folder.
  pause
  exit /b 1
)
echo "%~dp0" | find /i "\OneDrive" >nul && (
  echo  Note: this folder is inside OneDrive. Syncing the thousands of library files
  echo  can make setup fail or slow Hearth down. A folder outside OneDrive, such as
  echo  C:\Users\%USERNAME%\Hearth, works best. Close this window to move it first,
  echo  or press a key to carry on here anyway.
  pause
)

rem Find a real Python 3.10 or newer. Versions 3.13 down to 3.10 are tried first: the
rem window library may not be ready yet for a brand-new Python. The "python" that
rem new Windows PCs have only opens the Microsoft Store, so each one is test-run.
set "PY="
call :find_python
if not defined PY (
  echo  Python was not found. Installing Python 3.12 with winget...
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  call :find_python
)
if not defined PY (
  echo.
  echo  Python could not be found or installed automatically.
  echo  Install Python 3.12 from https://www.python.org/downloads/
  echo  ^(tick "Add python.exe to PATH"^), then run this file again.
  pause
  exit /b 1
)
for /f "usebackq delims=" %%v in (`call %PY% -c "import sys; print(sys.version.split()[0])"`) do set "PYVER=%%v"
echo  Using Python %PYVER%
echo.

rem Moving up from LifeTools (the old name): reuse its environment instead of downloading again.
if not exist ".venv\Scripts\python.exe" if exist "..\LifeTools\.venv\Scripts\python.exe" (
  echo  Moving the environment across from the old LifeTools folder...
  move "..\LifeTools\.venv" ".venv" >nul 2>nul
  if not exist ".venv\Scripts\python.exe" echo  ^(LifeTools is still open, so a fresh environment will be made instead^)
)

if not exist ".venv\Scripts\python.exe" (
  echo  [1/4] Creating the private environment...
  %PY% -m venv .venv
  if errorlevel 1 ( echo  Could not create the environment with Python %PYVER%. & pause & exit /b 1 )
) else (
  echo  [1/4] Environment already exists.
)

echo  [2/4] Downloading libraries ^(about 160 MB the first time, less after^)...
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet --disable-pip-version-check
rem Video playback: Qt's add-on package must match the Qt version already installed.
set "QTVER="
for /f "usebackq delims=" %%v in (`call ".venv\Scripts\python.exe" -c "import importlib.metadata as m; print(m.version('PySide6-Essentials'))" 2^>nul`) do set "QTVER=%%v"
if defined QTVER ".venv\Scripts\python.exe" -m pip install "PySide6-Addons==%QTVER%" --disable-pip-version-check
".venv\Scripts\python.exe" -m pip install -r requirements.txt --disable-pip-version-check
if errorlevel 1 (
  echo.
  echo  The libraries could not be installed. Check the internet connection and run this again.
  echo  If it still fails, Python %PYVER% may be too new for them: install Python 3.12
  echo  ^(winget install -e --id Python.Python.3.12^), delete the .venv folder here, and
  echo  run this file again.
  pause
  exit /b 1
)

echo  [3/4] Running the self-test ^(windows will flash up for a few seconds^)...
if not exist selftest_output mkdir selftest_output
".venv\Scripts\python.exe" -m hearth --selftest > "selftest_output\console.txt" 2>&1
if errorlevel 1 (
  echo        Some checks failed - see selftest_output\selftest_report.txt
) else (
  echo        All checks passed.
)
echo done> "selftest_output\run_done.txt"

echo  [4/4] Creating a Desktop shortcut...
for /f "usebackq delims=" %%d in (`powershell -NoProfile -Command "[Environment]::GetFolderPath('Desktop')"`) do (
  if exist "%%d\LifeTools.lnk" del "%%d\LifeTools.lnk" >nul 2>nul
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Hearth.lnk')); $s.TargetPath=(Join-Path (Get-Location) '.venv\Scripts\pythonw.exe'); $s.Arguments='-m hearth'; $s.WorkingDirectory=(Get-Location).Path; $s.IconLocation=(Join-Path (Get-Location) 'hearth\icon.ico'); $s.Description='Hearth'; $s.Save()" >nul 2>nul

echo.
echo  Setup finished. Start Hearth from the Desktop shortcut, or Hearth.bat in this folder.
echo  If Hearth doesn't open, run "Hearth.bat debug" ^(or "Start Hearth - show errors.bat"^)
echo  to see why.
echo.

if exist "selftest_output\keep_testing.txt" goto runner
start "" ".venv\Scripts\pythonw.exe" -m hearth
timeout /t 6 >nul
exit /b 0

:runner
echo  ----------------------------------------------------------------------
echo  TEST MODE: Claude is checking the program on this PC. Leave this window
echo  open. It only re-runs Hearth's own self-test when asked, and stops as
echo  soon as you close the window. After 20 minutes with nothing asked of it,
echo  it finishes by itself and starts Hearth.
echo  ----------------------------------------------------------------------
set /a IDLE=0
:loop
if %IDLE% GEQ 600 del "selftest_output\keep_testing.txt" >nul 2>nul
if not exist "selftest_output\keep_testing.txt" (
  echo  Testing finished. Starting Hearth...
  start "" ".venv\Scripts\pythonw.exe" -m hearth
  timeout /t 6 >nul
  exit /b 0
)
if exist "selftest_output\run_request.txt" (
  del "selftest_output\run_request.txt" >nul 2>nul
  del "selftest_output\run_done.txt" >nul 2>nul
  set /a IDLE=0
  echo  [%time%] running self-test...
  ".venv\Scripts\python.exe" -m hearth --selftest > "selftest_output\console.txt" 2>&1
  echo done> "selftest_output\run_done.txt"
  echo  [%time%] finished.
)
timeout /t 2 /nobreak >nul
set /a IDLE+=1
goto loop

rem ---------------------------------------------------------------- helpers
:find_python
for %%v in (3.13 3.12 3.11 3.10) do if not defined PY call :try_python py -%%v
if not defined PY call :try_python py -3
if not defined PY call :try_python python
rem just installed by winget: not on this window's PATH yet, so look where it goes
for %%d in (Python313 Python312 Python311 Python310) do (
  if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\%%d\python.exe" call :try_python "%LOCALAPPDATA%\Programs\Python\%%d\python.exe"
)
exit /b 0

:try_python
%* -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=%*"
exit /b 0
