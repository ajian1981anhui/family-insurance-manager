"""一键导出（F6，2026-12-16 改）：zip = SQLite + CSV 清单（成员表、保单表）。
**不含 PDF**（用户定：PDF 在 data/pdfs/ 有固定存放地，导出只管表格数据）。
CSV 用 utf-8-sig（Excel 打开不乱码）；不含身份证号类字段（F3 of 06）。

2026-12-31 新增（换机迁移）：
- export_full_zip()  完整迁移包：db + csv + pdfs/ + emails/ + trash/ + manifest.json（可选 config）
- preview_zip()      导入预检：类型/计数/是否含设置
- restore_zip()      覆盖恢复：先自动备份当前 → 校验 → 替换（防 zip slip）
原有 export_zip()（表格备份）保持不变，两者并存。
"""
import csv
import io
import json
import os
import shutil
import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path

from util import TZ_BEIJING

_ALLOWED_TOP = {"csv", "pdfs", "emails", "trash"}
_ALLOWED_FILES = {"baoxian.db", "config.json", "manifest.json"}


def _table_csv(conn, table: str) -> bytes:
    rows = conn.execute(f"SELECT * FROM {table}").fetchall()
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=rows[0].keys())
        w.writeheader()
        for r in rows:
            w.writerow(dict(r))
    else:
        buf.write("")
    return buf.getvalue().encode("utf-8-sig")


def _safe_names(z: zipfile.ZipFile):
    """校验 zip 内路径：拒绝 ../、绝对路径、盘符（zip slip）。返回安全名字列表。"""
    names = []
    for n in z.namelist():
        norm = n.replace("\\", "/")
        parts = norm.split("/")
        if norm.startswith("/") or ".." in parts or (parts[0] and ":" in parts[0]):
            raise ValueError(f"备份包包含非法路径，已拒绝：{n}")
        names.append(norm)
    return names


def export_zip(data_dir: Path, out: Path = None) -> Path:
    """生成导出包。out=None → 写 backups\（备份到数据目录）；给定 out → 写指定位置（下载用临时文件）。"""
    data_dir = Path(data_dir)
    stamp = datetime.now(TZ_BEIJING).strftime("%Y%m%d_%H%M%S")  # 加时间戳，同日多次导出不互相覆盖
    if out is None:
        out = data_dir / "backups" / f"保单备份_{stamp}.zip"
    else:
        out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(data_dir / "baoxian.db"))
    conn.row_factory = sqlite3.Row

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(data_dir / "baoxian.db", "baoxian.db")
        z.writestr("csv/成员表.csv", _table_csv(conn, "persons"))
        z.writestr("csv/保单表.csv", _table_csv(conn, "policies"))
    conn.close()
    return out


def export_full_zip(data_dir: Path, out: Path = None, include_config: bool = False) -> Path:
    """完整迁移包：db + csv + pdfs/ + emails/ + trash/ + manifest.json（可选 config.json）。
    用途：换电脑整体搬家。恢复靠 restore_zip()。
    """
    data_dir = Path(data_dir)
    stamp = datetime.now(TZ_BEIJING).strftime("%Y%m%d_%H%M%S")
    if out is None:
        out = data_dir / "backups" / f"保单完整包_{stamp}.zip"
    else:
        out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(data_dir / "baoxian.db"))
    conn.row_factory = sqlite3.Row
    counts = {
        "policies": conn.execute("SELECT COUNT(*) c FROM policies").fetchone()["c"],
        "persons": conn.execute("SELECT COUNT(*) c FROM persons").fetchone()["c"],
    }
    file_counts = {"pdfs": 0, "emails": 0}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(data_dir / "baoxian.db", "baoxian.db")
        z.writestr("csv/成员表.csv", _table_csv(conn, "persons"))
        z.writestr("csv/保单表.csv", _table_csv(conn, "policies"))
        for sub in ("pdfs", "emails", "trash"):
            d = data_dir / sub
            if not d.exists():
                continue
            for f in sorted(d.rglob("*")):
                if f.is_file():
                    arc = f"{sub}/" + str(f.relative_to(d)).replace("\\", "/")
                    z.write(f, arc)
                    if sub == "pdfs":
                        file_counts["pdfs"] += 1
                    elif sub == "emails":
                        file_counts["emails"] += 1
        if include_config and (data_dir / "config.json").exists():
            z.write(data_dir / "config.json", "config.json")
        manifest = {"type": "full", "version": 1, "app": "family-insurance-manager",
                    "exported_at": datetime.now(TZ_BEIJING).isoformat(),
                    "counts": dict(counts, **file_counts),
                    "has_config": bool(include_config)}
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    conn.close()
    return out


def preview_zip(zip_path) -> dict:
    """导入预检：识别包类型/计数/是否含设置。不改动任何数据。"""
    try:
        z = zipfile.ZipFile(str(zip_path))
    except (OSError, zipfile.BadZipFile):
        return {"ok": False, "error": "不是有效的 zip 文件"}
    with z:
        try:
            names = _safe_names(z)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if "baoxian.db" not in names:
            return {"ok": False, "error": "包里没有 baoxian.db，不是本系统的备份包"}
        has_config = "config.json" in names
        pdfs = sum(1 for n in names if n.startswith("pdfs/") and n.lower().endswith(".pdf"))
        emails = sum(1 for n in names if n.startswith("emails/") and not n.endswith("/"))
        # 从包内 db 读真实计数（不看文件名猜）
        tmp_db = Path(str(zip_path)).parent / "_preview_probe.db"
        try:
            tmp_db.write_bytes(z.read("baoxian.db"))
            c = sqlite3.connect(str(tmp_db))
            policies = c.execute("SELECT COUNT(*) FROM policies").fetchone()[0]
            persons = c.execute("SELECT COUNT(*) FROM persons").fetchone()[0]
            c.close()
        except (sqlite3.Error, KeyError, OSError) as e:
            return {"ok": False, "error": f"备份包里的数据库无法读取：{e}"}
        finally:
            tmp_db.unlink(missing_ok=True)
        manifest = {}
        if "manifest.json" in names:
            try:
                manifest = json.loads(z.read("manifest.json").decode("utf-8"))
            except (ValueError, KeyError):
                manifest = {}
        return {"ok": True,
                "type": manifest.get("type") or ("full" if pdfs else "light"),
                "exported_at": manifest.get("exported_at", ""),
                "counts": {"policies": policies, "persons": persons,
                           "pdfs": pdfs, "emails": emails},
                "has_config": has_config}


def restore_zip(zip_path, data_dir: Path, with_config: bool = False) -> dict:
    """覆盖恢复到 data_dir。破坏性操作：
    ① 预检 ② 解压到临时目录并校验 db ③ 自动备份当前状态（含设置）④ 替换。
    config.json 仅在 with_config 且包内有时才替换。
    """
    data_dir = Path(data_dir)
    info = preview_zip(zip_path)
    if not info.get("ok"):
        return {"ok": False, "error": info.get("error", "备份包无法识别")}
    tmp = data_dir / ".import_tmp" / "extract"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(str(zip_path)) as z:
            names = _safe_names(z)
            for n in names:
                top = n.split("/")[0]
                if top not in _ALLOWED_TOP and n not in _ALLOWED_FILES:
                    continue  # 未知条目不落地
                dest = tmp / n
                if n.endswith("/"):
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(n) as src, open(dest, "wb") as dst:
                    shutil.copyfileobj(src, dst)
        src_db = tmp / "baoxian.db"
        if not src_db.exists():
            return {"ok": False, "error": "备份包损坏：缺 baoxian.db"}
        try:
            c = sqlite3.connect(str(src_db))
            policies = c.execute("SELECT COUNT(*) FROM policies").fetchone()[0]
            persons = c.execute("SELECT COUNT(*) FROM persons").fetchone()[0]
            c.close()
        except sqlite3.Error as e:
            return {"ok": False, "error": f"备份包里的数据库无法读取：{e}"}
        # 覆盖前自动备份当前状态（含设置，本地留存）。
        # 新机器空目录/坏库没有可备份的东西 → 跳过（不能因此拦住恢复）。
        auto_name = ""
        cur = data_dir / "baoxian.db"
        if cur.exists():
            try:
                c = sqlite3.connect(str(cur))
                has_tbl = c.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='policies'").fetchone()
                c.close()
            except sqlite3.Error:
                has_tbl = None
            if has_tbl:
                stamp = datetime.now(TZ_BEIJING).strftime("%Y%m%d_%H%M%S")
                auto = export_full_zip(
                    data_dir, include_config=True,
                    out=data_dir / "backups" / f"保单完整包_恢复前自动备份_{stamp}.zip")
                auto_name = auto.name
        # ① 换库（连 wal/shm 一起清，防旧日志污染新库）
        for suf in ("", "-wal", "-shm"):
            p = data_dir / f"baoxian.db{suf}"
            if p.exists():
                p.unlink()
        os.replace(src_db, data_dir / "baoxian.db")
        # ② 换文件目录（仅包内有的才换；表格包不动 pdfs/emails）
        restored_pdfs = 0
        for sub in ("pdfs", "emails", "trash"):
            s = tmp / sub
            if not s.exists():
                continue
            dst = data_dir / sub
            if dst.exists():
                shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(s, dst)
            if sub == "pdfs":
                restored_pdfs = sum(1 for f in dst.rglob("*.pdf"))
        # ③ 设置（可选）
        config_restored = False
        if with_config and info.get("has_config") and (tmp / "config.json").exists():
            shutil.copy2(tmp / "config.json", data_dir / "config.json")
            config_restored = True
        return {"ok": True, "type": info["type"],
                "restored_policies": policies, "restored_persons": persons,
                "restored_pdfs": restored_pdfs, "config_restored": config_restored,
                "auto_backup": auto_name}
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        return {"ok": False, "error": f"恢复失败：{e}"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
