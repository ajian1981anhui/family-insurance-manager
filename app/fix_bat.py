# -*- coding: utf-8 -*-
"""一次性修复脚本：把两个启动 bat 重写为 GBK 编码（Windows cmd 中文版默认编码）。"""
proj = r"C:\WorkBuddy_ZJ\spaces\家庭保单管理\启动保单系统.bat"
desk = r"C:\Users\36615\Desktop\启动保单系统.bat"

proj_lines = [
    "@echo off",
    "title 家庭保单管理系统",
    'cd /d "%~dp0"',
    "echo ========================================",
    "echo   家庭保单系统正在启动...",
    "echo   稍候浏览器会自动打开，不用做任何事。",
    "echo   关闭本窗口 = 关闭系统。",
    "echo ========================================",
    "python app\\main.py",
    "echo.",
    "echo 系统已退出。如果上面有报错，请截图发给助手。",
    "pause",
]
desk_lines = [
    "@echo off",
    'call "C:\\WorkBuddy_ZJ\\spaces\\家庭保单管理\\启动保单系统.bat"',
]

with open(proj, "w", encoding="gbk", newline="\r\n") as f:
    f.write("\n".join(proj_lines) + "\n")
with open(desk, "w", encoding="gbk", newline="\r\n") as f:
    f.write("\n".join(desk_lines) + "\n")
print("OK: 两个 bat 已按 GBK 重写")
