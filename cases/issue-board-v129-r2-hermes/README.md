# Issue Board（事项管理应用）

可本地运行的多文件事项管理应用：**新增、编辑、删除、三种状态、优先级、关键词搜索、状态筛选、分页、重启持久化**。

- 后端：仅 Python 标准库（`http.server` + `sqlite3`）
- 前端：原生 HTML / CSS / JavaScript，无任何外部运行依赖（无 pip 包、无 CDN、无 npm）
- 存储：SQLite 单文件数据库，默认 `data/board.db`（首次启动自动创建，重启后数据保留）

## 环境要求

- Python ≥ 3.8（仅标准库，无需安装任何依赖）
- 任意现代浏览器

## 启动

```bash
cd cases/issue-board-v129-r2-hermes
python3 server.py
```

默认监听 `http://127.0.0.1:8000/`，浏览器打开该地址即可使用。

可选参数：

```bash
python3 server.py --port 9000            # 指定端口
python3 server.py --host 0.0.0.0         # 指定监听地址（如需局域网访问）
python3 server.py --db /path/board.db    # 指定数据库文件（默认 ./data/board.db）
```

## 运行测试

```bash
python3 tests/test_api.py
```

测试脚本会自动在临时端口、临时数据库上拉起服务，执行覆盖验收标准 **A1–A12** 的 API / 持久化 / 边界检查（含服务进程重启后的持久化验证），逐条打印 PASS/FAIL 并输出汇总；全部通过时退出码为 0，任一失败退出码为 1。测试使用独立的临时数据库，不会影响 `data/board.db`。

## 功能简述

- **新增 / 编辑 / 删除**：表单创建与编辑（同一表单复用），删除前弹窗确认
- **三种状态**：待办（todo）/ 进行中（in_progress）/ 已完成（done），列表以徽标+色条区分
- **优先级**：低 / 中 / 高，带颜色徽标
- **关键词搜索**：对标题与描述做大小写不敏感子串匹配
- **状态筛选**：全部 / 待办 / 进行中 / 已完成；搜索或筛选变化时自动回到第 1 页
- **分页**：每页 5 条，上一页 / 下一页 + 页码信息
- **持久化**：数据全部落盘 SQLite，重启服务后数据不变
- **校验与错误**：标题去两端空白后必填、最长 80 字；非法输入与不存在记录返回结构化 JSON 错误；页面有成功/失败提示条与空态提示
- **纯文本渲染**：用户输入的标题/描述均按纯文本显示（`textContent`），不会执行脚本
- **响应式**：桌面与 375px 窄屏均无横向溢出

## API 摘要

约定：JSON 请求/响应，`Content-Type: application/json; charset=utf-8`；时间为 UTC ISO-8601（如 `2026-11-28T21:18:06Z`）。

- `GET /api/items` — 列表查询。参数：`q`（关键词，匹配标题/描述，大小写不敏感）、`status`（`todo|in_progress|done`）、`page`（默认 1）、`page_size`（默认 10，1–100）。返回 `{"items": [...], "page": 1, "page_size": 10, "total": N, "total_pages": M}`，按 `updated_at DESC, id DESC` 排序
- `POST /api/items` — 新增。请求体 `{"title", "status"?, "priority"?, "description"?}`；成功 `201` 返回完整对象（含服务端生成的 `id`/`created_at`/`updated_at`）
- `GET /api/items/{id}` — 单条查询；不存在 `404`
- `PUT /api/items/{id}` — 编辑（省略字段保留原值）；成功 `200`，`updated_at` 刷新；不存在 `404`
- `DELETE /api/items/{id}` — 删除；成功 `200`；不存在 `404`
- 未匹配路由 `404`；方法不允许 `405`；请求体非合法 JSON `400`

### 事项对象

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int | 自增主键，服务端生成 |
| `title` | string | 去两端空白后必填，1–80 字（Unicode 字符数） |
| `status` | string | `todo` / `in_progress` / `done`（默认 `todo`） |
| `priority` | string | `low` / `medium` / `high`（默认 `medium`） |
| `description` | string | 可选，默认空字符串 |
| `created_at` | string | 服务端生成，只读 |
| `updated_at` | string | 服务端维护，每次更新刷新 |

### 统一错误格式

```json
{ "error": { "code": "VALIDATION_ERROR", "message": "标题不能为空", "field": "title" } }
```

`code` 枚举：`VALIDATION_ERROR`（400）、`NOT_FOUND`（404）、`METHOD_NOT_ALLOWED`（405）、`INTERNAL_ERROR`（500）；`field` 仅在校验错误时出现。

## 目录结构

```
server.py           后端服务（REST API + 静态文件，单文件）
index.html          页面结构
style.css           样式（响应式）
app.js              前端逻辑（原生 JS）
tests/test_api.py   API / 持久化 / 边界自测脚本
README.md           本说明
data/board.db       SQLite 数据库（运行时自动创建，不入版本库）
```
