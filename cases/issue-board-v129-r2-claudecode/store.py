"""SQLite access layer for the issue board (Python standard library only).

Contract reference: analysis-report.md sections 3 and 4 (frozen).
- Table ``items`` with CHECK-constrained enums and two indexes.
- Fixed deterministic ordering ``created_at DESC, id DESC``.
- Keyword search uses ``LIKE ... ESCAPE '\\'`` with literal escaping of
  ``%``, ``_`` and ``\\`` in the user-supplied query.
- A fresh connection is created per call (safe under ThreadingHTTPServer)
  with ``PRAGMA busy_timeout=5000``; writes commit explicitly.
"""

import os
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  title       TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  status      TEXT NOT NULL DEFAULT 'todo'
              CHECK (status IN ('todo', 'doing', 'done')),
  priority    TEXT NOT NULL DEFAULT 'medium'
              CHECK (priority IN ('high', 'medium', 'low')),
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_status  ON items(status);
CREATE INDEX IF NOT EXISTS idx_items_created ON items(created_at DESC, id DESC);
"""

ORDER_BY = "ORDER BY created_at DESC, id DESC"


def utc_now_iso():
    """Server-generated UTC timestamp, ISO-8601 second precision, Z suffix."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, db_path):
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = self._connect()
        try:
            conn.executescript(SCHEMA)
            conn.commit()
        finally:
            conn.close()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    @staticmethod
    def _row_to_item(row):
        return {
            "id": row["id"],
            "title": row["title"],
            "description": row["description"],
            "status": row["status"],
            "priority": row["priority"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _escape_like(keyword):
        """Escape LIKE wildcards so user text matches literally (AC-08)."""
        return (
            keyword.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )

    # ---- writes ---------------------------------------------------------

    def create_item(self, title, description, status, priority):
        now = utc_now_iso()
        conn = self._connect()
        try:
            cur = conn.execute(
                "INSERT INTO items (title, description, status, priority,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (title, description, status, priority, now, now),
            )
            conn.commit()
            item_id = cur.lastrowid
            row = conn.execute(
                "SELECT * FROM items WHERE id = ?", (item_id,)
            ).fetchone()
            return self._row_to_item(row)
        finally:
            conn.close()

    def update_item(self, item_id, fields):
        """Partial update: only keys present in ``fields`` are changed."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM items WHERE id = ?", (item_id,)
            ).fetchone()
            if row is None:
                return None
            sets = []
            params = []
            for key in ("title", "description", "status", "priority"):
                if key in fields:
                    sets.append("{} = ?".format(key))
                    params.append(fields[key])
            sets.append("updated_at = ?")
            params.append(utc_now_iso())
            params.append(item_id)
            conn.execute(
                "UPDATE items SET {} WHERE id = ?".format(", ".join(sets)),
                params,
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM items WHERE id = ?", (item_id,)
            ).fetchone()
            return self._row_to_item(row)
        finally:
            conn.close()

    def delete_item(self, item_id):
        conn = self._connect()
        try:
            cur = conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    # ---- reads ----------------------------------------------------------

    def get_item(self, item_id):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM items WHERE id = ?", (item_id,)
            ).fetchone()
            return self._row_to_item(row) if row is not None else None
        finally:
            conn.close()

    def list_items(self, status=None, q=None, page=1, page_size=10):
        """Filter + search + paginate. Returns (items, total).

        ``status`` exact match and ``q`` substring match combine with AND.
        ``q`` matches title OR description, ASCII case-insensitive (SQLite
        LIKE default), with wildcards escaped to literals.
        Order is fixed: created_at DESC, id DESC (AC-11).
        """
        where = []
        params = []
        if status is not None:
            where.append("status = ?")
            params.append(status)
        if q is not None:
            pattern = "%" + self._escape_like(q) + "%"
            where.append(
                "(title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern])
        where_sql = (" WHERE " + " AND ".join(where)) if where else ""

        conn = self._connect()
        try:
            total = conn.execute(
                "SELECT COUNT(*) AS n FROM items" + where_sql, params
            ).fetchone()["n"]
            offset = (page - 1) * page_size
            rows = conn.execute(
                "SELECT * FROM items" + where_sql
                + " " + ORDER_BY + " LIMIT ? OFFSET ?",
                params + [page_size, offset],
            ).fetchall()
            return [self._row_to_item(r) for r in rows], total
        finally:
            conn.close()
