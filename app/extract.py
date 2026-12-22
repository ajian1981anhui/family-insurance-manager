"""通道②：AI 提取引擎（F5 只读一次 / F6 文本优先 / F10 白名单过滤）。
电子 PDF：pypdf 抽文字 → 文本模型；扫描件：pypdf 抽页图 → 视觉模型。
配置读 config.json（llm_base_url/llm_key/llm_model/vision_model），可换可关。
测试用 BXS_LLM_MOCK=1：不联网，返回固定 JSON，调用记入 mock_llm_calls.log。
"""
import base64
import io
import json
import os
import re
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


def _open_reader(pdf_path: Path):
    """打开 PDF（含加密处理），依赖/密码问题一律报真错，不许装成"扫描件"。"""
    try:
        from pypdf import PdfReader
    except ImportError as e:
        raise RuntimeError(f"pypdf 未安装或环境损坏（{e}）：请执行 pip install pypdf 后重启系统") from e
    try:
        r = PdfReader(str(pdf_path))
    except Exception as e:
        raise RuntimeError(f"PDF 打不开（文件损坏或格式异常）：{e}") from e
    if getattr(r, "is_encrypted", False):
        try:
            ok = r.decrypt("")
        except Exception as e:
            if "cryptography" in str(e) or "AES" in str(e):
                raise RuntimeError(f"PDF 是加密的，但解密依赖缺失：请执行 pip install cryptography 后重启系统（{e}）") from e
            raise RuntimeError(f"PDF 解密失败：{e}") from e
        if not ok:
            raise RuntimeError("PDF 设了打开密码，无法自动解密：请用通道①（丢给 WorkBuddy 识别）或手动录入")
    return r


_GARBAGE = re.compile("[\uffff\ufffd\uf000-\uffff]+")


def _purify(text: str) -> str:
    """清洗假文字层（缺 ToUnicode 字体抽出的乱码），留下真文字。"""
    return _GARBAGE.sub("", text or "")


def read_text(pdf_path: Path) -> str:
    r = _open_reader(pdf_path)
    try:
        return "\n".join(_purify(p.extract_text() or "") for p in r.pages)
    except RuntimeError:
        raise
    except Exception as e:
        if "cryptography" in str(e) or "AES" in str(e):
            raise RuntimeError(f"PDF 是加密的，但解密依赖缺失：请执行 pip install cryptography 后重启系统（{e}）") from e
        return ""  # 单页解析瑕疵 → 当无文字，走视觉通道


def read_images(pdf_path: Path) -> list:
    """抽出 PDF 内嵌页图（扫描件通常每页一张大图）。"""
    r = _open_reader(pdf_path)
    imgs = []
    try:
        for page in r.pages:
            for im in page.images:
                imgs.append(im.data)
                if len(imgs) >= 4:  # 够用即止，控制成本
                    return imgs
    except ImportError as e:  # Pillow 缺失
        raise RuntimeError(f"图片抽取依赖缺失：请执行 pip install pypdf[image] 后重启系统（{e}）") from e
    except RuntimeError:
        raise
    except Exception as e:
        if "cryptography" in str(e) or "AES" in str(e):
            raise RuntimeError(f"PDF 是加密的，但解密依赖缺失：请执行 pip install cryptography 后重启系统（{e}）") from e
        return imgs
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


def migrate_config(cfg: dict) -> dict:
    """旧扁平配置 → 渠道+任务槽（09/F4）。就地规范化。"""
    if not cfg.get("llm_profiles"):
        base = (cfg.get("llm_base_url") or "").strip()
        models = [m for m in (cfg.get("llm_model"), cfg.get("vision_model")) if m]
        prof = {"id": "p1", "name": "DeepSeek" if "deepseek" in base else "默认渠道",
                "base_url": base or "https://api.deepseek.com/v1",
                "llm_key": cfg.get("llm_key") or "",
                "models": models or ["deepseek-chat"]}
        cfg["llm_profiles"] = [prof]
        cfg["llm_tasks"] = {"text": {"profile_id": "p1", "model": cfg.get("llm_model") or prof["models"][0]},
                            "vision": {"profile_id": "p1", "model": cfg.get("vision_model") or ""}}
    return cfg


def resolve_task(cfg: dict, task: str):
    """任务槽 → (base_url, api_key, model)。
    渠道解析顺序：按 id → 按模型名反查（新渠道同批保存时 id 尚未分配）→ 回退第一个。"""
    cfg = migrate_config(cfg)
    profs = {p.get("id"): p for p in cfg.get("llm_profiles", [])}
    t = (cfg.get("llm_tasks") or {}).get(task) or {}
    prof = profs.get(t.get("profile_id"))
    if not prof and t.get("model"):
        prof = next((p for p in profs.values() if t["model"] in (p.get("models") or [])), None)
    prof = prof or next(iter(profs.values()), {})
    model = t.get("model") or ((prof.get("models") or [""])[0])
    base = (prof.get("base_url") or "https://api.deepseek.com/v1").rstrip("/")
    return base, prof.get("llm_key") or "", model


def _parse_llm_json(text: str) -> dict:
    """从 AI 返回里稳健抠出 JSON（容：空返回、```json 包裹、前后闲话）。"""
    s = (text or "").strip()
    if not s:
        raise ValueError("AI 返回为空，请稍后重试")
    # 常见：```json {...} ```
    m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", s)
    if m:
        s = m.group(1).strip()
    # 闲话包 JSON：取第一个 { 到最后一个 }
    if not s.startswith("{"):
        i, j = s.find("{"), s.rfind("}")
        if i >= 0 and j > i:
            s = s[i:j + 1]
    if not s.startswith("{"):
        raise ValueError(f"AI 返回的不是 JSON：{s[:80]}")
    return json.loads(s)


def _call_llm(base: str, key: str, model: str, content, vision: bool, prompt: str = None) -> dict:
    if os.environ.get("BXS_LLM_MOCK") == "1":
        return _mock_llm()
    p = prompt if prompt is not None else PROMPT
    if vision:
        parts = [{"type": "image_url",
                  "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(im).decode()}}
                 for im in content]
        user_content = [{"type": "text", "text": p}] + parts
    else:
        user_content = p + content[:12000]
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": user_content}],
                       "temperature": 0}).encode("utf-8")
    req = urllib.request.Request(base + "/chat/completions", data=body,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read())
    try:
        text = (data["choices"][0]["message"].get("content") or "").strip()
    except (KeyError, IndexError, TypeError) as e:
        raise ValueError(f"AI 返回格式异常：{e}") from e
    return _parse_llm_json(text)


def _whitelist(fields: dict) -> dict:
    return {k: fields.get(k, "") for k in FIELD_WHITELIST}  # F10：多余字段直接丢弃


def extract(pdf_path: Path, cfg: dict) -> dict:
    """返回 {status: 'ok'|'need_vision'|'no_key'|'error', fields|message}"""
    cfg = migrate_config(cfg or {})
    t_base, t_key, t_model = resolve_task(cfg, "text")
    if not t_key and os.environ.get("BXS_LLM_MOCK") != "1":
        return {"status": "no_key", "message": "未配置 AI Key：可点「AI 识别配置」配置，或用通道①/手动录入"}
    try:
        text = read_text(pdf_path)
    except RuntimeError as e:
        return {"status": "error", "message": str(e)}
    if len(text.strip()) >= TEXT_MIN_CHARS:
        try:
            fields = _whitelist(_call_llm(t_base, t_key, t_model, text, vision=False))
            return {"status": "ok", "fields": fields}
        except Exception as e:
            return {"status": "error", "message": f"识别失败：{e}"}
    # F6 疑似扫描件 → 视觉通道（任务槽：看图识别用）
    try:
        imgs = read_images(pdf_path)
    except RuntimeError as e:
        return {"status": "error", "message": str(e)}
    if not imgs:
        return {"status": "need_vision", "message": "疑似扫描件且抽不出图片：请用通道①（丢给 WorkBuddy 识别）或手动录入"}
    v_base, v_key, v_model = resolve_task(cfg, "vision")
    if not v_model:
        return {"status": "need_vision",
                "message": "疑似扫描件（无文字层）：看图识别未配视觉模型。可在「AI 识别配置」给看图任务选模型，或用通道①/手动录入"}
    if not v_key and os.environ.get("BXS_LLM_MOCK") != "1":
        return {"status": "no_key", "message": "看图任务所在渠道未配置 Key"}
    try:
        fields = _whitelist(_call_llm(v_base, v_key, v_model, imgs, vision=True))
        return {"status": "ok", "fields": fields}
    except Exception as e:
        return {"status": "error", "message": f"视觉识别失败：{e}"}
