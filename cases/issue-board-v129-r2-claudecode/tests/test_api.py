"""Contract tests for the issue board API (stdlib unittest only).

Starts the real server in a subprocess on a random free port with a
temporary SQLite DB, then asserts the frozen contract (analysis-report.md
§3/§4/§6, AC-01..AC-12 plus static serving). No network, no third-party
dependencies, never touches data/ in the case directory.

Run:  cd cases/issue-board-v129-r2-claudecode
      python3 -m unittest discover -s tests -v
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
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parent.parent
SERVER_PY = CASE_DIR / "server.py"

TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
PORT_LINE_RE = re.compile(r":(\d+)/")


def start_server(db_path):
    """Launch server.py on a random free port; return (proc, base_url)."""
    proc = subprocess.Popen(
        [sys.executable, "-u", "-B", str(SERVER_PY),
         "--port", "0", "--host", "127.0.0.1", "--db", str(db_path)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    line = proc.stdout.readline()  # "issue-board serving on http://...:PORT/"
    proc.stdout.close()  # 端口已取到，关闭读端避免 ResourceWarning
    match = PORT_LINE_RE.search(line)
    if not match:
        proc.kill()
        raise RuntimeError("server did not report a port: " + repr(line))
    base = "http://127.0.0.1:" + match.group(1)
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            urllib.request.urlopen(base + "/api/items", timeout=2).read()
            return proc, base
        except urllib.error.HTTPError:
            return proc, base  # server up, responded (even with an error)
        except (urllib.error.URLError, ConnectionError, OSError):
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError("server not ready in time")


class ApiTestCase(unittest.TestCase):
    """Base class: shared server fixture + HTTP/DB helpers."""

    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="issueboard-test-")
        cls.db_path = os.path.join(cls.tmpdir, "items.db")
        cls.proc, cls.base = start_server(cls.db_path)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def setUp(self):
        self.clear_items()

    # ---- helpers ----

    def request(self, method, path, body=None, raw_body=None):
        """Returns (status, parsed_json_or_text)."""
        url = self.base + path
        data = None
        headers = {}
        if raw_body is not None:
            data = raw_body.encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                payload = resp.read().decode("utf-8")
                status = resp.status
        except urllib.error.HTTPError as exc:
            payload = exc.read().decode("utf-8")
            status = exc.code
        try:
            return status, json.loads(payload)
        except ValueError:
            return status, payload

    def post_item(self, **kwargs):
        status, data = self.request("POST", "/api/items", kwargs)
        self.assertEqual(status, 201, "expected 201, got %s: %s" % (status, data))
        return data

    def clear_items(self):
        while True:
            status, env = self.request("GET", "/api/items?page_size=100")
            self.assertEqual(status, 200)
            if not env["items"]:
                return
            for item in env["items"]:
                self.request("DELETE", "/api/items/%d" % item["id"])

    def assertError(self, status, data, http_status, code):
        self.assertEqual(status, http_status)
        self.assertIn("error", data)
        self.assertEqual(data["error"]["code"], code)
        self.assertIsInstance(data["error"]["message"], str)
        self.assertTrue(data["error"]["message"])

    # ---- AC-01 ----

    def test_ac01_create_defaults_and_shape(self):
        item = self.post_item(title="买牛奶")
        self.assertIsInstance(item["id"], int)
        self.assertGreater(item["id"], 0)
        self.assertEqual(item["title"], "买牛奶")
        self.assertEqual(item["description"], "")
        self.assertEqual(item["status"], "todo")
        self.assertEqual(item["priority"], "medium")
        self.assertRegex(item["created_at"], TIMESTAMP_RE)
        self.assertRegex(item["updated_at"], TIMESTAMP_RE)

    # ---- AC-02 ----

    def test_ac02_title_trim_and_required(self):
        item = self.post_item(title="  \t\n买牛奶　 \n")  # incl. IDEOGRAPHIC SPACE
        self.assertEqual(item["title"], "买牛奶")
        for bad in ("", "   ", "\t\n", "　"):
            status, data = self.request("POST", "/api/items", {"title": bad})
            self.assertError(status, data, 400, "TITLE_REQUIRED")
        status, data = self.request("POST", "/api/items", {"description": "x"})
        self.assertError(status, data, 400, "TITLE_REQUIRED")

    # ---- AC-03 ----

    def test_ac03_title_length_boundaries(self):
        one = self.post_item(title="字")
        self.assertEqual(one["title"], "字")
        exact80 = self.post_item(title="汉" * 80)
        self.assertEqual(len(exact80["title"]), 80)
        status, data = self.request("POST", "/api/items", {"title": "汉" * 81})
        self.assertError(status, data, 400, "TITLE_TOO_LONG")
        # 去空白后再计长度：81 字 + 两端空白仍按 81 拒绝；80 字 + 空白通过
        status, data = self.request(
            "POST", "/api/items", {"title": "  " + "汉" * 80 + "  "})
        self.assertEqual(status, 201)

    # ---- AC-04 ----

    def test_ac04_partial_update(self):
        item = self.post_item(title="写周报", description="每周五",
                              priority="low")
        time.sleep(1.05)  # 保证 updated_at 秒级可见刷新
        status, updated = self.request(
            "PUT", "/api/items/%d" % item["id"], {"status": "doing"})
        self.assertEqual(status, 200)
        self.assertEqual(updated["status"], "doing")
        self.assertEqual(updated["title"], "写周报")
        self.assertEqual(updated["description"], "每周五")
        self.assertEqual(updated["priority"], "low")
        self.assertEqual(updated["id"], item["id"])
        self.assertEqual(updated["created_at"], item["created_at"])
        self.assertGreater(updated["updated_at"], item["updated_at"])
        # 组合更新 title + priority
        status, updated2 = self.request(
            "PUT", "/api/items/%d" % item["id"],
            {"title": "  写月报  ", "priority": "high"})
        self.assertEqual(status, 200)
        self.assertEqual(updated2["title"], "写月报")
        self.assertEqual(updated2["priority"], "high")
        self.assertEqual(updated2["status"], "doing")  # 未提供字段保持原值

    # ---- AC-05 ----

    def test_ac05_delete_then_404(self):
        item = self.post_item(title="临时任务")
        status, data = self.request("DELETE", "/api/items/%d" % item["id"])
        self.assertEqual(status, 200)
        self.assertEqual(data, {"deleted": True, "id": item["id"]})
        status, data = self.request("GET", "/api/items/%d" % item["id"])
        self.assertError(status, data, 404, "ITEM_NOT_FOUND")
        status, data = self.request("DELETE", "/api/items/%d" % item["id"])
        self.assertError(status, data, 404, "ITEM_NOT_FOUND")

    # ---- AC-06 ----

    def test_ac06_not_found_and_invalid_id(self):
        for method, body in (("GET", None), ("PUT", {"status": "done"}),
                             ("DELETE", None)):
            status, data = self.request(method, "/api/items/999999", body)
            self.assertError(status, data, 404, "ITEM_NOT_FOUND")
        for bad_id in ("abc", "0", "-1", "1.5"):
            for method in ("GET", "DELETE"):
                status, data = self.request(method, "/api/items/" + bad_id)
                self.assertError(status, data, 400, "INVALID_ID")

    # ---- AC-07 ----

    def test_ac07_status_filter(self):
        self.post_item(title="A", status="todo")
        self.post_item(title="B", status="doing")
        self.post_item(title="C", status="done")
        self.post_item(title="D", status="doing")
        for st, expect in (("todo", 1), ("doing", 2), ("done", 1)):
            status, env = self.request("GET", "/api/items?status=" + st)
            self.assertEqual(status, 200)
            self.assertEqual(env["total"], expect)
            self.assertTrue(all(i["status"] == st for i in env["items"]))
        status, data = self.request("GET", "/api/items?status=xxx")
        self.assertError(status, data, 400, "INVALID_STATUS")

    # ---- AC-08 ----

    def test_ac08_keyword_search(self):
        self.post_item(title="Buy AbC milk", description="two boxes")
        self.post_item(title="写周报", description="每周五 100% 完成")
        self.post_item(title="50%_off\\deal", description="weird chars")
        # ASCII 大小写不敏感子串，命中 title 或 description（OR）
        for q, expect_titles in (("abc", {"Buy AbC milk"}),
                                 ("MILK", {"Buy AbC milk"}),
                                 ("two boxes", {"Buy AbC milk"}),
                                 ("周报", {"写周报"}),
                                 ("周五", {"写周报"})):
            status, env = self.request("GET", "/api/items?q=" + urllib.parse.quote(q))
            self.assertEqual(status, 200)
            self.assertEqual({i["title"] for i in env["items"]}, expect_titles,
                             "q=%r" % q)
        # % _ \ 按字面匹配（LIKE 转义）
        status, env = self.request(
            "GET", "/api/items?q=" + urllib.parse.quote("100%"))
        self.assertEqual({i["title"] for i in env["items"]}, {"写周报"})
        status, env = self.request(
            "GET", "/api/items?q=" + urllib.parse.quote("50%_"))
        self.assertEqual({i["title"] for i in env["items"]}, {"50%_off\\deal"})
        status, env = self.request(
            "GET", "/api/items?q=" + urllib.parse.quote("off\\d"))
        self.assertEqual({i["title"] for i in env["items"]}, {"50%_off\\deal"})
        # status + q 组合为 AND
        status, env = self.request(
            "GET", "/api/items?status=done&q=" + urllib.parse.quote("abc"))
        self.assertEqual(env["total"], 0)
        status, env = self.request(
            "GET", "/api/items?status=todo&q=" + urllib.parse.quote("abc"))
        self.assertEqual(env["total"], 1)
        # q 为空白等价未提供
        status, env_all = self.request("GET", "/api/items")
        status, env_blank = self.request("GET", "/api/items?q=%20%20")
        self.assertEqual(env_blank["total"], env_all["total"])

    # ---- AC-09 ----

    def test_ac09_pagination(self):
        for n in range(23):
            self.post_item(title="分页数据 %02d" % n)
        status, env = self.request("GET", "/api/items")
        self.assertEqual(status, 200)
        self.assertEqual(set(env.keys()),
                         {"items", "total", "page", "page_size", "pages"})
        self.assertEqual((env["total"], env["page"], env["page_size"],
                          env["pages"]), (23, 1, 10, 3))
        self.assertEqual(len(env["items"]), 10)
        status, env3 = self.request("GET", "/api/items?page=3")
        self.assertEqual(len(env3["items"]), 3)
        self.assertEqual(env3["pages"], 3)
        # 超界页：200 + 空 items，total/pages 不变
        status, env4 = self.request("GET", "/api/items?page=4")
        self.assertEqual(status, 200)
        self.assertEqual(env4["items"], [])
        self.assertEqual((env4["total"], env4["pages"]), (23, 3))
        # 非法分页参数
        for bad in ("page=0", "page=abc", "page_size=0", "page_size=101",
                    "page=-2", "page_size=abc"):
            status, data = self.request("GET", "/api/items?" + bad)
            self.assertError(status, data, 400, "INVALID_PAGINATION")
        # page_size=100 合法
        status, env = self.request("GET", "/api/items?page_size=100")
        self.assertEqual(status, 200)
        self.assertEqual(env["page_size"], 100)

    # ---- AC-10 ----

    def test_ac10_error_uniformity(self):
        status, data = self.request("POST", "/api/items", raw_body="{bad")
        self.assertError(status, data, 400, "INVALID_JSON")
        status, data = self.request("POST", "/api/items", raw_body="[1,2]")
        self.assertError(status, data, 400, "INVALID_JSON")
        status, data = self.request("POST", "/api/items",
                                    {"title": "x", "status": "nope"})
        self.assertError(status, data, 400, "INVALID_STATUS")
        status, data = self.request("POST", "/api/items",
                                    {"title": "x", "priority": "urgent"})
        self.assertError(status, data, 400, "INVALID_PRIORITY")
        item = self.post_item(title="占位")
        status, data = self.request("PUT", "/api/items/%d" % item["id"], {})
        self.assertError(status, data, 400, "NO_UPDATABLE_FIELDS")
        status, data = self.request("PUT", "/api/items/%d" % item["id"],
                                    {"unknown_field": 1})
        self.assertError(status, data, 400, "NO_UPDATABLE_FIELDS")
        status, data = self.request("POST", "/api/items",
                                    {"title": "x", "description": 123})
        self.assertError(status, data, 400, "VALIDATION_ERROR")
        status, data = self.request("GET", "/api/unknown")
        self.assertError(status, data, 404, "NOT_FOUND")
        status, data = self.request("GET", "/no-such-page")
        self.assertError(status, data, 404, "NOT_FOUND")
        status, data = self.request("POST", "/api/items/%d" % item["id"],
                                    {"title": "y"})
        self.assertError(status, data, 405, "METHOD_NOT_ALLOWED")
        status, data = self.request("DELETE", "/api/items")
        self.assertError(status, data, 405, "METHOD_NOT_ALLOWED")

    # ---- AC-11 ----

    def test_ac11_stable_order(self):
        ids = [self.post_item(title="排序 %d" % n)["id"] for n in range(6)]
        status, env = self.request("GET", "/api/items")
        self.assertEqual(status, 200)
        self.assertEqual([i["id"] for i in env["items"]],
                         list(reversed(ids)))

    # ---- 3.2 路径规范化与静态资源（支撑 AC-13/AC-19） ----

    def test_trailing_slash_and_static(self):
        item = self.post_item(title="斜杠测试")
        status, env = self.request("GET", "/api/items/")
        self.assertEqual(status, 200)
        status, one = self.request("GET", "/api/items/%d/" % item["id"])
        self.assertEqual(status, 200)
        self.assertEqual(one["id"], item["id"])

        req = urllib.request.Request(self.base + "/")
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/html", resp.headers["Content-Type"])
            html = resp.read().decode("utf-8")
        self.assertIn("/style.css", html)
        self.assertIn("/app.js", html)
        self.assertIn("width=device-width", html)

        for path, mime in (("/style.css", "text/css"),
                           ("/app.js", "text/javascript"),
                           ("/index.html", "text/html")):
            with urllib.request.urlopen(self.base + path, timeout=10) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn(mime, resp.headers["Content-Type"])
        # 路径穿越一律 404
        for bad in ("/../server.py", "/..%2fserver.py", "/static/index.html",
                    "/etc/passwd"):
            try:
                urllib.request.urlopen(self.base + bad, timeout=10)
                self.fail("expected 404 for " + bad)
            except urllib.error.HTTPError as exc:
                self.assertEqual(exc.code, 404)


class RestartPersistenceTestCase(unittest.TestCase):
    """AC-12：独立端口 + 独立 DB，验证 kill 后重启数据完整保留。"""

    def test_ac12_restart_persistence(self):
        tmpdir = tempfile.mkdtemp(prefix="issueboard-restart-")
        db_path = os.path.join(tmpdir, "items.db")
        proc, base = start_server(db_path)
        try:
            def call(method, path, body=None):
                data = (json.dumps(body).encode("utf-8")
                        if body is not None else None)
                req = urllib.request.Request(
                    base + path, data=data, method=method,
                    headers={"Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                except urllib.error.HTTPError as exc:
                    return exc.code, json.loads(exc.read().decode("utf-8"))

            a = call("POST", "/api/items", {"title": "保留A"})[1]
            b = call("POST", "/api/items", {"title": "保留B", "status": "doing"})[1]
            c = call("POST", "/api/items", {"title": "将被删除"})[1]
            call("PUT", "/api/items/%d" % b["id"], {"priority": "high",
                                                    "status": "done"})
            call("DELETE", "/api/items/%d" % c["id"])
            _, before = call("GET", "/api/items?page_size=100")

            # kill 进程（非正常退出）后以同一 DB 重启
            proc.kill()
            proc.wait(timeout=5)
            proc, base = start_server(db_path)

            status, after = call("GET", "/api/items?page_size=100")
            self.assertEqual(status, 200)
            self.assertEqual(after["total"], before["total"])
            self.assertEqual(after["items"], before["items"])  # 全部字段与 id 不变
            # 重启后新增：id 继续递增、不复用已删除 id
            new = call("POST", "/api/items", {"title": "重启后新增"})[1]
            all_ids = {a["id"], b["id"], c["id"]}
            self.assertNotIn(new["id"], all_ids)
            self.assertGreater(new["id"], max(all_ids))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
