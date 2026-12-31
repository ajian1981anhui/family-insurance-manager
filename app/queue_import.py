"""通道①落库脚本：WorkBuddy 会话提取后，把字段写进待确认队列。
用法：echo '{"product_name":"...","insured_name":"..."}' | python app/queue_import.py
可选字段：pdf=/路径/原件.pdf（会一并存档并挂到该记录）。
只写 pending=1 待确认记录，绝不直接进正式列表（F3）。
"""
import json
import os
import shutil
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))
import db  # noqa: E402
import validate  # noqa: E402
from util import archive_name, now_iso  # noqa: E402


def _resolve_data_dir() -> Path:
    def _exp(s: str) -> Path:
        return Path(os.path.expandvars((s or "").strip())).expanduser()
    if os.environ.get("BXS_DATA_DIR"):
        return _exp(os.environ["BXS_DATA_DIR"])
    ptr = APP_DIR.parent / "数据目录.txt"
    if ptr.exists():
        line = ptr.read_text(encoding="utf-8").strip()
        if line:
            p = _exp(line)
            if p.is_absolute():
                return p
    return Path.home() / "Documents" / "家庭保单数据"


DATA_DIR = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else _resolve_data_dir()


def main():
    payload = json.loads(sys.stdin.read())
    pdf = payload.pop("pdf", None)
    fields, err = validate.validate_policy(payload)
    if err:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        sys.exit(1)
    db.init(DATA_DIR)  # 容错迁移（老库补列）
    conn = db.connect(DATA_DIR)
    cur = conn.execute(
        """INSERT INTO policies(person_id, policyholder, insurer, product_name, insurance_type,
           is_short, policy_no, sum_insured, premium, payment_method, start_date, end_date,
           status, replaces_id, source, pending, field_sources, insured_name, created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (fields["person_id"], fields["policyholder"], fields["insurer"], fields["product_name"],
         fields["insurance_type"], fields["is_short"], fields["policy_no"], fields["sum_insured"],
         fields["premium"], fields["payment_method"], fields["start_date"], fields["end_date"],
         fields["status"], fields["replaces_id"], "AI", 1, "", fields["insured_name"], now_iso()))
    pid = cur.lastrowid
    doc_id = None
    if pdf:
        src = Path(pdf).expanduser()
        if src.exists():
            used = {x.name for x in (DATA_DIR / "pdfs").glob("*")} if (DATA_DIR / "pdfs").exists() else set()
            fname = archive_name(fields["product_name"], fields["insured_name"],
                                 fields["start_date"], fields["end_date"], "正本", used)
            rel = Path("pdfs") / fname  # 标准命名：产品_被保人_起-止.pdf
            (DATA_DIR / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, DATA_DIR / rel)
            import hashlib
            h = hashlib.sha256(src.read_bytes()).hexdigest()
            cur = conn.execute(
                "INSERT INTO documents(policy_id, file_path, doc_type, uploaded_at, file_hash, extract_status)"
                " VALUES(?,?,?,?,?,'已提取')",
                (pid, str(rel).replace("\\", "/"), "正本", now_iso(), h))
            doc_id = cur.lastrowid
    conn.commit()
    conn.close()
    print(json.dumps({"ok": True, "pending_id": pid, "document_id": doc_id}, ensure_ascii=False))


if __name__ == "__main__":
    main()
