@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if not exist "runtime\python.exe" (
    echo Extract the Windows USB portable package first, then run update.bat inside it.
    pause
    exit /b 1
)
(
    "runtime\python.exe" -X utf8 "update.py"
    if errorlevel 1 (
        pause
        exit /b 1
    )
    pause
    exit /b 0
)
