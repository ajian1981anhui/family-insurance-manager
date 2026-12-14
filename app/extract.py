"""通道②：AI 提取引擎（F5 只读一次 / F6 文本优先 / F10 白名单过滤）。
电子 PDF：pypdf 抽文字 → 文本模型；扫描件：pypdf 抽页图 → 视觉模型。
配置读 config.json（llm_base_url/llm_key/llm_model/vision_model），可换可关。
测试用 BXS_LLM_MOCK=1：不联网，返回固定 JSON，调用记入 mock_llm_calls.log。
"""
import base64
import io
import json
import os
import urllib.request
from pathlib import Path

from validate import FIELD_WHITELIST

TEXT_MIN_CHARS = 50  # 文字层短于此视为疑似扫描件

PROMPT = """你是保险保单录入助手。从下面的保单内容中提取字段，只输出 JSON，不要其他文字。
只提取这些字段（没有的留空字符串，绝不编造）：
被保人(insured_name)、投保人(policyholder)、保险公司(insurer)、产品名(product_name)、
险种(insurance_type，取值只能是：意外/医疗/重疾/寿险/社保 五者之一，按语义归类)、
短险还是长险(is_short，意外/医疗/社保=1，重疾/寿险=0)、保单号(policy_no)、
保额(sum_insured，纯数字)、保费(premium，纯数字)、缴费方式(payment_method)、
生效日(start_date，YYYY-MM-DD)、到期日(end_date，YYYY-MM-DD)、
状态(status，未到期填「生效中」)。
严禁提取身份证号、健康告知等隐私内容，即使原文有也不输出。
保单内容：
"""


def read_text(pdf_path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as e:  # 缺依赖必须报真错，不许装成"扫描件"
        raise RuntimeError(f"pypdf 未安装或环境损坏（{e}）：请执行 pip install pypdf 后重启系统") from e
    try:
        r = PdfReader(str(pdf_path))
        return "\n".join((p.extract_text() or "") for p in r.pages)
    except Exception:
        return ""


def read_images(pdf_path: Path) -> list:
    """抽出 PDF 内嵌页图（扫描件通常每页一张大图）。"""
    imgs = []
    try:
        from pypdf import PdfReader
        r = PdfReader(str(pdf_path))
        for page in r.pages:
            for im in page.images:
                imgs.append(im.data)
                if len(imgs) >= 4:  # 够用即止，控制成本
                    return imgs
    except Exception:
        pass
    return imgs


def _mock_llm() -> dict:
    log = os.environ.get("BXS_LLM_MOCK_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write("call\n")
    return {"insured_name": "测试_识别被保人", "policyholder": "测试_识别投保人",
            "insurer": "测试_保司", "product_name": "测试_识别产品",
            "insurance_type": "意外", "is_short": 1, "policy_no": "TEST-NO-001",
            "sum_insured": 100000, "premium": 200, "payment_method": "年缴",
            "start_date": "2026-01-01", "end_date": "2026-12-31", "status": "生效中"}


def _call_llm(cfg: dict, content, vision: bool) -> dict:
    if os.environ.get("BXS_LLM_MOCK") == "1":
        return _mock_llm()
    if vision:
        model = cfg.get("vision_model") or cfg.get("llm_model")
        parts = [{"type": "image_url",
                  "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(im).decode()}}
                 for im in content]
        user_content = [{"type": "text", "text": PROMPT}] + parts
    else:
        model = cfg.get("llm_model")
        user_content = PROMPT + content[:12000]
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": user_content}],
                       "temperature": 0}).encode("utf-8")
    req = urllib.request.Request(cfg["llm_base_url"].rstrip("/") + "/chat/completions", data=body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + cfg["llm_key"]})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read())
    text = data["choices"][0]["message"]["content"].strip()
    if text.startswith("```"):
        text = text.strip("`").lstrip("json").strip()
    return json.loads(text)


def _whitelist(fields: dict) -> dict:
    return {k: fields.get(k, "") for k in FIELD_WHITELIST}  # F10：多余字段直接丢弃


def extract(pdf_path: Path, cfg: dict) -> dict:
    """返回 {status: 'ok'|'need_vision'|'no_key'|'error', fields|message}"""
    if not cfg.get("llm_key") and os.environ.get("BXS_LLM_MOCK") != "1":
        return {"status": "no_key", "message": "未配置 AI Key：可点「AI 识别配置」配置，或用通道①/手动录入"}
    try:
        text = read_text(pdf_path)
    except RuntimeError as e:
        return {"status": "error", "message": str(e)}
    if len(text.strip()) >= TEXT_MIN_CHARS:
        try:
            fields = _whitelist(_call_llm(cfg, text, vision=False))
            return {"status": "ok", "fields": fields}
        except Exception as e:
            return {"status": "error", "message": f"识别失败：{e}"}
    # F6 疑似扫描件 → 视觉通道
    imgs = read_images(pdf_path)
    if not imgs:
        return {"status": "need_vision", "message": "疑似扫描件且抽不出图片：请用通道①（丢给 WorkBuddy 识别）或手动录入"}
    if not cfg.get("vision_model") and os.environ.get("BXS_LLM_MOCK") != "1":
        return {"status": "need_vision",
                "message": "疑似扫描件（无文字层）：已配置文本模型但未配视觉模型。可在「AI 识别配置」填视觉模型，或用通道①/手动录入"}
    try:
        fields = _whitelist(_call_llm(cfg, imgs, vision=True))
        return {"status": "ok", "fields": fields}
    except Exception as e:
        return {"status": "error", "message": f"视觉识别失败：{e}"}
