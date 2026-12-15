@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    where py >nul 2>&1
    if errorlevel 1 (
        python -m venv .venv
    ) else (
        py -3 -m venv .venv
    )
    if errorlevel 1 goto failure
)
if not exist ".venv\fish-ready" (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failure
    echo ready > ".venv\fish-ready"
)
".venv\Scripts\python.exe" golden_fish.py
pause
exit /b
:failure
echo Setup failed. Please check Python 3.12 and the Internet connection.
pause
exit /b 1
