# -*- coding: utf-8 -*-
"""07/08 界面壳：结构断言。python tests/test_07.py
（08 录入中心改版后断言随 spec 更新：view-add 取代 view-pending）"""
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

    check("F1 侧栏存在", 'id="sidebar"' in html)
    check("F1 手机底部标签栏", 'id="bottomTabs"' in html)
    for v in ("view-home", "view-add", "view-members", "view-overview", "view-expiry", "view-settings"):
        check(f"F2 视图 {v}", f'id="{v}"' in html)
    check("F2 侧栏「添加保单」", 'data-view="add"' in html)
    check("F2 待确认角标(挂在添加项)", 'id="pendingBadge"' in html)

    add = html.split('id="view-add"')[1].split('id="view-members"')[0] if 'id="view-add"' in html else ""
    for el in ("addPolicyBtn", "pdfInput", "pendingList", "unlinkedList"):
        check(f"F1 录入中心含 {el}", el in add)

    home = html.split('id="view-home"')[1].split('id="view-add"')[0] if 'id="view-home"' in html else ""
    check("F3 主页快捷添加按钮", "quickAddBtn" in home)
    check("A1 主页无成员名单", "memberList" not in home)
    check("F3 统计条", 'id="statsBar"' in html)
    check("F3 保单表格", 'id="policyTable"' in html)

    settings = html.split('id="view-settings"')[1] if 'id="view-settings"' in html else ""
    check("F5 设置无录入按钮", "addPolicyBtn" not in settings and "pdfInput" not in settings)
    for btn in ("aiCfgBtn", "backupBtn", "exportBtn", "changePwBtn", "clearPwBtn"):
        check(f"F5 设置含 {btn}", btn in settings)
    check("09 当前使用摘要行", 'id="aiCurrent"' in settings)

    check("F7 03/04 已做实", "ovMatrix" in html and "expSoon7" in html and "敬请期待" not in html)

    # 防回归：大文件编码不得用整包展开（2026-12-14 爆栈事故）
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    check("JS 无爆栈编码", "String.fromCharCode(..." not in js)
    check("JS 分块编码在岗", "bufToB64" in js)

finally:
    proc.terminate()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败项:", FAIL)
    sys.exit(1)
