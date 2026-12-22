# -*- coding: utf-8 -*-
"""04 到期提醒与短险替换：python tests/test_04.py"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8550
BASE = f"http://localhost:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="bx04_"))
PASS, FAIL = [], []
_GLOBAL_COOKIE = ""
TODAY = date.today()


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS" if cond else "FAIL"), name, detail)


def iso(d):
    return d.isoformat()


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
    s, d, ck = req("/api/setup", "POST", {"password": "04测试密码"})
    cookie = "bx_sess=" + ck.split("bx_sess=")[1].split(";")[0]
    _GLOBAL_COOKIE = cookie

    def mkmember(name, role):
        s, d, _ = req("/api/members", "POST", {"name": name, "role": role}, cookie)
        return d["id"]

    def mk(pid, name, ins_type, start, end, insurer="测试保险公司", status="生效中",
           premium=100, si=50000, is_short=1, replaces_id=None):
        body = {"person_id": pid, "product_name": name, "insurance_type": ins_type,
                "is_short": is_short, "start_date": start, "end_date": end,
                "insurer": insurer, "status": status, "premium": premium,
                "sum_insured": si, "source": "人工"}
        if replaces_id:
            body["replaces_id"] = replaces_id
        s, d, _ = req("/api/policies", "POST", body, cookie)
        return d.get("id")

    m1 = mkmember("测试04甲", "大人")
    m2 = mkmember("测试04乙", "小孩")

    # ===== A1/A2/A9 看板分档数据 =====
    p_5d = mk(m1, "测试04_5天意外", "意外", iso(TODAY - timedelta(days=360)), iso(TODAY + timedelta(days=5)))
    p_20d = mk(m1, "测试04_20天医疗", "医疗", iso(TODAY - timedelta(days=345)), iso(TODAY + timedelta(days=20)))
    p_60d = mk(m1, "测试04_60天意外", "意外", iso(TODAY - timedelta(days=305)), iso(TODAY + timedelta(days=60)))
    p_long = mk(m2, "测试04_长险重疾", "重疾", iso(TODAY - timedelta(days=365)), iso(TODAY + timedelta(days=3650)),
                is_short=0, premium=756)
    p_expired = mk(m2, "测试04_已过期单", "意外", iso(TODAY - timedelta(days=400)), iso(TODAY - timedelta(days=40)),
                   status="生效中")  # 日期已过但状态未翻

    # ===== A1 到期看板两档 =====
    s, d, _ = req("/api/expiry", cookie=cookie)
    check("A1 看板可访问", s == 200, str(d)[:60])
    soon7 = [x["product_name"] for x in d.get("soon7", [])]
    soon30 = [x["product_name"] for x in d.get("soon30", [])]
    far = [x["product_name"] for x in d.get("far", [])]
    check("A1 7天档只有5天单", soon7 == ["测试04_5天意外"], str(soon7))
    check("A1 30天档含7天档", set(soon30) == {"测试04_5天意外", "测试04_20天医疗"}, str(soon30))
    check("A1 60天单进远期", "测试04_60天意外" in far and "测试04_长险重疾" in far, str(far)[:80])

    # ===== A2 待续保清单（仅短险 ≤30 天）=====
    renewal = [x["product_name"] for x in d.get("renewal", [])]
    check("A2 待续保=短险30天内", set(renewal) == {"测试04_5天意外", "测试04_20天医疗"}, str(renewal))
    check("A2 长险不进待续保", "测试04_长险重疾" not in renewal, str(renewal))

    # ===== A6 自然到期：日期已过 → 看板视为已满期，且批量确认可入档 =====
    hist0 = d.get("history", [])
    check("A6 过期单进历史区", any(x["product_name"] == "测试04_已过期单" for x in hist0), str([x['product_name'] for x in hist0]))
    s, d2, _ = req("/api/expiry/confirm-expired", "POST", {"ids": "all"}, cookie)
    check("A6 批量确认已到期", s == 200 and d2.get("confirmed", 0) >= 1, str(d2)[:60])
    s, d3, _ = req("/api/expiry", cookie=cookie)
    check("A6 翻牌后状态=已满期", any(x["product_name"] == "测试04_已过期单" and x["status"] == "已满期"
                                       for x in d3.get("history", [])), "")

    # ===== A4 替换全流程（短险同产品）=====
    old_a = mk(m1, "测试04_续保老单", "意外", iso(TODAY - timedelta(days=400)), iso(TODAY - timedelta(days=10)))
    new_b = mk(m1, "测试04_续保新单", "意外", iso(TODAY - timedelta(days=10)), iso(TODAY + timedelta(days=355)),
               replaces_id=old_a)
    s, d4, _ = req(f"/api/policies/{old_a}/mark-replaced", "POST", {}, cookie)
    check("A4 老单翻牌被替换", s == 200)
    s, d5, _ = req("/api/policies")
    items = {x["id"]: x for x in d5["items"]}
    hist = {x["id"]: x for x in d5.get("history_items", [])} if "history_items" in d5 else {}
    s, d6, _ = req(f"/api/overview/policies?person_id={m1}")
    all_p = d6.get("items", []) + d6.get("history_items", [])
    old_rec = next((x for x in all_p if x["id"] == old_a), {})
    new_rec = next((x for x in all_p if x["id"] == new_b), {})
    check("A4 新单替换链指向老单", new_rec.get("replaces_id") == old_a, str(new_rec.get("replaces_id")))
    check("A4 老单状态=被替换", old_rec.get("status") == "被替换", str(old_rec.get("status")))
    # A10 矩阵复核：该人意外险只算新单
    s, d7, _ = req("/api/overview")
    row = next((r for r in d7["rows"] if r["name"] == "测试04甲"), {})
    check("A10 矩阵不重复计数", row.get("cells", {}).get("意外", {}).get("n") == 3,  # 5天+60天+新单=3；被替换老单不计
          str(row.get("cells", {}).get("意外")))

    # ===== A5 历史回溯标注 =====
    s, d8, _ = req("/api/expiry", cookie=cookie)
    hist_items = d8.get("history", [])
    old_hist = next((x for x in hist_items if x["product_name"] == "测试04_续保老单"), {})
    check("A5 历史含被替换单", bool(old_hist), str([x['product_name'] for x in hist_items]))
    check("A5 标注被谁替换", old_hist.get("replaced_by_name") == "测试04_续保新单"
          or old_hist.get("replaced_by_id") == new_b, str(old_hist)[:100])

    # ===== A7 替换可撤销（留痕）=====
    s, d9, _ = req(f"/api/policies/{old_a}/undo-replace", "POST", {}, cookie)
    check("A7 撤销成功", s == 200, str(d9)[:60])
    s, d10, _ = req(f"/api/overview/policies?person_id={m1}")
    all_p2 = d10.get("items", []) + d10.get("history_items", [])
    old2 = next((x for x in all_p2 if x["id"] == old_a), {})
    new2 = next((x for x in all_p2 if x["id"] == new_b), {})
    check("A7 老单恢复生效中", old2.get("status") == "生效中", str(old2.get("status")))
    check("A7 新单替换链清空", not new2.get("replaces_id"), str(new2.get("replaces_id")))
    s, d11, _ = req("/api/op-logs", cookie=cookie)
    actions = [x.get("action") for x in d11.get("items", [])]
    check("A7 撤销留痕", "undo-replace" in actions and "mark-replaced" in actions, str(actions))

    # ===== A8 断档不串联 =====
    gap_a = mk(m2, "测试04_断档A", "医疗", iso(TODAY - timedelta(days=800)), iso(TODAY - timedelta(days=440)))
    gap_c = mk(m2, "测试04_断档C", "医疗", iso(TODAY - timedelta(days=100)), iso(TODAY + timedelta(days=265)))
    s, d12, _ = req(f"/api/overview/policies?person_id={m2}")
    gap_recs = {x["product_name"]: x for x in d12.get("items", []) + d12.get("history_items", [])}
    check("A8 断档单独立", gap_recs.get("测试04_断档A", {}).get("replaces_id") is None
          and gap_recs.get("测试04_断档C", {}).get("replaces_id") is None, "")

    # ===== A3 无推送（结构断言：界面不含推送开关）=====
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    check("A3 无推送开关", "推送" not in html and "微信提醒" not in html and "短信" not in html)

    # ===== 前端占位做实（结构断言）=====
    check("前端到期页结构", "expiryBoard" in html or "view-expiry" in html)

finally:
    proc.terminate()
    proc.wait()

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败项:", FAIL)
    sys.exit(1)
