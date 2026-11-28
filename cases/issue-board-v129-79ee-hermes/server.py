#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事项管理应用（issue-board-v129-79ee-hermes）后端服务。

仅使用 Python 标准库：http.server + sqlite3。
单命令启动：python3 server.py [--host 127.0.0.1] [--port 8000] [--db data/board.db]

API 前缀 /api/，统一 JSON；错误统一为 {"error": {"code": ..., "message": ...}}。
静态前端由同一服务托管（static/ 目录）。
"""

import argparse
import json
import math
import os
import re
import sqlite3
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(APP_DIR, "static")
DEFAULT_DB = os.path.join(APP_DIR, "data", "board.db")

VALID_STATUS = ("todo", "doing", "done")
VALID_PRIORITY = ("low", "medium", "high")
TITLE_MAX = 80
DESC_MAX = 500
MAX_BODY = 64 * 1024  # 64KB 请求体上限

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'todo'
                CHECK (status IN ('todo', 'doing', 'done')),
    priority    TEXT NOT NULL DEFAULT 'medium'
                CHECK (priority IN ('low', 'medium', 'high')),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_created ON items (created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_items_status  ON items (status);
"""

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_conn(db_path):
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def init_db(db_path):
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = get_conn(db_path)
    try:
        with conn:
            conn.executescript(SCHEMA)
    finally:
        conn.close()


def row_to_item(row):
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "priority": row["priority"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def like_escape(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def parse_positive_int(value, code):
    """路径 id / 分页参数解析：必须是正整数字符串，否则 400。"""
    if not re.fullmatch(r"\d+", value):
        raise ApiError(400, code, "expected a positive integer, got %r" % value)
    n = int(value)
    if n < 1:
        raise ApiError(400, code, "expected a positive integer, got %r" % value)
    return n


def validate_payload(data):
    """校验 POST/PUT 请求体，返回规范化后的字段字典。"""
    if not isinstance(data, dict):
        raise ApiError(400, "INVALID_BODY", "request body must be a JSON object")

    # title：必填，strip 后非空且 <= 80 字符
    if "title" not in data:
        raise ApiError(400, "TITLE_REQUIRED", "title is required")
    title = data["title"]
    if not isinstance(title, str):
        raise ApiError(400, "INVALID_BODY", "title must be a string")
    title = title.strip()
    if not title:
        raise ApiError(400, "TITLE_REQUIRED", "title must not be empty after stripping whitespace")
    if len(title) > TITLE_MAX:
        raise ApiError(400, "TITLE_TOO_LONG",
                       "title must be at most %d characters (got %d)" % (TITLE_MAX, len(title)))

    # description：可选，字符串，strip 后 <= 500 字符
    description = data.get("description", "")
    if description is None:
        description = ""
    if not isinstance(description, str):
        raise ApiError(400, "INVALID_BODY", "description must be a string")
    description = description.strip()
    if len(description) > DESC_MAX:
        raise ApiError(400, "DESCRIPTION_TOO_LONG",
                       "description must be at most %d characters (got %d)" % (DESC_MAX, len(description)))

    # status：可选，默认 todo
    status = data.get("status", "todo")
    if status not in VALID_STATUS:
        raise ApiError(400, "INVALID_STATUS",
                       "status must be one of %s" % ", ".join(VALID_STATUS))

    # priority：可选，默认 medium
    priority = data.get("priority", "medium")
    if priority not in VALID_PRIORITY:
        raise ApiError(400, "INVALID_PRIORITY",
                       "priority must be one of %s" % ", ".join(VALID_PRIORITY))

    return {"title": title, "description": description,
            "status": status, "priority": priority}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "IssueBoard/1.2.9"
    db_path = DEFAULT_DB  # main() 中按 --db 覆盖

    # ---------- 基础设施 ----------

    def log_message(self, fmt, *args):
        sys.stderr.write("[server] %s - %s\n" % (self.address_string(), fmt % args))

    def _send_bytes(self, status, body, content_type, head_only=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _send_json(self, status, payload, head_only=False):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8", head_only)

    def _read_json_body(self):
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            length = 0
        else:
            try:
                length = int(raw_len)
            except ValueError:
                raise ApiError(400, "INVALID_BODY", "invalid Content-Length header")
        if length < 0 or length > MAX_BODY:
            raise ApiError(400, "INVALID_BODY",
                           "request body too large (max %d bytes)" % MAX_BODY)
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw:
            raise ApiError(400, "INVALID_BODY", "request body must be a JSON object")
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "INVALID_BODY", "request body is not valid JSON")

    # ---------- 方法分发 ----------

    def _dispatch(self):
        head_only = self.command == "HEAD"
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/api" or path.startswith("/api/"):
                self._handle_api(path, parsed.query, head_only)
            else:
                if self.command not in ("GET", "HEAD"):
                    raise ApiError(405, "METHOD_NOT_ALLOWED",
                                   "method %s not allowed for static resources" % self.command)
                self._handle_static(path, head_only)
        except ApiError as e:
            self._send_json(e.status, {"error": {"code": e.code, "message": e.message}}, head_only)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001 —— 兜底，保证进程不崩溃
            self.log_message("unhandled error: %r", e)
            try:
                self._send_json(500, {"error": {"code": "INTERNAL_ERROR",
                                               "message": "unexpected server error"}}, head_only)
            except Exception:
                pass

    do_GET = _dispatch
    do_HEAD = _dispatch
    do_POST = _dispatch
    do_PUT = _dispatch
    do_DELETE = _dispatch
    do_PATCH = _dispatch
    do_OPTIONS = _dispatch

    # ---------- API ----------

    def _handle_api(self, path, query, head_only):
        method = self.command
        if method not in ("GET", "POST", "PUT", "DELETE"):
            raise ApiError(405, "METHOD_NOT_ALLOWED",
                           "method %s not allowed on %s" % (method, path))

        norm = path[:-1] if len(path) > 1 and path.endswith("/") else path

        if norm == "/api/items":
            if method == "GET":
                self._api_list(query, head_only)
            elif method == "POST":
                self._api_create(head_only)
            else:
                raise ApiError(405, "METHOD_NOT_ALLOWED",
                               "method %s not allowed on /api/items" % method)
            return

        m = re.fullmatch(r"/api/items/([^/]+)", norm)
        if m:
            item_id = parse_positive_int(m.group(1), "INVALID_ID")
            if method == "GET":
                self._api_get_one(item_id, head_only)
            elif method == "PUT":
                self._api_update(item_id, head_only)
            elif method == "DELETE":
                self._api_delete(item_id, head_only)
            else:
                raise ApiError(405, "METHOD_NOT_ALLOWED",
                               "method %s not allowed on /api/items/{id}" % method)
            return

        raise ApiError(404, "NOT_FOUND", "no such API endpoint: %s" % path)

    def _api_list(self, query, head_only):
        params = parse_qs(query)

        def single(name):
            values = params.get(name)
            return values[-1] if values else None

        page_raw = single("page")
        page = 1 if page_raw in (None, "") else parse_positive_int(page_raw, "INVALID_PAGE")
        size_raw = single("page_size")
        page_size = 10 if size_raw in (None, "") else parse_positive_int(size_raw, "INVALID_PAGE")
        if page_size > 100:
            raise ApiError(400, "INVALID_PAGE", "page_size must be between 1 and 100")

        keyword = single("keyword") or ""
        status = single("status")
        if status not in (None, "") and status not in VALID_STATUS:
            raise ApiError(400, "INVALID_STATUS",
                           "status must be one of %s" % ", ".join(VALID_STATUS))

        where, args = [], []
        if keyword:
            like = "%" + like_escape(keyword) + "%"
            where.append("(title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')")
            args.extend([like, like])
        if status:
            where.append("status = ?")
            args.append(status)
        where_sql = (" WHERE " + " AND ".join(where)) if where else ""

        conn = get_conn(self.db_path)
        try:
            total = conn.execute(
                "SELECT COUNT(*) FROM items" + where_sql, args).fetchone()[0]
            total_pages = max(1, math.ceil(total / page_size)) if total else 1
            offset = (page - 1) * page_size
            rows = conn.execute(
                "SELECT * FROM items" + where_sql +
                " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                args + [page_size, offset]).fetchall()
        finally:
            conn.close()

        self._send_json(200, {
            "items": [row_to_item(r) for r in rows],
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
        }, head_only)

    def _api_create(self, head_only):
        payload = validate_payload(self._read_json_body())
        now = utcnow()
        conn = get_conn(self.db_path)
        try:
            with conn:
                cur = conn.execute(
                    "INSERT INTO items (title, description, status, priority, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (payload["title"], payload["description"], payload["status"],
                     payload["priority"], now, now))
                row = conn.execute("SELECT * FROM items WHERE id = ?",
                                   (cur.lastrowid,)).fetchone()
        finally:
            conn.close()
        self._send_json(201, row_to_item(row), head_only)

    def _api_get_one(self, item_id, head_only):
        conn = get_conn(self.db_path)
        try:
            row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            raise ApiError(404, "NOT_FOUND", "item %d not found" % item_id)
        self._send_json(200, row_to_item(row), head_only)

    def _api_update(self, item_id, head_only):
        payload = validate_payload(self._read_json_body())
        now = utcnow()
        conn = get_conn(self.db_path)
        try:
            with conn:
                cur = conn.execute(
                    "UPDATE items SET title=?, description=?, status=?, priority=?, updated_at=?"
                    " WHERE id=?",
                    (payload["title"], payload["description"], payload["status"],
                     payload["priority"], now, item_id))
                if cur.rowcount == 0:
                    raise ApiError(404, "NOT_FOUND", "item %d not found" % item_id)
                row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        finally:
            conn.close()
        self._send_json(200, row_to_item(row), head_only)

    def _api_delete(self, item_id, head_only):
        conn = get_conn(self.db_path)
        try:
            with conn:
                cur = conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
                if cur.rowcount == 0:
                    raise ApiError(404, "NOT_FOUND", "item %d not found" % item_id)
        finally:
            conn.close()
        self._send_json(200, {"deleted": True, "id": item_id}, head_only)

    # ---------- 静态资源 ----------

    def _handle_static(self, path, head_only):
        rel = path.lstrip("/")
        if rel == "static" or rel.startswith("static/"):
            rel = rel[len("static"):].lstrip("/")
        if rel in ("", "index.html"):
            rel = "index.html"
        target = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if not (target == STATIC_DIR or target.startswith(STATIC_DIR + os.sep)):
            raise ApiError(404, "NOT_FOUND", "file not found: %s" % path)
        if os.path.isdir(target):
            target = os.path.join(target, "index.html")
        if not os.path.isfile(target):
            raise ApiError(404, "NOT_FOUND", "file not found: %s" % path)
        ext = os.path.splitext(target)[1].lower()
        ctype = CONTENT_TYPES.get(ext, "application/octet-stream")
        with open(target, "rb") as f:
            body = f.read()
        self._send_bytes(200, body, ctype, head_only)


def main(argv=None):
    parser = argparse.ArgumentParser(description="事项管理应用服务（标准库 HTTP + SQLite）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=8000, help="监听端口，默认 8000")
    parser.add_argument("--db", default=DEFAULT_DB,
                        help="SQLite 数据库文件路径，默认应用目录下 data/board.db")
    args = parser.parse_args(argv)

    db_path = os.path.abspath(args.db)
    init_db(db_path)
    Handler.db_path = db_path

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    print("issue-board listening on http://%s:%d/ (db=%s)" % (args.host, args.port, db_path),
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("shutting down", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
