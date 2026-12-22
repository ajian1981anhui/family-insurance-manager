# -*- coding: utf-8 -*-
"""02 模块 TDD 测试：临时数据目录 + BXS_LLM_MOCK=1（免联网免费用）。
运行：python tests/test_02.py   （需先 python -m pip install pypdf）
"""
import base64
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8540
BASE = f"http://localhost:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="bx02_"))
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
            return resp.status, json.loads(resp.read() or b"{}"), resp.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}"), ""
        except Exception:
            return e.code, {}, ""


def make_text_pdf(text=b"TEST_POLICY_TEXT_INSURED hello world this is a long insurance policy document with enough characters"):
    stream = b"BT /F1 12 Tf 72 720 Td (" + text + b") Tj ET\n"
    objs = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length " + str(len(stream)).encode() + b">>stream\n" + stream + b"endstream",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{xref_pos}\n%%EOF".encode()
    return out


def make_blank_pdf(seed=0):
    from pypdf import PdfWriter
    import io
    w = PdfWriter()
    w.add_blank_page(200 + seed, 100 + seed)  # 尺寸带种子，保证每次字节不同（避免被去重拦截）
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def upload(pdf_bytes, filename, cookie, policy_id=None):
    body = {"filename": filename, "data_base64": base64.b64encode(pdf_bytes).decode()}
    if policy_id:
        body["policy_id"] = policy_id
    return req("/api/upload", "POST", body, cookie)


env = dict(os.environ, PYTHONUTF8="1", BXS_NO_OPEN="1", BXS_PORT=str(PORT),
           BXS_DATA_DIR=str(TMP), BXS_LLM_MOCK="1")
proc = subprocess.Popen([sys.executable, str(ROOT / "app" / "main.py")], env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try:
        urllib.request.urlopen(BASE + "/health", timeout=1)
        break
    except Exception:
        time.sleep(0.2)

try:
    # ---- 冒烟 ----
    s, d, _ = req("/health")
    check("冒烟 /health", s == 200)

    s, d, ck = req("/api/setup", "POST", {"password": "测试密码02"})
    cookie = "bx_sess=" + ck.split("bx_sess=")[1].split(";")[0]
    _GLOBAL_COOKIE = cookie
    check("setup", s == 200)

    # ---- T2 表结构新列 ----
    conn = sqlite3.connect(str(TMP / "baoxian.db"))
    dcols = [r[1] for r in conn.execute("PRAGMA table_info(documents)")]
    pcols = [r[1] for r in conn.execute("PRAGMA table_info(policies)")]
    conn.close()
    check("documents 新列", all(c in dcols for c in ("file_hash", "extract_json", "extract_status")))
    check("policies 新列", all(c in pcols for c in ("field_sources", "insured_name")))

    # ---- T5 上传→提取→待确认（F1/F2/F3/F5）----
    s, d, _ = upload(make_text_pdf(), "测试_电子保单.pdf", cookie)
    check("F1 上传成功", s == 200 and d.get("ok"), str(d)[:80])
    pending_id = (d.get("extract") or {}).get("pending_id")
    check("F2 提取进待确认", bool(pending_id), str(d.get("extract"))[:100])
    s, d2, _ = req("/api/pending")
    check("F3 待确认可见", s == 200 and len(d2.get("items", [])) == 1, str(d2)[:80])
    p = d2["items"][0] if d2.get("items") else {}
    check("F2 字段已填", bool(p.get("product_name")) and bool(p.get("insured_name") or p.get("person_id")), str(p.get("product_name")))
    s, d3, _ = req("/api/policies")
    check("F3 未确认不进正式列表", all(x["id"] != pending_id for x in d3["items"]))

    mock_log = TMP / "mock_llm_calls.log"
    n_calls = len(mock_log.read_text().splitlines()) if mock_log.exists() else 0
    s, d, _ = req(f"/api/policies/{pending_id}", "POST", {"person_id": None, "product_name": p["product_name"],
                 "insurance_type": "意外", "insurer": "测试_保司", "start_date": "2026-01-01",
                 "end_date": "2026-12-31", "premium": 999}, cookie)  # 仅做一次详情级编辑不触发提取
    s, d, _ = req(f"/api/policies/{pending_id}", "POST", {"person_id": p.get("person_id"), "product_name": p["product_name"],
                 "insurance_type": p.get("insurance_type", "意外"), "insurer": p.get("insurer", ""),
                 "start_date": p.get("start_date", "2026-01-01"), "end_date": p.get("end_date", "2026-12-31"),
                 "sum_insured": p.get("sum_insured", 0), "premium": p.get("premium", 0),
                 "policyholder": p.get("policyholder", ""), "policy_no": p.get("policy_no", ""),
                 "payment_method": p.get("payment_method", ""), "is_short": p.get("is_short", 1),
                 "status": "生效中", "insured_name": p.get("insured_name", "")}, cookie)
    n_calls2 = len(mock_log.read_text().splitlines()) if mock_log.exists() else 0
    check("F5 不重复提取", n_calls2 == n_calls, f"{n_calls}->{n_calls2}")

    # ---- T7 确认入库（F4 来源标记）----
    s, d, _ = req(f"/api/policies/{pending_id}/confirm", "POST", {"premium": 888}, cookie)
    check("F4 确认接口", s == 200, str(d)[:60])
    s, d3, _ = req("/api/policies")
    confirmed = [x for x in d3["items"] if x["id"] == pending_id]
    check("F3 确认后进正式列表", len(confirmed) == 1)
    fs = json.loads(confirmed[0].get("field_sources") or "{}")
    check("F4 改动字段标人工", fs.get("premium") == "人工", str(fs))
    check("F4 未动字段标AI", fs.get("product_name") == "AI", str(fs))

    # ---- F8 去重 ----
    s, d, _ = upload(make_text_pdf(), "测试_电子保单2.pdf", cookie)
    check("F8 重复上传拦截", s == 200 and not d.get("ok") and "已传过" in d.get("error", ""), str(d)[:80])

    # ---- F6 扫描件（无文字层）----
    s, d, _ = upload(make_blank_pdf(), "测试_扫描件.pdf", cookie)
    msg = json.dumps(d, ensure_ascii=False)
    check("F6 扫描件提示", ("视觉" in msg or "通道①" in msg or "手动" in msg), msg[:120])

    # ---- F8 手动校验 ----
    s, d, _ = req("/api/policies", "POST", {"product_name": "x", "start_date": "2026-06-01", "end_date": "2026-01-01"}, cookie)
    check("A6 坏日期拦截", s == 400)
    s, d, _ = req("/api/policies", "POST", {"product_name": "x", "premium": -1}, cookie)
    check("A6 负保费拦截", s == 400)

    # ---- F11 续保提示 ----
    s, d, _ = req("/api/policies", "POST", {"product_name": "测试_重疾甲", "insurance_type": "重疾",
                 "start_date": "2025-01-01", "end_date": "2026-01-01"}, cookie)
    pid1 = d["id"]
    s, d, _ = req("/api/policies", "POST", {"product_name": "测试_重疾甲2026版", "insurance_type": "重疾",
                 "start_date": "2026-01-02", "end_date": "2027-01-01"}, cookie)
    sugg = d.get("suggest_replace") or []
    check("F11 疑似续保提示", s == 200 and sugg and sugg[0]["id"] == pid1, str(sugg)[:80])

    # ---- 通道① CLI（queue_import）----
    qi = {"product_name": "测试_通道①单", "insurance_type": "医疗", "insured_name": "测试_成员",
          "start_date": "2026-02-01", "end_date": "2027-01-31", "premium": 123}
    r = subprocess.run([sys.executable, str(ROOT / "app" / "queue_import.py")], input=json.dumps(qi).encode(),
                       capture_output=True, env=dict(env), timeout=30)
    s, d2, _ = req("/api/pending")
    check("通道① CLI 入队", r.returncode == 0 and any(x.get("product_name") == "测试_通道①单" for x in d2["items"]),
          (r.stdout or b"").decode()[:60] + (r.stderr or b"").decode()[:60])

    # ---- T10 AI 设置：09 多模型形态（渠道+任务槽；Key 留空保持/独立清除）----
    s, d, _ = req("/api/settings/ai", "POST", {
        "profiles": [{"name": "DeepSeek", "base_url": "https://api.deepseek.com/v1",
                      "models": ["deepseek-chat", "deepseek-v4-flash-vision-exp"], "llm_key": "sk-test"}],
        "tasks": {"text": {"model": "deepseek-chat"}, "vision": {"model": "deepseek-v4-flash-vision-exp"}}}, cookie)
    check("AI 设置写入", s == 200)
    s, d, _ = req("/api/settings/ai")
    p0 = d["profiles"][0]
    check("AI 设置读取", p0.get("has_key") is True and "deepseek-chat" in p0.get("models", []), str(d)[:80])
    check("AI Key 不明文外泄", "sk-test" not in json.dumps(d), str(d)[:80])
    s, d, _ = req("/api/settings/ai", "POST", {
        "profiles": [{"id": p0["id"], "name": "DeepSeek", "base_url": "https://api.deepseek.com/v1",
                      "models": ["deepseek-chat"]}]}, cookie)  # Key 留空
    s, d, _ = req("/api/settings/ai")
    check("留空保持Key", d["profiles"][0].get("has_key") is True)
    s, d, _ = req("/api/settings/ai/clear-key", "POST", {"profile_id": p0["id"]}, cookie)
    s, d, _ = req("/api/settings/ai")
    check("清 Key 生效", d["profiles"][0].get("has_key") is False)

    # ---- F9 多凭证：挂第二份 PDF 到已确认记录 ----
    s, d, _ = upload(make_text_pdf(b"SECOND_ATTACHMENT_FOR_SAME_POLICY"), "测试_批单.pdf", cookie, policy_id=pending_id)
    check("F9 挂凭证", s == 200 and d.get("ok"))
    conn = sqlite3.connect(str(TMP / "baoxian.db"))
    n = conn.execute("SELECT COUNT(*) FROM documents WHERE policy_id=?", (pending_id,)).fetchone()[0]
    conn.close()
    check("F9 多凭证计数", n == 2, f"n={n}")

    # ---- F4 删除级联（pending 记录 + 凭证）----
    s, d, _ = req("/api/pending")
    del_id = d["items"][0]["id"] if d["items"] else None
    if del_id:
        s, d, _ = req(f"/api/policies/{del_id}", "DELETE", cookie=cookie)
        check("删 pending 记录", s == 200)

    # ---- F10 身份证号不落库（导出可用；结构无身份证列由白名单保证）----
    r = urllib.request.Request(BASE + "/api/export")
    r.add_header("Cookie", cookie)
    with urllib.request.urlopen(r, timeout=30) as resp:
        check("导出可用", resp.status == 200 and resp.headers.get("Content-Type") == "application/zip")

    # ===== 导出拆分（2026-12-14 用户定）：备份归备份，下载归下载 =====
    import glob as _glob
    bcount = len(list((TMP / "backups").glob("*.zip")))
    s, d, _ = req("/api/export/backup", "POST", {}, cookie)
    check("备份写数据目录", s == 200 and d.get("ok") and (TMP / "backups" / d.get("filename", "-")).exists(), str(d)[:80])
    bcount2 = len(list((TMP / "backups").glob("*.zip")))
    check("备份仅+1份", bcount2 == bcount + 1, f"{bcount}->{bcount2}")
    # ===== 导出只含表格数据（2026-12-16 用户定）：不压 PDF =====
    import zipfile as _zf
    zp = sorted((TMP / "backups").glob("*.zip"))[-1]
    names = _zf.ZipFile(zp).namelist()
    check("导出含数据库与CSV", "baoxian.db" in names and any(n.startswith("csv/") for n in names), str(names)[:90])
    check("导出不含PDF", not any(n.startswith("pdfs/") for n in names), str(names)[:90])
    r = urllib.request.Request(BASE + "/api/export")
    r.add_header("Cookie", cookie)  # 15：整库下载需解锁
    with urllib.request.urlopen(r, timeout=30) as resp:
        resp.read()
        check("下载不落backups", len(list((TMP / "backups").glob("*.zip"))) == bcount2, "下载后backups数量变了")
    # H3(15) 解锁限速：连续错 5 次 → 429
    for _ in range(5):
        req("/api/unlock", "POST", {"password": "错误密码xx"})
    s2, d2, _ = req("/api/unlock", "POST", {"password": "错误密码xx"})
    check("H3 解锁限速生效", s2 == 429, f"{s2} {d2}")

    # ===== 审查批次 B（2026-12-14）=====
    # F8 险种枚举
    s, d, _ = req("/api/policies", "POST", {"product_name": "x", "insurance_type": "储蓄险",
                 "start_date": "2026-01-01", "end_date": "2026-12-31"}, cookie)
    check("F8 野词险种拒绝", s == 400 and "意外" in d.get("error", ""), f"{s} {d}")
    s, d, _ = req("/api/policies", "POST", {"product_name": "测试_F8合法", "insurance_type": "寿险",
                 "is_short": 0, "start_date": "2026-01-01", "end_date": "2046-01-01"}, cookie)
    check("F8 合法险种通过", s == 200)
    req(f"/api/policies/{d['id']}", "DELETE", cookie=cookie)

    # F4 确认后编辑 → 来源标记更新（用 AI 单验证：确认时全 AI，编辑后该字段转人工）
    qi_f4 = {"product_name": "测试_F4AI单", "insurance_type": "意外", "is_short": 1,
             "premium": 100, "start_date": "2026-01-01", "end_date": "2026-12-31"}
    r = subprocess.run([sys.executable, str(ROOT / "app" / "queue_import.py")], input=json.dumps(qi_f4).encode(),
                       capture_output=True, env=dict(env), timeout=30)
    pid_f4 = json.loads((r.stdout or b"{}").decode()).get("pending_id")
    req(f"/api/policies/{pid_f4}/confirm", "POST", {}, cookie)
    req(f"/api/policies/{pid_f4}", "POST", {"product_name": "测试_F4AI单", "insurance_type": "意外",
        "is_short": 1, "premium": 200, "start_date": "2026-01-01", "end_date": "2026-12-31"}, cookie)
    s, d, _ = req("/api/policies")
    row = [x for x in d["items"] if x["id"] == pid_f4][0]
    fs = json.loads(row.get("field_sources") or "{}")
    check("F4 编辑后标人工", fs.get("premium") == "人工" and fs.get("product_name") == "AI", str(fs))
    # F4 类型误判回归：全字段"同值"确认（字符串形式）不应把数字字段标成人工
    qi_f4b = {"product_name": "测试_F4同值", "insurance_type": "医疗", "is_short": 1,
              "premium": 321, "sum_insured": 654, "start_date": "2026-01-01", "end_date": "2026-12-31"}
    r = subprocess.run([sys.executable, str(ROOT / "app" / "queue_import.py")], input=json.dumps(qi_f4b).encode(),
                       capture_output=True, env=dict(env), timeout=30)
    pid_f4b = json.loads((r.stdout or b"{}").decode()).get("pending_id")
    req(f"/api/policies/{pid_f4b}/confirm", "POST",
        {"product_name": "测试_F4同值", "insurance_type": "医疗", "is_short": "1",
         "premium": "321", "sum_insured": "654", "start_date": "2026-01-01", "end_date": "2026-12-31"}, cookie)
    s, d, _ = req("/api/policies")
    row2 = [x for x in d["items"] if x["id"] == pid_f4b][0]
    fs2 = json.loads(row2.get("field_sources") or "{}")
    check("F4 同值不误标", fs2.get("premium") == "AI" and fs2.get("is_short") == "AI", str(fs2))
    req(f"/api/policies/{pid_f4b}", "DELETE", cookie=cookie)
    req(f"/api/policies/{pid_f4}", "DELETE", cookie=cookie)

    # F11 确认路径续保提示 + 仅短险 + 同险种
    s, d, _ = req("/api/policies", "POST", {"product_name": "测试_短险甲", "insurance_type": "意外",
                 "is_short": 1, "start_date": "2025-01-01", "end_date": "2026-01-01"}, cookie)
    old_short = d["id"]
    s, d, _ = req("/api/policies", "POST", {"product_name": "测试_长险乙", "insurance_type": "寿险",
                 "is_short": 0, "start_date": "2016-01-01", "end_date": "2046-01-01"}, cookie)
    old_long = d["id"]
    qi2 = {"product_name": "测试_短险甲2026", "insurance_type": "意外", "is_short": 1,
           "start_date": "2026-01-02", "end_date": "2027-01-01"}
    r = subprocess.run([sys.executable, str(ROOT / "app" / "queue_import.py")], input=json.dumps(qi2).encode(),
                       capture_output=True, env=dict(env), timeout=30)
    pend_id = json.loads((r.stdout or b"{}").decode()).get("pending_id")
    s, d, _ = req(f"/api/policies/{pend_id}/confirm", "POST", {}, cookie)
    sugg = d.get("suggest_replace") or []
    check("F11 确认路径提示", s == 200 and any(x["id"] == old_short for x in sugg), str(sugg)[:80])
    req(f"/api/policies/{pend_id}", "DELETE", cookie=cookie)
    qi3 = {"product_name": "测试_长险乙2026", "insurance_type": "寿险", "is_short": 0,
           "start_date": "2046-01-02", "end_date": "2076-01-01"}
    r = subprocess.run([sys.executable, str(ROOT / "app" / "queue_import.py")], input=json.dumps(qi3).encode(),
                       capture_output=True, env=dict(env), timeout=30)
    pend2 = json.loads((r.stdout or b"{}").decode()).get("pending_id")
    s, d, _ = req(f"/api/policies/{pend2}/confirm", "POST", {}, cookie)
    check("F11 长险不提示", s == 200 and not d.get("suggest_replace"), str(d)[:80])
    req(f"/api/policies/{pend2}", "DELETE", cookie=cookie)
    qi4 = {"product_name": "测试_短险甲2027", "insurance_type": "医疗", "is_short": 1,
           "start_date": "2027-01-02", "end_date": "2028-01-01"}
    r = subprocess.run([sys.executable, str(ROOT / "app" / "queue_import.py")], input=json.dumps(qi4).encode(),
                       capture_output=True, env=dict(env), timeout=30)
    pend3 = json.loads((r.stdout or b"{}").decode()).get("pending_id")
    s, d, _ = req(f"/api/policies/{pend3}/confirm", "POST", {}, cookie)
    check("F11 不同险种不提示", s == 200 and not d.get("suggest_replace"), str(d)[:80])
    req(f"/api/policies/{pend3}", "DELETE", cookie=cookie)
    req(f"/api/policies/{old_short}", "DELETE", cookie=cookie)
    req(f"/api/policies/{old_long}", "DELETE", cookie=cookie)

    # P1 孤儿凭证：列表/重试/挂接/删除
    s, d, _ = upload(make_blank_pdf(1), "测试_孤儿件.pdf", cookie)
    orphan_id = d.get("id")
    s, d, _ = req("/api/documents/unlinked")
    check("P1 无主凭证可见", s == 200 and any(x["id"] == orphan_id for x in d.get("items", [])), str(d)[:80])
    s, d, _ = req(f"/api/documents/{orphan_id}/extract", "POST", {}, cookie)
    check("P1 重试识别可用", s == 200 and d.get("status") in ("need_vision", "ok", "error", "no_key"), str(d)[:60])
    s, d, _ = req("/api/policies", "POST", {"product_name": "测试_挂接目标", "insurance_type": "医疗",
                 "is_short": 1, "start_date": "2026-01-01", "end_date": "2026-12-31"}, cookie)
    tgt = d["id"]
    s, d, _ = req(f"/api/documents/{orphan_id}/attach", "POST", {"policy_id": tgt}, cookie)
    check("P1 挂接到记录", s == 200)
    s, d, _ = req("/api/documents/unlinked")
    check("P1 挂接后移出孤儿表", all(x["id"] != orphan_id for x in d.get("items", [])))
    req(f"/api/policies/{tgt}", "DELETE", cookie=cookie)  # 级联删凭证
    s, d, _ = upload(make_blank_pdf(2), "测试_孤儿件2.pdf", cookie)
    orphan2 = d.get("id")
    s, d, _ = req(f"/api/documents/{orphan2}", "DELETE", cookie=cookie)
    check("P1 孤儿凭证可删", s == 200)

    # ===== 08 短险替换小闭环 =====
    s, d, _ = req("/api/policies", "POST", {"product_name": "测试_替换老单", "insurance_type": "意外",
                 "is_short": 1, "start_date": "2025-01-01", "end_date": "2026-01-01"}, cookie)
    old_r = d["id"]
    qi_r = {"product_name": "测试_替换老单2026", "insurance_type": "意外", "is_short": 1,
            "start_date": "2026-01-02", "end_date": "2027-01-01"}
    r = subprocess.run([sys.executable, str(ROOT / "app" / "queue_import.py")], input=json.dumps(qi_r).encode(),
                       capture_output=True, env=dict(env), timeout=30)
    new_r = json.loads((r.stdout or b"{}").decode()).get("pending_id")
    s, d, _ = req(f"/api/policies/{new_r}/confirm", "POST", {}, cookie)
    check("08 确认给出替换建议", any(x["id"] == old_r for x in d.get("suggest_replace") or []), str(d)[:80])
    # 关联 + 标记老单被替换
    req(f"/api/policies/{new_r}", "POST", {"product_name": "测试_替换老单2026", "insurance_type": "意外",
        "is_short": 1, "start_date": "2026-01-02", "end_date": "2027-01-01", "replaces_id": old_r}, cookie)
    s, d, _ = req(f"/api/policies/{old_r}/mark-replaced", "POST", {}, cookie)
    check("08 mark-replaced 端点", s == 200, str(d)[:60])
    s, d, _ = req("/api/policies")
    old_row = [x for x in d["items"] if x["id"] == old_r][0]
    new_row = [x for x in d["items"] if x["id"] == new_r][0]
    check("08 老单状态=被替换", old_row["status"] == "被替换", old_row["status"])
    check("08 新单关联老单", new_row.get("replaces_id") == old_r, str(new_row.get("replaces_id")))
    req(f"/api/policies/{new_r}", "DELETE", cookie=cookie)
    req(f"/api/policies/{old_r}", "DELETE", cookie=cookie)

    # ===== 标准命名（2026-12-14 用户定）：产品_被保人_起-止.pdf =====
    import shutil as _sh
    src_pdf = TMP / "原始乱名.pdf"
    src_pdf.write_bytes(make_text_pdf())
    qi_n = {"pdf": str(src_pdf), "product_name": "测试_命名产品", "insured_name": "测试_命名人",
            "insurance_type": "医疗", "is_short": 1, "start_date": "2026-01-01", "end_date": "2026-12-31"}
    r = subprocess.run([sys.executable, str(ROOT / "app" / "queue_import.py")], input=json.dumps(qi_n).encode(),
                       capture_output=True, env=dict(env), timeout=30)
    doc_n = json.loads((r.stdout or b"{}").decode()).get("document_id")
    exp_name = "测试_命名产品_测试_命名人_20260101-20261231.pdf"
    conn = sqlite3.connect(str(TMP / "baoxian.db"))
    fp = conn.execute("SELECT file_path FROM documents WHERE id=?", (doc_n,)).fetchone()[0]
    conn.close()
    check("命名-通道①规范名", fp.endswith(exp_name) and (TMP / fp).exists(), fp)
    # 通道②：上传识别成功后按 mock 字段改名
    s, d, _ = upload(make_text_pdf(b"RENAME_ME_PLEASE_" + b"x" * 60), "乱七八糟原名.pdf", cookie)
    ex = d.get("extract") or {}
    did = d.get("id")
    conn = sqlite3.connect(str(TMP / "baoxian.db"))
    fp2 = conn.execute("SELECT file_path FROM documents WHERE id=?", (did,)).fetchone()[0]
    conn.close()
    exp2 = r"测试_识别产品_测试_识别被保人_20260101-20261231(_\d+)?\.pdf$"
    import re as _re2
    check("命名-通道②识别后改名", ex.get("status") == "ok" and bool(_re2.search(exp2, fp2)) and (TMP / fp2).exists(), fp2)

    # ===== 加密 PDF（2026-12-15 事故：cryptography/Pillow 缺失被伪装成"扫描件"）=====
    from pypdf import PdfReader as _PR, PdfWriter as _PW
    from io import BytesIO as _BIO
    # A：AES 加密（空密码）+ 真文字 → 应正常识别
    src = _PR(_BIO(make_text_pdf()))
    w = _PW()
    w.append(src)
    w.encrypt(user_password="", owner_password="o", algorithm="AES-256")
    buf = _BIO()
    w.write(buf)
    s, d, _ = upload(buf.getvalue(), "加密_空密码.pdf", cookie)
    ex = d.get("extract") or {}
    check("加密PDF空密码可识别", ex.get("status") == "ok", str(ex)[:80])
    # B：带打开密码 → 报真错（必须点名"密码"，不许装扫描件）
    w2 = _PW()
    w2.append(src)
    w2.encrypt(user_password="pw123", owner_password="o", algorithm="AES-256")
    buf2 = _BIO()
    w2.write(buf2)
    s, d, _ = upload(buf2.getvalue(), "加密_有密码.pdf", cookie)
    ex = d.get("extract") or {}
    msg = ex.get("message") or ""
    check("带密码PDF报真错", ex.get("status") == "error" and "密码" in msg and "扫描件" not in msg, str(ex)[:80])

finally:
    proc.terminate()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败项:", FAIL)
    sys.exit(1)
