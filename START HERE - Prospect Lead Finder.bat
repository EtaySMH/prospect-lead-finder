@echo off
rem One click: installs the first time (about 2 minutes), then opens the app.
cd /d "%~dp0"
if not exist "%~dp0main.py" (
  echo.
  echo  You're running this from INSIDE the ZIP file.
  echo  Right-click the ZIP, choose "Extract All...", open the extracted folder,
  echo  and double-click "START HERE - Prospect Lead Finder" again.
  echo.
  pause & exit /b 1
)
if not exist ".venv\Scripts\pythonw.exe" (
  call tools\install.bat
  if errorlevel 1 exit /b 1
)
if exist startup_error.txt del startup_error.txt
start "" ".venv\Scripts\pythonw.exe" "%~dp0main.py"
