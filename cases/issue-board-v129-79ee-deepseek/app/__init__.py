"""事项管理应用后端包。

仅使用 Python 标准库（http.server、sqlite3、json、argparse、pathlib 等），
零外部运行依赖。包内模块划分：

- db.py       SQLite 连接与建表/索引初始化
- service.py  业务逻辑：校验、CRUD、搜索/筛选/分页
- handler.py  HTTP 路由、JSON 编解码、静态文件服务
"""

__all__ = ["db", "service", "handler"]
