# 事项管理应用（Issue Board）

一个可本地运行的多文件事项管理应用：后端使用 **Python 标准库 HTTP 服务 + SQLite**，
前端使用 **HTML + CSS + 原生 JS**，**零外部运行依赖**（无 pip 包、无 npm 包、无 CDN 资源）。

- 关联 Issue：标题「**1.2.9 复杂验收 codex：事项管理应用**」，仓库 `shiyiyue1102/agentteams-codex-squad-e2e`
  - Issue 编号：由 Leader 创建该 Issue 后在**草稿 PR 描述**中回填。开发节点提交本代码时，
    该 Issue 在仓库中尚未创建（同批次 deepseek `#112`、claudecode `#113`、hermes `#114`、qwenpaw `#121` 为其它运行时的独立 Issue），
    因此本文件不写死编号，避免出现错误引用。
- 代码位置：仅 `cases/issue-board-v129-79ee-codex/`，未修改仓库根目录任何既有文件。

功能一览：新增、编辑、删除、三种状态（待办 / 进行中 / 已完成）、三级优先级（低 / 中 / 高）、
标题关键词搜索、状态筛选、分页、重启持久化、空态提示、操作成功/失败反馈、用户文本纯文本渲染（防 XSS）、
桌面与 375px 移动视口均无横向溢出。

## 目录结构

```text
cases/issue-board-v129-79ee-codex/
├── README.md                  # 本文件：启动说明 + 测试说明
├── .gitignore                 # 忽略 data/、*.sqlite3*、__pycache__/、*.py[cod]
├── server.py                  # 入口：argparse(--host/--port/--db) + ThreadingHTTPServer
├── issueboard/
│   ├── __init__.py            # 版本等元信息
│   ├── db.py                  # 建表 DDL、连接工厂、PRAGMA busy_timeout、默认库路径
│   ├── repository.py          # 纯 SQL 访问层（全部占位符参数绑定）
│   ├── service.py             # 契约常量、请求校验、分页计算、业务编排
│   ├── api.py                 # HTTP handler、路由匹配、统一错误体、静态文件服务
│   └── static/
│       ├── index.html         # 单页结构
│       ├── styles.css         # 布局 + 响应式（375px 堆叠）
│       └── app.js             # fetch 调用 + DOM 渲染（一律 textContent）
└── tests/
    ├── __init__.py
    └── test_api.py            # 开发自测：标准库 unittest，真实 HTTP 请求
```

## 1. 环境要求

| 项 | 要求 | 实际自测环境 |
| --- | --- | --- |
| Python | ≥ 3.9（仅标准库：`http.server`、`socketserver`、`sqlite3`、`json`、`argparse`、`urllib.parse`、`pathlib`、`datetime`、`re`、`socket`、`contextlib`；测试另用 `unittest`、`tempfile`、`shutil`、`threading`、`http.client`、`unittest.mock`） | Python 3.11.2 |
| SQLite | 随 Python 内置 | 3.40.1 |
| 前端 | 现代浏览器（支持 `fetch`、`URLSearchParams`、`Element.replaceChildren`） | Headless Chrome 159.0.0.0（Linux x86_64） |
| 依赖安装 | **无需** `pip install`、**无需** Node.js、**无需**前端构建 | — |

## 2. 启动

```bash
cd cases/issue-board-v129-79ee-codex
python3 server.py --host 0.0.0.0 --port 8000
# 浏览器打开 http://127.0.0.1:8000/
```

真实启动输出（本次开发自测实际粘贴）：

```text
[issue-board] listening on http://0.0.0.0:8000/
[issue-board] local url  http://127.0.0.1:8000/
[issue-board] lan url    http://192.168.107.26:8000/
[issue-board] database: /root/agentteams-fs/agents/qa-codex-developer/shared/tasks/exec-e1decda62704c7ce241ad4eeb64835ca/workspace/cases/issue-board-v129-79ee-codex/data/items.sqlite3
```

停止方式：前台按 `Ctrl+C`（SIGINT），输出 `[issue-board] 收到 Ctrl+C，已停止服务。` 并以返回码 `0` 退出，不打印堆栈。

命令行参数：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--host` | `127.0.0.1` | 监听地址；需要给**远端浏览器**访问时传 `0.0.0.0` |
| `--port` | `8000` | 监听端口（1~65535）；被占用时打印中文错误并以返回码 `1` 退出，不打印堆栈 |
| `--db` | `<case 目录>/data/items.sqlite3` | SQLite 文件路径，父目录自动创建；`:memory:` 会被拒绝（见下） |
| `--version` | — | 打印版本号 |

## 3. 远端浏览器验证提示（重要）

- 远端浏览器（例如 browser-qa / Playwright 服务）**无法访问本机 Worker 的 `127.0.0.1` / `localhost`**：
  两者的 `localhost` 相互独立。
- 必须以 `--host 0.0.0.0` 启动，并使用启动输出中的 **`lan url`**（或同网络可达的 `IP:端口`）作为预览地址。
  本次开发自测实际使用的预览地址为 `http://192.168.107.26:8129/`（由 `lan url` 得到）。
- 预览服务需**保持前台运行**（保留其会话句柄）；探测前确认进程仍存活，验证结束后关闭自己启动的预览进程。
- 浏览器会自动请求 `/favicon.ico`，本应用未提供图标，因此控制台会出现一次 `404`，属预期行为，不影响任何功能。

## 4. 指定数据库 / 临时数据库

```bash
# 显式指定库文件（父目录自动创建）
python3 server.py --port 8000 --db ./data/items.sqlite3

# 使用一次性临时库（推荐用于测试，避免污染默认库）
TMPDB="$(mktemp -d)/items.sqlite3"
python3 server.py --host 0.0.0.0 --port 8123 --db "$TMPDB"
```

行为说明：

- **父目录自动创建**：`--db` 指向的目录不存在时会递归创建。
- **库不存在时自动建表**：首次启动执行 `CREATE TABLE IF NOT EXISTS items (...)` 与 `CREATE INDEX IF NOT EXISTS idx_items_status`。
- **已有数据不会被清空**：重复启动、重复初始化都只建表，不删数据。
- **默认库路径与 CWD 无关**：按 `server.py` 所在目录解析为 `<case 目录>/data/items.sqlite3`，因此从任意目录启动都能命中同一个库，重启持久化可复现。
- **`--db :memory:` 被拒绝**（返回码 `2`），原因：服务为**每个请求单独建立数据库连接**，内存库无法在请求之间共享数据。实际输出：

  ```text
  [issue-board] 启动失败：不支持 --db :memory:。服务为每个请求单独建立数据库连接，内存库无法在请求之间共享数据，请改用可写的文件路径，例如 --db ./data/items.sqlite3。
  ```

- **数据库文件不入库**：`.gitignore` 覆盖 `data/`、`*.sqlite3`、`*.sqlite3-journal`、`*.sqlite3-wal`、`*.sqlite3-shm`、`__pycache__/`、`*.py[cod]`。

## 5. 持久化验证步骤（5 步）

```bash
cd cases/issue-board-v129-79ee-codex
TMPDB="$(mktemp -d)/items.sqlite3"

# ① 启动
python3 server.py --port 8123 --db "$TMPDB"

# ② 另开终端新增 2 条数据
curl -sS -X POST http://127.0.0.1:8123/api/items -H 'Content-Type: application/json' -d '{"title":"持久化 A","status":"in_progress","priority":"high"}'
curl -sS -X POST http://127.0.0.1:8123/api/items -H 'Content-Type: application/json' -d '{"title":"持久化 B"}'
curl -sS 'http://127.0.0.1:8123/api/items'   # 记录 total 与每条 created_at

# ③ Ctrl+C 停止服务（前台窗口）

# ④ 用同一个 --db 路径重启
python3 server.py --port 8123 --db "$TMPDB"

# ⑤ 核对数据完全一致
curl -sS 'http://127.0.0.1:8123/api/items'   # total、id、title、status、priority、created_at 均与 ② 相同
```

写操作在返回 HTTP 响应**之前**已 `commit()`（默认 `journal_mode=DELETE` + `synchronous=FULL`），
因此 2xx 响应后立即重启进程数据仍然存在。本次开发自测已用真实 `server.py` 进程完成三轮
「启动 → 写入 → SIGINT 停止 → 同库重启 → 比对」，结果全部一致。

## 6. 开发自测

```bash
cd cases/issue-board-v129-79ee-codex
python3 -m unittest discover -s tests -t . -v
```

自测结果（本次实际执行）：

```text
Ran 83 tests in 8.052s

OK
```

- **用例数量**：83 个 `unittest` 用例（16 个测试类），全部通过。
- **覆盖范围**：

  | 测试类 | 用例数 | 覆盖内容 |
  | --- | --- | --- |
  | `MetaContractTest` | 4 | `/api/meta` 契约常量、忽略查询参数、405+`Allow: GET`、尾斜杠 404 |
  | `CreateItemTest` | 4 | 201+`Location`+strip、缺省枚举回落、内部空白与特殊字符保留、校验失败不写库不消耗 id |
  | `TitleLengthTest` | 4 | ASCII 80/81、中文 80/81、emoji 按码点计数（80 通过 / 81 拒绝）、strip 后再计长 |
  | `TitleValidationTest` | 4 | 缺 `title`、空/空白/全角空白/不换行空格、非字符串类型、Unicode 空白 strip |
  | `EnumValidationTest` | 5 | 非法 `status`/`priority`（含大小写、`null`、空串、数字）、全部合法枚举、双字段错误 `VALIDATION_FAILED` |
  | `BodyStructureTest` | 5 | 破损 JSON、非对象体、未知字段（单个/多个）、`PATCH {}` |
  | `ReadAndUpdateTest` | 5 | 单条与列表一致、`PUT` 全量更新、`updated_at` 刷新且 `created_at` 不变、缺省枚举重置、先校验后落库 |
  | `PatchTest` | 5 | 仅改状态、三种状态两两切换、改标题+优先级、`null`/空串/非法值拒绝、仅未知字段 |
  | `DeleteAndNotFoundTest` | 3 | 删除返回体+重复删除 404、四种方法对不存在 id 均 404 且不新建、删除后 id 不复用 |
  | `InvalidIdAndParamsTest` | 8 | 非法 id 形态、404 路径形态、`page`/`page_size`/`status`/`q` 非法值与边界、重复参数取第一个 |
  | `SearchTest` | 4 | ASCII 大小写不敏感、中文子串、`%`/`_`/`\` 字面量匹配、空白 `q` 不过滤、无结果返回空数组 |
  | `FilterAndPaginationFieldsTest` | 4 | 状态筛选、`q`+`status` AND 组合、派生字段、空结果派生字段、越界页 200+空数组 |
  | `PaginationTraversalTest` | 3 | `page_size=1` 全量遍历无重复无遗漏、默认 `id DESC`、跨页偏移一致性 |
  | `PersistenceTest` | 6 | 同库重启数据一致、库文件与表结构、空库、`:memory:` 拒绝、父目录自动创建、重复初始化不清空 |
  | `ProtocolAndSafetyTest` | 15 | 415（缺/错 Content-Type）、`charset` 参数可接受、413、405+`Allow`、错误体三键、静态资源类型、viewport 与零外链、路径穿越、非 API 404、500 不泄露细节、500 后服务健康、并发写 12 线程 |
  | `ServiceUnitTest` | 4 | 时间格式、LIKE 转义、错误信封结构、默认库路径 |

- **隔离方式**：每个用例在 `tempfile.mkdtemp(prefix="issue-board-selftest-")` 目录内新建数据库；
  服务绑定 `127.0.0.1:0` 由操作系统分配空闲端口（避免与并行批次冲突）；
  `tearDown` 中 `shutdown()` + `server_close()` + `join()` 停止服务，并只用 `shutil.rmtree()` 删除**自己创建的精确临时目录**，
  不使用通配符清理、不触碰上游文件。

补充自测（不属于交付物，位于开发任务工作区 `.scratch/`）：

| 自测 | 方式 | 结果 |
| --- | --- | --- |
| 运行中服务端到端 API 冒烟 | 全新库启动真实服务，54 项 HTTP 检查（CRUD、校验、错误码、415/413/405、静态资源、路径穿越、搜索/筛选/分页） | 54 / 54 通过 |
| 真实进程重启持久化 | `subprocess` 启动 `server.py`，写入 → SIGINT → 同库重启 → 比对；并验证端口占用、`:memory:` 拒绝、启动四行输出 | 20 / 20 通过 |
| 浏览器冒烟（Headless Chrome 159.0.0.0） | 通过 `lan url` 访问预览：空态、新增、编辑回填与保存、状态快速切换、删除二次确认（取消/确认）、失败反馈、搜索、筛选、组合筛选、翻页、375px 与 1280px 视口 | 全部符合预期，详见下方「浏览器自测记录」 |

浏览器自测记录（实测数值）：

- 空库空态文案「暂无事项，先在上方「新增事项」里添加一条吧。」；分页显示「共 0 条」，上一页/下一页均禁用。
- XSS 输入 `<img src=x onerror=alert(1)>`：列表显示为字面文字，列表容器内 `img` 元素 0 个、`script` 元素 0 个，全页 `script` 仅 1 个（`app.js`），无弹窗。
- 提交全角空白标题：展示服务端 `error.message`「保存失败：标题去除两端空白后不能为空」，且输入框内容**未被清空**。
- 搜索无结果空态文案「没有匹配的事项，试试更换关键词或状态筛选条件。」，与空库文案区分。
- 375px 视口：`document.documentElement.scrollWidth = document.body.scrollWidth = window.innerWidth = 375`，
  逐元素检查越界数量 **0**，六个关键控件均可见可点击；80 码点连续无空格长标题换行为 5 行显示（元素 `scrollWidth = clientWidth = 217`），不溢出。
- 1280px 视口：`scrollWidth = innerWidth = 1280`，无横向滚动条。

## 7. 接口速览

| 方法 | 路径 | 用途 | 成功码 |
| --- | --- | --- | --- |
| `GET` | `/api/meta` | 枚举、默认值与上限（前端动态渲染下拉与徽章） | 200 |
| `GET` | `/api/items` | 列表 + 关键词搜索 + 状态筛选 + 分页 | 200 |
| `POST` | `/api/items` | 新增事项 | 201（含 `Location: /api/items/{id}`） |
| `GET` | `/api/items/{id}` | 单条读取 | 200 |
| `PUT` | `/api/items/{id}` | 全量更新（编辑表单提交） | 200 |
| `PATCH` | `/api/items/{id}` | 局部更新（状态/优先级快速变更） | 200 |
| `DELETE` | `/api/items/{id}` | 删除 | 200（`{"deleted":true,"id":n}`） |
| `GET` | `/`、`/index.html`、`/styles.css`、`/app.js` | 静态页面与资源 | 200 |

枚举与默认值（由 `GET /api/meta` 返回，前端不硬编码）：

| 项 | 取值 |
| --- | --- |
| `status` | `todo`（待办，默认）、`in_progress`（进行中）、`done`（已完成）；大小写敏感 |
| `priority` | `low`（低）、`medium`（中，默认）、`high`（高）；大小写敏感 |
| 标题 | 去两端空白后必填，最长 **80** 个 Unicode 码点 |
| 分页 | `page` 默认 1；`page_size` 默认 10，范围 1~100；排序固定 `id DESC` |
| 搜索 | `q` 去空白后最长 200 字；标题子串匹配，ASCII 大小写不敏感，`%`/`_`/`\` 按字面量匹配 |
| 时间 | UTC 秒精度 `YYYY-MM-DDTHH:MM:SSZ` |

`curl` 示例（把 `8000` 换成你的端口）：

```bash
# 新增（标题两端空白会被去除）
curl -sS -X POST http://127.0.0.1:8000/api/items \
  -H 'Content-Type: application/json' \
  -d '{"title":"  买牛奶  ","status":"todo","priority":"medium"}'

# 列表：关键词搜索 + 状态筛选 + 分页
curl -sS 'http://127.0.0.1:8000/api/items?q=%E7%89%9B%E5%A5%B6&status=todo&page=1&page_size=10'

# 单条
curl -sS http://127.0.0.1:8000/api/items/1

# PUT 全量更新（编辑表单三字段齐发）
curl -sS -X PUT http://127.0.0.1:8000/api/items/1 \
  -H 'Content-Type: application/json' \
  -d '{"title":"买牛奶和面包","status":"in_progress","priority":"high"}'

# PATCH 状态快速变更
curl -sS -X PATCH http://127.0.0.1:8000/api/items/1 \
  -H 'Content-Type: application/json' -d '{"status":"done"}'

# 删除
curl -sS -X DELETE http://127.0.0.1:8000/api/items/1

# 错误示例：标题为空
curl -sS -i -X POST http://127.0.0.1:8000/api/items \
  -H 'Content-Type: application/json' -d '{"title":"   "}'
# HTTP/1.1 400 Bad Request
# {"error": {"code": "TITLE_REQUIRED", "message": "标题去除两端空白后不能为空", "details": {"title": "TITLE_REQUIRED"}}}
```

## 8. 错误响应格式

所有 `/api/*` 错误（成功响应中不出现 `error`）统一为：

```json
{
  "error": {
    "code": "TITLE_REQUIRED",
    "message": "标题去除两端空白后不能为空",
    "details": { "title": "TITLE_REQUIRED" }
  }
}
```

- `error.code`：稳定机器码（大写蛇形）；`error.message`：可直接展示的中文说明；
  `error.details`：字段级错误映射 `{字段名: 错误码}`，无附加信息时为 `{}`（不会是 `null`）。
- 单个字段错误时 `code` 即该字段错误码；**≥ 2 个字段错误**时 `code` 为 `VALIDATION_FAILED`，`details` 列出全部字段错误。
- 校验顺序：JSON 解析 → 是否对象 → 未知字段 → 必需字段 → 逐字段校验（`title` → `status` → `priority`）。
  校验失败不写库、不消耗自增 id。
- 查询参数校验顺序：`status` → `q` → `page` → `page_size`（每次只返回第一个命中的错误码）。
- 写请求先校验 `Content-Type`（415），再校验请求体大小（413）。

错误码表：

| HTTP | `code` | 触发条件 |
| --- | --- | --- |
| 400 | `MALFORMED_JSON` | 请求体不是合法 JSON（含空体） |
| 400 | `NOT_AN_OBJECT` | 合法 JSON 但不是对象（数组/字符串/数字/布尔/null） |
| 400 | `UNKNOWN_FIELD` | 含契约外字段（`details` 逐字段给出该码） |
| 400 | `FIELD_REQUIRED` | 缺少必需字段（`POST`/`PUT` 的 `title`） |
| 400 | `NO_FIELDS` | `PATCH` 未提供任何可更新字段 |
| 400 | `INVALID_TYPE` | `title` 类型错误（含显式 `null`） |
| 400 | `TITLE_REQUIRED` | `title` strip 后为空 |
| 400 | `TITLE_TOO_LONG` | `title` strip 后 > 80 个码点（`message` 含「最长 80 字」） |
| 400 | `INVALID_STATUS` / `INVALID_PRIORITY` | 请求体枚举非法（大小写敏感） |
| 400 | `INVALID_ID` | 路径 id 不匹配 `^[1-9][0-9]*$`（如 `abc`、`0`、`-1`、`007`、`1.0`） |
| 400 | `INVALID_STATUS_FILTER` | 查询参数 `status` 非法（含空串） |
| 400 | `INVALID_QUERY` | 查询参数 `q` strip 后 > 200 字 |
| 400 | `INVALID_PAGE` / `INVALID_PAGE_SIZE` | 分页参数非法（`page_size` 超出 1~100） |
| 400 | `VALIDATION_FAILED` | 同时存在 ≥ 2 个字段错误 |
| 404 | `NOT_FOUND` | 记录不存在（`message` 形如「事项 12 不存在」），或未知 `/api/*` 路径（「接口不存在」），或尾斜杠路径 |
| 405 | `METHOD_NOT_ALLOWED` | 路径命中但方法不支持，响应带 `Allow` 头 |
| 413 | `PAYLOAD_TOO_LARGE` | 请求体 > 65536 字节 |
| 415 | `UNSUPPORTED_MEDIA_TYPE` | 写请求 `Content-Type` 不是 `application/json` |
| 500 | `INTERNAL_ERROR` | 未捕获异常；`message` 固定「服务器内部错误」，`details` 为 `{}`，不泄露异常文本、堆栈或绕对路径 |

`Allow` 头取值：`/api/items` → `GET, POST`；`/api/items/{id}` → `GET, PUT, PATCH, DELETE`；`/api/meta` → `GET`。

非 API 路径：未知路径返回 `text/plain; charset=utf-8` 的 `404 Not Found`；
静态资源采用**白名单**（仅 `/`、`/index.html`、`/styles.css`、`/app.js`），
因此 `/../server.py`、`/..%2fserver.py`、`/static/../../server.py`、`/issueboard/db.py` 等穿越尝试一律 404，响应中不含任何源码片段。
静态路径上的非 `GET`/`HEAD` 方法同样返回该纯文本 404（静态资源仅提供读取）。

## 9. 前端交互说明

- **搜索触发方式**：输入**去抖 300ms 自动搜索**，同时支持在搜索框内**回车立即搜索**；两种触发都会重置到第 1 页。
- **状态筛选**：切换后立即查询并重置到第 1 页；选项为「全部」+ `GET /api/meta` 返回的三种状态中文标签。
- **分页**：上一页/下一页按响应中的 `has_prev`/`has_next` 启用或禁用，并显示「第 X / Y 页 · 共 N 条」。
- **新增**：成功后清空标题输入、显示成功反馈、回到第 1 页并刷新列表（新记录按 `id DESC` 排在最前）。
- **编辑**：点击「编辑」用 `input.value` / `select.value` **纯文本回填**，标题变为「编辑事项 #id」，提交按钮变为「保存修改」，
  并提供「取消编辑」回到新增模式；提交 `PUT` 时三字段齐发。
- **状态快速切换**：每行的状态下拉直接发 `PATCH {"status": ...}`，成功后徽章更新并给出反馈；失败时下拉回滚为原值。
- **删除**：自定义弹层二次确认（「取消」/「确认删除」，支持 `Esc` 与点击遮罩取消）；
  删除成功后若当前页已空且不是第 1 页，自动回退到上一页。
- **反馈区**：`role="status"` + `aria-live="polite"`，分别以 `feedback-loading` / `feedback-success` / `feedback-error` 三种样式呈现；
  提示会**保持可见直到下一次操作替换它，或由用户点击右上角 × 关闭**，便于人工与自动化测试稳定观察结果。
  请求期间提交按钮禁用，避免重复提交；失败时展示服务端 `error.message` 且**不清空**用户已输入的标题。
- **空态**：空库显示「暂无事项，先在上方「新增事项」里添加一条吧。」；
  搜索/筛选无结果显示「没有匹配的事项，试试更换关键词或状态筛选条件。」；加载失败显示「列表加载失败：…」，不出现 `undefined`/`NaN`。
- **纯文本渲染**：所有用户可控文本只通过 `textContent` / `createTextNode()` / `input.value` 渲染，
  代码中不使用 `innerHTML`、`outerHTML`、`insertAdjacentHTML`、`document.write`、`eval`、`new Function`；
  服务端不做 HTML 转义，避免双重转义。

## 10. 已知限制

1. `lower()` 只折叠 ASCII 大小写：`Milk` 与 `milk` 等价，中文为**精确子串**匹配（不做拼音、分词或模糊匹配）。
2. 标题长度按 **Unicode 码点**计数（服务端为唯一权威）。浏览器 `maxlength` 属性按 UTF-16 码元限制，
   因此在输入框中直接键入增补平面字符（如 emoji）时最多只能输入约 40 个；
   通过 API 提交 80 个码点的 emoji 标题是合法的（已自测 201 通过）。前端计数器使用 `Array.from(value).length` 按码点显示。
3. 无鉴权、无多用户、无并发写冲突之外的分布式能力：单机单文件 SQLite，适合本地运行与验收演示。
4. 未实现排序切换、批量操作、标签、截止时间、导入导出、拖拽看板（均为范围外）。
5. 访问日志默认静默（避免污染启动输出取证）；需要时设置环境变量 `ISSUEBOARD_ACCESS_LOG=1` 开启。
6. `page` 超出末页返回 **200 + 空 `items`**（不是 404），其余派生字段照常计算。
