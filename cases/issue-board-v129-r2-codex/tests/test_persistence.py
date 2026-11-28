"""持久化、库结构、启动契约与入口等价性测试。

覆盖 analysis 报告：
- AC-F1/F2 表结构与索引；
- AC-F3/F4（T13/T14）写后即提交与强杀重启后数据完整；
- 5.4 启动契约：``--host/--port/--db`` 默认值、就绪行格式、端口占用明确报错并非零退出；
- 三种等价启动入口：``python3 -m app`` / ``python3 -m app.server`` / ``python3 server.py``。

运行方式（在 case 目录内）：
    python3 -m unittest discover -s tests -v
所有数据库文件都在 ``tempfile.mkdtemp()`` 目录内，结束后整目录删除。
"""

import contextlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parents[1]
if str(CASE_DIR) not in sys.path:
    sys.path.insert(0, str(CASE_DIR))

from app import db as db_module  # noqa: E402
from app import server as server_module  # noqa: E402
from app import validation as validation_module  # noqa: E402

READY_RE = re.compile(r"^issue-board listening on http://(?P<host>[^:]+):(?P<port>\d+) db=(?P<db>.+)$")
SUBPROCESS_ENV = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")


def http_json(url, method="GET", body=None, timeout=10):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return response.status, (json.loads(raw.decode("utf-8")) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (json.loads(raw.decode("utf-8")) if raw else None)


class PersistenceTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="issue-board-persist-"))
        self.db_path = self.tmp_dir / "issues.db"
        self.processes = []

    def tearDown(self):
        for proc in self.processes:
            if proc.poll() is None:
                proc.kill()
            with contextlib.suppress(Exception):
                proc.wait(timeout=10)
            for stream in (proc.stdout, proc.stderr):
                with contextlib.suppress(Exception):
                    stream.close()
        self.processes.clear()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # ---------------- 子进程启动辅助 ----------------
    def start_process(self, entry, db_path=None, port=0, timeout=20):
        """启动服务子进程并等待就绪行，返回 (进程, 就绪行匹配对象, 基地址)。"""
        command = [sys.executable, "-B"] + entry + [
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--db",
            str(db_path or self.db_path),
        ]
        proc = subprocess.Popen(
            command,
            cwd=str(CASE_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=SUBPROCESS_ENV,
        )
        self.processes.append(proc)
        line = self.wait_for_ready(proc, timeout)
        match = READY_RE.match(line)
        self.assertIsNotNone(match, "就绪行格式不符合契约：%r" % line)
        base = "http://%s:%s" % (match.group("host"), match.group("port"))
        return proc, match, base

    def wait_for_ready(self, proc, timeout):
        deadline = time.time() + timeout
        while time.time() < deadline:
            line = proc.stdout.readline()
            if line:
                line = line.strip()
                if line.startswith("issue-board listening on "):
                    return line
                continue
            if proc.poll() is not None:
                raise AssertionError("服务进程意外退出（code=%s）：%s" % (proc.returncode, proc.stderr.read()))
            time.sleep(0.02)
        raise AssertionError("等待就绪行超时（%ss）" % timeout)

    # ---------------- AC-F4 / T13：强杀重启后数据完整 ----------------
    def test_restart_persistence_after_hard_kill(self):
        proc, match, base = self.start_process(["-m", "app.server"])
        self.assertEqual(match.group("db"), str(self.db_path.resolve()))

        samples = [
            {"title": "买牛奶"},
            {"title": "  写周报 \n", "status": "doing", "priority": "high"},
            {"title": "长" * 80, "status": "done", "priority": "low"},
            {"title": "<script>alert(1)</script>"},
            {"title": "50%_off", "priority": "high"},
        ]
        for payload in samples:
            status, _ = http_json(base + "/api/v1/items", "POST", payload)
            self.assertEqual(status, 201)

        status, before = http_json(base + "/api/v1/items?page_size=100")
        self.assertEqual(status, 200)
        self.assertEqual(before["total"], len(samples))

        # 写后即提交：进程仍活着时，用独立连接直接读库文件即可看到数据
        conn = sqlite3.connect(str(self.db_path))
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0], len(samples))
        finally:
            conn.close()

        proc.kill()  # SIGKILL：不给任何优雅退出机会
        self.assertEqual(proc.wait(timeout=10), -9)

        conn = sqlite3.connect(str(self.db_path))
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM items").fetchone()[0],
                len(samples),
                "强杀后数据库文件必须已包含全部记录",
            )
        finally:
            conn.close()

        _, _, base2 = self.start_process(["-m", "app.server"])
        status, after = http_json(base2 + "/api/v1/items?page_size=100")
        self.assertEqual(status, 200)
        self.assertEqual(after["total"], len(samples))
        self.assertEqual(after["items"], before["items"], "重启后六字段必须逐一相同")
        self.assertEqual([item["title"] for item in after["items"]],
                         [item["title"] for item in before["items"]])

    # ---------------- 5.4：三种入口等价 ----------------
    def test_entry_points_are_equivalent(self):
        entries = [["-m", "app"], ["-m", "app.server"], ["server.py"]]
        for index, entry in enumerate(entries):
            with self.subTest(entry=" ".join(entry)):
                db_path = self.tmp_dir / ("entry-%d.db" % index)
                proc, match, base = self.start_process(entry, db_path=db_path)
                self.assertEqual(match.group("db"), str(Path(db_path).resolve()))
                status, health = http_json(base + "/api/v1/health")
                self.assertEqual(status, 200)
                self.assertEqual(health["status"], "ok")
                status, created = http_json(base + "/api/v1/items", "POST", {"title": "入口等价"})
                self.assertEqual(status, 201)
                self.assertEqual(created["title"], "入口等价")
                proc.kill()
                proc.wait(timeout=10)

    def test_default_arguments(self):
        parser = server_module.build_arg_parser()
        args = parser.parse_args([])
        self.assertEqual(args.host, "127.0.0.1")
        self.assertEqual(args.port, 8000)
        self.assertEqual(args.db, "data/issues.db")

    def test_port_conflict_exits_non_zero_with_clear_error(self):
        busy = server_module.create_server("127.0.0.1", 0, str(self.tmp_dir / "busy.db"))
        port = busy.server_address[1]
        stderr = io.StringIO()
        try:
            with contextlib.redirect_stderr(stderr):
                code = server_module.main(
                    ["--host", "127.0.0.1", "--port", str(port), "--db", str(self.tmp_dir / "second.db")]
                )
        finally:
            busy.server_close()
        self.assertEqual(code, 1, "端口被占用必须非零退出")
        self.assertIn("启动失败", stderr.getvalue())
        self.assertIn(str(port), stderr.getvalue())

    # ---------------- AC-F1 / AC-F2：库结构与约束 ----------------
    def test_schema_matches_contract(self):
        conn = db_module.connect(self.db_path)
        try:
            db_module.init_schema(conn)
            columns = conn.execute("PRAGMA table_info(items)").fetchall()
        finally:
            conn.close()

        self.assertEqual([row[1] for row in columns], list(db_module.ITEM_FIELDS))
        by_name = {row[1]: row for row in columns}
        self.assertEqual(by_name["id"][5], 1, "id 必须是主键")
        for name in db_module.ITEM_FIELDS:
            if name == "id":
                continue  # INTEGER PRIMARY KEY 是 rowid 别名，PRAGMA 不标记 NOT NULL
            self.assertEqual(by_name[name][3], 1, "%s 必须是 NOT NULL" % name)
        self.assertEqual(by_name["status"][4], "'todo'")
        self.assertEqual(by_name["priority"][4], "'medium'")
        self.assertEqual(by_name["id"][2].upper(), "INTEGER")
        for name in ("title", "status", "priority", "created_at", "updated_at"):
            self.assertEqual(by_name[name][2].upper(), "TEXT")

        conn = db_module.connect(self.db_path)
        try:
            indexes = {row[1] for row in conn.execute("PRAGMA index_list(items)").fetchall()}
            ddl = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='items'"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertIn("idx_items_status", indexes)
        self.assertIn("idx_items_created", indexes)
        flat = re.sub(r"\s+", " ", ddl)
        self.assertIn("INTEGER PRIMARY KEY AUTOINCREMENT", flat)
        self.assertIn("CHECK (length(title) > 0 AND length(title) <= 80)", flat)
        self.assertIn("CHECK (status IN ('todo','doing','done'))", flat)
        self.assertIn("CHECK (priority IN ('low','medium','high'))", flat)

    def test_db_layer_roundtrip_and_pagination(self):
        conn = db_module.connect(self.db_path)
        try:
            db_module.init_schema(conn)
            for index in range(25):
                db_module.create_item(conn, "事项-%02d" % index, "todo", "medium")
        finally:
            conn.close()

        conn = db_module.connect(self.db_path)  # 重新打开：验证已落盘
        try:
            page = db_module.list_items(conn, page=1, page_size=10)
            self.assertEqual(page["total"], 25)
            self.assertEqual(page["total_pages"], 3)
            self.assertEqual(len(page["items"]), 10)
            self.assertEqual(db_module.list_items(conn, page=3, page_size=10)["total_pages"], 3)

            item = page["items"][0]
            updated = db_module.update_item(conn, item["id"], {"status": "done"})
            self.assertEqual(updated["status"], "done")
            self.assertEqual(updated["title"], item["title"])
            self.assertTrue(db_module.delete_item(conn, item["id"]))
            self.assertFalse(db_module.delete_item(conn, item["id"]))
            self.assertIsNone(db_module.get_item(conn, item["id"]))

            hits = db_module.list_items(conn, page=1, page_size=100, q="事项-0")
            self.assertEqual(hits["total"], 10)
        finally:
            conn.close()

    def test_unicode_title_is_stored_verbatim(self):
        raw = "  <img src=x onerror=alert(1)>  "
        conn = db_module.connect(self.db_path)
        try:
            db_module.init_schema(conn)
            item = db_module.create_item(conn, validation_module.normalize_title(raw), "todo", "medium")
        finally:
            conn.close()
        self.assertEqual(item["title"], raw.strip(), "服务端不得对标题做 HTML 转义")

        conn = sqlite3.connect(str(self.db_path))
        try:
            stored = conn.execute("SELECT title FROM items WHERE id = ?", (item["id"],)).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(stored, raw.strip())


if __name__ == "__main__":
    unittest.main(verbosity=2)
