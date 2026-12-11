"""保单系统 · 小管家（纯 Python 标准库，零依赖）
启动：python app/main.py   （或双击项目里的「启动保单系统.bat」）
浏览免密；编辑（增删改、上传、密码修改）需解锁（F4）。
"""
import base64
import json
import os
import re
import socket
import sys
import threading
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

    def _serve_file(self, path: Path, ctype: str = None):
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
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):  # 安静点
        pass

    # ---------- GET ----------
    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/" or path == "/index.html":
            return self._serve_file(APP_DIR / "static" / "index.html")
        if path.startswith("/static/"):
            return self._serve_file(APP_DIR / path.lstrip("/"))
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
            return self._serve_file(out, "application/zip")
        self._json({"error": "未找到"}, 404)

    # ---------- POST ----------
    def do_POST(self):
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
            auth.set_password(DATA_DIR, new)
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
            conn = db.connect(DATA_DIR)
            cur = conn.execute(
                "INSERT INTO persons(name, role, note) VALUES(?,?,?)",
                (name, body.get("role", ""), body.get("note", "")))
            conn.commit()
            new_id = cur.lastrowid
            conn.close()
            return self._json({"ok": True, "id": new_id})

        m = re.fullmatch(r"/api/members/(\d+)", path)
        if m:
            if not self._require_unlock():
                return
            conn = db.connect(DATA_DIR)
            conn.execute("UPDATE persons SET name=?, role=?, note=? WHERE id=?",
                         ((body.get("name") or "").strip(), body.get("role", ""),
                          body.get("note", ""), int(m.group(1))))
            conn.commit()
            conn.close()
            return self._json({"ok": True})

        if path == "/api/policies":
            if not self._require_unlock():
                return
            conn = db.connect(DATA_DIR)
            cur = conn.execute(
                """INSERT INTO policies(person_id, policyholder, insurer, product_name,
                   insurance_type, is_short, policy_no, sum_insured, premium, payment_method,
                   start_date, end_date, status, source, pending, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (body.get("person_id"), body.get("policyholder", ""), body.get("insurer", ""),
                 (body.get("product_name") or "").strip(), body.get("insurance_type", ""),
                 int(body.get("is_short", 1)), body.get("policy_no", ""),
                 float(body.get("sum_insured") or 0), float(body.get("premium") or 0),
                 body.get("payment_method", ""), body.get("start_date", ""),
                 body.get("end_date", ""), body.get("status", "生效中"),
                 body.get("source", "人工"), 0, now_iso()))
            conn.commit()
            new_id = cur.lastrowid
            conn.close()
            return self._json({"ok": True, "id": new_id})

        m = re.fullmatch(r"/api/policies/(\d+)", path)
        if m:
            if not self._require_unlock():
                return
            conn = db.connect(DATA_DIR)
            conn.execute(
                """UPDATE policies SET person_id=?, policyholder=?, insurer=?, product_name=?,
                   insurance_type=?, is_short=?, policy_no=?, sum_insured=?, premium=?,
                   payment_method=?, start_date=?, end_date=?, status=? WHERE id=?""",
                (body.get("person_id"), body.get("policyholder", ""), body.get("insurer", ""),
                 body.get("product_name", ""), body.get("insurance_type", ""),
                 int(body.get("is_short", 1)), body.get("policy_no", ""),
                 float(body.get("sum_insured") or 0), float(body.get("premium") or 0),
                 body.get("payment_method", ""), body.get("start_date", ""),
                 body.get("end_date", ""), body.get("status", "生效中"), int(m.group(1))))
            conn.commit()
            conn.close()
            return self._json({"ok": True})

        if path == "/api/upload":
            if not self._require_unlock():
                return
            filename = (body.get("filename") or "凭证.pdf").strip().replace("\\", "/").split("/")[-1]
            data = base64.b64decode(body.get("data_base64") or "")
            if not data:
                return self._json({"error": "文件为空"}, 400)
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
            return self._json({"ok": True, "id": new_id})

        m = re.fullmatch(r"/api/(members|policies)/(\d+)/delete", path)
        if m:
            if not self._require_unlock():
                return
            table = "persons" if m.group(1) == "members" else "policies"
            conn = db.connect(DATA_DIR)
            conn.execute(f"DELETE FROM {table} WHERE id=?", (int(m.group(2)),))
            conn.commit()
            conn.close()
            return self._json({"ok": True})

        self._json({"error": "未找到"}, 404)

    def do_DELETE(self):
        path = urllib.parse.urlparse(self.path).path
        m = re.fullmatch(r"/api/(members|policies)/(\d+)", path)
        if m:
            if not self._require_unlock():
                return
            table = "persons" if m.group(1) == "members" else "policies"
            conn = db.connect(DATA_DIR)
            conn.execute(f"DELETE FROM {table} WHERE id=?", (int(m.group(2)),))
            conn.commit()
            conn.close()
            return self._json({"ok": True})
        self._json({"error": "未找到"}, 404)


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
