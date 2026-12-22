# -*- coding: utf-8 -*-
"""11 凭证命名联动：python tests/test_11.py"""
import io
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
PORT = 8545
BASE = f"http://localhost:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="bx11_"))
PASS, FAIL = [], []
_GLOBAL_COOKIE = ""


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS" if cond else "FAIL"), name, detail)


def make_text_pdf():
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(300, 400)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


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
    s, d, ck = req("/api/setup", "POST", {"password": "11测试密码"})
    cookie = "bx_sess=" + ck.split("bx_sess=")[1].split(";")[0]
    _GLOBAL_COOKIE = cookie

    # 建档：通道①导入（命名规范）→ 确认入库
    src = TMP / "src11.pdf"
    src.write_bytes(make_text_pdf())
    r = subprocess.run([sys.executable, str(ROOT / "app" / "queue_import.py")],
                       input=json.dumps({"pdf": str(src), "product_name": "测试_联动A",
                                         "insured_name": "测试_联动人", "insurance_type": "重疾",
                                         "is_short": 0, "start_date": "2026-01-01",
                                         "end_date": "2026-12-31"}).encode(),
                       capture_output=True, env=dict(env), timeout=30)
    out = json.loads((r.stdout or b"{}").decode())
    pid, doc_id = out.get("pending_id"), out.get("document_id")
    req(f"/api/policies/{pid}/confirm", "POST", {}, cookie)

    # ② 编辑保单字段 → 凭证自动改名 + 路径同步
    req(f"/api/policies/{pid}", "POST", {"product_name": "测试_联动A", "insured_name": "测试_联动人",
        "insurance_type": "重疾", "is_short": 0, "start_date": "2026-01-01",
        "end_date": "2027-12-31", "status": "生效中"}, cookie)
    s, d, _ = req("/api/policies")
    row = [x for x in d["items"] if x["id"] == pid][0]
    fp = row["documents"][0]["file_path"] if row.get("documents") else ""
    exp = "测试_联动A_测试_联动人_20260101-20271231.pdf"
    check("② 编辑后自动改名", fp.endswith(exp) and (TMP / fp).exists(), fp)

    # ③ 断链自愈：用户手动改文件名（DB 路径失效）→ 访问凭证自动找回
    broken = TMP / fp
    user_named = TMP / "pdfs" / "用户自己改的名字.pdf"
    broken.rename(user_named)
    r2 = urllib.request.Request(BASE + "/api/documents/" + str(doc_id))
    r2.add_header("Cookie", cookie or _GLOBAL_COOKIE)
    with urllib.request.urlopen(r2, timeout=30) as resp2:
        blob = resp2.read(8)
        s = resp2.status
    import sqlite3
    conn = sqlite3.connect(str(TMP / "baoxian.db"))
    healed = conn.execute("SELECT file_path FROM documents WHERE id=?", (doc_id,)).fetchone()[0]
    conn.close()
    check("③ 断链自愈可访问", s == 200 and blob.startswith(b"%PDF") and (TMP / healed).exists(), f"{s} {healed}")

    # ① 同步兜底：改字段时连"用户乱名"也归位为规范名
    req(f"/api/policies/{pid}", "POST", {"product_name": "测试_联动A", "insured_name": "测试_联动人",
        "insurance_type": "重疾", "is_short": 0, "start_date": "2026-01-01",
        "end_date": "2028-12-31", "status": "生效中"}, cookie)
    s, d, _ = req("/api/policies")
    row = [x for x in d["items"] if x["id"] == pid][0]
    fp2 = row["documents"][0]["file_path"]
    check("① 编辑把乱名归位规范名", fp2.endswith("测试_联动A_测试_联动人_20260101-20281231.pdf")
          and (TMP / fp2).exists(), fp2)

finally:
    proc.terminate()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败项:", FAIL)
    sys.exit(1)
