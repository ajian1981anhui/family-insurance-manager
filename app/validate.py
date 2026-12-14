"""字段校验（F8）：日期格式、金额非负、到期≥生效、状态枚举。01/02 共用。"""
import re

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STATUSES = {"生效中", "已满期", "已退保", "被替换"}
INSURANCE_TYPES = {"意外", "医疗", "重疾", "寿险", "社保"}  # F2 定死五类（F8 校验）
# F2 固定 13 项字段白名单（F10：身份证号等多余字段一律丢弃）
FIELD_WHITELIST = ("person_id", "insured_name", "policyholder", "insurer", "product_name",
                   "insurance_type", "is_short", "policy_no", "sum_insured", "premium",
                   "payment_method", "start_date", "end_date", "status", "replaces_id")


def num(v, field):
    if v in (None, ""):
        return 0.0, None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None, f"{field}必须是数字"
    if f < 0:
        return None, f"{field}不能为负数"
    return f, None


def date(v, field):
    if not v:
        return "", None
    if not DATE_RE.match(str(v)):
        return None, f"{field}格式应为 YYYY-MM-DD"
    return str(v), None


def validate_policy(body):
    """返回 (fields, err)。fields 只含白名单字段。"""
    start, err = date(body.get("start_date"), "生效日")
    if err:
        return None, err
    end, err = date(body.get("end_date"), "到期日")
    if err:
        return None, err
    if start and end and end < start:
        return None, "到期日不能早于生效日"
    sum_insured, err = num(body.get("sum_insured"), "保额")
    if err:
        return None, err
    premium, err = num(body.get("premium"), "保费")
    if err:
        return None, err
    status = body.get("status") or "生效中"
    if status not in STATUSES:
        return None, f"状态只能是：{'/'.join(sorted(STATUSES))}"
    ins_type = (body.get("insurance_type") or "").strip()
    if ins_type and ins_type not in INSURANCE_TYPES:
        return None, f"险种只能是：{'/'.join(sorted(INSURANCE_TYPES))}（可留空）"
    try:
        is_short = int(body.get("is_short", 1))
    except (TypeError, ValueError):
        return None, "短险标志只能是 0 或 1"
    if is_short not in (0, 1):
        return None, "短险标志只能是 0 或 1"
    person_id = body.get("person_id")
    if person_id in ("", None):
        person_id = None
    else:
        try:
            person_id = int(person_id)
        except (TypeError, ValueError):
            return None, "成员编号只能是数字"
    replaces_id = body.get("replaces_id")
    if replaces_id in ("", None):
        replaces_id = None
    else:
        try:
            replaces_id = int(replaces_id)
        except (TypeError, ValueError):
            return None, "关联老单编号只能是数字"
    return {
        "person_id": person_id,
        "insured_name": (body.get("insured_name") or "")[:50],
        "policyholder": (body.get("policyholder") or "")[:50],
        "insurer": (body.get("insurer") or "")[:100],
        "product_name": (body.get("product_name") or "").strip()[:100],
        "insurance_type": (body.get("insurance_type") or "")[:20],
        "is_short": is_short,
        "policy_no": (body.get("policy_no") or "")[:50],
        "sum_insured": sum_insured,
        "premium": premium,
        "payment_method": (body.get("payment_method") or "")[:20],
        "start_date": start,
        "end_date": end,
        "status": status,
        "replaces_id": replaces_id,
    }, None
