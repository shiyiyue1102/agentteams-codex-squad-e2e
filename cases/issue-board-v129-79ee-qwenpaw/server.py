#!/usr/bin/env python3
"""事项管理应用入口（design-spec §1.1）。

用法：
    python3 server.py [--host HOST] [--port PORT] [--db PATH]

默认：``--host 0.0.0.0 --port 8000 --db <case 根>/data/issues.db``。
仅使用 Python 标准库，无任何第三方运行依赖，不访问外网。
Ctrl+C（SIGINT）可安全停止，已提交的数据不会丢失。
"""

from __future__ import annotations

import argparse
import os
import sys
from http.server import ThreadingHTTPServer

CASE_ROOT = os.path.dirname(os.path.abspath(__file__))
if CASE_ROOT not in sys.path:
    sys.path.insert(0, CASE_ROOT)

from app.api import make_handler  # noqa: E402  (需在 sys.path 设置之后导入)
from app.db import IssueStore, assert_enum_values  # noqa: E402

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8000
DEFAULT_DB = os.path.join(CASE_ROOT, "data", "issues.db")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="server.py",
        description="事项管理应用（Python 标准库 HTTP 服务 + SQLite，零外部依赖）",
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help=f"监听地址，默认 {DEFAULT_HOST}（同网络其他机器可访问；仅本机可用 127.0.0.1）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"监听端口，默认 {DEFAULT_PORT}；填 0 表示由系统分配空闲端口",
    )
    parser.add_argument(
        "--db",
        default=DEFAULT_DB,
        help=(
            "SQLite 数据库文件路径，默认 <case 根>/data/issues.db；"
            "相对路径按当前工作目录解析，测试时请指向独立的临时库以免污染开发数据"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    assert_enum_values()

    try:
        store = IssueStore(args.db)
    except OSError as exc:
        print(f"[issue-board] 数据库初始化失败：{exc}", file=sys.stderr)
        print(
            "[issue-board] 请检查 --db 路径是否存在、当前用户是否有读写权限。",
            file=sys.stderr,
        )
        return 2

    handler = make_handler(store)
    try:
        httpd = ThreadingHTTPServer((args.host, args.port), handler)
    except OSError as exc:
        print(f"[issue-board] 无法监听 {args.host}:{args.port} — {exc}", file=sys.stderr)
        print(
            "[issue-board] 端口可能已被占用，换一个端口重试，例如："
            f"python3 server.py --port {args.port + 1}",
            file=sys.stderr,
        )
        return 2

    httpd.daemon_threads = True
    bound_host, bound_port = httpd.server_address[0], httpd.server_address[1]
    display_host = "127.0.0.1" if bound_host in ("0.0.0.0", "::", "") else bound_host

    print(f"事项管理服务已启动：http://{display_host}:{bound_port}/", flush=True)
    print(
        f"[issue-board] 监听地址 {bound_host}:{bound_port}，数据库 {store.db_path}",
        flush=True,
    )
    print(
        f"[issue-board] 健康检查：curl http://{display_host}:{bound_port}/api/health",
        flush=True,
    )
    print("[issue-board] 按 Ctrl+C 停止服务（已提交数据不会丢失）", flush=True)

    try:
        httpd.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("\n[issue-board] 收到 Ctrl+C，正在停止服务……", flush=True)
    finally:
        httpd.server_close()
        print(f"[issue-board] 服务已停止，数据保存在 {store.db_path}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
