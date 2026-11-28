#!/usr/bin/env python3
"""开发自测脚本（stdlib unittest，可独立运行）。

覆盖 analysis.md 第 2.5 节边界用例（B1-B18）的 API 部分、错误码表（2.4）、
以及第 3.3 节重启持久化口径。

运行方式（任选其一）::

    python3 tests/test_api.py
    python3 -m unittest discover -s tests -v

测试会在临时目录创建独立 SQLite 库，并在随机可用端口启动真实 HTTP 服务，
通过 urllib 发起请求，验证端到端行为。测试结束自动清理。
"""

from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# 让测试可独立运行：把项目根目录加入 sys.path。
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from http.server import ThreadingHTTPServer
except ImportError:  # pragma: no cover
    from socketserver import ThreadingMixIn
    from http.server import HTTPServer

    class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
        daemon_threads = True

from app import db
from app.handler import IssueBoardHandler


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Server:
    """在后台线程运行 HTTP 服务，绑定到临时 DB。"""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        IssueBoardHandler.db_path = db_path
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), IssueBoardHandler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        self._wait_ready()

    def _wait_ready(self, timeout=10.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base}/api/health", timeout=1) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.05)
        raise RuntimeError("服务启动超时")

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def request(base, method, path, body=None, raw_body=None, content_type="application/json; charset=utf-8"):
    """发起 HTTP 请求，返回 (status, parsed_json_or_None, text)。"""
    url = base + path
    data = None
    headers = {}
    if raw_body is not None:
        data = raw_body if isinstance(raw_body, (bytes, bytearray)) else raw_body.encode("utf-8")
        headers["Content-Type"] = content_type
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            text = resp.read().decode("utf-8")
            status = resp.status
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8")
        status = e.code
    parsed = None
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        parsed = None
    return status, parsed, text


class ApiTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="issueboard-test-")
        cls.db_path = Path(cls.tmpdir) / "issues.db"
        conn = db.open_initialized(cls.db_path)
        conn.close()
        cls.server = _Server(cls.db_path)
        cls.server.start()
        cls.base = cls.server.base

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        # 每个用例前清空表，保证隔离。
        conn = db.open_initialized(self.db_path)
        try:
            conn.execute("DELETE FROM issues")
            conn.execute("DELETE FROM sqlite_sequence WHERE name='issues'")
            conn.commit()
        finally:
            conn.close()

    # ---- 辅助 ----
    def create(self, **kwargs):
        return request(self.base, "POST", "/api/issues", body=kwargs)

    def assertError(self, status, payload, code):  # noqa: N802
        self.assertEqual(status, payload and payload.get("error", {}).get("code") and status)
        self.assertIsNotNone(payload, "错误响应必须为 JSON")
        self.assertIn("error", payload)
        self.assertEqual(payload["error"]["code"], code)
        self.assertTrue(payload["error"].get("message"))


class TestCreateValidation(ApiTestBase):
    def test_ac01_valid_create_returns_201_and_strips_title(self):
        status, payload, _ = self.create(title="  你好  ", description="desc", priority="high")
        self.assertEqual(status, 201)
        self.assertEqual(payload["title"], "你好")  # B4 strip
        self.assertEqual(payload["status"], "todo")  # 默认
        self.assertEqual(payload["priority"], "high")
        self.assertEqual(payload["created_at"], payload["updated_at"])
        self.assertIsInstance(payload["id"], int)

    def test_b1_title_exactly_80_ok(self):
        title = "字" * 80
        status, payload, _ = self.create(title=title)
        self.assertEqual(status, 201)
        self.assertEqual(len(payload["title"]), 80)

    def test_b1_ascii_title_exactly_80_ok(self):
        title = "a" * 80
        status, _, _ = self.create(title=title)
        self.assertEqual(status, 201)

    def test_b2_title_81_too_long(self):
        status, payload, _ = self.create(title="字" * 81)
        self.assertEqual(status, 400)
        self.assertError(status, payload, "TITLE_TOO_LONG")

    def test_b3_blank_title_required(self):
        for blank in ["   ", "\t\n", ""]:
            status, payload, _ = self.create(title=blank)
            self.assertEqual(status, 400)
            self.assertError(status, payload, "TITLE_REQUIRED")

    def test_b5_missing_title(self):
        status, payload, _ = self.create(description="no title")
        self.assertEqual(status, 400)
        self.assertError(status, payload, "TITLE_REQUIRED")

    def test_b5_invalid_json_body(self):
        status, payload, _ = request(self.base, "POST", "/api/issues", raw_body="{not json")
        self.assertEqual(status, 400)
        self.assertError(status, payload, "INVALID_JSON")

    def test_b5_empty_body(self):
        status, payload, _ = request(self.base, "POST", "/api/issues", raw_body="")
        self.assertEqual(status, 400)
        self.assertError(status, payload, "INVALID_JSON")

    def test_b6_invalid_status_priority(self):
        status, payload, _ = self.create(title="x", status="doing")
        self.assertEqual(status, 400)
        self.assertError(status, payload, "INVALID_STATUS")
        status, payload, _ = self.create(title="x", priority="urgent")
        self.assertEqual(status, 400)
        self.assertError(status, payload, "INVALID_PRIORITY")

    def test_invalid_description_type(self):
        status, payload, _ = self.create(title="x", description=123)
        self.assertEqual(status, 400)
        self.assertError(status, payload, "INVALID_DESCRIPTION")

    def test_description_too_long(self):
        status, payload, _ = self.create(title="x", description="a" * 2001)
        self.assertEqual(status, 400)
        self.assertError(status, payload, "DESCRIPTION_TOO_LONG")

    def test_unknown_fields_ignored(self):
        status, payload, _ = self.create(title="x", extra_field="ignored")
        self.assertEqual(status, 201)
        self.assertNotIn("extra_field", payload)


class TestDetailUpdateDelete(ApiTestBase):
    def test_b7_get_missing_404(self):
        status, payload, _ = request(self.base, "GET", "/api/issues/999999")
        self.assertEqual(status, 404)
        self.assertError(status, payload, "ISSUE_NOT_FOUND")

    def test_b7_put_missing_404(self):
        status, payload, _ = request(self.base, "PUT", "/api/issues/999999", body={"title": "x"})
        self.assertEqual(status, 404)
        self.assertError(status, payload, "ISSUE_NOT_FOUND")

    def test_b7_delete_missing_404(self):
        status, payload, _ = request(self.base, "DELETE", "/api/issues/999999")
        self.assertEqual(status, 404)
        self.assertError(status, payload, "ISSUE_NOT_FOUND")

    def test_b8_invalid_id(self):
        for bad in ["abc", "0", "-1"]:
            status, payload, _ = request(self.base, "GET", f"/api/issues/{bad}")
            self.assertEqual(status, 400, f"id={bad} 应 400")
            self.assertError(status, payload, "INVALID_ID")

    def test_ac06_partial_update_and_timestamp(self):
        _, created, _ = self.create(title="原标题", description="d", status="todo", priority="low")
        iid = created["id"]
        time.sleep(1.1)  # 确保 updated_at 变化（秒级）
        status, updated, _ = request(self.base, "PUT", f"/api/issues/{iid}", body={"status": "done"})
        self.assertEqual(status, 200)
        self.assertEqual(updated["status"], "done")
        self.assertEqual(updated["title"], "原标题")  # 未给字段不变
        self.assertEqual(updated["priority"], "low")
        self.assertEqual(updated["created_at"], created["created_at"])
        self.assertNotEqual(updated["updated_at"], created["updated_at"])

    def test_b9_empty_update(self):
        _, created, _ = self.create(title="x")
        status, payload, _ = request(self.base, "PUT", f"/api/issues/{created['id']}", body={})
        self.assertEqual(status, 400)
        self.assertError(status, payload, "EMPTY_UPDATE")

    def test_b9_only_unknown_fields_empty_update(self):
        _, created, _ = self.create(title="x")
        status, payload, _ = request(self.base, "PUT", f"/api/issues/{created['id']}", body={"foo": 1})
        self.assertEqual(status, 400)
        self.assertError(status, payload, "EMPTY_UPDATE")

    def test_b10_atomic_mixed_update(self):
        _, created, _ = self.create(title="原标题", status="todo")
        iid = created["id"]
        status, payload, _ = request(
            self.base, "PUT", f"/api/issues/{iid}", body={"title": "新标题", "status": "bogus"}
        )
        self.assertEqual(status, 400)
        self.assertError(status, payload, "INVALID_STATUS")
        # 记录完全未变更
        _, after, _ = request(self.base, "GET", f"/api/issues/{iid}")
        self.assertEqual(after["title"], "原标题")
        self.assertEqual(after["status"], "todo")
        self.assertEqual(after["updated_at"], created["updated_at"])

    def test_ac07_all_status_transitions(self):
        _, created, _ = self.create(title="x", status="todo")
        iid = created["id"]
        for new_status in ["in_progress", "done", "todo"]:  # 含回退
            status, updated, _ = request(self.base, "PUT", f"/api/issues/{iid}", body={"status": new_status})
            self.assertEqual(status, 200)
            self.assertEqual(updated["status"], new_status)

    def test_b11_delete_twice(self):
        _, created, _ = self.create(title="x")
        iid = created["id"]
        status, payload, _ = request(self.base, "DELETE", f"/api/issues/{iid}")
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"ok": True, "id": iid})
        status, payload, _ = request(self.base, "DELETE", f"/api/issues/{iid}")
        self.assertEqual(status, 404)
        self.assertError(status, payload, "ISSUE_NOT_FOUND")


class TestListSearchPaging(ApiTestBase):
    def _seed(self, n):
        ids = []
        for i in range(n):
            _, created, _ = self.create(title=f"事项 {i}", description=f"描述 {i}")
            ids.append(created["id"])
            time.sleep(0.01)
        return ids

    def test_ac09_default_paging_and_sort(self):
        self._seed(12)
        status, payload, _ = request(self.base, "GET", "/api/issues")
        self.assertEqual(status, 200)
        self.assertEqual(payload["page"], 1)
        self.assertEqual(payload["page_size"], 10)
        self.assertEqual(payload["total"], 12)
        self.assertEqual(payload["total_pages"], 2)
        self.assertEqual(len(payload["items"]), 10)
        # 排序 created_at DESC, id DESC → 第一条应为最新
        self.assertGreater(payload["items"][0]["id"], payload["items"][-1]["id"])

    def test_b18_page2_no_overlap(self):
        self._seed(12)
        _, p1, _ = request(self.base, "GET", "/api/issues?page=1&page_size=10")
        _, p2, _ = request(self.base, "GET", "/api/issues?page=2&page_size=10")
        ids1 = {i["id"] for i in p1["items"]}
        ids2 = {i["id"] for i in p2["items"]}
        self.assertEqual(len(p2["items"]), 2)
        self.assertEqual(p2["total"], 12)
        self.assertEqual(p2["total_pages"], 2)
        self.assertFalse(ids1 & ids2)  # 无重复
        self.assertEqual(len(ids1 | ids2), 12)  # 无遗漏

    def test_b12_invalid_paging(self):
        for qs, code in [
            ("page=0", "INVALID_PAGE"),
            ("page=-1", "INVALID_PAGE"),
            ("page=x", "INVALID_PAGE"),
            ("page_size=0", "INVALID_PAGE_SIZE"),
            ("page_size=101", "INVALID_PAGE_SIZE"),
            ("page_size=x", "INVALID_PAGE_SIZE"),
        ]:
            status, payload, _ = request(self.base, "GET", f"/api/issues?{qs}")
            self.assertEqual(status, 400, f"{qs} 应 400")
            self.assertError(status, payload, code)

    def test_b13_page_beyond_last(self):
        self._seed(3)
        status, payload, _ = request(self.base, "GET", "/api/issues?page=5&page_size=10")
        self.assertEqual(status, 200)
        self.assertEqual(payload["items"], [])
        self.assertEqual(payload["total"], 3)

    def test_invalid_status_filter(self):
        status, payload, _ = request(self.base, "GET", "/api/issues?status=bogus")
        self.assertEqual(status, 400)
        self.assertError(status, payload, "INVALID_STATUS")

    def test_ac11_keyword_matches_title_or_desc_case_insensitive(self):
        self.create(title="Hello World", description="abc")
        self.create(title="其他", description="hello there")
        self.create(title="无关", description="无关")
        # 命中 title（大小写不敏感）
        _, payload, _ = request(self.base, "GET", "/api/issues?keyword=" + urllib.parse.quote("hello"))
        self.assertEqual(payload["total"], 2)

    def test_b14_like_wildcard_literal(self):
        self.create(title="100% 完成", description="")
        self.create(title="普通标题", description="")
        _, payload, _ = request(self.base, "GET", "/api/issues?keyword=" + urllib.parse.quote("100%"))
        self.assertEqual(payload["total"], 1)
        self.assertIn("100%", payload["items"][0]["title"])

    def test_b17_keyword_and_status_intersection(self):
        _, a, _ = self.create(title="关键词A", status="todo")
        self.create(title="关键词B", status="done")
        self.create(title="无关C", status="todo")
        qs = "keyword=" + urllib.parse.quote("关键词") + "&status=todo"
        _, payload, _ = request(self.base, "GET", f"/api/issues?{qs}")
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["items"][0]["id"], a["id"])

    def test_status_filter(self):
        self.create(title="a", status="todo")
        self.create(title="b", status="done")
        self.create(title="c", status="done")
        _, payload, _ = request(self.base, "GET", "/api/issues?status=done")
        self.assertEqual(payload["total"], 2)


class TestMetaHealthStaticRouting(ApiTestBase):
    def test_meta(self):
        status, payload, _ = request(self.base, "GET", "/api/meta")
        self.assertEqual(status, 200)
        self.assertEqual([s["value"] for s in payload["statuses"]], ["todo", "in_progress", "done"])
        self.assertEqual([p["value"] for p in payload["priorities"]], ["high", "medium", "low"])
        self.assertEqual(payload["title_max_length"], 80)
        self.assertEqual(payload["page_size_default"], 10)

    def test_health(self):
        status, payload, _ = request(self.base, "GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"ok": True})

    def test_static_index(self):
        status, _, text = request(self.base, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("事项管理", text)

    def test_static_css_js(self):
        for path in ["/style.css", "/app.js"]:
            status, _, text = request(self.base, "GET", path)
            self.assertEqual(status, 200, f"{path} 应 200")
            self.assertTrue(len(text) > 0)

    def test_static_traversal_blocked(self):
        for path in ["/../server.py", "/%2e%2e/server.py", "/unknown.txt", "/data/issues.db"]:
            status, _, _ = request(self.base, "GET", path)
            self.assertEqual(status, 404, f"{path} 应 404")

    def test_ac12_unknown_api_404(self):
        status, payload, _ = request(self.base, "GET", "/api/unknown")
        self.assertEqual(status, 404)
        self.assertError(status, payload, "PATH_NOT_FOUND")

    def test_ac12_method_not_allowed(self):
        status, payload, _ = request(self.base, "DELETE", "/api/issues")
        self.assertEqual(status, 405)
        self.assertError(status, payload, "METHOD_NOT_ALLOWED")

    def test_error_structure_uniform(self):
        status, payload, _ = request(self.base, "GET", "/api/issues/abc")
        self.assertEqual(status, 400)
        self.assertEqual(set(payload.keys()), {"error"})
        self.assertEqual(set(payload["error"].keys()), {"code", "message"})


class TestInjectionAndXSS(ApiTestBase):
    def test_ac14_sql_injection_literal(self):
        payload_in = "' OR 1=1 --"
        status, created, _ = self.create(title=payload_in, description="x")
        self.assertEqual(status, 201)
        _, got, _ = request(self.base, "GET", f"/api/issues/{created['id']}")
        self.assertEqual(got["title"], payload_in)
        # 全表不应被 "OR 1=1" 泄露为异常计数
        _, listing, _ = request(self.base, "GET", "/api/issues")
        self.assertEqual(listing["total"], 1)

    def test_b15_xss_payload_stored_verbatim(self):
        xss_title = "<img src=x onerror=alert(1)>"
        xss_desc = "<script>alert(1)</script>"
        status, created, _ = self.create(title=xss_title, description=xss_desc)
        self.assertEqual(status, 201)
        _, got, _ = request(self.base, "GET", f"/api/issues/{created['id']}")
        self.assertEqual(got["title"], xss_title)
        self.assertEqual(got["description"], xss_desc)


class TestPersistenceRestart(unittest.TestCase):
    """AC-13：按 3.3 口径重启服务后数据完整一致。"""

    def test_persistence_across_restart(self):
        tmpdir = tempfile.mkdtemp(prefix="issueboard-persist-")
        db_path = Path(tmpdir) / "issues.db"

        # --- 第一次启动 ---
        s1 = _Server(db_path)
        conn = db.open_initialized(db_path)
        conn.close()
        s1.start()
        base = s1.base
        try:
            _, a, _ = request(base, "POST", "/api/issues", body={"title": "中文标题", "status": "todo", "priority": "high"})
            _, b, _ = request(base, "POST", "/api/issues", body={"title": "Second", "status": "in_progress", "priority": "low"})
            _, c, _ = request(base, "POST", "/api/issues", body={"title": "将被删除", "status": "done"})
            # 编辑其一
            time.sleep(1.1)
            _, a_edited, _ = request(base, "PUT", f"/api/issues/{a['id']}", body={"status": "done", "title": "中文标题(改)"})
            # 删除另一
            request(base, "DELETE", f"/api/issues/{c['id']}")
            _, before, _ = request(base, "GET", "/api/issues")
        finally:
            s1.stop()  # 终止服务进程（此处为线程 httpd）

        # --- 重新启动（同一 DB 路径）---
        s2 = _Server(db_path)
        s2.start()
        base2 = s2.base
        try:
            _, after, _ = request(base2, "GET", "/api/issues")
            self.assertEqual(after["total"], before["total"])
            self.assertEqual(after["total"], 2)
            by_id = {i["id"]: i for i in after["items"]}
            self.assertIn(a["id"], by_id)
            self.assertIn(b["id"], by_id)
            self.assertNotIn(c["id"], by_id)  # 删除项不复现
            # 编辑结果保留
            self.assertEqual(by_id[a["id"]]["title"], "中文标题(改)")
            self.assertEqual(by_id[a["id"]]["status"], "done")
            # updated_at 保持重启前的值
            self.assertEqual(by_id[a["id"]]["updated_at"], a_edited["updated_at"])
            self.assertEqual(by_id[a["id"]]["created_at"], a_edited["created_at"])
            # 未改动项字段一致
            self.assertEqual(by_id[b["id"]]["title"], "Second")
            self.assertEqual(by_id[b["id"]]["status"], "in_progress")
        finally:
            s2.stop()

        # 清理临时目录
        for name in os.listdir(tmpdir):
            try:
                os.remove(Path(tmpdir) / name)
            except OSError:
                pass
        try:
            os.rmdir(tmpdir)
        except OSError:
            pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
