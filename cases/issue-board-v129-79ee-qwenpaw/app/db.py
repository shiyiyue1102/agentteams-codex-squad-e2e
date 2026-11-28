"""SQLite 存储层：建库建表、连接管理与 Issue CRUD。

设计要点（对应 design-spec §4）：
- 单文件 SQLite；首次启动自动建库建表（含 CHECK 约束与索引）。
- ThreadingHTTPServer 下采用"每请求独立连接"，并设置 busy_timeout，
  顺序负载下不会出现 database is locked。
- 每次写操作成功后立即 commit，进程重启后已确认数据不丢失。
- 时间戳为 ISO-8601 UTC 微秒字符串（YYYY-MM-DDTHH:MM:SS.ffffffZ），
  字符串序即时间序。
"""

import datetime
import os
import sqlite3

SCHEMA = """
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
);
CREATE INDEX IF NOT EXISTS idx_issues_status  ON issues(status);
CREATE INDEX IF NOT EXISTS idx_issues_updated ON issues(updated_at, id);
"""

_TS_FMT = "%Y-%m-%dT%H:%M:%S.%fZ"

ISSUE_FIELDS = ("id", "title", "description", "status", "priority",
                "created_at", "updated_at")


def now_iso():
    """当前 UTC 时间，ISO-8601 含微秒与 Z 后缀。"""
    return datetime.datetime.now(datetime.timezone.utc).strftime(_TS_FMT)


def next_timestamp(prev=None):
    """生成"严格晚于 prev"的时间戳，保证 updated_at 刷新可被确定性断言。"""
    ts = now_iso()
    if prev is not None and ts <= prev:
        try:
            prev_dt = datetime.datetime.strptime(prev, _TS_FMT).replace(
                tzinfo=datetime.timezone.utc)
            ts = (prev_dt + datetime.timedelta(microseconds=1)).strftime(_TS_FMT)
        except ValueError:
            pass
    return ts


def init_db(db_path):
    """建目录、建库、建表（幂等）。"""
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def connect(db_path):
    """每请求独立连接；row_factory 便于按列名取值。"""
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def row_to_issue(row):
    return {name: row[name] for name in ISSUE_FIELDS}


def insert_issue(conn, title, description, status, priority):
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO issues (title, description, status, priority,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        (title, description, status, priority, ts, ts),
    )
    conn.commit()
    return get_issue_by_id(conn, cur.lastrowid)


def get_issue_by_id(conn, issue_id):
    row = conn.execute(
        "SELECT * FROM issues WHERE id = ?", (issue_id,)).fetchone()
    return row_to_issue(row) if row else None


def update_issue(conn, issue_id, updates):
    """部分更新；updates 非空时刷新 updated_at。返回更新后的 Issue 或 None。"""
    existing = get_issue_by_id(conn, issue_id)
    if existing is None:
        return None
    if updates:
        updates = dict(updates)
        updates["updated_at"] = next_timestamp(existing["updated_at"])
        cols = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(
            f"UPDATE issues SET {cols} WHERE id = ?",
            (*updates.values(), issue_id),
        )
        conn.commit()
    return get_issue_by_id(conn, issue_id)


def delete_issue(conn, issue_id):
    cur = conn.execute("DELETE FROM issues WHERE id = ?", (issue_id,))
    conn.commit()
    return cur.rowcount > 0


def list_issues(conn, keyword=None, status=None, sort="updated_at",
                order="desc", page=1, page_size=10):
    """搜索 + 筛选 + 排序 + 分页。

    返回 (items, total)。排序追加稳定次级键 id ASC。
    keyword 用 LIKE 子串匹配（大小写不敏感），并转义 % _ \\ 使其按字面匹配。
    """
    where = []
    params = []
    if keyword:
        escaped = (keyword.replace("\\", "\\\\")
                   .replace("%", "\\%")
                   .replace("_", "\\_"))
        pattern = f"%{escaped}%"
        where.append("(title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')")
        params.extend([pattern, pattern])
    if status:
        where.append("status = ?")
        params.append(status)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    total = conn.execute(
        f"SELECT COUNT(*) AS n FROM issues{where_sql}", params).fetchone()["n"]

    sort_sql = {
        "id": "id",
        "created_at": "created_at",
        "updated_at": "updated_at",
        "status": "status",
        "priority": ("CASE priority WHEN 'low' THEN 1"
                     " WHEN 'medium' THEN 2 WHEN 'high' THEN 3 END"),
    }[sort]
    order_sql = "ASC" if order == "asc" else "DESC"
    offset = (page - 1) * page_size

    rows = conn.execute(
        f"SELECT * FROM issues{where_sql}"
        f" ORDER BY {sort_sql} {order_sql}, id ASC LIMIT ? OFFSET ?",
        (*params, page_size, offset),
    ).fetchall()
    return [row_to_issue(r) for r in rows], total
