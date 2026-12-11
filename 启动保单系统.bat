@echo off
chcp 65001 >nul
title 家庭保单管理系统
cd /d "%~dp0"
set PYTHONUTF8=1
if exist "数据目录.txt" (
  set /p BXS_DATA_DIR=<数据目录.txt
)
echo 正在启动保单系统... 启动后浏览器会自动打开。
echo 如需在手机使用：手机连同一 WiFi，浏览器输入下面显示的“手机访问”地址。
python app\main.py
pause
