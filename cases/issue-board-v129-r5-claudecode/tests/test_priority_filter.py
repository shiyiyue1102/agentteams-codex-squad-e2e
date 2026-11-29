#!/usr/bin/env python3
"""优先级筛选自测（Issue #145 本次新增，独立文件）。

基线回归用例见 tests/test_api.py（与基线字节一致，不在此文件重复）。
本文件覆盖：priority 单值过滤、缺省/空串语义、非法值 400、
与 status/q/分页的 AND 组合、边界（0 匹配、超末页、非法分页）、
SIGTERM 重启持久化后过滤一致、POST/PUT 枚举校验回归。

运行方式（无需手动先启动服务）：
    cd cases/issue-board-v129-r5-claudecode
    python3 -B -m unittest discover -s tests -v
"""

import json
import os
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

VALID_PRIORITY = ("high", "medium", "low")
EXPECTED_INVALID_MESSAGE = "priority 取值必须是 high / medium / low 之一"
LIST_KEYS = {"items", "page", "page_size", "total", "total_pages"}


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _ServerHandle:
    """临时目录内的独立服务子进程 + 文件数据库（可 SIGTERM 后重启）。"""

    def __init__(self):
        self.tmpdir = tempfile.mkdtemp(prefix="prio-test-")
        self.db_path = os.path.join(self.tmpdir, "items.db")
        self.log_path = os.path.join(self.tmpdir, "server.log")
        self.port = _free_port()
        self.base_url = "http://127.0.0.1:%d" % self.port
        self.proc = None
        self._log = None

    def start(self):
        if self._log is not None:
            self._log.close()
            self._log = None
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        self._log = open(self.log_path, "ab")
        self.proc = subprocess.Popen(
            [sys.executable, "-B", SERVER_PY,
             "--host", "127.0.0.1", "--port", str(self.port),
             "--db", self.db_path],
            cwd=self.tmpdir, env=env,
            stdout=self._log, stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(
                    "服务进程提前退出，rc=%s" % self.proc.returncode)
            try:
                with socket.create_connection(("127.0.0.1", self.port), 0.5):
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("服务启动超时")

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        self.proc = None

    def close(self):
        self.stop()
        if self._log is not None:
            self._log.close()
            self._log = None
        shutil.rmtree(self.tmpdir, ignore_errors=True)


class PriorityApiTestCase(unittest.TestCase):
    """共享一个服务子进程；每个用例前清空数据。"""

    @classmethod
    def setUpClass(cls):
        cls.server = _ServerHandle()
        cls.server.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.close()

    def setUp(self):
        self.clear_items()

    # ---------- HTTP 工具 ----------

    def http(self, method, path, body=None):
        url = self.server.base_url + path
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers, resp.read().decode("utf-8")
        except urllib.error.HTTPError as err:
            return err.code, err.headers, err.read().decode("utf-8")

    def get_list(self, query=""):
        path = "/api/items" + ("?" + query if query else "")
        status, headers, raw = self.http("GET", path)
        return status, headers, json.loads(raw)

    def create(self, title, status="todo", priority="medium"):
        status, _, raw = self.http(
            "POST", "/api/items",
            {"title": title, "status": status, "priority": priority})
        self.assertEqual(status, 201, raw)
        return json.loads(raw)["item"]

    def clear_items(self):
        status, _, raw = self.http("GET", "/api/items?page=1&page_size=100")
        self.assertEqual(status, 200, raw)
        for item in json.loads(raw)["items"]:
            self.http("DELETE", "/api/items/%d" % item["id"])

    # ---------- 断言工具 ----------

    def assertOrderDesc(self, items):
        """排序固定为 created_at DESC, id DESC。"""
        keys = [(it["created_at"], it["id"]) for it in items]
        self.assertEqual(keys, sorted(keys, reverse=True))

    def assertInvalidPriority(self, query):
        status, headers, data = self.get_list(query)
        self.assertEqual(status, 400, query)
        self.assertIn("application/json", headers.get("Content-Type", ""))
        self.assertEqual(set(data.keys()), {"error"})
        self.assertEqual(data["error"]["code"], "invalid_input")
        self.assertEqual(data["error"]["message"], EXPECTED_INVALID_MESSAGE)


class TestPrioritySingleFilter(PriorityApiTestCase):
    """A1–A4：单值过滤、缺省与空串语义。"""

    def seed_mixed(self):
        created = []
        for i, prio in enumerate(
                ["high", "high", "high", "medium", "medium", "low"]):
            created.append(self.create("事项 %d %s" % (i, prio),
                                       priority=prio))
        return created

    def test_filter_high(self):
        self.seed_mixed()
        status, _, data = self.get_list("priority=high")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["total_pages"], 1)
        self.assertEqual(len(data["items"]), 3)
        self.assertTrue(all(it["priority"] == "high" for it in data["items"]))

    def test_filter_medium_and_low(self):
        self.seed_mixed()
        for prio, expect in (("medium", 2), ("low", 1)):
            status, _, data = self.get_list("priority=" + prio)
            self.assertEqual(status, 200)
            self.assertEqual(data["total"], expect)
            self.assertTrue(
                all(it["priority"] == prio for it in data["items"]))

    def test_default_returns_all(self):
        self.seed_mixed()
        status, _, data = self.get_list("")
        self.assertEqual(status, 200)
        self.assertEqual(set(data.keys()), LIST_KEYS)
        self.assertEqual(data["total"], 6)
        self.assertEqual(len(data["items"]), 6)
        self.assertEqual(
            sorted(it["priority"] for it in data["items"]),
            ["high", "high", "high", "low", "medium", "medium"])

    def test_empty_value_means_no_filter(self):
        self.seed_mixed()
        status, _, data = self.get_list("priority=")
        self.assertEqual(status, 200)
        self.assertEqual(set(data.keys()), LIST_KEYS)
        self.assertEqual(data["total"], 6)


class TestPriorityInvalid(PriorityApiTestCase):
    """A5/A11/A13：非法值 400、错误体结构、分页校验回归、POST/PUT 枚举回归。"""

    def test_invalid_values_400(self):
        self.create("仅一条", priority="high")
        for bad in ("urgent", "HIGH", "High", "1", "none", "high%20",
                    "%20high", "%20"):
            self.assertInvalidPriority("priority=" + bad)

    def test_space_value_400(self):
        query = "priority=" + urllib.parse.quote(" ", safe="")
        self.assertInvalidPriority(query)

    def test_first_value_wins_on_duplicates(self):
        """多个同名参数取第一个（沿用基线 values[0] 模式）。"""
        self.create("h1", priority="high")
        status, _, data = self.get_list("priority=high&priority=urgent")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)

    def test_invalid_pagination_with_priority(self):
        for query in ("priority=high&page=0", "priority=high&page=-1",
                      "priority=high&page=abc", "priority=high&page_size=0",
                      "priority=high&page_size=101",
                      "priority=high&page_size=abc"):
            status, headers, data = self.get_list(query)
            self.assertEqual(status, 400, query)
            self.assertIn("application/json",
                          headers.get("Content-Type", ""))
            self.assertEqual(data["error"]["code"], "invalid_input")

    def test_post_put_invalid_priority_regression(self):
        for bad in ("urgent", "HIGH", "", None, 1):
            status, _, data = self.http(
                "POST", "/api/items", {"title": "x", "priority": bad})
            payload = json.loads(data)
            self.assertEqual(status, 400, repr(bad))
            self.assertEqual(payload["error"]["code"], "invalid_input")
            self.assertEqual(payload["error"]["message"],
                             "priority 取值必须是 high / medium / low 之一")
        item = self.create("待改", priority="low")
        status, _, data = self.http(
            "PUT", "/api/items/%d" % item["id"], {"priority": "URGENT"})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(data)["error"]["code"], "invalid_input")


class TestPriorityCombination(PriorityApiTestCase):
    """A6–A10：与 status/q/分页的 AND 组合与边界。"""

    def test_priority_and_status(self):
        self.create("a", status="todo", priority="high")
        self.create("b", status="todo", priority="low")
        self.create("c", status="done", priority="high")
        status, _, data = self.get_list("priority=high&status=todo")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["title"], "a")
        # 反向组合等价
        status, _, data = self.get_list("status=todo&priority=high")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)

    def test_priority_and_q_case_insensitive(self):
        self.create("Review REPORT", priority="high")
        self.create("review report", priority="low")
        status, _, data = self.get_list(
            "priority=high&q=" + urllib.parse.quote("review report"))
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["title"], "Review REPORT")

    def test_priority_and_q_like_literals(self):
        self.create("折扣 50%_off", priority="high")
        self.create("折扣 50XAoff", priority="high")
        status, _, data = self.get_list(
            "priority=high&q=" + urllib.parse.quote("50%_off"))
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["title"], "折扣 50%_off")

    def test_full_combination_pagination(self):
        # 12 条 high（其中 6 条 todo）+ 3 条 medium + 2 条 low
        for i in range(12):
            self.create("high %02d" % i,
                        status="todo" if i < 6 else "done",
                        priority="high")
        for i in range(3):
            self.create("medium %02d" % i, priority="medium")
        for i in range(2):
            self.create("low %02d" % i, priority="low")

        query = ("priority=high&status=todo&q="
                 + urllib.parse.quote("high") + "&page_size=4")
        status, _, first = self.get_list(query + "&page=1")
        self.assertEqual(status, 200)
        self.assertEqual(first["total"], 6)
        self.assertEqual(first["total_pages"], 2)
        self.assertEqual(first["page"], 1)
        self.assertEqual(first["page_size"], 4)

        seen = [(it["created_at"], it["id"]) for it in first["items"]]
        status, _, second = self.get_list(query + "&page=2")
        self.assertEqual(status, 200)
        self.assertEqual(second["page"], 2)
        seen += [(it["created_at"], it["id"]) for it in second["items"]]
        # 不重不漏
        self.assertEqual(len(seen), 6)
        self.assertEqual(len(set(seen)), 6)
        # 全程排序 created_at DESC, id DESC
        self.assertEqual(seen, sorted(seen, reverse=True))
        for page_data in (first, second):
            for it in page_data["items"]:
                self.assertEqual(it["priority"], "high")
                self.assertEqual(it["status"], "todo")
                self.assertIn("high", it["title"])

    def test_zero_match(self):
        self.create("只有 high", priority="high")
        status, _, data = self.get_list("priority=low")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["total_pages"], 1)

    def test_page_beyond_last(self):
        for i in range(3):
            self.create("high %d" % i, priority="high")
        status, _, data = self.get_list("priority=high&page=5&page_size=10")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["page"], 5)


class TestPriorityPersistence(unittest.TestCase):
    """A12：写入三种优先级 → SIGTERM 重启 → 过滤结果一致。"""

    def test_priority_filter_after_restart(self):
        server = _ServerHandle()
        server.start()
        try:
            def http(method, path, body=None):
                data = None
                headers = {}
                if body is not None:
                    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    headers["Content-Type"] = "application/json"
                req = urllib.request.Request(server.base_url + path,
                                             data=data, headers=headers,
                                             method=method)
                try:
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        return resp.status, json.loads(
                            resp.read().decode("utf-8"))
                except urllib.error.HTTPError as err:
                    return err.code, json.loads(err.read().decode("utf-8"))

            expected = {}
            for prio in VALID_PRIORITY:
                ids = []
                for i in range(2):
                    s, payload = http(
                        "POST", "/api/items",
                        {"title": "%s-%d" % (prio, i), "priority": prio})
                    self.assertEqual(s, 201)
                    ids.append(payload["item"]["id"])
                expected[prio] = sorted(ids)

            server.stop()   # SIGTERM
            server.start()  # 同一 db 文件重启

            for prio in VALID_PRIORITY:
                s, data = http("GET", "/api/items?priority=" + prio)
                self.assertEqual(s, 200)
                self.assertEqual(data["total"], 2)
                self.assertEqual(sorted(it["id"] for it in data["items"]),
                                 expected[prio])
                self.assertTrue(
                    all(it["priority"] == prio for it in data["items"]))
            s, data = http("GET", "/api/items")
            self.assertEqual(s, 200)
            self.assertEqual(data["total"], 6)
        finally:
            server.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
