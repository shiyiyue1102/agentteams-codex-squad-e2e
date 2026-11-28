"""HTTP 路由层：仅标准库 http.server 实现 API 与静态资源服务。

路由（对应 design-spec §3）：
    GET    /api/health          → {"status": "ok"}
    POST   /api/issues          → 201 {"issue": {...}}
    GET    /api/issues          → 200 列表（搜索/筛选/排序/分页）
    GET    /api/issues/{id}     → 200 {"issue": {...}}
    PATCH  /api/issues/{id}     → 200 {"issue": {...}}
    DELETE /api/issues/{id}     → 200 {"ok": true, "id": N}
    GET    /                    → index.html
    GET    /styles.css /app.js  → static 目录内文件（禁止越界）
其余：未知路径 → 404 JSON；已知路径错误方法 → 405 JSON + Allow 头。
"""

import json
import os
import posixpath
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

from . import db, validation
from .validation import ApiError

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".map": "application/json; charset=utf-8",
}

ISSUE_ID_RE = re.compile(r"^/api/issues/([^/]+)$")

ALLOW_COLLECTION = "GET, POST"
ALLOW_ITEM = "GET, PATCH, DELETE"
ALLOW_HEALTH = "GET"


class IssueBoardHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "IssueBoard/1.0"

    # ---------- 基础设施 ----------

    @property
    def db_path(self):
        return self.server.db_path

    def log_message(self, fmt, *args):  # 精简日志，避免噪音
        pass

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_api_error(self, err):
        headers = {}
        if err.code == "METHOD_NOT_ALLOWED":
            headers["Allow"] = err.message_extra.get("allow", "")
        self._send_json(err.http_status, err.to_body(), headers)

    def _send_bytes(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _read_body(self):
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            return b""
        try:
            length = int(length_header)
        except ValueError:
            return b""
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def _method_not_allowed(self, allow):
        err = ApiError(405, "METHOD_NOT_ALLOWED",
                       f"该路径不支持 {self.command} 方法", None)
        err.message_extra = {"allow": allow}
        return err

    # ---------- 分发 ----------

    def _dispatch(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/health":
                self._handle_health()
            elif path == "/api/issues":
                self._handle_collection()
            elif ISSUE_ID_RE.match(path):
                self._handle_item(ISSUE_ID_RE.match(path).group(1))
            elif path.startswith("/api/"):
                raise ApiError(404, "NOT_FOUND", f"未知接口路径：{path}")
            else:
                self._handle_static(path)
        except ApiError as err:
            self._send_api_error(err)
        except BrokenPipeError:
            pass
        except Exception as exc:  # 兜底：500 INTERNAL
            self._send_json(500, {"error": {
                "code": "INTERNAL",
                "message": f"服务器内部错误：{type(exc).__name__}"}})

    def do_GET(self):
        self._dispatch()

    def do_POST(self):
        self._dispatch()

    def do_PATCH(self):
        self._dispatch()

    def do_DELETE(self):
        self._dispatch()

    def do_PUT(self):
        self._dispatch()

    def do_HEAD(self):
        self._dispatch()

    # ---------- 各路由处理 ----------

    def _handle_health(self):
        if self.command not in ("GET", "HEAD"):
            raise self._method_not_allowed(ALLOW_HEALTH)
        self._send_json(200, {"status": "ok"})

    def _handle_collection(self):
        if self.command == "GET" or self.command == "HEAD":
            self._list_issues()
        elif self.command == "POST":
            self._create_issue()
        else:
            raise self._method_not_allowed(ALLOW_COLLECTION)

    def _handle_item(self, raw_id):
        if self.command in ("GET", "HEAD"):
            self._get_issue(raw_id)
        elif self.command == "PATCH":
            self._patch_issue(raw_id)
        elif self.command == "DELETE":
            self._delete_issue(raw_id)
        else:
            raise self._method_not_allowed(ALLOW_ITEM)

    def _create_issue(self):
        data = validation.parse_body_json(self._read_body())
        fields = validation.validate_create_payload(data)
        conn = db.connect(self.db_path)
        try:
            issue = db.insert_issue(conn, **fields)
        finally:
            conn.close()
        self._send_json(201, {"issue": issue})

    def _list_issues(self):
        query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
        params = validation.validate_list_params(query)
        conn = db.connect(self.db_path)
        try:
            items, total = db.list_issues(conn, **params)
        finally:
            conn.close()
        page, page_size = params["page"], params["page_size"]
        total_pages = max(1, -(-total // page_size))
        self._send_json(200, {
            "items": items,
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
            "keyword": params["keyword"],
            "status": params["status"],
        })

    def _get_issue(self, raw_id):
        issue_id = validation.parse_path_id(raw_id)
        conn = db.connect(self.db_path)
        try:
            issue = db.get_issue_by_id(conn, issue_id)
        finally:
            conn.close()
        if issue is None:
            raise validation.not_found(issue_id)
        self._send_json(200, {"issue": issue})

    def _patch_issue(self, raw_id):
        # 校验顺序：JSON → id 格式 → 存在性 → 字段
        data = validation.parse_body_json(self._read_body())
        issue_id = validation.parse_path_id(raw_id)
        conn = db.connect(self.db_path)
        try:
            existing = db.get_issue_by_id(conn, issue_id)
            if existing is None:
                raise validation.not_found(issue_id)
            updates = validation.validate_patch_payload(data)
            issue = db.update_issue(conn, issue_id, updates)
        finally:
            conn.close()
        self._send_json(200, {"issue": issue})

    def _delete_issue(self, raw_id):
        issue_id = validation.parse_path_id(raw_id)
        conn = db.connect(self.db_path)
        try:
            deleted = db.delete_issue(conn, issue_id)
        finally:
            conn.close()
        if not deleted:
            raise validation.not_found(issue_id)
        self._send_json(200, {"ok": True, "id": issue_id})

    # ---------- 静态资源 ----------

    def _handle_static(self, path):
        if self.command not in ("GET", "HEAD"):
            raise ApiError(404, "NOT_FOUND", f"未知路径：{path}")
        rel = unquote(path)
        if rel == "/" or rel == "":
            rel = "/index.html"
        rel = posixpath.normpath(rel).lstrip("/")
        if rel.startswith("..") or "/../" in f"/{rel}/" or rel.startswith("/"):
            raise ApiError(404, "NOT_FOUND", "资源不存在")
        candidate = os.path.normpath(os.path.join(STATIC_DIR, rel))
        static_root = os.path.normpath(STATIC_DIR)
        if not candidate.startswith(static_root + os.sep) and candidate != static_root:
            raise ApiError(404, "NOT_FOUND", "资源不存在")
        if not os.path.isfile(candidate):
            raise ApiError(404, "NOT_FOUND", f"资源不存在：/{path.lstrip('/')}")
        ext = os.path.splitext(candidate)[1].lower()
        content_type = CONTENT_TYPES.get(ext, "application/octet-stream")
        with open(candidate, "rb") as fh:
            body = fh.read()
        self._send_bytes(200, body, content_type)


def build_server(host, port, db_path):
    """构建 ThreadingHTTPServer；port=0 时由系统分配端口。"""
    server = ThreadingHTTPServer((host, port), IssueBoardHandler)
    server.db_path = db_path
    server.daemon_threads = True
    return server
