# 事项管理应用（issue-board-v129-r5-claudecode）

可本地运行的多文件事项管理应用：**后端仅 Python 标准库 HTTP 服务 + SQLite，
前端仅 HTML / CSS / 原生 JS，零外部运行依赖**（无 CDN、无第三方字体/脚本、无 pip 包）。

以草稿 PR #125 的提交 `de4789efdc64d033c70f69cbc94f234c7631113e`
（`cases/issue-board-v129-r2-deepseek/`）为基线复制，并在其上实现「按优先级筛选」。

对应 Issue：[shiyiyue1102/agentteams-codex-squad-e2e#145](https://github.com/shiyiyue1102/agentteams-codex-squad-e2e/issues/145)

## 功能

- **新增 / 编辑 / 删除**事项（编辑为就地表单，删除有确认步骤）
- **三种状态**：待办（`todo`）、进行中（`in_progress`）、已完成（`done`），任意切换
- **三级优先级**：高（`high`）、中（`medium`）、低（`low`）
- **关键词搜索**：对标题做大小写不敏感子串匹配，`%`、`_`、`\` 按字面量处理（回车或点「搜索」触发，「重置」恢复全量列表）
- **状态筛选**：全部 / 待办 / 进行中 / 已完成，可与搜索、分页任意组合
- **优先级筛选**（本次新增）：全部 / 高 / 中 / 低，与关键词、状态筛选、分页按 AND 任意组合；任何筛选条件变更自动回到第 1 页；「重置」同时清空关键词、状态与优先级；未选择时默认展示全部；API 对非法 priority 值返回 `400 invalid_input`（大小写敏感精确匹配）
- **分页**：默认每页 10 条（API 支持 `page_size` 1..100），「上一页 / 下一页」+ 页码信息，首末页自动禁用按钮
- **重启持久化**：数据全部存于 SQLite 文件（默认 `items.db`），进程终止重启后数据完整保留
- **输入校验**：标题去两端空白后必填、最长 80 字（Unicode 码点，服务端权威判定）；非法输入返回 `400` 与清晰中文错误信息；不存在的记录返回 `404`；统一错误结构 `{"error":{"code","message"}}`
- **界面行为**：空态提示、新增/编辑/删除成功与失败均有可见文字反馈、用户文本一律按纯文本渲染（`<script>` 等标签原样显示、不执行）、桌面与 375px 窄屏均无横向溢出

## 目录结构

```
cases/issue-board-v129-r5-claudecode/
├── server.py          # HTTP 服务入口：路由 + 校验 + 静态文件服务
├── db.py              # SQLite 数据访问层：建表、CRUD、搜索/筛选/分页
├── static/
│   ├── index.html     # 单页界面
│   ├── style.css      # 样式（含 375px 响应式）
│   └── app.js         # 原生 JS：fetch 调用 API、渲染、表单、反馈
├── tests/
│   ├── test_api.py    # 基线回归自测（标准库 unittest，自动拉起服务子进程）
│   └── test_priority_filter.py  # 本次新增：优先级组合筛选与非法输入自测
└── README.md          # 本说明
```

## 运行环境

- Python ≥ 3.8（仅标准库：`http.server`、`sqlite3`、`json`、`argparse`、`urllib` 等）
- 现代浏览器（前端使用 `fetch`、`URLSearchParams`、ES6 语法）
- 无需安装任何依赖，无需联网

## 启动

```bash
cd cases/issue-board-v129-r5-claudecode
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
cd cases/issue-board-v129-r5-claudecode
python3 -B -m unittest discover -s tests -v
```

`tests/test_api.py`（基线回归，33 项，与基线字节一致）覆盖范围：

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

`tests/test_priority_filter.py`（本次新增，独立文件）覆盖范围：

- `priority=high/medium/low` 单值过滤：只返回对应优先级，`total`/`total_pages` 正确
- 缺省与空串（`priority=`）→ 不过滤返回全部，响应键集合不变
- 非法值（`urgent`、`HIGH`、`1`、空格等）→ 400、`code=invalid_input`、message 列出合法值、JSON Content-Type
- 与 `status`、`q`（含大小写不敏感与 `%`/`_` 字面量）、`page`/`page_size` 的 AND 组合与逐页不重不漏、排序 `created_at DESC, id DESC`
- 组合过滤 0 匹配 → 200 空列表（`total=0`、`total_pages=1`）；page 超末页 → 200 空列表
- priority + 非法分页参数 → 400（既有分页校验不被破坏）
- 写入三种优先级 → SIGTERM 重启 → 按 priority 过滤结果与重启前一致
- POST/PUT 非法 priority 枚举回归 → 400

手动冒烟示例（服务已启动时）：

```bash
curl -s -X POST http://127.0.0.1:8000/api/items \
  -H 'Content-Type: application/json' -d '{"title":"买菜","priority":"high"}'
curl -s 'http://127.0.0.1:8000/api/items?priority=high&status=todo&page=1&page_size=10'
curl -s -X PUT http://127.0.0.1:8000/api/items/1 \
  -H 'Content-Type: application/json' -d '{"status":"done"}'
curl -s -X DELETE http://127.0.0.1:8000/api/items/1
```

## API 摘要

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/items` | 列表；query：`status`（筛选）、`priority`（筛选，`high`/`medium`/`low`，缺省或空串=不过滤，非法值 → 400）、`q`（标题关键词）、`page`（默认 1）、`page_size`（默认 10，1..100）；全部条件按 AND 组合；响应含 `items/page/page_size/total/total_pages` |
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
- `priority` 过滤为**大小写敏感精确匹配**（`HIGH` → 400），与 status 筛选行为一致；`priority=`（空串）等同不过滤。
