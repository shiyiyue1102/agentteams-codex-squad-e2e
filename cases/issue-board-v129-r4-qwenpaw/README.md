# 事项管理应用（issue-board-v129-r4-qwenpaw）

可本地运行的多文件事项管理应用：**后端仅 Python 标准库 HTTP 服务 + SQLite，
前端仅 HTML / CSS / 原生 JS，零外部运行依赖**（无 CDN、无第三方字体/脚本、无 pip 包）。

对应 Issue：[shiyiyue1102/agentteams-codex-squad-e2e#135](https://github.com/shiyiyue1102/agentteams-codex-squad-e2e/issues/135)

本目录以基线提交 `de4789efdc64d033c70f69cbc94f234c7631113e`（草稿 PR #125 head）下
`cases/issue-board-v129-r2-deepseek/` 的应用与测试为基础复制，并新增**按优先级筛选**功能。

## 功能

- **新增 / 编辑 / 删除**事项（编辑为就地表单，删除有确认步骤）
- **三种状态**：待办（`todo`）、进行中（`in_progress`）、已完成（`done`），任意切换
- **三级优先级**：高（`high`）、中（`medium`）、低（`low`）
- **关键词搜索**：对标题做大小写不敏感子串匹配，`%`、`_`、`\` 按字面量处理（回车或点「搜索」触发，「重置」恢复全量列表）
- **状态筛选**：全部 / 待办 / 进行中 / 已完成，可与搜索、分页任意组合
- **优先级筛选（本案例新增）**：全部 / 高 / 中 / 低，与关键词、状态、分页任意组合（服务端 AND 交集）；非法优先级值返回 `400`；不带或空 `priority` 参数时默认展示全部；**任何筛选变化（优先级、状态、搜索、重置）自动回到第 1 页**
- **分页**：默认每页 10 条（API 支持 `page_size` 1..100），「上一页 / 下一页」+ 页码信息，首末页自动禁用按钮
- **重启持久化**：数据全部存于 SQLite 文件（默认 `items.db`），进程终止重启后数据完整保留
- **输入校验**：标题去两端空白后必填、最长 80 字（Unicode 码点，服务端权威判定）；非法输入返回 `400` 与清晰中文错误信息；不存在的记录返回 `404`；统一错误结构 `{"error":{"code","message"}}`
- **界面行为**：空态提示、新增/编辑/删除成功与失败均有可见文字反馈、用户文本一律按纯文本渲染（`<script>` 等标签原样显示、不执行）、桌面与 375px 窄屏均无横向溢出

## 目录结构

```
cases/issue-board-v129-r4-qwenpaw/
├── server.py          # HTTP 服务入口：路由 + 校验（含 priority 参数校验）+ 静态文件服务
├── db.py              # SQLite 数据访问层：建表、CRUD、搜索/筛选（含优先级）/分页
├── static/
│   ├── index.html     # 单页界面（含 #priority-filter 优先级筛选控件）
│   ├── style.css      # 样式（含 375px 响应式）
│   └── app.js         # 原生 JS：fetch 调用 API、渲染、表单、组合筛选与页码重置
├── tests/
│   ├── test_api.py    # 基线回归自测（33 项，与基线逐字节一致，自动拉起服务子进程）
│   └── test_priority_filter.py  # 优先级筛选专项自测（P1–P13 共 13 项，独立 harness）
└── README.md          # 本说明
```

## 运行环境

- Python ≥ 3.8（仅标准库：`http.server`、`sqlite3`、`json`、`argparse`、`urllib` 等）
- 现代浏览器（前端使用 `fetch`、`URLSearchParams`、ES6 语法）
- 无需安装任何依赖，无需联网

## 启动

```bash
cd cases/issue-board-v129-r4-qwenpaw
python3 server.py
```

默认监听 `0.0.0.0:8000`，数据库文件为运行目录下的 `items.db`。浏览器访问：

```
http://127.0.0.1:8000/
```

可选参数：

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--host` | `0.0.0.0` | 监听地址（跨机器/容器预览时保持默认即可） |
| `--port` | `8000` | 监听端口，如 `python3 server.py --port 9000` |
| `--db` | `items.db` | SQLite 文件路径，如 `--db /tmp/demo.db`（**不支持 `:memory:`**，否则重启持久化不成立） |

停止服务：`Ctrl+C`（SIGINT）或 `kill`（SIGTERM）。

## 测试

仓库自带标准库实现的自测脚本，**无需手动先启动服务**——脚本会在临时目录建独立数据库、
在空闲端口自动拉起 `server.py` 子进程，跑完自动清理：

```bash
cd cases/issue-board-v129-r4-qwenpaw
python3 -B -m unittest discover -s tests -v
```

共 2 个测试模块、46 个测试方法：

- `tests/test_api.py`（33 项，基线回归，逐字节复用）覆盖原设计文档 §8.1 的 16 个用例域：
  1. POST 合法（仅 title）→ 201、默认 `todo`/`medium`、时间戳格式
  2. POST 含 status/priority → 如实保存
  3. POST 标题前后空白 → 入库为 strip 后的值
  4. POST 空标题/纯空白标题 → 400 + 清晰 message
  5. POST 标题边界：strip 后 80 字 → 201；81 字 → 400
  6. POST 坏 JSON / title 缺失或非字符串 → 400
  7. POST 非法枚举 → 400 且 message 列出合法值；未知字段静默忽略
  8. PUT 部分更新：未提交字段不变、`created_at` 不变、`updated_at` 刷新
  9. PUT 不存在 id → 404 含 id；非整数/0/负数 id → 400
  10. PUT 非法值（空标题、坏枚举、空对象 `{}`、坏 JSON）→ 400；校验先于 404
  11. DELETE 成功 → 200；重复 DELETE → 404；列表 total 联动
  12. 分页正确性：25 条 × page_size=10 → total/total_pages/不重不漏、排序 `created_at DESC, id DESC`
  13. 分页边界：page 超末页 → 200 空列表；page=0/负数/非整数、page_size=0/101/非整数 → 400
  14. 状态筛选 + 关键词搜索：单独/组合、大小写不敏感、无匹配 → 200 空列表、`%`/`_` 字面量匹配
  15. **重启持久化**：写入 → SIGTERM 杀进程 → 同一 db 重启 → 数据完整（含 id 与时间戳）
  16. 错误结构一致性：所有非 2xx 均为 `{"error":{"code","message"}}` 且 Content-Type 为 JSON；未知 `/api/*` 路径 → 404；方法不匹配 → 405；静态资源 200/404 与 MIME
- `tests/test_priority_filter.py`（13 项，本案例新增，独立 harness）覆盖优先级组合与非法输入用例 P1–P13：
  单一优先级筛选、默认展示全部（缺失/空值等价）、非法值 400（含大小写敏感、空格、重复参数取首值）、
  priority × status / q / 分页的 AND 交集与排序、四条件组合、无匹配 200 空、
  校验独立性（非法 priority × 合法分页互不吞错）、重启持久化 × 筛选、CRUD 联动、筛选态分页收缩边界。

手动冒烟示例（服务已启动时）：

```bash
curl -s -X POST http://127.0.0.1:8000/api/items \
  -H 'Content-Type: application/json' -d '{"title":"买菜","priority":"high"}'
curl -s 'http://127.0.0.1:8000/api/items?status=todo&q=买&page=1&page_size=10'
curl -s 'http://127.0.0.1:8000/api/items?priority=high&page=1&page_size=10'
curl -s 'http://127.0.0.1:8000/api/items?priority=urgent'   # → 400 invalid_input
curl -s -X PUT http://127.0.0.1:8000/api/items/1 \
  -H 'Content-Type: application/json' -d '{"status":"done"}'
curl -s -X DELETE http://127.0.0.1:8000/api/items/1
```

## API 摘要

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/items` | 列表；query：`status`（筛选）、`priority`（筛选，`high`/`medium`/`low`，缺失或空=全部，非法值 → 400）、`q`（标题关键词）、`page`（默认 1）、`page_size`（默认 10，1..100）；多条件为 AND 交集；响应含 `items/page/page_size/total/total_pages` |
| POST | `/api/items` | 新增；body：`title`（必填）、`status`（默认 `todo`）、`priority`（默认 `medium`）→ 201 `{"item":…}` |
| PUT | `/api/items/{id}` | 部分更新 `title`/`status`/`priority` 任意非空子集 → 200 `{"item":…}`；空对象 → 400 |
| DELETE | `/api/items/{id}` | 删除 → 200 `{"ok":true,"id":N}`；不存在 → 404 |
| GET | `/`、`/style.css`、`/app.js` | 静态前端 |

非 2xx 响应统一为：

```json
{ "error": { "code": "invalid_input | not_found | method_not_allowed | internal_error",
             "message": "清晰中文错误信息" } }
```

## 注意事项

- 运行时生成的 `items.db`（及 `*.db-wal`/`*.db-shm`）与 `__pycache__/` 不入库（见 `.gitignore`）。
- 标题长度以**服务端**判定为准：strip 后 1..80 个 Unicode 码点；前端计数器仅作即时提示。
- 排序固定为 `created_at DESC, id DESC`（新事项在前，同秒并列时 id 大者在前），保证翻页不重不漏。
- 列表筛选参数校验顺序固定为 `status` → `priority` → `page` → `page_size`；重复参数取第一个值。
