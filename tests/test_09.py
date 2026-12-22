# -*- coding: utf-8 -*-
"""09 多模型配置：python tests/test_09.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8543
BASE = f"http://localhost:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="bx09_"))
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
            return resp.status, (json.loads(raw) if raw else {}), resp.headers.get("Set-Cookie", ""), raw
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), "", ""


# A5 迁移：先写旧结构 config
(TMP / "config.json").write_text(json.dumps({
    "llm_base_url": "https://api.deepseek.com/v1", "llm_model": "deepseek-chat",
    "vision_model": "deepseek-v4-flash-vision-exp", "llm_key": "sk-example-key"}),
    encoding="utf-8")

env = dict(os.environ, PYTHONUTF8="1", BXS_NO_OPEN="1", BXS_PORT=str(PORT), BXS_DATA_DIR=str(TMP))
proc = subprocess.Popen([sys.executable, str(ROOT / "app" / "main.py")], env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try:
        urllib.request.urlopen(BASE + "/health", timeout=1)
        break
    except Exception:
        time.sleep(0.2)

try:
    s, d, ck, _ = req("/api/setup", "POST", {"password": "09测试密码"})
    cookie = "bx_sess=" + ck.split("bx_sess=")[1].split(";")[0]
    _GLOBAL_COOKIE = cookie

    # A5 迁移可见
    s, d, _, raw = req("/api/settings/ai")
    profs = d.get("profiles", [])
    check("A5 旧配置迁移为渠道", s == 200 and len(profs) == 1 and profs[0].get("has_key"), str(d)[:100])
    check("A5 任务槽已填", (d.get("tasks", {}).get("text", {}) or {}).get("model") == "deepseek-chat", str(d.get("tasks"))[:80])

    # A1 多渠道 + A3 掩码
    s, d, _, raw = req("/api/settings/ai", "POST", {
        "profiles": [
            {"id": profs[0]["id"], "name": "DeepSeek", "base_url": "https://api.deepseek.com/v1",
             "models": ["deepseek-chat", "deepseek-v4-flash-vision-exp"]},  # 留空 Key（A4 前半）
            {"name": "别家模型", "base_url": "https://api.other.com/v1",
             "models": ["model-x", "model-vision-y"], "llm_key": "sk-TEST-SECRET-XYZ"},
        ],
        "tasks": {"text": {"profile_id": None, "model": "model-x"},
                  "vision": {"profile_id": None, "model": "deepseek-v4-flash-vision-exp"}},
    }, cookie)
    s, d, _, raw = req("/api/settings/ai")
    check("A1 多渠道并存", len(d.get("profiles", [])) == 2, str([p["name"] for p in d.get("profiles", [])]))
    check("A3 Key 不明文外泄", "sk-" not in raw, raw[:80])
    p2 = [p for p in d["profiles"] if p["name"] == "别家模型"][0]
    check("A4 留空保存保持Key", [p for p in d["profiles"] if p["name"] == "DeepSeek"][0]["has_key"] is True)

    # A2 任务槽解析（单测引擎层）
    sys.path.insert(0, str(ROOT / "app"))
    import extract
    cfg = json.loads((TMP / "config.json").read_text(encoding="utf-8"))
    base, key, model = extract.resolve_task(cfg, "text")
    check("A2 填表任务取到渠道2", model == "model-x" and "other.com" in base and key == "sk-TEST-SECRET-XYZ", f"{base} {model}")
    base, key, model = extract.resolve_task(cfg, "vision")
    check("A2 看图任务取到DeepSeek", "deepseek" in base and model == "deepseek-v4-flash-vision-exp", f"{base} {model}")

    # A4 清除Key 独立按钮语义
    s, d, _, _ = req("/api/settings/ai/clear-key", "POST", {"profile_id": p2["id"]}, cookie)
    s, d, _, _ = req("/api/settings/ai")
    check("A4 清除Key生效", [p for p in d["profiles"] if p["id"] == p2["id"]][0]["has_key"] is False)

finally:
    proc.terminate()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败项:", FAIL)
    sys.exit(1)
