# 事项管理应用（Issue #119）

可本地运行的多文件事项（Item）管理应用：Python 标准库 HTTP 服务 + SQLite 后端，
HTML/CSS/原生 JS 前端。**零外部运行依赖**（无需 pip 安装任何包，无 CDN 资源）。

- 关联 Issue：[shiyiyue1102/agentteams-codex-squad-e2e#119](https://github.com/shiyiyue1102/agentteams-codex-squad-e2e/issues/119)
- 功能：新增、编辑、删除、三种状态（待办/进行中/已完成）、优先级（高/中/低）、
  关键词搜索、状态筛选、分页、重启持久化（SQLite 文件库）。

## 依赖

- Python ≥ 3.9（仅标准库：`http.server`、`sqlite3`、`argparse` 等）
- 任意现代浏览器（前端为原生 HTML/CSS/JS）

## 启动

```bash
cd cases/issue-board-v129-r2-claudecode
python3 server.py --port 8000
# 浏览器打开 http://127.0.0.1:8000/
```

命令行参数：

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--port` | `8000` | 监听端口；`--port 0` 表示随机可用端口（实际端口打印到 stdout） |
| `--host` | `0.0.0.0` | 监听地址（便于同网络预览；仅本机可用 `127.0.0.1`） |
| `--db` | `data/items.db` | SQLite 数据库文件路径（测试隔离时指向临时文件） |

首次启动自动创建 `data/` 目录与数据库文件。数据持久化在 `data/items.db`，
进程终止/重启后数据保留。`data/` 与 `__pycache__/` 已通过 `.gitignore` 排除，不入库。

## 运行测试

```bash
cd cases/issue-board-v129-r2-claudecode
python3 -m unittest discover -s tests -v
```

测试用标准库 `unittest` 在随机可用端口启动真实服务实例（`--db` 指向临时文件），
通过 `urllib.request` 断言 API 契约，覆盖验收标准 AC-01..AC-12（含重启持久化）
及静态资源/路径穿越防护；不依赖网络、不依赖第三方库、不污染 `data/`。

## API 简述

数据模型（JSON）：

```json
{
  "id": 1,
  "title": "买牛奶",
  "description": "两盒，低脂",
  "status": "todo",
  "priority": "medium",
  "created_at": "2026-11-28T22:00:00Z",
  "updated_at": "2026-11-28T22:00:00Z"
}
```

| 方法 | 路径 | 语义 | 成功响应 |
| --- | --- | --- | --- |
| GET | `/api/items` | 列表：`status` 筛选 + `q` 关键词（title/description 子串，ASCII 大小写不敏感，`%`_`\` 按字面）+ `page`/`page_size`（默认 1/10，page_size ≤ 100）；固定排序 `created_at DESC, id DESC`；超界页返回 200 + 空 `items` | 200 `{items,total,page,page_size,pages}` |
| POST | `/api/items` | 新增；仅 `title` 必填（服务端去两端空白，1–80 码点）；`description` ≤ 2000 | 201 Item |
| GET | `/api/items/{id}` | 单条查询 | 200 Item |
| PUT | `/api/items/{id}` | 部分字段更新（未提供字段保持原值） | 200 Item |
| DELETE | `/api/items/{id}` | 删除 | 200 `{"deleted":true,"id":N}` |
| GET | `/` | 前端页面 | 200 text/html |

错误响应统一为 `{"error": {"code": "...", "message": "中文说明"}}`，错误码包括
`INVALID_JSON`、`TITLE_REQUIRED`、`TITLE_TOO_LONG`、`DESCRIPTION_TOO_LONG`、
`INVALID_STATUS`、`INVALID_PRIORITY`、`INVALID_PAGINATION`、`INVALID_ID`、
`NO_UPDATABLE_FIELDS`、`VALIDATION_ERROR`（400），`ITEM_NOT_FOUND`、`NOT_FOUND`
（404），`METHOD_NOT_ALLOWED`（405）。

## 目录结构

```
cases/issue-board-v129-r2-claudecode/
├── server.py            # 入口：HTTP 服务 + 路由（python3 server.py [--port 8000] [--db data/items.db]）
├── store.py             # SQLite 访问层（建表、CRUD、搜索转义、分页）
├── validation.py        # 请求解析与字段校验（统一错误码表）
├── static/
│   ├── index.html       # 单页前端
│   ├── style.css        # 响应式样式（1280px / 375px 无横向溢出）
│   └── app.js           # 交互逻辑（textContent 纯文本渲染，页面内删除确认）
├── tests/
│   └── test_api.py      # unittest 契约测试（AC-01..AC-12 + 静态资源/穿越防护）
├── .gitignore           # 忽略 data/ 与 __pycache__/
└── README.md
```

## 前端使用说明

- 顶部表单新增事项；标题必填（去空白后 1–80 字，前端按 Unicode 码点计数，
  与后端一致），提交前客户端校验，错误以中文显示并阻止提交。
- 每条事项卡片支持：状态下拉直接切换、编辑（表单回填，可取消）、删除
  （页面内二次确认，不弹原生对话框）。
- 搜索框回车或点「搜索」按关键词过滤（title/description 子串）；状态筛选按钮
  （全部/待办/进行中/已完成）可与搜索叠加；「清空」一键复位。
- 分页条显示当前页/总页数/总条数；筛选变化后当前页自动收敛到合法页。
- 所有用户输入按纯文本显示（`textContent`），`<b>`、`<img onerror>` 等
  内容按字面展示，不执行、不注入。
- 空库显示「暂无事项」；筛选/搜索无结果显示「无匹配结果」并提供清除入口；
  增/改/删/状态切换均有 toast 反馈（约 3 秒自动消失）。
