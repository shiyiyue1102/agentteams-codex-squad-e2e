#!/usr/bin/env python3
"""Issue #138 新增独立测试：按优先级筛选（组合 / 非法输入 / 持久化 / 静态断言）。

与 tests/test_api.py 互补：后者是基线 33 项回归用例（断言与基线一致，不修改），
本文件只覆盖本轮新增的「优先级筛选」契约。

运行方式（无需手动先启动服务）：
    cd cases/issue-board-v129-r4-codex
    python3 -B -m unittest discover -s tests -v

本模块与 test_api 各自在临时目录建独立数据库、在空闲端口拉起独立 server.py
子进程，互不干扰，结束后自动清理。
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
INDEX_HTML = os.path.join(BASE_DIR, "static", "index.html")
APP_JS = os.path.join(BASE_DIR, "static", "app.js")

VALID_PRIORITY = ("high", "medium", "low")
PRIORITY_ERROR_MESSAGE = "priority 取值必须是 high / medium / low 之一"
LIST_KEYS = {"items", "page", "page_size", "total", "total_pages"}

_server = None
_base_url = None
_tmpdir = None
_db_path = None
_log_path = None
_log_files = []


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
    _tmpdir = tempfile.mkdtemp(prefix="issue-board-priority-selftest-")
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


def http(method, path, body=None):
    """发起请求，返回 (status, payload, content_type)。4xx/5xx 不抛异常。"""
    url = _base_url + path
    data = None
    headers = {}
    if body is not None:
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


def fetch_text(path):
    with urllib.request.urlopen(_base_url + path, timeout=5) as resp:
        return resp.status, resp.read().decode("utf-8")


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


def listing(query=""):
    status, data, content_type = http("GET", "/api/items" + query)
    return status, data, content_type


def ids(payload):
    return [item["id"] for item in payload["items"]]


def ids_of(items):
    return [item["id"] for item in items]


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


def assert_sorted_desc(testcase, items):
    """断言列表按 created_at DESC, id DESC 排序。"""
    keys = [(item["created_at"], item["id"]) for item in items]
    testcase.assertEqual(keys, sorted(keys, reverse=True),
                         "排序必须是 created_at DESC, id DESC")


class PriorityTestCase(unittest.TestCase):
    def setUp(self):
        clear_items()

    def seed_mixed(self):
        """混合优先级种子：high 3 / medium 4 / low 2，共 9 条。"""
        specs = (
            ("高优先级-1", "todo", "high"),
            ("高优先级-2", "in_progress", "high"),
            ("高优先级-3", "done", "high"),
            ("中优先级-1", "todo", "medium"),
            ("中优先级-2", "in_progress", "medium"),
            ("中优先级-3", "done", "medium"),
            ("中优先级-4", "todo", "medium"),
            ("低优先级-1", "todo", "low"),
            ("低优先级-2", "done", "low"),
        )
        created = []
        for title, status, priority in specs:
            s, data, _ = create(title, status=status, priority=priority)
            self.assertEqual(s, 201, data)
            created.append(data["item"])
        return created


class TestPriorityFilterBasic(PriorityTestCase):
    """A1/A2/A3/A4/A12/A13：单值筛选、默认与空值语义、边界与联动。"""

    def test_priority_high_filter(self):
        """A1：?priority=high 只返回 high，total 为筛选后计数。"""
        self.seed_mixed()
        status, data, _ = listing("?priority=high")
        self.assertEqual(status, 200)
        self.assertEqual(set(data.keys()), LIST_KEYS, "响应键集合不得变化")
        self.assertEqual(data["total"], 3)
        self.assertEqual(len(data["items"]), 3)
        for item in data["items"]:
            self.assertEqual(item["priority"], "high")

    def test_each_priority_value_filters_exclusively(self):
        """A2：三值分别单筛，计数正确且互斥，三者之和等于全量 total。"""
        self.seed_mixed()
        expected = {"high": 3, "medium": 4, "low": 2}
        seen = {}
        for value in VALID_PRIORITY:
            with self.subTest(priority=value):
                status, data, _ = listing("?priority=%s" % value)
                self.assertEqual(status, 200)
                self.assertEqual(data["total"], expected[value])
                for item in data["items"]:
                    self.assertEqual(item["priority"], value)
                seen[value] = set(ids(data))
        self.assertEqual(seen["high"] & seen["medium"], set())
        self.assertEqual(seen["high"] & seen["low"], set())
        self.assertEqual(seen["medium"] & seen["low"], set())
        status, all_data, _ = listing("?page_size=100")
        self.assertEqual(status, 200)
        self.assertEqual(sum(len(v) for v in seen.values()), all_data["total"])
        self.assertEqual(seen["high"] | seen["medium"] | seen["low"],
                         set(ids(all_data)))

    def test_empty_priority_value_equals_omitted(self):
        """A3：?priority=（空值）与不带该参数结果完全一致（展示全部）。"""
        self.seed_mixed()
        s_default, d_default, _ = listing("")
        s_blank, d_blank, _ = listing("?priority=")
        self.assertEqual(s_default, 200)
        self.assertEqual(s_blank, 200)
        self.assertEqual(d_blank, d_default, "空值必须等同缺省")
        self.assertEqual(d_blank["total"], 9)

    def test_default_shows_all(self):
        """A4：默认无 priority 参数 → 全量，page/page_size 默认不变。"""
        self.seed_mixed()
        status, data, _ = listing("")
        self.assertEqual(status, 200)
        self.assertEqual(set(data.keys()), LIST_KEYS)
        self.assertEqual(data["total"], 9)
        self.assertEqual(data["page"], 1)
        self.assertEqual(data["page_size"], 10)
        self.assertEqual(data["total_pages"], 1)

    def test_empty_database_with_priority_filter(self):
        """A12：空库 + ?priority=high → 200 空列表，total_pages=1。"""
        status, data, _ = listing("?priority=high")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["total_pages"], 1)

    def test_filter_after_deleting_all_matching(self):
        """A13：删除全部 high 项后再筛 high → total=0，且与全量联动。"""
        created = self.seed_mixed()
        for item in created:
            if item["priority"] == "high":
                s, _, _ = http("DELETE", "/api/items/%d" % item["id"])
                self.assertEqual(s, 200)
        status, data, _ = listing("?priority=high")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 0)
        s_all, d_all, _ = listing("")
        self.assertEqual(s_all, 200)
        self.assertEqual(d_all["total"], 6)


class TestPriorityCombination(PriorityTestCase):
    """A5/A6/A7/A8/A16：与 status、q、分页的 AND 组合与重复参数。"""

    def test_priority_and_status_are_anded(self):
        """A5：?priority=high&status=todo 为 AND 语义。"""
        self.seed_mixed()
        status, data, _ = listing("?priority=high&status=todo")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)
        for item in data["items"]:
            self.assertEqual(item["priority"], "high")
            self.assertEqual(item["status"], "todo")
        s_rev, d_rev, _ = listing("?status=todo&priority=high")
        self.assertEqual(s_rev, 200)
        self.assertEqual(d_rev, data, "参数顺序不得影响结果")

    def test_priority_and_keyword_are_anded(self):
        """A6：?priority=X&q=Y 为 AND，且 q 既有语义不受影响。"""
        create("Learn Python", status="todo", priority="high")
        create("learn guitar", status="todo", priority="low")
        create("100% completed", status="done", priority="high")
        create("100x done", status="done", priority="high")
        create("a_b 下划线", status="todo", priority="high")
        create("aXb 对照", status="todo", priority="low")
        cases = (
            ("?priority=high&q=learn", 1, "大小写不敏感子串"),
            ("?priority=low&q=learn", 1, "大小写不敏感子串（low）"),
            ("?priority=high&q=" + urllib.parse.quote("100%", safe=""), 1,
             "% 必须按字面量匹配"),
            ("?priority=high&q=" + urllib.parse.quote("100x", safe=""), 1,
             "100x 只命中自身"),
            ("?priority=high&q=" + urllib.parse.quote("a_b", safe=""), 1,
             "_ 必须按字面量匹配"),
            ("?priority=low&q=" + urllib.parse.quote("a_b", safe=""), 0,
             "aXb 不得被 _ 通配命中"),
        )
        for query, expected_total, note in cases:
            with self.subTest(query=query, note=note):
                status, data, _ = listing(query)
                self.assertEqual(status, 200)
                self.assertEqual(data["total"], expected_total, note)

    def seed_bulk(self):
        """四维组合种子：20 条命中 + 3 条噪声。返回命中项 id 集合。"""
        matched = set()
        for i in range(1, 21):
            s, data, _ = create("组合任务%02d" % i, status="todo",
                                priority="medium")
            self.assertEqual(s, 201, data)
            matched.add(data["item"]["id"])
        for title, st, pr in (("组合噪声-high", "todo", "high"),
                              ("组合噪声-done", "done", "medium"),
                              ("无关键词-medium", "todo", "medium")):
            s, _, _ = create(title, status=st, priority=pr)
            self.assertEqual(s, 201)
        return matched

    def test_four_way_combination_pagination(self):
        """A7：priority+status+q+page/page_size 四维组合逐页不重不漏。"""
        matched = self.seed_bulk()
        base = ("?priority=medium&status=todo&q="
                + urllib.parse.quote("组合", safe=""))
        status, first, _ = listing(base + "&page=1&page_size=6")
        self.assertEqual(status, 200)
        self.assertEqual(first["total"], 20)
        self.assertEqual(first["total_pages"], 4)
        self.assertEqual(first["page"], 1)
        self.assertEqual(first["page_size"], 6)

        collected = []
        for page in range(1, first["total_pages"] + 1):
            s, data, _ = listing(base + "&page=%d&page_size=6" % page)
            self.assertEqual(s, 200)
            self.assertEqual(data["page"], page)
            self.assertEqual(data["total"], 20)
            self.assertEqual(data["total_pages"], 4)
            self.assertLessEqual(len(data["items"]), 6)
            for item in data["items"]:
                self.assertEqual(item["priority"], "medium")
                self.assertEqual(item["status"], "todo")
                self.assertIn("组合", item["title"])
            assert_sorted_desc(self, data["items"])
            collected.extend(data["items"])

        self.assertEqual(len(collected), 20, "逐页遍历必须不重不漏")
        self.assertEqual(len(set(ids_of(collected))), 20, "不得出现重复项")
        self.assertEqual(set(ids_of(collected)), matched)
        assert_sorted_desc(self, collected)

        s_all, all_data, _ = listing(base + "&page_size=100")
        self.assertEqual(s_all, 200)
        self.assertEqual([i["id"] for i in all_data["items"]],
                         [i["id"] for i in collected],
                         "分页拼接结果必须与单页全量结果顺序一致")

    def test_page_beyond_last_under_combination(self):
        """A8：组合筛选下 page 超末页 → 200 空列表，total 为筛选后值。"""
        self.seed_bulk()
        query = ("?priority=medium&status=todo&q="
                 + urllib.parse.quote("组合", safe="") + "&page=99&page_size=6")
        status, data, _ = listing(query)
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["page"], 99, "page 必须如实回显")
        self.assertEqual(data["total"], 20)
        self.assertEqual(data["total_pages"], 4)

    def test_repeated_priority_param_takes_first(self):
        """A16：?priority=high&priority=low 取第一个值 high。"""
        self.seed_mixed()
        status, data, _ = listing("?priority=high&priority=low")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 3)
        for item in data["items"]:
            self.assertEqual(item["priority"], "high")
        s_single, d_single, _ = listing("?priority=high")
        self.assertEqual(s_single, 200)
        self.assertEqual(data, d_single)


class TestPriorityInvalidInput(PriorityTestCase):
    """A9/A10/A11：非法值、校验顺序与无副作用。"""

    INVALID_SAMPLES = (
        "nope", "HIGH", "High", " high", "p1", "1", "*", "%",
        "high,low", "null", "高",
    )

    def test_invalid_priority_values_rejected(self):
        """A9：全部非法样本 → 400 invalid_input + 逐字 message。"""
        self.seed_mixed()
        for raw in self.INVALID_SAMPLES:
            query = "?priority=" + urllib.parse.quote(raw, safe="")
            with self.subTest(priority=raw):
                status, payload, content_type = http("GET", "/api/items" + query)
                self.assertEqual(status, 400)
                error = assert_error(self, status, payload, content_type,
                                     "invalid_input")
                self.assertEqual(error["message"], PRIORITY_ERROR_MESSAGE)

    def test_invalid_priority_rejected_for_head_and_detail_routes(self):
        """A9 补充：HEAD /api/items 走同一校验；非法值不影响其他错误码集合。"""
        self.seed_mixed()
        request = urllib.request.Request(
            _base_url + "/api/items?priority=nope", method="HEAD")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 400)
        status, payload, content_type = http("GET", "/api/items?priority=nope")
        error = assert_error(self, status, payload, content_type,
                             "invalid_input")
        self.assertEqual(error["code"], "invalid_input")

    def test_validation_order(self):
        """A10：校验顺序固定为 status → priority → page → page_size。"""
        self.seed_mixed()
        cases = (
            ("?priority=nope&page=0", "priority", PRIORITY_ERROR_MESSAGE),
            ("?status=nope&priority=nope", "status",
             "status 取值必须是 todo / in_progress / done 之一"),
            ("?priority=nope&page_size=101", "priority",
             PRIORITY_ERROR_MESSAGE),
            ("?priority=high&page=0", "page", "page 必须是 ≥ 1 的整数"),
            ("?priority=high&page_size=101", "page_size",
             "page_size 必须是 1..100 的整数"),
        )
        for query, expected_field, expected_message in cases:
            with self.subTest(query=query):
                status, payload, content_type = http("GET", "/api/items" + query)
                self.assertEqual(status, 400)
                error = assert_error(self, status, payload, content_type,
                                     "invalid_input")
                self.assertEqual(error["message"], expected_message)
                self.assertTrue(error["message"].startswith(expected_field),
                                "应先报 %s 的错误：%r"
                                % (expected_field, error["message"]))

    def test_invalid_priority_has_no_side_effect(self):
        """A11：非法 priority 不触库、无副作用。"""
        self.seed_mixed()
        s_before, d_before, _ = listing("?page_size=100")
        self.assertEqual(s_before, 200)
        for raw in ("nope", "HIGH", "高"):
            query = "?priority=" + urllib.parse.quote(raw, safe="")
            status, payload, content_type = http("GET", "/api/items" + query)
            self.assertEqual(status, 400)
            assert_error(self, status, payload, content_type, "invalid_input")
        s_after, d_after, _ = listing("?page_size=100")
        self.assertEqual(s_after, 200)
        self.assertEqual(d_after, d_before, "非法请求不得改变数据")
        self.assertEqual(d_after["total"], 9)


class TestPriorityPersistenceAndMutation(PriorityTestCase):
    """A14/A15：重启持久化 + 优先级筛选、PUT 改优先级后立即生效。"""

    def test_filters_survive_restart(self):
        """A14：SIGTERM + 同库重启后，全量与各优先级筛选结果逐字段一致。"""
        self.seed_mixed()
        before = {}
        status, all_data, _ = listing("?page_size=100")
        self.assertEqual(status, 200)
        before["all"] = all_data
        for value in VALID_PRIORITY:
            s, data, _ = listing("?priority=%s&page_size=100" % value)
            self.assertEqual(s, 200)
            before[value] = data

        restart_server()

        status, after_all, _ = listing("?page_size=100")
        self.assertEqual(status, 200)
        self.assertEqual(after_all, before["all"],
                         "重启后全量列表必须逐字段一致（含 id 与时间戳）")
        for value in VALID_PRIORITY:
            s, data, _ = listing("?priority=%s&page_size=100" % value)
            self.assertEqual(s, 200)
            self.assertEqual(data, before[value],
                             "重启后 priority=%s 筛选结果必须一致" % value)
            for item in data["items"]:
                self.assertEqual(item["priority"], value)
        clear_items()

    def test_priority_update_reflected_immediately(self):
        """A15：PUT 改优先级后，后续筛选立即反映新值。"""
        s, data, _ = create("待改优先级", status="todo", priority="high")
        self.assertEqual(s, 201, data)
        item_id = data["item"]["id"]
        s, d, _ = create("保持 low", status="todo", priority="low")
        self.assertEqual(s, 201, d)

        status, high_before, _ = listing("?priority=high")
        self.assertEqual(status, 200)
        self.assertEqual(high_before["total"], 1)
        self.assertEqual(ids(high_before), [item_id])

        s_put, put_data, _ = http("PUT", "/api/items/%d" % item_id,
                                  {"priority": "low"})
        self.assertEqual(s_put, 200, put_data)
        self.assertEqual(put_data["item"]["priority"], "low")

        status, high_after, _ = listing("?priority=high")
        self.assertEqual(status, 200)
        self.assertEqual(high_after["items"], [])
        self.assertEqual(high_after["total"], 0)
        status, low_after, _ = listing("?priority=low")
        self.assertEqual(status, 200)
        self.assertEqual(low_after["total"], 2)
        self.assertIn(item_id, ids(low_after))
        s_all, d_all, _ = listing("")
        self.assertEqual(s_all, 200)
        self.assertEqual(d_all["total"], 2, "全量 total 不受筛选影响")


class TestPriorityStaticFrontend(PriorityTestCase):
    """§6.3：前端静态断言（AC-15 / AC-19 / AC-20 的源码级守护）。"""

    def test_index_contains_priority_filter_control(self):
        """AC-15：#priority-filter + label + 四个选项与顺序。"""
        status, html = fetch_text("/")
        self.assertEqual(status, 200)
        self.assertIn('id="priority-filter"', html)
        self.assertIn('<label for="priority-filter">优先级筛选</label>', html)
        match = re.search(
            r'<select id="priority-filter">(.*?)</select>', html, re.S)
        self.assertIsNotNone(match, "index.html 必须含 #priority-filter 下拉框")
        options = re.findall(r'<option([^>]*)>([^<]*)</option>', match.group(1))
        self.assertEqual(
            [(attrs.strip(), text) for attrs, text in options],
            [('value="" selected', "全部"),
             ('value="high"', "高"),
             ('value="medium"', "中"),
             ('value="low"', "低")])

    def test_app_js_priority_logic_and_no_html_injection(self):
        """AC-19/AC-20：state.priority、非空才携带、且无 HTML 注入 API。"""
        status, js = fetch_text("/app.js")
        self.assertEqual(status, 200)
        self.assertIn('priority: ""', js)
        self.assertIn("state.priority", js)
        self.assertRegex(
            js,
            r'if \(state\.priority\) \{\s*'
            r'params\.set\("priority", state\.priority\);\s*\}',
            "listQuery() 必须仅在 state.priority 非空时携带 priority 参数")
        self.assertIn('els.priorityFilter = $("priority-filter");', js)
        self.assertIn("els.priorityFilter.value", js,
                      "doReset() 必须清空优先级下拉框")
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML",
                          "document.write", "eval("):
            self.assertNotIn(forbidden, js,
                             "app.js 禁止使用 %s（文本安全硬约束）" % forbidden)

    def test_source_files_match_served_content(self):
        """源码与静态服务一致，且源码同样不含 HTML 注入 API。"""
        with open(INDEX_HTML, "r", encoding="utf-8") as f:
            self.assertIn('id="priority-filter"', f.read())
        with open(APP_JS, "r", encoding="utf-8") as f:
            js = f.read()
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML",
                          "document.write", "eval("):
            self.assertNotIn(forbidden, js)
        _, served_js = fetch_text("/app.js")
        self.assertEqual(served_js, js)


if __name__ == "__main__":
    unittest.main(verbosity=2)
