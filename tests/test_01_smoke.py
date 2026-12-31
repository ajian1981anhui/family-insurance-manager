# -*- coding: utf-8 -*-
"""01 模块冒烟回归：防止 02 改造破坏老功能。python tests/test_01_smoke.py"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8541
BASE = f"http://localhost:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="bx01_"))
PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS" if cond else "FAIL"), name, detail)


def req(path, method="GET", body=None, cookie=None):
    r = urllib.request.Request(BASE + path, method=method)
    r.add_header("Content-Type", "application/json")
    if cookie:
        r.add_header("Cookie", cookie)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(r, data, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}"), resp.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}"), ""
        except Exception:
            return e.code, {}, ""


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
    s, d, ck = req("/api/setup", "POST", {"password": "01冒烟密码"})
    cookie = "bx_sess=" + ck.split("bx_sess=")[1].split(";")[0]
    check("setup", s == 200)

    # 回归：%USERPROFILE% 必须展开（否则数据目录变成项目内假文件夹）
    import os as _os
    from pathlib import Path as _P
    _p = _P(_os.path.expandvars(r"%USERPROFILE%\Documents\x")).expanduser()
    check("%USERPROFILE%展开", _p.is_absolute() and "%" not in str(_p), str(_p))

    # 密码解锁三态
    check("未解锁编辑被拒", req("/api/members", "POST", {"name": "x"})[0] == 403)
    check("错密码被拒", req("/api/unlock", "POST", {"password": "错"})[0] == 403)

    # 成员 + 保单 + 20MB 警告 + 上传
    s, d, _ = req("/api/members", "POST", {"name": "测试_冒烟", "role": "大人"}, cookie)
    mid = d["id"]
    big = base64.b64encode(b"a" * (21 * 1024 * 1024)).decode()
    s, d, _ = req("/api/upload", "POST", {"filename": "big.pdf", "data_base64": big}, cookie)
    check("20MB 警告", s == 200 and d.get("warning", "") != "")
    check("非PDF拒绝", req("/api/upload", "POST", {"filename": "a.txt", "data_base64": "YQ=="}, cookie)[0] == 400)

    # 删成员拦截（先建保单）
    s, d, _ = req("/api/policies", "POST", {"person_id": mid, "product_name": "测试_冒烟单",
                 "start_date": "2026-01-01", "end_date": "2026-12-31"}, cookie)
    pid = d["id"]
    check("有保单禁删成员", req(f"/api/members/{mid}", "DELETE", cookie=cookie)[0] == 400)
    check("删保单", req(f"/api/policies/{pid}", "DELETE", cookie=cookie)[0] == 200)
    check("可删成员", req(f"/api/members/{mid}", "DELETE", cookie=cookie)[0] == 200)

    # 日期口径（F10）
    sys.path.insert(0, str(ROOT / "app"))
    os.environ["BXS_TEST_TODAY"] = "2026-12-31"
    import util
    import importlib
    importlib.reload(util)
    check("到期日当天有效", util.is_expired("2026-12-31") is False)
    os.environ["BXS_TEST_TODAY"] = "2027-01-01"
    importlib.reload(util)
    check("次日过期", util.is_expired("2026-12-31") is True)
    os.environ.pop("BXS_TEST_TODAY")

    # 清空密码
    check("清空密码", req("/api/password/clear", "POST", {}, cookie)[0] == 200)
    s, d, _ = req("/api/state")
    check("清空后未设密码", d["has_password"] is False)

    # 导出
    r = urllib.request.Request(BASE + "/api/export")
    r.add_header("Cookie", cookie)  # 15：整库下载需解锁
    with urllib.request.urlopen(r, timeout=30) as resp:
        check("导出可用", resp.status == 200)

finally:
    proc.terminate()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败项:", FAIL)
    sys.exit(1)
