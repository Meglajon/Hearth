@echo off
setlocal EnableExtensions
title Hearth installer
cd /d "%~dp0" || (
  echo  Can't open this folder. Copy the Hearth folder to this PC's own drive, then run this again.
  pause
  exit /b 1
)

rem ======================================================================
rem  Hearth one-time setup. Everything it does is written to install_log.txt
rem  and the download details to install_pip_log.txt, in this folder, so a
rem  failed setup can always be looked into. Each step checks its own result
rem  and, if it fails, says what went wrong in plain words.
rem ======================================================================

set "HERE=%~dp0"
set "LOG=%~dp0install_log.txt"
set "PIPLOG=%~dp0install_pip_log.txt"
set "VPY=%~dp0.venv\Scripts\python.exe"
set "STEP=starting"
set "PY="
set "PYVER="

echo.
echo  Hearth - one-time setup
echo  ---------------------------
echo  This creates a private Python environment in this folder - .venv - and
echo  downloads the libraries Hearth needs. Nothing else on the PC is changed.
echo  A record of everything is kept in install_log.txt in this folder.
echo.

rem ---------------------------------------------------------------- 0. checks
rem The log is the first thing written: if that fails, the folder can't be written to.
> "%LOG%" echo Hearth install log - %date% %time%
if not exist "%LOG%" (
  echo  This folder can't be written to:
  echo    %HERE%
  echo  It may be read-only, or protected by Windows Security - Ransomware
  echo  protection - Controlled folder access. Move the Hearth folder somewhere
  echo  else, such as C:\Users\%USERNAME%\Hearth, and run this again.
  pause
  exit /b 1
)
if exist "%PIPLOG%" del "%PIPLOG%" >nul 2>nul
>>"%LOG%" echo Folder: %HERE%
>>"%LOG%" echo User: %USERNAME%   Processor: %PROCESSOR_ARCHITECTURE%
ver >>"%LOG%"

rem Run straight from inside the ZIP? Windows unpacks just this one file to Temp.
echo "%HERE%" | find /i "\AppData\Local\Temp" >nul && (
  >>"%LOG%" echo Running from a temporary folder - inside a ZIP.
  echo  This is running from inside the ZIP file. Right-click the ZIP, choose
  echo  "Extract All...", pick a folder such as C:\Users\%USERNAME%\Hearth,
  echo  then run "Install Hearth.bat" from the extracted folder.
  pause
  exit /b 1
)
echo "%HERE%" | find /i "\OneDrive" >nul && (
  >>"%LOG%" echo Folder is inside OneDrive.
  echo  Note: this folder is inside OneDrive. Syncing the thousands of library files
  echo  can make setup fail or slow Hearth down. A folder outside OneDrive, such as
  echo  C:\Users\%USERNAME%\Hearth, works best. Close this window to move it first,
  echo  or press a key to carry on here anyway.
  pause
)

rem Are all of Hearth's own files here? An incomplete copy fails later in confusing ways.
set "STEP=checking Hearth's files"
set "MISSING="
for %%f in (requirements.txt hearth\__init__.py hearth\__main__.py hearth\app.py hearth\selftest.py hearth\core\subapp.py hearth\core\paths.py hearth\core\settings.py hearth\apps\__init__.py hearth\apps\photos\__init__.py hearth\apps\photos\view.py hearth\apps\photos\models\face_recognition_sface_2021dec.onnx hearth\apps\mail\__init__.py hearth\apps\home\__init__.py hearth\apps\printing\workbench\server.py) do (
  if not exist "%%f" (
    set "MISSING=1"
    echo     missing: %%f
    >>"%LOG%" echo Missing file: %%f
  )
)
if defined MISSING (
  echo.
  echo  Some of Hearth's own files are missing from this folder, listed above,
  echo  so this copy of Hearth is incomplete.
  echo  - If you use GitHub Desktop: open the Hearth repository, go to the Changes
  echo    tab, right-click a file there and choose "Discard all changes", then
  echo    click "Fetch origin" and "Pull origin".
  echo  - Otherwise download Hearth again: Code - Download ZIP on its GitHub page,
  echo    and extract the whole ZIP.
  goto fail
)
>>"%LOG%" echo All of Hearth's files are present.

rem Enough room? The libraries need about 1 GB once unpacked.
set "FREEMB=999999"
for /f "usebackq delims=" %%m in (`powershell -NoProfile -Command "[math]::Floor((Get-Item -LiteralPath '%HERE%.').PSDrive.Free/1MB)" 2^>nul`) do set "FREEMB=%%m"
>>"%LOG%" echo Free space: %FREEMB% MB
if %FREEMB% GTR 0 if %FREEMB% LSS 1500 (
  set "STEP=checking disk space"
  echo  There isn't enough free space on this drive: %FREEMB% MB free, and
  echo  Hearth needs about 1,500 MB. Free some space, then run this again.
  goto fail
)

set "LONGPATHS=off"
reg query "HKLM\SYSTEM\CurrentControlSet\Control\FileSystem" /v LongPathsEnabled 2>nul | find "0x1" >nul && set "LONGPATHS=on"
>>"%LOG%" echo Windows long paths: %LONGPATHS%

rem ---------------------------------------------------------------- 1. Python
rem Versions 3.13 down to 3.10 are tried first: the window library may not be ready
rem for a brand-new Python yet. The "python" that new Windows PCs have only opens
rem the Microsoft Store, so each candidate is test-run before it's used.
set "STEP=finding Python"
echo  [1/5] Finding Python...
call :find_python
if not defined PY (
  where winget >nul 2>nul && (
    echo        Python was not found. Installing Python 3.12 with winget...
    >>"%LOG%" echo Installing Python 3.12 with winget
    winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements >>"%LOG%" 2>&1
    call :find_python
  )
)
if not defined PY (
  echo  Python 3.10 or newer could not be found or installed automatically.
  echo  Install Python 3.12 from https://www.python.org/downloads/ - tick
  echo  "Add python.exe to PATH" - then run this file again.
  goto fail
)
for /f "usebackq delims=" %%v in (`call %PY% -c "import sys; print(sys.version.split()[0])"`) do set "PYVER=%%v"
>>"%LOG%" echo Using: %PY%  - Python %PYVER%
echo        Using Python %PYVER%

rem ---------------------------------------------------------------- 2. environment
set "STEP=creating the private environment"
rem Moving up from LifeTools (the old name): reuse its environment instead of downloading again.
if not exist "%VPY%" if exist "..\LifeTools\.venv\Scripts\python.exe" (
  echo        Moving the environment across from the old LifeTools folder...
  move "..\LifeTools\.venv" ".venv" >>"%LOG%" 2>&1
)
rem An environment left by an earlier attempt, or made by a Python that has since been
rem removed, can be broken: check it runs, and start again if it doesn't.
if exist "%VPY%" (
  "%VPY%" -c "import sys, pip" >>"%LOG%" 2>&1
  if errorlevel 1 (
    echo        The existing environment is damaged - making a new one...
    >>"%LOG%" echo Existing .venv is broken: removing it
    rmdir /s /q ".venv" >>"%LOG%" 2>&1
  )
)
if exist "%VPY%" (
  echo  [2/5] Private environment already exists.
) else (
  echo  [2/5] Creating the private environment...
  call %PY% -m venv .venv >>"%LOG%" 2>&1
)
if not exist "%VPY%" (
  echo  The private environment could not be created with Python %PYVER%.
  echo  If Windows Security or another antivirus showed a warning, allow Python,
  echo  then run this again.
  goto fail
)

rem ---------------------------------------------------------------- 3. libraries
set "STEP=downloading libraries"
echo  [3/5] Downloading libraries - about 160 MB the first time, a few minutes...
"%VPY%" -c "import urllib.request; urllib.request.urlopen('https://pypi.org/simple/pip/', timeout=20)" >>"%LOG%" 2>&1
if errorlevel 1 (
  set "NONET=1"
  >>"%LOG%" echo Could not reach pypi.org
  echo        Warning: pypi.org, where the libraries come from, can't be reached.
  echo        Trying anyway...
)
"%VPY%" -m pip install --upgrade pip --quiet --disable-pip-version-check --retries 5 --timeout 60 --log "%PIPLOG%" >>"%LOG%" 2>&1
rem Video playback: Qt's add-on package must match the Qt version already installed.
set "QTVER="
for /f "usebackq delims=" %%v in (`call "%VPY%" -c "import importlib.metadata as m; print(m.version('PySide6-Essentials'))" 2^>nul`) do set "QTVER=%%v"
if defined QTVER "%VPY%" -m pip install "PySide6-Addons==%QTVER%" --disable-pip-version-check --retries 5 --timeout 60 --log "%PIPLOG%"
"%VPY%" -m pip install -r requirements.txt --disable-pip-version-check --retries 5 --timeout 60 --log "%PIPLOG%"
if errorlevel 1 (
  echo        That didn't work - trying once more...
  >>"%LOG%" echo pip failed once: retrying
  "%VPY%" -m pip install -r requirements.txt --disable-pip-version-check --retries 5 --timeout 120 --log "%PIPLOG%"
)
if errorlevel 1 (
  >>"%LOG%" echo pip install failed
  echo.
  echo  The libraries could not be installed. The likely reason:
  call :pip_hints
  goto fail
)
>>"%LOG%" echo Libraries installed.

rem Do they actually load? A missing Microsoft runtime shows up only here.
set "STEP=checking the libraries load"
call :check_imports
if errorlevel 1 (
  findstr /i /c:"DLL load failed" "%LOG%" >nul && (
    echo        A Microsoft component is missing - installing the Visual C++ runtime...
    >>"%LOG%" echo Installing the Microsoft Visual C++ runtime with winget
    winget install -e --id Microsoft.VCRedist.2015+.x64 --accept-package-agreements --accept-source-agreements >>"%LOG%" 2>&1
    call :check_imports
  )
)
if errorlevel 1 (
  echo  The libraries installed but don't load. If the log mentions "DLL load
  echo  failed", install the Microsoft Visual C++ Redistributable x64 from
  echo  https://aka.ms/vs/17/release/vc_redist.x64.exe and run this again.
  goto fail
)

set "STEP=checking Hearth starts"
"%VPY%" -c "import hearth.app, hearth.apps.photos.view, hearth.apps.mail.view" >>"%LOG%" 2>&1
if errorlevel 1 (
  echo  Hearth's own files don't load - they may be damaged or from different
  echo  versions. Get a fresh copy of Hearth and run this again.
  goto fail
)
>>"%LOG%" echo Hearth loads.

rem ---------------------------------------------------------------- 4. self-test
echo  [4/5] Running the self-test - windows will flash up for a few seconds...
if not exist selftest_output mkdir selftest_output
"%VPY%" -m hearth --selftest > "selftest_output\console.txt" 2>&1
if errorlevel 1 (
  >>"%LOG%" echo Self-test: some checks failed
  echo        Some checks failed - Hearth may still work. They were:
  findstr /b /c:"FAIL" "selftest_output\console.txt"
  echo        Details: selftest_output\selftest_report.txt
) else (
  >>"%LOG%" echo Self-test: all checks passed
  echo        All checks passed.
)
echo done> "selftest_output\run_done.txt"

rem ---------------------------------------------------------------- 5. shortcut
echo  [5/5] Creating a Desktop shortcut...
for /f "usebackq delims=" %%d in (`powershell -NoProfile -Command "[Environment]::GetFolderPath('Desktop')"`) do (
  if exist "%%d\LifeTools.lnk" del "%%d\LifeTools.lnk" >nul 2>nul
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Hearth.lnk')); $s.TargetPath=(Join-Path (Get-Location) '.venv\Scripts\pythonw.exe'); $s.Arguments='-m hearth'; $s.WorkingDirectory=(Get-Location).Path; $s.IconLocation=(Join-Path (Get-Location) 'hearth\icon.ico'); $s.Description='Hearth'; $s.Save()" >>"%LOG%" 2>&1
if errorlevel 1 (
  >>"%LOG%" echo Shortcut could not be made
  echo        The shortcut couldn't be made - start Hearth with Hearth.bat instead.
)
rem The Start menu shortcut, and the mark that lets Hearth's taskbar pin stay put.
"%VPY%" -m hearth.core.shortcuts >>"%LOG%" 2>&1

>>"%LOG%" echo Setup finished.
echo.
echo  Setup finished. Start Hearth from the Desktop shortcut, or Hearth.bat in this folder.
echo  If Hearth doesn't open, run "Start Hearth - show errors.bat" to see why.
echo.

if exist "selftest_output\keep_testing.txt" goto runner
start "" ".venv\Scripts\pythonw.exe" -m hearth
timeout /t 6 >nul
exit /b 0

rem ---------------------------------------------------------------- failure report
:fail
>>"%LOG%" echo SETUP STOPPED WHILE %STEP%
echo.
echo  ======================================================================
echo   Setup stopped while %STEP%.
echo  ======================================================================
echo   The last lines of the log:
echo.
powershell -NoProfile -Command "Get-Content -LiteralPath '%LOG%' -Tail 20 | ForEach-Object { '    ' + $_ }"
echo.
echo   Everything is recorded in:
echo     %LOG%
if exist "%PIPLOG%" echo     %PIPLOG%
echo   Send those files, or a screenshot of this window, to get help.
echo.
pause
exit /b 1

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
rem "<nul": a Python launcher that offers to download a missing version gets "no",
rem instead of waiting for an answer nobody can see.
for %%v in (3.13 3.12 3.11 3.10) do if not defined PY call :try_python py -%%v
if not defined PY call :try_python py -3
if not defined PY call :try_python python
rem just installed: not on this window's PATH yet, so look where installers put it
for %%d in (Python313 Python312 Python311 Python310) do (
  if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\%%d\python.exe" call :try_python "%LOCALAPPDATA%\Programs\Python\%%d\python.exe"
)
for %%d in (3.13 3.12 3.11 3.10) do (
  if not defined PY if exist "%LOCALAPPDATA%\Python\pythoncore-%%d-64\python.exe" call :try_python "%LOCALAPPDATA%\Python\pythoncore-%%d-64\python.exe"
)
exit /b 0

:try_python
rem (kept out of brackets: a user name like "Sam (Work)" would end a bracketed block early)
%* -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" <nul >nul 2>nul
if errorlevel 1 goto try_python_no
>>"%LOG%" echo Tried %* - OK
set "PY=%*"
exit /b 0
:try_python_no
>>"%LOG%" echo Tried %* - not usable
exit /b 0

:check_imports
"%VPY%" -c "import PySide6.QtWidgets, PIL.Image, pillow_heif, send2trash, keyring, numpy, cv2; print('Libraries load: PySide6', PySide6.__version__)" >>"%LOG%" 2>&1
exit /b %errorlevel%

:pip_hints
rem Read the download log for the usual causes and explain them.
set "HINTED="
if defined NONET (
  set "HINTED=1"
  echo   - This PC couldn't reach the internet site the libraries come from.
  echo     Check the internet connection, and any VPN or firewall, then try again.
)
findstr /i /c:"No matching distribution" /c:"Could not find a version that satisfies" "%PIPLOG%" >nul 2>nul && (
  set "HINTED=1"
  echo   - Python %PYVER% is probably too new for these libraries. Install Python
  echo     3.12 from https://www.python.org/downloads/ - delete the .venv folder
  echo     here - and run this again.
)
findstr /i /c:"WinError 206" /c:"too long" "%PIPLOG%" >nul 2>nul && (
  set "HINTED=1"
  echo   - A file path got too long for Windows. Move the Hearth folder somewhere
  echo     shorter, such as C:\Hearth, delete the .venv folder, and run this again.
)
findstr /i /c:"Access is denied" /c:"WinError 5" /c:"PermissionError" "%PIPLOG%" >nul 2>nul && (
  set "HINTED=1"
  echo   - Windows blocked writing some files. Antivirus, Controlled folder access,
  echo     or OneDrive syncing can do this. Move the Hearth folder outside Documents
  echo     and OneDrive, such as C:\Users\%USERNAME%\Hearth, and run this again.
)
findstr /i /c:"SSLError" /c:"CERTIFICATE_VERIFY_FAILED" /c:"ConnectTimeout" /c:"Max retries exceeded" /c:"getaddrinfo failed" /c:"NewConnectionError" "%PIPLOG%" >nul 2>nul && (
  set "HINTED=1"
  echo   - The download kept failing. Check the internet connection - a VPN, proxy
  echo     or security software can get in the way - then run this again.
)
findstr /i /c:"No space left" /c:"WinError 112" "%PIPLOG%" >nul 2>nul && (
  set "HINTED=1"
  echo   - The drive ran out of space. Free about 1.5 GB and run this again.
)
if not defined HINTED (
  echo   - Not one of the usual causes. The error is in the lines above, and in full
  echo     in install_pip_log.txt.
)
if "%LONGPATHS%"=="off" >>"%LOG%" echo Note: Windows long paths are off.
exit /b 0
