# 事项管理应用（issue-board-v129-79ee-claudecode）

一个可本地运行的多文件事项管理应用：后端仅用 Python 3 标准库（`http.server` + `sqlite3`），前端仅用 HTML/CSS/原生 JS，**不引入任何外部运行依赖**（无 pip 安装、无 CDN、无外部字体/脚本）。

功能清单：新增、编辑、删除事项；三种状态（待办 / 进行中 / 已完成）；三级优先级（低 / 中 / 高）；关键词搜索（标题与描述，大小写不敏感）；状态筛选；分页（默认每页 10 条）；SQLite 持久化（重启后数据完整保留）。标题去两端空白后必填、最长 80 个字符（按 Unicode 字符计，非字节）；非法输入与不存在记录返回清晰的结构化错误。

对应验收 Issue：[shiyiyue1102/agentteams-codex-squad-e2e#113](https://github.com/shiyiyue1102/agentteams-codex-squad-e2e/issues/113)

## 环境要求

- Python ≥ 3.8，仅标准库，无需安装任何依赖。
- 现代浏览器（页面零外部资源，断网可用）。

## 启动

```bash
cd cases/issue-board-v129-79ee-claudecode
python3 server.py
```

默认访问 `http://127.0.0.1:8000/`。首次启动自动创建 `data/` 目录与 SQLite 库表，无需任何初始化步骤。

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--host` | `127.0.0.1` | 监听地址；跨机 / 跨容器预览请用 `--host 0.0.0.0` |
| `--port` | `8000` | 监听端口 |
| `--db` | `<server.py 所在目录>/data/items.db` | 数据库文件路径（默认值相对脚本位置解析，与启动目录无关）；测试隔离时可指向独立文件，目录不存在会自动创建 |

示例（跨容器预览 + 独立库 + 固定端口）：

```bash
python3 server.py --host 0.0.0.0 --port 9123 --db /tmp/issue-board-demo.db
```

## 停止

前台运行时按 `Ctrl+C`；或 `kill <pid>` 结束进程。数据在每次写请求后立即落盘，正常停止或强杀都不会丢失已应答的写入。

## 数据与重置

- 默认数据库文件：`data/items.db`（首次启动自动创建；该文件与 `__pycache__/` 不入库）。
- 重置数据 = 停止服务后删除该 `.db` 文件，下次启动自动重建空库。

## API 速查

| 方法 | 路径 | 成功码 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/items?keyword=&status=&page=&page_size=` | 200 | 列表 / 搜索 / 筛选 / 分页（id 降序，`page_size` 默认 10、范围 1–100） |
| POST | `/api/items` | 201 | 新增（`title` 必填；`description`/`status`/`priority` 可选） |
| GET | `/api/items/{id}` | 200 | 单条读取 |
| PUT | `/api/items/{id}` | 200 | 更新（`title` 必填，其余字段缺省保持原值） |
| DELETE | `/api/items/{id}` | 204 | 删除（硬删除，id 不复用） |

错误统一为 `{"error": {"code", "message", "fields"?}}`，`code` ∈ `BAD_REQUEST`(400) / `VALIDATION_ERROR`(400) / `NOT_FOUND`(404) / `METHOD_NOT_ALLOWED`(405) / `INTERNAL_ERROR`(500)。时间戳为 UTC `YYYY-MM-DDTHH:MM:SSZ`。

curl 示例（默认端口 8000）：

```bash
# 新增（201）
curl -s -X POST http://127.0.0.1:8000/api/items \
  -H 'Content-Type: application/json' \
  -d '{"title":"买牛奶","description":"两盒全脂","priority":"high"}'

# 列表：关键词 + 状态筛选 + 分页（200）
curl -s 'http://127.0.0.1:8000/api/items?keyword=%E7%89%9B%E5%A5%B6&status=todo&page=1&page_size=5'

# 单条（200）
curl -s http://127.0.0.1:8000/api/items/1

# 更新（200，只发 title，其余字段保持原值）
curl -s -X PUT http://127.0.0.1:8000/api/items/1 \
  -H 'Content-Type: application/json' \
  -d '{"title":"买牛奶（已改）","status":"done"}'

# 删除（204）
curl -s -i -X DELETE http://127.0.0.1:8000/api/items/1

# 404 示例：记录不存在
curl -s http://127.0.0.1:8000/api/items/999999

# 400 示例：空标题（VALIDATION_ERROR，fields.title 给出中文提示）
curl -s -X POST http://127.0.0.1:8000/api/items \
  -H 'Content-Type: application/json' \
  -d '{"title":"   "}'
```

## 手动测试清单

1. **启动**：`python3 server.py`，浏览器打开 `http://127.0.0.1:8000/`，应看到空态「暂无事项」。
2. **新增**：填标题「测试事项 A」提交 → 出现成功反馈，事项显示在列表首位；不填标题直接提交 → 出现错误反馈，输入不丢失。
3. **编辑**：点行内「编辑」→ 表单回填当前值 → 修改标题后「保存」→ 列表同步更新并出现成功反馈；再点「编辑」后「取消」→ 数据不变。
4. **搜索**：搜索框输入「测试」回车 → 只显示匹配项；点「清空」→ 恢复全量。搜索含 `%`、`_` 的关键词应按字面匹配。
5. **筛选**：状态下拉选「已完成」→ 只显示 done 事项；切回「全部」恢复。
6. **翻页**：造出 11 条以上数据 → 点「下一页」到第 2 页，首页时「上一页」禁用、末页时「下一页」禁用，指示器「第 X / Y 页 · 共 N 条」与实际一致。
7. **删除**：点「删除」→ 出现页内确认 → 「取消」记录保留；再删并「确认删除」→ 行移除、计数更新、成功反馈。
8. **持久化**：`Ctrl+C` 停止服务后重新 `python3 server.py` → 全部记录（含时间戳）原样保留。
9. **375px 检查**：浏览器开发者工具切到 375×667 视口（或缩窄窗口）→ 无横向滚动条，表单与列表退化为单列，控件完整可见可点。

## 自动化测试说明

- 自动化测试脚本随测试节点在**测试任务工作区**交付，不在本目录；建议纯标准库 `unittest` + `urllib`/`http.client`（或 curl），便于无网环境运行。
- 被测实例请用独立参数隔离：`python3 server.py --host 0.0.0.0 --port <固定端口> --db <独立库文件>`，测试基址即 `http://<可达地址>:<固定端口>`。
- 跨容器浏览器测试：服务必须 `--host 0.0.0.0` 并使用同网络可达的预览地址；前端全部走相对路径 API，任意 host/port 下功能完整。
- 测试结束后请关闭预览服务、删除临时库文件。
- 持久化用例通过 `kill -9` 强杀进程后以相同 `--db` 重启来验证「已应答写入不丢失」。
