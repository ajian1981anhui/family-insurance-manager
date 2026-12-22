# -*- coding: utf-8 -*-
"""IMAP 自动识别 UI 验收：python tests/ui_imap_autofill.py"""
import json
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = "http://localhost:8555"
OUT = Path(r"C:\Users\YourName\AppData\Local\Temp\bx_imap_ui")
OUT.mkdir(parents=True, exist_ok=True)
PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS" if cond else "FAIL"), name, detail)


# 确保有密码（幂等：已设过就用已知密码登录）
password = "ui测试密码"
try:
    req = urllib.request.Request(BASE + "/api/setup", method="POST",
        data=json.dumps({"password": password}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        print("setup", r.status)
except Exception as e:
    print("setup skip", e)

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    page.on("dialog", lambda d: (print("dialog:", d.message), d.accept()))
    page.goto(BASE + "/")
    page.wait_for_timeout(600)

    # 解锁
    pw = page.locator("#unlockPw")
    if pw.count():
        pw.fill(password)
        page.locator("#unlockBtn").click()
        page.wait_for_timeout(500)

    page.goto(BASE + "/#/settings")
    page.wait_for_timeout(900)

    email = page.locator("#mailCfgEmail")
    host = page.locator("#mailCfgHost")
    hint = page.locator("#mailCfgHostHint")
    check("设置页加载", email.count() == 1 and host.count() == 1)

    # QQ
    email.fill("zhang@qq.com")
    page.dispatch_event("#mailCfgEmail", "input")
    page.wait_for_timeout(250)
    hv = host.input_value()
    ro = host.get_attribute("readonly")
    ht = hint.inner_text()
    check("QQ自动填imap.qq.com", hv == "imap.qq.com", hv)
    check("QQ时host只读", ro is not None, str(ro))
    check("QQ提示已识别", ("自动识别" in ht) or ("✓" in ht), ht)
    page.screenshot(path=str(OUT / "imap_qq.png"), full_page=True)

    # 163
    email.fill("someone@163.com")
    page.dispatch_event("#mailCfgEmail", "input")
    page.wait_for_timeout(250)
    hv = host.input_value()
    ro = host.get_attribute("readonly")
    ht = hint.inner_text()
    check("163自动填imap.163.com", hv == "imap.163.com", hv)
    check("163时host只读", ro is not None, str(ro))
    page.screenshot(path=str(OUT / "imap_163.png"), full_page=True)

    # 未知域名
    email.fill("me@my-company.com")
    page.dispatch_event("#mailCfgEmail", "input")
    page.wait_for_timeout(250)
    ro = host.get_attribute("readonly")
    ht = hint.inner_text()
    check("未知域名可编辑", ro is None or ro == "false", str(ro))
    check("未知域名提示手填", ("手填" in ht) or ("手动" in ht), ht)
    host.fill("mail.my-company.com")
    page.screenshot(path=str(OUT / "imap_unknown.png"), full_page=True)

    # 保存 163
    email.fill("save-me@163.com")
    page.dispatch_event("#mailCfgEmail", "input")
    page.wait_for_timeout(200)
    page.locator("button:has-text('保存')").click()
    page.wait_for_timeout(800)

    page.goto(BASE + "/#/settings")
    page.wait_for_timeout(800)
    email2 = page.locator("#mailCfgEmail").input_value()
    host2 = page.locator("#mailCfgHost").input_value()
    check("保存后回显邮箱", email2 == "save-me@163.com", email2)
    check("保存后host正确", host2 == "imap.163.com", host2)
    page.screenshot(path=str(OUT / "imap_saved.png"), full_page=True)

    # 手机
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(BASE + "/#/settings")
    page.wait_for_timeout(600)
    page.screenshot(path=str(OUT / "imap_mobile.png"), full_page=True)

    browser.close()

print(f"\n合计: {len(PASS)} 通过, {len(FAIL)} 失败")
if FAIL:
    print("失败:", FAIL)
    raise SystemExit(1)
