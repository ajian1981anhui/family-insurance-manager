@echo off
title 家庭保单管理系统
cd /d "%~dp0"
echo ========================================
echo   家庭保单系统正在启动...
echo   稍候浏览器会自动打开，不用做任何事。
echo   关闭本窗口 = 关闭系统。
echo ========================================
REM pin interpreter (2026-12-15: deps must live in this python)
"C://Users//36615//AppData//Local//Programs//Python//Python313//python.exe" app\main.py
echo.
echo 系统已退出。如果上面有报错，请截图发给助手。
pause
