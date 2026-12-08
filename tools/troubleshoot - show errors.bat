@echo off
rem Runs the app with a visible console so any error message stays on screen.
cd /d "%~dp0.."
echo Folder: %CD%
if not exist ".venv\Scripts\python.exe" (
  echo .venv is missing - Install.bat has not finished successfully. Run Install.bat and read its messages.
  pause & exit /b 1
)
".venv\Scripts\python.exe" --version
".venv\Scripts\python.exe" -c "import tkinter, phonenumbers, requests, bs4; print('Packages OK')"
".venv\Scripts\python.exe" "main.py"
echo.
echo Exit code: %errorlevel%   (take a photo of this window if it shows an error)
pause
