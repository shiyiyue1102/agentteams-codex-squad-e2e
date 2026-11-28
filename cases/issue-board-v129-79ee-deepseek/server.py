#!/usr/bin/env python3
"""事项管理应用后端入口。

用法::

    python3 server.py [--host 0.0.0.0] [--port 8000] [--db data/issues.db]

- 默认绑定 ``0.0.0.0:8000``，便于同网络另一主机（如 browser-qa 预览）访问。
- 静态目录与默认 DB 路径相对脚本自身位置解析，任意 cwd 下均可启动。
- 端口被占用时打印清晰错误并以非零状态码退出，可用 ``--port`` 更换。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 保证以脚本方式直接运行时也能 import app 包。
_BASE_DIR = Path(__file__).resolve().parent
if str(_BASE_DIR) not in sys.path:
    sys.path.insert(0, str(_BASE_DIR))

from app import db  # noqa: E402
from app.handler import IssueBoardHandler  # noqa: E402

try:
    from http.server import ThreadingHTTPServer
except ImportError:  # Python < 3.7 兜底
    from socketserver import ThreadingMixIn
    from http.server import HTTPServer

    class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
        daemon_threads = True


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="事项管理应用后端（Python 标准库 HTTP + SQLite）"
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="监听地址（默认 0.0.0.0，便于同网络访问）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="监听端口（默认 8000）",
    )
    parser.add_argument(
        "--db",
        default=str(_BASE_DIR / "data" / "issues.db"),
        help="SQLite 数据库文件路径（默认 <脚本目录>/data/issues.db）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)

    db_path = db.resolve_db_path(args.db)
    # 启动时初始化 schema，确保表与索引存在。
    conn = db.open_initialized(db_path)
    conn.close()

    IssueBoardHandler.db_path = db_path

    try:
        httpd = ThreadingHTTPServer((args.host, args.port), IssueBoardHandler)
    except OSError as exc:
        sys.stderr.write(
            f"[错误] 无法在 {args.host}:{args.port} 启动服务：{exc}\n"
            f"       端口可能已被占用，请使用 --port 指定其他端口。\n"
        )
        return 1

    display_host = args.host if args.host not in ("0.0.0.0", "") else "127.0.0.1"
    print(f"[事项管理] 数据库: {db_path}")
    print(f"[事项管理] 服务已启动: http://{display_host}:{args.port}")
    print("[事项管理] 按 Ctrl+C 停止")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[事项管理] 正在关闭服务…")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
