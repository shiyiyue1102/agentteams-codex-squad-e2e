# 事项管理应用（issue-board-v129-r3-codex）

可本地运行的多文件事项管理应用：**后端仅 Python 标准库 HTTP 服务 + SQLite，
前端仅 HTML / CSS / 原生 JS，零外部运行依赖**（无 CDN、无第三方字体/脚本、无 pip 包）。

对应 Issue：[shiyiyue1102/agentteams-codex-squad-e2e#132](https://github.com/shiyiyue1102/agentteams-codex-squad-e2e/issues/132)

本 case 由 `cases/issue-board-v129-r2-deepseek/`（基线提交 `de4789efdc64d033c70f69cbc94f234c7631113e`）复制而来，在其之上新增「按优先级筛选」；基线测试原样复用为回归用例。

## 功能

- **新增 / 编辑 / 删除**事项（编辑为就地表单，删除有确认步骤）
- **三种状态**：待办（`todo`）、进行中（`in_progress`）、已完成（`done`），任意切换
- **三级优先级**：高（`high`）、中（`medium`）、低（`low`）
- **关键词搜索**：对标题做大小写不敏感子串匹配，`%`、`_`、`\` 按字面量处理（回车或点「搜索」触发，「重置」恢复全量列表）
- **状态筛选**：全部 / 待办 / 进行中 / 已完成，可与搜索、分页任意组合
- **优先级筛选**：全部 / 高（`high`）/ 中（`medium`）/ 低（`low`），与关键词搜索、状态筛选、分页任意组合（AND）；**切换任一筛选条件即回到第 1 页**，「重置」清空全部筛选；非法优先级值由服务端返回 `400`，不带该参数时默认展示全部
- **分页**：默认每页 10 条（API 支持 `page_size` 1..100），「上一页 / 下一页」+ 页码信息，首末页自动禁用按钮
- **重启持久化**：数据全部存于 SQLite 文件（默认 `items.db`），进程终止重启后数据完整保留
- **输入校验**：标题去两端空白后必填、最长 80 字（Unicode 码点，服务端权威判定）；非法输入返回 `400` 与清晰中文错误信息；不存在的记录返回 `404`；统一错误结构 `{"error":{"code","message"}}`
- **界面行为**：空态提示、新增/编辑/删除成功与失败均有可见文字反馈、用户文本一律按纯文本渲染（`<script>` 等标签原样显示、不执行）、桌面与 375px 窄屏均无横向溢出

## 目录结构

```
cases/issue-board-v129-r3-codex/
├── server.py          # HTTP 服务入口：路由 + 校验 + 静态文件服务
├── db.py              # SQLite 数据访问层：建表、CRUD、搜索/筛选/分页
├── static/
│   ├── index.html     # 单页界面
│   ├── style.css      # 样式（含 375px 响应式）
│   └── app.js         # 原生 JS：fetch 调用 API、渲染、表单、反馈
├── tests/
│   ├── test_api.py             # 基线回归自测（标准库 unittest，自动拉起服务子进程）
│   └── test_priority_filter.py # 本次新增：优先级筛选组合与非法输入自测
└── README.md          # 本说明
```

## 运行环境

- Python ≥ 3.8（仅标准库：`http.server`、`sqlite3`、`json`、`argparse`、`urllib` 等）
- 现代浏览器（前端使用 `fetch`、`URLSearchParams`、ES6 语法）
- 无需安装任何依赖，无需联网

## 启动

```bash
cd cases/issue-board-v129-r3-codex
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
cd cases/issue-board-v129-r3-codex
python3 -B -m unittest discover -s tests -v
```

两个测试模块各自拉起独立服务实例（独立临时目录 + 空闲端口），合计 48 项用例（基线 33 项 + 新增 15 项）。

`tests/test_api.py` 覆盖范围（对应设计文档 §8.1 的 16 个用例域，原样复用为回归基线）：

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

`tests/test_priority_filter.py` 覆盖范围（Issue #132 新增，15 项）：

17. 优先级单值筛选：`?priority=high|medium|low` 精确过滤，结果全部为该优先级
18. 默认展示全部：不带 `priority` 与 `?priority=`（空值）返回同一全量集合
19. 重复参数取首值：`?priority=high&priority=low` 等价于 `?priority=high`
20. 取值大小写敏感：`HIGH` / `High` / `MEDIUM` / `Low` → 400
21. 三条件 AND 组合：`status` + `priority` + `q` 结果同时满足三项，组合越多集合越小
22. 优先级 × 分页：`total` / `total_pages` 反映筛选后集合，跨页不重不漏、顺序与整体排序一致
23. 筛选后越末页：`?priority=high&page=99` → 200 + 空列表 + `total` 仍为筛选后总数
24. 无匹配组合：`?priority=low&q=<无匹配关键词>` → 200 + `total=0` + `total_pages=1`
25. 非法值集合（26 个样本，含大小写、逗号列表、空白填充、通配符、超长串、中文）逐一 → 400 + 统一错误结构
26. 错误 message 形态：`priority 取值必须是 high / medium / low 之一`，Content-Type 为 JSON
27. 非法优先级与非法分页组合 → 一律 400，检出顺序 `status` → `priority` → `page`/`page_size`
28. 注入安全：SQL 注入串 → 400，且随后列表请求仍 200、数据完整（参数化查询）
29. 重启持久化：混合优先级播种 → SIGTERM → 同一 db 重启 → 筛选 `total` 与 id/时间戳完全一致
30. 写入联动：POST / PUT（`high`→`low`）/ DELETE 后对应筛选 `total` 即时联动；默认 `medium` 可被筛选

手动冒烟示例（服务已启动时）：

```bash
curl -s -X POST http://127.0.0.1:8000/api/items \
  -H 'Content-Type: application/json' -d '{"title":"买菜","priority":"high"}'
curl -s 'http://127.0.0.1:8000/api/items?status=todo&q=买&page=1&page_size=10'
curl -s 'http://127.0.0.1:8000/api/items?priority=high&page=1&page_size=10'
curl -s 'http://127.0.0.1:8000/api/items?status=todo&priority=low&page=1'
curl -s -X PUT http://127.0.0.1:8000/api/items/1 \
  -H 'Content-Type: application/json' -d '{"status":"done"}'
curl -s -X DELETE http://127.0.0.1:8000/api/items/1
```

## API 摘要

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/items` | 列表；query：`status`（筛选）、`priority`（筛选，`high`/`medium`/`low`，缺省或空值为全部，非法值 → 400）、`q`（标题关键词）、`page`（默认 1）、`page_size`（默认 10，1..100）；多条件以 AND 组合；响应含 `items/page/page_size/total/total_pages` |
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
- 排序固定为 `created_at DESC, id DESC`（新事项在前，同秒并列时 id 大者在前），保证翻页不重不漏；优先级筛选在 SQL `WHERE` 层完成，`total`/`total_pages` 始终反映筛选后集合。
- 优先级取值**大小写敏感**且精确匹配 `high` / `medium` / `low`，不做 trim、不做大小写归一化、不支持 `high,low` 之类的多值列表。
- 前端切换关键词搜索、状态筛选或优先级筛选时一律重置到第 1 页；「上一页 / 下一页」只改变页码，不清空任何筛选条件。
