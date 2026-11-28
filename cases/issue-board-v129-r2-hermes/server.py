#!/usr/bin/env python3
"""Issue Board server (1.2.9).

A multi-file issue-board application built only with the Python standard
library: ``http.server`` provides the REST API and serves the static
frontend, ``sqlite3`` provides persistent storage.

Usage:
    python3 server.py [--host HOST] [--port PORT] [--db PATH]

Default: http://127.0.0.1:8000/ with database at ./data/board.db
"""

import argparse
import json
import os
import re
import sqlite3
import sys
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "data", "board.db")

STATUSES = ("todo", "in_progress", "done")
PRIORITIES = ("low", "medium", "high")
TITLE_MAX_LEN = 80
DEFAULT_PAGE_SIZE = 10
MAX_PAGE_SIZE = 100
MAX_BODY_BYTES = 1_000_000

ITEM_PATH_RE = re.compile(r"^/api/items/(\d+)$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 80),
    status      TEXT NOT NULL DEFAULT 'todo'
                CHECK (status IN ('todo', 'in_progress', 'done')),
    priority    TEXT NOT NULL DEFAULT 'medium'
                CHECK (priority IN ('low', 'medium', 'high')),
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
CREATE INDEX IF NOT EXISTS idx_items_updated ON items(updated_at DESC, id DESC);
"""

STATIC_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".ico": "image/x-icon",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


def utcnow():
    """Current UTC time as an ISO-8601 string, e.g. 2026-11-28T21:18:06Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ApiError(Exception):
    """Structured API error rendered as {"error": {code, message[, field]}}."""

    def __init__(self, status, code, message, field=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.field = field

    def to_payload(self):
        err = {"code": self.code, "message": self.message}
        if self.field:
            err["field"] = self.field
        return {"error": err}


def connect(db_path):
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def row_to_item(row):
    return {
        "id": row["id"],
        "title": row["title"],
        "status": row["status"],
        "priority": row["priority"],
        "description": row["description"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def like_escape(text):
    """Escape LIKE wildcards so user input matches literally."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# --------------------------------------------------------------------------
# Validation helpers (application layer is authoritative for clear errors)
# --------------------------------------------------------------------------

def validate_title(value):
    if value is None or not isinstance(value, str):
        raise ApiError(400, "VALIDATION_ERROR", "标题不能为空", "title")
    title = value.strip()
    if not title:
        raise ApiError(400, "VALIDATION_ERROR", "标题不能为空", "title")
    if len(title) > TITLE_MAX_LEN:
        raise ApiError(
            400, "VALIDATION_ERROR",
            "标题长度不能超过 %d 字（当前 %d 字）" % (TITLE_MAX_LEN, len(title)),
            "title",
        )
    return title


def validate_status(value):
    if value not in STATUSES:
        raise ApiError(
            400, "VALIDATION_ERROR",
            "status 非法，必须是 todo / in_progress / done 之一", "status",
        )
    return value


def validate_priority(value):
    if value not in PRIORITIES:
        raise ApiError(
            400, "VALIDATION_ERROR",
            "priority 非法，必须是 low / medium / high 之一", "priority",
        )
    return value


def validate_description(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError(400, "VALIDATION_ERROR", "description 必须是字符串", "description")
    return value


# --------------------------------------------------------------------------
# Data access
# --------------------------------------------------------------------------

def db_create(conn, data):
    title = validate_title(data.get("title"))
    status = validate_status(data.get("status", "todo"))
    priority = validate_priority(data.get("priority", "medium"))
    description = validate_description(data.get("description", ""))
    now = utcnow()
    cur = conn.execute(
        "INSERT INTO items (title, status, priority, description, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (title, status, priority, description, now, now),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM items WHERE id = ?", (cur.lastrowid,)).fetchone()
    return row_to_item(row)


def db_get(conn, item_id):
    row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "事项不存在（id=%d）" % item_id)
    return row_to_item(row)


def db_update(conn, item_id, data):
    old = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    if old is None:
        raise ApiError(404, "NOT_FOUND", "事项不存在（id=%d）" % item_id)

    if "title" in data:
        title = validate_title(data["title"])
    else:
        title = old["title"]
    if "status" in data:
        status = validate_status(data["status"])
    else:
        status = old["status"]
    if "priority" in data:
        priority = validate_priority(data["priority"])
    else:
        priority = old["priority"]
    if "description" in data:
        description = validate_description(data["description"])
    else:
        description = old["description"]

    conn.execute(
        "UPDATE items SET title = ?, status = ?, priority = ?, description = ?,"
        " updated_at = ? WHERE id = ?",
        (title, status, priority, description, utcnow(), item_id),
    )
    conn.commit()
    return db_get(conn, item_id)


def db_delete(conn, item_id):
    row = conn.execute("SELECT id FROM items WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "事项不存在（id=%d）" % item_id)
    conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
    conn.commit()
    return {"deleted": item_id}


def parse_int_param(params, name, default, minimum=None, maximum=None):
    raw = params.get(name, [None])[0]
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ApiError(400, "VALIDATION_ERROR",
                       "%s 必须是整数" % name, name)
    if minimum is not None and value < minimum:
        raise ApiError(400, "VALIDATION_ERROR",
                       "%s 不能小于 %d" % (name, minimum), name)
    if maximum is not None and value > maximum:
        raise ApiError(400, "VALIDATION_ERROR",
                       "%s 不能大于 %d" % (name, maximum), name)
    return value


def db_list(conn, params):
    q = params.get("q", [None])[0]
    status = params.get("status", [None])[0]
    page = parse_int_param(params, "page", 1, minimum=1)
    page_size = parse_int_param(params, "page_size", DEFAULT_PAGE_SIZE,
                                minimum=1, maximum=MAX_PAGE_SIZE)

    if status is not None and status != "":
        validate_status(status)
    else:
        status = None

    where = []
    sql_params = []
    if q:
        pattern = "%" + like_escape(q.lower()) + "%"
        where.append(
            "(lower(title) LIKE ? ESCAPE '\\' OR lower(description) LIKE ? ESCAPE '\\')"
        )
        sql_params.extend([pattern, pattern])
    if status:
        where.append("status = ?")
        sql_params.append(status)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    total = conn.execute(
        "SELECT COUNT(*) AS c FROM items" + where_sql, sql_params
    ).fetchone()["c"]
    total_pages = max(1, (total + page_size - 1) // page_size)
    offset = (page - 1) * page_size
    rows = conn.execute(
        "SELECT * FROM items" + where_sql +
        " ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
        sql_params + [page_size, offset],
    ).fetchall()
    return {
        "items": [row_to_item(r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": total_pages,
    }


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------

class BoardHandler(BaseHTTPRequestHandler):
    server_version = "IssueBoard/1.2.9"
    protocol_version = "HTTP/1.1"
    db_path = DEFAULT_DB_PATH  # overridden in main()

    # -- low-level helpers -------------------------------------------------

    def log_message(self, fmt, *args):
        sys.stderr.write("[server] %s\n" % (fmt % args))

    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_raw_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        length = max(0, min(length, MAX_BODY_BYTES))
        return self.rfile.read(length) if length else b""

    def parse_json_body(self, raw, allow_empty):
        if not raw:
            if allow_empty:
                return {}
            raise ApiError(400, "VALIDATION_ERROR", "请求体不能为空")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(400, "VALIDATION_ERROR", "请求体不是合法 JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "VALIDATION_ERROR", "请求体必须是 JSON 对象")
        return data

    def normalized_path(self):
        path = urlparse(self.path).path
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/") or "/"
        return path

    # -- request dispatch --------------------------------------------------

    def _dispatch(self, method, raw_body):
        path = self.normalized_path()
        is_api = path == "/api" or path.startswith("/api/")

        if not is_api:
            if method == "GET":
                self.serve_static(path)
            else:
                raise ApiError(405, "METHOD_NOT_ALLOWED",
                               "该路径只支持 GET")
            return

        with connect(self.db_path) as conn:
            if path == "/api/items":
                if method == "GET":
                    params = parse_qs(urlparse(self.path).query)
                    self.send_json(200, db_list(conn, params))
                elif method == "POST":
                    data = self.parse_json_body(raw_body, allow_empty=False)
                    self.send_json(201, db_create(conn, data))
                else:
                    raise ApiError(405, "METHOD_NOT_ALLOWED",
                                   "/api/items 只支持 GET / POST")
                return

            m = ITEM_PATH_RE.match(path)
            if m:
                item_id = int(m.group(1))
                if method == "GET":
                    self.send_json(200, db_get(conn, item_id))
                elif method == "PUT":
                    data = self.parse_json_body(raw_body, allow_empty=True)
                    self.send_json(200, db_update(conn, item_id, data))
                elif method == "DELETE":
                    self.send_json(200, db_delete(conn, item_id))
                else:
                    raise ApiError(405, "METHOD_NOT_ALLOWED",
                                   "/api/items/{id} 只支持 GET / PUT / DELETE")
                return

            raise ApiError(404, "NOT_FOUND", "接口不存在：%s" % path)

    def _run(self, method):
        raw_body = self.read_raw_body() if method in ("POST", "PUT") else b""
        try:
            self._dispatch(method, raw_body)
        except ApiError as err:
            self.send_json(err.status, err.to_payload())
        except BrokenPipeError:
            pass
        except Exception:
            traceback.print_exc()
            try:
                self.send_json(500, {
                    "error": {"code": "INTERNAL_ERROR", "message": "服务器内部错误"}
                })
            except Exception:
                pass

    def do_GET(self):
        self._run("GET")

    def do_POST(self):
        self._run("POST")

    def do_PUT(self):
        self._run("PUT")

    def do_DELETE(self):
        self._run("DELETE")

    # -- static files ------------------------------------------------------

    def serve_static(self, path):
        rel = unquote(path)
        if rel in ("", "/"):
            rel = "/index.html"
        rel = rel.lstrip("/")
        if rel == "data" or rel.startswith("data/"):
            raise ApiError(404, "NOT_FOUND", "资源不存在")
        base_real = os.path.realpath(BASE_DIR)
        full = os.path.realpath(os.path.join(BASE_DIR, rel))
        if full != base_real and not full.startswith(base_real + os.sep):
            raise ApiError(404, "NOT_FOUND", "资源不存在")
        if not os.path.isfile(full):
            raise ApiError(404, "NOT_FOUND", "资源不存在")
        ext = os.path.splitext(full)[1].lower()
        content_type = STATIC_CONTENT_TYPES.get(ext, "application/octet-stream")
        with open(full, "rb") as fh:
            body = fh.read()
        self.send_bytes(200, body, content_type)


class BoardServer(ThreadingHTTPServer):
    """Threading server so parallel browser connections never stall.

    Each request opens its own short-lived SQLite connection inside its own
    thread (see connect() usage in _dispatch), so no cross-thread sharing
    occurs; SQLite's own locking serialises concurrent writes.
    """

    daemon_threads = True


def main(argv=None):
    parser = argparse.ArgumentParser(description="Issue Board server (stdlib only)")
    parser.add_argument("--host", default="127.0.0.1",
                        help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8000,
                        help="监听端口（默认 8000）")
    parser.add_argument("--db", default=DEFAULT_DB_PATH,
                        help="SQLite 数据库文件路径（默认 ./data/board.db）")
    args = parser.parse_args(argv)

    db_path = os.path.abspath(args.db)
    conn = connect(db_path)
    conn.close()
    BoardHandler.db_path = db_path

    httpd = BoardServer((args.host, args.port), BoardHandler)
    print("Issue Board running at http://%s:%d/ (db: %s)"
          % (args.host, args.port, db_path), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.", flush=True)
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
