"""SQLite 数据层：建表 + 连接。表结构依据 02 模块 plan，本模块先建空表（F1）。"""
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS persons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    role TEXT DEFAULT '',
    note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER,
    policyholder TEXT DEFAULT '',
    insurer TEXT DEFAULT '',
    product_name TEXT DEFAULT '',
    insurance_type TEXT DEFAULT '',
    is_short INTEGER DEFAULT 1,
    policy_no TEXT DEFAULT '',
    sum_insured REAL DEFAULT 0,
    premium REAL DEFAULT 0,
    payment_method TEXT DEFAULT '',
    start_date TEXT DEFAULT '',
    end_date TEXT DEFAULT '',
    status TEXT DEFAULT '生效中',
    replaces_id INTEGER,
    source TEXT DEFAULT '人工',
    pending INTEGER DEFAULT 0,
    created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS op_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER,
    action TEXT NOT NULL,
    detail TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER,
    file_path TEXT NOT NULL,
    doc_type TEXT DEFAULT '正本',
    uploaded_at TEXT DEFAULT ''
);
"""


def connect(data_dir: Path) -> sqlite3.Connection:
    db_path = Path(data_dir) / "baoxian.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")  # 双端同时看不锁库
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init(data_dir: Path):
    data_dir = Path(data_dir)
    (data_dir / "pdfs").mkdir(parents=True, exist_ok=True)
    (data_dir / "backups").mkdir(parents=True, exist_ok=True)
    (data_dir / "trash").mkdir(parents=True, exist_ok=True)  # 12-B 回收站文件暂存
    conn = connect(data_dir)
    conn.executescript(SCHEMA)
    # 02 模块补列（容错迁移：已有列自动跳过）
    for stmt in (
        "ALTER TABLE documents ADD COLUMN file_hash TEXT DEFAULT ''",
        "ALTER TABLE documents ADD COLUMN extract_json TEXT DEFAULT ''",
        "ALTER TABLE documents ADD COLUMN extract_status TEXT DEFAULT '未提取'",
        "ALTER TABLE policies ADD COLUMN field_sources TEXT DEFAULT ''",
        "ALTER TABLE policies ADD COLUMN insured_name TEXT DEFAULT ''",
        "ALTER TABLE policies ADD COLUMN sort_order INTEGER DEFAULT 0",  # 10 手动排序
        "ALTER TABLE policies ADD COLUMN deleted_at TEXT",  # 12 回收站（NULL=在册）
    ):
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError:
            pass
    conn.commit()
    conn.close()
