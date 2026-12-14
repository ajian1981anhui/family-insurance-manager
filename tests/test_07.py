# -*- coding: utf-8 -*-
"""07 界面框架改版：结构断言。python tests/test_07.py"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8542
BASE = f"http://localhost:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="bx07_"))
PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS" if cond else "FAIL"), name, detail)


env = dict(os.environ, PYTHONUTF8="1", BXS_NO_OPEN="1", BXS_PORT=str(PORT), BXS_DATA_DIR=str(TMP))
proc = subprocess.Popen([sys.executable, str(ROOT / "app" / "main.py")], env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try:
        urllib.request.urlopen(BASE + "/health", timeout=1)
        break
    except Exception:
        time.sleep(0.2)

try:
    html = urllib.request.urlopen(BASE + "/", timeout=10).read().decode("utf-8")

    # F1/F2 壳：侧栏 + 6 视图 + 手机底栏
    check("F1 侧栏存在", 'id="sidebar"' in html)
    check("F1 手机底部标签栏", 'id="bottomTabs"' in html)
    for v in ("view-home", "view-pending", "view-members", "view-overview", "view-expiry", "view-settings"):
        check(f"F2 视图 {v}", f'id="{v}"' in html)
    check("F2 待确认角标", 'id="pendingBadge"' in html)

    # F3 主页：统计条 + 筛选 + 表格容器
    check("F3 统计条", 'id="statsBar"' in html)
    check("F3 按人筛选", 'id="personChips"' in html)
    check("F3 保单表格", 'id="policyTable"' in html)

    # F4 成员名单不在主页（A1 核心）
    home = html.split('id="view-home"')[1].split('id="view-pending"')[0] if 'id="view-home"' in html else ""
    check("A1 主页无成员名单", "memberList" not in home, home[:60])
    check("F4 成员独立页", 'id="memberList"' in html and 'id="view-members"' in html)

    # F5 设置收纳
    settings = html.split('id="view-settings"')[1] if 'id="view-settings"' in html else ""
    for btn in ("addPolicyBtn", "pdfInput", "aiCfgBtn", "exportBtn", "changePwBtn", "clearPwBtn"):
        check(f"F5 设置含 {btn}", btn in settings)

    # F7 占位
    check("F7 03/04 占位提示", "启用中" in html)

finally:
    proc.terminate()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败项:", FAIL)
    sys.exit(1)
