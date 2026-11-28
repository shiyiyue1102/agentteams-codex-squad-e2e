"""HTTP 路由、JSON 编解码、静态文件服务。

基于 ``http.server.BaseHTTPRequestHandler`` 实现。路由规则见 analysis.md 2.2：

- GET    /api/issues            列表（搜索/筛选/分页）
- POST   /api/issues            新增
- GET    /api/issues/{id}       详情
- PUT    /api/issues/{id}       编辑（部分更新）
- DELETE /api/issues/{id}       删除
- GET    /api/meta              枚举元数据
- GET    /api/health            健康检查
- GET    /                      index.html
- GET    /style.css, /app.js    静态资源（白名单）

未知 API 路径 → 404 PATH_NOT_FOUND；已知路径方法不支持 → 405 METHOD_NOT_ALLOWED。
每个请求独立打开 sqlite3 连接、用完即关（适配 ThreadingHTTPServer 并发）。
"""

from __future__ import annotations

import json
import re
import sqlite3
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import db, service
from .service import ApiError

# 静态文件白名单：路径 → 文件名 + Content-Type。
_STATIC_DIR = Path(__file__).parent / "static"
_STATIC_WHITELIST = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}

_ISSUE_ID_RE = re.compile(r"^/api/issues/(.+)$")

# 已知路径集合，用于区分 404 PATH_NOT_FOUND 与 405 METHOD_NOT_ALLOWED。
_KNOWN_COLLECTION = "/api/issues"


class IssueBoardHandler(BaseHTTPRequestHandler):
    """请求处理器。类属性 ``db_path`` 由 server 启动时注入。"""

    db_path: Path
    server_version = "IssueBoard/1.2.9"

    # ---- 底层工具 ---------------------------------------------------------

    def _open_db(self) -> sqlite3.Connection:
        return db.open_initialized(self.db_path)

    def log_message(self, format, *args):  # noqa: A002 (stdlib 签名)
        # 精简访问日志：默认写到 stderr，测试时可静默。
        import sys

        sys.stderr.write("[server] %s\n" % (format % args))

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error_api(self, status: int, code: str, message: str) -> None:
        self._send_json(status, {"error": {"code": code, "message": message}})

    def _read_json_body(self) -> dict:
        length_header = self.headers.get("Content-Length")
        try:
            length = int(length_header) if length_header else 0
        except (TypeError, ValueError):
            length = 0
        if length <= 0:
            raise ApiError(400, "INVALID_JSON", "请求体不能为空且必须为合法 JSON 对象")
        # 限制请求体大小，防御异常大的输入（略大于描述上限）。
        max_bytes = service.DESCRIPTION_MAX_LENGTH * 8 + 4096
        if length > max_bytes:
            raise ApiError(400, "INVALID_JSON", "请求体过大")
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "INVALID_JSON", "请求体必须为合法 JSON 对象")
        if not isinstance(payload, dict):
            raise ApiError(400, "INVALID_JSON", "请求体必须为 JSON 对象")
        return payload

    # ---- 路由分发 ---------------------------------------------------------

    def do_GET(self):  # noqa: N802 (stdlib 命名)
        self._dispatch("GET")

    def do_POST(self):  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self):  # noqa: N802
        self._dispatch("PUT")

    def do_DELETE(self):  # noqa: N802
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query, keep_blank_values=True)

        try:
            self._route(method, path, query)
        except ApiError as exc:
            self._send_json(exc.http_status, exc.to_dict())
        except BrokenPipeError:
            # 客户端断开，忽略。
            pass
        except Exception as exc:  # noqa: BLE001 - 兜底 500
            self._send_error_api(500, "INTERNAL_ERROR", f"服务器内部错误：{exc}")

    def _route(self, method: str, path: str, query: dict) -> None:
        # ---- 静态文件 ----
        if not path.startswith("/api"):
            if method != "GET":
                self._send_error_api(405, "METHOD_NOT_ALLOWED", f"{path} 不支持 {method} 方法")
                return
            self._serve_static(path)
            return

        # ---- 健康检查 ----
        if path == "/api/health":
            if method != "GET":
                self._send_error_api(405, "METHOD_NOT_ALLOWED", "/api/health 仅支持 GET")
                return
            self._send_json(200, {"ok": True})
            return

        # ---- 元数据 ----
        if path == "/api/meta":
            if method != "GET":
                self._send_error_api(405, "METHOD_NOT_ALLOWED", "/api/meta 仅支持 GET")
                return
            self._send_json(200, service.get_meta())
            return

        # ---- 集合 /api/issues ----
        if path == _KNOWN_COLLECTION:
            if method == "GET":
                self._handle_list(query)
            elif method == "POST":
                self._handle_create()
            else:
                self._send_error_api(405, "METHOD_NOT_ALLOWED", f"/api/issues 不支持 {method} 方法")
            return

        # ---- 单个 /api/issues/{id} ----
        match = _ISSUE_ID_RE.match(path)
        if match:
            raw_id = match.group(1)
            issue_id = service.parse_positive_id(raw_id)  # 可能抛 INVALID_ID
            if method == "GET":
                self._handle_get_one(issue_id)
            elif method == "PUT":
                self._handle_update(issue_id)
            elif method == "DELETE":
                self._handle_delete(issue_id)
            else:
                self._send_error_api(405, "METHOD_NOT_ALLOWED", f"{path} 不支持 {method} 方法")
            return

        # ---- 未知 API 路径 ----
        self._send_error_api(404, "PATH_NOT_FOUND", f"未知路径 {path}")

    # ---- 静态服务 ----
    def _serve_static(self, path: str) -> None:
        entry = _STATIC_WHITELIST.get(path)
        if entry is None:
            self._send_error_api(404, "PATH_NOT_FOUND", f"未知路径 {path}")
            return
        filename, content_type = entry
        file_path = _STATIC_DIR / filename
        if not file_path.is_file():
            self._send_error_api(500, "INTERNAL_ERROR", f"静态文件缺失：{filename}")
            return
        try:
            body = file_path.read_bytes()
        except OSError as exc:
            self._send_error_api(500, "INTERNAL_ERROR", f"读取静态文件失败：{exc}")
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ---- API 处理 ----
    def _handle_list(self, query: dict) -> None:
        def first(key, default=None):
            values = query.get(key)
            if not values:
                return default
            return values[0]

        keyword = first("keyword", "")
        raw_status = first("status", None)
        raw_page = first("page", None)
        raw_page_size = first("page_size", None)

        status = service.parse_status_filter(raw_status)
        page, page_size = service.parse_pagination(raw_page, raw_page_size)

        conn = self._open_db()
        try:
            result = service.list_issues(
                conn, keyword=keyword, status=status, page=page, page_size=page_size
            )
        finally:
            conn.close()
        self._send_json(200, result)

    def _handle_create(self) -> None:
        payload = self._read_json_body()
        conn = self._open_db()
        try:
            issue = service.create_issue(conn, payload)
        finally:
            conn.close()
        self._send_json(201, issue)

    def _handle_get_one(self, issue_id: int) -> None:
        conn = self._open_db()
        try:
            issue = service.get_issue(conn, issue_id)
        finally:
            conn.close()
        self._send_json(200, issue)

    def _handle_update(self, issue_id: int) -> None:
        payload = self._read_json_body()
        conn = self._open_db()
        try:
            issue = service.update_issue(conn, issue_id, payload)
        finally:
            conn.close()
        self._send_json(200, issue)

    def _handle_delete(self, issue_id: int) -> None:
        conn = self._open_db()
        try:
            result = service.delete_issue(conn, issue_id)
        finally:
            conn.close()
        self._send_json(200, result)
