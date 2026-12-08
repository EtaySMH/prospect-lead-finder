@echo off
setlocal
title Prospect Lead Finder - Install
cd /d "%~dp0.."
set "ROOT=%CD%\"
if not exist "%ROOT%main.py" (
  echo.
  echo  It looks like this is running from INSIDE the ZIP file.
  echo  Close this window, right-click ProspectLeadFinder.zip, choose "Extract All...",
  echo  open the extracted ProspectLeadFinder folder, and double-click START HERE from there.
  echo.
  pause
  exit /b 1
)
echo.
echo  === Prospect Lead Finder setup ===
echo.

set "PY="
where py >nul 2>nul
if not errorlevel 1 (
  py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul
  if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
  where python >nul 2>nul
  if not errorlevel 1 (
    python -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=python"
  )
)
if not defined PY (
  echo  Python 3.10 or newer was not found.
  echo  Trying to install Python 3.12 with winget...
  winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
  if errorlevel 1 (
    echo.
    echo  Could not install Python automatically.
    echo  Please install it from https://www.python.org/downloads/windows/
    echo  and tick "Add python.exe to PATH" during setup, then double-click START HERE again.
    pause
    exit /b 1
  )
  echo.
  echo  Python installed. Please CLOSE this window and run START HERE again.
  pause
  exit /b 1
)

echo  Using %PY%
%PY% -m venv .venv
if errorlevel 1 ( echo  Could not create the app environment. & pause & exit /b 1 )
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 ( echo  Package install failed - check your internet connection. & pause & exit /b 1 )

echo  Creating desktop shortcut...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Prospect Lead Finder.lnk');" ^
 "$s.TargetPath='%ROOT%.venv\Scripts\pythonw.exe'; $s.Arguments='\"%ROOT%main.py\"'; $s.WorkingDirectory='%ROOT%'; $s.Save()"

echo.
echo  Done! Next time, start the app from the "Prospect Lead Finder" icon on your desktop.
echo.
