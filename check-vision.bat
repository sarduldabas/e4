@echo off
rem Proves that the vision model reads pictures (OCR + chart data). Start the agents service first. Reads agents\.env through the service.
cd /d "%~dp0agents"
if not exist ".venv\Scripts\python.exe" (echo Run run.bat or start-all.ps1 -Install first. & pause & exit /b 1)
".venv\Scripts\python.exe" check_vision.py %1
echo.
pause
