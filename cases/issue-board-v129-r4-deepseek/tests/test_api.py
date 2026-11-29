#!/usr/bin/env python3
"""开发自测脚本：仅用标准库 unittest + urllib，自动拉起本应用服务子进程。

运行方式（无需手动先启动服务）：
    cd cases/issue-board-v129-r4-deepseek
    python3 -B -m unittest discover -s tests -v

脚本会在临时目录创建独立数据库、在空闲端口启动 server.py 子进程，
覆盖设计文档 §8.1 全部 16 个 API/持久化/边界用例域，并追加
Issue #134「按优先级筛选」的独立用例（单独/组合/分页/非法输入/持久化），
结束后自动清理。
"""

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_PY = os.path.join(BASE_DIR, "server.py")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

_server = None
_base_url = None
_tmpdir = None
_db_path = None
_log_path = None
_log_files = []

MAX_TITLE = 80


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _spawn_server(port):
    global _server
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    log = open(_log_path, "ab")
    _log_files.append(log)
    _server = subprocess.Popen(
        [sys.executable, "-B", SERVER_PY,
         "--host", "127.0.0.1", "--port", str(port), "--db", _db_path],
        cwd=_tmpdir, env=env, stdout=log, stderr=subprocess.STDOUT,
    )


def _wait_ready(timeout=15.0):
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        if _server.poll() is not None:
            raise RuntimeError(
                "服务进程提前退出，rc=%s，日志：\n%s"
                % (_server.returncode, _read_log())
            )
        try:
            _probe_ready()
            return
        except Exception as e:  # noqa: BLE001 - 轮询等待就绪
            last_err = e
            time.sleep(0.15)
    raise RuntimeError("服务启动超时：%s，日志：\n%s" % (last_err, _read_log()))


def _probe_ready():
    with urllib.request.urlopen(_base_url + "/api/items", timeout=2) as resp:
        if resp.status != 200:
            raise RuntimeError("status %s" % resp.status)


def _read_log():
    try:
        with open(_log_path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()[-4000:]
    except OSError:
        return "(无日志)"


def setUpModule():
    global _base_url, _tmpdir, _db_path, _log_path
    _tmpdir = tempfile.mkdtemp(prefix="issue-board-selftest-")
    _db_path = os.path.join(_tmpdir, "items.db")
    _log_path = os.path.join(_tmpdir, "server.log")
    port = _free_port()
    _base_url = "http://127.0.0.1:%d" % port
    _spawn_server(port)
    _wait_ready()


def tearDownModule():
    if _server and _server.poll() is None:
        _server.terminate()
        try:
            _server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _server.kill()
            _server.wait(timeout=5)
    for log in _log_files:
        try:
            log.close()
        except OSError:
            pass
    if _tmpdir:
        shutil.rmtree(_tmpdir, ignore_errors=True)


def restart_server():
    """终止当前服务进程并用同一 db 重新启动（重启持久化验证）。"""
    port = _free_port()
    global _base_url
    if _server and _server.poll() is None:
        _server.send_signal(signal.SIGTERM)
        _server.wait(timeout=5)
    _base_url = "http://127.0.0.1:%d" % port
    _spawn_server(port)
    _wait_ready()


def http(method, path, body=None, raw_body=None):
    """发起请求，返回 (status, payload, content_type)。4xx/5xx 不抛异常。"""
    url = _base_url + path
    data = None
    headers = {}
    if raw_body is not None:
        data = raw_body.encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            return resp.status, payload, resp.headers.get_content_type()
    except urllib.error.HTTPError as e:
        body_bytes = e.read()
        try:
            payload = json.loads(body_bytes.decode("utf-8"))
        except ValueError:
            payload = {"_raw": body_bytes.decode("utf-8", "replace")}
        return e.code, payload, e.headers.get_content_type()


def create(title, **extra):
    payload = {"title": title}
    payload.update(extra)
    return http("POST", "/api/items", payload)


def clear_items():
    """清空数据库中的所有事项，保证用例相互独立。"""
    while True:
        status, data, _ = http("GET", "/api/items?page=1&page_size=100")
        assert status == 200, data
        if data["total"] == 0:
            return
        for item in data["items"]:
            s, _, _ = http("DELETE", "/api/items/%d" % item["id"])
            assert s == 200


def assert_error(testcase, status, payload, content_type, expected_code):
    """校验统一错误结构 {"error":{"code","message"}}。"""
    testcase.assertEqual(content_type, "application/json",
                         "错误响应 Content-Type 必须是 JSON：%r" % payload)
    testcase.assertIsInstance(payload, dict)
    testcase.assertEqual(list(payload.keys()), ["error"], payload)
    error = payload["error"]
    testcase.assertEqual(set(error.keys()), {"code", "message"}, error)
    testcase.assertEqual(error["code"], expected_code, error)
    testcase.assertIsInstance(error["message"], str)
    testcase.assertTrue(error["message"].strip(), "message 必须非空且清晰")
    return error


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        clear_items()


class TestCreate(ApiTestCase):
    """§8.1 用例 1/2/3：POST 合法数据、默认值、strip 行为。"""

    def test_create_minimal_defaults(self):
        status, data, ct = create("买菜")
        self.assertEqual(status, 201)
        self.assertEqual(ct, "application/json")
        item = data["item"]
        self.assertEqual(set(item.keys()),
                         {"id", "title", "status", "priority",
                          "created_at", "updated_at"})
        self.assertIsInstance(item["id"], int)
        self.assertEqual(item["title"], "买菜")
        self.assertEqual(item["status"], "todo")
        self.assertEqual(item["priority"], "medium")
        self.assertRegex(item["created_at"], TS_RE)
        self.assertRegex(item["updated_at"], TS_RE)
        self.assertEqual(item["created_at"], item["updated_at"])

    def test_create_with_status_and_priority(self):
        status, data, _ = create("写周报", status="in_progress",
                                 priority="high")
        self.assertEqual(status, 201)
        self.assertEqual(data["item"]["status"], "in_progress")
        self.assertEqual(data["item"]["priority"], "high")
        status, data, _ = create("归档", status="done", priority="low")
        self.assertEqual(status, 201)
        self.assertEqual(data["item"]["status"], "done")
        self.assertEqual(data["item"]["priority"], "low")

    def test_create_strips_whitespace(self):
        status, data, _ = create("  \t 去银行 办卡 \n ")
        self.assertEqual(status, 201)
        self.assertEqual(data["item"]["title"], "去银行 办卡")
        # 重新读取确认入库值也是 strip 后的
        status, listing, _ = http("GET", "/api/items")
        self.assertEqual(status, 200)
        self.assertEqual(listing["items"][0]["title"], "去银行 办卡")


class TestCreateValidation(ApiTestCase):
    """§8.1 用例 4/5/6/7：标题必填、长度边界、坏 JSON、非法枚举。"""

    def test_create_empty_or_whitespace_title(self):
        for bad in ("", "   ", "\t", "\n", " \t\n "):
            with self.subTest(title=repr(bad)):
                status, payload, ct = create(bad)
                self.assertEqual(status, 400)
                error = assert_error(self, status, payload, ct,
                                     "invalid_input")
                self.assertIn("标题", error["message"])

    def test_create_title_missing_or_not_string(self):
        status, payload, ct = http("POST", "/api/items", {"status": "todo"})
        self.assertEqual(status, 400)
        assert_error(self, status, payload, ct, "invalid_input")
        status, payload, ct = http("POST", "/api/items", {"title": 123})
        self.assertEqual(status, 400)
        assert_error(self, status, payload, ct, "invalid_input")

    def test_create_title_length_boundary(self):
        title_80 = "字" * MAX_TITLE
        status, data, _ = create("  " + title_80 + "  ")
        self.assertEqual(status, 201)
        self.assertEqual(len(data["item"]["title"]), MAX_TITLE)
        status, payload, ct = create("字" * (MAX_TITLE + 1))
        self.assertEqual(status, 400)
        error = assert_error(self, status, payload, ct, "invalid_input")
        self.assertIn("80", error["message"])

    def test_create_bad_json_body(self):
        for raw in ("{not json", '{"title": ', "[1,2]", '"str"', ""):
            with self.subTest(raw=repr(raw)):
                status, payload, ct = http("POST", "/api/items",
                                           raw_body=raw)
                self.assertEqual(status, 400)
                assert_error(self, status, payload, ct, "invalid_input")

    def test_create_invalid_enums(self):
        status, payload, ct = create("x", status="xxx")
        self.assertEqual(status, 400)
        error = assert_error(self, status, payload, ct, "invalid_input")
        for legal in ("todo", "in_progress", "done"):
            self.assertIn(legal, error["message"])
        status, payload, ct = create("x", priority="urgent")
        self.assertEqual(status, 400)
        error = assert_error(self, status, payload, ct, "invalid_input")
        for legal in ("high", "medium", "low"):
            self.assertIn(legal, error["message"])

    def test_create_unknown_fields_ignored(self):
        status, data, _ = http("POST", "/api/items",
                               {"title": "带未知字段", "color": "red"})
        self.assertEqual(status, 201)
        self.assertEqual(data["item"]["title"], "带未知字段")


class TestUpdate(ApiTestCase):
    """§8.1 用例 8/9/10：PUT 部分更新、404、非法 id、非法值、校验顺序。"""

    def test_put_partial_update(self):
        _, created, _ = create("原任务", status="todo", priority="low")
        item_id = created["item"]["id"]
        time.sleep(1.1)  # 时间戳为秒级，确保可观察 updated_at 刷新
        status, data, _ = http("PUT", "/api/items/%d" % item_id,
                               {"status": "done"})
        self.assertEqual(status, 200)
        updated = data["item"]
        self.assertEqual(updated["id"], item_id)
        self.assertEqual(updated["title"], "原任务")        # 未提交字段不变
        self.assertEqual(updated["priority"], "low")        # 未提交字段不变
        self.assertEqual(updated["status"], "done")
        self.assertEqual(updated["created_at"],
                         created["item"]["created_at"])     # created_at 不变
        self.assertNotEqual(updated["updated_at"],
                            created["item"]["updated_at"])  # updated_at 已刷新
        self.assertRegex(updated["updated_at"], TS_RE)

    def test_put_not_found(self):
        status, payload, ct = http("PUT", "/api/items/999999",
                                   {"title": "幽灵"})
        self.assertEqual(status, 404)
        error = assert_error(self, status, payload, ct, "not_found")
        self.assertIn("999999", error["message"])

    def test_put_invalid_id_format(self):
        for bad_id in ("abc", "0", "-1", "1.5", "1a", "%20"):
            with self.subTest(bad_id=bad_id):
                status, payload, ct = http("PUT", "/api/items/" + bad_id,
                                           {"title": "x"})
                self.assertEqual(status, 400)
                assert_error(self, status, payload, ct, "invalid_input")

    def test_put_invalid_values(self):
        _, created, _ = create("待编辑")
        item_id = created["item"]["id"]
        base = "/api/items/%d" % item_id
        for body in ({"title": "   "}, {"title": 5}, {"status": "nope"},
                     {"priority": "nope"}, {}):
            with self.subTest(body=body):
                status, payload, ct = http("PUT", base, body)
                self.assertEqual(status, 400)
                assert_error(self, status, payload, ct, "invalid_input")
        status, payload, ct = http("PUT", base, raw_body="broken{")
        self.assertEqual(status, 400)
        assert_error(self, status, payload, ct, "invalid_input")

    def test_put_validation_before_not_found(self):
        """非法值 + 不存在 id 同时出现 → 先 400 后 404（确定性约定）。"""
        status, payload, ct = http("PUT", "/api/items/999999",
                                   {"title": ""})
        self.assertEqual(status, 400)
        assert_error(self, status, payload, ct, "invalid_input")

    def test_put_unknown_fields_only_is_400(self):
        _, created, _ = create("待编辑2")
        status, payload, ct = http(
            "PUT", "/api/items/%d" % created["item"]["id"],
            {"color": "red"})
        self.assertEqual(status, 400)
        assert_error(self, status, payload, ct, "invalid_input")


class TestDelete(ApiTestCase):
    """§8.1 用例 11：DELETE 成功 / 重复删除 404 / 列表联动。"""

    def test_delete_flow(self):
        _, created, _ = create("将被删除")
        item_id = created["item"]["id"]
        status, data, ct = http("DELETE", "/api/items/%d" % item_id)
        self.assertEqual(status, 200)
        self.assertEqual(ct, "application/json")
        self.assertEqual(data, {"ok": True, "id": item_id})

        status, payload, ct = http("DELETE", "/api/items/%d" % item_id)
        self.assertEqual(status, 404)
        error = assert_error(self, status, payload, ct, "not_found")
        self.assertIn(str(item_id), error["message"])

        status, listing, _ = http("GET", "/api/items")
        self.assertEqual(status, 200)
        self.assertEqual(listing["total"], 0)
        self.assertNotIn(item_id, [i["id"] for i in listing["items"]])

    def test_delete_invalid_id_and_not_found(self):
        status, payload, ct = http("DELETE", "/api/items/abc")
        self.assertEqual(status, 400)
        assert_error(self, status, payload, ct, "invalid_input")
        status, payload, ct = http("DELETE", "/api/items/123456")
        self.assertEqual(status, 404)
        assert_error(self, status, payload, ct, "not_found")


class TestListPagination(ApiTestCase):
    """§8.1 用例 12/13：分页正确性、排序、越界与非法参数。"""

    def test_pagination_order_and_completeness(self):
        created_ids = []
        for i in range(1, 26):  # 25 条 → 3 页（page_size=10）
            status, data, _ = create("分页测试 %02d" % i)
            self.assertEqual(status, 201)
            created_ids.append(data["item"]["id"])

        status, page1, _ = http("GET", "/api/items?page=1&page_size=10")
        self.assertEqual(status, 200)
        self.assertEqual(page1["total"], 25)
        self.assertEqual(page1["total_pages"], 3)
        self.assertEqual(page1["page"], 1)
        self.assertEqual(page1["page_size"], 10)
        self.assertEqual(len(page1["items"]), 10)

        seen = [i["id"] for i in page1["items"]]
        for page_no in (2, 3):
            status, page_n, _ = http(
                "GET", "/api/items?page=%d&page_size=10" % page_no)
            self.assertEqual(status, 200)
            seen.extend(i["id"] for i in page_n["items"])
        self.assertEqual(len(seen), 25)
        self.assertEqual(len(set(seen)), 25, "翻页不得重复")
        self.assertEqual(set(seen), set(created_ids), "翻页不得遗漏")
        # 排序 created_at DESC, id DESC：顺序创建下等价于 id 严格降序
        self.assertEqual(seen, sorted(created_ids, reverse=True))
        # 每页内部同样满足排序约定
        for item_prev, item_next in zip(page1["items"],
                                        page1["items"][1:]):
            key_prev = (item_prev["created_at"], item_prev["id"])
            key_next = (item_next["created_at"], item_next["id"])
            self.assertGreaterEqual(key_prev, key_next)

    def test_pagination_out_of_range_returns_empty(self):
        for i in range(3):
            create("占位 %d" % i)
        status, data, _ = http("GET", "/api/items?page=99&page_size=10")
        self.assertEqual(status, 200, "page 超末页不是错误")
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["total_pages"], 1)
        self.assertEqual(data["page"], 99)

    def test_pagination_invalid_params(self):
        for qs in ("page=0", "page=-1", "page=abc", "page=1.5",
                   "page_size=0", "page_size=101", "page_size=abc",
                   "page_size=-5"):
            with self.subTest(qs=qs):
                status, payload, ct = http("GET", "/api/items?" + qs)
                self.assertEqual(status, 400)
                assert_error(self, status, payload, ct, "invalid_input")

    def test_defaults(self):
        for i in range(12):
            create("默认分页 %02d" % i)
        status, data, _ = http("GET", "/api/items")
        self.assertEqual(status, 200)
        self.assertEqual(data["page"], 1)
        self.assertEqual(data["page_size"], 10)
        self.assertEqual(len(data["items"]), 10)
        self.assertEqual(data["total"], 12)
        self.assertEqual(data["total_pages"], 2)


class TestFilterSearch(ApiTestCase):
    """§8.1 用例 14：状态筛选、关键词搜索、组合、大小写与通配符字面量。"""

    def _seed(self):
        create("Learn Python", status="todo", priority="high")
        create("learn guitar", status="in_progress", priority="medium")
        create("买 ABC 牛奶", status="todo", priority="low")
        create("100% completed", status="done", priority="high")
        create("100x done", status="done", priority="low")
        create("a_b 下划线", status="todo", priority="medium")
        create("aXb 对照", status="todo", priority="medium")

    def test_status_filter(self):
        self._seed()
        status, data, _ = http("GET", "/api/items?status=todo")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 4)
        self.assertTrue(all(i["status"] == "todo" for i in data["items"]))
        status, data, _ = http("GET", "/api/items?status=done")
        self.assertEqual(data["total"], 2)
        status, payload, ct = http("GET", "/api/items?status=nope")
        self.assertEqual(status, 400)
        assert_error(self, status, payload, ct, "invalid_input")

    def test_keyword_search_case_insensitive(self):
        self._seed()
        status, data, _ = http("GET", "/api/items?q=abc")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["title"], "买 ABC 牛奶")
        status, data, _ = http("GET", "/api/items?q=LEARN")
        self.assertEqual(data["total"], 2)

    def test_search_no_match_returns_empty_200(self):
        self._seed()
        q = urllib.parse.quote("不存在的关键词zzz", safe="")
        status, data, _ = http("GET", "/api/items?q=" + q)
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["total_pages"], 1)

    def test_search_wildcards_are_literal(self):
        self._seed()
        status, data, _ = http("GET", "/api/items?q=" +
                               urllib.parse.quote("%", safe=""))
        self.assertEqual(status, 200)
        self.assertEqual([i["title"] for i in data["items"]],
                         ["100% completed"], "% 必须按字面量匹配")
        status, data, _ = http("GET", "/api/items?q=" +
                               urllib.parse.quote("_", safe=""))
        self.assertEqual([i["title"] for i in data["items"]],
                         ["a_b 下划线"], "_ 必须按字面量匹配")

    def test_filter_and_search_and_paging_combined(self):
        for i in range(15):
            create("组合 todo %02d" % i, status="todo")
        for i in range(5):
            create("组合 done %02d" % i, status="done")
        status, data, _ = http(
            "GET",
            "/api/items?status=todo&q=" + urllib.parse.quote("组合")
            + "&page=2&page_size=6")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 15)
        self.assertEqual(data["total_pages"], 3)
        self.assertEqual(len(data["items"]), 6)
        self.assertTrue(all(i["status"] == "todo" for i in data["items"]))
        self.assertTrue(all("组合" in i["title"] for i in data["items"]))

    def test_empty_db_listing(self):
        status, data, _ = http("GET", "/api/items")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["total_pages"], 1)


class TestPersistence(unittest.TestCase):
    """§8.1 用例 15：重启持久化（杀进程 → 同一 db 重启 → 数据完整）。"""

    def test_data_survives_restart(self):
        clear_items()
        created = []
        for title, st, pr in (("持久化A", "todo", "high"),
                              ("持久化B", "in_progress", "medium"),
                              ("持久化C", "done", "low")):
            status, data, _ = create(title, status=st, priority=pr)
            self.assertEqual(status, 201)
            created.append(data["item"])

        restart_server()

        status, listing, _ = http("GET", "/api/items?page_size=100")
        self.assertEqual(status, 200)
        self.assertEqual(listing["total"], 3)
        by_id = {i["id"]: i for i in listing["items"]}
        for original in created:
            after = by_id.get(original["id"])
            self.assertIsNotNone(after, "重启后 id=%s 丢失" % original["id"])
            self.assertEqual(after, original,
                             "重启后字段值必须完全一致（含时间戳）")
        clear_items()


class TestErrorConsistency(ApiTestCase):
    """§8.1 用例 16 + B4/B5：错误结构一致性、未知路径 404、方法 405。"""

    def test_error_structure_consistency(self):
        samples = [
            ("POST", "/api/items", {"title": ""}),
            ("PUT", "/api/items/777777", {"title": "x"}),
            ("DELETE", "/api/items/777777", None),
            ("GET", "/api/items?page=0", None),
        ]
        for method, path, body in samples:
            with self.subTest(method=method, path=path):
                status, payload, ct = http(method, path, body)
                self.assertGreaterEqual(status, 400)
                assert_error(self, status, payload, ct, payload["error"]["code"])

    def test_unknown_api_path_404(self):
        for path in ("/api/nope", "/api/items/1/extra", "/api/"):
            with self.subTest(path=path):
                status, payload, ct = http("GET", path)
                self.assertEqual(status, 404, "GET %s" % path)
                assert_error(self, status, payload, ct, "not_found")

    def test_method_not_allowed(self):
        _, created, _ = create("方法测试")
        item_id = created["item"]["id"]
        status, payload, ct = http("POST", "/api/items/%d" % item_id, {})
        self.assertEqual(status, 405)
        assert_error(self, status, payload, ct, "method_not_allowed")
        status, payload, ct = http("GET", "/api/items/%d" % item_id)
        self.assertEqual(status, 405)
        assert_error(self, status, payload, ct, "method_not_allowed")


class TestStaticFrontend(ApiTestCase):
    """§3.6：静态前端路由与 MIME。"""

    def test_index_and_assets(self):
        with urllib.request.urlopen(_base_url + "/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("text/html", resp.headers.get("Content-Type"))
        self.assertIn('<meta name="viewport"', html)
        self.assertIn("事项管理", html)
        for asset, mime in (("/style.css", "text/css"),
                            ("/app.js", "javascript")):
            with urllib.request.urlopen(_base_url + asset,
                                        timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn(mime, resp.headers.get("Content-Type"))
                resp.read()

    def test_static_missing_file_404(self):
        request = urllib.request.Request(_base_url + "/no-such-file.html")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 404)


class TestPriorityFilter(ApiTestCase):
    """Issue #134 追加：按优先级筛选正确性、默认行为、与状态/关键词/分页组合。"""

    def _seed(self):
        create("high 待办 A", status="todo", priority="high")
        create("high 完成 B", status="done", priority="high")
        create("medium 待办 C", status="todo", priority="medium")
        create("low 进行中 D", status="in_progress", priority="low")
        create("100% high 报告", status="todo", priority="high")
        create("a_b low 笔记", status="todo", priority="low")
        create("LOWCAP low 项目", status="done", priority="low")

    def test_priority_filter_single(self):
        self._seed()
        for pr, expect_total in (("high", 3), ("medium", 1), ("low", 3)):
            with self.subTest(priority=pr):
                status, data, ct = http("GET", "/api/items?priority=" + pr)
                self.assertEqual(status, 200)
                self.assertEqual(ct, "application/json")
                self.assertEqual(data["total"], expect_total)
                self.assertTrue(all(i["priority"] == pr
                                    for i in data["items"]))

    def test_priority_default_and_empty_show_all(self):
        self._seed()
        for qs in ("", "?priority=", "?page=1&page_size=10&priority="):
            with self.subTest(qs=qs):
                status, data, _ = http("GET", "/api/items" + qs)
                self.assertEqual(status, 200)
                self.assertEqual(data["total"], 7)
                self.assertEqual(
                    set(data.keys()),
                    {"items", "page", "page_size", "total", "total_pages"})

    def test_priority_repeated_param_takes_first(self):
        self._seed()
        status, data, _ = http(
            "GET", "/api/items?priority=high&priority=low")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 3)
        self.assertTrue(all(i["priority"] == "high" for i in data["items"]))

    def test_priority_no_match_returns_empty(self):
        self._seed()
        q = urllib.parse.quote("不存在关键词zzz", safe="")
        status, data, _ = http("GET", "/api/items?priority=high&q=" + q)
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["total_pages"], 1)

    def test_priority_and_status_combined(self):
        self._seed()
        status, data, _ = http("GET", "/api/items?priority=high&status=todo")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 2)
        self.assertTrue(all(i["priority"] == "high" and i["status"] == "todo"
                            for i in data["items"]))
        status, data, _ = http("GET", "/api/items?priority=low&status=done")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["title"], "LOWCAP low 项目")
        status, data, _ = http("GET", "/api/items?priority=medium&status=done")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["total_pages"], 1)

    def test_priority_and_keyword_combined(self):
        self._seed()
        status, data, _ = http(
            "GET", "/api/items?priority=high&q="
            + urllib.parse.quote("待办", safe=""))
        self.assertEqual(status, 200)
        self.assertEqual([i["title"] for i in data["items"]], ["high 待办 A"])
        # 关键词大小写不敏感，与优先级 AND 组合
        for q in ("LOWCAP", "lowcap"):
            with self.subTest(q=q):
                status, data, _ = http(
                    "GET", "/api/items?priority=low&q=" + q)
                self.assertEqual(status, 200)
                self.assertEqual([i["title"] for i in data["items"]],
                                 ["LOWCAP low 项目"])
        # % _ 在组合筛选中仍按字面量匹配
        status, data, _ = http(
            "GET", "/api/items?priority=high&q="
            + urllib.parse.quote("%", safe=""))
        self.assertEqual(status, 200)
        self.assertEqual([i["title"] for i in data["items"]],
                         ["100% high 报告"])
        status, data, _ = http(
            "GET", "/api/items?priority=low&q="
            + urllib.parse.quote("_", safe=""))
        self.assertEqual(status, 200)
        self.assertEqual([i["title"] for i in data["items"]], ["a_b low 笔记"])

    def test_priority_full_combination_with_paging(self):
        # 12 条 high/todo 跨页数据 + 3 条 low 干扰项 → page_size=5 共 3 页
        created_ids = []
        for i in range(1, 13):
            status, data, _ = create("组合 high %02d" % i, status="todo",
                                     priority="high")
            self.assertEqual(status, 201)
            created_ids.append(data["item"]["id"])
        for i in range(3):
            create("组合 low %02d" % i, status="todo", priority="low")

        seen = []
        for page_no in (1, 2, 3):
            status, data, _ = http(
                "GET",
                "/api/items?priority=high&status=todo&q="
                + urllib.parse.quote("组合")
                + "&page=%d&page_size=5" % page_no)
            self.assertEqual(status, 200)
            self.assertEqual(data["total"], 12)
            self.assertEqual(data["total_pages"], 3)
            self.assertEqual(len(data["items"]), 5 if page_no < 3 else 2)
            for item in data["items"]:
                self.assertEqual(item["priority"], "high")
                self.assertEqual(item["status"], "todo")
                self.assertIn("组合", item["title"])
            seen.extend(i["id"] for i in data["items"])
        self.assertEqual(len(seen), 12)
        self.assertEqual(len(set(seen)), 12, "翻页不得重复")
        self.assertEqual(set(seen), set(created_ids), "翻页不得遗漏")
        # 排序仍固定 created_at DESC, id DESC（顺序创建下等价于 id 严格降序）
        self.assertEqual(seen, sorted(created_ids, reverse=True))

        # 筛选后 page 超末页 → 200 空列表（与既有分页边界语义一致）
        status, data, _ = http(
            "GET", "/api/items?priority=high&page=99&page_size=5")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 12)
        self.assertEqual(data["total_pages"], 3)
        self.assertEqual(data["page"], 99)


class TestPriorityInvalidInput(ApiTestCase):
    """Issue #134 追加：后端验证无效优先级值 → 400 invalid_input。"""

    def test_invalid_priority_values_400(self):
        for bad in ("urgent", "HIGH", "High", "1", "high,low", " high",
                    "high ", "todo", "null"):
            with self.subTest(bad=repr(bad)):
                status, payload, ct = http(
                    "GET", "/api/items?priority="
                    + urllib.parse.quote(bad, safe=""))
                self.assertEqual(status, 400)
                error = assert_error(self, status, payload, ct,
                                     "invalid_input")
                for legal in ("high", "medium", "low"):
                    self.assertIn(legal, error["message"])

    def test_invalid_priority_with_other_invalid_params(self):
        create("占位", priority="high")
        for qs in ("priority=urgent&page=0", "priority=urgent&page_size=101",
                   "priority=urgent&status=nope",
                   "status=nope&priority=urgent"):
            with self.subTest(qs=qs):
                status, payload, ct = http("GET", "/api/items?" + qs)
                self.assertEqual(status, 400,
                                 "非法参数并存必须仍为 400，而非 500")
                assert_error(self, status, payload, ct, "invalid_input")

    def test_invalid_priority_on_empty_db(self):
        status, payload, ct = http("GET", "/api/items?priority=urgent")
        self.assertEqual(status, 400, "校验先于查询，空库同样 400")
        assert_error(self, status, payload, ct, "invalid_input")


class TestPriorityPersistence(unittest.TestCase):
    """Issue #134 追加：SIGTERM 重启后优先级筛选结果保持一致（SQLite 持久化）。"""

    def test_priority_filter_survives_restart(self):
        clear_items()
        expected = {"high": set(), "medium": set(), "low": set()}
        for title, st, pr in (("持久化 high 甲", "todo", "high"),
                              ("持久化 high 乙", "done", "high"),
                              ("持久化 medium 丙", "in_progress", "medium"),
                              ("持久化 low 丁", "todo", "low")):
            status, data, _ = create(title, status=st, priority=pr)
            self.assertEqual(status, 201)
            expected[pr].add(data["item"]["id"])

        before = {}
        for pr in ("high", "medium", "low"):
            status, data, _ = http("GET", "/api/items?priority=" + pr)
            self.assertEqual(status, 200)
            self.assertEqual({i["id"] for i in data["items"]}, expected[pr])
            before[pr] = [(i["id"], i["title"], i["status"], i["priority"],
                           i["created_at"], i["updated_at"])
                          for i in data["items"]]

        restart_server()

        for pr in ("high", "medium", "low"):
            status, data, _ = http("GET", "/api/items?priority=" + pr)
            self.assertEqual(status, 200)
            after = [(i["id"], i["title"], i["status"], i["priority"],
                      i["created_at"], i["updated_at"])
                     for i in data["items"]]
            self.assertEqual(after, before[pr],
                             "重启后 priority=%s 筛选结果不一致" % pr)
        clear_items()


if __name__ == "__main__":
    unittest.main(verbosity=2)
