"""日期工具：北京时间划日；到期日当天有效，次日起算过期（F10）。"""
import os
from datetime import datetime, timedelta, timezone

TZ_BEIJING = timezone(timedelta(hours=8))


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
