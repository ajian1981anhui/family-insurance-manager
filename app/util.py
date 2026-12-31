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


def data_health_warning(data_dir) -> str:
    """数据目录健康自检（2026-12-31）：库空但 pdfs/ 有文件 = 数据目录可能被合并/覆盖过。
    返回警告文案；空字符串 = 正常。典型事故：改名数据文件夹测试 → 程序新建空目录 → 改回时
    Windows 合并文件夹，空库覆盖真库、凭证却合并进来了（本次真实事故）。
    """
    from pathlib import Path
    data_dir = Path(data_dir)
    pdfs_dir = data_dir / "pdfs"
    n_pdfs = len(list(pdfs_dir.glob("*.pdf"))) if pdfs_dir.exists() else 0
    if n_pdfs == 0:
        return ""
    try:
        import sqlite3
        c = sqlite3.connect(str(data_dir / "baoxian.db"))
        pol = c.execute("SELECT COUNT(*) FROM policies").fetchone()[0]
        doc = c.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        c.close()
    except Exception:
        return f"⚠️ 数据库无法读取，但发现 {n_pdfs} 个凭证文件——请检查数据目录：{data_dir}"
    if pol == 0 and doc == 0:
        return (f"⚠️ 数据库为空，但发现 {n_pdfs} 个凭证文件——数据目录可能被合并/覆盖过。"
                f"请到 设置 →「完整包备份与换机导入」，用 backups\\ 里的备份恢复（换机导入）。")
    return ""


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
