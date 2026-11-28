#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事项管理应用 — 后端服务入口。

仅使用 Python 标准库：http.server（ThreadingHTTPServer）+ sqlite3。
同时提供 JSON API（/api/*）与静态前端（其余 GET 路径 -> static/）。

用法：
    python3 server.py [--host 127.0.0.1] [--port 8000] [--db /path/to/items.db]

契约要点（与分析规格一致）：
- 列表 GET /api/items：keyword（大小写不敏感子串，%/_/\\ 按字面量转义）、
  status 枚举筛选、page(>=1)/page_size(1..100) 分页，ORDER BY id DESC。
- POST /api/items 新增（201）；GET/PUT/DELETE /api/items/{id} 单条操作。
- 标题 trim 后必填且 <=80 个 Unicode 字符；描述 <=2000；非法输入与不存在
  记录返回统一错误体 {"error": {"code", "message", "fields?"}}。
- 每次写请求立即 commit；重启后数据完整保留。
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
from urllib.parse import parse_qsl, unquote, urlsplit

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(APP_DIR, "static")

STATUS_VALUES = ("todo", "doing", "done")
PRIORITY_VALUES = ("low", "medium", "high")

TITLE_MAX = 80
DESCRIPTION_MAX = 2000
DEFAULT_PAGE_SIZE = 10
PAGE_SIZE_MAX = 100

ID_RE = re.compile(r"^[1-9][0-9]*$")
UINT_RE = re.compile(r"^[0-9]+$")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  title       TEXT NOT NULL CHECK (length(title) >= 1 AND length(title) <= 80),
  description TEXT NOT NULL DEFAULT '' CHECK (length(description) <= 2000),
  status      TEXT NOT NULL DEFAULT 'todo'   CHECK (status   IN ('todo','doing','done')),
  priority    TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('low','medium','high')),
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
"""

_ABSENT = object()


class APIError(Exception):
    """契约化错误：HTTP 状态码 + 稳定 code + 中文 message (+ fields)。"""

    def __init__(self, status, code, message, fields=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.fields = fields


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def escape_like(text):
    """把 % _ \\ 转义为字面量，配合 LIKE ... ESCAPE '\\' 使用。"""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ---------------------------------------------------------------------------
# 字段校验（写库前完成，全部返回契约化 400，不让 sqlite 报错泄漏成 500）
# ---------------------------------------------------------------------------

def validate_title(data, errors):
    if "title" not in data:
        errors["title"] = "标题为必填字段"
        return _ABSENT
    value = data["title"]
    if not isinstance(value, str):
        errors["title"] = "标题必须是字符串"
        return _ABSENT
    trimmed = value.strip()
    if len(trimmed) < 1:
        errors["title"] = "标题不能为空"
        return _ABSENT
    if len(trimmed) > TITLE_MAX:
        errors["title"] = "标题长度不能超过 %d 个字符" % TITLE_MAX
        return _ABSENT
    return trimmed


def validate_description(data, errors):
    if "description" not in data:
        return _ABSENT
    value = data["description"]
    if not isinstance(value, str):
        errors["description"] = "描述必须是字符串"
        return _ABSENT
    trimmed = value.strip()
    if len(trimmed) > DESCRIPTION_MAX:
        errors["description"] = "描述长度不能超过 %d 个字符" % DESCRIPTION_MAX
        return _ABSENT
    return trimmed


def validate_enum(data, key, allowed, label, errors):
    if key not in data:
        return _ABSENT
    value = data[key]
    if not isinstance(value, str) or value not in allowed:
        errors[key] = "%s必须是 %s 之一" % (label, "、".join(allowed))
        return _ABSENT
    return value


def validate_body(data):
    """返回 (title, description, status, priority)，缺省项为 _ABSENT。"""
    errors = {}
    title = validate_title(data, errors)
    description = validate_description(data, errors)
    status = validate_enum(data, "status", STATUS_VALUES, "状态", errors)
    priority = validate_enum(data, "priority", PRIORITY_VALUES, "优先级", errors)
    if errors:
        raise APIError(400, "VALIDATION_ERROR", "；".join(errors.values()), fields=errors)
    return title, description, status, priority


# ---------------------------------------------------------------------------
# HTTP 处理器
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    # 保持默认 HTTP/1.0：每请求一个连接，204/无 Content-Length 场景最稳妥。
    server_version = "IssueBoard/1.0"
    sys_version = ""

    # -- 基础设施 -----------------------------------------------------------

    def _connect(self):
        # ThreadingHTTPServer 下每请求独立连接，禁止跨线程复用。
        conn = sqlite3.connect(self.server.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _send_json(self, status, payload, head_only=False):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def _send_no_content(self):
        self.send_response(204)
        self.end_headers()

    def _send_api_error(self, err, head_only=False):
        error = {"code": err.code, "message": err.message}
        if err.fields:
            error["fields"] = err.fields
        self._send_json(err.status, {"error": error}, head_only=head_only)

    # -- 路由 ---------------------------------------------------------------

    def do_GET(self):
        self._route()

    def do_HEAD(self):
        self._route()

    def do_POST(self):
        self._route()

    def do_PUT(self):
        self._route()

    def do_DELETE(self):
        self._route()

    def do_PATCH(self):
        self._route()

    def do_OPTIONS(self):
        self._route()

    def _route(self):
        head_only = self.command == "HEAD"
        try:
            split = urlsplit(self.path)
            path = unquote(split.path)
            if path == "/api/items" or path.startswith("/api/items/"):
                self._route_api(path, split.query, head_only)
            else:
                self._route_static(path, head_only)
        except APIError as err:
            self._send_api_error(err, head_only)
        except (BrokenPipeError, ConnectionResetError):
            pass  # 客户端提前断开
        except Exception:
            # 服务端自行打日志，绝不把异常栈/sqlite 报错文本返回给客户端
            traceback.print_exc()
            try:
                self._send_api_error(
                    APIError(500, "INTERNAL_ERROR", "服务器内部错误"), head_only
                )
            except Exception:
                pass

    def _route_api(self, path, query, head_only):
        method = self.command
        tail = path[len("/api/items"):]
        if tail in ("", "/"):
            # 集合路径：/api/items 与 /api/items/ 等价
            if method in ("GET", "HEAD"):
                self._send_json(200, self._list_items(query), head_only)
            elif method == "POST":
                self._send_json(201, self._create_item(), head_only)
            else:
                raise APIError(405, "METHOD_NOT_ALLOWED",
                               "该路径不支持 %s 方法" % method)
            return
        if not tail.startswith("/"):
            raise APIError(404, "NOT_FOUND", "未知路径")
        segment = tail[1:]
        if "/" in segment:
            raise APIError(404, "NOT_FOUND", "未知路径")
        # 单记录路径：方法判定先于参数校验
        if method in ("GET", "HEAD"):
            self._send_json(200, self._get_item(self._parse_id(segment)), head_only)
        elif method == "PUT":
            self._send_json(200, self._update_item(self._parse_id(segment)), False)
        elif method == "DELETE":
            self._delete_item(self._parse_id(segment))
            self._send_no_content()
        else:
            raise APIError(405, "METHOD_NOT_ALLOWED",
                           "该路径不支持 %s 方法" % method)

    def _route_static(self, path, head_only):
        rel = path[1:] if path.startswith("/") else path
        if rel == "":
            rel = "index.html"
        segments = rel.split("/")
        if any(seg in ("", ".", "..") for seg in segments):
            raise APIError(404, "NOT_FOUND", "未知路径")
        target = os.path.normpath(os.path.join(STATIC_DIR, *segments))
        if target != STATIC_DIR and not target.startswith(STATIC_DIR + os.sep):
            raise APIError(404, "NOT_FOUND", "未知路径")
        if not os.path.isfile(target):
            raise APIError(404, "NOT_FOUND", "未知路径")
        if self.command not in ("GET", "HEAD"):
            raise APIError(405, "METHOD_NOT_ALLOWED",
                           "该路径不支持 %s 方法" % self.command)
        ctype = CONTENT_TYPES.get(os.path.splitext(target)[1].lower(),
                                  "application/octet-stream")
        with open(target, "rb") as fh:
            data = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if not head_only:
            self.wfile.write(data)

    # -- 参数与请求体解析 -----------------------------------------------------

    @staticmethod
    def _parse_id(segment):
        if not ID_RE.match(segment):
            raise APIError(400, "BAD_REQUEST",
                           "无效的记录 id：%s" % (segment or "(空)"))
        return int(segment)

    @staticmethod
    def _parse_paging(raw, default, low, high, name):
        if raw is None:
            return default
        if not UINT_RE.match(raw):
            raise APIError(400, "BAD_REQUEST", "%s 必须是整数" % name)
        value = int(raw)
        if value < low or (high is not None and value > high):
            raise APIError(400, "BAD_REQUEST",
                           "%s 必须在 %d 到 %s 之间" % (name, low, high if high is not None else "∞"))
        return value

    def _read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            raise APIError(400, "BAD_REQUEST", "请求体必须是 JSON 对象")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise APIError(400, "BAD_REQUEST", "请求体不是合法的 JSON")
        if not isinstance(data, dict):
            raise APIError(400, "BAD_REQUEST", "请求体必须是 JSON 对象")
        return data

    # -- API 实现 -------------------------------------------------------------

    def _list_items(self, query):
        params = parse_qsl(query, keep_blank_values=True)

        def first(name):
            for key, value in params:
                if key == name:
                    return value
            return None

        keyword_raw = first("keyword")
        keyword = keyword_raw.strip() if keyword_raw else ""

        status = first("status")
        if status is not None and status not in STATUS_VALUES:
            raise APIError(400, "BAD_REQUEST",
                           "status 必须是 %s 之一" % "、".join(STATUS_VALUES))

        page = self._parse_paging(first("page"), 1, 1, None, "page")
        page_size = self._parse_paging(first("page_size"), DEFAULT_PAGE_SIZE,
                                       1, PAGE_SIZE_MAX, "page_size")

        clauses = []
        args = []
        if keyword:
            like = "%" + escape_like(keyword) + "%"
            clauses.append("(title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')")
            args.extend([like, like])
        if status is not None:
            clauses.append("status = ?")
            args.append(status)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""

        conn = self._connect()
        try:
            total = conn.execute(
                "SELECT COUNT(*) FROM items" + where, args).fetchone()[0]
            rows = conn.execute(
                "SELECT * FROM items" + where +
                " ORDER BY id DESC LIMIT ? OFFSET ?",
                args + [page_size, (page - 1) * page_size]).fetchall()
        finally:
            conn.close()

        total_pages = max(1, (total + page_size - 1) // page_size)
        return {
            "items": [row_to_item(row) for row in rows],
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
        }

    def _create_item(self):
        data = self._read_json_body()
        title, description, status, priority = validate_body(data)
        now = utc_now()
        conn = self._connect()
        try:
            cursor = conn.execute(
                "INSERT INTO items (title, description, status, priority,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    title,
                    "" if description is _ABSENT else description,
                    "todo" if status is _ABSENT else status,
                    "medium" if priority is _ABSENT else priority,
                    now,
                    now,
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM items WHERE id = ?", (cursor.lastrowid,)
            ).fetchone()
        finally:
            conn.close()
        return row_to_item(row)

    def _get_item(self, item_id):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            raise APIError(404, "NOT_FOUND", "记录 %d 不存在" % item_id)
        return row_to_item(row)

    def _update_item(self, item_id):
        data = self._read_json_body()
        title, description, status, priority = validate_body(data)
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
            if row is None:
                raise APIError(404, "NOT_FOUND", "记录 %d 不存在" % item_id)
            new_values = (
                title,
                row["description"] if description is _ABSENT else description,
                row["status"] if status is _ABSENT else status,
                row["priority"] if priority is _ABSENT else priority,
                utc_now(),
            )
            conn.execute(
                "UPDATE items SET title = ?, description = ?, status = ?,"
                " priority = ?, updated_at = ? WHERE id = ?",
                new_values + (item_id,),
            )
            conn.commit()
            updated = conn.execute(
                "SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        finally:
            conn.close()
        return row_to_item(updated)

    def _delete_item(self, item_id):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT id FROM items WHERE id = ?", (item_id,)).fetchone()
            if row is None:
                raise APIError(404, "NOT_FOUND", "记录 %d 不存在" % item_id)
            conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
            conn.commit()
        finally:
            conn.close()

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(),
                                        fmt % args))


# ---------------------------------------------------------------------------
# 启动
# ---------------------------------------------------------------------------

def init_db(db_path):
    directory = os.path.dirname(db_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="事项管理应用服务（Python 标准库 HTTP + SQLite）")
    parser.add_argument("--host", default="127.0.0.1",
                        help="监听地址，默认 127.0.0.1；跨机/容器预览用 0.0.0.0")
    parser.add_argument("--port", type=int, default=8000,
                        help="监听端口，默认 8000")
    parser.add_argument("--db", default=None,
                        help="SQLite 数据库文件路径，默认 <脚本目录>/data/items.db")
    args = parser.parse_args(argv)

    db_path = args.db if args.db else os.path.join(APP_DIR, "data", "items.db")
    db_path = os.path.abspath(db_path)
    init_db(db_path)

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.db_path = db_path
    server.daemon_threads = True
    print("事项管理应用已启动：http://%s:%d/  (数据库: %s)"
          % (args.host, args.port, db_path), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n收到中断信号，正在停止服务...", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
