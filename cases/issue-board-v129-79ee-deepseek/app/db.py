"""SQLite 连接与建表/索引初始化。

设计要点（见 analysis.md 第 3 节）：

- 单表 ``issues``，服务启动时执行 ``CREATE TABLE IF NOT EXISTS`` 与
  ``CREATE INDEX IF NOT EXISTS`` 做幂等初始化。
- 使用 ``ThreadingHTTPServer`` 并发，推荐每个请求独立打开连接、用完即关，
  避免跨线程共享 sqlite3 连接。
- 所有写操作在响应返回前 ``COMMIT``，保证重启持久化。
- SQL 一律参数化查询（``?`` 占位符），禁止字符串拼接用户输入。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

# 表结构 DDL：状态与优先级使用 CHECK 约束做枚举校验，时间为 ISO-8601 UTC 文本。
SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS issues (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        title       TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        status      TEXT NOT NULL DEFAULT 'todo'
                    CHECK (status IN ('todo', 'in_progress', 'done')),
        priority    TEXT NOT NULL DEFAULT 'medium'
                    CHECK (priority IN ('high', 'medium', 'low')),
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_issues_status ON issues(status)",
    "CREATE INDEX IF NOT EXISTS idx_issues_created_id ON issues(created_at DESC, id DESC)",
)


def resolve_db_path(db_path: str | Path) -> Path:
    """把给定的 DB 路径规范化并确保其父目录存在。

    返回绝对路径的 ``Path``。若父目录不存在则创建（含 data/ 目录）。
    """
    path = Path(db_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def connect(db_path: str | Path) -> sqlite3.Connection:
    """打开一个 SQLite 连接。

    - ``row_factory`` 设为 ``sqlite3.Row``，便于按列名取值。
    - 启用 WAL 提升并发读写表现（不作为强制验收项，但重启持久化为强制项）。
    - 使用默认隔离级别，事务由调用方通过 ``commit()``/``rollback()`` 控制。
    """
    conn = sqlite3.connect(str(db_path), timeout=10.0, isolation_level="")
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
    except sqlite3.Error:
        # PRAGMA 失败不应阻断初始化；持久化由 COMMIT 保证。
        pass
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    """幂等创建表与索引。"""
    for statement in SCHEMA_STATEMENTS:
        conn.execute(statement)
    conn.commit()


def open_initialized(db_path: str | Path) -> sqlite3.Connection:
    """便捷函数：解析路径 → 连接 → 初始化 schema，返回可用连接。"""
    resolved = resolve_db_path(db_path)
    conn = connect(resolved)
    init_schema(conn)
    return conn
