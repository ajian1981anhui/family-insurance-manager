"""权限：浏览免密；编辑层密码解锁（F4）。
密码哈希（PBKDF2）存数据文件夹 config.json，不进代码不进 git。
会话用内存 token + 浏览器会话 cookie（关浏览器即失效）。
"""
import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path

_ITERATIONS = 100_000
_sessions = {}  # token -> True（内存态，服务重启即清）


def _config_path(data_dir: Path) -> Path:
    return Path(data_dir) / "config.json"


def load_config(data_dir: Path) -> dict:
    p = _config_path(data_dir)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def save_config(data_dir: Path, cfg: dict):
    p = _config_path(data_dir)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def has_password(data_dir: Path) -> bool:
    return bool(load_config(data_dir).get("password_hash"))


def set_password(data_dir: Path, password: str):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), _ITERATIONS).hex()
    cfg = load_config(data_dir)
    cfg["password_salt"] = salt
    cfg["password_hash"] = digest
    save_config(data_dir, cfg)


def clear_password(data_dir: Path):
    """清空密码（转给别人用时抹掉自己的密码，对方自设）。"""
    cfg = load_config(data_dir)
    cfg.pop("password_salt", None)
    cfg.pop("password_hash", None)
    save_config(data_dir, cfg)
    _sessions.clear()


def verify_password(data_dir: Path, password: str) -> bool:
    cfg = load_config(data_dir)
    salt = cfg.get("password_salt", "")
    want = cfg.get("password_hash", "")
    if not want:
        return False
    got = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), _ITERATIONS).hex()
    return hmac.compare_digest(got, want)


def create_session() -> str:
    token = secrets.token_hex(24)
    _sessions[token] = True
    return token


def is_unlocked(token: str) -> bool:
    return bool(token) and token in _sessions


def drop_session(token: str):
    _sessions.pop(token, None)
