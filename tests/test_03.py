# -*- coding: utf-8 -*-
"""03 全家保障总览：python tests/test_03.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from urllib.parse import quote
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8549
BASE = f"http://localhost:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="bx03_"))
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
    s, d, ck = req("/api/setup", "POST", {"password": "03测试密码"})
    cookie = "bx_sess=" + ck.split("bx_sess=")[1].split(";")[0]
    _GLOBAL_COOKIE = cookie

    # T0 测试数据：3 人盖满矩阵 + 历史单 + 社保
    def mkmember(name, role):
        s, d, _ = req("/api/members", "POST", {"name": name, "role": role}, cookie)
        return d["id"]

    def mk(pid, name, ins_type, start, end, insurer="测试保险公司", status="生效中", premium=100, si=50000):
        s, d, _ = req("/api/policies", "POST", {"person_id": pid, "product_name": name,
                      "insurance_type": ins_type, "is_short": 1 if ins_type in ("意外", "医疗", "社保") else 0,
                      "start_date": start, "end_date": end, "insurer": insurer,
                      "premium": premium, "sum_insured": si, "status": status}, cookie)
        return d["id"]

    m1 = mkmember("测试_大人甲", "大人")
    m2 = mkmember("测试_小孩甲", "小孩")
    m3 = mkmember("测试_老人甲", "老人")
    today = date.today()
    iso = lambda dte: dte.isoformat()
    mk(m1, "测试_意外两份A", "意外", iso(today - timedelta(days=10)), iso(today + timedelta(days=350)), "中国人保财产保险股份有限公司", premium=273)
    mk(m1, "测试_意外两份B", "意外", iso(today - timedelta(days=5)), iso(today + timedelta(days=360)), "人保寿险有限公司", premium=273)
    mk(m1, "测试_医疗一份", "医疗", iso(today - timedelta(days=30)), iso(today + timedelta(days=330)), "测试保险公司", premium=573)
    p5 = mk(m1, "测试_历史单", "意外", iso(today - timedelta(days=400)), iso(today - timedelta(days=40)), "测试保险公司", status="已满期")
    mk(m2, "测试_重疾一份", "重疾", iso(today - timedelta(days=365)), iso(today + timedelta(days=1000)), "和谐健康保险股份有限公司", premium=756, si=200000)
    mk(m3, "测试_社保一份", "社保", iso(today.replace(month=1, day=1)), iso(today.replace(month=12, day=31)), "安徽城乡居民医保", premium=380)
    # 10 天内到期的短险（角标用）
    mk(m2, "测试_临期意外", "意外", iso(today - timedelta(days=300)), iso(today + timedelta(days=10)), "测试保险公司", premium=110)

    # A1 矩阵正确性（只算生效中）
    s, d, _ = req("/api/overview")
    rows = {r["name"]: r for r in d.get("rows", [])}
    c = rows.get("测试_大人甲", {}).get("cells", {})
    check("A1 矩阵格子张数", c.get("意外", {}).get("n") == 2 and c.get("医疗", {}).get("n") == 1
          and c.get("重疾", {}).get("n") == 0, str(c))
    check("A1 社保单列", rows.get("测试_老人甲", {}).get("cells", {}).get("社保", {}).get("n") == 1
          and rows["测试_老人甲"]["cells"].get("医疗", {}).get("n") == 0)
    check("A1 到期角标", rows.get("测试_小孩甲", {}).get("cells", {}).get("意外", {}).get("expiring") is True)
    check("A1 历史不进格子", rows["测试_大人甲"]["cells"]["意外"]["n"] == 2)
    # B案（2026-12-18）：每行年缴保费合计（仅活单）——大人甲 = 273+273+573
    check("A1b 每人保费合计", rows["测试_大人甲"].get("premium") == 1119
          and rows["测试_老人甲"].get("premium") == 380, str({k: v.get("premium") for k, v in rows.items()}))

    # 汇总条（三问A）
    sm = d.get("summary", {})
    check("汇总条存在", sm.get("count") == 6 and sm.get("premium") is not None and sm.get("sum_insured") is not None, str(sm))

    # A2 状态改已满期 → 格子减一 + 进历史
    req(f"/api/policies/{p5}", "POST", {"person_id": m1, "product_name": "测试_历史单", "insurance_type": "意外",
        "is_short": 1, "start_date": iso(today - timedelta(days=400)), "end_date": iso(today - timedelta(days=40)),
        "status": "生效中"}, cookie)  # 先复活一份生效中
    mk_id = mk(m1, "测试_转历史", "意外", iso(today - timedelta(days=200)), iso(today + timedelta(days=100)))
    s, d, _ = req("/api/overview")
    before = {r["name"]: r for r in d["rows"]}["测试_大人甲"]["cells"]["意外"]["n"]
    req(f"/api/policies/{mk_id}", "POST", {"person_id": m1, "product_name": "测试_转历史", "insurance_type": "意外",
        "is_short": 1, "start_date": iso(today - timedelta(days=200)), "end_date": iso(today + timedelta(days=100)),
        "status": "已满期"}, cookie)
    s, d, _ = req("/api/overview")
    after = {r["name"]: r for r in d["rows"]}["测试_大人甲"]["cells"]["意外"]["n"]
    check("A2 满期出格子", after == before - 1, f"{before}->{after}")

    # A3 点格子进列表
    s, d, _ = req(f"/api/overview/policies?person_id={m2}&type={quote('重疾')}")
    check("A3 格子列表精确", s == 200 and len(d.get("items", [])) == 1
          and d["items"][0]["product_name"] == "测试_重疾一份", str(d)[:90])

    # A4 按人查（含历史，历史折叠区）
    s, d, _ = req(f"/api/overview/policies?person_id={m1}")
    act = d.get("items", [])
    hist = d.get("history_items", [])
    # 口径：生效中且未过期=活动区；已满期/被替换/日期已过=历史折叠区（三问A）
    check("A4 按人查含历史折叠", len(act) >= 3
          and any(x["product_name"] == "测试_转历史" for x in hist)
          and any(x["product_name"] == "测试_历史单" for x in hist), f"活{len(act)}史{len(hist)}")

    # A5 按险种查（不含社保）
    s, d, _ = req(f"/api/overview/policies?type={quote('医疗')}")
    names = [x["product_name"] for x in d.get("items", [])]
    check("A5 按险种查", "测试_医疗一份" in names and "测试_社保一份" not in names, str(names))

    # A6 按公司查（包含匹配）
    s, d, _ = req(f"/api/overview/policies?company={quote('人保')}")
    names = [x["product_name"] for x in d.get("items", [])]
    check("A6 公司包含匹配", "测试_意外两份A" in names and "测试_意外两份B" in names, str(names))

finally:
    proc.terminate()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败项:", FAIL)
    sys.exit(1)
