# -*- coding: utf-8 -*-
"""10 保单表格排序：python tests/test_10.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8544
BASE = f"http://localhost:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="bx10_"))
PASS, FAIL = [], []
_GLOBAL_COOKIE = ""


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS" if cond else "FAIL"), name, detail)


def req(path, method="GET", body=None, cookie=None):
    r = urllib.request.Request(BASE + path, method=method)
    r.add_header("Content-Type", "application/json")
    ck = cookie or _GLOBAL_COOKIE
    if ck:
        r.add_header("Cookie", ck)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(r, data, timeout=30) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else {}), resp.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), ""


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
    s, d, ck = req("/api/setup", "POST", {"password": "10测试密码"})
    cookie = "bx_sess=" + ck.split("bx_sess=")[1].split(";")[0]
    _GLOBAL_COOKIE = cookie
    ids = []
    for i, name in enumerate(("测试_排序甲", "测试_排序乙", "测试_排序丙")):
        s, d, _ = req("/api/policies", "POST", {"product_name": name, "insurance_type": "意外",
                   "is_short": 1, "start_date": "2026-01-01", "end_date": "2026-12-31"}, cookie)
        ids.append(d["id"])
    s, d, _ = req("/api/policies")
    items = d["items"]
    check("sort_order 字段存在", all("sort_order" in x for x in items), str(items[0].keys()))
    # reorder：把顺序改成 丙、甲、乙
    order = [ids[2], ids[0], ids[1]]
    s, d, _ = req("/api/policies/reorder", "POST", {"order": order}, cookie)
    check("reorder 接口", s == 200 and d.get("ok"), str(d)[:60])
    s, d, _ = req("/api/policies")
    manual = sorted(d["items"], key=lambda x: x["sort_order"])
    check("手动顺序持久化", [x["id"] for x in manual if x["id"] in ids] == order,
          str([x["id"] for x in manual]))
    # 改字段不打乱顺序
    req(f"/api/policies/{ids[0]}", "POST", {"product_name": "测试_排序甲", "insurance_type": "意外",
        "is_short": 1, "start_date": "2026-01-01", "end_date": "2026-12-31", "premium": 9}, cookie)
    s, d, _ = req("/api/policies")
    manual = sorted(d["items"], key=lambda x: x["sort_order"])
    check("编辑不打乱手动顺序", [x["id"] for x in manual if x["id"] in ids] == order)
    for i in ids:
        req(f"/api/policies/{i}", "DELETE", cookie=cookie)

finally:
    proc.terminate()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败项:", FAIL)
    sys.exit(1)
