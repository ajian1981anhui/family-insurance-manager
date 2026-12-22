# -*- coding: utf-8 -*-
"""05 邮件导保单：邮件解析 + 去重存档 + QQ IMAP 收件。
规则来源：docs/changes/05-邮件导保单/spec.md（F1~F10）。
字段提取复用 extract 通道（同一 LLM 配置与白名单）。
"""
import base64
import hashlib
from datetime import date, timedelta
import imaplib
import json
import re
from email import policy
from email.parser import BytesParser
from pathlib import Path

from util import now_iso

MAIL_PROMPT = """你是保险保单录入助手。从以下保险邮件内容中提取保单字段，输出 JSON（不要多余文字）。
规则：
1. 只提取保单事实字段；营销内容、推荐语一律忽略。
2. 字段不全就填 null，绝不编造、绝不猜。
3. insurance_type 只能是：意外/医疗/重疾/寿险/社保 之一（按产品判断）。
4. is_short（短险）：意外险/医疗险通常为 1；重疾险/寿险通常为 0。
5. 日期格式 YYYY-MM-DD；金额为数字（元）。

字段：product_name, insured_name, policyholder, insurer, insurance_type, is_short, policy_no, sum_insured, premium, payment_method, start_date, end_date, status

邮件内容：
"""

KEYWORDS = ("保险", "保单", "承保", "投保", "续保", "缴费", "扣费", "生效", "理赔",
            "示例保险经纪", "人保", "平安", "阳光", "众安", "和谐", "弘康", "大护甲",
            "意外", "医疗", "重疾", "寿险", "惠民保", "保额", "保费", "电子保单",
            "理赔", "退保", "犹豫期", "等待期", "保障", "投保单", "保全")

# 域名 → IMAP 服务器（常见国内/国际邮箱；未知域名留给用户手填）
IMAP_HOST_BY_DOMAIN = {
    "qq.com": "imap.qq.com",
    "vip.qq.com": "imap.qq.com",
    "foxmail.com": "imap.qq.com",
    "163.com": "imap.163.com",
    "126.com": "imap.126.com",
    "yeah.net": "imap.yeah.net",
    "gmail.com": "imap.gmail.com",
    "outlook.com": "outlook.office365.com",
    "hotmail.com": "outlook.office365.com",
    "live.com": "outlook.office365.com",
    "sina.com": "imap.sina.com",
    "sina.cn": "imap.sina.com",
    "sohu.com": "imap.sohu.com",
    "139.com": "imap.139.com",
    "189.cn": "imap.189.cn",
    "aliyun.com": "imap.qiye.aliyun.com",
    "21cn.com": "imap.21cn.com",
}


def detect_imap_host(email: str):
    """按邮箱域名推断 IMAP 服务器。已知域名返回地址；未知/非法返回 None。"""
    e = (email or "").strip().lower()
    if "@" not in e:
        return None
    domain = e.rsplit("@", 1)[-1].strip()
    if not domain or "." not in domain:
        return None
    if domain in IMAP_HOST_BY_DOMAIN:
        return IMAP_HOST_BY_DOMAIN[domain]
    for d, h in IMAP_HOST_BY_DOMAIN.items():
        if domain.endswith("." + d):
            return h
    return None


def resolve_imap_host(email: str, manual_host: str = "") -> tuple:
    """返回 (host, host_auto)。已知域名以后端识别为准；未知域名用手填值。"""
    auto = detect_imap_host(email)
    if auto:
        return auto, True
    return (manual_host or "").strip() or "imap.qq.com", False


def _fingerprint(subject: str, date: str, from_addr: str = "") -> str:
    raw = f"{(subject or '').strip()}|{(date or '').strip()}|{(from_addr or '').strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _is_insurance(subject: str, body: str, has_attachment: bool = False) -> bool:
    text = (subject or "") + (body or "")[:2000]
    if any(k in text for k in KEYWORDS):
        return True
    if has_attachment and any(k in (subject or "") for k in ("保单", "保险", "电子")):
        return True
    return False


def archive_email(data_dir: Path, fingerprint: str, subject: str, text: str,
                  from_addr: str = "", date: str = "") -> str:
    """F6 原文存档 .eml 进 data/emails/，返回相对路径。"""
    emails_dir = Path(data_dir) / "emails"
    emails_dir.mkdir(parents=True, exist_ok=True)
    rel = f"emails/{fingerprint}.eml"
    path = Path(data_dir) / rel
    if not path.exists():
        content = (f"From: {from_addr or '(粘贴/截图)'}\n"
                   f"Date: {date or now_iso()}\n"
                   f"Subject: {subject or '(无主题)'}\n"
                   f"X-Fingerprint: {fingerprint}\n"
                   f"Content-Type: text/plain; charset=utf-8\n\n{text}")
        path.write_text(content, encoding="utf-8")
    return rel.replace("\\", "/")


def already_imported(conn, fingerprint: str) -> bool:
    row = conn.execute(
        "SELECT id FROM documents WHERE doc_type='邮件' AND file_hash=?", (fingerprint,)).fetchone()
    return row is not None


def parse_email_text(text: str, cfg: dict, subject: str = "", date: str = "",
                     from_addr: str = "", image_b64: str = None) -> dict:
    """解析邮件（文本或截图）→ 13 字段。F4：不编造。"""
    import extract as extract_mod
    if not image_b64 and not (text or "").strip():
        return {"status": "error", "message": "邮件正文为空，无法解析"}
    cfg = extract_mod.migrate_config(cfg)
    if image_b64:
        try:
            base, key, model = extract_mod.resolve_task(cfg, "vision")
            img = base64.b64decode(image_b64)
            fields = extract_mod._whitelist(
                extract_mod._call_llm(base, key, model, [img], vision=True, prompt=MAIL_PROMPT))
        except Exception as e:
            return {"status": "error", "message": f"截图识别失败：{e}"}
    else:
        try:
            base, key, model = extract_mod.resolve_task(cfg, "text")
            fields = extract_mod._whitelist(
                extract_mod._call_llm(base, key, model, (text or "")[:12000], vision=False, prompt=MAIL_PROMPT))
        except Exception as e:
            return {"status": "error", "message": f"解析失败：{e}"}
    # F8 营销隔离：白名单已保证只留 13 项；F4 不编造由提示词约束，字段为空就空着
    return {"status": "ok", "fields": fields, "source": "邮件",
            "fingerprint": _fingerprint(subject, date, from_addr)}


def _html_to_text(html: str) -> str:
    """HTML → 纯文本（保险邮件常见只有 HTML 正文）。"""
    import html as html_mod
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html or "")
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html_mod.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


def _parse_mail_date(s: str):
    """解析邮件 Date 头 → date 对象；失败返回 None。"""
    if not s:
        return None
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(s).date()
    except Exception:
        return None


def _extract_body(msg) -> tuple:
    """抽正文：优先 text/plain；没有则 HTML 转纯文本。返回 (text, has_att)。"""
    body, has_att, html_body = "", False, ""
    if msg.is_multipart():
        for part in msg.walk():
            cd = part.get_content_disposition()
            if cd == "attachment":
                has_att = True
            ctype = part.get_content_type()
            if ctype == "text/plain":
                try:
                    body += part.get_content()
                except Exception:
                    pass
            elif ctype == "text/html" and not html_body:
                try:
                    html_body = part.get_content()
                except Exception:
                    pass
    else:
        try:
            raw = msg.get_content()
        except Exception:
            raw = ""
        if msg.get_content_type() == "text/html":
            html_body = raw
        else:
            body = raw
    text = (body or "").strip() or _html_to_text(html_body or "")
    return text, has_att
    """解析邮件 Date 头 → date 对象；失败返回 None。"""
    if not s:
        return None
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(s).date()
    except Exception:
        return None


def _list_folders(conn) -> list:
    """列出全部 IMAP 文件夹名（QQ 分类/归档不在 INBOX）。"""
    folders = []
    typ, flist = conn.list()
    for f in (flist or []):
        try:
            name = f.decode("utf-8", errors="replace") if isinstance(f, bytes) else str(f)
            parts = name.split('"')
            folder = parts[-2] if len(parts) >= 3 else name.split(" ", 2)[-1].strip()
            if folder:
                folders.append(folder)
        except Exception:
            pass
    return folders or ["INBOX"]


def _subj_hint(subject: str) -> bool:
    """A 方案：只按邮件名称判断是否可能是保单。"""
    return any(k in subject for k in KEYWORDS) or any(
        k in subject for k in ("保单", "保险", "承保", "续保", "缴费", "扣费", "保费", "理赔"))


def scan_qq_imap(cfg: dict, limit: int = 200, days: int = 30) -> dict:
    """阶段1·扫描：只取信头（主题/发件人/日期），不下载正文。
    按主题筛候选 + 本地 Date 过滤（QQ 的 SINCE 不可靠）。返回 folder+mid 供阶段2按需下载。
    """
    email_addr = (cfg.get("qq_email") or "").strip()
    auth_code = (cfg.get("email_auth_code") or "").strip()
    host = (cfg.get("imap_host") or "imap.qq.com").strip()
    if not email_addr or not auth_code:
        return {"status": "no_auth", "message": "未配置 QQ 邮箱授权码：设置 → 邮件收件配置里填写"}
    conn = None
    try:
        conn = imaplib.IMAP4_SSL(host, 993, timeout=30)
        try:
            conn.login(email_addr, auth_code)
        except imaplib.IMAP4.error as e:
            return {"status": "error",
                    "message": f"QQ 邮箱登录失败（检查授权码/IMAP 是否开启）：{e}"}
        folders = _list_folders(conn)
        cutoff = (date.today() - timedelta(days=days)) if (days and days > 0) else None
        items = []
        scanned = 0
        skipped_old = 0
        for folder in folders:
            try:
                conn.select(f'"{folder}"', readonly=True)
            except Exception:
                continue
            typ, data = conn.search(None, "ALL")
            if typ != "OK" or not data or not data[0]:
                continue
            ids = data[0].split()
            scanned += len(ids)
            # 批量取信头，一次往返
            a = ids[0].decode() if isinstance(ids[0], bytes) else str(ids[0])
            b = ids[-1].decode() if isinstance(ids[-1], bytes) else str(ids[-1])
            typ2, hdata = conn.fetch(f"{a}:{b}", "(BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE)])")
            if typ2 != "OK" or not hdata:
                continue
            heads = []
            for part in hdata:
                if not isinstance(part, tuple) or len(part) < 2 or not part[1]:
                    continue
                meta = part[0].decode("utf-8", errors="replace") if isinstance(part[0], bytes) else str(part[0])
                m = re.search(r"(\d+)", meta)
                if not m:
                    continue
                hmsg = BytesParser(policy=policy.default).parsebytes(part[1] or b"")
                heads.append((m.group(1), str(hmsg.get("subject", "")),
                              str(hmsg.get("from", "")), str(hmsg.get("date", ""))))
            heads.sort(key=lambda x: int(x[0]), reverse=True)
            for mid, subject, from_addr, mail_date in heads:
                if cutoff:
                    md = _parse_mail_date(mail_date)
                    if md is not None and md < cutoff:
                        skipped_old += 1
                        continue
                if not _subj_hint(subject):
                    continue
                items.append({
                    "fingerprint": _fingerprint(subject, mail_date, from_addr),
                    "subject": subject, "from": from_addr, "date": mail_date,
                    "folder": folder, "mid": mid,
                })
                if len(items) >= limit:
                    break
            if len(items) >= limit:
                break
        try:
            conn.logout()
        except Exception:
            pass
        return {"status": "ok", "items": items,
                "diag": {"folders_scanned": len(folders), "total_scanned": scanned,
                         "candidates": len(items), "skipped_old": skipped_old,
                         "days_filter": days}}
    except imaplib.IMAP4.error as e:
        return {"status": "error",
                "message": f"收件中途与邮箱服务器断开（网络不稳或服务器超时）：{e}。可缩小时间范围或稍后重试"}
    except OSError as e:
        return {"status": "error", "message": f"网络连接失败/超时：{e}。请检查网络后重试"}
    except Exception as e:
        return {"status": "error", "message": f"收件失败：{e}"}
    finally:
        if conn is not None:
            try:
                conn.shutdown()
            except Exception:
                pass


def _get_pdf_attachment(msg):
    """取邮件里的第一份 PDF 附件 → (pdf_bytes, filename)；无则 (None, '')。"""
    for part in msg.walk():
        fn = part.get_filename() or ""
        if part.get_content_type() != "application/pdf" and not fn.lower().endswith(".pdf"):
            continue
        try:
            pdata = part.get_payload(decode=True) or b""
        except Exception:
            continue
        if pdata.startswith(b"%PDF"):
            return pdata, fn or "附件.pdf"
        if pdata:  # 容错：扩展名对但头不对也收下
            return pdata, fn or "附件.pdf"
    return None, ""


def _extract_pdf_text_from_msg(msg) -> str:
    """抽邮件里的 PDF 附件文字（保额/保费在保单 PDF 里，不在正文）。"""
    pdata, _fn = _get_pdf_attachment(msg)
    if not pdata:
        return ""
    try:
        import tempfile
        import extract as extract_mod
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
            tf.write(pdata)
            tpath = Path(tf.name)
        try:
            return extract_mod.read_text(tpath)
        finally:
            tpath.unlink(missing_ok=True)
    except Exception:
        return ""


def save_mail_pdf(data_dir: Path, pdf_bytes: bytes, fingerprint: str = "") -> str:
    """邮件 PDF 附件落盘。按指纹固定命名：重复下载覆盖同一份，不留孤儿副本。"""
    pdfs = Path(data_dir) / "pdfs"
    pdfs.mkdir(parents=True, exist_ok=True)
    name = f"邮件凭证_{(fingerprint or '')[:32] or 'anon'}.pdf"
    dest = pdfs / name
    dest.write_bytes(pdf_bytes)  # 同封邮件再下载=覆盖，不生成 _2
    return f"pdfs/{name}"


def download_qq_mails(cfg: dict, refs: list, data_dir: Path = None) -> list:
    """阶段2·按需下载：只拉勾选邮件的正文 + PDF 附件（落到 pdfs/）。
    refs=[{folder, mid, subject, date, from}, ...]
    """
    email_addr = (cfg.get("qq_email") or "").strip()
    auth_code = (cfg.get("email_auth_code") or "").strip()
    host = (cfg.get("imap_host") or "imap.qq.com").strip()
    if not email_addr or not auth_code:
        return [{"status": "error", "message": "未配置邮箱授权码"} for _ in refs]
    conn = None
    results = []
    try:
        conn = imaplib.IMAP4_SSL(host, 993, timeout=30)
        conn.login(email_addr, auth_code)
        cur_folder = None
        for ref in refs:
            folder, mid = ref.get("folder") or "INBOX", str(ref.get("mid") or "")
            if not mid:
                results.append({"status": "error", "subject": ref.get("subject", ""),
                                "message": "缺少邮件编号"})
                continue
            try:
                if folder != cur_folder:
                    conn.select(f'"{folder}"', readonly=True)
                    cur_folder = folder
                typ, msg_data = conn.fetch(mid, "(RFC822)")
                if typ != "OK" or not msg_data or not msg_data[0] or not isinstance(msg_data[0], tuple):
                    results.append({"status": "error", "subject": ref.get("subject", ""),
                                    "message": "下载失败（邮件可能已删除或移动）"})
                    continue
                msg = BytesParser(policy=policy.default).parsebytes(msg_data[0][1] or b"")
                subject = str(msg.get("subject", "")) or ref.get("subject", "")
                from_addr = str(msg.get("from", "")) or ref.get("from", "")
                mail_date = str(msg.get("date", "")) or ref.get("date", "")
                body, _att = _extract_body(msg)  # HTML 邮件兜底转纯文本
                pdf_bytes, pdf_name = _get_pdf_attachment(msg)
                pdf_text = ""
                pdf_rel = ""
                fp = _fingerprint(subject, mail_date, from_addr)
                if pdf_bytes:
                    try:
                        import tempfile
                        import extract as extract_mod
                        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                            tf.write(pdf_bytes)
                            tpath = Path(tf.name)
                        try:
                            pdf_text = extract_mod.read_text(tpath)
                        finally:
                            tpath.unlink(missing_ok=True)
                    except Exception:
                        pass
                    if data_dir:
                        try:
                            pdf_rel = save_mail_pdf(data_dir, pdf_bytes, fp)
                        except Exception:
                            pdf_rel = ""
                if pdf_text:
                    body = (body or "").strip() + "\n\n===== 保单PDF附件内容 =====\n" + pdf_text
                if not body.strip() and not pdf_bytes:
                    results.append({"status": "error", "subject": subject,
                                    "message": "邮件正文为空且无 PDF 附件（可能是纯图片/加密邮件）"})
                    continue
                results.append({"status": "ok", "subject": subject, "from": from_addr,
                                "date": mail_date, "text": body or "",
                                "pdf_path": pdf_rel,
                                "fingerprint": fp})
            except Exception as e:
                results.append({"status": "error", "subject": ref.get("subject", ""), "message": str(e)})
        try:
            conn.logout()
        except Exception:
            pass
    except Exception as e:
        for ref in refs:
            results.append({"status": "error", "subject": ref.get("subject", ""),
                            "message": f"连接失败：{e}"})
    finally:
        if conn is not None:
            try:
                conn.shutdown()
            except Exception:
                pass
    return results



def mark_imported(conn, items: list) -> list:
    """给收件列表标记已导过的邮件（指纹查 documents）。"""
    for it in items:
        row = conn.execute(
            "SELECT id FROM documents WHERE doc_type='邮件' AND file_hash=?",
            (it.get("fingerprint"),)).fetchone()
        it["imported"] = bool(row)
    return items
