"""03 全家保障总览：矩阵聚合 + 三向查询（纯查询，不改数据）。
口径（spec F2/F4）：矩阵只算「生效中」且未过期；社保单列；历史（已满期/已退保/被替换/过期）单独区。
红线（F10）：本模块不产出任何保险建议文案——只报事实。
"""
from util import is_expired

TYPES = ["意外", "医疗", "重疾", "寿险", "社保"]


def _is_active(p) -> bool:
    return p["status"] == "生效中" and not (p["end_date"] and is_expired(p["end_date"]))


def _shape(p, person_name, history):
    from util import days_to_expiry
    return {
        "id": p["id"], "person_id": p["person_id"], "insured_name": person_name,
        "product_name": p["product_name"], "insurance_type": p["insurance_type"],
        "insurer": p["insurer"], "start_date": p["start_date"], "end_date": p["end_date"],
        "premium": p["premium"], "sum_insured": p["sum_insured"], "status": p["status"],
        "expired": bool(p["end_date"] and is_expired(p["end_date"])),
        "days_left": days_to_expiry(p["end_date"]) if p["end_date"] else None,
        "is_short": p["is_short"], "replaces_id": p["replaces_id"],
        "documents": [dict(x) for x in p["documents"]] if p["documents"] else [],
        "history": history,
    }


def _load(conn):
    persons = [dict(r) for r in conn.execute("SELECT id, name, role FROM persons ORDER BY id")]
    policies = []
    for r in conn.execute(
            "SELECT * FROM policies WHERE deleted_at IS NULL AND pending=0 ORDER BY end_date, id"):
        p = dict(r)
        p["documents"] = conn.execute(
            "SELECT id, file_path, doc_type FROM documents WHERE policy_id=?", (p["id"],)).fetchall()
        policies.append(p)
    return persons, policies


def build_overview(conn) -> dict:
    """矩阵 + 汇总条（三问A）+ 公司清单。"""
    from util import days_to_expiry
    persons, policies = _load(conn)
    rows, summary = [], {"premium": 0.0, "sum_insured": 0.0, "count": 0}
    insurers = set()
    person_premium = {}  # 每人年缴保费合计（方案B：保费列放最右）
    for p in policies:
        if p["insurer"]:
            insurers.add(p["insurer"])
        if _is_active(p):
            summary["premium"] += float(p["premium"] or 0)
            summary["sum_insured"] += float(p["sum_insured"] or 0)
            summary["count"] += 1
            person_premium[p["person_id"]] = person_premium.get(p["person_id"], 0.0) + float(p["premium"] or 0)
    for person in persons:
        cells = {}
        for t in TYPES:
            cell_ps = [p for p in policies
                       if p["person_id"] == person["id"] and p["insurance_type"] == t and _is_active(p)]
            # F5：格内任一短险 30 天内到期 → 角标（口径同 04）
            expiring = any(p["is_short"] and p["end_date"]
                           and 0 <= days_to_expiry(p["end_date"]) <= 30 for p in cell_ps)
            cells[t] = {"n": len(cell_ps), "expiring": expiring}
        rows.append({"person_id": person["id"], "name": person["name"],
                     "role": person["role"], "cells": cells,
                     "premium": round(person_premium.get(person["id"], 0.0), 2)})
    summary["premium"] = round(summary["premium"], 2)
    return {"types": TYPES, "rows": rows, "summary": summary,
            "insurers": sorted(insurers)}


def query_policies(conn, person_id=None, ins_type=None, company=None) -> dict:
    """三向查询（F6/F7/F8）：按人/按险种/按公司；历史折叠（三问A）。公司为包含匹配（三问A）。"""
    persons, policies = _load(conn)
    names = {p["id"]: p["name"] for p in persons}
    pid = int(person_id) if person_id not in (None, "", "null") else None
    items, history_items = [], []
    for p in policies:
        if pid is not None and p["person_id"] != pid:
            continue
        if ins_type and p["insurance_type"] != ins_type:
            continue
        if company and company not in (p["insurer"] or ""):
            continue
        rec = _shape(p, names.get(p["person_id"], ""), not _is_active(p))
        (history_items if rec["history"] else items).append(rec)
    return {"items": items, "history_items": history_items}
