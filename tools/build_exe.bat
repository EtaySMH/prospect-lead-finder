@echo off
rem Optional: build a single-folder Windows .exe you can copy to PCs without Python.
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" call tools\install.bat
".venv\Scripts\python.exe" -m pip install pyinstaller
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --windowed --name "ProspectLeadFinder" ^
  --add-data "config;config" --add-data "templates;templates" --add-data "plugins;plugins" main.py
if errorlevel 1 ( echo Build failed. & pause & exit /b 1 )
echo.
echo Built: dist\ProspectLeadFinder\ProspectLeadFinder.exe
echo (Data is stored in dist\ProspectLeadFinder\_internal\data unless LEADFINDER_HOME is set.)
pause
