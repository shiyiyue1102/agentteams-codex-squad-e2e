#!/usr/bin/env python3
"""SQLite 数据访问层：建表、CRUD、搜索/筛选/分页查询。

仅使用 Python 标准库。每个请求新建连接、用完即关，
数据全部持久化在 SQLite 文件中（禁止 :memory:）。
"""

import math
import sqlite3
from datetime import datetime, timezone

# 合法枚举（与 CHECK 约束、服务端校验保持一致）
VALID_STATUS = ("todo", "in_progress", "done")
VALID_PRIORITY = ("high", "medium", "low")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT    NOT NULL,
    status     TEXT    NOT NULL DEFAULT 'todo'
               CHECK (status   IN ('todo','in_progress','done')),
    priority   TEXT    NOT NULL DEFAULT 'medium'
               CHECK (priority IN ('high','medium','low')),
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_status  ON items(status);
CREATE INDEX IF NOT EXISTS idx_items_created ON items(created_at, id);
"""


def now_iso():
    """返回 ISO-8601 UTC 秒级时间戳，如 2026-11-28T21:30:00Z。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(db_path):
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path):
    """建表与索引（幂等）。服务启动时调用一次。"""
    conn = connect(db_path)
    try:
        conn.executescript(_SCHEMA)
        conn.commit()
    finally:
        conn.close()


def _row_to_item(row):
    return {
        "id": row["id"],
        "title": row["title"],
        "status": row["status"],
        "priority": row["priority"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_item(db_path, title, status="todo", priority="medium"):
    """新增事项，返回完整 Item dict。title 必须已 strip 并通过校验。"""
    ts = now_iso()
    conn = connect(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO items (title, status, priority, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (title, status, priority, ts, ts),
        )
        conn.commit()
        return {
            "id": cur.lastrowid,
            "title": title,
            "status": status,
            "priority": priority,
            "created_at": ts,
            "updated_at": ts,
        }
    finally:
        conn.close()


def get_item(db_path, item_id):
    """按 id 查询，返回 Item dict；不存在返回 None。"""
    conn = connect(db_path)
    try:
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return _row_to_item(row) if row else None
    finally:
        conn.close()


def update_item(db_path, item_id, updates):
    """部分更新。updates 为 title/status/priority 的非空子集。

    返回更新后的完整 Item dict；id 不存在返回 None。
    updated_at 刷新，created_at 与 id 不变。
    """
    allowed = ("title", "status", "priority")
    fields = {k: v for k, v in updates.items() if k in allowed}
    if not fields:
        raise ValueError("updates 至少包含一个可更新字段")
    conn = connect(db_path)
    try:
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            return None
        ts = now_iso()
        set_parts = [f"{k} = ?" for k in fields] + ["updated_at = ?"]
        params = list(fields.values()) + [ts, item_id]
        conn.execute(
            f"UPDATE items SET {', '.join(set_parts)} WHERE id = ?", params
        )
        conn.commit()
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return _row_to_item(row)
    finally:
        conn.close()


def delete_item(db_path, item_id):
    """物理删除。返回 True 表示删除成功；False 表示 id 不存在。"""
    conn = connect(db_path)
    try:
        cur = conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def escape_like(keyword):
    """将 LIKE 通配符 % _ \\ 转义为字面量（配合 ESCAPE '\\' 使用）。"""
    return (
        keyword.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def list_items(db_path, status=None, q=None, page=1, page_size=10,
               priority=None):
    """状态筛选 + 优先级筛选 + 标题关键词搜索（大小写不敏感子串）+ 分页。

    priority 为 None/空串时不过滤；非空时必须已是合法枚举值
    （high/medium/low，由服务端权威校验后透传），与 status/q 按 AND 组合。
    排序固定为 created_at DESC, id DESC（分页确定性）。
    返回 (items, total, total_pages)。page 超出末页时 items 为空列表。
    """
    where = []
    params = []
    if status:
        where.append("status = ?")
        params.append(status)
    if priority:
        where.append("priority = ?")
        params.append(priority)
    if q:
        where.append("title LIKE ? ESCAPE '\\'")
        params.append("%" + escape_like(q) + "%")
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    conn = connect(db_path)
    try:
        total = conn.execute(
            f"SELECT COUNT(*) AS n FROM items {where_sql}", params
        ).fetchone()["n"]
        total_pages = max(1, math.ceil(total / page_size))
        offset = (page - 1) * page_size
        rows = conn.execute(
            f"SELECT * FROM items {where_sql}"
            " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            params + [page_size, offset],
        ).fetchall()
        return [_row_to_item(r) for r in rows], total, total_pages
    finally:
        conn.close()
