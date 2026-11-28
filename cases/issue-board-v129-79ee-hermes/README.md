# 事项管理应用（issue-board-v129-79ee-hermes）

可本地运行的多文件事项管理应用：

- **后端**：Python 标准库 `http.server`（ThreadingHTTPServer）+ `sqlite3`，零外部依赖
- **前端**：HTML / CSS / 原生 JS（`fetch`），无任何外部库或 CDN 引用
- **功能**：新增、编辑、删除、三种状态（待办/进行中/已完成）、优先级（低/中/高）、关键词搜索、状态筛选、分页、重启持久化（文件型 SQLite）

## 目录结构

```
cases/issue-board-v129-79ee-hermes/
├── server.py          # HTTP 服务：API + 静态托管 + SQLite 持久化
├── static/
│   ├── index.html     # 单页前端
│   ├── style.css      # 响应式样式（桌面 / 375px 无横向溢出）
│   └── app.js         # 原生 JS，用户文本一律 textContent 渲染（防 XSS）
├── tests/
│   └── test_api.py    # 开发自测（API / 错误处理 / 持久化 / 静态资源）
├── data/              # 运行时生成 board.db（已 .gitignore）
└── README.md
```

## 启动

```bash
cd cases/issue-board-v129-79ee-hermes
python3 server.py                     # 默认 http://127.0.0.1:8000/，db 为 ./data/board.db
python3 server.py --port 8080         # 指定端口
python3 server.py --db /tmp/board.db  # 指定数据库文件（不同端口+不同 db 可并行互不干扰）
```

浏览器打开 `http://127.0.0.1:8000/` 即可使用。`Ctrl+C` 停止服务；数据保存在 SQLite 文件中，重启后自动恢复。

## API 摘要

统一 JSON（UTF-8）；错误统一为 `{"error": {"code": "...", "message": "..."}}`。

- `GET /api/items?page=1&page_size=10&keyword=&status=` — 列表。参数均可选；`keyword` 对 title/description 不区分大小写子串匹配；`status` ∈ `todo|doing|done`；排序 `created_at DESC, id DESC`；返回 `{items, page, page_size, total, total_pages}`；越界页返回 200 + 空 `items`。
- `GET /api/items/{id}` — 单条查询；不存在返回 404 `NOT_FOUND`。
- `POST /api/items` — 新增，Body `{"title", "description"?, "status"?, "priority"?}`；成功 201 返回完整 item。
- `PUT /api/items/{id}` — 整体更新；成功 200 返回更新后 item，`updated_at` 刷新。
- `DELETE /api/items/{id}` — 删除；成功 200 返回 `{"deleted": true, "id": <id>}`。

校验规则：

- `title` 必填，两端空白 strip 后非空，且 ≤ 80 字符（按 Unicode 字符计）；strip 后的值入库。
- `description` 可选，strip 后 ≤ 500 字符。
- `status` 默认 `todo`，`priority` 默认 `medium`，显式给出必须为合法枚举。

错误码：

| HTTP | code | 触发条件 |
|---|---|---|
| 400 | `TITLE_REQUIRED` | title 缺失 / strip 后为空或纯空白（含全角空格、换行） |
| 400 | `TITLE_TOO_LONG` | strip 后 title 超过 80 字符 |
| 400 | `INVALID_STATUS` | status 不是 todo/doing/done |
| 400 | `INVALID_PRIORITY` | priority 不是 low/medium/high |
| 400 | `INVALID_BODY` | 请求体不是合法 JSON 对象、字段类型错误、body 超过 64KB |
| 400 | `DESCRIPTION_TOO_LONG` | description 超过 500 字符 |
| 400 | `INVALID_PAGE` | page/page_size 非正整数，或 page_size > 100 |
| 400 | `INVALID_ID` | 路径 id 为 0、负数或非数字 |
| 404 | `NOT_FOUND` | 记录或 API 路径不存在 |
| 405 | `METHOD_NOT_ALLOWED` | 路径存在但方法不支持 |
| 500 | `INTERNAL_ERROR` | 服务器未预期异常（兜底） |

## 数据存储

SQLite 文件（默认 `data/board.db`，可用 `--db` 覆盖）。启动时幂等建表（`CREATE TABLE IF NOT EXISTS` + CHECK 约束 + 索引），已有数据不重建、不清空；开启 WAL 与 busy_timeout，多线程下不出现 `database is locked` 崩溃。`AUTOINCREMENT` 保证删除后 id 不复用。时间戳为 UTC ISO-8601。

## 前端说明

- 空态：无数据或筛选无结果时显示「暂无事项」提示卡片。
- 操作反馈：新增/编辑/删除/状态切换均有 toast 提示，成功绿色、失败红色；请求期间禁用提交按钮防重复提交。
- XSS 防护：用户输入（如 `<script>alert(1)</script>`）全部经 `textContent` 以纯文本渲染，不使用 `innerHTML`。
- 响应式：桌面（≥1280px）双栏布局，≤720px（覆盖 375px）单栏卡片布局，均无页面横向溢出。
- 列表内提供「切换状态」快捷键（待办 → 进行中 → 已完成 循环）；删除有 `confirm()` 二次确认。

## 测试说明

开发自测（仅标准库 `unittest`，每个测试类使用独立端口与独立 db 文件）：

```bash
cd cases/issue-board-v129-79ee-hermes
python3 tests/test_api.py
# 或
python3 -m unittest discover -s tests -v
```

覆盖验收基线：

- **A1–A7**：新增 201、列表结构与排序、分页（23 条 / page_size=10 → 3 页 / 越界宽容）、关键词搜索（title+description、大小写不敏感）、状态筛选与 AND 组合、编辑回读、删除后 404。
- **B1–B8**：title 必填（含全角空白）、80/81 字符边界、strip 存储、非法枚举、非法 JSON 不崩溃、404 结构、非法 id、统一错误结构与 405/分页参数错误。
- **C1–C3**：杀进程重启后数据一致（id/时间戳不变、编辑保持、删除不复活）、可连续多次重启、db 为文件型非内存。
- **静态/安全**：`/` 与静态资源托管、app.js 无 `innerHTML`/`document.write`、无外部 CDN、路径穿越拦截。

浏览器端场景测试（空态、增删改、分页搜索筛选、XSS 纯文本显示、375px 无横向溢出等 ≥5 个场景）由测试设计/独立测试节点使用 browser-qa 执行。
