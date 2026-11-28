"""HTTP 层：路由匹配、统一错误体、请求体读取与静态文件服务。"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Tuple
from urllib.parse import unquote, urlsplit

from . import db, service
from .service import ApiError

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_FILES: Dict[str, Tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}

JSON_CONTENT_TYPE = "application/json; charset=utf-8"
PLAIN_CONTENT_TYPE = "text/plain; charset=utf-8"
NOT_FOUND_TEXT = "404 Not Found"

MAX_BODY_BYTES = service.MAX_BODY_BYTES
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
COLLECTION_ALLOW = "GET, POST"
ITEM_ALLOW = "GET, PUT, PATCH, DELETE"
META_ALLOW = "GET"


class IssueBoardHandler(BaseHTTPRequestHandler):
    """单进程同时服务静态页面与 /api 接口。"""

    protocol_version = "HTTP/1.1"
    server_version = "IssueBoard/1.0"
    sys_version = ""
    db_path: Path = Path()

    # -- 入口 ---------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - 标准库命名约定
        self._route("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._route("HEAD")

    def do_POST(self) -> None:  # noqa: N802
        self._route("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._route("PUT")

    def do_PATCH(self) -> None:  # noqa: N802
        self._route("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._route("DELETE")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._route("OPTIONS")

    def _route(self, method: str) -> None:
        self._raw_body = b""
        self._body_too_large = False
        try:
            split = urlsplit(self.path)
            path = unquote(split.path)
            if method in WRITE_METHODS:
                self._raw_body = self._read_body()
            if path == "/api" or path.startswith("/api/"):
                self._handle_api(method, path, split.query)
            else:
                self._handle_static(method, path)
        except ApiError as exc:
            self._send_json(exc.status, exc.to_payload(), exc.headers)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:  # noqa: BLE001 - 兜底，绝不泄露异常细节
            self.close_connection = True
            self._send_json(
                500,
                {
                    "error": {
                        "code": "INTERNAL_ERROR",
                        "message": service.MESSAGES["INTERNAL_ERROR"],
                        "details": {},
                    }
                },
            )

    # -- API 路由 -----------------------------------------------------------

    def _handle_api(self, method: str, path: str, query: str) -> None:
        if path == "/api/meta":
            if method != "GET":
                raise service.method_not_allowed(META_ALLOW)
            self._send_json(200, service.meta_payload())
            return

        if path == "/api/items":
            if method not in ("GET", "POST"):
                raise service.method_not_allowed(COLLECTION_ALLOW)
            with self._database() as conn:
                if method == "GET":
                    params = service.parse_list_params(query)
                    self._send_json(200, service.list_items(conn, params))
                else:
                    body = self._json_body()
                    item = service.create_item(conn, body)
                    self._send_json(
                        201, item, {"Location": f"/api/items/{item['id']}"}
                    )
            return

        prefix = "/api/items/"
        if path.startswith(prefix):
            segment = path[len(prefix):]
            if not segment or "/" in segment:
                raise service.not_found_api()
            if method not in ("GET", "PUT", "PATCH", "DELETE"):
                raise service.method_not_allowed(ITEM_ALLOW)
            item_id = service.parse_item_id(segment)
            with self._database() as conn:
                if method == "GET":
                    self._send_json(200, service.get_item(conn, item_id))
                elif method == "PUT":
                    self._send_json(
                        200, service.replace_item(conn, item_id, self._json_body())
                    )
                elif method == "PATCH":
                    self._send_json(
                        200, service.patch_item(conn, item_id, self._json_body())
                    )
                else:
                    self._send_json(200, service.delete_item(conn, item_id))
            return

        raise service.not_found_api()

    @contextmanager
    def _database(self) -> Iterator[sqlite3.Connection]:
        conn = db.connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def _json_body(self) -> Dict[str, Any]:
        content_type = self.headers.get("Content-Type")
        if not content_type:
            raise ApiError(
                415,
                "UNSUPPORTED_MEDIA_TYPE",
                service.MESSAGES["UNSUPPORTED_MEDIA_TYPE"],
                {"Content-Type": "UNSUPPORTED_MEDIA_TYPE"},
            )
        if content_type.split(";")[0].strip().lower() != "application/json":
            raise ApiError(
                415,
                "UNSUPPORTED_MEDIA_TYPE",
                service.MESSAGES["UNSUPPORTED_MEDIA_TYPE"],
                {"Content-Type": "UNSUPPORTED_MEDIA_TYPE"},
            )
        if self._body_too_large:
            raise ApiError(
                413, "PAYLOAD_TOO_LARGE", service.MESSAGES["PAYLOAD_TOO_LARGE"]
            )
        return service.parse_object_body(self._raw_body)

    # -- 请求体读取 ---------------------------------------------------------

    def _read_body(self) -> bytes:
        encoding = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in encoding:
            return self._read_chunked_body()
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return b""
        try:
            length = int(raw_length.strip())
        except ValueError:
            return b""
        if length <= 0:
            return b""
        if length > MAX_BODY_BYTES:
            self._body_too_large = True
            self.close_connection = True
            return b""
        return self.rfile.read(length)

    def _read_chunked_body(self) -> bytes:
        chunks = []
        total = 0
        while True:
            line = self.rfile.readline(65536)
            if not line:
                break
            try:
                size = int(line.strip().split(b";")[0] or b"0", 16)
            except ValueError:
                self.close_connection = True
                return b""
            if size == 0:
                while True:
                    trailer = self.rfile.readline(65536)
                    if trailer in (b"\r\n", b"\n", b""):
                        break
                break
            total += size
            if total > MAX_BODY_BYTES:
                self._body_too_large = True
                self.close_connection = True
                return b""
            chunks.append(self.rfile.read(size))
            self.rfile.read(2)
        return b"".join(chunks)

    # -- 静态资源 -----------------------------------------------------------

    def _handle_static(self, method: str, path: str) -> None:
        entry = STATIC_FILES.get(path)
        if entry is None or method not in ("GET", "HEAD"):
            self._send_text(404, NOT_FOUND_TEXT, PLAIN_CONTENT_TYPE)
            return
        filename, content_type = entry
        try:
            payload = (STATIC_DIR / filename).read_bytes()
        except OSError:
            self._send_text(404, NOT_FOUND_TEXT, PLAIN_CONTENT_TYPE)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(payload)

    # -- 响应输出 -----------------------------------------------------------

    def _send_json(
        self,
        status: int,
        payload: Dict[str, Any],
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", JSON_CONTENT_TYPE)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_text(self, status: int, text: str, content_type: str) -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        """默认静默访问日志，避免污染启动输出；需要时设置环境变量开启。"""
        if os.environ.get("ISSUEBOARD_ACCESS_LOG"):
            super().log_message(fmt, *args)


class IssueBoardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128
    db_path: Path = Path()


def build_server(host: str, port: int, db_path: Path) -> IssueBoardServer:
    """创建（并绑定）HTTP 服务；数据库路径通过类属性注入 handler。"""
    resolved = Path(db_path)
    handler_class = type(
        "BoundIssueBoardHandler", (IssueBoardHandler,), {"db_path": resolved}
    )
    server = IssueBoardServer((host, port), handler_class)
    server.db_path = resolved
    return server
