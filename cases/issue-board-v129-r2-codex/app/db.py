"""SQLite 数据访问层：连接管理、建表、CRUD、筛选与分页查询。

契约要点（analysis 第 5 节）：
- 单表 ``items``，DDL 与索引固定；
- 时间戳为 ISO-8601 UTC 秒精度（``YYYY-MM-DDTHH:MM:SSZ``）；
- 每次写在返回 HTTP 响应之前 ``commit()``，保证强杀进程后数据仍在；
- 每请求新建连接、``finally`` 关闭，多线程下不复用连接。
"""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ITEM_FIELDS = ("id", "title", "status", "priority", "created_at", "updated_at")

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT    NOT NULL CHECK (length(title) > 0 AND length(title) <= 80),
    status     TEXT    NOT NULL DEFAULT 'todo'   CHECK (status   IN ('todo','doing','done')),
    priority   TEXT    NOT NULL DEFAULT 'medium' CHECK (priority IN ('low','medium','high')),
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
CREATE INDEX IF NOT EXISTS idx_items_created ON items(created_at DESC, id DESC);
"""

_SELECT_COLUMNS = "id, title, status, priority, created_at, updated_at"


def utc_now():
    """ISO-8601 UTC 秒精度时间戳，形如 2026-11-28T21:40:00Z。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_db_path(raw):
    """把 ``--db`` 解析为绝对路径（相对路径以当前工作目录为基准）。"""
    return Path(str(raw)).expanduser().resolve()


def ensure_parent(db_path):
    """数据库父目录不存在时自动创建。"""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)


def connect(db_path):
    """新建一个连接；启用 WAL 以提升并发读写体验（失败则回退默认日志模式）。"""
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error:
        pass
    return conn


def init_schema(conn):
    """建表与索引（幂等）。"""
    conn.executescript(SCHEMA)
    conn.commit()


def row_to_item(row):
    return {name: row[name] for name in ITEM_FIELDS}


def create_item(conn, title, status, priority):
    now = utc_now()
    cursor = conn.execute(
        "INSERT INTO items (title, status, priority, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (title, status, priority, now, now),
    )
    conn.commit()
    return get_item(conn, cursor.lastrowid)


def get_item(conn, item_id):
    row = conn.execute("SELECT %s FROM items WHERE id = ?" % _SELECT_COLUMNS, (item_id,)).fetchone()
    return row_to_item(row) if row is not None else None


def update_item(conn, item_id, updates):
    """部分更新；成功返回更新后的完整 Item，记录不存在返回 None。"""
    if get_item(conn, item_id) is None:
        return None
    columns = ", ".join("%s = ?" % name for name in updates)
    values = list(updates.values())
    conn.execute(
        "UPDATE items SET %s, updated_at = ? WHERE id = ?" % columns,
        values + [utc_now(), item_id],
    )
    conn.commit()
    return get_item(conn, item_id)


def delete_item(conn, item_id):
    cursor = conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
    conn.commit()
    return cursor.rowcount > 0


def list_items(conn, page, page_size, status="all", q=""):
    """筛选 + 分页查询，返回列表信封（items/page/page_size/total/total_pages）。"""
    where, params = [], []
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("lower(title) LIKE lower(?) ESCAPE '\\'")
        params.append("%" + escaped + "%")
    if status and status != "all":
        where.append("status = ?")
        params.append(status)

    clause = ("WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute("SELECT COUNT(*) FROM items %s" % clause, params).fetchone()[0]
    total_pages = max(1, -(-total // page_size))
    rows = conn.execute(
        "SELECT %s FROM items %s ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?" % (_SELECT_COLUMNS, clause),
        params + [page_size, (page - 1) * page_size],
    ).fetchall()
    return {
        "items": [row_to_item(row) for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": total_pages,
    }
