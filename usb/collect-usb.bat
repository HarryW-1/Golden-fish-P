@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
echo GF - 金鱼塘列表采集。请打开筛选后的列表顶部并保持亮屏。
echo A 短滑加速 / Y 常规快速 / R 续采 / N 系统兼容 / Q 退出
echo A、Y、R 临时放置只读程序，退出清理。续采须停在上次末屏。
echo 默认遇到同参数车会回查详情编号，不点联系或交易。L 只滑列表，不进详情。
echo 本地保存，按 Ctrl+C 停止。采集时请勿切换页面。
choice /c AYRNLQ /m "请选择模式"
if errorlevel 6 exit /b 0
set "option=%errorlevel%"
if "%option%"=="0" exit /b 0
set "mode="
if "%option%"=="1" set "mode=--adaptive"
if "%option%"=="3" set "mode=--resume"
if "%option%"=="4" set "mode=--native"
if "%option%"=="5" set "mode=--adaptive --list-only"
"runtime\python.exe" -X utf8 -u collect.py %mode%
pause
