@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
echo GF AI 实测将使用已配置的模型，每个模型最多发起两次计费请求。
echo 发送测试需求和最多三条车源摘要，不上传完整车源库。
choice /c YN /m "现在测试吗？"
if errorlevel 2 exit /b
if not "%errorlevel%"=="1" exit /b
if exist "runtime\python.exe" (
    "runtime\python.exe" -X utf8 -u check_ai.py --live
) else (
    python -X utf8 -u check_ai.py --live
)
pause
