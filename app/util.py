"""日期工具：北京时间划日；到期日当天有效，次日起算过期（F10）。凭证命名规范（2026-12-14）。"""
import os
import re
from datetime import datetime, timedelta, timezone

TZ_BEIJING = timezone(timedelta(hours=8))
_BAD_CHARS = re.compile(r'[\\/:*?"<>|]')


def today():
    """今天的日期（北京时间）。测试可用环境变量 BXS_TEST_TODAY=YYYY-MM-DD 模拟任意一天。"""
    override = os.environ.get("BXS_TEST_TODAY")
    if override:
        return override
    return datetime.now(TZ_BEIJING).date().isoformat()


def is_expired(end_date: str) -> bool:
    """到期日当天仍算有效；次日起算已过期。"""
    return today() > end_date


def days_to_expiry(end_date: str) -> int:
    """距到期还有多少天（负数=已过期天数）。"""
    d = datetime.strptime(end_date, "%Y-%m-%d").date() - datetime.strptime(today(), "%Y-%m-%d").date()
    return d.days


def now_iso() -> str:
    return datetime.now(TZ_BEIJING).strftime("%Y-%m-%d %H:%M:%S")


def archive_name(product, insured, start, end, doc_type="正本", used=None, ext=".pdf") -> str:
    """标准凭证名（2026-12-14 用户定）：产品_被保人_起-止[_类型][_N] + 真实扩展名"""
    def clean(s, fallback):
        s = _BAD_CHARS.sub("，", str(s or "").strip()) or fallback
        return s[:60]
    ext = ext if (ext and ext.startswith(".")) else ".pdf"
    name = f"{clean(product, '未命名')}_{clean(insured, '未知')}_" \
           f"{str(start or '').replace('-', '') or '00000000'}-{str(end or '').replace('-', '') or '长期'}"
    if doc_type and doc_type != "正本":
        name += "_" + clean(doc_type, "凭证")
    name += ext
    if used is not None:  # 同名防重：_2、_3…
        stem, dot, e = name.rpartition(".")
        candidate, i = name, 1
        while candidate in used:
            i += 1
            candidate = f"{stem}_{i}.{e}"
        name = candidate
    return name
