#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""开发自测：API / 错误处理 / 持久化（对应验收基线 A1–A7、B1–B8、C1–C3）。

运行方式（在仓库任意位置均可）：
    python3 tests/test_api.py            # 直接运行
    python3 -m unittest discover -s tests  # 或 unittest 发现

仅用 Python 标准库；每个测试类启动独立的服务进程与独立 SQLite 文件，互不干扰。
"""

import json
import os
import re
import shutil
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
STATIC_DIR = os.path.join(BASE_DIR, "static")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class ServerHandle(object):
    """在子进程中启动 server.py，等待就绪；支持终止后重启以测持久化。"""

    def __init__(self, db_path):
        self.db_path = db_path
        self.port = free_port()
        self.base = "http://127.0.0.1:%d" % self.port
        self.proc = None
        self.start()

    def start(self):
        self.proc = subprocess.Popen(
            [sys.executable, "-B", SERVER_PY,
             "--host", "127.0.0.1", "--port", str(self.port),
             "--db", self.db_path],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        deadline = time.time() + 15
        while time.time() < deadline:
            if self.proc.poll() is not None:
                out = self.proc.stdout.read().decode("utf-8", "replace")
                raise RuntimeError("server exited early:\n" + out)
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("server did not become ready in time")

    def restart(self):
        self.stop()
        self.start()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        if self.proc and self.proc.stdout:
            self.proc.stdout.close()

    # ---------- HTTP 辅助 ----------
    def request(self, method, path, body=None, raw_body=None, expect_json=True):
        # URL 中可能含中文查询参数，需按 ASCII 安全编码
        url = self.base + urllib.parse.quote(path, safe="/?&=%+:")
        data = None
        headers = {}
        if raw_body is not None:
            data = raw_body.encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                payload = resp.read().decode("utf-8")
                return resp.status, (json.loads(payload) if expect_json and payload else payload)
        except urllib.error.HTTPError as e:
            payload = e.read().decode("utf-8")
            try:
                return e.code, json.loads(payload)
            except ValueError:
                return e.code, payload

    def post(self, path, body):
        return self.request("POST", path, body=body)

    def get(self, path):
        return self.request("GET", path)

    def put(self, path, body):
        return self.request("PUT", path, body=body)

    def delete(self, path):
        return self.request("DELETE", path)


class ServerTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="issue-board-test-")
        cls.db_path = os.path.join(cls.tmpdir, "board.db")
        cls.server = ServerHandle(cls.db_path)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def assertError(self, resp, status, code):
        self.assertEqual(resp[0], status, "expected HTTP %d, got %r" % (status, resp))
        body = resp[1]
        self.assertIsInstance(body, dict)
        self.assertIn("error", body)
        self.assertEqual(body["error"]["code"], code)
        self.assertIn("message", body["error"])
        self.assertTrue(body["error"]["message"])


class TestApiCorrectness(ServerTestBase):
    """A1–A7 接口正确性"""

    def test_A1_create_returns_201_full_item(self):
        status, item = self.server.post("/api/items", {
            "title": "  第一条事项  ", "description": "描述文本",
            "status": "todo", "priority": "high"})
        self.assertEqual(status, 201)
        for key in ("id", "title", "description", "status", "priority",
                    "created_at", "updated_at"):
            self.assertIn(key, item)
        self.assertEqual(item["title"], "第一条事项")  # B3 strip 后存储
        self.assertEqual(item["priority"], "high")
        self.assertRegex(item["created_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_A1_create_defaults(self):
        status, item = self.server.post("/api/items", {"title": "默认值检查"})
        self.assertEqual(status, 201)
        self.assertEqual(item["status"], "todo")
        self.assertEqual(item["priority"], "medium")
        self.assertEqual(item["description"], "")

    def test_A2_list_structure_and_order(self):
        # 造两条新数据，验证结构与 新→旧 排序
        _, a = self.server.post("/api/items", {"title": "order-a"})
        _, b = self.server.post("/api/items", {"title": "order-b"})
        status, data = self.server.get("/api/items?page=1&page_size=10")
        self.assertEqual(status, 200)
        for key in ("items", "page", "page_size", "total", "total_pages"):
            self.assertIn(key, data)
        ids = [it["id"] for it in data["items"]]
        # b 比 a 新，应排在前面
        self.assertLess(ids.index(b["id"]), ids.index(a["id"]))

    def test_A3_pagination(self):
        # 使用独立前缀数据验证分页计数（避免与其他用例互相影响：直接全量校验）
        for i in range(23):
            self.server.post("/api/items", {"title": "分页样例-%02d" % i})
        status, data = self.server.get("/api/items?page=1&page_size=10&keyword=分页样例")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 23)
        self.assertEqual(data["total_pages"], 3)
        self.assertEqual(len(data["items"]), 10)
        status, data3 = self.server.get("/api/items?page=3&page_size=10&keyword=分页样例")
        self.assertEqual(status, 200)
        self.assertEqual(len(data3["items"]), 3)
        # 越界页：200 + 空 items
        status, over = self.server.get("/api/items?page=99&page_size=10&keyword=分页样例")
        self.assertEqual(status, 200)
        self.assertEqual(over["items"], [])

    def test_A4_keyword_search_title_and_description(self):
        self.server.post("/api/items", {"title": "Alpha 报告", "description": "无关内容"})
        self.server.post("/api/items", {"title": "无关标题", "description": "含 alpha 字样的描述"})
        _, title_hit = self.server.get("/api/items?keyword=alpha&page_size=100")
        self.assertEqual(title_hit["total"], 2)  # 不区分大小写，命中 title 与 description
        _, desc_hit = self.server.get("/api/items?keyword=字样")
        self.assertEqual(desc_hit["total"], 1)

    def test_A5_status_filter_and_combo(self):
        self.server.post("/api/items", {"title": "组合-doing-1", "status": "doing"})
        self.server.post("/api/items", {"title": "组合-doing-2", "status": "doing"})
        self.server.post("/api/items", {"title": "组合-todo-1", "status": "todo"})
        _, doing = self.server.get("/api/items?status=doing&page_size=100")
        self.assertTrue(all(it["status"] == "doing" for it in doing["items"]))
        self.assertGreaterEqual(doing["total"], 2)
        _, combo = self.server.get("/api/items?status=doing&keyword=组合&page_size=100")
        self.assertEqual(combo["total"], 2)  # AND 语义
        for it in combo["items"]:
            self.assertEqual(it["status"], "doing")

    def test_A6_update_and_read_back(self):
        _, item = self.server.post("/api/items", {"title": "待更新"})
        time.sleep(1.1)  # 保证 updated_at 可区分（秒级时间戳）
        status, updated = self.server.put("/api/items/%d" % item["id"], {
            "title": "已更新", "description": "新描述",
            "status": "done", "priority": "low"})
        self.assertEqual(status, 200)
        self.assertEqual(updated["title"], "已更新")
        self.assertEqual(updated["status"], "done")
        self.assertEqual(updated["priority"], "low")
        self.assertNotEqual(updated["updated_at"], updated["created_at"])
        status, one = self.server.get("/api/items/%d" % item["id"])
        self.assertEqual(status, 200)
        self.assertEqual(one["title"], "已更新")
        self.assertEqual(one["updated_at"], updated["updated_at"])

    def test_A7_delete_then_404(self):
        _, item = self.server.post("/api/items", {"title": "待删除"})
        status, data = self.server.delete("/api/items/%d" % item["id"])
        self.assertEqual(status, 200)
        self.assertEqual(data, {"deleted": True, "id": item["id"]})
        self.assertError(self.server.get("/api/items/%d" % item["id"]), 404, "NOT_FOUND")


class TestErrorHandling(ServerTestBase):
    """B1–B8 错误处理"""

    def test_B1_title_required(self):
        self.assertError(self.server.post("/api/items", {}), 400, "TITLE_REQUIRED")
        self.assertError(self.server.post("/api/items", {"title": ""}), 400, "TITLE_REQUIRED")
        # 纯空白：半角空格、Tab、换行、全角空格 U+3000
        self.assertError(self.server.post("/api/items", {"title": " \t\n\u3000 "}),
                         400, "TITLE_REQUIRED")
        # 且未创建记录
        _, before = self.server.get("/api/items?keyword=B1不存在关键词")
        self.assertEqual(before["total"], 0)

    def test_B2_title_length_boundary(self):
        self.assertError(self.server.post("/api/items", {"title": "字" * 81}),
                         400, "TITLE_TOO_LONG")
        status, item = self.server.post("/api/items", {"title": "字" * 80})
        self.assertEqual(status, 201)
        self.assertEqual(len(item["title"]), 80)

    def test_B3_title_stripped(self):
        _, item = self.server.post("/api/items", {"title": "  hi  "})
        self.assertEqual(item["title"], "hi")

    def test_B4_invalid_status_priority(self):
        self.assertError(self.server.post("/api/items",
                                          {"title": "x", "status": "archived"}),
                         400, "INVALID_STATUS")
        self.assertError(self.server.post("/api/items",
                                          {"title": "x", "priority": "urgent"}),
                         400, "INVALID_PRIORITY")
        self.assertError(self.server.get("/api/items?status=bogus"),
                         400, "INVALID_STATUS")

    def test_B5_invalid_json_body_no_crash(self):
        self.assertError(self.server.request("POST", "/api/items", raw_body="{not json"),
                         400, "INVALID_BODY")
        self.assertError(self.server.request("POST", "/api/items", raw_body=""),
                         400, "INVALID_BODY")
        self.assertError(self.server.post("/api/items", {"title": 123}),
                         400, "INVALID_BODY")
        # 服务仍存活
        status, _ = self.server.get("/api/items")
        self.assertEqual(status, 200)

    def test_B6_not_found(self):
        self.assertError(self.server.get("/api/items/999999"), 404, "NOT_FOUND")
        self.assertError(self.server.put("/api/items/999999", {"title": "x"}),
                         404, "NOT_FOUND")
        self.assertError(self.server.delete("/api/items/999999"), 404, "NOT_FOUND")

    def test_B7_invalid_id(self):
        for bad in ("0", "-1", "abc", "1.5"):
            self.assertError(self.server.get("/api/items/" + bad), 400, "INVALID_ID")
            self.assertError(self.server.delete("/api/items/" + bad), 400, "INVALID_ID")

    def test_B8_error_shape_and_405_and_page(self):
        # 所有错误统一 {"error":{"code","message"}}
        status, body = self.server.get("/api/items/999999")
        self.assertEqual(status, 404)
        self.assertEqual(set(body.keys()), {"error"})
        self.assertEqual(set(body["error"].keys()), {"code", "message"})
        # 405
        self.assertError(self.server.request("POST", "/api/items/1", raw_body="{}"),
                         405, "METHOD_NOT_ALLOWED")
        # 非法分页参数
        self.assertError(self.server.get("/api/items?page=0"), 400, "INVALID_PAGE")
        self.assertError(self.server.get("/api/items?page=abc"), 400, "INVALID_PAGE")
        self.assertError(self.server.get("/api/items?page_size=101"), 400, "INVALID_PAGE")
        # 未知 API 路径 404
        self.assertError(self.server.get("/api/unknown"), 404, "NOT_FOUND")


class TestPersistence(ServerTestBase):
    """C1–C3 重启持久化"""

    def test_C1_C2_persist_across_restart(self):
        _, a = self.server.post("/api/items", {"title": "持久-a", "priority": "low"})
        _, b = self.server.post("/api/items", {"title": "持久-b", "status": "doing"})
        _, c = self.server.post("/api/items", {"title": "持久-c"})
        # 编辑 b、删除 c
        self.server.put("/api/items/%d" % b["id"],
                        {"title": "持久-b-改", "status": "done", "priority": "high"})
        self.server.delete("/api/items/%d" % c["id"])

        self.server.restart()  # 杀进程 + 重启（C3：无异常）

        _, ra = self.server.get("/api/items/%d" % a["id"])
        self.assertEqual(ra["title"], "持久-a")
        self.assertEqual(ra["created_at"], a["created_at"])  # id、时间戳不变
        _, rb = self.server.get("/api/items/%d" % b["id"])
        self.assertEqual(rb["title"], "持久-b-改")  # 编辑保持
        self.assertEqual(rb["status"], "done")
        self.assertEqual(rb["priority"], "high")
        self.assertError(self.server.get("/api/items/%d" % c["id"]), 404, "NOT_FOUND")  # 删除不复活

        # 再次重启验证可连续重启
        self.server.restart()
        status, data = self.server.get("/api/items?keyword=持久&page_size=100")
        self.assertEqual(status, 200)
        titles = sorted(it["title"] for it in data["items"])
        self.assertEqual(titles, ["持久-a", "持久-b-改"])

    def test_C3_db_file_exists_and_not_memory(self):
        self.assertTrue(os.path.isfile(self.db_path))
        self.assertGreater(os.path.getsize(self.db_path), 0)


class TestStaticAndFrontend(ServerTestBase):
    """静态托管与前端安全约束"""

    def test_index_and_assets_served(self):
        status, html = self.server.request("GET", "/", expect_json=False)
        self.assertEqual(status, 200)
        self.assertIn("事项管理", html)
        for path in ("/static/style.css", "/static/app.js"):
            status, body = self.server.request("GET", path, expect_json=False)
            self.assertEqual(status, 200)
            self.assertTrue(body)

    def test_app_js_renders_user_text_as_plain_text(self):
        with open(os.path.join(STATIC_DIR, "app.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertNotIn("innerHTML", js)          # 禁止 innerHTML 拼接
        self.assertNotIn("document.write", js)
        self.assertIn("textContent", js)           # 用户文本走 textContent
        with open(os.path.join(STATIC_DIR, "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertNotIn("<script src=\"http", html)  # 无外部 CDN
        self.assertNotIn("cdn.", html)

    def test_path_traversal_blocked(self):
        status, body = self.server.request("GET", "/../server.py", expect_json=False)
        self.assertIn(status, (400, 404))


if __name__ == "__main__":
    unittest.main(verbosity=2)
