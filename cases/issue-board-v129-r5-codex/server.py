#!/usr/bin/env python3
"""事项管理应用 HTTP 服务入口（仅 Python 标准库）。

同时提供：
- 静态前端（/ → static/index.html、/style.css、/app.js）
- JSON REST API（/api/items、/api/items/{id}）

用法：
    python3 server.py [--host 0.0.0.0] [--port 8000] [--db items.db]
"""

import argparse
import json
import os
import re
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")

JSON_CONTENT_TYPE = "application/json; charset=utf-8"

TITLE_MAX = 80
PAGE_SIZE_DEFAULT = 10
PAGE_SIZE_MAX = 100

_ITEM_ID_RE = re.compile(r"^[0-9]+$")
_INT_RE = re.compile(r"^-?[0-9]+$")

MIME_BY_EXT = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
}


class ApiError(Exception):
    """带 HTTP 状态码、机器可读错误码与清晰中文 message 的业务错误。"""

    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    db_path = "items.db"


class Handler(BaseHTTPRequestHandler):
    server_version = "IssueBoard/1.2.9"
    protocol_version = "HTTP/1.1"

    # ---------- 基础响应工具 ----------

    def _send_bytes(self, status, body, content_type, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, JSON_CONTENT_TYPE, extra_headers)

    def _send_api_error(self, status, code, message, extra_headers=None):
        self._send_json(status, {"error": {"code": code, "message": message}},
                        extra_headers)

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ---------- 请求体与参数校验 ----------

    def _read_json_body(self):
        """解析请求体为 JSON 对象；任何解析失败一律 400 invalid_input。"""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw:
            raise ApiError(400, "invalid_input", "请求体必须是合法 JSON")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "invalid_input", "请求体必须是合法 JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "invalid_input", "请求体必须是合法 JSON 对象")
        return data

    @staticmethod
    def _validate_title(data, required):
        """返回 strip 后的标题；字段缺失且非必填时返回 None。"""
        if "title" not in data:
            if required:
                raise ApiError(400, "invalid_input", "缺少必填字段 title（标题不能为空）")
            return None
        title = data["title"]
        if not isinstance(title, str):
            raise ApiError(400, "invalid_input", "title 必须是字符串")
        stripped = title.strip()
        if not stripped:
            raise ApiError(400, "invalid_input", "标题不能为空")
        if len(stripped) > TITLE_MAX:
            raise ApiError(400, "invalid_input", "标题长度不能超过 80 字")
        return stripped

    @staticmethod
    def _validate_enum(data, field, allowed, default=None):
        """字段缺失时返回 default；给出但非法则 400，message 列出合法值。"""
        if field not in data:
            return default
        value = data[field]
        if not isinstance(value, str) or value not in allowed:
            raise ApiError(
                400, "invalid_input",
                "%s 取值必须是 %s 之一" % (field, " / ".join(allowed)),
            )
        return value

    @staticmethod
    def _parse_item_id(id_str):
        """路径 id 必须是正整数十进制字符串，否则 400。"""
        if not _ITEM_ID_RE.match(id_str) or int(id_str) < 1:
            raise ApiError(400, "invalid_input",
                           "id 必须是正整数，收到：%s" % id_str)
        return int(id_str)

    @staticmethod
    def _parse_int_param(qs, name, default, minimum, maximum, describe):
        values = qs.get(name)
        if values is None:
            return default
        raw = values[0]
        if not _INT_RE.match(raw):
            raise ApiError(400, "invalid_input",
                           "%s %s" % (name, describe))
        value = int(raw)
        if value < minimum or (maximum is not None and value > maximum):
            raise ApiError(400, "invalid_input", "%s %s" % (name, describe))
        return value

    # ---------- 路由 ----------

    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("HEAD")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method):
        try:
            # BaseHTTPRequestHandler 以 iso-8859-1 解码请求行：
            # 若客户端（如 curl）直接发送原始 UTF-8 字节，这里恢复为 UTF-8；
            # 已正确百分号编码的纯 ASCII 请求不受影响。
            raw_path = self.path
            try:
                raw_path = raw_path.encode("iso-8859-1").decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                raw_path = self.path
            parsed = urlparse(raw_path)
            path = parsed.path
            if path == "/api/items" or path == "/api/items/":
                self._route_items_collection(method, parsed)
                return
            m = re.match(r"^/api/items/([^/]+)/?$", path)
            if m:
                self._route_items_detail(method, unquote(m.group(1)))
                return
            if path == "/api" or path.startswith("/api/"):
                self._send_api_error(404, "not_found",
                                     "接口路径 %s 不存在" % path)
                return
            self._route_static(method, path)
        except ApiError as err:
            self._send_api_error(err.status, err.code, err.message)
        except BrokenPipeError:
            pass
        except Exception:
            traceback.print_exc()
            try:
                self._send_api_error(500, "internal_error", "服务器内部错误")
            except Exception:
                pass

    # ---------- API：/api/items ----------

    def _route_items_collection(self, method, parsed):
        if method == "GET" or method == "HEAD":
            self._handle_list(parsed)
        elif method == "POST":
            self._handle_create()
        else:
            self._send_api_error(
                405, "method_not_allowed",
                "/api/items 不支持 %s 方法（允许：GET / POST）" % method,
                {"Allow": "GET, POST"},
            )

    def _handle_list(self, parsed):
        qs = parse_qs(parsed.query, keep_blank_values=True)

        status_values = qs.get("status")
        status = status_values[0] if status_values else ""
        if status and status not in db.VALID_STATUS:
            raise ApiError(
                400, "invalid_input",
                "status 取值必须是 %s 之一" % " / ".join(db.VALID_STATUS),
            )

        priority_values = qs.get("priority")
        priority = priority_values[0] if priority_values else ""
        if priority and priority not in db.VALID_PRIORITY:
            raise ApiError(
                400, "invalid_input",
                "priority 取值必须是 %s 之一" % " / ".join(db.VALID_PRIORITY),
            )

        q_values = qs.get("q")
        q = q_values[0] if q_values else ""

        page = self._parse_int_param(qs, "page", 1, 1, None,
                                     "必须是 ≥ 1 的整数")
        page_size = self._parse_int_param(qs, "page_size", PAGE_SIZE_DEFAULT,
                                          1, PAGE_SIZE_MAX,
                                          "必须是 1..100 的整数")
        items, total, total_pages = db.list_items(
            self.server.db_path,
            status=status or None,
            priority=priority or None,
            q=q or None,
            page=page,
            page_size=page_size,
        )
        self._send_json(200, {
            "items": items,
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
        })

    def _handle_create(self):
        body = self._read_json_body()
        title = self._validate_title(body, required=True)
        status = self._validate_enum(body, "status", db.VALID_STATUS, "todo")
        priority = self._validate_enum(body, "priority", db.VALID_PRIORITY,
                                       "medium")
        item = db.create_item(self.server.db_path, title, status, priority)
        self._send_json(201, {"item": item})

    # ---------- API：/api/items/{id} ----------

    def _route_items_detail(self, method, id_str):
        if method == "PUT":
            self._handle_update(id_str)
        elif method == "DELETE":
            self._handle_delete(id_str)
        else:
            self._send_api_error(
                405, "method_not_allowed",
                "/api/items/%s 不支持 %s 方法（允许：PUT / DELETE）"
                % (id_str, method),
                {"Allow": "PUT, DELETE"},
            )

    def _handle_update(self, id_str):
        item_id = self._parse_item_id(id_str)  # 非法 id 格式 → 400（先于 404）
        body = self._read_json_body()          # 非法请求体 → 400（先于 404）

        updates = {}
        if "title" in body:
            updates["title"] = self._validate_title(body, required=True)
        if "status" in body:
            updates["status"] = self._validate_enum(body, "status",
                                                    db.VALID_STATUS)
        if "priority" in body:
            updates["priority"] = self._validate_enum(body, "priority",
                                                      db.VALID_PRIORITY)
        if not updates:
            raise ApiError(400, "invalid_input",
                           "至少需要提供一个可更新字段（title / status / priority）")

        item = db.update_item(self.server.db_path, item_id, updates)
        if item is None:
            raise ApiError(404, "not_found", "事项 %d 不存在" % item_id)
        self._send_json(200, {"item": item})

    def _handle_delete(self, id_str):
        item_id = self._parse_item_id(id_str)
        if not db.delete_item(self.server.db_path, item_id):
            raise ApiError(404, "not_found", "事项 %d 不存在" % item_id)
        self._send_json(200, {"ok": True, "id": item_id})

    # ---------- 静态前端 ----------

    def _route_static(self, method, path):
        if method not in ("GET", "HEAD"):
            self._send_api_error(
                405, "method_not_allowed",
                "静态资源不支持 %s 方法（允许：GET）" % method,
                {"Allow": "GET, HEAD"},
            )
            return
        rel = unquote(path)
        if rel == "/":
            rel = "/index.html"
        candidate = os.path.normpath(os.path.join(STATIC_DIR, rel.lstrip("/")))
        if not candidate.startswith(STATIC_DIR + os.sep):
            self._send_api_error(404, "not_found", "资源不存在：%s" % path)
            return
        if not os.path.isfile(candidate):
            self._send_api_error(404, "not_found", "资源不存在：%s" % path)
            return
        ext = os.path.splitext(candidate)[1].lower()
        content_type = MIME_BY_EXT.get(ext, "application/octet-stream")
        with open(candidate, "rb") as f:
            body = f.read()
        self._send_bytes(200, body, content_type)


def main(argv=None):
    parser = argparse.ArgumentParser(description="事项管理应用服务（标准库实现）")
    parser.add_argument("--host", default="0.0.0.0",
                        help="监听地址，默认 0.0.0.0")
    parser.add_argument("--port", type=int, default=8000,
                        help="监听端口，默认 8000")
    parser.add_argument("--db", default="items.db",
                        help="SQLite 数据库文件路径，默认 ./items.db（禁止 :memory:）")
    args = parser.parse_args(argv)

    if args.db.strip() in ("", ":memory:"):
        parser.error("--db 不支持 :memory:，重启持久化要求使用文件数据库")

    db.init_db(args.db)
    httpd = AppServer((args.host, args.port), Handler)
    httpd.db_path = args.db
    host, port = httpd.server_address[0], httpd.server_address[1]
    print("事项管理应用已启动：http://%s:%d/ （数据库：%s）"
          % (host, port, os.path.abspath(args.db)), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止服务…", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
