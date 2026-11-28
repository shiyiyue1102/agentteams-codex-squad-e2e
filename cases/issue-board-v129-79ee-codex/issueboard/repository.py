"""数据访问层：全部 SQL 使用占位符参数绑定，不拼接用户输入。"""

from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Optional, Sequence

SELECT_COLUMNS = "id, title, status, priority, created_at, updated_at"

_INSERT_SQL = (
    "INSERT INTO items (title, status, priority, created_at, updated_at) "
    "VALUES (?, ?, ?, ?, ?)"
)
_FETCH_SQL = f"SELECT {SELECT_COLUMNS} FROM items WHERE id = ?"
_UPDATE_SQL = (
    "UPDATE items SET title = ?, status = ?, priority = ?, updated_at = ? WHERE id = ?"
)
_DELETE_SQL = "DELETE FROM items WHERE id = ?"
_LIKE_CLAUSE = "lower(title) LIKE lower(?) ESCAPE '\\'"


def escape_like(keyword: str) -> str:
    """把 \\ % _ 转义为字面量，配合 ESCAPE '\\' 使用。"""
    escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _where(status: Optional[str], keyword: Optional[str]) -> tuple[str, List[Any]]:
    clauses: List[str] = []
    params: List[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if keyword is not None:
        clauses.append(_LIKE_CLAUSE)
        params.append(escape_like(keyword))
    if not clauses:
        return "", params
    return " WHERE " + " AND ".join(clauses), params


def insert_item(
    conn: sqlite3.Connection,
    *,
    title: str,
    status: str,
    priority: str,
    created_at: str,
    updated_at: str,
) -> int:
    cur = conn.execute(
        _INSERT_SQL, (title, status, priority, created_at, updated_at)
    )
    conn.commit()
    return int(cur.lastrowid)


def fetch_item(conn: sqlite3.Connection, item_id: int) -> Optional[sqlite3.Row]:
    cur = conn.execute(_FETCH_SQL, (item_id,))
    return cur.fetchone()


def update_item(
    conn: sqlite3.Connection,
    item_id: int,
    *,
    title: str,
    status: str,
    priority: str,
    updated_at: str,
) -> bool:
    cur = conn.execute(
        _UPDATE_SQL, (title, status, priority, updated_at, item_id)
    )
    conn.commit()
    return cur.rowcount == 1


def delete_item(conn: sqlite3.Connection, item_id: int) -> bool:
    cur = conn.execute(_DELETE_SQL, (item_id,))
    conn.commit()
    return cur.rowcount == 1


def count_items(
    conn: sqlite3.Connection,
    *,
    status: Optional[str] = None,
    keyword: Optional[str] = None,
) -> int:
    where, params = _where(status, keyword)
    cur = conn.execute(f"SELECT COUNT(*) FROM items{where}", params)
    row = cur.fetchone()
    return int(row[0])


def query_items(
    conn: sqlite3.Connection,
    *,
    status: Optional[str] = None,
    keyword: Optional[str] = None,
    limit: int = 10,
    offset: int = 0,
) -> Sequence[sqlite3.Row]:
    where, params = _where(status, keyword)
    sql = f"SELECT {SELECT_COLUMNS} FROM items{where} ORDER BY id DESC LIMIT ? OFFSET ?"
    cur = conn.execute(sql, (*params, limit, offset))
    return cur.fetchall()


def row_to_item(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": int(row["id"]),
        "title": row["title"],
        "status": row["status"],
        "priority": row["priority"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
