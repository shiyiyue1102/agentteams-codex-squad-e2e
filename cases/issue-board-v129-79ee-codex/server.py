#!/usr/bin/env python3
"""事项管理应用启动入口（仅 Python 标准库）。

用法：
    python3 server.py --host 0.0.0.0 --port 8000 --db ./data/items.sqlite3
"""

from __future__ import annotations

import argparse
import socket
import sys
from pathlib import Path
from typing import List, Optional

from issueboard import __version__
from issueboard.api import build_server
from issueboard.db import MEMORY_DB, DatabaseError, init_database, resolve_default_db_path

BANNER = "[issue-board]"
EXIT_USAGE = 2
EXIT_RUNTIME = 1


def detect_lan_ip() -> str:
    """返回本机在同网络中可达的 IPv4 地址；探测失败时回落 127.0.0.1。"""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.settimeout(0.5)
        probe.connect(("8.8.8.8", 53))
        return str(probe.getsockname()[0])
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        probe.close()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="server.py",
        description="事项管理应用：Python 标准库 HTTP 服务 + SQLite，前端零外部依赖。",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="监听地址，默认 127.0.0.1；需要给远端浏览器访问时传 0.0.0.0",
    )
    parser.add_argument(
        "--port",
        default="8000",
        help="监听端口，默认 8000（取值 1~65535）",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="SQLite 数据库文件路径，默认 <case 目录>/data/items.sqlite3；不接受 :memory:",
    )
    parser.add_argument(
        "--version", action="version", version=f"issue-board {__version__}"
    )
    return parser


def resolve_port(raw: str) -> Optional[int]:
    text = str(raw).strip()
    if not text.isdigit():
        return None
    port = int(text)
    if not 1 <= port <= 65535:
        return None
    return port


def resolve_db_path(raw: Optional[str]) -> Optional[Path]:
    if raw is None:
        return resolve_default_db_path()
    if raw.strip() == MEMORY_DB:
        return None
    return Path(raw).expanduser()


def main(argv: Optional[List[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)

    port = resolve_port(args.port)
    if port is None:
        print(f"{BANNER} 启动失败：--port 必须是 1~65535 之间的整数，收到 {args.port!r}")
        return EXIT_USAGE

    db_path = resolve_db_path(args.db)
    if db_path is None:
        print(
            f"{BANNER} 启动失败：不支持 --db {MEMORY_DB}。"
            "服务为每个请求单独建立数据库连接，内存库无法在请求之间共享数据，"
            "请改用可写的文件路径，例如 --db ./data/items.sqlite3。"
        )
        return EXIT_USAGE

    try:
        db_file = init_database(db_path)
    except DatabaseError as exc:
        print(f"{BANNER} 启动失败：{exc}")
        return EXIT_RUNTIME

    try:
        httpd = build_server(args.host, port, db_file)
    except OSError as exc:
        reason = exc.strerror or exc
        print(
            f"{BANNER} 启动失败：无法监听 {args.host}:{port}（{reason}）。"
            "端口可能已被占用，或该地址不属于本机，请换一个端口或地址后重试。"
        )
        return EXIT_RUNTIME

    lan_ip = detect_lan_ip()
    print(f"{BANNER} listening on http://{args.host}:{port}/")
    print(f"{BANNER} local url  http://127.0.0.1:{port}/")
    print(f"{BANNER} lan url    http://{lan_ip}:{port}/")
    print(f"{BANNER} database: {db_file}")
    sys.stdout.flush()

    try:
        httpd.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print(f"{BANNER} 收到 Ctrl+C，已停止服务。")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
