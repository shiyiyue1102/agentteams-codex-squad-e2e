# 事项管理应用（Issue Board v1.2.9 · deepseek）

一个可本地运行的多文件「事项管理」应用，后端仅用 Python 标准库 HTTP 服务 +
SQLite，前端仅用 HTML、CSS、原生 JavaScript，**零外部运行依赖**。

- 关联 Issue：[shiyiyue1102/agentteams-codex-squad-e2e#112](https://github.com/shiyiyue1102/agentteams-codex-squad-e2e/issues/112)
- 功能：新增 / 编辑 / 删除、三种状态、三级优先级、关键词搜索、状态筛选、分页、重启持久化。
- 体验：空态展示、操作反馈、用户文本按纯文本显示（防 XSS）、桌面与 375px 均无横向溢出。

---

## 1. 环境要求

- Python **≥ 3.9**（仅标准库：`http.server`、`sqlite3`、`json`、`argparse`、`pathlib`、`unittest` 等）。
- 任意现代浏览器（Chrome/Firefox/Safari/Edge）。
- 无需 `pip install`，无需 Node 构建步骤。

## 2. 启动

在本目录下执行：

```bash
cd cases/issue-board-v129-79ee-deepseek
python3 server.py
```

默认监听 `http://0.0.0.0:8000`，浏览器访问 `http://127.0.0.1:8000` 即可（同网络
其他主机可用 `http://<本机IP>:8000` 访问，便于独立测试节点预览）。

### 命令行参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--host` | `0.0.0.0` | 监听地址。默认绑定全部网卡，便于同网络访问 |
| `--port` | `8000` | 监听端口。端口被占用时会打印清晰错误并以非零码退出，可用本参数更换 |
| `--db` | `<脚本目录>/data/issues.db` | SQLite 数据库文件路径；目录不存在时自动创建 |

示例：

```bash
python3 server.py --host 0.0.0.0 --port 8080 --db /tmp/issues.db
```

> 静态目录与默认 DB 路径均相对 `server.py` 自身位置解析，任意工作目录下启动都可运行。
> 运行生成的 `data/`（`*.db`、`*.db-wal`、`*.db-shm`）已在 `.gitignore` 中忽略，不作为交付物提交。

按 `Ctrl+C` 停止服务。

## 3. 测试（自测）

自测脚本基于标准库 `unittest`，会启动真实 HTTP 服务并使用临时 SQLite 库，
覆盖 API 校验、边界用例、SQL 注入/ XSS 原样存取，以及**重启持久化**。

任选一种方式运行：

```bash
# 方式一：直接运行
python3 tests/test_api.py

# 方式二：unittest 发现
python3 -m unittest discover -s tests -v
```

期望输出结尾为：

```
Ran 42 tests in ...s

OK
```

### 手工测试要点

1. **新增**：填写标题（最多 80 字）、描述、优先级、状态后提交 → 出现「已创建」提示、列表刷新。
2. **前端校验**：标题留空或全空白提交 → 内联提示「标题必填」，请求被阻止。
3. **编辑**：点击某项「编辑」→ 弹层预填当前值 → 修改后保存 → 列表更新并提示「已保存」；取消不改动。
4. **删除**：点击「删除」→ 弹出确认；确认后移除并提示「已删除」；取消不删除。
5. **状态流转**：点击「→ 待办 / → 进行中 / → 完成」快捷按钮 → 徽标即时更新。
6. **搜索**：输入关键词回车或点「搜索」→ 只显示命中标题或描述的项，结果计数更新；「清空」恢复全量。
7. **状态筛选**：选择某状态 → 只显示该状态项，可与搜索叠加；「全部」恢复。
8. **分页**：造 ≥ 12 条数据后用「上一页 / 下一页」翻页，页码/总数正确；搜索或筛选变化后自动回到第 1 页。
9. **空态**：全新库首屏显示「暂无事项，先创建一个吧」；搜索/筛选无结果显示「无匹配结果」。
10. **防 XSS**：创建标题为 `<img src=x onerror=alert(1)>`、描述含 `<script>alert(1)</script>` 的事项 → 页面逐字显示原文、不弹窗、无 DOM 注入。
11. **响应式**：桌面（≥1280px）与 375px 宽度下均无横向溢出，长标题/长英文单词不撑破容器。
12. **重启持久化**：创建/编辑若干项 → 停止服务进程 → 用相同 `--db` 重启 → 列表、字段值、时间戳完全一致，被删除项不复现。

## 4. API 简表

Base URL：`http://<host>:8000`。除静态文件外，响应一律为 `application/json; charset=utf-8`。

| 方法 | 路径 | 功能 |
|---|---|---|
| GET | `/api/issues?keyword=&status=&page=&page_size=` | 列表（搜索 + 筛选 + 分页） |
| POST | `/api/issues` | 新增事项 |
| GET | `/api/issues/{id}` | 查询单个事项 |
| PUT | `/api/issues/{id}` | 编辑（部分字段更新，含状态流转） |
| DELETE | `/api/issues/{id}` | 删除事项 |
| GET | `/api/meta` | 枚举元数据（状态、优先级、默认分页、标题上限） |
| GET | `/api/health` | 健康检查 |
| GET | `/`、`/style.css`、`/app.js` | 前端页面与静态资源（白名单） |

事项对象结构：

```json
{
  "id": 1,
  "title": "示例事项",
  "description": "",
  "status": "todo",
  "priority": "medium",
  "created_at": "2026-11-28T20:34:56Z",
  "updated_at": "2026-11-28T20:34:56Z"
}
```

- `status` 枚举：`todo`（待办）/ `in_progress`（进行中）/ `done`（完成）。
- `priority` 枚举：`high`（高）/ `medium`（中）/ `low`（低）。
- 列表查询：`page` 默认 1（≥1），`page_size` 默认 10（1–100），排序 `created_at DESC, id DESC`；请求页码超出末页返回 200 且 `items` 为空。

### 错误码

错误响应统一结构：`{"error": {"code": "...", "message": "清晰中文说明"}}`。

| HTTP | code | 场景 |
|---|---|---|
| 400 | `INVALID_JSON` | 请求体非合法 JSON / 空 / 非对象 |
| 400 | `TITLE_REQUIRED` | 标题缺失、非字符串或去空白后为空 |
| 400 | `TITLE_TOO_LONG` | 标题去空白后 > 80 字 |
| 400 | `INVALID_DESCRIPTION` | 描述非字符串且非 null |
| 400 | `DESCRIPTION_TOO_LONG` | 描述 > 2000 字 |
| 400 | `INVALID_STATUS` | status（请求体或查询参数）非法 |
| 400 | `INVALID_PRIORITY` | priority 非法 |
| 400 | `INVALID_ID` | 路径 {id} 非正整数 |
| 400 | `EMPTY_UPDATE` | PUT 不含任何可更新字段 |
| 400 | `INVALID_PAGE` | page 非整数或 < 1 |
| 400 | `INVALID_PAGE_SIZE` | page_size 非整数或不在 1–100 |
| 404 | `ISSUE_NOT_FOUND` | 目标 id 记录不存在 |
| 404 | `PATH_NOT_FOUND` | 未知路径 |
| 405 | `METHOD_NOT_ALLOWED` | 已知路径 + 不支持的方法 |
| 500 | `INTERNAL_ERROR` | 未预期服务端异常 |

### 项目约定（消除歧义）

- PUT 校验顺序固定为：`INVALID_ID` → 请求体校验 → `ISSUE_NOT_FOUND`（404）。因此「不存在 + 非法字段」同时出现时返回 400（字段错误优先于 404）。
- 描述长度上限 2000 字为项目约定。
- 字符计数以 Unicode 码点为准（1 个汉字 = 1 字）。
- 列表 `total_pages` 按 `ceil(total / page_size)` 计算；`total = 0` 时返回 `total_pages = 0`（前端此时不显示页码并禁用翻页按钮）。
- DELETE 不做幂等：重复删除同一 id，第一次 200，第二次 404 `ISSUE_NOT_FOUND`。
- 关键词搜索对 `title` 与 `description` 做子串 OR 匹配，ASCII 大小写不敏感；参数中的 `%`、`_`、`\` 按字面量转义匹配。

## 5. 目录结构

```
cases/issue-board-v129-79ee-deepseek/
├── README.md              # 本文件：启动说明 + 测试说明
├── server.py              # 入口：python3 server.py [--host --port --db]
├── .gitignore             # 忽略运行时生成的 data/ 数据库
├── app/
│   ├── __init__.py
│   ├── db.py              # SQLite 连接与建表/索引初始化
│   ├── service.py         # 业务逻辑：校验、CRUD、搜索/筛选/分页
│   ├── handler.py         # HTTP 路由、JSON 编解码、静态文件服务
│   └── static/
│       ├── index.html
│       ├── style.css
│       └── app.js
└── tests/
    └── test_api.py        # 开发自测（stdlib unittest，可独立运行）
```
