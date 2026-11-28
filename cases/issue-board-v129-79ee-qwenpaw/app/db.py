"""SQLite 存储层（design-spec §4）。

设计要点：
- 单文件 SQLite；首次启动自动建库建表，应用不依赖预先存在的 db 文件。
- 每次操作使用独立连接（``ThreadingHTTPServer`` 下线程安全），写操作串行化并立即 commit，
  保证进程被 SIGINT / kill 后重启数据不丢失。
- 时间戳为 ISO-8601 UTC 微秒字符串（``YYYY-MM-DDTHH:MM:SS.ffffffZ``），排序按字符串序即时间序。
- 排序表达式采用白名单映射，绝不拼接外部输入，避免 SQL 注入。
"""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional

from .validation import (
    DEFAULT_PRIORITY,
    DEFAULT_STATUS,
    PRIORITY_VALUES,
    STATUS_VALUES,
)

TIME_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"

SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS issues (
      id          INTEGER PRIMARY KEY AUTOINCREMENT,
      title       TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 80),
      description TEXT NOT NULL DEFAULT '',
      status      TEXT NOT NULL DEFAULT 'todo'
                  CHECK (status IN ('todo', 'doing', 'done')),
      priority    TEXT NOT NULL DEFAULT 'medium'
                  CHECK (priority IN ('low', 'medium', 'high')),
      created_at  TEXT NOT NULL,
      updated_at  TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_issues_status  ON issues(status)",
    "CREATE INDEX IF NOT EXISTS idx_issues_updated ON issues(updated_at, id)",
)

_COLUMNS = "id, title, description, status, priority, created_at, updated_at"

# 排序字段白名单：priority 使用固定 rank（low=1 < medium=2 < high=3）
_SORT_EXPRESSIONS = {
    "id": "id",
    "created_at": "created_at",
    "updated_at": "updated_at",
    "status": "status",
    "priority": (
        "CASE priority "
        "WHEN 'low' THEN 1 "
        "WHEN 'medium' THEN 2 "
        "WHEN 'high' THEN 3 "
        "ELSE 4 END"
    ),
}


def utcnow_text() -> str:
    """当前 UTC 时间，ISO-8601 微秒 + Z 后缀。"""
    return datetime.now(timezone.utc).strftime(TIME_FORMAT)


def next_timestamp(previous: Optional[str] = None) -> str:
    """生成新时间戳；若与 ``previous`` 相同或更早，则在其基础上 +1 微秒。

    微秒精度让“编辑后 updated_at 变化”可以被测试确定性地断言。
    """
    text = utcnow_text()
    if not previous:
        return text
    try:
        previous_dt = datetime.strptime(previous, TIME_FORMAT).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return text
    if text <= previous:
        text = (previous_dt + timedelta(microseconds=1)).strftime(TIME_FORMAT)
    return text


def row_to_issue(row: sqlite3.Row) -> Dict[str, Any]:
    """按契约字段顺序输出 Issue 对象。"""
    return {
        "id": int(row["id"]),
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "priority": row["priority"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def order_clause(sort: str, order: str) -> str:
    """构造 ORDER BY 片段；始终追加稳定次级键 ``id ASC``。"""
    expression = _SORT_EXPRESSIONS.get(sort, _SORT_EXPRESSIONS["updated_at"])
    direction = "ASC" if str(order).lower() == "asc" else "DESC"
    if expression == "id":
        return "id ASC" if direction == "ASC" else "id DESC"
    return f"{expression} {direction}, id ASC"


class IssueStore(object):
    """单文件 SQLite 事项存储。"""

    def __init__(self, db_path: str) -> None:
        self.db_path = os.path.abspath(db_path)
        self._write_lock = threading.Lock()
        parent = os.path.dirname(self.db_path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        self._init_schema()

    # -- 连接管理 ---------------------------------------------------------

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=5000")
            yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._write_lock, self._connection() as conn:
            for statement in SCHEMA_STATEMENTS:
                conn.execute(statement)
            conn.commit()

    # -- 写操作 -----------------------------------------------------------

    def create_issue(
        self,
        title: str,
        description: str = "",
        status: str = DEFAULT_STATUS,
        priority: str = DEFAULT_PRIORITY,
    ) -> Dict[str, Any]:
        timestamp = next_timestamp()
        with self._write_lock, self._connection() as conn:
            cursor = conn.execute(
                "INSERT INTO issues (title, description, status, priority, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (title, description, status, priority, timestamp, timestamp),
            )
            conn.commit()
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM issues WHERE id = ?", (cursor.lastrowid,)
            ).fetchone()
        return row_to_issue(row)

    def update_issue(
        self, issue_id: int, fields: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """部分更新；``fields`` 为空时不改动任何数据（含 updated_at）。"""
        with self._write_lock, self._connection() as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM issues WHERE id = ?", (issue_id,)
            ).fetchone()
            if row is None:
                return None
            if not fields:
                return row_to_issue(row)
            assignments: List[str] = []
            args: List[Any] = []
            for name in ("title", "description", "status", "priority"):
                if name in fields:
                    assignments.append(f"{name} = ?")
                    args.append(fields[name])
            timestamp = next_timestamp(row["updated_at"])
            assignments.append("updated_at = ?")
            args.append(timestamp)
            args.append(issue_id)
            conn.execute(
                f"UPDATE issues SET {', '.join(assignments)} WHERE id = ?", args
            )
            conn.commit()
            updated = conn.execute(
                f"SELECT {_COLUMNS} FROM issues WHERE id = ?", (issue_id,)
            ).fetchone()
        return row_to_issue(updated)

    def delete_issue(self, issue_id: int) -> bool:
        with self._write_lock, self._connection() as conn:
            cursor = conn.execute("DELETE FROM issues WHERE id = ?", (issue_id,))
            conn.commit()
            return cursor.rowcount > 0

    # -- 读操作 -----------------------------------------------------------

    def get_issue(self, issue_id: int) -> Optional[Dict[str, Any]]:
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM issues WHERE id = ?", (issue_id,)
            ).fetchone()
        return row_to_issue(row) if row is not None else None

    def list_issues(
        self,
        keyword: str = "",
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 10,
        sort: str = "updated_at",
        order: str = "desc",
    ) -> Dict[str, Any]:
        """状态筛选 + 关键词搜索 + 排序 + 分页。

        关键词匹配为大小写不敏感子串匹配（Unicode ``casefold``），命中 title 或
        description 任一即算；``%``、``_``、``\\`` 等字符按字面处理（不使用 LIKE 通配语义）。
        """
        sql = f"SELECT {_COLUMNS} FROM issues"
        args: List[Any] = []
        if status:
            sql += " WHERE status = ?"
            args.append(status)
        sql += f" ORDER BY {order_clause(sort, order)}"

        with self._connection() as conn:
            rows = [row_to_issue(row) for row in conn.execute(sql, args).fetchall()]

        needle = (keyword or "").strip()
        if needle:
            folded = needle.casefold()
            rows = [
                issue
                for issue in rows
                if folded in issue["title"].casefold()
                or folded in issue["description"].casefold()
            ]

        total = len(rows)
        total_pages = max(1, (total + page_size - 1) // page_size) if page_size else 1
        start = (page - 1) * page_size
        items = rows[start : start + page_size] if start < total else []
        return {
            "items": items,
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
        }

    def count_issues(self) -> int:
        with self._connection() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM issues").fetchone()
        return int(row["n"])


def assert_enum_values() -> None:
    """启动自检：常量与 DDL CHECK 约束保持一致。"""
    assert STATUS_VALUES == ("todo", "doing", "done")
    assert PRIORITY_VALUES == ("low", "medium", "high")
