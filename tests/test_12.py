# -*- coding: utf-8 -*-
"""12 保单删除与回收站：python tests/test_12.py"""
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
PORT = 8546
BASE = f"http://localhost:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="bx12_"))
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
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else {}), resp.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), ""


env = dict(os.environ, PYTHONUTF8="1", BXS_NO_OPEN="1", BXS_LLM_MOCK="1",
           BXS_PORT=str(PORT), BXS_DATA_DIR=str(TMP))
proc = subprocess.Popen([sys.executable, str(ROOT / "app" / "main.py")], env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try:
        urllib.request.urlopen(BASE + "/health", timeout=1)
        break
    except Exception:
        time.sleep(0.2)

try:
    s, d, ck = req("/api/setup", "POST", {"password": "12测试密码"})
    cookie = "bx_sess=" + ck.split("bx_sess=")[1].split(";")[0]

    def mk(name):
        s, d, _ = req("/api/policies", "POST", {"product_name": name, "insurance_type": "意外",
                      "is_short": 1, "start_date": "2026-01-01", "end_date": "2026-12-31"}, cookie)
        return d["id"]

    def in_list(pid):
        s, d, _ = req("/api/policies")
        return any(x["id"] == pid for x in d["items"])

    # A1 软删 + 恢复
    p1 = mk("测试_软删甲")
    s, d, _ = req(f"/api/policies/{p1}/trash", "POST", {"keep_docs": True}, cookie)
    check("A1 软删出正式列表", s == 200 and not in_list(p1))
    s, d, _ = req("/api/policies/trash")
    check("A1 回收站可见", any(x["id"] == p1 for x in d.get("items", [])), str(d)[:80])
    req(f"/api/policies/{p1}/restore", "POST", {}, cookie)
    check("A1 恢复回列表", in_list(p1))

    # A2 留档：凭证解除关联进未挂接
    p2 = mk("测试_留档乙")
    pdf = TMP / "留档件.pdf"
    pdf.write_bytes(b"%PDF-1.4\n" + b"x" * 200)
    import base64
    s, d, _ = req("/api/upload", "POST", {"filename": "留档件.pdf",
        "data_base64": base64.b64encode(pdf.read_bytes()).decode(), "policy_id": p2}, cookie)
    doc_id = d.get("id")
    s, d, _ = req(f"/api/policies/{p2}/trash", "POST", {"keep_docs": True}, cookie)
    s, d, _ = req("/api/documents/unlinked")
    check("A2 留档凭证进未挂接", any(x["id"] == doc_id for x in d.get("items", [])), str(d)[:80])

    # A3 一起删：彻底删除后文件也删
    p3 = mk("测试_全删丙")
    pdf2 = TMP / "全删件.pdf"
    pdf2.write_bytes(b"%PDF-1.4\n" + b"y" * 200)
    s, d, _ = req("/api/upload", "POST", {"filename": "全删件.pdf",
        "data_base64": base64.b64encode(pdf2.read_bytes()).decode(), "policy_id": p3}, cookie)
    doc3 = d.get("id")
    s, d, _ = req(f"/api/policies/{p3}/trash", "POST", {"keep_docs": False}, cookie)
    s, d, _ = req(f"/api/policies/{p3}", "DELETE", cookie=cookie)  # 彻底删除
    import sqlite3
    conn = sqlite3.connect(str(TMP / "baoxian.db"))
    n = conn.execute("SELECT COUNT(*) FROM policies WHERE id=?", (p3,)).fetchone()[0]
    fpp = conn.execute("SELECT file_path FROM documents WHERE id=?", (doc3,)).fetchone()
    conn.close()
    check("A3 彻底删除连记录", n == 0)
    check("A3 彻底删除连文件", not fpp or not (TMP / fpp[0]).exists(), str(fpp))

    # A4 过期惰性清理
    p4 = mk("测试_过期丁")
    req(f"/api/policies/{p4}/trash", "POST", {"keep_docs": True}, cookie)
    conn = sqlite3.connect(str(TMP / "baoxian.db"))
    conn.execute("UPDATE policies SET deleted_at='2026-11-01 00:00:00' WHERE id=?", (p4,))
    conn.commit()
    conn.close()
    s, d, _ = req("/api/policies/trash")
    check("A4 超30天自动清", not any(x["id"] == p4 for x in d.get("items", [])), str(d)[:80])

    # A5 批量
    pa, pb = mk("测试_批量戊"), mk("测试_批量己")
    s, d, _ = req("/api/policies/trash-batch", "POST", {"ids": [pa, pb], "keep_docs": True}, cookie)
    check("A5 批量软删", s == 200 and not in_list(pa) and not in_list(pb), str(d)[:60])

finally:
    proc.terminate()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败项:", FAIL)
    sys.exit(1)
