"""数据库层：SQLite 连接工厂、建表 DDL 与默认库路径解析。"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Union

PathLike = Union[str, Path]

MEMORY_DB = ":memory:"

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT    NOT NULL,
    status     TEXT    NOT NULL DEFAULT 'todo'
               CHECK (status IN ('todo', 'in_progress', 'done')),
    priority   TEXT    NOT NULL DEFAULT 'medium'
               CHECK (priority IN ('low', 'medium', 'high')),
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_items_status ON items (status);
"""


class DatabaseError(Exception):
    """数据库初始化相关的可预期错误（对外给出中文说明，不泄露堆栈）。"""


def resolve_default_db_path() -> Path:
    """默认数据库路径：<case 目录>/data/items.sqlite3（与启动时 CWD 无关）。"""
    case_dir = Path(__file__).resolve().parent.parent
    return case_dir / "data" / "items.sqlite3"


def connect(db_path: PathLike) -> sqlite3.Connection:
    """建立一条短连接：行工厂 + busy_timeout，避免并发写库直接失败。"""
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_database(db_path: PathLike) -> Path:
    """创建父目录（如缺失）并建表；已存在的库不会被清空。"""
    raw = str(db_path).strip()
    if raw == MEMORY_DB:
        raise DatabaseError(
            "不支持 --db :memory:：服务为每个请求单独建立连接，内存库无法在请求之间共享数据，"
            "请指定一个可写的文件路径。"
        )
    path = Path(db_path).expanduser()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = connect(path)
        try:
            conn.executescript(SCHEMA)
            conn.commit()
        finally:
            conn.close()
    except DatabaseError:
        raise
    except OSError as exc:
        raise DatabaseError(f"无法创建或写入数据库文件：{exc.strerror or exc}") from exc
    except sqlite3.Error as exc:
        raise DatabaseError(f"数据库初始化失败：{exc}") from exc
    return path.resolve()
