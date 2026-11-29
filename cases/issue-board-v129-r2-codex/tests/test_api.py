"""HTTP 接口层测试：真实启动服务（临时数据库 + 系统分配端口），用 urllib 发真实请求。

覆盖 analysis 报告第 6 节校验表 V1–V25 与第 8 节 AC-C / AC-D / AC-E / AC-H 中可自动化的条目。

运行方式（在 case 目录内）：
    python3 -m unittest discover -s tests -v

测试数据库一律使用 ``tempfile.mkdtemp()``，绝不写默认 ``data/issues.db``，
结束时整目录删除，因此运行本测试不会污染仓库（AC-F6）。
"""

import json
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parents[1]
if str(CASE_DIR) not in sys.path:
    sys.path.insert(0, str(CASE_DIR))

from app import db as db_module  # noqa: E402  （需要先补 sys.path）
from app import server as server_module  # noqa: E402

TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
ITEM_FIELDS = ("id", "title", "status", "priority", "created_at", "updated_at")
TITLE_80 = "长" * 80
TITLE_81 = "长" * 81
TITLE_LONG_NO_SPACE = "无" * 80


class ApiTestCase(unittest.TestCase):
    """启动一个真实 HTTP 服务，所有断言基于实际网络响应。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = Path(tempfile.mkdtemp(prefix="issue-board-api-"))
        cls.db_path = cls.tmp_dir / "issues.db"
        cls.httpd = server_module.create_server("127.0.0.1", 0, str(cls.db_path))
        cls.thread = threading.Thread(
            target=cls.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=10)
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def setUp(self):
        conn = db_module.connect(self.db_path)
        try:
            conn.execute("DELETE FROM items")
            conn.execute("DELETE FROM sqlite_sequence WHERE name = 'items'")
            conn.commit()
        finally:
            conn.close()

    # ---------------- 请求辅助 ----------------
    def request(self, method, path, body=None, raw_body=None, headers=None):
        data = raw_body
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def call(self, method, path, body=None, raw_body=None, headers=None):
        status, headers_out, raw = self.request(
            method, path, body=body, raw_body=raw_body, headers=headers
        )
        payload = json.loads(raw.decode("utf-8")) if raw else None
        return status, headers_out, payload

    def create(self, title="买牛奶", **extra):
        payload = {"title": title}
        payload.update(extra)
        status, _, item = self.call("POST", "/api/v1/items", body=payload)
        self.assertEqual(status, 201, msg=str(item))
        return item

    def create_many(self, count, prefix="事项"):
        return [self.create("%s-%02d" % (prefix, index + 1)) for index in range(count)]

    def list_items(self, query=""):
        status, headers, payload = self.call("GET", "/api/v1/items" + query)
        self.assertEqual(status, 200, msg=str(payload))
        return payload

    def assert_error(self, result, status, code, field):
        got_status, _, payload = result
        self.assertEqual(got_status, status)
        self.assertIsInstance(payload, dict)
        self.assertEqual(list(payload.keys()), ["error"], "错误响应只能含 error 字段")
        error = payload["error"]
        self.assertEqual(set(error.keys()), {"code", "message", "field"})
        self.assertEqual(error["code"], code)
        self.assertEqual(error["field"], field)
        self.assertNotIn("items", payload)
        self.assertIsInstance(error["message"], str)
        self.assertTrue(error["message"], "错误 message 不得为空")
        return error["message"]

    def assert_item_shape(self, item):
        self.assertEqual(set(item.keys()), set(ITEM_FIELDS))
        self.assertIsInstance(item["id"], int)
        self.assertGreater(item["id"], 0)
        for name in ("title", "status", "priority", "created_at", "updated_at"):
            self.assertIsInstance(item[name], str, "%s 必须是字符串" % name)
            self.assertTrue(item[name], "%s 不得为空" % name)
        self.assertIn(item["status"], ("todo", "doing", "done"))
        self.assertIn(item["priority"], ("low", "medium", "high"))
        self.assertRegex(item["created_at"], TIMESTAMP_RE)
        self.assertRegex(item["updated_at"], TIMESTAMP_RE)
        self.assertLessEqual(item["created_at"], item["updated_at"])

    # ---------------- E1 健康探针 ----------------
    def test_health_endpoint(self):
        status, headers, payload = self.call("GET", "/api/v1/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertIn("version", payload)
        self.assertEqual(headers.get("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(headers.get("Cache-Control"), "no-store")

    # ---------------- E3 新增：V1/V2 与默认值 ----------------
    def test_create_returns_201_with_defaults(self):
        status, headers, item = self.call("POST", "/api/v1/items", body={"title": "买牛奶"})
        self.assertEqual(status, 201)
        self.assertEqual(headers.get("Content-Type"), "application/json; charset=utf-8")
        self.assert_item_shape(item)
        self.assertEqual(item["title"], "买牛奶")
        self.assertEqual(item["status"], "todo")
        self.assertEqual(item["priority"], "medium")
        self.assertEqual(item["created_at"], item["updated_at"])

    def test_create_strips_surrounding_whitespace(self):
        item = self.create("  买牛奶 \n\t")
        self.assertEqual(item["title"], "买牛奶")
        status, _, stored = self.call("GET", "/api/v1/items/%d" % item["id"])
        self.assertEqual(status, 200)
        self.assertEqual(stored["title"], "买牛奶")

    def test_create_keeps_inner_whitespace(self):
        self.assertEqual(self.create("买 牛奶")["title"], "买 牛奶")

    def test_create_rejects_blank_title(self):
        for payload in ({"title": "   "}, {"title": "\n\t "}, {}, {"title": ""}):
            message = self.assert_error(
                self.call("POST", "/api/v1/items", body=payload), 400, "VALIDATION_ERROR", "title"
            )
            self.assertIn("标题", message)

    def test_create_rejects_non_string_title(self):
        for payload in ({"title": 123}, {"title": None}, {"title": ["a"]}, {"title": True}):
            message = self.assert_error(
                self.call("POST", "/api/v1/items", body=payload), 400, "VALIDATION_ERROR", "title"
            )
            self.assertIn("字符串", message)

    def test_create_title_length_boundary(self):
        ok = self.create(TITLE_80)
        self.assertEqual(len(ok["title"]), 80)
        message = self.assert_error(
            self.call("POST", "/api/v1/items", body={"title": TITLE_81}),
            400,
            "VALIDATION_ERROR",
            "title",
        )
        self.assertIn("80", message)
        self.assertIn("81", message)

    def test_create_rejects_bad_status(self):
        for bad in ("TODO", "Todo", "finished", "", "待办"):
            message = self.assert_error(
                self.call("POST", "/api/v1/items", body={"title": "ok", "status": bad}),
                400,
                "VALIDATION_ERROR",
                "status",
            )
            self.assertIn("状态", message)
            self.assertIn("todo", message)

    def test_create_rejects_bad_priority(self):
        for bad in ("urgent", "HIGH", "", "中"):
            message = self.assert_error(
                self.call("POST", "/api/v1/items", body={"title": "ok", "priority": bad}),
                400,
                "VALIDATION_ERROR",
                "priority",
            )
            self.assertIn("优先级", message)

    def test_create_rejects_invalid_json(self):
        for raw in (b"", b"[1,2]", b'"str"', b"{bad json", b"null", b"123"):
            message = self.assert_error(
                self.call("POST", "/api/v1/items", raw_body=raw), 400, "INVALID_JSON", None
            )
            self.assertIn("JSON", message)

    def test_create_accepts_non_json_content_type(self):
        status, _, item = self.call(
            "POST",
            "/api/v1/items",
            raw_body=json.dumps({"title": "宽容 Content-Type"}).encode("utf-8"),
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 201)
        self.assertEqual(item["title"], "宽容 Content-Type")

    def test_create_ignores_unknown_fields(self):
        status, _, item = self.call(
            "POST", "/api/v1/items", body={"title": "忽略未知字段", "owner": "qa", "tags": ["a"]}
        )
        self.assertEqual(status, 201)
        self.assertEqual(set(item.keys()), set(ITEM_FIELDS))

    # ---------------- E2 列表：信封 / 排序 / 分页 ----------------
    def test_list_envelope_on_empty_database(self):
        payload = self.list_items()
        self.assertEqual(payload["items"], [])
        self.assertEqual(payload["page"], 1)
        self.assertEqual(payload["page_size"], 10)
        self.assertEqual(payload["total"], 0)
        self.assertEqual(payload["total_pages"], 1)
        for name in ("page", "page_size", "total", "total_pages"):
            self.assertIsInstance(payload[name], int)

    def test_list_sorting_is_newest_first(self):
        created = [self.create("排序-%d" % index)["id"] for index in range(3)]
        payload = self.list_items()
        self.assertEqual([item["id"] for item in payload["items"]], list(reversed(created)))
        self.assertEqual(payload["total"], 3)

    def test_pagination_math(self):
        created = self.create_many(25)
        first = self.list_items("?page=1&page_size=10")
        self.assertEqual(first["total"], 25)
        self.assertEqual(first["total_pages"], 3)
        self.assertEqual(len(first["items"]), 10)

        second = self.list_items("?page=2&page_size=10")
        third = self.list_items("?page=3&page_size=10")
        self.assertEqual(len(second["items"]), 10)
        self.assertEqual(len(third["items"]), 5)
        ids = [item["id"] for item in first["items"] + second["items"] + third["items"]]
        self.assertEqual(len(set(ids)), 25)
        self.assertEqual(sorted(ids), sorted(item["id"] for item in created))

        overflow = self.list_items("?page=99&page_size=10")
        self.assertEqual(overflow["items"], [])
        self.assertEqual(overflow["page"], 99)
        self.assertEqual(overflow["total"], 25)
        self.assertEqual(overflow["total_pages"], 3)

    def test_page_size_values_are_echoed(self):
        self.create_many(12)
        for size in (10, 20, 50, 100):
            payload = self.list_items("?page_size=%d" % size)
            self.assertEqual(payload["page_size"], size)
            self.assertEqual(len(payload["items"]), min(size, 12))

    def test_page_size_out_of_range(self):
        for bad in ("0", "101", "abc", "-5", "1.5"):
            message = self.assert_error(
                self.call("GET", "/api/v1/items?page_size=" + bad),
                400,
                "VALIDATION_ERROR",
                "page_size",
            )
            self.assertIn("每页", message)

    def test_page_out_of_range(self):
        for bad in ("0", "abc", "-1", "1.5"):
            message = self.assert_error(
                self.call("GET", "/api/v1/items?page=" + bad), 400, "VALIDATION_ERROR", "page"
            )
            self.assertIn("页", message)

    def test_status_filter(self):
        self.create("待办一", status="todo")
        self.create("进行一", status="doing")
        self.create("完成一", status="done")
        self.create("完成二", status="done")

        done = self.list_items("?status=done")
        self.assertEqual(done["total"], 2)
        self.assertEqual({item["status"] for item in done["items"]}, {"done"})

        self.assertEqual(self.list_items("?status=all")["total"], 4)
        self.assertEqual(self.list_items()["total"], 4)

        combined = self.list_items("?status=done&q=" + urllib.parse.quote("完成一"))
        self.assertEqual(combined["total"], 1)
        self.assertEqual(combined["items"][0]["title"], "完成一")

        message = self.assert_error(
            self.call("GET", "/api/v1/items?status=finished"), 400, "VALIDATION_ERROR", "status"
        )
        self.assertIn("状态", message)

    def test_search_is_substring_and_case_insensitive(self):
        self.create("Milk")
        self.create("买牛奶")
        hit = self.list_items("?q=MILK")
        self.assertEqual(hit["total"], 1)
        self.assertEqual(hit["items"][0]["title"], "Milk")
        self.assertEqual(self.list_items("?q=" + urllib.parse.quote("牛"))["total"], 1)
        self.assertEqual(
            self.list_items("?q=" + urllib.parse.quote("不存在关键词"))["total"], 0
        )

    def test_search_escapes_like_wildcards(self):
        self.create("50%_off")
        self.create("a_b")
        self.create("plain title")
        self.assertEqual(self.list_items("?q=%25")["total"], 1)
        self.assertEqual(self.list_items("?q=%25")["items"][0]["title"], "50%_off")
        percent_ids = {item["id"] for item in self.list_items("?q=%25")["items"]}
        self.assertEqual(len(percent_ids), 1)
        underscore = self.list_items("?q=_")
        self.assertEqual({item["title"] for item in underscore["items"]}, {"50%_off", "a_b"})

    def test_blank_keyword_means_no_filter(self):
        self.create_many(3)
        self.assertEqual(self.list_items("?q=%20%20")["total"], 3)
        self.assertEqual(self.list_items("?q=")["total"], 3)

    # ---------------- E4/E5/E6 单条读写与删除 ----------------
    def test_read_single_item_matches_list(self):
        item = self.create("单条读取", status="doing", priority="high")
        status, _, single = self.call("GET", "/api/v1/items/%d" % item["id"])
        self.assertEqual(status, 200)
        self.assertEqual(single, item)
        listed = self.list_items()["items"][0]
        self.assertEqual(listed, single)

    def test_invalid_id_and_not_found_are_distinct(self):
        for bad in ("abc", "0", "-1", "1.5", "", "1%20"):
            for method in ("GET", "PUT", "DELETE"):
                body = {"title": "x"} if method == "PUT" else None
                result = self.call(method, "/api/v1/items/" + bad, body=body)
                message = self.assert_error(result, 400, "INVALID_ID", "id")
                self.assertIn("正整数", message)

        existing = self.create("存在的事项")
        missing = existing["id"] + 1000
        for method in ("GET", "PUT", "DELETE"):
            body = {"title": "x"} if method == "PUT" else None
            message = self.assert_error(
                self.call(method, "/api/v1/items/%d" % missing, body=body), 404, "NOT_FOUND", "id"
            )
            self.assertIn("不存在", message)

    def test_put_partial_update_keeps_other_fields(self):
        item = self.create("部分更新", status="todo", priority="low")
        status, _, updated = self.call("PUT", "/api/v1/items/%d" % item["id"], body={"status": "done"})
        self.assertEqual(status, 200)
        self.assertEqual(updated["status"], "done")
        self.assertEqual(updated["title"], "部分更新")
        self.assertEqual(updated["priority"], "low")
        self.assertEqual(updated["id"], item["id"])
        self.assertEqual(updated["created_at"], item["created_at"])
        self.assertGreaterEqual(updated["updated_at"], item["updated_at"])
        self.assertRegex(updated["updated_at"], TIMESTAMP_RE)

    def test_put_rejects_empty_update(self):
        item = self.create("空更新")
        for payload in ({}, {"owner": "qa"}):
            message = self.assert_error(
                self.call("PUT", "/api/v1/items/%d" % item["id"], body=payload),
                400,
                "VALIDATION_ERROR",
                None,
            )
            self.assertIn("至少", message)

    def test_put_is_atomic_when_validation_fails(self):
        item = self.create("原子性", status="doing", priority="high")
        for payload in ({"title": "   "}, {"title": TITLE_81}, {"status": "DONE"}, {"priority": "urgent"}):
            self.assert_error(
                self.call("PUT", "/api/v1/items/%d" % item["id"], body=payload),
                400,
                "VALIDATION_ERROR",
                "title" if "title" in payload else ("status" if "status" in payload else "priority"),
            )
            _, _, after = self.call("GET", "/api/v1/items/%d" % item["id"])
            self.assertEqual(after, item, "校验失败时记录不得发生任何变化")

    def test_put_rejects_invalid_json(self):
        item = self.create("坏 JSON")
        self.assert_error(
            self.call("PUT", "/api/v1/items/%d" % item["id"], raw_body=b"{bad"),
            400,
            "INVALID_JSON",
            None,
        )

    def test_delete_returns_204_then_404(self):
        item = self.create("待删除")
        status, headers, raw = self.request("DELETE", "/api/v1/items/%d" % item["id"])
        self.assertEqual(status, 204)
        self.assertEqual(raw, b"", "204 响应体必须为空")
        self.assertIn(headers.get("Content-Length"), (None, "0"), "204 不得携带响应体")

        result = self.call("DELETE", "/api/v1/items/%d" % item["id"])
        self.assert_error(result, 404, "NOT_FOUND", "id")
        self.assertEqual(self.list_items()["total"], 0)

    def test_ids_are_not_reused_after_delete(self):
        first = self.create("第一条")
        self.request("DELETE", "/api/v1/items/%d" % first["id"])
        second = self.create("第二条")
        self.assertGreater(second["id"], first["id"])

    # ---------------- 路由与方法 ----------------
    def test_method_not_allowed_includes_allow_header(self):
        item = self.create("方法不允许")
        status, headers, payload = self.call("POST", "/api/v1/items/%d" % item["id"], body={})
        message = self.assert_error((status, headers, payload), 405, "METHOD_NOT_ALLOWED", None)
        self.assertIn("方法", message)
        allow = headers.get("Allow") or ""
        for method in ("GET", "PUT", "DELETE"):
            self.assertIn(method, allow)

        status, headers, payload = self.call("DELETE", "/api/v1/items")
        self.assert_error((status, headers, payload), 405, "METHOD_NOT_ALLOWED", None)
        self.assertIn("POST", headers.get("Allow") or "")

    def test_unknown_api_path_returns_404(self):
        for path in ("/api/v1/nope", "/api/v1/item", "/api/v1/items/1/tags", "/api/v2/items"):
            message = self.assert_error(self.call("GET", path), 404, "NOT_FOUND", None)
            self.assertIn("不存在", message)

    def test_path_traversal_is_blocked(self):
        for path in (
            "/../../etc/passwd",
            "/..%2f..%2fetc/passwd",
            "/%2e%2e/%2e%2e/etc/passwd",
            "/../server.py",
            "/static/../../app/db.py",
        ):
            status, _, raw = self.request("GET", path)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"root:", raw)
            self.assertNotIn(b"import sqlite3", raw)
            payload = json.loads(raw.decode("utf-8"))
            self.assertEqual(payload["error"]["code"], "NOT_FOUND")

    # ---------------- E7 静态资源 ----------------
    def test_static_assets_are_served_with_correct_mime(self):
        cases = (
            ("/", "text/html; charset=utf-8", b"item-list"),
            ("/index.html", "text/html; charset=utf-8", b"item-form"),
            ("/styles.css", "text/css; charset=utf-8", b".item-row"),
            ("/app.js", "application/javascript; charset=utf-8", b"loadList"),
        )
        for path, content_type, needle in cases:
            status, headers, raw = self.request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertEqual(headers.get("Content-Type"), content_type, path)
            self.assertIn(needle, raw, path)

        status, _, raw = self.request("GET", "/missing.html")
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(raw.decode("utf-8"))["error"]["code"], "NOT_FOUND")

    def test_static_files_have_no_external_references(self):
        static_dir = CASE_DIR / "app" / "static"
        for name in ("index.html", "styles.css", "app.js"):
            text = (static_dir / name).read_text(encoding="utf-8")
            for needle in ("http://", "https://", "//cdn"):
                self.assertNotIn(needle, text, "%s 不得引用外部资源" % name)

    def test_html_uses_text_content_rendering(self):
        text = (CASE_DIR / "app" / "static" / "app.js").read_text(encoding="utf-8")
        for needle in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(needle, text, "用户文本必须通过 textContent 渲染")

    # ---------------- 响应结构与落盘 ----------------
    def test_error_and_success_payload_shapes(self):
        _, _, failure = self.call("POST", "/api/v1/items", body={"title": ""})
        self.assertEqual(list(failure.keys()), ["error"])
        item = self.create("结构校验")
        self.assertNotIn("error", item)
        listing = self.list_items()
        self.assertNotIn("error", listing)
        self.assertEqual(
            set(listing.keys()), {"items", "page", "page_size", "total", "total_pages"}
        )
        _, _, single = self.call("GET", "/api/v1/items/%d" % item["id"])
        self.assertNotIn("error", single)

    def test_write_is_committed_before_response(self):
        item = self.create("写后即提交")
        conn = sqlite3.connect(str(self.db_path))
        try:
            row = conn.execute(
                "SELECT title, status, priority FROM items WHERE id = ?", (item["id"],)
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row, ("写后即提交", "todo", "medium"))

    def test_payload_too_large(self):
        huge = b'{"title":"' + b"x" * (70 * 1024) + b'"}'
        status, _, payload = self.call("POST", "/api/v1/items", raw_body=huge)
        self.assertEqual(status, 413)
        self.assertEqual(payload["error"]["code"], "PAYLOAD_TOO_LARGE")
        self.assertEqual(self.list_items()["total"], 0)

    def test_concurrent_writes(self):
        def post(index):
            return self.call("POST", "/api/v1/items", body={"title": "并发-%02d" % index})

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(post, range(10)))

        for status, _, payload in results:
            self.assertEqual(status, 201, msg=str(payload))
        ids = [payload["id"] for _, _, payload in results]
        self.assertEqual(len(set(ids)), 10)
        listing = self.list_items("?page_size=100")
        self.assertEqual(listing["total"], 10)

    def test_head_requests_have_no_body(self):
        status, headers, raw = self.request("HEAD", "/api/v1/health")
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"")
        self.assertEqual(headers.get("Content-Type"), "application/json; charset=utf-8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
