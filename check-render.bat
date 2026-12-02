@echo off
rem Can this computer draw slides as pictures (LibreOffice)? Needed for the vision check and the exact view.
cd /d "%~dp0backend"
if not exist ".venv\Scripts\python.exe" (echo Run run.bat or start-all.ps1 -Install first. & pause & exit /b 1)
".venv\Scripts\python.exe" check_render.py
echo.
pause
