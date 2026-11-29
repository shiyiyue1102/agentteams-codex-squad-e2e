#!/usr/bin/env python3
"""薄入口：等价于 ``python3 -m app.server``（请在 case 目录内运行）。"""

from app.server import main

if __name__ == "__main__":
    raise SystemExit(main())
