"""权限：浏览免密；编辑层密码解锁（F4）。
密码哈希（PBKDF2）存数据文件夹 config.json，不进代码不进 git。
会话用内存 token + 浏览器会话 cookie（关浏览器即失效）。
"""
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

_ITERATIONS = 100_000
SESSION_TTL = 12 * 3600  # 会话 12 小时过期
_sessions = {}  # token -> 创建时间戳（内存态：服务重启=自动上锁）

# H3(15) 解锁限速：连续失败 5 次 → 锁 60 秒（防 LAN 爆破）
_FAIL_LIMIT = 5
_LOCK_SECONDS = 60
_fails = {}  # key -> [连续失败次数, 锁定到期时间戳]


def rate_check(key: str):
    """返回 None=放行；str=锁定中的提示语。"""
    rec = _fails.get(key)
    if rec and rec[1] > time.time():
        return f"尝试次数过多，请 {_LOCK_SECONDS} 秒后再试"
    return None


def rate_fail(key: str):
    rec = _fails.get(key, [0, 0.0])
    rec[0] += 1
    if rec[0] >= _FAIL_LIMIT:
        _fails[key] = [0, time.time() + _LOCK_SECONDS]
    else:
        _fails[key] = rec


def rate_reset(key: str):
    _fails.pop(key, None)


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


def set_password(data_dir: Path, password: str, keep_token: str = None):
    """设置/修改密码。改密会吊销其他全部会话（keep_token 除外）。"""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), _ITERATIONS).hex()
    cfg = load_config(data_dir)
    cfg["password_salt"] = salt
    cfg["password_hash"] = digest
    save_config(data_dir, cfg)
    for t in list(_sessions):
        if t != keep_token:
            _sessions.pop(t, None)


def clear_password(data_dir: Path):
    """清空密码（转给别人用时抹掉自己的密码，对方自设）。"""
    cfg = load_config(data_dir)
    cfg.pop("password_salt", None)
    cfg.pop("password_hash", None)
    save_config(data_dir, cfg)
    _sessions.clear()


def revoke_all_sessions():
    """吊销全部会话（换机恢复覆盖 config 后调用：密码可能已变，必须重新登录）。"""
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
    _sessions[token] = time.time()
    return token


def is_unlocked(token: str) -> bool:
    if not token or token not in _sessions:
        return False
    if time.time() - _sessions[token] > SESSION_TTL:
        _sessions.pop(token, None)
        return False
    return True


def drop_session(token: str):
    _sessions.pop(token, None)
