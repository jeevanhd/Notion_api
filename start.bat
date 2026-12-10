@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" setup.py
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m uvicorn notion_api:app --reload
exit /b %errorlevel%
