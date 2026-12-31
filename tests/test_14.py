# -*- coding: utf-8 -*-
"""14 完整包备份与换机导入：python tests/test_14.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8547
BASE = f"http://localhost:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="bx14_"))
PASS, FAIL = [], []
_GLOBAL_COOKIE = ""


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS" if cond else "FAIL"), name, detail)


def req(path, method="GET", body=None, cookie=None):
    r = urllib.request.Request(BASE + path, method=method)
    r.add_header("Content-Type", "application/json")
    ck = _GLOBAL_COOKIE if cookie is None else cookie
    if ck:
        r.add_header("Cookie", ck)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(r, data, timeout=60) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else {}), resp.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), ""


def req_raw(path, data: bytes, cookie=None):
    """原始字节上传（换机导入 zip）。"""
    r = urllib.request.Request(BASE + path, data=data, method="POST")
    r.add_header("Content-Type", "application/octet-stream")
    ck = _GLOBAL_COOKIE if cookie is None else cookie
    if ck:
        r.add_header("Cookie", ck)
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def get_bytes(path, cookie=None):
    r = urllib.request.Request(BASE + path)
    ck = _GLOBAL_COOKIE if cookie is None else cookie
    if ck:
        r.add_header("Cookie", ck)
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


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
    # ===== 0. 建库+造数据 =====
    s, d, ck = req("/api/setup", "POST", {"password": "14测试密码"})
    _GLOBAL_COOKIE = "bx_sess=" + ck.split("bx_sess=")[1].split(";")[0]
    check("setup", s == 200, str(d)[:40])

    s, d, _ = req("/api/policies", "POST", {
        "product_name": "换机测试保单A", "insured_name": "张三",
        "insurance_type": "意外", "start_date": "2026-01-01", "end_date": "2026-12-31",
        "premium": 100, "sum_insured": 100000}, _GLOBAL_COOKIE)
    check("造保单A", s == 200 and d.get("ok"), str(d)[:60])
    s, d, _ = req("/api/policies", "POST", {
        "product_name": "换机测试保单B", "insured_name": "李四",
        "insurance_type": "医疗", "start_date": "2026-02-01", "end_date": "2027-01-31",
        "premium": 200}, _GLOBAL_COOKIE)
    check("造保单B", s == 200 and d.get("ok"), str(d)[:60])

    (TMP / "pdfs").mkdir(exist_ok=True)
    (TMP / "pdfs" / "换机凭证A.pdf").write_bytes(b"%PDF-1.4 fake-a")
    (TMP / "pdfs" / "换机凭证B.pdf").write_bytes(b"%PDF-1.4 fake-b")

    # ===== 1. 表格备份（旧功能，不许回归）=====
    s, d, _ = req("/api/export/backup", "POST", {}, _GLOBAL_COOKIE)
    check("表格备份仍在", s == 200 and d.get("ok") and "完整包" not in d.get("filename", ""), d.get("filename", ""))
    light_path = Path(d["path"])
    check("表格包内容=旧格式", zipfile.ZipFile(light_path).namelist() ==
          ["baoxian.db", "csv/成员表.csv", "csv/保单表.csv"], str(zipfile.ZipFile(light_path).namelist()))

    # ===== 2. 完整包备份（新功能）=====
    s, d, _ = req("/api/export/full", "POST", {"with_config": False}, _GLOBAL_COOKIE)
    check("完整包备份到数据目录", s == 200 and d.get("ok") and d.get("size", 0) > 0, str(d)[:80])
    full_path = Path(d["path"])
    names = zipfile.ZipFile(full_path).namelist()
    check("完整包含db+csv+pdfs", "baoxian.db" in names and "csv/保单表.csv" in names
          and any(n.startswith("pdfs/") for n in names), str(len(names)) + " 条目")
    check("完整包含manifest", "manifest.json" in names)
    check("默认不含config", "config.json" not in names)

    s, d, _ = req("/api/export/full", "POST", {"with_config": True}, _GLOBAL_COOKIE)
    names2 = zipfile.ZipFile(Path(d["path"])).namelist()
    check("勾选后含config", "config.json" in names2)

    # 下载通道
    st, raw = get_bytes("/api/export/full/download")
    check("下载完整包", st == 200 and raw[:2] == b"PK", str(len(raw)) + " bytes")

    # ===== 3. 预检 =====
    st, d = req_raw("/api/import/preview", full_path.read_bytes())
    check("预检完整包", st == 200 and d.get("ok") and d.get("type") == "full", str(d)[:100])
    c = d.get("counts") or {}
    check("预检计数正确", c.get("policies") == 2 and c.get("pdfs") == 2, str(c))
    check("预检识别无config", d.get("has_config") is False)

    st, d = req_raw("/api/import/preview", light_path.read_bytes())
    check("预检表格包", st == 200 and d.get("ok") and d.get("type") == "light", str(d)[:100])
    check("表格包计数pdfs=0", (d.get("counts") or {}).get("pdfs") == 0)

    # ===== 4. 恢复（完整包→覆盖）=====
    st, d = req_raw("/api/import/preview", full_path.read_bytes())  # 重新暂存
    s, d, _ = req("/api/import/restore", "POST", {"with_config": False}, _GLOBAL_COOKIE)
    check("恢复成功", s == 200 and d.get("ok"), str(d)[:120])
    check("恢复计数", d.get("restored_policies") == 2 and d.get("restored_pdfs") == 2, str(d)[:120])
    check("覆盖前自动备份", (TMP / "backups").exists() and
          any(TMP.glob("backups/保单完整包_恢复前自动备份_*.zip")), str(d.get("auto_backup")))
    check("config未恢复", d.get("config_restored") is False)
    check("凭证落盘", (TMP / "pdfs" / "换机凭证A.pdf").read_bytes().startswith(b"%PDF"))
    s, d2, _ = req("/api/policies", cookie=_GLOBAL_COOKIE)
    check("恢复后保单在", s == 200 and len(d2.get("items", [])) == 2, str(len(d2.get("items", []))))

    # ===== 5. 坏包 / zip slip =====
    st, d = req_raw("/api/import/preview", b"not-a-zip")
    check("坏包拒绝", d.get("ok") is False, str(d)[:80])
    evil = TMP / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../evil.txt", "x")
        z.writestr("baoxian.db", (TMP / "baoxian.db").read_bytes())
    st, d = req_raw("/api/import/preview", evil.read_bytes())
    check("zip slip 拒绝", d.get("ok") is False and "非法路径" in d.get("error", ""), str(d)[:80])
    s, d, _ = req("/api/import/restore", "POST", {}, _GLOBAL_COOKIE)
    check("坏包后无暂存可恢复", s == 400 or d.get("ok") is False, str(d)[:80])

    # ===== 6. 带 config 恢复 → 会话吊销 =====
    s, d, _ = req("/api/export/full", "POST", {"with_config": True}, _GLOBAL_COOKIE)
    full_cfg = Path(d["path"])
    st, d = req_raw("/api/import/preview", full_cfg.read_bytes())
    check("含config预检", d.get("has_config") is True, str(d)[:80])
    s, d, _ = req("/api/import/restore", "POST", {"with_config": True}, _GLOBAL_COOKIE)
    check("含config恢复成功", s == 200 and d.get("config_restored") is True, str(d)[:120])
    s, d, _ = req("/api/policies", cookie=_GLOBAL_COOKIE)
    check("恢复config后会话吊销", s == 403, str(s))
    s, d, ck2 = req("/api/unlock", "POST", {"password": "14测试密码"})
    check("旧密码可重新解锁", s == 200 and d.get("ok"), str(d)[:60])
    _GLOBAL_COOKIE = "bx_sess=" + ck2.split("bx_sess=")[1].split(";")[0]

    # ===== 7. 权限：未解锁一律 403 =====
    s, d, _ = req("/api/export/full", "POST", {}, cookie="")
    check("未解锁完整包403", s == 403, str(s))
    st, d = req_raw("/api/import/preview", full_path.read_bytes(), cookie="")
    check("未解锁预检403", st == 403, str(st))
    s, d, _ = req("/api/import/restore", "POST", {}, cookie="")
    check("未解锁恢复403", s == 403, str(s))

    # ===== 8. 上传过大拒绝路径（512MB 上限，用假头模拟不现实——验证小文件通道正常即可）=====
    st, d = req_raw("/api/import/preview", b"")
    check("空上传拒绝", d.get("ok") is False or st == 400, str(d)[:60])

    # ===== 9. 空目录恢复（新机器首用主场景；回归：空库不许被自动备份炸掉）=====
    sys.path.insert(0, str(ROOT / "app"))
    import export as export_mod
    fresh = TMP / "fresh_machine"
    fresh.mkdir()
    r = export_mod.restore_zip(full_path, fresh, with_config=False)
    check("空目录恢复成功", r.get("ok") is True, str(r)[:120])
    check("空目录跳过自动备份", r.get("auto_backup") == "", str(r.get("auto_backup")))
    check("空目录恢复计数", r.get("restored_policies") == 2 and r.get("restored_pdfs") == 2, str(r)[:120])

    # ===== 10. 数据目录健康自检（2026-12-31 真实事故回归：库空+有凭证=必须警告）=====
    import sqlite3 as _sq
    from util import data_health_warning
    wdir = TMP / "health_check"
    (wdir / "pdfs").mkdir(parents=True)
    (wdir / "pdfs" / "x.pdf").write_bytes(b"%PDF")
    c = _sq.connect(wdir / "baoxian.db")
    c.execute("CREATE TABLE policies(id INTEGER)")
    c.execute("CREATE TABLE documents(id INTEGER)")
    c.commit(); c.close()
    warn = data_health_warning(wdir)
    check("库空+有凭证=警告", bool(warn) and "凭证" in warn, warn[:50])
    c = _sq.connect(wdir / "baoxian.db")
    c.execute("INSERT INTO policies VALUES(1)")
    c.commit(); c.close()
    check("有保单=不警告", data_health_warning(wdir) == "")
    wdir2 = TMP / "health_check2"
    wdir2.mkdir()
    check("无凭证=不警告", data_health_warning(wdir2) == "")
    s, d, _ = req("/api/state", cookie=_GLOBAL_COOKIE)
    check("state含health_warning字段", "health_warning" in d, str(sorted(d.keys()))[:120])

finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败:", FAIL)
    sys.exit(1)
