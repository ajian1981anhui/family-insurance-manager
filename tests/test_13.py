# -*- coding: utf-8 -*-
"""13 安全修复：坏 id 校验（400 不 500）+ XSS 转义：python tests/test_13.py"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8549
BASE = f"http://localhost:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="bx13_"))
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
            return resp.status, (json.loads(raw) if raw else {}), resp.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}"), ""
        except Exception:
            return e.code, {}, ""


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
    s, d, ck = req("/api/setup", "POST", {"password": "13测试密码"})
    cookie = "bx_sess=" + ck.split("bx_sess=")[1].split(";")[0]
    _GLOBAL_COOKIE = cookie

    def mk(name):
        s, d, _ = req("/api/policies", "POST", {"product_name": name, "insurance_type": "意外",
                      "is_short": 1, "start_date": "2026-01-01", "end_date": "2026-12-31"}, cookie)
        return d.get("id")

    pid1 = mk("安全测试保单一")
    pid2 = mk("安全测试保单二")
    check("建两条保单", bool(pid1) and bool(pid2), f"{pid1},{pid2}")

    # ===== A. 坏 id 不许打成 500 =====
    s, d, _ = req("/api/policies/reorder", "POST", {"order": ["abc", pid1, "xx", pid2]}, cookie)
    check("reorder 坏 id 返回 400", s == 400, f"got {s} {str(d)[:60]}")
    check("reorder 坏 id 有错误说明", bool(d.get("error")), str(d)[:80])

    s, d, _ = req("/api/policies/reorder", "POST", {"order": [pid2, pid1]}, cookie)
    check("reorder 合法 id 仍可用", s == 200 and d.get("ok") is True, f"got {s}")

    s, d, _ = req("/api/policies/trash-batch", "POST", {"ids": ["xyz", None, 3.5]}, cookie)
    check("trash-batch 坏 id 返回 400", s == 400, f"got {s} {str(d)[:60]}")
    check("trash-batch 坏 id 有错误说明", bool(d.get("error")), str(d)[:80])

    s, d, _ = req("/api/policies/trash-batch", "POST", {"ids": "not-a-list"}, cookie)
    check("trash-batch 非列表返回 400", s == 400, f"got {s}")

    # 合法批量删除仍可用
    s, d, _ = req("/api/policies/trash-batch", "POST", {"ids": [pid2]}, cookie)
    check("trash-batch 合法 id 仍可用", s == 200 and d.get("ok") is True, f"got {s}")

    # ===== B. XSS：恶意内容存得进、不许原样拼进 HTML（前端 esc 转义）=====
    evil = '<img src=x onerror=alert(1)><script>alert(2)</script>'
    pid3 = mk(evil)
    check("恶意产品名可入库（数据层不丢）", bool(pid3), str(pid3))
    s, d, _ = req("/api/policies", "GET", None, cookie)
    names = [p.get("product_name", "") for p in d.get("items", [])]
    check("恶意产品名原样存取（转义在前端做）", evil in names, str(names)[:80])

    # ===== C. 前端静态检查：必须有 esc() 且关键注入点已包 esc =====
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    check("app.js 定义 esc 转义函数", re.search(r"function esc\s*\(|const esc\s*=|window\.esc\s*=", js) is not None)
    # 这些变量出现在 innerHTML 模板里时必须经过 esc(
    leak_patterns = [
        (r"\$\{x\.subject(?!\))", "邮件主题 x.subject"),
        (r"\$\{it\.subject", "邮件主题 it.subject"),
        (r"\$\{p\.product_name(?!\s*\|\|)", "产品名 p.product_name"),
        (r"\$\{x\.product_name", "产品名 x.product_name"),
        (r"\$\{m\.name\}", "成员名 m.name"),
    ]
    for pat, label in leak_patterns:
        raw = re.findall(pat, js)
        check(f"无未转义注入点：{label}", len(raw) == 0, f"残留 {len(raw)} 处")

    # esc 必须真的被用起来（出现次数应 >= 关键注入点数量）
    esc_calls = len(re.findall(r"esc\(", js))
    check("esc() 已实际调用（≥15 处）", esc_calls >= 15, f"调用 {esc_calls} 次")

    # ===== D. esc() 行为单测（node 抽函数跑）=====
    code = r"""
const fs = require('fs');
const js = fs.readFileSync(process.argv[2], 'utf8');
const line = js.split('\n').find(l => l.includes('const esc ='));
if (!line) { console.log('NO_ESC_DEF'); process.exit(1); }
eval(line.trim().replace('const esc', 'var esc').replace(/;$/, ''));
const cases = [
  ['<img src=x onerror=alert(1)>', '<img', true],
  ['<script>alert(2)</script>', '<script', true],
  ["it's \"quoted\"", "'", true],
  ['a & b', '&amp;', true],
];
let bad = 0;
for (const [inp, mustNotOrNeed, isBad] of cases) {
  const out = esc(inp);
  const leaked = out.includes('<img') || out.includes('<script') || (inp.includes("'") && out.includes("'") && !out.includes('&#39;'));
  const ok = isBad ? !leaked : true;
  if (!ok) { bad++; console.log('FAIL esc(' + inp + ') => ' + out); }
  else console.log('PASS esc(' + inp.slice(0, 24) + ') => ' + out.slice(0, 60));
}
console.log(bad ? 'ESC_FAIL:' + bad : 'ESC_OK');
process.exit(bad ? 1 : 0);
"""
    tmp_js = TMP / "esc_test.js"
    tmp_js.write_text(code, encoding="utf-8")
    try:
        out = subprocess.run([os.environ.get("NODE", "node"), str(tmp_js),
                              str(ROOT / "app" / "static" / "app.js")],
                             capture_output=True, text=True, timeout=20, encoding="utf-8")
        print(out.stdout.strip())
        check("esc() 行为单测（node）", "ESC_OK" in out.stdout, out.stdout.strip()[-80:] + out.stderr.strip()[:80])
    except FileNotFoundError:
        check("esc() 行为单测（node）", False, "node 不可用")

finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败:", FAIL)
    sys.exit(1)
