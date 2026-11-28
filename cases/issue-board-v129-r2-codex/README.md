# 事项管理应用（Issue Board）· cases/issue-board-v129-r2-codex

关联 Issue：[#120 「1.2.9 集中复验 codex：事项管理应用」](https://github.com/shiyiyue1102/agentteams-codex-squad-e2e/issues/120)

一个可本地运行的多文件事项管理应用：

- **后端**：Python 标准库 `http.server`（`ThreadingHTTPServer`）+ `sqlite3`，**零第三方运行依赖**。
- **前端**：原生 HTML / CSS / JavaScript，**无任何外链资源**（无 CDN、无框架、无字体/图标外链），断网可用。
- **功能**：新增、编辑、删除（页面内二次确认）、三种状态、三档优先级、标题关键词搜索、状态筛选、分页、重启后数据持久化。
- **校验**：标题去两端空白后必填、最长 80 个字符（Unicode 码点）；非法输入与不存在的记录返回结构化中文错误。
- **体验**：空态提示、操作反馈、用户文本一律按纯文本渲染（防 XSS）、1280×800 与 375×812 均无横向溢出。

---

## 1. 目录结构

```text
cases/issue-board-v129-r2-codex/
├── README.md                 # 本文件：启动、API、测试说明
├── .gitignore                # 忽略运行期产物（数据库、WAL 侧文件、__pycache__）
├── server.py                 # 薄入口：from app.server import main
├── app/
│   ├── __init__.py
│   ├── __main__.py           # 支持 python3 -m app
│   ├── server.py             # HTTP 服务、路由、静态资源、统一错误响应、CLI 参数
│   ├── db.py                 # 连接管理、建表、CRUD、筛选与分页查询
│   ├── validation.py         # 标题规范化与校验、枚举校验、分页参数校验、关键词规范化
│   └── static/
│       ├── index.html        # 页面结构（含全部契约选择器）
│       ├── styles.css        # 桌面与 375px 窄屏样式
│       └── app.js            # 交互逻辑（fetch + textContent 渲染）
└── tests/
    ├── test_api.py           # unittest：真实启动服务，覆盖 CRUD/校验/分页/搜索/错误码/静态资源
    └── test_persistence.py   # unittest：重启持久化、库结构、启动契约、入口等价性
```

## 2. 环境要求

- Python **≥ 3.9**（开发自测使用 Python 3.11）。
- **无需** `pip install`、**无需** `npm install`、**无需**联网。
- 现代浏览器（用于前端页面验证）。

## 3. 启动

必须在本 case 目录内启动（`app` 是包，依赖当前工作目录）：

```bash
cd cases/issue-board-v129-r2-codex

# 方式一：包入口
python3 -m app --host 127.0.0.1 --port 8000 --db data/issues.db

# 方式二：模块入口（与方式一完全等价）
python3 -m app.server --host 127.0.0.1 --port 8000 --db data/issues.db

# 方式三：薄包装脚本（与前两者完全等价）
python3 server.py --host 127.0.0.1 --port 8000 --db data/issues.db
```

启动成功后打印一行**就绪行**（stdout）：

```text
issue-board listening on http://127.0.0.1:8000 db=/绝对路径/data/issues.db
```

然后浏览器打开 `http://127.0.0.1:8000/` 即可使用。

### 3.1 命令行参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--host` | `127.0.0.1` | 监听地址。需要被**其它机器/容器**中的浏览器访问时必须用 `0.0.0.0`。 |
| `--port` | `8000` | 监听端口。端口被占用时**明确报错并以非零码退出**，不静默重试、不自动换端口。传 `0` 由系统分配空闲端口，就绪行打印实际端口（便于自动化测试）。 |
| `--db` | `data/issues.db` | SQLite 数据库文件路径。相对路径以**当前工作目录**解析；父目录不存在时自动创建。 |

### 3.2 停止

- 前台运行：`Ctrl-C`（退出码 0，已提交数据不丢）。
- 后台运行：`kill <pid>`（数据同样不丢：每次写操作在返回 HTTP 响应之前已 `commit`）。

### 3.3 供远程浏览器访问（自动化测试场景）

浏览器服务与本机可能处于**不同容器**（各自独立的 localhost），此时需要监听 `0.0.0.0` 并使用同网络可达的地址：

```bash
cd cases/issue-board-v129-r2-codex
DB_DIR="$(mktemp -d)"
python3 -B -m app.server --host 0.0.0.0 --port 8123 --db "$DB_DIR/issues.db"
# 就绪行：issue-board listening on http://0.0.0.0:8123 db=/tmp/xxxx/issues.db
# 浏览器侧访问：http://<本机在同网络中的 IP>:8123/
```

等待就绪的循环示例：

```bash
until curl -fsS http://127.0.0.1:8123/api/v1/health >/dev/null 2>&1; do sleep 0.5; done
echo "issue-board ready"
```

## 4. 快速验证（curl）

```bash
BASE=http://127.0.0.1:8000

# 1) 健康探针 → 200 {"status":"ok","version":"1.0.0"}
curl -s -i "$BASE/api/v1/health"

# 2) 新增 → 201 + 完整 Item（标题两端空白被去除，默认 todo / medium）
curl -s -i -X POST "$BASE/api/v1/items" \
  -H 'Content-Type: application/json' \
  -d '{"title":"  买牛奶 \n","priority":"high"}'

# 3) 列表（搜索 + 状态筛选 + 分页）→ 200 列表信封
curl -s "$BASE/api/v1/items?page=1&page_size=10&status=all&q=%E7%89%9B%E5%A5%B6"

# 4) 部分更新（只改状态，其余字段保持不变）→ 200
curl -s -X PUT "$BASE/api/v1/items/1" -H 'Content-Type: application/json' -d '{"status":"done"}'

# 5) 删除 → 204（空响应体）；再次删除同一 id → 404 NOT_FOUND
curl -s -i -X DELETE "$BASE/api/v1/items/1"
curl -s -i -X DELETE "$BASE/api/v1/items/1"

# 6) 错误分支示例：空标题 / 非法 id / 不支持的方法
curl -s -X POST "$BASE/api/v1/items" -H 'Content-Type: application/json' -d '{"title":"   "}'
curl -s "$BASE/api/v1/items/abc"
curl -s -i -X POST "$BASE/api/v1/items/1"
```

## 5. API 摘要

- 统一前缀：`/api/v1`
- 所有 API 响应头：`Content-Type: application/json; charset=utf-8`、`Cache-Control: no-store`，正文 UTF-8。
- 时间戳格式：ISO-8601 UTC 秒精度，形如 `2026-11-28T21:40:00Z`。
- 请求体中的未知字段一律忽略；多字段同时非法时按 `title → status → priority → 其他` 返回第一个错误。

| # | 方法 | 路径 | 用途 | 成功码 |
|---|---|---|---|---|
| E1 | GET | `/api/v1/health` | 就绪探针 | 200 |
| E2 | GET | `/api/v1/items` | 列表：关键词搜索 + 状态筛选 + 分页 | 200 |
| E3 | POST | `/api/v1/items` | 新增事项 | **201** |
| E4 | GET | `/api/v1/items/{id}` | 读取单条 | 200 |
| E5 | PUT | `/api/v1/items/{id}` | 编辑（部分字段更新） | 200 |
| E6 | DELETE | `/api/v1/items/{id}` | 删除 | **204**（无响应体） |
| E7 | GET | `/`、`/index.html`、`/styles.css`、`/app.js` | 静态前端资源 | 200 |

### 5.1 Item 对象

```json
{
  "id": 1,
  "title": "买牛奶",
  "status": "todo",
  "priority": "medium",
  "created_at": "2026-11-28T21:40:00Z",
  "updated_at": "2026-11-28T21:40:00Z"
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer | 自增主键，> 0，删除后不复用 |
| `title` | string | 已去两端空白；非空；≤ 80 个 Unicode 码点 |
| `status` | string | `todo`（待办）/ `doing`（进行中）/ `done`（完成），默认 `todo`，大小写敏感 |
| `priority` | string | `low`（低）/ `medium`（中）/ `high`（高），默认 `medium`，大小写敏感 |
| `created_at` | string | 创建时间，之后不变 |
| `updated_at` | string | 每次成功 PUT 刷新（即使字段值未变化） |

### 5.2 新增 / 编辑请求体

| 字段 | E3 新增 | E5 编辑 | 校验 |
|---|---|---|---|
| `title` | 必填 | 可选 | 去两端空白后非空且 ≤ 80 码点 |
| `status` | 可选，默认 `todo` | 可选 | 枚举三值 |
| `priority` | 可选，默认 `medium` | 可选 | 枚举三值 |

E5 为**部分更新**语义：未出现的字段保持不变；出现的字段非法则整笔请求失败且数据**不发生任何变化**；请求体为 `{}`（或不含任何可更新字段）→ `400 VALIDATION_ERROR`（`field=null`）。成功返回更新后的完整 Item。

### 5.3 列表查询参数（E2）

| 参数 | 类型 | 默认 | 合法范围 | 说明 |
|---|---|---|---|---|
| `page` | integer | `1` | ≥ 1 | 页码 |
| `page_size` | integer | `10` | 1 ~ 100 | 每页条数（前端下拉提供 10 / 20 / 50） |
| `status` | string | 不筛选 | `todo`/`doing`/`done`/`all` | `all` 或缺省 = 不筛选 |
| `q` | string | 不筛选 | 任意字符串 | 标题关键词，两端空白去除后为空 = 不筛选 |

语义：

- `q` 与 `status` 为 **AND** 关系；`total` 是**筛选后**的总数。
- 关键词对 `title` 做**子串**匹配，ASCII 字母**大小写不敏感**；`%` 与 `_` 按**字面量**匹配（已做 LIKE 转义）。
- 排序固定为 `created_at DESC, id DESC`（最新在前），不提供 `sort` 参数。
- 分页算术：`total_pages = max(1, ceil(total / page_size))`，`OFFSET = (page - 1) * page_size`。
- `page > total_pages`（含 `total = 0`）→ **200** + `items: []`，不是 4xx。

成功响应：

```json
{
  "items": [ { "id": 2, "title": "写周报", "status": "doing", "priority": "high",
               "created_at": "2026-11-28T21:41:00Z", "updated_at": "2026-11-28T21:41:00Z" } ],
  "page": 1,
  "page_size": 10,
  "total": 1,
  "total_pages": 1
}
```

### 5.4 错误响应（唯一结构）

```json
{ "error": { "code": "VALIDATION_ERROR", "message": "标题不能为空：去除两端空白后至少要有一个字符", "field": "title" } }
```

| `code` | HTTP | 触发条件 | `field` |
|---|---|---|---|
| `INVALID_JSON` | 400 | 请求体为空 / 非合法 JSON / 合法 JSON 但不是对象 | `null` |
| `VALIDATION_ERROR` | 400 | 标题缺失、非字符串、空白、超 80 码点；枚举非法；`page`/`page_size` 越界；PUT 未提供任何可更新字段 | 对应字段名（PUT 无字段时为 `null`） |
| `INVALID_ID` | 400 | 路径 `{id}` 不是正整数（`abc`、`0`、`-1`、`1.5`、空串、`1%20`） | `id` |
| `NOT_FOUND` | 404 | `{id}` 合法但记录不存在；或路径未匹配任何路由/静态资源 | `id` 或 `null` |
| `METHOD_NOT_ALLOWED` | 405 | 已知路径不支持该方法（响应含 `Allow` 头） | `null` |
| `PAYLOAD_TOO_LARGE` | 413 | 请求体 > 64 KiB（防御性） | `null` |
| `INTERNAL_ERROR` | 500 | 未捕获异常（不回显堆栈与数据库路径） | `null` |

> `INVALID_ID`（400）与 `NOT_FOUND`（404）严格区分：前者是“id 格式非法”，后者是“id 合法但记录不存在”。

## 6. 数据结构与持久化

```sql
CREATE TABLE IF NOT EXISTS items (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT    NOT NULL CHECK (length(title) > 0 AND length(title) <= 80),
    status     TEXT    NOT NULL DEFAULT 'todo'   CHECK (status   IN ('todo','doing','done')),
    priority   TEXT    NOT NULL DEFAULT 'medium' CHECK (priority IN ('low','medium','high')),
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
CREATE INDEX IF NOT EXISTS idx_items_created ON items(created_at DESC, id DESC);
```

- 启动时自动建表建索引（幂等，无迁移框架）。
- 每次 POST / PUT / DELETE 在**返回 HTTP 响应之前** `commit()`，因此强杀进程（`kill -9`）后数据仍然完整。
- `ThreadingHTTPServer` 下**每请求新建连接、`finally` 关闭**，不跳线程复用连接。
- 默认启用 `PRAGMA journal_mode=WAL` 提升并发读写体验（失败自动回退默认日志模式）。因此运行期会出现 `*.db-wal` / `*.db-shm` 侧文件，已被 `.gitignore` 忽略。
- 运行期产物（`data/`、`*.db`、`*.db-journal`、`*.db-wal`、`*.db-shm`、`__pycache__/`、`*.py[cod]`）**不入版本库**。

**重启持久化手工验证**

```bash
cd cases/issue-board-v129-r2-codex
DB=$(mktemp -d)/issues.db
python3 -B -m app.server --port 8000 --db "$DB" &      # 记下 pid
SRV=$!
until curl -fsS http://127.0.0.1:8000/api/v1/health >/dev/null; do sleep 0.5; done
for i in 1 2 3; do curl -s -X POST http://127.0.0.1:8000/api/v1/items -d "{\"title\":\"事项$i\"}"; done
kill -9 $SRV                                            # 强杀
python3 -B -m app.server --port 8000 --db "$DB" &       # 同一个 --db 重启
until curl -fsS http://127.0.0.1:8000/api/v1/health >/dev/null; do sleep 0.5; done
curl -s "http://127.0.0.1:8000/api/v1/items?page_size=100"   # 3 条数据与六字段完全一致
```

## 7. 前端说明

页面路径：`/`（即 `app/static/index.html`），资源 `/styles.css`、`/app.js`。

关键选择器（自动化测试可直接依赖）：

| 区域 | 选择器 |
|---|---|
| 表单 | `#item-form`（`data-mode="create"` / `"edit"`）、`#item-title`（`maxlength="80"`）、`#item-status`、`#item-priority`、`#submit-btn`、`#cancel-edit-btn` |
| 工具条 | `#search-input`、`#search-btn`、`#status-filter`（`all`/`todo`/`doing`/`done`）、`#page-size`（`10`/`20`/`50`） |
| 反馈 | `#message`（`aria-live="polite"`，成功 `class="success"`，失败 `class="error"`）、`#loading`（请求期间可见，文案「加载中…」） |
| 列表 | `#item-list`，列表项 `.item-row`（`data-id`/`data-status`/`data-priority`）、`.item-title`、`.item-status`、`.item-priority`、`.item-time`、`.btn-edit`、`.btn-delete` |
| 空态 | `#empty-state`（`data-empty-kind="none"` 无数据 / `"no-match"` 搜索筛选无匹配）、`#empty-text` |
| 分页 | `#pagination`、`#prev-page`、`#next-page`、`#page-info`（文案 `第 X / Y 页，共 Z 条`） |
| 删除确认 | `#confirm-dialog`、`#confirm-text`、`#confirm-delete-btn`、`#cancel-delete-btn`（**页面内自定义**，不使用浏览器原生 `alert`/`confirm`/`prompt`） |

交互与安全：

- 新增/编辑/删除/搜索/筛选/翻页全部通过 `fetch` 局部刷新，**不触发整页导航**，URL 不变；请求进行中相关按钮 `disabled`。
- 状态中文标签：`todo`=待办、`doing`=进行中、`done`=完成；优先级：`low`=低、`medium`=中、`high`=高。
- 所有用户可控文本（标题、服务端 `error.message`、确认框文案）通过 `textContent` / `createTextNode` 写入，属性通过 `setAttribute` 写入，**不使用任何 HTML 字符串拼接方式渲染**，因此 `<script>alert(1)</script>` 等输入按字面文本显示。
- 响应式：`meta viewport` + `box-sizing:border-box` + `flex-wrap` + 长文本 `overflow-wrap:anywhere`；`@media (max-width:480px)` 下控件纵向堆叠、按钮宽度 100%、点击目标高度 ≥ 40px。
  1280×800 与 375×812 下均满足 `document.documentElement.scrollWidth <= window.innerWidth + 1 && document.body.scrollWidth <= window.innerWidth + 1`（含 80 码点无空格长标题、分页与工具条可见、确认框打开三种状态）。
- 键盘：标题框回车 = 提交新增/保存；`Esc` 关闭删除确认框。

## 8. 测试

### 8.1 自动化测试（仓库内）

```bash
cd cases/issue-board-v129-r2-codex
python3 -m unittest discover -s tests -v
```

- 共 **48** 个用例，期望输出 `OK`（0 failures / 0 errors）。
- `tests/test_api.py`：在**随机空闲端口**上启动真实 HTTP 服务（`--port 0` 语义），用 `urllib` 发真实请求，覆盖 E1–E7、校验表 V1–V25、分页算术、搜索语义与 LIKE 转义、错误结构与响应头、静态资源 MIME、路径穿越防护、零外链静态检查、并发写、413。
- `tests/test_persistence.py`：以**子进程**方式启动服务，写入数据后 `SIGKILL` 强杀，用同一 `--db` 重启并逐字段比对；另覆盖库结构与索引、启动参数默认值、端口占用非零退出、三种入口等价、`db` 层分页与往返。
- 测试数据库一律使用 `tempfile.mkdtemp()` 创建的临时目录，**不会**写入 `data/issues.db`，运行后 `git status --porcelain` 保持为空（`__pycache__` 已被 `.gitignore` 覆盖；子进程均以 `-B` / `PYTHONDONTWRITEBYTECODE=1` 运行）。

### 8.2 手工功能测试步骤

1. 启动服务（见第 3 节），浏览器打开 `http://127.0.0.1:8000/`，确认首屏为空态「暂无事项，添加第一条吧」。
2. **新增**：输入标题（可含中文与首尾空白）→ 点「新增事项」→ 顶部出现绿色成功提示、表单清空、新条目位于列表首位。
3. **编辑与状态流转**：点某行「编辑」→ 表单进入编辑态（按钮文案变「保存修改」、出现「取消编辑」）→ 修改标题/状态/优先级 → 保存 → 行内标签同步；点「取消编辑」不发任何请求（可对照服务端日志）。
4. **删除二次确认**：点「删除」→ 页面内确认框显示被删标题（字面文本）→ 先「取消」（数据不变）→ 再「确认删除」→ 行消失、总条数减 1、绿色提示可见。
5. **搜索 / 筛选 / 分页**：输入关键词回车或点「搜索」；切换状态筛选；预置 12 条以上后翻页、切换每页条数（首/末页按钮自动 `disabled`，翻页保留搜索与筛选条件）。
6. **防 XSS**：新增标题 `<script>alert(1)</script>`、`<img src=x onerror=alert(1)>`、`"><b>bold</b>`、`&amp;&lt;test&gt;` → 页面按字面显示、无弹窗、列表中不产生 `script`/`img`/`b` 元素，刷新后仍是纯文本。
7. **响应式**：把浏览器窗口调整为 1280×800 与 375×812，各在「长标题」「分页可见」「确认框打开」三种状态下确认无横向滚动条。
8. **重启持久化**：按第 6 节脚本强杀并重启，确认数据完整保留。

## 9. 与契约（analysis 报告 v1.0）的一致性

实现严格遵循 analysis 报告固定契约：API 前缀与 E1–E7 路径/方法/状态码、Item 六字段与类型、`status`/`priority` 枚举与默认值、列表信封与分页算术、排序规则、错误结构与 7 个错误码、SQLite DDL 与索引、启动参数与就绪行格式、7.1 节 DOM 选择器与 `data-*` 属性、空态/反馈文案、防 XSS 与响应式判定式。

补充说明（**不构成契约变更**，均为契约允许的等价或额外行为）：

| 项 | 说明 |
|---|---|
| `--port 0` | 契约默认值仍为 `8000`；额外支持传 `0` 由系统分配空闲端口，就绪行打印**实际端口**，方便测试脚本免端口冲突。 |
| `HEAD` / `PATCH` / `OPTIONS` | `HEAD` 在已知路径上返回正确头且无响应体；`PATCH`、`OPTIONS` 及集合上的 `DELETE` 等一律返回 `405 METHOD_NOT_ALLOWED` + `Allow` 头，不改变 `PUT` 语义。 |
| 204 响应 | 不携带响应体（也不发 `Content-Length`），符合 RFC 对 204 的要求。 |
| 413 请求体上限 | 64 KiB，属契约中的防御性实现；超限前会读掉请求体，避免客户端连接被 RST 打断而收不到响应。 |
| 静态资源路由 | `/` 映射 `index.html`，其余按 `app/static/` 下的相对路径解析，越界（含 `..`、绝对路径、编码穿越）一律 404 JSON 错误。 |
| 无行内快捷状态切换 | 契约将列表内快捷状态切换列为 SHOULD；本实现通过编辑表单完成三状态任意流转（底层同样是 `PUT`），以减少窄屏控件拥挤。 |

## 10. 已知限制

- 单表、单用户、无鉴权；仅监听本机或指定网卡，请勿直接暴露到公网。
- 无导入导出、无标签、无历史版本、无看板拖拽视图（均为 Issue #120 的非目标）。
- 时间戳精度为秒；同一秒内创建的多条记录按 `id DESC` 决定先后顺序。
