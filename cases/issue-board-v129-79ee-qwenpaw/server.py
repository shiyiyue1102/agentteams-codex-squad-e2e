#!/usr/bin/env python3
"""事项管理应用 — 服务入口（仅 Python 标准库）。

用法:
    python3 server.py [--host HOST] [--port PORT] [--db PATH]

默认: --host 0.0.0.0 --port 8000 --db data/issues.db（相对本文件所在目录）。
Ctrl+C (SIGINT) 可安全停止，已提交数据不会丢失。
"""

import argparse
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from app.api import build_server  # noqa: E402
from app.db import init_db  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="事项管理应用服务器（Python 标准库 + SQLite，无第三方依赖）"
    )
    parser.add_argument("--host", default="0.0.0.0", help="监听地址，默认 0.0.0.0")
    parser.add_argument("--port", type=int, default=8000, help="监听端口，默认 8000")
    parser.add_argument(
        "--db",
        default=os.path.join(BASE_DIR, "data", "issues.db"),
        help="SQLite 数据库文件路径，默认 data/issues.db（相对 case 根）",
    )
    args = parser.parse_args(argv)

    db_path = os.path.abspath(args.db)
    init_db(db_path)

    server = build_server(args.host, args.port, db_path)
    host, port = server.server_address[0], server.server_address[1]
    print(f"[issue-board] db      : {db_path}", flush=True)
    print(f"[issue-board] serving : http://{host}:{port}", flush=True)
    print("[issue-board] 按 Ctrl+C 停止服务", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[issue-board] 正在停止……", flush=True)
    finally:
        server.server_close()
        print("[issue-board] 已停止，数据已持久化。", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
