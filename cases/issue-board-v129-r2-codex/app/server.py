"""HTTP 服务：路由、静态资源、统一 JSON 错误响应与 CLI 入口。

三种等价启动方式（均在 case 目录内执行）：
    python3 -m app            python3 -m app.server            python3 server.py

就绪行格式（契约 MUST）：
    issue-board listening on http://<host>:<port> db=<数据库绝对路径>
"""

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import db, validation
from .validation import ApiError

APP_VERSION = "1.0.0"
API_PREFIX = "/api/v1"
STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BODY_BYTES = 64 * 1024
DRAIN_LIMIT_BYTES = 8 * 1024 * 1024

JSON_CONTENT_TYPE = "application/json; charset=utf-8"
MIME_BY_SUFFIX = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}

HEALTH_PATH = API_PREFIX + "/health"
ITEMS_PATH = API_PREFIX + "/items"
ITEM_ID_PREFIX = API_PREFIX + "/items/"


class IssueBoardServer(ThreadingHTTPServer):
    """多线程 HTTP 服务；数据库路径挂在 server 上，处理逻辑每请求新建连接。"""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler_class, db_path):
        super().__init__(address, handler_class)
        self.db_path = str(db_path)


class IssueBoardHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "issue-board/" + APP_VERSION
    sys_version = ""

    # ---- HTTP 方法入口 -------------------------------------------------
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

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_OPTIONS(self):
        self._dispatch("OPTIONS")

    # ---- 路由 ----------------------------------------------------------
    def _dispatch(self, method):
        try:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            if path.startswith(API_PREFIX):
                self._handle_api(method, path, parse_qs(parsed.query, keep_blank_values=True))
            else:
                self._handle_static(method, path)
        except ApiError as exc:
            self._send_error(exc)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            self._send_error(ApiError(500, "INTERNAL_ERROR", "服务器内部错误", None))

    def _handle_api(self, method, path, query):
        if path == HEALTH_PATH:
            if method not in ("GET", "HEAD"):
                raise validation.method_not_allowed("GET, HEAD")
            self._send_json(200, {"status": "ok", "version": APP_VERSION})
            return

        if path == ITEMS_PATH:
            if method == "GET":
                self._list_items({key: values[-1] for key, values in query.items()})
            elif method == "POST":
                self._create_item()
            elif method == "HEAD":
                self._send_json(200, {})
            else:
                raise validation.method_not_allowed("GET, POST, HEAD")
            return

        if path.startswith(ITEM_ID_PREFIX) and "/" not in path[len(ITEM_ID_PREFIX):]:
            item_id = validation.parse_item_id(path[len(ITEM_ID_PREFIX):])
            if method == "GET":
                self._read_item(item_id)
            elif method == "PUT":
                self._update_item(item_id)
            elif method == "DELETE":
                self._delete_item(item_id)
            elif method == "HEAD":
                self._read_item(item_id)
            else:
                raise validation.method_not_allowed("GET, PUT, DELETE, HEAD")
            return

        raise ApiError(404, "NOT_FOUND", "接口不存在：%s" % path, None)

    def _handle_static(self, method, path):
        if method not in ("GET", "HEAD"):
            raise validation.method_not_allowed("GET, HEAD")
        relative = path.lstrip("/") or "index.html"
        target = self._resolve_static(relative)
        if target is None:
            raise ApiError(404, "NOT_FOUND", "资源不存在：%s" % path, None)
        payload = target.read_bytes()
        content_type = MIME_BY_SUFFIX.get(target.suffix.lower(), "application/octet-stream")
        self._send_bytes(200, payload, content_type, {"Cache-Control": "no-store"})

    def _resolve_static(self, relative):
        """静态文件解析（路径穿越防护）：越界、绝对路径、非普通文件一律返回 None。"""
        if "\x00" in relative:
            return None
        candidate = Path(relative)
        if candidate.is_absolute():
            return None
        try:
            resolved = (STATIC_DIR / candidate).resolve()
            resolved.relative_to(STATIC_DIR)
        except (OSError, ValueError):
            return None
        return resolved if resolved.is_file() else None

    # ---- 业务处理 ------------------------------------------------------
    def _with_connection(self, action):
        conn = db.connect(self.server.db_path)
        try:
            return action(conn)
        finally:
            conn.close()

    def _list_items(self, query):
        params = validation.validate_list_query(query)
        payload = self._with_connection(lambda conn: db.list_items(conn, **params))
        self._send_json(200, payload)

    def _create_item(self):
        payload = validation.parse_json_object(self._read_body())
        data = validation.validate_create_payload(payload)
        item = self._with_connection(
            lambda conn: db.create_item(conn, data["title"], data["status"], data["priority"])
        )
        self._send_json(201, item)

    def _read_item(self, item_id):
        item = self._with_connection(lambda conn: db.get_item(conn, item_id))
        if item is None:
            raise validation.not_found(item_id)
        self._send_json(200, item)

    def _update_item(self, item_id):
        payload = validation.parse_json_object(self._read_body())
        updates = validation.validate_update_payload(payload)
        item = self._with_connection(lambda conn: db.update_item(conn, item_id, updates))
        if item is None:
            raise validation.not_found(item_id)
        self._send_json(200, item)

    def _delete_item(self, item_id):
        deleted = self._with_connection(lambda conn: db.delete_item(conn, item_id))
        if not deleted:
            raise validation.not_found(item_id)
        self._send_bytes(204, b"", JSON_CONTENT_TYPE)

    def _read_body(self):
        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length) if raw_length is not None else 0
        except ValueError:
            self.close_connection = True
            raise validation.invalid_json("Content-Length 非法") from None
        if length > MAX_BODY_BYTES:
            # 先把请求体读掉再回 413，避免客户端在写入过程中被 RST 打断而收不到响应。
            if length > DRAIN_LIMIT_BYTES:
                self.close_connection = True
            else:
                self.rfile.read(length)
            raise ApiError(
                413, "PAYLOAD_TOO_LARGE", "请求体过大（上限 %d 字节）" % MAX_BODY_BYTES, None
            )
        if length <= 0:
            return b""
        return self.rfile.read(length)

    # ---- 响应封装 ------------------------------------------------------
    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, JSON_CONTENT_TYPE, {"Cache-Control": "no-store"})

    def _send_bytes(self, status, body, content_type, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if status != 204 and self.command != "HEAD" and body:
            self.wfile.write(body)

    def _send_error(self, exc):
        headers = {"Cache-Control": "no-store"}
        if exc.allow:
            headers["Allow"] = exc.allow
        body = json.dumps(exc.to_payload(), ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(exc.status)
            self.send_header("Content-Type", JSON_CONTENT_TYPE)
            self.send_header("Content-Length", str(len(body)))
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True


# ---- CLI 与服务生命周期 -------------------------------------------------
def build_arg_parser():
    parser = argparse.ArgumentParser(
        prog="issue-board",
        description="事项管理应用：Python 标准库 HTTP 服务 + SQLite，零外部运行依赖。",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="监听地址，默认 127.0.0.1；需要被其它机器/容器中的浏览器访问时使用 0.0.0.0",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="监听端口，默认 8000；被占用时明确报错并以非零码退出。传 0 由系统分配空闲端口（就绪行打印实际端口）",
    )
    parser.add_argument(
        "--db",
        default="data/issues.db",
        help="SQLite 数据库文件路径，默认 data/issues.db；相对路径以当前工作目录解析，父目录不存在时自动创建",
    )
    return parser


def create_server(host, port, db_path):
    """绑定端口并初始化数据库；端口被占用时抛出 OSError（不静默重试、不换端口）。"""
    server = IssueBoardServer((host, port), IssueBoardHandler, db.resolve_db_path(db_path))
    try:
        db.ensure_parent(server.db_path)
        conn = db.connect(server.db_path)
        try:
            db.init_schema(conn)
        finally:
            conn.close()
    except BaseException:
        server.server_close()
        raise
    return server


def serve(server):
    """打印就绪行并阻塞服务；Ctrl-C 时优雅退出（返回码 0）。"""
    host, port = server.server_address[0], server.server_address[1]
    print("issue-board listening on http://%s:%d db=%s" % (host, port, server.db_path), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("issue-board stopped", file=sys.stderr, flush=True)
    finally:
        server.server_close()


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    try:
        server = create_server(args.host, args.port, args.db)
    except OSError as exc:
        print(
            "issue-board 启动失败：无法监听 http://%s:%s（%s）" % (args.host, args.port, exc),
            file=sys.stderr,
            flush=True,
        )
        return 1
    serve(server)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
