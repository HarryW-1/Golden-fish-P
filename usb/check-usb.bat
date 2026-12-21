@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if exist "runtime\python.exe" (
    "runtime\python.exe" -X utf8 ui_probe.py
) else (
    python -X utf8 ui_probe.py
)
if errorlevel 1 pause
