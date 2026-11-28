"""Issue board HTTP server: JSON REST API + static frontend.

Standard library only (http.server, sqlite3 via store.py). Run:

    python3 server.py [--port 8000] [--host 0.0.0.0] [--db data/items.db]

Routes (analysis-report.md §3.2, frozen):
    GET    /                  -> static/index.html
    GET    /index.html        -> static/index.html
    GET    /style.css         -> static/style.css
    GET    /app.js            -> static/app.js
    GET    /api/items         -> list (status filter, q search, pagination)
    POST   /api/items         -> create
    GET    /api/items/{id}    -> read one
    PUT    /api/items/{id}    -> partial update
    DELETE /api/items/{id}    -> delete
Trailing slashes on API paths are normalized. Unknown path -> 404
NOT_FOUND; known path with unsupported method -> 405 METHOD_NOT_ALLOWED.
"""

import argparse
import json
import math
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qsl

import store as store_mod
import validation
from validation import ApiError, err

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
DEFAULT_DB = os.path.join(BASE_DIR, "data", "items.db")

# Exact whitelist of static files: URL path -> (filename, content type).
# Exact matching prevents any path traversal (.., absolute paths,
# percent-encoded variants all simply miss the whitelist -> 404).
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}

ITEM_PATH_RE = re.compile(r"^/api/items/([^/]+)$")

JSON_CT = "application/json; charset=utf-8"


class RequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "IssueBoard/1.0"

    # ``store`` is injected by run() via a subclass.
    store = None

    # ---- plumbing ---------------------------------------------------------

    def log_message(self, fmt, *args):
        sys.stderr.write("[server] %s\n" % (fmt % args))

    def _send_bytes(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, JSON_CT)

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def _dispatch(self):
        # Always drain the request body first so keep-alive stays in sync.
        raw_body = self._read_body() if self.command in (
            "POST", "PUT", "PATCH") else b""
        parsed = urlparse(self.path)
        path = parsed.path
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")
            if path == "":
                path = "/"
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        try:
            self._route(self.command, path, query, raw_body)
        except ApiError as exc:
            self._send_json(exc.http_status, exc.to_body())
        except BrokenPipeError:
            pass
        except Exception as exc:  # pragma: no cover - defensive
            self._send_json(
                500,
                {"error": {"code": "INTERNAL_ERROR",
                          "message": "服务器内部错误：{}".format(exc)}},
            )

    do_GET = _dispatch
    do_POST = _dispatch
    do_PUT = _dispatch
    do_DELETE = _dispatch
    do_PATCH = _dispatch
    do_HEAD = _dispatch
    do_OPTIONS = _dispatch

    # ---- routing ----------------------------------------------------------

    def _route(self, method, path, query, raw_body):
        if path == "/api/items":
            if method == "GET":
                return self._list_items(query)
            if method == "POST":
                return self._create_item(raw_body)
            raise err(405, "METHOD_NOT_ALLOWED",
                      "该路径不支持 {} 方法（/api/items 仅支持 GET、POST）"
                      .format(method))

        match = ITEM_PATH_RE.match(path)
        if match:
            item_id = validation.parse_item_id(match.group(1))
            if method == "GET":
                return self._get_item(item_id)
            if method == "PUT":
                return self._update_item(item_id, raw_body)
            if method == "DELETE":
                return self._delete_item(item_id)
            raise err(405, "METHOD_NOT_ALLOWED",
                      "该路径不支持 {} 方法（/api/items/{{id}} 仅支持 "
                      "GET、PUT、DELETE）".format(method))

        if path in STATIC_FILES:
            if method in ("GET", "HEAD"):
                return self._serve_static(path)
            raise err(405, "METHOD_NOT_ALLOWED",
                      "静态资源仅支持 GET 方法")

        # Unknown path, including unknown /api/*.
        raise err(404, "NOT_FOUND", "路径不存在：{}".format(path))

    # ---- static -----------------------------------------------------------

    def _serve_static(self, path):
        filename, content_type = STATIC_FILES[path]
        with open(os.path.join(STATIC_DIR, filename), "rb") as fh:
            self._send_bytes(200, fh.read(), content_type)

    # ---- API handlers -----------------------------------------------------

    def _list_items(self, query):
        status, q, page, page_size = validation.validate_list_query(query)
        items, total = self.store.list_items(
            status=status, q=q, page=page, page_size=page_size)
        pages = 0 if total == 0 else math.ceil(total / page_size)
        self._send_json(200, {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": pages,
        })

    def _create_item(self, raw_body):
        data = validation.parse_json_object(raw_body)
        fields = validation.validate_create_body(data)
        item = self.store.create_item(
            fields["title"], fields["description"],
            fields["status"], fields["priority"])
        self._send_json(201, item)

    def _get_item(self, item_id):
        item = self.store.get_item(item_id)
        if item is None:
            raise err(404, "ITEM_NOT_FOUND",
                      "记录不存在：id={}".format(item_id))
        self._send_json(200, item)

    def _update_item(self, item_id, raw_body):
        data = validation.parse_json_object(raw_body)
        fields = validation.validate_update_body(data)
        item = self.store.update_item(item_id, fields)
        if item is None:
            raise err(404, "ITEM_NOT_FOUND",
                      "记录不存在：id={}".format(item_id))
        self._send_json(200, item)

    def _delete_item(self, item_id):
        deleted = self.store.delete_item(item_id)
        if not deleted:
            raise err(404, "ITEM_NOT_FOUND",
                      "记录不存在：id={}".format(item_id))
        self._send_json(200, {"deleted": True, "id": item_id})


def run(host="0.0.0.0", port=8000, db_path=DEFAULT_DB):
    """Create the store, bind the server and serve forever."""
    store = store_mod.Store(db_path)
    handler = type("BoundRequestHandler", (RequestHandler,), {"store": store})
    httpd = ThreadingHTTPServer((host, port), handler)
    actual_port = httpd.server_address[1]
    print("issue-board serving on http://{}:{}/ (db: {})".format(
        host, actual_port, db_path), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return actual_port


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="事项管理应用（Python 标准库 HTTP + SQLite）")
    parser.add_argument("--port", type=int, default=8000,
                        help="监听端口（默认 8000）")
    parser.add_argument("--host", default="0.0.0.0",
                        help="监听地址（默认 0.0.0.0，便于预览访问）")
    parser.add_argument("--db", default=DEFAULT_DB,
                        help="SQLite 数据库文件路径（默认 data/items.db）")
    args = parser.parse_args(argv)
    run(host=args.host, port=args.port, db_path=args.db)


if __name__ == "__main__":
    main()
