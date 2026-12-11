"""一键导出（F6）：zip = SQLite + pdfs/ + CSV 清单（成员表、保单表）。
CSV 用 utf-8-sig（Excel 打开不乱码）；不含身份证号类字段（F3 of 06）。
"""
import csv
import io
import sqlite3
import zipfile
from pathlib import Path

from util import today


def export_zip(data_dir: Path) -> Path:
    data_dir = Path(data_dir)
    out = data_dir / "backups" / f"保单备份_{today().replace('-', '')}.zip"
    conn = sqlite3.connect(str(data_dir / "baoxian.db"))
    conn.row_factory = sqlite3.Row

    def table_csv(table: str) -> bytes:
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

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(data_dir / "baoxian.db", "baoxian.db")
        pdfs = data_dir / "pdfs"
        for f in sorted(pdfs.rglob("*")):
            if f.is_file():
                z.write(f, str(Path("pdfs") / f.relative_to(pdfs)))
        z.writestr("csv/成员表.csv", table_csv("persons"))
        z.writestr("csv/保单表.csv", table_csv("policies"))
    conn.close()
    return out
