# -*- coding: utf-8 -*-
"""05 邮件导保单：python tests/test_05.py"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8552
BASE = f"http://localhost:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="bx05_"))
PASS, FAIL = [], []
_GLOBAL_COOKIE = ""

SAMPLE_MAIL = """尊敬的客户张三：
您投保的示例保险经纪保险经纪渠道产品「人保大护甲8号意外险」保单已承保成功。
被保险人：孙奶奶  保单号：PECK20264403QA00A73202
保险期间：2026-09-25 至 2027-09-24
保费：428.00元  保额：意外身故残疾20万元
如需帮助请联系客服 95518。
（本邮件含营销内容：现在推荐您再买一份寿险，点击链接了解...）"""

SHORT_MAIL = """缴费成功通知：您为王小雨投保的金医保少儿长期医疗险已扣费成功，金额294.00元。"""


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
        with urllib.request.urlopen(r, data, timeout=60) as resp:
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
    s, d, ck = req("/api/setup", "POST", {"password": "05测试密码"})
    cookie = "bx_sess=" + ck.split("bx_sess=")[1].split(";")[0]
    _GLOBAL_COOKIE = cookie

    # ===== A1 粘贴邮件全文 → 解析进待确认 =====
    s, d, _ = req("/api/email/parse", "POST", {"text": SAMPLE_MAIL,
                  "subject": "【人保】保单承保成功通知", "date": "2026-09-18"}, cookie)
    check("A1 粘贴解析成功", s == 200 and d.get("status") == "ok", str(d)[:80])
    fields = d.get("fields", {})
    check("A1 字段提取-产品名", bool(fields.get("product_name")), str(fields.get("product_name")))
    check("A1 字段提取-被保人", bool(fields.get("insured_name")), str(fields.get("insured_name")))
    check("A1 字段提取-保费", fields.get("premium") is not None, str(fields.get("premium")))
    check("A1 来源标记邮件", d.get("source") == "邮件", str(d)[:60])
    pid5 = d.get("pending_id")

    # ===== A9 不存营销 =====
    check("A9 营销文案不入库", "寿险" not in json.dumps(fields, ensure_ascii=False)
          and "推荐" not in json.dumps(fields, ensure_ascii=False), str(fields)[:100])

    # ===== A3 字段不全不编造 =====
    s, d2, _ = req("/api/email/parse", "POST", {"text": SHORT_MAIL,
                   "subject": "缴费成功通知", "date": "2026-09-20"}, cookie)
    check("A3 短通知可解析", s == 200 and d2.get("status") == "ok", str(d2)[:60])
    check("A3 有啥填啥", d2.get("fields") is not None, str(d2.get("fields", {}).get("premium")))

    # ===== A5 去重（主题+日期）=====
    s, d3, _ = req("/api/email/parse", "POST", {"text": SAMPLE_MAIL,
                   "subject": "【人保】保单承保成功通知", "date": "2026-09-18"}, cookie)
    check("A5 重复导入拦截", s == 200 and (d3.get("status") == "duplicate" or d3.get("duplicate") is True),
          str(d3)[:80])

    # ===== A6 原文存档 =====
    emails_dir = TMP / "emails"
    eml_files = list(emails_dir.glob("*.eml")) if emails_dir.exists() else []
    check("A6 邮件原文存档", len(eml_files) >= 1, f"emails目录: {list(emails_dir.glob('*'))[:3] if emails_dir.exists() else '不存在'}")

    # ===== A4 待确认流程一致 =====
    s, d4, _ = req("/api/pending")
    titles = [x.get("product_name") for x in d4.get("items", [])]
    check("A4 进待确认队列", any(t for t in titles), str(titles))

    # ===== A7 归属人工定（更新已有单）=====
    s, d5, _ = req("/api/policies", "POST", {"product_name": "测试05_老单", "insurance_type": "意外",
                  "is_short": 1, "start_date": "2026-01-01", "end_date": "2026-12-31",
                  "premium": 100, "source": "人工"}, cookie)
    old_id = d5.get("id")
    s, d6, _ = req("/api/email/parse", "POST", {"text": "续保成功：测试05_老单已续保至2027年。保费100元。",
                   "subject": "续保成功通知", "date": "2026-12-01", "link_to": old_id}, cookie)
    check("A7 可挂到已有单", s == 200 and (d6.get("link_to") == old_id or d6.get("pending_id")), str(d6)[:80])

    # ===== A2 截图上传（mock 视觉）=====
    # 用文本模拟截图通道（BXS_LLM_MOCK=1 时代替真实视觉模型）
    png_fake = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    import base64
    s, d7, _ = req("/api/email/parse", "POST", {"image_base64": base64.b64encode(png_fake).decode(),
                   "subject": "邮件截图", "date": "2026-12-02"}, cookie)
    check("A2 截图通道可达", s == 200, str(d7)[:80])

    # ===== QQ IMAP 配置接口 =====
    s, d8, _ = req("/api/settings/email")
    check("邮件设置可读", s == 200 and "has_auth" in d8, str(d8)[:80])
    check("授权码不明文外泄", "auth_code" not in json.dumps(d8) and "code" not in str(d8.get("auth_code", "")),
          str(d8)[:80])
    s, d9, _ = req("/api/settings/email", "POST", {"qq_email": "user@example.com", "imap_host": "imap.qq.com",
                   "auth_code": "example-auth-code"}, cookie)
    check("邮件设置写入", s == 200)
    s, d10, _ = req("/api/settings/email")
    check("授权码掩码", d10.get("has_auth") is True and "example-auth-code" not in json.dumps(d10), str(d10)[:80])

    # ===== IMAP 服务器按邮箱域名自动识别（2026-12-21）=====
    sys.path.insert(0, str(ROOT / "app"))
    from email_import import detect_imap_host
    check("识别QQ", detect_imap_host("a@qq.com") == "imap.qq.com", str(detect_imap_host("a@qq.com")))
    check("识别163", detect_imap_host("b@163.com") == "imap.163.com")
    check("识别126", detect_imap_host("c@126.com") == "imap.126.com")
    check("识别Gmail", detect_imap_host("d@gmail.com") == "imap.gmail.com")
    check("识别Foxmail", detect_imap_host("e@foxmail.com") == "imap.qq.com")
    check("识别Outlook", detect_imap_host("f@outlook.com") == "outlook.office365.com")
    check("识别163大小写", detect_imap_host("G@163.COM") == "imap.163.com")
    check("识别子域", detect_imap_host("h@mail.qq.com") == "imap.qq.com")
    check("未知域名返回空", detect_imap_host("x@unknown-corp.com") is None)
    check("空/非法邮箱返回空", detect_imap_host("") is None and detect_imap_host("not-mail") is None)

    # 保存时后端按域名自动纠正 host（客户端传错也覆盖）
    s, d11a, _ = req("/api/settings/email", "POST",
                     {"qq_email": "someone@163.com", "imap_host": "wrong.example.com"}, cookie)
    check("保存自动纠正host", s == 200, str(d11a)[:60])
    s, d11b, _ = req("/api/settings/email")
    check("host已按域名修正", d11b.get("imap_host") == "imap.163.com", str(d11b)[:80])
    check("返回自动识别标记", d11b.get("host_auto") is True and d11b.get("detected_host") == "imap.163.com",
          str(d11b)[:120])

    # 未知域名：允许手填
    s, _, _ = req("/api/settings/email", "POST",
                  {"qq_email": "me@my-company.com", "imap_host": "mail.my-company.com"}, cookie)
    s, d11c, _ = req("/api/settings/email")
    check("未知域名保留手填", d11c.get("imap_host") == "mail.my-company.com" and d11c.get("host_auto") is False,
          str(d11c)[:100])

    # 已知域名不传 host 也能自动填
    s, _, _ = req("/api/settings/email", "POST", {"qq_email": "zhang@qq.com"}, cookie)
    s, d11d, _ = req("/api/settings/email")
    check("不传host也自动填", d11d.get("imap_host") == "imap.qq.com", str(d11d)[:80])

    # 前端结构：自动识别函数 + 只读联动
    js2 = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    html2 = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    check("前端识别函数存在", "detectImapHost" in js2)
    check("前端host只读联动", "readOnly" in js2 or "readonly" in js2)
    check("前端域名提示", "mailCfgHostHint" in html2 or "mailCfgHostHint" in js2)

    # ===== 收件接口存在（无授权码时给明确提示）=====
    s, d11, _ = req("/api/email/fetch", "POST", {}, cookie)
    check("收件接口可达", s == 200, str(d11)[:80])

    # ===== 结构断言：前端有邮件 tab =====
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    check("前端邮件tab存在", "emailImport" in html or "email" in html.lower())
    check("前端收件函数", "fetchMail" in js or "emailFetch" in js)

finally:
    proc.terminate()
    proc.wait()

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败项:", FAIL)
    sys.exit(1)
