"""支持 ``python3 -m app`` 启动。"""

from .server import main

if __name__ == "__main__":
    raise SystemExit(main())
