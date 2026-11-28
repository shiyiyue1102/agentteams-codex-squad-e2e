#!/usr/bin/env python3
"""事项管理应用 — 开发自测脚本（仅 Python 标准库 unittest）。

运行方式（在 case 根目录）：
    python3 tests/test_api.py                 # 自动使用临时目录中的独立测试库
    python3 tests/test_api.py --db /tmp/t.db  # 指定独立测试数据库
    ISSUE_BOARD_TEST_DB=/tmp/t.db python3 -m unittest discover -s tests -v

对应 design-spec §2–§5 与 acceptance-checklist §2（D2–D10、D14）及
§3 中可由 API 覆盖的方向（A1–A13）。D10 重启持久化通过子进程 +
SIGINT 真实验证。测试数据不污染开发库（独立 --db / 临时目录）。
"""

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

CASE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if CASE_ROOT not in sys.path:
    sys.path.insert(0, CASE_ROOT)

from app import api as api_module  # noqa: E402
from app import db as db_module  # noqa: E402

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")

_SERVER = None
_THREAD = None
BASE = None
DB_PATH = None
_OWN_TEMPDIR = None


def setUpModule():
    global _SERVER, _THREAD, BASE, DB_PATH, _OWN_TEMPDIR
    DB_PATH = os.environ.get("ISSUE_BOARD_TEST_DB")
    if not DB_PATH:
        _OWN_TEMPDIR = tempfile.mkdtemp(prefix="issue-board-test-")
        DB_PATH = os.path.join(_OWN_TEMPDIR, "test-issues.db")
    db_module.init_db(DB_PATH)
    _SERVER = api_module.build_server("127.0.0.1", 0, DB_PATH)
    BASE = "http://127.0.0.1:%d" % _SERVER.server_port
    _THREAD = threading.Thread(target=_SERVER.serve_forever, daemon=True)
    _THREAD.start()


def tearDownModule():
    if _SERVER is not None:
        _SERVER.shutdown()
        _SERVER.server_close()
    if _OWN_TEMPDIR:
        shutil.rmtree(_OWN_TEMPDIR, ignore_errors=True)


_MISSING = object()


def http(method, path, body=_MISSING, raw=None):
    """发起请求，返回 (status, headers, parsed_json_or_bytes)。"""
    url = BASE + path
    data = None
    headers = {}
    if raw is not None:
        data = raw if isinstance(raw, bytes) else raw.encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    elif body is not _MISSING:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as resp:
            status, resp_headers = resp.status, resp.headers
            payload = resp.read()
    except urllib.error.HTTPError as exc:
        status, resp_headers = exc.code, exc.headers
        payload = exc.read()
    try:
        parsed = json.loads(payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        parsed = payload
    return status, resp_headers, parsed


def create(title, **kwargs):
    payload = {"title": title}
    payload.update(kwargs)
    status, _, data = http("POST", "/api/issues", payload)
    assert status == 201, (status, data)
    return data["issue"]


class HealthAndRoutingTests(unittest.TestCase):
    """D1 / A14：健康检查、页面、静态资源、404、405。"""

    def test_health(self):
        status, headers, data = http("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"status": "ok"})
        self.assertIn("application/json", headers.get("Content-Type", ""))
        self.assertIn("utf-8", headers.get("Content-Type", ""))

    def test_index_page(self):
        status, headers, data = http("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn(b'data-test="create-form"', data)
        for token in (b"issue-list", b"feedback", b"empty-state",
                      b"page-info", b"prev-page", b"next-page",
                      b"search-input", b"search-submit", b"status-filter"):
            self.assertIn(b'data-test="%s"' % token.strip(b'"'), data)

    def test_static_assets(self):
        status, headers, _ = http("GET", "/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers.get("Content-Type", ""))
        status, _, _ = http("GET", "/app.js")
        self.assertEqual(status, 200)

    def test_unknown_api_path_404_json(self):
        status, headers, data = http("GET", "/api/unknown")
        self.assertEqual(status, 404)
        self.assertIn("application/json", headers.get("Content-Type", ""))
        self.assertEqual(data["error"]["code"], "NOT_FOUND")

    def test_static_path_traversal(self):
        for path in ("/../server.py", "/%2e%2e/server.py",
                     "/static/../../server.py", "/app.js/../../server.py"):
            status, _, data = http("GET", path)
            self.assertEqual(status, 404, path)
            if isinstance(data, bytes):
                self.assertNotIn(b"argparse", data)

    def test_method_not_allowed(self):
        status, headers, data = http("POST", "/api/issues/1", {"title": "x"})
        self.assertEqual(status, 405)
        self.assertEqual(data["error"]["code"], "METHOD_NOT_ALLOWED")
        self.assertIn("Allow", headers)
        status, headers, data = http("DELETE", "/api/issues")
        self.assertEqual(status, 405)
        self.assertIn("GET", headers.get("Allow", ""))
        status, headers, _ = http("PUT", "/api/issues/1", {"title": "x"})
        self.assertEqual(status, 405)
        self.assertIn("PATCH", headers.get("Allow", ""))


class CreateContractTests(unittest.TestCase):
    """D2 / A1：创建成功契约。"""

    def test_create_ok(self):
        status, headers, data = http("POST", "/api/issues",
                                     {"title": "  买牛奶  ",
                                      "description": " 全脂，两盒 "})
        self.assertEqual(status, 201)
        self.assertIn("application/json", headers.get("Content-Type", ""))
        self.assertIn("utf-8", headers.get("Content-Type", ""))
        issue = data["issue"]
        self.assertEqual(set(issue), {"id", "title", "description", "status",
                                      "priority", "created_at", "updated_at"})
        self.assertIsInstance(issue["id"], int)
        self.assertEqual(issue["title"], "买牛奶")       # 去空白入库
        self.assertEqual(issue["description"], "全脂，两盒")
        self.assertEqual(issue["status"], "todo")       # 默认值
        self.assertEqual(issue["priority"], "medium")   # 默认值
        self.assertEqual(issue["created_at"], issue["updated_at"])
        self.assertRegex(issue["created_at"], TS_RE)

    def test_defaults_with_nulls_and_unknown_fields(self):
        issue = create("默认值检查", description=None, status=None,
                       priority=None, unknown_field="ignored")
        self.assertEqual(issue["description"], "")
        self.assertEqual(issue["status"], "todo")
        self.assertEqual(issue["priority"], "medium")


class TitleValidationTests(unittest.TestCase):
    """D3 / A2 / A3：JSON 与标题边界。"""

    def assert_invalid_json(self, raw):
        status, _, data = http("POST", "/api/issues", raw=raw)
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "INVALID_JSON")

    def test_empty_and_broken_body(self):
        self.assert_invalid_json(b"")            # 完全空 body
        self.assert_invalid_json(b"{oops")       # 非法 JSON
        self.assert_invalid_json(b'{"title": "x"')  # 截断 JSON

    def assert_title_error(self, title_value, message_part=None):
        status, _, data = http("POST", "/api/issues", {"title": title_value})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "INVALID_FIELD")
        self.assertEqual(data["error"]["field"], "title")
        if message_part:
            self.assertIn(message_part, data["error"]["message"])

    def test_title_required(self):
        status, _, data = http("POST", "/api/issues", {"description": "无标题"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "INVALID_FIELD")
        self.assertEqual(data["error"]["field"], "title")
        self.assert_title_error(None)
        self.assert_title_error(123)
        self.assert_title_error(["数组"])
        self.assert_title_error(True)

    def test_title_blank(self):
        self.assert_title_error("")
        self.assert_title_error("   ")
        self.assert_title_error("\t\n ")

    def test_title_length_boundary(self):
        self.assert_title_error("字" * 81, "80")
        issue = create("字" * 80)
        self.assertEqual(len(issue["title"]), 80)
        emoji_title = "\U0001f642" * 80  # emoji 按 1 个码点计
        issue = create(emoji_title)
        self.assertEqual(issue["title"], emoji_title)
        self.assert_title_error("\U0001f642" * 81)

    def test_validation_order_title_first(self):
        # 多字段同时错误：按 title → description → status → priority 返回第一个
        status, _, data = http("POST", "/api/issues",
                               {"title": "   ", "description": 5,
                                "status": "bad", "priority": "bad"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["field"], "title")
        status, _, data = http("POST", "/api/issues",
                               {"title": "有效标题", "description": 5,
                                "status": "bad"})
        self.assertEqual(data["error"]["field"], "description")
        status, _, data = http("POST", "/api/issues",
                               {"title": "有效标题", "status": "bad",
                                "priority": "bad"})
        self.assertEqual(data["error"]["field"], "status")


class EnumAndDescriptionTests(unittest.TestCase):
    """D4 / A4：枚举校验与描述边界。"""

    def test_invalid_status(self):
        status, _, data = http("POST", "/api/issues",
                               {"title": "枚举", "status": "invalid"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["field"], "status")
        for token in ("todo", "doing", "done"):
            self.assertIn(token, data["error"]["message"])

    def test_invalid_priority(self):
        status, _, data = http("POST", "/api/issues",
                               {"title": "枚举", "priority": "urgent"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["field"], "priority")
        for token in ("low", "medium", "high"):
            self.assertIn(token, data["error"]["message"])

    def test_valid_enums(self):
        for status_value in ("todo", "doing", "done"):
            issue = create("状态-" + status_value, status=status_value)
            self.assertEqual(issue["status"], status_value)
        for priority_value in ("low", "medium", "high"):
            issue = create("优先级-" + priority_value, priority=priority_value)
            self.assertEqual(issue["priority"], priority_value)

    def test_description_boundary(self):
        status, _, data = http("POST", "/api/issues",
                               {"title": "描述", "description": 42})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["field"], "description")
        issue = create("描述2000", description="长" * 2000)
        self.assertEqual(len(issue["description"]), 2000)
        status, _, data = http("POST", "/api/issues",
                               {"title": "描述", "description": "长" * 2001})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["field"], "description")


class DetailAndIdTests(unittest.TestCase):
    """D5 / A6：详情与非法 id。"""

    def test_get_detail(self):
        issue = create("详情检查")
        status, _, data = http("GET", "/api/issues/%d" % issue["id"])
        self.assertEqual(status, 200)
        self.assertEqual(data["issue"], issue)

    def test_invalid_ids(self):
        for raw in ("abc", "0", "-1", "1.5", "%20", "1e2"):
            status, _, data = http("GET", "/api/issues/" + raw)
            self.assertEqual(status, 400, raw)
            self.assertEqual(data["error"]["code"], "INVALID_ID", raw)

    def test_not_found(self):
        status, _, data = http("GET", "/api/issues/999999")
        self.assertEqual(status, 404)
        self.assertEqual(data["error"]["code"], "NOT_FOUND")
        self.assertIn("999999", data["error"]["message"])


class PatchTests(unittest.TestCase):
    """D5 / A5：编辑语义。"""

    def test_partial_update(self):
        issue = create("编辑前", description="保持不变",
                       status="todo", priority="low")
        status, _, data = http("PATCH", "/api/issues/%d" % issue["id"],
                               {"title": "  编辑后  "})
        self.assertEqual(status, 200)
        updated = data["issue"]
        self.assertEqual(updated["title"], "编辑后")
        self.assertEqual(updated["description"], "保持不变")
        self.assertEqual(updated["status"], "todo")
        self.assertEqual(updated["priority"], "low")
        self.assertEqual(updated["created_at"], issue["created_at"])
        self.assertGreater(updated["updated_at"], issue["updated_at"])
        self.assertRegex(updated["updated_at"], TS_RE)

    def test_empty_patch_no_change(self):
        issue = create("空PATCH")
        status, _, data = http("PATCH", "/api/issues/%d" % issue["id"], {})
        self.assertEqual(status, 200)
        self.assertEqual(data["issue"], issue)  # updated_at 也不变
        status, _, data = http("PATCH", "/api/issues/%d" % issue["id"],
                               {"unknown": "x"})
        self.assertEqual(status, 200)
        self.assertEqual(data["issue"], issue)

    def test_patch_json_before_id_before_existence(self):
        issue = create("校验顺序")
        status, _, data = http("PATCH", "/api/issues/%d" % issue["id"], raw=b"")
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "INVALID_JSON")
        status, _, data = http("PATCH", "/api/issues/abc", {"title": "x"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "INVALID_ID")
        # 不存在 id + 非法字段 → 404（存在性先于字段校验）
        status, _, data = http("PATCH", "/api/issues/999999", {"title": "   "})
        self.assertEqual(status, 404)
        self.assertEqual(data["error"]["code"], "NOT_FOUND")

    def test_patch_field_rules(self):
        issue = create("字段规则", description="有描述")
        status, _, data = http("PATCH", "/api/issues/%d" % issue["id"],
                               {"status": None})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["field"], "status")
        status, _, data = http("PATCH", "/api/issues/%d" % issue["id"],
                               {"title": None})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["field"], "title")
        status, _, data = http("PATCH", "/api/issues/%d" % issue["id"],
                               {"description": None})
        self.assertEqual(status, 200)
        self.assertEqual(data["issue"]["description"], "")
        status, _, data = http("PATCH", "/api/issues/%d" % issue["id"],
                               {"title": "字" * 81})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["field"], "title")


class DeleteTests(unittest.TestCase):
    """D6 / A7：删除语义与 id 不复用。"""

    def test_delete_flow(self):
        issue = create("待删除")
        status, _, data = http("DELETE", "/api/issues/%d" % issue["id"])
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "id": issue["id"]})
        status, _, data = http("GET", "/api/issues/%d" % issue["id"])
        self.assertEqual(status, 404)
        status, _, data = http("DELETE", "/api/issues/%d" % issue["id"])
        self.assertEqual(status, 404)
        new_issue = create("删除后新建")
        self.assertGreater(new_issue["id"], issue["id"])  # id 不复用
        status, _, data = http("DELETE", "/api/issues/abc")
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "INVALID_ID")


class PaginationTests(unittest.TestCase):
    """D7 / A8：分页正确性与越界。使用唯一关键词隔离测试数据。"""

    MARK = "PAGEMARK-7x3"

    @classmethod
    def setUpClass(cls):
        cls.ids = [create("%s-%02d" % (cls.MARK, i))["id"]
                   for i in range(1, 16)]

    def test_pagination(self):
        status, _, data = http(
            "GET", "/api/issues?keyword=%s&page_size=5&page=1" % self.MARK)
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 15)
        self.assertEqual(data["total_pages"], 3)
        self.assertEqual(data["page"], 1)
        self.assertEqual(data["page_size"], 5)
        seen = [item["id"] for item in data["items"]]
        self.assertEqual(len(seen), 5)
        for page in (2, 3):
            status, _, data = http(
                "GET", "/api/issues?keyword=%s&page_size=5&page=%d"
                % (self.MARK, page))
            seen.extend(item["id"] for item in data["items"])
        self.assertEqual(sorted(seen), sorted(self.ids))
        self.assertEqual(len(set(seen)), 15)  # 无重复无遗漏

    def test_page_beyond_last(self):
        status, _, data = http(
            "GET", "/api/issues?keyword=%s&page_size=5&page=4" % self.MARK)
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 15)

    def test_invalid_params(self):
        cases = (("page", "0"), ("page", "abc"), ("page", "1.5"),
                 ("page_size", "0"), ("page_size", "101"),
                 ("page_size", "xyz"))
        for name, value in cases:
            status, _, data = http(
                "GET", "/api/issues?%s=%s" % (name, value))
            self.assertEqual(status, 400, (name, value))
            self.assertEqual(data["error"]["code"], "INVALID_QUERY_PARAM")
            self.assertEqual(data["error"]["field"], name)

    def test_empty_result_shape(self):
        status, _, data = http("GET", "/api/issues?keyword=NOMATCH-zzz-999")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["total_pages"], 1)


class SearchAndFilterTests(unittest.TestCase):
    """D8 / A9 / A10：搜索、筛选与组合。使用 urlencode 构造查询。"""

    MARK = "SEARCHMK-9q2"

    @classmethod
    def setUpClass(cls):
        create("%s Alpha Report" % cls.MARK, status="todo")
        create("%s 第二项" % cls.MARK, description="contains BETA inside",
               status="doing")
        create("%s 100%% done_task" % cls.MARK, status="done")

    def search(self, **params):
        query = urllib.parse.urlencode(params)
        return http("GET", "/api/issues?" + query)

    def test_keyword_case_insensitive_title_and_description(self):
        # 命中 title（大小写不敏感）
        status, _, data = self.search(keyword="%s alpha" % self.MARK.lower())
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)
        self.assertIn("Alpha Report", data["items"][0]["title"])
        # 命中 description（大小写不敏感：beta → BETA）
        status, _, data = self.search(keyword="beta")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)
        self.assertIn("BETA", data["items"][0]["description"])

    def test_keyword_literal_percent_underscore(self):
        status, _, data = self.search(keyword="% done_task")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1, "% 与 _ 必须按字面匹配")
        self.assertIn("done_task", data["items"][0]["title"])
        status, _, data = self.search(keyword="%")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1, "keyword=% 不得全表命中")
        status, _, data = self.search(keyword="_task")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1, "keyword=_task 按字面下划线匹配")

    def test_keyword_trim_and_echo(self):
        status, _, data = self.search(keyword="  %s  " % self.MARK.lower())
        self.assertEqual(status, 200)
        self.assertEqual(data["keyword"], self.MARK.lower())
        self.assertEqual(data["total"], 3)
        self.assertIsNone(data["status"])  # 未筛选时回显 null

    def test_status_filter(self):
        for value in ("todo", "doing", "done"):
            status, _, data = self.search(keyword=self.MARK, status=value)
            self.assertEqual(status, 200)
            self.assertEqual(data["total"], 1)
            self.assertEqual(data["status"], value)
            self.assertTrue(all(i["status"] == value for i in data["items"]))
        status, _, data = self.search(status="invalid")
        self.assertEqual(status, 400)
        self.assertEqual(data["error"]["code"], "INVALID_QUERY_PARAM")
        self.assertEqual(data["error"]["field"], "status")

    def test_keyword_status_intersection(self):
        status, _, data = self.search(keyword=self.MARK, status="doing")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)
        self.assertIn("BETA", data["items"][0]["description"])
        status, _, data = self.search(keyword=self.MARK, status="todo")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)
        self.assertIn("Alpha Report", data["items"][0]["title"])


class SortTests(unittest.TestCase):
    """D9 / A11：排序确定性与 priority rank。"""

    MARK = "SORTMK-5d8"

    def test_default_order_updated_desc(self):
        a = create("%s A" % self.MARK)
        b = create("%s B" % self.MARK)
        c = create("%s C" % self.MARK)
        status, _, data = http("GET", "/api/issues?keyword=%s" % self.MARK)
        ids = [i["id"] for i in data["items"]]
        self.assertEqual(ids, [c["id"], b["id"], a["id"]])
        # 编辑最旧一条 → 升到首位
        http("PATCH", "/api/issues/%d" % a["id"], {"title": "%s A2" % self.MARK})
        status, _, data = http("GET", "/api/issues?keyword=%s" % self.MARK)
        ids = [i["id"] for i in data["items"]]
        self.assertEqual(ids, [a["id"], c["id"], b["id"]])
        # 同参数两次请求逐项一致
        _, _, again = http("GET", "/api/issues?keyword=%s" % self.MARK)
        self.assertEqual(data, again)

    def test_priority_rank(self):
        create("%s p-high" % self.MARK, priority="high")
        create("%s p-low" % self.MARK, priority="low")
        create("%s p-medium" % self.MARK, priority="medium")
        status, _, data = http(
            "GET", "/api/issues?keyword=%s%%20p-&sort=priority&order=asc"
            % self.MARK)
        self.assertEqual(status, 200)
        priorities = [i["priority"] for i in data["items"]]
        self.assertEqual(priorities, sorted(
            priorities, key=["low", "medium", "high"].index))
        self.assertEqual(priorities[0], "low")
        self.assertEqual(priorities[-1], "high")

    def test_invalid_sort_order(self):
        for param in ("sort=invalid", "order=sideways", "sort=", "order=DESC "):
            if param.endswith("=") or param.endswith(" "):
                continue  # 空值按默认处理
            status, _, data = http("GET", "/api/issues?" + param)
            self.assertEqual(status, 400, param)
            self.assertEqual(data["error"]["code"], "INVALID_QUERY_PARAM")

    def test_sort_by_id_asc(self):
        create("%s id-1" % self.MARK)
        create("%s id-2" % self.MARK)
        status, _, data = http(
            "GET", "/api/issues?keyword=%s&sort=id&order=asc" % self.MARK)
        ids = [i["id"] for i in data["items"]]
        self.assertEqual(ids, sorted(ids))


class XssFidelityTests(unittest.TestCase):
    """A13：XSS 载荷按原样存储与返回（前端以纯文本渲染）。"""

    def test_payloads_roundtrip(self):
        for payload in ("<script>alert(1)</script>",
                        "<img src=x onerror=alert(1)>"):
            issue = create(payload)
            self.assertEqual(issue["title"], payload)
            status, _, data = http("GET", "/api/issues/%d" % issue["id"])
            self.assertEqual(data["issue"]["title"], payload)


class PersistenceAcrossRestartTests(unittest.TestCase):
    """D10 / A12 / G6：SIGINT 停止后同 db 重启，数据逐字段一致。"""

    def test_sigint_restart(self):
        tempdir = tempfile.mkdtemp(prefix="issue-board-persist-")
        db_file = os.path.join(tempdir, "persist.db")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        cmd = [sys.executable, os.path.join(CASE_ROOT, "server.py"),
               "--host", "127.0.0.1", "--port", str(port), "--db", db_file]

        def start():
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                cwd=tempdir)
            base = "http://127.0.0.1:%d" % port
            deadline = time.time() + 15
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(base + "/api/health",
                                                timeout=2) as resp:
                        if resp.status == 200:
                            return proc, base
                except OSError:
                    time.sleep(0.2)
            proc.kill()
            self.fail("服务启动超时")

        def request(base, method, path, body=None):
            data = json.dumps(body).encode() if body is not None else None
            req = urllib.request.Request(
                base + path, data=data, method=method,
                headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return json.loads(resp.read().decode())
            except urllib.error.HTTPError as exc:
                return json.loads(exc.read().decode())

        try:
            proc, base = start()
            created = []
            for i in range(3):
                result = request(base, "POST", "/api/issues",
                                 {"title": "持久化-%d" % i})
                created.append(result["issue"])
            request(base, "PATCH", "/api/issues/%d" % created[0]["id"],
                    {"status": "done"})
            request(base, "DELETE", "/api/issues/%d" % created[2]["id"])
            snapshot = request(base, "GET", "/api/issues?sort=id&order=asc")

            proc.send_signal(signal.SIGINT)
            self.assertEqual(proc.wait(timeout=15), 0, "SIGINT 应优雅退出")
            self.assertTrue(os.path.isfile(db_file))

            proc2, base2 = start()
            try:
                restored = request(base2, "GET", "/api/issues?sort=id&order=asc")
                self.assertEqual(restored["total"], snapshot["total"])
                self.assertEqual(restored["items"], snapshot["items"])
                self.assertEqual(len(restored["items"]), 2)
                for item in restored["items"]:
                    self.assertRegex(item["created_at"], TS_RE)
            finally:
                proc2.send_signal(signal.SIGINT)
                proc2.wait(timeout=15)
        finally:
            shutil.rmtree(tempdir, ignore_errors=True)


def _default_db_path():
    return os.environ.get("ISSUE_BOARD_TEST_DB", "")


def main():
    parser = argparse.ArgumentParser(description="事项管理应用开发自测")
    parser.add_argument("--db", default=_default_db_path(),
                        help="独立测试数据库路径（缺省用临时目录）")
    args, remaining = parser.parse_known_args()
    if args.db:
        os.environ["ISSUE_BOARD_TEST_DB"] = os.path.abspath(args.db)
    unittest.main(argv=[sys.argv[0], "-v"] + remaining)


if __name__ == "__main__":
    main()
