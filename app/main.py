"""保单系统 · 小管家（纯 Python 标准库，零依赖）
启动：python app/main.py   （或双击桌面「启动保单系统」图标）
浏览免密；编辑（增删改、上传、密码修改）需解锁（F4）。
"""
import base64
import json
import logging
import os
import re
import socket
import sys
import threading
import traceback
import urllib.parse
import webbrowser
from http import cookies as http_cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))
import auth  # noqa: E402
import db  # noqa: E402
import export as export_mod  # noqa: E402
from util import days_to_expiry, is_expired, now_iso, today  # noqa: E402

PROJECT_DIR = APP_DIR.parent
PORT = int(os.environ.get("BXS_PORT", "8520"))
COOKIE_NAME = "bx_sess"
MAX_BODY = 100 * 1024 * 1024      # 请求体上限 100MB
PDF_WARN_SIZE = 20 * 1024 * 1024  # 超 20MB 提示（云端部署需压缩）
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STATUSES = {"生效中", "已满期", "已退保", "被替换"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("baoxian")


def resolve_data_dir() -> Path:
    env = os.environ.get("BXS_DATA_DIR")
    if env:
        return Path(env).expanduser()
    ptr = PROJECT_DIR / "数据目录.txt"
    if ptr.exists():
        line = ptr.read_text(encoding="utf-8").strip()
        if line:
            return Path(line).expanduser()
    return Path.home() / "Documents" / "家庭保单数据"


DATA_DIR = resolve_data_dir()


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def _num(v, field):
    """数字校验：允许空（按 0），不接受非数字/负数。返回 (值, 错误)。"""
    if v in (None, ""):
        return 0.0, None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None, f"{field}必须是数字"
    if f < 0:
        return None, f"{field}不能为负数"
    return f, None


def _date(v, field):
    if not v:
        return "", None
    if not DATE_RE.match(str(v)):
        return None, f"{field}格式应为 YYYY-MM-DD"
    return str(v), None


class Handler(BaseHTTPRequestHandler):
    server_version = "BaoXian/1.0"

    # ---------- helpers ----------
    def _json(self, obj, code=200, token=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if token:
            ck = http_cookies.SimpleCookie()
            ck[COOKIE_NAME] = token
            ck[COOKIE_NAME]["path"] = "/"
            ck[COOKIE_NAME]["httponly"] = True
            self.send_header("Set-Cookie", ck[COOKIE_NAME].OutputString())
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> dict:
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n <= 0:
            return {}
        if n > MAX_BODY:
            raise ValueError("请求体过大")
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def _token(self) -> str:
        raw = self.headers.get("Cookie", "")
        c = http_cookies.SimpleCookie()
        try:
            c.load(raw)
        except http_cookies.CookieError:
            return ""
        return c.get(COOKIE_NAME).value if c.get(COOKIE_NAME) else ""

    def _unlocked(self) -> bool:
        return auth.is_unlocked(self._token())

    def _require_unlock(self) -> bool:
        if self._unlocked():
            return True
        self._json({"error": "需要解锁才能操作"}, 403)
        return False

    def _serve_file(self, path: Path, ctype: str = None, download_name: str = None):
        if not path.exists() or not path.is_file():
            self._json({"error": "文件不存在"}, 404)
            return
        types = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".js": "application/javascript; charset=utf-8", ".pdf": "application/pdf",
                 ".png": "image/png", ".jpg": "image/jpeg"}
        ctype = ctype or types.get(path.suffix.lower(), "application/octet-stream")
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if download_name:
            self.send_header("Content-Disposition",
                             f"attachment; filename*=UTF-8''{urllib.parse.quote(download_name)}")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):  # 访问日志保持安静
        pass

    def _dispatch(self, method):
        """全局异常兜底：任何未捕获异常都返回规范 JSON，不裸奔 500（P2）。"""
        try:
            if method == "GET":
                self._do_get()
            elif method == "POST":
                self._do_post()
            elif method == "DELETE":
                self._do_delete()
        except BrokenPipeError:
            pass
        except Exception:
            log.error("未处理异常 %s %s\n%s", method, self.path, traceback.format_exc())
            try:
                self._json({"error": "系统内部错误，请重试"}, 500)
            except Exception:
                pass

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")

    # ---------- GET ----------
    def _do_get(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/" or path == "/index.html":
            return self._serve_file(APP_DIR / "static" / "index.html")
        if path.startswith("/static/"):
            return self._serve_file(APP_DIR / path.lstrip("/"))
        if path == "/health":
            return self._json({"ok": True})
        if path == "/api/state":
            conn = db.connect(DATA_DIR)
            stats = {
                "persons": conn.execute("SELECT COUNT(*) c FROM persons").fetchone()["c"],
                "policies": conn.execute("SELECT COUNT(*) c FROM policies").fetchone()["c"],
                "documents": conn.execute("SELECT COUNT(*) c FROM documents").fetchone()["c"],
            }
            conn.close()
            return self._json({
                "data_dir": str(DATA_DIR), "has_password": auth.has_password(DATA_DIR),
                "unlocked": self._unlocked(), "today": today(),
                "lan_url": f"http://{lan_ip()}:{PORT}", "stats": stats,
            })
        if path == "/api/members":
            conn = db.connect(DATA_DIR)
            rows = [dict(r) for r in conn.execute("SELECT * FROM persons ORDER BY id")]
            conn.close()
            return self._json({"items": rows})
        if path == "/api/policies":
            conn = db.connect(DATA_DIR)
            rows = []
            for r in conn.execute("SELECT * FROM policies WHERE pending=0 ORDER BY end_date, id"):
                d = dict(r)
                d["expired"] = is_expired(d["end_date"]) if d["end_date"] else False
                d["days_left"] = days_to_expiry(d["end_date"]) if d["end_date"] else None
                rows.append(d)
            conn.close()
            return self._json({"items": rows})
        m = re.fullmatch(r"/api/documents/(\d+)", path)
        if m:
            conn = db.connect(DATA_DIR)
            row = conn.execute("SELECT file_path FROM documents WHERE id=?", (int(m.group(1)),)).fetchone()
            conn.close()
            if not row:
                return self._json({"error": "不存在"}, 404)
            return self._serve_file(DATA_DIR / row["file_path"])
        if path == "/api/export":
            out = export_mod.export_zip(DATA_DIR)
            return self._serve_file(out, "application/zip", download_name=out.name)
        self._json({"error": "未找到"}, 404)

    # ---------- POST ----------
    def _do_post(self):
        path = urllib.parse.urlparse(self.path).path
        body = self._read_body()

        if path == "/api/setup":  # 首次设置密码
            if auth.has_password(DATA_DIR):
                return self._json({"error": "已设置过密码"}, 400)
            pw = (body.get("password") or "").strip()
            if not pw:
                return self._json({"error": "密码不能为空"}, 400)
            auth.set_password(DATA_DIR, pw)
            token = auth.create_session()
            self._json({"ok": True, "unlocked": True}, 200, token)
            return

        if path == "/api/unlock":
            pw = body.get("password") or ""
            if auth.verify_password(DATA_DIR, pw):
                token = auth.create_session()
                return self._json({"ok": True}, 200, token)
            return self._json({"error": "密码错误"}, 403)

        if path == "/api/lock":
            auth.drop_session(self._token())
            return self._json({"ok": True})

        if path == "/api/password":
            if not self._require_unlock():
                return
            if not auth.verify_password(DATA_DIR, body.get("old") or ""):
                return self._json({"error": "原密码错误"}, 403)
            new = (body.get("new") or "").strip()
            if not new:
                return self._json({"error": "新密码不能为空"}, 400)
            auth.set_password(DATA_DIR, new, keep_token=self._token())  # 当前会话保留，其他吊销
            return self._json({"ok": True})

        if path == "/api/password/clear":  # 清空密码（转给别人时用）
            if not self._require_unlock():
                return
            auth.clear_password(DATA_DIR)
            return self._json({"ok": True})

        if path == "/api/members":
            if not self._require_unlock():
                return
            name = (body.get("name") or "").strip()
            if not name:
                return self._json({"error": "姓名不能为空"}, 400)
            if len(name) > 50:
                return self._json({"error": "姓名过长"}, 400)
            conn = db.connect(DATA_DIR)
            cur = conn.execute(
                "INSERT INTO persons(name, role, note) VALUES(?,?,?)",
                (name, (body.get("role") or "")[:50], (body.get("note") or "")[:200]))
            conn.commit()
            new_id = cur.lastrowid
            conn.close()
            return self._json({"ok": True, "id": new_id})

        m = re.fullmatch(r"/api/members/(\d+)", path)
        if m:
            if not self._require_unlock():
                return
            name = (body.get("name") or "").strip()
            if not name:
                return self._json({"error": "姓名不能为空"}, 400)
            conn = db.connect(DATA_DIR)
            conn.execute("UPDATE persons SET name=?, role=?, note=? WHERE id=?",
                         (name[:50], (body.get("role") or "")[:50], (body.get("note") or "")[:200], int(m.group(1))))
            conn.commit()
            conn.close()
            return self._json({"ok": True})

        if path == "/api/policies":
            if not self._require_unlock():
                return
            fields, err = self._validate_policy(body)
            if err:
                return self._json({"error": err}, 400)
            conn = db.connect(DATA_DIR)
            cur = conn.execute(
                """INSERT INTO policies(person_id, policyholder, insurer, product_name,
                   insurance_type, is_short, policy_no, sum_insured, premium, payment_method,
                   start_date, end_date, status, source, pending, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (fields["person_id"], fields["policyholder"], fields["insurer"],
                 fields["product_name"], fields["insurance_type"], fields["is_short"],
                 fields["policy_no"], fields["sum_insured"], fields["premium"],
                 fields["payment_method"], fields["start_date"], fields["end_date"],
                 fields["status"], body.get("source", "人工"), 0, now_iso()))
            conn.commit()
            new_id = cur.lastrowid
            conn.close()
            return self._json({"ok": True, "id": new_id})

        m = re.fullmatch(r"/api/policies/(\d+)", path)
        if m:
            if not self._require_unlock():
                return
            fields, err = self._validate_policy(body)
            if err:
                return self._json({"error": err}, 400)
            conn = db.connect(DATA_DIR)
            conn.execute(
                """UPDATE policies SET person_id=?, policyholder=?, insurer=?, product_name=?,
                   insurance_type=?, is_short=?, policy_no=?, sum_insured=?, premium=?,
                   payment_method=?, start_date=?, end_date=?, status=? WHERE id=?""",
                (fields["person_id"], fields["policyholder"], fields["insurer"],
                 fields["product_name"], fields["insurance_type"], fields["is_short"],
                 fields["policy_no"], fields["sum_insured"], fields["premium"],
                 fields["payment_method"], fields["start_date"], fields["end_date"],
                 fields["status"], int(m.group(1))))
            conn.commit()
            conn.close()
            return self._json({"ok": True})

        if path == "/api/upload":
            if not self._require_unlock():
                return
            filename = (body.get("filename") or "凭证.pdf").strip().replace("\\", "/").split("/")[-1]
            if not filename.lower().endswith(".pdf"):
                return self._json({"error": "只支持 PDF 文件"}, 400)
            try:
                data = base64.b64decode(body.get("data_base64") or "")
            except Exception:
                return self._json({"error": "文件内容无法解析"}, 400)
            if not data:
                return self._json({"error": "文件为空"}, 400)
            if len(data) > MAX_BODY:
                return self._json({"error": "文件超过 100MB，请压缩后再传"}, 400)
            rel = Path("pdfs") / f"{today().replace('-', '')}_{filename}"
            (DATA_DIR / rel).parent.mkdir(parents=True, exist_ok=True)
            (DATA_DIR / rel).write_bytes(data)
            conn = db.connect(DATA_DIR)
            cur = conn.execute(
                "INSERT INTO documents(policy_id, file_path, doc_type, uploaded_at) VALUES(?,?,?,?)",
                (body.get("policy_id"), str(rel).replace("\\", "/"), body.get("doc_type", "正本"), now_iso()))
            conn.commit()
            new_id = cur.lastrowid
            conn.close()
            resp = {"ok": True, "id": new_id}
            if len(data) > PDF_WARN_SIZE:
                resp["warning"] = "文件大于 20MB，本地可用；将来部署云端建议先压缩"
            return self._json(resp)

        self._json({"error": "未找到"}, 404)

    def _do_delete(self):
        path = urllib.parse.urlparse(self.path).path
        m = re.fullmatch(r"/api/members/(\d+)", path)
        if m:
            if not self._require_unlock():
                return
            mid = int(m.group(1))
            conn = db.connect(DATA_DIR)
            n = conn.execute("SELECT COUNT(*) c FROM policies WHERE person_id=?", (mid,)).fetchone()["c"]
            if n > 0:
                conn.close()
                return self._json({"error": f"该成员还有 {n} 张保单，请先处理保单再删除"}, 400)
            conn.execute("DELETE FROM persons WHERE id=?", (mid,))
            conn.commit()
            conn.close()
            return self._json({"ok": True})
        m = re.fullmatch(r"/api/policies/(\d+)", path)
        if m:
            if not self._require_unlock():
                return
            pid = int(m.group(1))
            conn = db.connect(DATA_DIR)
            docs = conn.execute("SELECT file_path FROM documents WHERE policy_id=?", (pid,)).fetchall()
            conn.execute("DELETE FROM documents WHERE policy_id=?", (pid,))
            conn.execute("DELETE FROM policies WHERE id=?", (pid,))
            conn.commit()
            conn.close()
            for d in docs:  # 级联清理凭证文件，不留孤儿
                try:
                    (DATA_DIR / d["file_path"]).unlink(missing_ok=True)
                except OSError as e:
                    log.warning("凭证文件删除失败 %s: %s", d["file_path"], e)
            return self._json({"ok": True})
        self._json({"error": "未找到"}, 404)

    def _validate_policy(self, body):
        """边界校验（P2）：日期格式、金额非负、状态枚举。返回 (fields, err)."""
        start, err = _date(body.get("start_date"), "生效日")
        if err:
            return None, err
        end, err = _date(body.get("end_date"), "到期日")
        if err:
            return None, err
        if start and end and end < start:
            return None, "到期日不能早于生效日"
        sum_insured, err = _num(body.get("sum_insured"), "保额")
        if err:
            return None, err
        premium, err = _num(body.get("premium"), "保费")
        if err:
            return None, err
        status = body.get("status") or "生效中"
        if status not in STATUSES:
            return None, f"状态只能是：{'/'.join(sorted(STATUSES))}"
        try:
            is_short = int(body.get("is_short", 1))
        except (TypeError, ValueError):
            return None, "短险标志只能是 0 或 1"
        if is_short not in (0, 1):
            return None, "短险标志只能是 0 或 1"
        person_id = body.get("person_id")
        if person_id in ("", None):
            person_id = None
        else:
            try:
                person_id = int(person_id)
            except (TypeError, ValueError):
                return None, "成员编号只能是数字"
        return {
            "person_id": person_id,
            "policyholder": (body.get("policyholder") or "")[:50],
            "insurer": (body.get("insurer") or "")[:100],
            "product_name": (body.get("product_name") or "").strip()[:100],
            "insurance_type": (body.get("insurance_type") or "")[:20],
            "is_short": is_short,
            "policy_no": (body.get("policy_no") or "")[:50],
            "sum_insured": sum_insured,
            "premium": premium,
            "payment_method": (body.get("payment_method") or "")[:20],
            "start_date": start,
            "end_date": end,
            "status": status,
        }, None


def main():
    db.init(DATA_DIR)
    if not (PROJECT_DIR / "数据目录.txt").exists():
        (PROJECT_DIR / "数据目录.txt").write_text(str(DATA_DIR), encoding="utf-8")
    httpd = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    url = f"http://localhost:{PORT}"
    print(f"[保单系统] 数据目录: {DATA_DIR}")
    print(f"[保单系统] 本机打开: {url}")
    print(f"[保单系统] 手机访问: http://{lan_ip()}:{PORT}  (同一 WiFi)")
    if os.environ.get("BXS_NO_OPEN") != "1":
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[保单系统] 已关闭")


if __name__ == "__main__":
    main()
