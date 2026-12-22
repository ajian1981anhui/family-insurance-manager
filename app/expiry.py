# -*- coding: utf-8 -*-
"""04 到期提醒与短险替换：看板聚合 + 历史回溯（纯查询，口径与 03 的 _is_active 同源）。
规则来源：docs/changes/04-到期提醒与短险替换/spec.md（12-10 定稿 + 12-18 三问拍板）。
"""
from util import days_to_expiry, is_expired

HISTORY_STATUSES = ("已满期", "已退保", "被替换")


def _load(conn):
    persons = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM persons")}
    policies = []
    for r in conn.execute(
            "SELECT * FROM policies WHERE deleted_at IS NULL AND pending=0 ORDER BY end_date, id"):
        p = dict(r)
        p["documents"] = [dict(x) for x in conn.execute(
            "SELECT id, file_path, doc_type FROM documents WHERE policy_id=?", (p["id"],))]
        policies.append(p)
    return persons, policies


def _is_active(p) -> bool:
    """生效中且未过期（同 03 口径：到期日当天仍算生效）。"""
    return p["status"] == "生效中" and not (p["end_date"] and is_expired(p["end_date"]))


def _shape(p, persons, replaced_by=None):
    rec = {
        "id": p["id"], "person_id": p["person_id"],
        "insured_name": persons.get(p["person_id"], p.get("insured_name") or ""),
        "product_name": p["product_name"], "insurance_type": p["insurance_type"],
        "insurer": p["insurer"], "start_date": p["start_date"], "end_date": p["end_date"],
        "premium": p["premium"], "sum_insured": p["sum_insured"], "status": p["status"],
        "is_short": p["is_short"], "replaces_id": p["replaces_id"],
        "days_left": days_to_expiry(p["end_date"]) if p["end_date"] else None,
        "expired": bool(p["end_date"] and is_expired(p["end_date"])),
        "documents": p["documents"],
    }
    if replaced_by:
        rec["replaced_by_id"] = replaced_by
        rec["replaced_by_name"] = replaced_by.get("_name") if isinstance(replaced_by, dict) else None
    return rec


def build_expiry(conn) -> dict:
    """到期看板（F1/F2/F10）+ 历史区（F7，含链式被替换标注）。"""
    persons, policies = _load(conn)
    # 替换回溯索引：老单 id → 新单
    rev = {p["replaces_id"]: p for p in policies if p.get("replaces_id")}
    soon7, soon30, far, renewal, history = [], [], [], [], []
    for p in policies:
        active = _is_active(p)
        days = days_to_expiry(p["end_date"]) if p["end_date"] else None
        # 历史区：状态已终态 或 日期已过（F11 自动判定）
        if p["status"] in HISTORY_STATUSES or (p["end_date"] and is_expired(p["end_date"])):
            by = rev.get(p["id"])
            if by is not None:
                by = {"id": by["id"], "_name": by["product_name"]}
            rec = _shape(p, persons, replaced_by=by)
            if by is not None:
                rec["replaced_by_id"] = by["id"]
                rec["replaced_by_name"] = by["_name"]
            history.append(rec)
            continue
        if not active:
            continue
        rec = _shape(p, persons)
        # F10 长险只进远期；F1/F2 分档（30 天档含 7 天档）
        if days is not None and days <= 7:
            soon7.append(rec)
            soon30.append(rec)
        elif days is not None and days <= 30:
            soon30.append(rec)
        else:
            far.append(rec)
        # F2 待续保：短险 ≤30 天
        if p["is_short"] and days is not None and days <= 30:
            renewal.append(rec)
    for lst in (soon7, soon30, far, renewal, history):
        lst.sort(key=lambda x: (x["days_left"] is None, x["days_left"] if x["days_left"] is not None else 0))
    return {"soon7": soon7, "soon30": soon30, "far": far,
            "renewal": renewal, "history": history}
