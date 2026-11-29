@echo off
rem Checks the connection to the model (Foundry / Azure OpenAI) in plain words. Reads agents\.env.
cd /d "%~dp0agents"
if not exist ".venv\Scripts\python.exe" (echo Run run.bat or start-all.ps1 -Install first. & pause & exit /b 1)
".venv\Scripts\python.exe" check_model.py
echo.
pause
