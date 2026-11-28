# 事项管理应用（Issue Board）

多文件、可本地运行的事项管理应用：Python 标准库 HTTP 服务 + SQLite 持久化，前端为原生 HTML/CSS/JS，**零外部运行依赖**。

## 1. 项目简介

一个单机事项管理板，支持对事项进行全生命周期管理。功能清单：

- **新增**事项（标题必填、描述可选）
- **编辑**事项（部分更新）
- **删除**事项（带二次确认）
- **三种状态**：待办（todo）/ 进行中（doing）/ 已完成（done），列表项内可快速切换
- **优先级**：低（low）/ 中（medium）/ 高（high）
- **关键词搜索**：大小写不敏感，命中标题或描述
- **状态筛选**：全部 / 待办 / 进行中 / 已完成，可与关键词组合
- **分页**：每页 10 条，上一页/下一页 + 页码指示
- **重启持久化**：数据存于单文件 SQLite，服务重启后数据完整保留

用户输入文本（标题/描述）在页面上**一律按纯文本渲染**，不会解释 HTML/脚本。

## 2. 环境要求

- Python **≥ 3.9**（仅使用标准库：`http.server`、`sqlite3`、`json`、`argparse` 等；**无需安装任何第三方依赖**，不需要 pip install，运行全程无外网请求）
- 现代浏览器（Chrome / Firefox / Safari 任一）
- 前端零外部依赖：无框架、无 CDN、无外部字体/图标

## 3. 目录结构

```
cases/issue-board-v129-79ee-qwenpaw/
├── README.md            # 本文档：启动与测试说明
├── server.py            # 服务入口：python3 server.py [--host --port --db]
├── app/                 # 后端模块
│   ├── __init__.py
│   ├── api.py           # HTTP 路由与静态资源服务
│   ├── db.py            # SQLite 存储层（建表、CRUD、搜索/排序/分页）
│   ├── validation.py    # 请求校验与统一错误模型
│   └── static/          # 前端静态资源
│       ├── index.html   # 页面结构
│       ├── styles.css   # 样式（响应式，375px/桌面无横向溢出）
│       └── app.js       # 前端逻辑（原生 JS，纯文本渲染用户数据）
├── tests/               # 开发自测脚本（标准库 unittest）
│   └── test_api.py
├── data/                # 运行时生成 issues.db（已被 .gitignore 忽略）
└── .gitignore
```

## 4. 启动说明

在本目录（case 根）执行：

```bash
python3 server.py
```

可用参数（均可选）：

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--host` | `0.0.0.0` | 监听地址；仅本机访问可用 `127.0.0.1`，需同网络其他主机访问用 `0.0.0.0` |
| `--port` | `8000` | 监听端口 |
| `--db` | `data/issues.db`（相对 case 根） | SQLite 数据库文件路径 |

示例（指定端口与独立数据库）：

```bash
python3 server.py --host 0.0.0.0 --port 8080 --db /tmp/demo-issues.db
```

确认启动成功：启动后 stdout 会打印实际监听地址（形如 `[issue-board] serving : http://0.0.0.0:8000`），然后执行：

```bash
curl http://127.0.0.1:8000/api/health
```

预期输出：

```json
{"status": "ok"}
```

浏览器访问 `http://127.0.0.1:8000/` 即可打开页面。

**停止服务**：在前台运行的终端按 `Ctrl+C`（SIGINT）即可安全停止，已提交数据不会丢失。

## 5. 数据持久化与重置

- 数据库文件位置：默认 `data/issues.db`（可用 `--db` 指定）；目录不存在时自动创建，首次启动自动建表。
- **重启保留**：每次写操作成功后立即 commit；服务停止（Ctrl+C 或被 kill）后再次以同一 `--db` 启动，数据完整保留（id、时间戳均不变）。
- **安全重置数据**：先停止服务（Ctrl+C），再删除数据库文件：

```bash
rm -f data/issues.db
```

  下次启动会自动创建全新空库。

## 6. 接口说明

所有接口返回 UTF-8 JSON；错误响应统一为 `{"error": {"code", "message", "field?"}}` 结构。以下 curl 示例均基于默认端口 8000，可直接复制执行。

- `GET /api/health` — 存活探针。

```bash
curl http://127.0.0.1:8000/api/health
```

- `POST /api/issues` — 新增事项；title 必填（去空白后 1–80 字），description/status/priority 可选（默认 `""`/`todo`/`medium`）。成功返回 201。

```bash
curl -X POST http://127.0.0.1:8000/api/issues \
  -H 'Content-Type: application/json' \
  -d '{"title": "买牛奶", "description": "全脂，两盒", "status": "todo", "priority": "high"}'
```

- `GET /api/issues` — 列表；支持 `keyword`（大小写不敏感子串）、`status`（todo/doing/done）、`page`（≥1）、`page_size`（1–100）、`sort`（id/created_at/updated_at/priority/status，默认 updated_at）、`order`（asc/desc，默认 desc）。

```bash
curl 'http://127.0.0.1:8000/api/issues?keyword=牛奶&status=todo&page=1&page_size=10'
```

- `GET /api/issues/{id}` — 单条详情；id 非正整数返回 400，不存在返回 404。

```bash
curl http://127.0.0.1:8000/api/issues/1
```

- `PATCH /api/issues/{id}` — 编辑（部分更新）；只更新 body 中出现的字段，成功后刷新 `updated_at`；body 为 `{}` 时数据不变。

```bash
curl -X PATCH http://127.0.0.1:8000/api/issues/1 \
  -H 'Content-Type: application/json' \
  -d '{"status": "doing", "priority": "medium"}'
```

- `DELETE /api/issues/{id}` — 删除；成功返回 `{"ok": true, "id": N}`；id 不复用。

```bash
curl -X DELETE http://127.0.0.1:8000/api/issues/1
```

错误示例（标题为空）：

```bash
curl -X POST http://127.0.0.1:8000/api/issues \
  -H 'Content-Type: application/json' \
  -d '{"title": "   "}'
# → 400 {"error": {"code": "INVALID_FIELD", "message": "标题去除首尾空白后不能为空", "field": "title"}}
```

## 7. 前端使用说明

浏览器打开 `http://127.0.0.1:8000/`（若用其他主机访问，替换为实际监听地址）：

- **新增**：在"新增事项"表单填写标题（必填）、描述、状态、优先级，点击"新增事项"；成功后表单清空、列表刷新并回到第 1 页，反馈区显示成功文案。
- **编辑**：点击条目上的"编辑"，出现内联编辑表单（预填当前值），修改后点"保存"，或"取消"放弃。
- **删除**：点击"删除"，在 confirm 弹窗中确认；删除成功后列表刷新，若当前页被删空会自动回退一页。
- **状态快速切换**：条目右侧的状态下拉框，选择后立即生效并更新徽章。
- **搜索**：在搜索框输入关键词，按回车或点击"搜索"；清空关键词再搜索即恢复全量。
- **筛选**：右侧"状态筛选"下拉，选择后立即生效；可与关键词组合（交集）。
- **分页**：底部"上一页/下一页"按钮与页码指示（如 `1 / 3`）；边界处按钮自动禁用。
- **反馈区**：每次操作后显示成功（绿色）或失败（红色，含服务端错误信息）文案。

## 8. 测试说明

在本目录（case 根）运行仓库内自测脚本：

```bash
python3 tests/test_api.py
```

测试数据隔离：脚本默认在系统临时目录创建**独立测试数据库**，不污染开发库；也可显式指定：

```bash
python3 tests/test_api.py --db /tmp/issue-board-test.db
# 或
ISSUE_BOARD_TEST_DB=/tmp/issue-board-test.db python3 -m unittest discover -s tests -v
```

自测覆盖：健康检查与静态资源、创建契约、标题/描述/枚举边界、统一错误体与校验顺序、编辑语义（`{}` 不变、`updated_at` 刷新）、删除语义（404、id 不复用）、分页（并集无重复、越界空页、非法参数）、搜索（大小写不敏感、`%`/`_` 字面匹配、组合筛选）、排序（默认 `updated_at desc, id asc`、priority rank、确定性）、XSS 载荷原样存取，以及**真实子进程 SIGINT 停止后同库重启的持久化验证**。

关键验收点的手工验证方法：

- **纯文本渲染**：在页面新增标题为 `<script>alert(1)</script>` 的事项 → 列表按字面显示该文本，不弹窗；用浏览器 DevTools 检查该节点无 `<script>` 子元素。
- **375px 无横向溢出**：DevTools 设备模拟设为 375×667（或拖窄窗口），执行 `document.documentElement.scrollWidth <= window.innerWidth` 应为 `true`；新增 80 字无空格长标题确认换行不撑宽。
- **重启持久化**：新增几条数据 → Ctrl+C 停止 → 重新 `python3 server.py`（同一 `--db`）→ 数据与时间戳不变。

## 9. 故障排查

- **端口被占用**（`OSError: [Errno 98] Address already in use`）：换端口启动，如 `python3 server.py --port 8080`；或找到占用进程：`lsof -i :8000`（macOS/Linux）。
- **db 文件权限问题**（`sqlite3.OperationalError: unable to open database file`）：确认 `--db` 指向的目录存在且当前用户可写；默认路径为 case 根下 `data/`，会自动创建。
- **旧数据干扰**：想从空库开始时，先停止服务，再删除 `data/issues.db`（见第 5 节）；或直接用 `--db` 指向一个新文件。
- **页面打不开**：先用 `curl http://127.0.0.1:8000/api/health` 确认服务在运行；跨主机访问时确认启动用了 `--host 0.0.0.0` 且防火墙放行该端口。
- **测试失败提示数据库相关错误**：确认测试用了独立 `--db`/临时库，而不是正在被开发服务占用的库文件。
