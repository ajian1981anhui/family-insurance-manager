"""保单系统 · 小管家（纯 Python 标准库，零依赖）
启动：python app/main.py   （或双击桌面「启动保单系统」图标）
浏览免密；编辑（增删改、上传、密码修改）需解锁（F4）。
"""
import base64
import hashlib
import json
import logging
import os
import re
import socket
import sys
import tempfile
import threading
import traceback
import urllib.parse
import webbrowser
from http import cookies as http_cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if getattr(sys, "frozen", False):  # PyInstaller 打包后 static 在 _MEIPASS
    APP_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
else:
    APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))
import archive  # noqa: E402  # 11 凭证命名联动
import auth  # noqa: E402
import db  # noqa: E402
import export as export_mod  # noqa: E402
import extract as extract_mod  # noqa: E402
import overview as overview_mod  # noqa: E402  # 03 全家总览
import expiry as expiry_mod  # noqa: E402  # 04 到期看板
import email_import as email_mod  # noqa: E402  # 05 邮件导保单
import validate  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

from util import TZ_BEIJING, archive_name, data_health_warning, days_to_expiry, is_expired, now_iso, today  # noqa: E402

PROJECT_DIR = APP_DIR.parent
PORT = int(os.environ.get("BXS_PORT", "8520"))
COOKIE_NAME = "bx_sess"
MAX_BODY = 100 * 1024 * 1024      # 请求体上限 100MB
IMPORT_MAX = 512 * 1024 * 1024    # 换机导入 zip 上限 512MB（完整包含全部凭证 PDF）
PDF_WARN_SIZE = 20 * 1024 * 1024  # 超 20MB 提示（云端部署需压缩）

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("baoxian")


def _expand_dir(s: str) -> Path:
    """展开 %USERPROFILE% 等环境变量 + ~。Path.expanduser 不认 %VAR%，必须先 expandvars。"""
    return Path(os.path.expandvars((s or "").strip())).expanduser()


def resolve_data_dir() -> Path:
    env = os.environ.get("BXS_DATA_DIR")
    if env:
        return _expand_dir(env)
    ptr = PROJECT_DIR / "数据目录.txt"
    if ptr.exists():
        line = ptr.read_text(encoding="utf-8").strip()
        if line:
            p = _expand_dir(line)
            # 若解析后仍是相对路径，落到文档目录，避免在项目里生成数据
            if not p.is_absolute():
                return Path.home() / "Documents" / "家庭保单数据"
            return p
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


def _same_val(a, b) -> bool:
    """比较字段值是否真变了：字符串'2300' 与数字 2300.0 视为相同（防类型误判）。"""
    if (a in (None, "")) and (b in (None, "")):
        return True
    if str(a) == str(b):
        return True
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


def _opt_num(v):
    """金额/保额：AI 没识别到就存 NULL，不硬写 0（0 会被当成'真没保额'）。"""
    if v in (None, "", "null", "None"):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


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
            ck[COOKIE_NAME]["samesite"] = "Lax"  # 2026-12-21 修：Strict 会导致 F5 刷新丢会话，Lax 兼顾防 CSRF 与刷新保持登录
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

    def _read_raw(self, limit: int) -> bytes:
        """原始字节上传（换机导入的 zip）。limit 单独放宽，不走 JSON 通道。"""
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n <= 0:
            return b""
        if n > limit:
            raise ValueError(f"文件过大（上限 {limit // 1024 // 1024}MB）")
        return self.rfile.read(n)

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

    @staticmethod
    def _log_op(conn, policy_id, action, detail=""):
        conn.execute("INSERT INTO op_logs(policy_id, action, detail, created_at) VALUES(?,?,?,?)",
                     (policy_id, action, detail, now_iso()))

    def _require_unlock(self) -> bool:
        if not auth.has_password(DATA_DIR) or self._unlocked():  # 15：未设密码=没上锁，放行
            return True
        self._json({"error": "需要解锁才能操作"}, 403)
        return False

    def _is_local(self) -> bool:
        ip = self.client_address[0]
        return ip in ("127.0.0.1", "::1") or ip.startswith("::ffff:127.0.0.1") or ip == "localhost"

    def _require_view(self) -> bool:
        """2026-12-21 用户定：有密码且未解锁=一律不可看（不管本机/远程）。"""
        if self._unlocked() or not auth.has_password(DATA_DIR):
            return True
        self._json({"error": "请先解锁查看数据"}, 403)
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
        if path.suffix.lower() in (".html", ".js", ".css"):
            self.send_header("Cache-Control", "no-store, must-revalidate")  # 2026-12-21：防止浏览器缓存旧 JS 导致修复无效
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
        if path.startswith("/static/"):  # H1(15) 防路径穿越：解析后必须仍在 static 根内
            target = (APP_DIR / path.lstrip("/")).resolve()
            root = (APP_DIR / "static").resolve()
            if not str(target).startswith(str(root) + os.sep) and target != root:
                return self._json({"error": "非法路径"}, 403)
            return self._serve_file(target)
        if path == "/health":
            return self._json({"ok": True})
        if path == "/api/state":
            conn = db.connect(DATA_DIR)
            stats = {
                "persons": conn.execute("SELECT COUNT(*) c FROM persons").fetchone()["c"],
                "policies": conn.execute("SELECT COUNT(*) c FROM policies WHERE deleted_at IS NULL").fetchone()["c"],
                "documents": conn.execute("SELECT COUNT(*) c FROM documents").fetchone()["c"],
            }
            conn.close()
            out = {
                "data_dir": str(DATA_DIR), "has_password": auth.has_password(DATA_DIR),
                "unlocked": self._unlocked(), "today": today(),
                "lan_url": f"http://{lan_ip()}:{PORT}", "stats": stats,
                "health_warning": data_health_warning(DATA_DIR),
            }
            if auth.has_password(DATA_DIR) and not self._unlocked():  # 有密码且未解锁=不漏任何数据
                out.pop("stats", None)
                out.pop("data_dir", None)
            return self._json(out)
        if path == "/api/members":
            if not self._require_view():  # H2-②(15) 远程浏览需解锁
                return
            conn = db.connect(DATA_DIR)
            rows = [dict(r) for r in conn.execute("SELECT * FROM persons ORDER BY id")]
            conn.close()
            return self._json({"items": rows})
        if path == "/api/policies/trash":  # 12 回收站（惰性清理超 30 天）
            if not self._require_view():  # H2-②(15) 远程浏览需解锁
                return
            conn = db.connect(DATA_DIR)
            cutoff = (datetime.now(TZ_BEIJING) - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
            for r in conn.execute("SELECT id FROM policies WHERE deleted_at IS NOT NULL AND deleted_at < ?",
                                  (cutoff,)).fetchall():
                self._purge_policy(conn, r["id"])
            items = []
            for r in conn.execute(
                    "SELECT id, product_name, insured_name, insurance_type, deleted_at FROM policies"
                    " WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC"):
                d = dict(r)
                try:
                    gone = datetime.strptime(d["deleted_at"], "%Y-%m-%d %H:%M:%S")
                    d["days_left"] = 30 - (datetime.now(TZ_BEIJING).replace(tzinfo=None) - gone).days
                except (ValueError, TypeError):
                    d["days_left"] = None
                items.append(d)
            conn.commit()
            conn.close()
            return self._json({"items": items})
        if path == "/api/policies":
            if not self._require_view():  # H2-②(15) 远程浏览需解锁
                return
            conn = db.connect(DATA_DIR)
            rows = []
            for r in conn.execute("SELECT * FROM policies WHERE pending=0 AND deleted_at IS NULL ORDER BY end_date, id"):
                d = dict(r)
                d["expired"] = is_expired(d["end_date"]) if d["end_date"] else False
                d["days_left"] = days_to_expiry(d["end_date"]) if d["end_date"] else None
                d["documents"] = [dict(x) for x in conn.execute(
                    "SELECT id, file_path, doc_type FROM documents WHERE policy_id=?", (r["id"],))]
                rows.append(d)
            conn.close()
            return self._json({"items": rows})
        if path == "/api/settings/email":  # 05 QQ 邮件收件配置（授权码只进不出；host 按域名自动识别）
            cfg = auth.load_config(DATA_DIR)
            email_addr = cfg.get("qq_email", "")
            detected = email_mod.detect_imap_host(email_addr)
            host = cfg.get("imap_host", "imap.qq.com")
            return self._json({"qq_email": email_addr,
                               "imap_host": host,
                               "detected_host": detected,
                               "host_auto": bool(detected),
                               "has_auth": bool(cfg.get("email_auth_code"))})
        if path == "/api/expiry":  # 04 到期看板（7/30/远期/待续保/历史）
            if not self._require_view():
                return
            conn = db.connect(DATA_DIR)
            data = expiry_mod.build_expiry(conn)
            conn.close()
            return self._json(data)
        if path == "/api/op-logs":  # 04 操作留痕（永久保留，三问3）
            if not self._require_view():
                return
            conn = db.connect(DATA_DIR)
            items = [dict(r) for r in conn.execute(
                "SELECT * FROM op_logs ORDER BY id DESC LIMIT 100")]
            conn.close()
            return self._json({"items": items})
        if path == "/api/overview":  # 03 全家总览：矩阵+汇总+公司清单
            if not self._require_view():
                return
            conn = db.connect(DATA_DIR)
            data = overview_mod.build_overview(conn)
            conn.close()
            return self._json(data)
        if path == "/api/overview/policies":  # 03 三向查询（人/险种/公司，历史折叠）
            if not self._require_view():
                return
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            g = lambda k: (q.get(k) or [None])[0]
            conn = db.connect(DATA_DIR)
            data = overview_mod.query_policies(conn, person_id=g("person_id"),
                                               ins_type=g("type"), company=g("company"))
            conn.close()
            return self._json(data)
        if path == "/api/pending":  # 待确认队列（F3）
            if not self._require_view():  # H2-②(15) 远程浏览需解锁
                return

            conn = db.connect(DATA_DIR)
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM policies WHERE pending=1 AND deleted_at IS NULL ORDER BY created_at DESC")]
            for r in rows:
                docs = conn.execute(
                    "SELECT id, file_path, doc_type, extract_status FROM documents WHERE policy_id=?",
                    (r["id"],)).fetchall()
                r["documents"] = [dict(x) for x in docs]
            conn.close()
            return self._json({"items": rows})
        if path == "/api/settings/ai":  # 09 多模型：渠道+任务槽，Key 永不回显
            if not self._require_view():  # H2-②(15) 远程浏览需解锁
                return

            cfg = extract_mod.migrate_config(auth.load_config(DATA_DIR))
            profs = [{"id": p.get("id"), "name": p.get("name"), "base_url": p.get("base_url"),
                      "models": p.get("models") or [], "has_key": bool(p.get("llm_key"))}
                     for p in cfg.get("llm_profiles", [])]
            return self._json({"profiles": profs, "tasks": cfg.get("llm_tasks", {})})
        if path == "/api/documents/unlinked":  # P1 无主凭证（识别失败/待挂接）
            if not self._require_view():  # H2-②(15) 远程浏览需解锁
                return

            conn = db.connect(DATA_DIR)
            rows = [dict(r) for r in conn.execute(
                "SELECT id, file_path, doc_type, extract_status, uploaded_at FROM documents"
                " WHERE policy_id IS NULL ORDER BY uploaded_at DESC")]
            conn.close()
            for r in rows:
                r["filename"] = Path(r["file_path"]).name
            return self._json({"items": rows})
        m = re.fullmatch(r"/api/documents/(\d+)", path)
        if m:
            if not self._require_view():  # H2-②(15) 远程浏览需解锁
                return
            conn = db.connect(DATA_DIR)
            doc_id = int(m.group(1))
            rel = archive.heal_doc(conn, DATA_DIR, doc_id)  # 11 断链自愈（规范名→前缀→哈希三级找回）
            conn.commit()
            row = conn.execute("SELECT file_path FROM documents WHERE id=?", (doc_id,)).fetchone()
            conn.close()
            if not row:
                return self._json({"error": "不存在"}, 404)
            if not rel:
                return self._json({"error": "凭证文件不存在（可能被移动或改名后无法识别）"}, 404)
            target = (DATA_DIR / rel).resolve()  # H1(15) 穿越防护
            if not str(target).startswith(str(DATA_DIR.resolve()) + os.sep):
                return self._json({"error": "非法路径"}, 403)
            return self._serve_file(target)
        if path == "/api/export":  # 下载到电脑：只走浏览器下载，不写 backups\
            if not self._require_unlock():  # 15：整库下载属敏感操作，一律先解锁
                return
            tmp = Path(tempfile.gettempdir()) / \
                f"保单备份_{now_iso().replace('-', '').replace(' ', '_').replace(':', '')}.zip"
            out = export_mod.export_zip(DATA_DIR, out=tmp)
            try:
                return self._serve_file(out, "application/zip", download_name=out.name)
            finally:
                try:
                    out.unlink()
                except OSError:
                    pass
        if path == "/api/export/full/download":  # 完整迁移包下载（换机搬家用）
            if not self._require_unlock():
                return
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            with_config = q.get("with_config", ["0"])[0] == "1"
            stamp = now_iso().replace("-", "").replace(" ", "_").replace(":", "")
            tmp = Path(tempfile.gettempdir()) / f"保单完整包_{stamp}.zip"
            out = export_mod.export_full_zip(DATA_DIR, out=tmp, include_config=with_config)
            try:
                return self._serve_file(out, "application/zip", download_name=out.name)
            finally:
                try:
                    out.unlink()
                except OSError:
                    pass
        self._json({"error": "未找到"}, 404)

    # ---------- POST ----------
    def _do_post(self):
        path = urllib.parse.urlparse(self.path).path

        if path == "/api/import/preview":  # 换机导入·原始 zip 上传（不走 JSON 通道）
            if not self._require_unlock():
                return
            try:
                raw = self._read_raw(IMPORT_MAX)
            except ValueError as e:
                return self._json({"error": str(e)}, 413)
            if not raw:
                return self._json({"error": "请先选择备份 zip 文件"}, 400)
            tmp_dir = DATA_DIR / ".import_tmp"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            pend = tmp_dir / "pending.zip"
            pend.write_bytes(raw)
            info = export_mod.preview_zip(pend)
            if not info.get("ok"):
                pend.unlink(missing_ok=True)  # 坏包不留
            return self._json(info)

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
            key = self.client_address[0]
            locked = auth.rate_check(key)  # H3(15) 限速
            if locked:
                return self._json({"error": locked}, 429)
            pw = body.get("password") or ""
            if auth.verify_password(DATA_DIR, pw):
                auth.rate_reset(key)
                token = auth.create_session()
                return self._json({"ok": True}, 200, token)
            auth.rate_fail(key)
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
            fields, err = validate.validate_policy(body)
            if err:
                return self._json({"error": err}, 400)
            conn = db.connect(DATA_DIR)
            cur = conn.execute(
                """INSERT INTO policies(person_id, policyholder, insurer, product_name,
                   insurance_type, is_short, policy_no, sum_insured, premium, payment_method,
                   start_date, end_date, status, replaces_id, source, pending, field_sources,
                   insured_name, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (fields["person_id"], fields["policyholder"], fields["insurer"],
                 fields["product_name"], fields["insurance_type"], fields["is_short"],
                 fields["policy_no"], fields["sum_insured"], fields["premium"],
                 fields["payment_method"], fields["start_date"], fields["end_date"],
                 fields["status"], fields["replaces_id"], body.get("source", "人工"), 0,
                 json.dumps({k: "人工" for k in ("product_name", "premium", "start_date", "end_date")}),
                 fields["insured_name"], now_iso()))
            new_id = cur.lastrowid
            suggest = self._suggest_replace(conn, fields, exclude_id=new_id)
            conn.commit()
            conn.close()
            resp = {"ok": True, "id": new_id}
            if suggest:
                resp["suggest_replace"] = suggest  # F11 疑似续保，人工决定是否关联
            return self._json(resp)

        if path == "/api/policies/reorder":  # 10 手动排序：一次性提交整表顺序
            if not self._require_unlock():
                return
            order = body.get("order") or []
            if not isinstance(order, list):
                return self._json({"error": "order 必须是 id 列表"}, 400)
            try:
                ids = [int(pid) for pid in order]  # 坏 id 一律 400，不打成 500
            except (TypeError, ValueError):
                return self._json({"error": "order 里有非法 id（必须是数字）"}, 400)
            conn = db.connect(DATA_DIR)
            for i, pid in enumerate(ids):
                conn.execute("UPDATE policies SET sort_order=? WHERE id=?", (i, pid))
            conn.commit()
            conn.close()
            return self._json({"ok": True})

        m = re.fullmatch(r"/api/policies/(\d+)/trash", path)  # 12 软删除进回收站
        if m:
            if not self._require_unlock():
                return
            pid = int(m.group(1))
            conn = db.connect(DATA_DIR)
            if body.get("keep_docs"):
                conn.execute("UPDATE documents SET policy_id=NULL WHERE policy_id=?", (pid,))
            else:
                archive.move_docs(conn, DATA_DIR, pid, to_trash=True)  # 12-B 一起删=文件搬 trash\
            conn.execute("UPDATE policies SET deleted_at=? WHERE id=?", (now_iso(), pid))
            conn.commit()
            conn.close()
            return self._json({"ok": True})

        m = re.fullmatch(r"/api/policies/(\d+)/restore", path)  # 12 从回收站恢复
        if m:
            if not self._require_unlock():
                return
            pid = int(m.group(1))
            conn = db.connect(DATA_DIR)
            conn.execute("UPDATE policies SET deleted_at=NULL WHERE id=?", (pid,))
            archive.move_docs(conn, DATA_DIR, pid, to_trash=False)  # 12-B 文件搬回 pdfs\
            conn.commit()
            conn.close()
            return self._json({"ok": True})

        if path == "/api/policies/trash-batch":  # 12 批量软删
            if not self._require_unlock():
                return
            ids = body.get("ids") or []
            if not isinstance(ids, list):
                return self._json({"error": "ids 必须是 id 列表"}, 400)
            try:
                ids = [int(pid) for pid in ids]  # 坏 id 一律 400，不打成 500
            except (TypeError, ValueError):
                return self._json({"error": "ids 里有非法 id（必须是数字）"}, 400)
            conn = db.connect(DATA_DIR)
            for pid in ids:
                if body.get("keep_docs"):
                    conn.execute("UPDATE documents SET policy_id=NULL WHERE policy_id=?", (pid,))
                else:
                    archive.move_docs(conn, DATA_DIR, pid, to_trash=True)
                conn.execute("UPDATE policies SET deleted_at=? WHERE id=?", (now_iso(), pid))
            conn.commit()
            conn.close()
            return self._json({"ok": True})

        if path == "/api/email/fetch":  # 兼容旧接口：等价于 scan（只扫标题，不下载正文）
            if not self._require_unlock():
                return
            cfg = auth.load_config(DATA_DIR)
            lim, days = 50, 30
            if body:
                try:
                    lim = int(body.get("limit") or 50)
                    days = int(body.get("days") or 30)
                except (TypeError, ValueError):
                    pass
            result = email_mod.scan_qq_imap(cfg, limit=lim, days=days)
            if result.get("status") == "ok":
                conn = db.connect(DATA_DIR)
                result["items"] = email_mod.mark_imported(conn, result.get("items", []))
                conn.close()
            return self._json(result)
        if path == "/api/email/scan":  # 阶段1：只扫标题列表，不下载正文
            if not self._require_unlock():
                return
            cfg = auth.load_config(DATA_DIR)
            lim, days = 50, 30
            if body:
                try:
                    lim = int(body.get("limit") or 50)
                    days = int(body.get("days") or 30)
                except (TypeError, ValueError):
                    pass
            result = email_mod.scan_qq_imap(cfg, limit=lim, days=days)
            if result.get("status") == "ok":
                conn = db.connect(DATA_DIR)
                result["items"] = email_mod.mark_imported(conn, result.get("items", []))
                conn.close()
            return self._json(result)
        if path == "/api/email/download":  # 阶段2：只下载勾选邮件全文+PDF附件
            if not self._require_unlock():
                return
            refs = body.get("refs") or []
            if not isinstance(refs, list) or not refs:
                return self._json({"error": "请先勾选要下载的邮件"}, 400)
            if len(refs) > 50:
                return self._json({"error": "一次最多下载 50 封"}, 400)
            cfg = auth.load_config(DATA_DIR)
            results = email_mod.download_qq_mails(cfg, refs, data_dir=DATA_DIR)
            return self._json({"items": results})
        if path == "/api/email/parse":  # 05 邮件解析（粘贴/截图/收件勾选）→ 待确认
            if not self._require_unlock():
                return
            cfg = auth.load_config(DATA_DIR)
            text = body.get("text") or ""
            subject = body.get("subject") or ""
            date = body.get("date") or ""
            from_addr = body.get("from") or ""
            image_b64 = body.get("image_base64")
            # 勾选下载后明确导入 = 用户意图，一律放行（不拦"已导过"）
            explicit = bool(body.get("force") or body.get("pdf_path"))
            fp = email_mod._fingerprint(subject, date, from_addr)
            conn = db.connect(DATA_DIR)
            if not explicit and email_mod.already_imported(conn, fp):
                conn.close()
                return self._json({"status": "duplicate", "duplicate": True,
                                   "message": "该邮件已导过（主题+日期+发件人相同）"})
            result = email_mod.parse_email_text(text, cfg, subject, date, from_addr, image_b64)
            if result.get("status") != "ok":
                conn.close()
                return self._json(result)
            if body.get("dry_run"):
                # 预览模式：只返回解析字段，不建记录不存档
                conn.close()
                return self._json({"status": "ok", "fields": result.get("fields", {}), "source": "邮件",
                                   "fingerprint": fp, "dry_run": True})
            fields = result["fields"]
            # 凭证：优先挂邮件 PDF 附件；没有才存邮件原文 .eml
            rel = (body.get("pdf_path") or "").strip()
            if rel and not rel.replace("\\", "/").startswith("pdfs/"):
                rel = ""
            if rel and not (DATA_DIR / rel).exists():
                rel = ""
            if not rel:
                rel = email_mod.archive_email(DATA_DIR, fp, subject, text or "(截图邮件)", from_addr, date)
            link_to = body.get("link_to")
            if link_to:
                conn.execute(
                    "INSERT INTO documents(policy_id, file_path, doc_type, uploaded_at, file_hash, extract_status)"
                    " VALUES(?,?,?,?,?,'已提取')",
                    (int(link_to), rel, "邮件", now_iso(), fp))
                conn.commit()
                conn.close()
                return self._json({"status": "ok", "fields": fields, "source": "邮件",
                                   "link_to": int(link_to), "fingerprint": fp})
            person_id = None
            if fields.get("insured_name"):
                row = conn.execute("SELECT id FROM persons WHERE name=?", (fields["insured_name"],)).fetchone()
                person_id = row["id"] if row else None
            cur = conn.execute(
                """INSERT INTO policies(person_id, insurer, product_name, insurance_type, is_short,
                   policy_no, sum_insured, premium, payment_method, start_date, end_date, status,
                   source, pending, insured_name, policyholder, field_sources, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?, '邮件', 1, ?, ?, ?, ?)""",
                (person_id, fields.get("insurer", ""), fields.get("product_name", ""),
                 fields.get("insurance_type", ""), int(fields.get("is_short", 1) or 1),
                 fields.get("policy_no", ""), _opt_num(fields.get("sum_insured")),
                 _opt_num(fields.get("premium")), fields.get("payment_method", ""),
                 fields.get("start_date", ""), fields.get("end_date", ""),
                 fields.get("status", "生效中"), fields.get("insured_name", ""),
                 fields.get("policyholder", ""),
                 json.dumps({k: "邮件" for k in validate.FIELD_WHITELIST}, ensure_ascii=False),
                 now_iso()))
            pending_id = cur.lastrowid
            conn.execute(
                "INSERT INTO documents(policy_id, file_path, doc_type, uploaded_at, file_hash, extract_status)"
                " VALUES(?,?,?,?,?,'已提取')",
                (pending_id, rel, "邮件", now_iso(), fp))
            conn.commit()
            conn.close()
            return self._json({"status": "ok", "fields": fields, "source": "邮件",
                               "pending_id": pending_id, "fingerprint": fp})

        if path == "/api/settings/email":  # 05 邮件收件配置保存（授权码留空=保持不变；host 按域名自动识别）
            if not self._require_unlock():
                return
            cfg = auth.load_config(DATA_DIR)
            if "qq_email" in body:
                cfg["qq_email"] = (body["qq_email"] or "").strip()
            # host：已知域名强制用识别结果（客户端传错也纠正）；未知域名用手填
            if "qq_email" in body or "imap_host" in body:
                manual = (body.get("imap_host") or "").strip() if "imap_host" in body else cfg.get("imap_host", "")
                host, _auto = email_mod.resolve_imap_host(cfg.get("qq_email", ""), manual)
                cfg["imap_host"] = host
            ac = body.get("email_auth_code") or body.get("auth_code") or ""  # 兼容两种字段名
            if ac:  # 只进不出：留空不动
                cfg["email_auth_code"] = ac.strip()
            if body.get("clear_email_auth"):
                cfg["email_auth_code"] = ""
            auth.save_config(DATA_DIR, cfg)
            return self._json({"ok": True})
        if path == "/api/expiry/confirm-expired":  # 04 批量确认已到期 → 已满期（F6/F11，POST）
            if not self._require_unlock():
                return
            conn = db.connect(DATA_DIR)
            rows = conn.execute(
                "SELECT id FROM policies WHERE deleted_at IS NULL AND pending=0"
                " AND status='生效中' AND end_date IS NOT NULL AND end_date < ?",
                (today(),)).fetchall()
            n = 0
            for r in rows:
                conn.execute("UPDATE policies SET status='已满期' WHERE id=?", (r["id"],))
                self._log_op(conn, r["id"], "confirm-expired", "日期届满批量确认已满期")
                n += 1
            conn.commit()
            conn.close()
            return self._json({"ok": True, "confirmed": n})

        m = re.fullmatch(r"/api/policies/(\d+)/undo-replace", path)  # 04 替换撤销（F12，留痕）
        if m:
            if not self._require_unlock():
                return
            pid = int(m.group(1))
            conn = db.connect(DATA_DIR)
            conn.execute("UPDATE policies SET status='生效中' WHERE id=?", (pid,))
            # 清掉指向老单的新单替换链
            conn.execute("UPDATE policies SET replaces_id=NULL WHERE replaces_id=?", (pid,))
            self._log_op(conn, pid, "undo-replace", "撤销替换：老单恢复生效中，新单关联已清")
            conn.commit()
            conn.close()
            return self._json({"ok": True})

        m = re.fullmatch(r"/api/policies/(\d+)/mark-replaced", path)  # 08 短险替换闭环：老单翻牌
        if m:
            if not self._require_unlock():
                return
            conn = db.connect(DATA_DIR)
            conn.execute("UPDATE policies SET status='被替换' WHERE id=?", (int(m.group(1)),))
            self._log_op(conn, int(m.group(1)), "mark-replaced", body.get("detail", ""))
            conn.commit()
            conn.close()
            return self._json({"ok": True})

        m = re.fullmatch(r"/api/policies/(\d+)/confirm", path)
        if m:
            if not self._require_unlock():
                return
            pid = int(m.group(1))
            conn = db.connect(DATA_DIR)
            row = conn.execute("SELECT * FROM policies WHERE id=? AND pending=1", (pid,)).fetchone()
            if not row:
                conn.close()
                return self._json({"error": "待确认记录不存在"}, 404)
            merged = dict(row)
            merged.update({k: v for k, v in body.items() if v is not None})
            fields, err = validate.validate_policy(merged)
            if err:
                conn.close()
                return self._json({"error": err}, 400)
            sources = {k: "人工" for k in body.keys() if k in validate.FIELD_WHITELIST
                       and body.get(k) not in (None, "") and not _same_val(body.get(k), row[k])}
            for k in validate.FIELD_WHITELIST:
                sources.setdefault(k, "AI")
            conn.execute(
                """UPDATE policies SET person_id=?, policyholder=?, insurer=?, product_name=?,
                   insurance_type=?, is_short=?, policy_no=?, sum_insured=?, premium=?,
                   payment_method=?, start_date=?, end_date=?, status=?, replaces_id=?,
                   insured_name=?, pending=0, field_sources=?, source=? WHERE id=?""",
                (fields["person_id"], fields["policyholder"], fields["insurer"],
                 fields["product_name"], fields["insurance_type"], fields["is_short"],
                 fields["policy_no"], fields["sum_insured"], fields["premium"],
                 fields["payment_method"], fields["start_date"], fields["end_date"],
                 fields["status"], fields["replaces_id"], fields["insured_name"],
                 json.dumps(sources, ensure_ascii=False),
                 "人工" if any(v == "人工" for v in sources.values()) else "AI", pid))
            suggest = self._suggest_replace(conn, fields, exclude_id=pid)  # F11 确认路径也要查续保
            archive.sync_policy_docs(conn, DATA_DIR, pid)  # 11 确认入库也归位凭证名
            conn.commit()
            conn.close()
            resp = {"ok": True}
            if suggest:
                resp["suggest_replace"] = suggest
            return self._json(resp)

        m = re.fullmatch(r"/api/policies/(\d+)", path)
        if m:
            if not self._require_unlock():
                return
            fields, err = validate.validate_policy(body)
            if err:
                return self._json({"error": err}, 400)
            pid = int(m.group(1))
            conn = db.connect(DATA_DIR)
            row = conn.execute("SELECT * FROM policies WHERE id=?", (pid,)).fetchone()
            if not row:
                conn.close()
                return self._json({"error": "记录不存在"}, 404)
            # F4：编辑后来源标记跟着更新（改动字段→人工，未动保留原标记）
            prev = {}
            try:
                prev = json.loads(row["field_sources"] or "{}")
            except ValueError:
                prev = {}
            for k in validate.FIELD_WHITELIST:
                if k in body and body.get(k) is not None and not _same_val(body.get(k), row[k]):
                    prev[k] = "人工"
                else:
                    prev.setdefault(k, "AI" if row["source"] == "AI" else "人工")
            conn.execute(
                """UPDATE policies SET person_id=?, policyholder=?, insurer=?, product_name=?,
                   insurance_type=?, is_short=?, policy_no=?, sum_insured=?, premium=?,
                   payment_method=?, start_date=?, end_date=?, status=?, replaces_id=?,
                   insured_name=?, field_sources=? WHERE id=?""",
                (fields["person_id"], fields["policyholder"], fields["insurer"],
                 fields["product_name"], fields["insurance_type"], fields["is_short"],
                 fields["policy_no"], fields["sum_insured"], fields["premium"],
                 fields["payment_method"], fields["start_date"], fields["end_date"],
                 fields["status"], fields["replaces_id"], fields["insured_name"],
                 json.dumps(prev, ensure_ascii=False), pid))
            archive.sync_policy_docs(conn, DATA_DIR, pid)  # 11 字段变更 → 凭证改名联动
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
            file_hash = hashlib.sha256(data).hexdigest()
            conn = db.connect(DATA_DIR)
            dup = conn.execute(  # 12-B 去重只认活档案：回收站保单的凭证不挡路
                """SELECT d.id, d.policy_id FROM documents d
                   LEFT JOIN policies p ON p.id = d.policy_id
                   WHERE d.file_hash=? AND (d.policy_id IS NULL OR p.deleted_at IS NULL)""",
                (file_hash,)).fetchone()
            if dup:
                conn.close()
                msg = ("该 PDF 已在「未挂接凭证」中：可直接重新识别或挂到保单；确要重新上传请先删除那份凭证"
                       if dup["policy_id"] is None else "该 PDF 已传过（挂在现有保单下）")
                return self._json({"ok": False, "error": msg, "existing_id": dup["id"]})
            doc_type = body.get("doc_type", "正本")
            if body.get("policy_id"):  # 挂到已有记录 → 按保单字段规范命名
                prow = conn.execute(
                    """SELECT p.product_name, p.insured_name, p.start_date, p.end_date,
                              s.name AS person_name FROM policies p
                       LEFT JOIN persons s ON s.id = p.person_id WHERE p.id=?""",
                    (body.get("policy_id"),)).fetchone()
                if prow:
                    used = {x.name for x in (DATA_DIR / "pdfs").glob("*")} if (DATA_DIR / "pdfs").exists() else set()
                    fname = archive_name(prow["product_name"], prow["insured_name"] or prow["person_name"],
                                         prow["start_date"], prow["end_date"], doc_type, used)
                    rel = Path("pdfs") / fname
                else:
                    rel = Path("pdfs") / f"{today().replace('-', '')}_{filename}"
            else:  # 未识别前临时名，识别成功后按标准改档
                rel = Path("pdfs") / f"{today().replace('-', '')}_{filename}"
            (DATA_DIR / rel).parent.mkdir(parents=True, exist_ok=True)
            (DATA_DIR / rel).write_bytes(data)
            cur = conn.execute(
                "INSERT INTO documents(policy_id, file_path, doc_type, uploaded_at, file_hash, extract_status)"
                " VALUES(?,?,?,?,?,'未提取')",
                (body.get("policy_id"), str(rel).replace("\\", "/"), doc_type,
                 now_iso(), file_hash))
            doc_id = cur.lastrowid
            conn.commit()
            conn.close()
            resp = {"ok": True, "id": doc_id}
            if len(data) > PDF_WARN_SIZE:
                resp["warning"] = "文件大于 20MB，本地可用；将来部署云端建议先压缩"
            # 上传后自动提取（挂到已有记录的凭证不提取；F5 只对未提取的触发）
            if not body.get("policy_id"):
                resp["extract"] = self._run_extract(doc_id)
            return self._json(resp)

        m = re.fullmatch(r"/api/documents/(\d+)/extract", path)
        if m:
            if not self._require_unlock():
                return
            return self._json(self._run_extract(int(m.group(1))))

        m = re.fullmatch(r"/api/documents/(\d+)/attach", path)  # 无主凭证挂到记录
        if m:
            if not self._require_unlock():
                return
            try:
                policy_id = int(body.get("policy_id"))
            except (TypeError, ValueError):
                return self._json({"error": "请选择要挂到的保单"}, 400)
            conn = db.connect(DATA_DIR)
            if not conn.execute("SELECT id FROM policies WHERE id=?", (policy_id,)).fetchone():
                conn.close()
                return self._json({"error": "保单不存在"}, 404)
            conn.execute("UPDATE documents SET policy_id=? WHERE id=?", (policy_id, int(m.group(1))))
            conn.commit()
            conn.close()
            return self._json({"ok": True})

        if path == "/api/export/backup":  # 备份到数据目录 backups\（2026-12-14 与下载分家）
            if not self._require_unlock():
                return
            out = export_mod.export_zip(DATA_DIR)
            return self._json({"ok": True, "path": str(out), "filename": out.name})

        if path == "/api/export/full":  # 完整迁移包备份到数据目录 backups\
            if not self._require_unlock():
                return
            out = export_mod.export_full_zip(DATA_DIR, include_config=bool(body.get("with_config")))
            return self._json({"ok": True, "path": str(out), "filename": out.name,
                               "size": out.stat().st_size})

        if path == "/api/import/restore":  # 换机导入·覆盖恢复（破坏性：先自动备份）
            if not self._require_unlock():
                return
            pend = DATA_DIR / ".import_tmp" / "pending.zip"
            if not pend.exists():
                return self._json({"error": "请先上传备份包完成预检"}, 400)
            r = export_mod.restore_zip(pend, DATA_DIR, with_config=bool(body.get("with_config")))
            if r.get("ok"):
                pend.unlink(missing_ok=True)  # 恢复成功后清掉暂存包
                if r.get("config_restored"):
                    auth.revoke_all_sessions()  # 密码/密钥已换，旧会话全部作废
            return self._json(r, 200 if r.get("ok") else 400)

        if path == "/api/settings/ai":  # 09 保存渠道+任务槽；Key 留空=保持不变（F3）
            if not self._require_unlock():
                return
            cfg = extract_mod.migrate_config(auth.load_config(DATA_DIR))
            existing = {p.get("id"): p for p in cfg.get("llm_profiles", [])}
            new_profs = []
            for item in (body.get("profiles") or []):
                pid = item.get("id") or f"p{os.urandom(4).hex()}"
                old = existing.get(pid, {})
                key = (item.get("llm_key") or "").strip()
                new_profs.append({
                    "id": pid,
                    "name": (item.get("name") or "未命名").strip()[:50],
                    "base_url": (item.get("base_url") or "").strip(),
                    "models": [m.strip() for m in (item.get("models") or []) if m.strip()],
                    "llm_key": key if key else old.get("llm_key", ""),  # 留空=保持
                })
            if new_profs:
                cfg["llm_profiles"] = new_profs
            if "tasks" in body:
                cfg["llm_tasks"] = body.get("tasks") or {}
            auth.save_config(DATA_DIR, cfg)
            return self._json({"ok": True})

        if path == "/api/settings/ai/clear-key":  # F3 独立清除，不走"留空"
            if not self._require_unlock():
                return
            cfg = extract_mod.migrate_config(auth.load_config(DATA_DIR))
            for p in cfg.get("llm_profiles", []):
                if p.get("id") == body.get("profile_id"):
                    p["llm_key"] = ""
            auth.save_config(DATA_DIR, cfg)
            return self._json({"ok": True})

        self._json({"error": "未找到"}, 404)

    def _do_delete(self):
        path = urllib.parse.urlparse(self.path).path
        m = re.fullmatch(r"/api/documents/(\d+)", path)  # 删无主凭证（连文件）
        if m:
            if not self._require_unlock():
                return
            conn = db.connect(DATA_DIR)
            doc = conn.execute("SELECT file_path FROM documents WHERE id=?", (int(m.group(1)),)).fetchone()
            if doc:
                conn.execute("DELETE FROM documents WHERE id=?", (int(m.group(1)),))
                conn.commit()
                try:
                    (DATA_DIR / doc["file_path"]).unlink(missing_ok=True)
                except OSError as e:
                    log.warning("凭证文件删除失败 %s: %s", doc["file_path"], e)
            conn.close()
            return self._json({"ok": True})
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
            self._purge_policy(conn, pid)  # 12 彻底删除（回收站的"彻底删除"也走这）
            conn.commit()
            conn.close()
            return self._json({"ok": True})
        self._json({"error": "未找到"}, 404)

    def _purge_policy(self, conn, pid: int):
        """12 彻底删除：记录+凭证行+凭证文件一并清（回收站/超期清理共用）。
        同一保单可能有两份文件：确认入库后规范名 + 下载时的指纹原名，两份都删。
        """
        docs = conn.execute(
            "SELECT file_path, file_hash FROM documents WHERE policy_id=?", (pid,)).fetchall()
        conn.execute("DELETE FROM documents WHERE policy_id=?", (pid,))
        conn.execute("DELETE FROM policies WHERE id=?", (pid,))
        for d in docs:
            try:
                (DATA_DIR / d["file_path"]).unlink(missing_ok=True)
            except OSError as e:
                log.warning("凭证文件删除失败 %s: %s", d["file_path"], e)
            # 下载时按指纹落的原名副本（若又被再次下载出来）
            h = (d["file_hash"] or "").strip()
            if h:
                try:
                    (DATA_DIR / "pdfs" / f"邮件凭证_{h[:32]}.pdf").unlink(missing_ok=True)
                except OSError:
                    pass

    def _rename_archive(self, doc, product, insured, start, end, doc_type) -> str:
        """按标准命名（产品_被保人_起-止.pdf）改档，返回新相对路径。"""
        old_rel = doc["file_path"]
        used = {x.name for x in (DATA_DIR / "pdfs").glob("*")} if (DATA_DIR / "pdfs").exists() else set()
        used.discard(Path(old_rel).name)
        fname = archive_name(product, insured, start, end, doc_type, used)
        old_path = DATA_DIR / old_rel
        new_rel = f"pdfs/{fname}"
        if old_rel != new_rel and old_path.exists():
            try:
                old_path.rename(DATA_DIR / new_rel)
                return new_rel
            except OSError as e:
                log.warning("凭证改名失败 %s: %s", old_rel, e)
        return old_rel

    def _run_extract(self, doc_id: int) -> dict:
        """对凭证触发 AI 提取（F5：已提取过不重调；F3：结果进待确认）。"""
        conn = db.connect(DATA_DIR)
        doc = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not doc:
            conn.close()
            return {"status": "error", "message": "凭证不存在"}
        if doc["extract_status"] == "已提取" and doc["extract_json"]:
            cached = json.loads(doc["extract_json"])
            conn.close()
            return {"status": "ok", "fields": cached, "cached": True}  # F5 缓存命中，零 AI 调用
        conn.close()
        cfg = auth.load_config(DATA_DIR)
        result = extract_mod.extract(DATA_DIR / doc["file_path"], cfg)
        conn = db.connect(DATA_DIR)
        if result["status"] == "ok":
            fields = result["fields"]
            person_id = None
            if fields.get("insured_name"):
                row = conn.execute("SELECT id FROM persons WHERE name=?", (fields["insured_name"],)).fetchone()
                person_id = row["id"] if row else None
            cur = conn.execute(
                """INSERT INTO policies(person_id, insurer, product_name, insurance_type, is_short,
                   policy_no, sum_insured, premium, payment_method, start_date, end_date, status,
                   source, pending, insured_name, policyholder, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'AI', 1, ?, ?, ?)""",
                (person_id, fields.get("insurer", ""), fields.get("product_name", ""),
                 fields.get("insurance_type", ""), int(fields.get("is_short", 1) or 1),
                 fields.get("policy_no", ""), _opt_num(fields.get("sum_insured")),
                 _opt_num(fields.get("premium")), fields.get("payment_method", ""),
                 fields.get("start_date", ""), fields.get("end_date", ""),
                 fields.get("status", "生效中"), fields.get("insured_name", ""),
                 fields.get("policyholder", ""), now_iso()))
            pending_id = cur.lastrowid
            # 识别成功即按标准命名改档（产品_被保人_起-止.pdf）
            new_rel = self._rename_archive(doc, fields.get("product_name"),
                                           fields.get("insured_name"), fields.get("start_date"),
                                           fields.get("end_date"), doc["doc_type"])
            conn.execute("UPDATE documents SET policy_id=?, extract_json=?, extract_status='已提取', file_path=? WHERE id=?",
                         (pending_id, json.dumps(fields, ensure_ascii=False), new_rel, doc_id))
            conn.commit()
            conn.close()
            return {"status": "ok", "fields": fields, "pending_id": pending_id}
        conn.execute("UPDATE documents SET extract_status=? WHERE id=?",
                     ("失败" if result["status"] == "error" else "需视觉识别", doc_id))
        conn.commit()
        conn.close()
        return result

    def _suggest_replace(self, conn, fields, exclude_id=None) -> list:
        """F11 疑似续保/替换：**仅短险**触发（2026-12-14 用户澄清：长期险不发生替换）。
        同人 + 同险种 + 产品名包含匹配（宁多勿漏）；排除自己。"""
        if int(fields.get("is_short", 1) or 1) != 1:
            return []  # 长期险不替换
        name = (fields.get("product_name") or "").strip()
        if not name:
            return []
        core = name[:4]
        rows = conn.execute(
            """SELECT id, person_id, product_name, end_date, status FROM policies
               WHERE pending=0 AND deleted_at IS NULL AND status='生效中' AND is_short=1
                 AND insurance_type=? AND product_name LIKE ?""",
            (fields.get("insurance_type", ""), f"%{core}%")).fetchall()
        out = []
        for r in rows:
            if exclude_id and r["id"] == exclude_id:
                continue
            same_person = (fields.get("person_id") in (None, "") or r["person_id"] == fields["person_id"])
            if same_person:
                out.append({"id": r["id"], "product_name": r["product_name"],
                            "end_date": r["end_date"], "status": r["status"]})
        return out[:3]


def main():
    db.init(DATA_DIR)
    if not (PROJECT_DIR / "数据目录.txt").exists():
        (PROJECT_DIR / "数据目录.txt").write_text(str(DATA_DIR), encoding="utf-8")
    url = f"http://localhost:{PORT}"
    try:
        httpd = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    except OSError:
        # 端口被占：多半是上一个实例还在跑（EXE 双开常见）——打开已有实例，别静默闪退
        import urllib.request as _ur
        try:
            _ur.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1).read()
            print(f"[保单系统] 系统已在运行（端口 {PORT}），已为你打开浏览器。")
            if os.environ.get("BXS_NO_OPEN") != "1":
                webbrowser.open(url)
            return
        except Exception:
            pass
        print(f"[保单系统] 启动失败：端口 {PORT} 被其他程序占用。")
        print("[保单系统] 请先关闭已打开的保单系统黑窗口，或重启电脑后重试。")
        try:
            input("按回车退出…")
        except EOFError:
            pass
        return
    print(f"[保单系统] 数据目录: {DATA_DIR}")
    w = data_health_warning(DATA_DIR)
    if w:
        print(f"[保单系统] {w}")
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
