"""HTTP 路由、响应封装与静态资源服务（design-spec §3、§3.7）。

- 所有 ``/api/`` 响应均为 UTF-8 JSON，``Content-Type: application/json; charset=utf-8``。
- 错误响应统一为 ``{"error": {"code", "message", "field"?}}``。
- 静态资源只从本包 ``static/`` 目录提供，路径穿越一律 404。
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from http.server import BaseHTTPRequestHandler
from typing import Any, Dict, Iterable, Optional
from urllib.parse import parse_qs, unquote, urlparse

from . import validation
from .db import IssueStore
from .validation import ApiError

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

JSON_CONTENT_TYPE = "application/json; charset=utf-8"

STATIC_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": JSON_CONTENT_TYPE,
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".woff2": "font/woff2",
}

MAX_BODY_BYTES = 5 * 1024 * 1024


def make_handler(store: IssueStore) -> type:
    """构造绑定指定存储的请求处理器类。"""

    class IssueBoardHandler(BaseHTTPRequestHandler):
        """事项管理应用 HTTP 处理器。"""

        # 实际存储实例在类定义之后绑定（类体无法直接读取外层函数作用域的名字）
        store: IssueStore = None  # type: ignore[assignment]
        protocol_version = "HTTP/1.1"
        server_version = "IssueBoard/1.2.9"
        sys_version = ""

        # -- 入口 ---------------------------------------------------------

        def do_GET(self) -> None:  # noqa: N802 (标准库命名)
            self._dispatch("GET")

        def do_HEAD(self) -> None:  # noqa: N802
            self._dispatch("HEAD")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def do_PATCH(self) -> None:  # noqa: N802
            self._dispatch("PATCH")

        def do_DELETE(self) -> None:  # noqa: N802
            self._dispatch("DELETE")

        def do_PUT(self) -> None:  # noqa: N802
            self._dispatch("PUT")

        def do_OPTIONS(self) -> None:  # noqa: N802
            self._dispatch("OPTIONS")

        def _dispatch(self, method: str) -> None:
            try:
                body = self._read_body()
                self._route(method, body)
            except ApiError as exc:
                self._send_json(exc.status, exc.to_dict(), exc.headers)
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception:  # 正常操作路径不得出现
                traceback.print_exc(file=sys.stderr)
                try:
                    self._send_json(
                        500,
                        validation.internal_error().to_dict(),
                    )
                except Exception:
                    pass

        # -- 路由 ---------------------------------------------------------

        def _route(self, method: str, body: bytes) -> None:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            if path != "/" and path.endswith("/"):
                path = path.rstrip("/") or "/"
            query = parse_qs(parsed.query, keep_blank_values=True)

            if path == "/api/health":
                self._require_method(method, ("GET",))
                self._send_json(200, {"status": "ok"})
                return

            if path == "/api/issues":
                self._require_method(method, ("GET", "POST"))
                if method == "POST":
                    self._create_issue(body)
                else:
                    self._list_issues(query)
                return

            if path.startswith("/api/issues/"):
                raw_id = path[len("/api/issues/") :]
                if not raw_id or "/" in raw_id:
                    raise validation.not_found_path(path)
                self._require_method(method, ("GET", "PATCH", "DELETE"))
                if method == "PATCH":
                    # 校验顺序：① JSON 解析 → ② id 格式 → ③ 存在性 → ④ 字段校验
                    data = validation.parse_json_body(body)
                    self._patch_issue(validation.parse_id(raw_id), data)
                elif method == "DELETE":
                    self._delete_issue(validation.parse_id(raw_id))
                else:
                    self._get_issue(validation.parse_id(raw_id))
                return

            if path.startswith("/api/"):
                raise validation.not_found_path(path)

            self._serve_static(method, path)

        def _require_method(self, method: str, allowed: Iterable[str]) -> None:
            allowed_tuple = tuple(allowed)
            if method in allowed_tuple:
                return
            if method == "HEAD" and "GET" in allowed_tuple:
                return
            raise validation.method_not_allowed(allowed_tuple)

        # -- API 实现 -----------------------------------------------------

        def _create_issue(self, body: bytes) -> None:
            data = validation.parse_json_body(body)
            fields = validation.validate_create_body(data)
            issue = self.store.create_issue(
                fields["title"],
                fields["description"],
                fields["status"],
                fields["priority"],
            )
            self._send_json(201, {"issue": issue})

        def _list_issues(self, query: Dict[str, Any]) -> None:
            params = validation.parse_list_query(query)
            result = self.store.list_issues(
                keyword=params.keyword,
                status=params.status,
                page=params.page,
                page_size=params.page_size,
                sort=params.sort,
                order=params.order,
            )
            result["keyword"] = params.keyword
            result["status"] = params.status
            self._send_json(200, result)

        def _get_issue(self, issue_id: int) -> None:
            issue = self.store.get_issue(issue_id)
            if issue is None:
                raise validation.not_found_issue(issue_id)
            self._send_json(200, {"issue": issue})

        def _patch_issue(self, issue_id: int, data: Dict[str, Any]) -> None:
            existing = self.store.get_issue(issue_id)
            if existing is None:
                raise validation.not_found_issue(issue_id)
            fields = validation.validate_patch_body(data)
            issue = self.store.update_issue(issue_id, fields)
            if issue is None:
                raise validation.not_found_issue(issue_id)
            self._send_json(200, {"issue": issue})

        def _delete_issue(self, issue_id: int) -> None:
            if not self.store.delete_issue(issue_id):
                raise validation.not_found_issue(issue_id)
            self._send_json(200, {"ok": True, "id": issue_id})

        # -- 静态资源 -----------------------------------------------------

        def _serve_static(self, method: str, path: str) -> None:
            relative = path.lstrip("/")
            if relative == "":
                relative = "index.html"
            root = os.path.realpath(STATIC_DIR)
            candidate = os.path.realpath(os.path.join(root, relative))
            if candidate != root and not candidate.startswith(root + os.sep):
                raise validation.not_found_path(path)
            if not os.path.isfile(candidate):
                raise validation.not_found_path(path)
            if method not in ("GET", "HEAD"):
                raise validation.method_not_allowed(("GET",))
            with open(candidate, "rb") as handle:
                payload = handle.read()
            extension = os.path.splitext(candidate)[1].lower()
            self._send_bytes(
                200,
                payload,
                STATIC_CONTENT_TYPES.get(extension, "application/octet-stream"),
            )

        # -- 响应与请求体 -------------------------------------------------

        def _send_json(
            self,
            status: int,
            payload: Any,
            extra_headers: Optional[Dict[str, str]] = None,
        ) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, body, JSON_CONTENT_TYPE, extra_headers)

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra_headers: Optional[Dict[str, str]] = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in (extra_headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _read_body(self) -> bytes:
            transfer_encoding = (self.headers.get("Transfer-Encoding") or "").lower()
            if "chunked" in transfer_encoding:
                return self._read_chunked_body()
            raw_length = self.headers.get("Content-Length")
            if not raw_length:
                return b""
            try:
                length = int(raw_length)
            except ValueError:
                return b""
            if length <= 0:
                return b""
            length = min(length, MAX_BODY_BYTES)
            return self.rfile.read(length)

        def _read_chunked_body(self) -> bytes:
            chunks = bytearray()
            while True:
                line = self.rfile.readline(65536).strip()
                if not line:
                    continue
                try:
                    size = int(line.split(b";")[0], 16)
                except ValueError:
                    break
                if size == 0:
                    self.rfile.readline(65536)
                    break
                chunks.extend(self.rfile.read(size))
                self.rfile.readline(65536)
                if len(chunks) > MAX_BODY_BYTES:
                    break
            return bytes(chunks)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            sys.stderr.write(
                "[issue-board] %s - %s\n" % (self.address_string(), format % args)
            )

    IssueBoardHandler.store = store
    return IssueBoardHandler
