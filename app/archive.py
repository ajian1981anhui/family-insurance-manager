"""凭证档案维护（11）：断链自愈 heal_doc + 文件名随字段联动 sync_policy_docs。
命名规范见 util.archive_name（产品_被保人_起-止.pdf，2026-12-14 用户定）。
"""
from pathlib import Path

from util import archive_name


def _policy_info(conn, doc):
    return conn.execute(
        """SELECT p.product_name, p.insured_name, p.start_date, p.end_date,
                  s.name AS person_name FROM policies p
           LEFT JOIN persons s ON s.id = p.person_id WHERE p.id=?""",
        (doc["policy_id"],)).fetchone() if doc["policy_id"] else None


def heal_doc(conn, data_dir: Path, doc_id):
    """断链自愈：file_path 失效时三级找回（规范名 → 产品_被保人前缀 → 文件哈希），修 DB 返回路径。"""
    doc = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    if not doc:
        return None
    if (data_dir / doc["file_path"]).exists():
        return doc["file_path"]
    pdfs = data_dir / "pdfs"
    info = _policy_info(conn, doc)
    insured = ((info["insured_name"] or info["person_name"]) if info else "") or ""
    found = None
    if info:
        expected = archive_name(info["product_name"], insured, info["start_date"],
                                info["end_date"], doc["doc_type"] or "正本",
                                ext=Path(doc["file_path"]).suffix or ".pdf")
        if (pdfs / expected).exists():
            found = expected
    if not found and info:
        prefix = f"{(info['product_name'] or '').strip()}_{insured.strip()}_"
        hits = [p.name for p in pdfs.glob("*.pdf") if p.name.startswith(prefix)]
        if len(hits) == 1:
            found = hits[0]
    if not found and doc["file_hash"]:  # 兜底：内容哈希——用户任意改名也能找回
        import hashlib
        for p in pdfs.glob("*.pdf"):
            try:
                if hashlib.sha256(p.read_bytes()).hexdigest() == doc["file_hash"]:
                    found = p.name
                    break
            except OSError:
                continue
    if found:
        new_rel = f"pdfs/{found}"
        conn.execute("UPDATE documents SET file_path=? WHERE id=?", (new_rel, doc_id))
        return new_rel
    return None


def move_docs(conn, data_dir: Path, policy_id: int, to_trash: bool):
    """12-B：保单凭证文件 pdfs/ ↔ trash/ 搬家（"一起删"搬入 / 恢复搬回），同步 file_path。"""
    src_dir = data_dir / ("pdfs" if to_trash else "trash")
    dst_dir = data_dir / ("trash" if to_trash else "pdfs")
    dst_dir.mkdir(parents=True, exist_ok=True)
    used = {x.name for x in dst_dir.glob("*")} if dst_dir.exists() else set()
    for doc in conn.execute("SELECT id, file_path FROM documents WHERE policy_id=?", (policy_id,)):
        f = data_dir / doc["file_path"]
        if not f.exists():
            continue
        name = f.name
        if name in used:  # 防重名：_2、_3…
            stem, dot, ext = name.partition(".")
            i = 1
            while name in used:
                i += 1
                name = f"{stem}_{i}{dot}{ext}"
        used.add(name)
        try:
            f.rename(dst_dir / name)
            conn.execute("UPDATE documents SET file_path=? WHERE id=?",
                         (f"{'trash' if to_trash else 'pdfs'}/{name}", doc["id"]))
        except OSError:
            pass


def sync_policy_docs(conn, data_dir: Path, policy_id: int):
    """保单字段变更后：凭证先自愈再按规范名归位（改名 + 同步 DB 路径，防重 _2）。"""
    rows = conn.execute("SELECT * FROM documents WHERE policy_id=?", (policy_id,)).fetchall()
    if not rows:
        return
    info = _policy_info(conn, rows[0])
    if not info:
        return
    insured = (info["insured_name"] or info["person_name"] or "")
    used = {x.name for x in (data_dir / "pdfs").glob("*")} if (data_dir / "pdfs").exists() else set()
    for doc in rows:
        cur = heal_doc(conn, data_dir, doc["id"]) or doc["file_path"]
        used.discard(Path(cur).name)
        orig_ext = Path(cur).suffix or ".pdf"  # 保留真实扩展名，禁止把 .eml 改成 .pdf
        new_name = archive_name(info["product_name"], insured, info["start_date"],
                                info["end_date"], doc["doc_type"] or "正本", used, ext=orig_ext)
        used.add(new_name)
        if Path(cur).name != new_name:
            src = data_dir / cur
            if src.exists():
                try:
                    src.rename(data_dir / "pdfs" / new_name)
                    conn.execute("UPDATE documents SET file_path=? WHERE id=?",
                                 (f"pdfs/{new_name}", doc["id"]))
                except OSError:
                    pass
