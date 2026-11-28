"""事项管理应用后端包（仅使用 Python 标准库）。

模块划分：
- ``validation``：请求体 / 查询参数校验与统一错误定义（design-spec §2.1、§3.2、§3.3、§3.5）
- ``db``：SQLite 存储层（design-spec §4）
- ``api``：HTTP 路由、响应封装与静态资源服务（design-spec §3、§3.7）
"""

__all__ = ["api", "db", "validation"]
__version__ = "1.2.9"
