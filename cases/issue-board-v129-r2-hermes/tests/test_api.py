#!/usr/bin/env python3
"""Issue Board API self-test suite (covers acceptance criteria A1–A12).

Runs the real server as a subprocess on an ephemeral port with a temporary
SQLite database (isolated from data/board.db), exercises the REST API with
urllib, verifies persistence across a full process restart, and prints a
PASS/FAIL line per check plus a summary. Exit code 0 iff all checks pass.

Usage: python3 tests/test_api.py
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_PY = os.path.join(BASE_DIR, "server.py")

RESULTS = []


def check(name, cond, detail=""):
    ok = bool(cond)
    RESULTS.append((name, ok))
    line = ("PASS  " if ok else "FAIL  ") + name
    if not ok and detail:
        line += "  <-- " + str(detail)
    print(line, flush=True)
    return ok


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class ServerProc:
    def __init__(self, port, db_path):
        self.port = port
        self.db_path = db_path
        self.proc = None

    def start(self):
        self.proc = subprocess.Popen(
            [sys.executable, SERVER_PY,
             "--host", "127.0.0.1", "--port", str(self.port),
             "--db", self.db_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 15
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("server exited early with code %s"
                                   % self.proc.returncode)
            try:
                with socket.create_connection(("127.0.0.1", self.port), 0.5):
                    return
            except OSError:
                time.sleep(0.15)
        raise RuntimeError("server did not become ready")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        self.proc = None


def api(base, method, path, payload=None, raw_body=None):
    """Perform an HTTP request; return (status_code, parsed_json_or_None)."""
    url = base + path
    headers = {}
    data = None
    if raw_body is not None:
        data = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
        headers["Content-Type"] = "application/json"
    elif payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read()
            try:
                parsed = json.loads(body.decode("utf-8")) if body else None
            except Exception:
                parsed = None  # non-JSON body (e.g. HTML) — status still valid
            return resp.status, parsed
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            parsed = json.loads(body.decode("utf-8")) if body else None
        except Exception:
            parsed = {"_raw": body.decode("utf-8", errors="replace")}
        return e.code, parsed


def err_fields(resp):
    """Extract (code, message, field) from a structured error response."""
    data = resp[1] or {}
    err = data.get("error") or {}
    return err.get("code"), err.get("message"), err.get("field")


def main():
    port = free_port()
    tmpdir = tempfile.mkdtemp(prefix="issue-board-test-")
    db_path = os.path.join(tmpdir, "board.db")
    base = "http://127.0.0.1:%d" % port

    srv = ServerProc(port, db_path)
    srv.start()
    print("Server started on %s (db: %s)\n" % (base, db_path), flush=True)

    try:
        run_checks(base, srv, port, db_path)
    finally:
        srv.stop()
        shutil.rmtree(tmpdir, ignore_errors=True)

    failed = [name for name, ok in RESULTS if not ok]
    print("\n%d checks, %d passed, %d failed"
          % (len(RESULTS), len(RESULTS) - len(failed), len(failed)))
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    print("ALL PASS")
    return 0


def run_checks(base, srv, port, db_path):
    # ---- Static frontend ------------------------------------------------
    status, _ = api(base, "GET", "/")  # index.html is HTML; just check status
    check("S1 GET / serves index.html with 200", status == 200, status)

    # ---- A1: POST valid -> 201 with server-generated fields --------------
    st, item = api(base, "POST", "/api/items",
                   {"title": "第一条事项", "priority": "high",
                    "description": "描述A"})
    ok = (st == 201 and isinstance(item, dict) and isinstance(item.get("id"), int)
          and item.get("created_at") and item.get("updated_at")
          and item.get("title") == "第一条事项"
          and item.get("status") == "todo" and item.get("priority") == "high")
    check("A1 POST valid -> 201 with id/created_at/updated_at", ok, (st, item))
    id_a1 = item["id"] if isinstance(item, dict) else None

    # ---- A2: title is stripped ------------------------------------------
    st, item = api(base, "POST", "/api/items", {"title": "  hello  "})
    check("A2 POST ' hello ' -> stored title == 'hello'",
          st == 201 and item.get("title") == "hello", (st, item))
    id_a2 = item["id"]

    # ---- A3: empty / blank / missing / non-string title -> 400 field=title
    for label, payload in [
        ("empty string", {"title": ""}),
        ("whitespace only", {"title": "    "}),
        ("missing", {}),
        ("null", {"title": None}),
        ("non-string", {"title": 123}),
    ]:
        st, resp = api(base, "POST", "/api/items", payload)
        code, msg, field = err_fields((st, resp))
        check("A3 POST title %s -> 400 VALIDATION_ERROR field=title" % label,
              st == 400 and code == "VALIDATION_ERROR" and field == "title",
              (st, resp))

    # ---- A4: 80 chars ok, 81 chars rejected (Unicode chars) --------------
    title80 = "字" * 80
    st, item80 = api(base, "POST", "/api/items", {"title": title80})
    check("A4 POST title of exactly 80 chars -> 201",
          st == 201 and item80.get("title") == title80, (st, item80))
    st, resp = api(base, "POST", "/api/items", {"title": "字" * 81})
    code, msg, field = err_fields((st, resp))
    check("A4 POST title of 81 chars -> 400 field=title",
          st == 400 and field == "title", (st, resp))

    # ---- A5: invalid status / priority enums -> 400 with field -----------
    st, resp = api(base, "POST", "/api/items", {"title": "x", "status": "bogus"})
    code, msg, field = err_fields((st, resp))
    check("A5 POST invalid status -> 400 field=status",
          st == 400 and code == "VALIDATION_ERROR" and field == "status", (st, resp))
    st, resp = api(base, "POST", "/api/items", {"title": "x", "priority": "urgent"})
    code, msg, field = err_fields((st, resp))
    check("A5 POST invalid priority -> 400 field=priority",
          st == 400 and field == "priority", (st, resp))
    st, resp = api(base, "PUT", "/api/items/%d" % id_a1, {"status": "nope"})
    code, msg, field = err_fields((st, resp))
    check("A5 PUT invalid status -> 400 field=status",
          st == 400 and field == "status", (st, resp))

    # ---- A6: nonexistent id -> 404 NOT_FOUND (GET/PUT/DELETE) ------------
    for method in ("GET", "PUT", "DELETE"):
        payload = {"title": "x"} if method == "PUT" else None
        st, resp = api(base, method, "/api/items/999999", payload=payload)
        code, msg, field = err_fields((st, resp))
        check("A6 %s /api/items/999999 -> 404 NOT_FOUND" % method,
              st == 404 and code == "NOT_FOUND", (st, resp))

    # ---- A7: PUT valid update -> 200, fields updated, updated_at refreshed
    time.sleep(1.1)  # ensure the second-granularity timestamp can differ
    st, upd = api(base, "PUT", "/api/items/%d" % id_a1,
                  {"title": "  改名后  ", "status": "in_progress",
                   "priority": "low", "description": "新描述"})
    ok = (st == 200 and upd.get("title") == "改名后"
          and upd.get("status") == "in_progress"
          and upd.get("priority") == "low"
          and upd.get("description") == "新描述"
          and upd.get("updated_at") > upd.get("created_at"))
    check("A7 PUT update -> 200, fields changed, updated_at refreshed", ok, (st, upd))

    # ---- A8: DELETE -> success, then GET -> 404 --------------------------
    st, _ = api(base, "DELETE", "/api/items/%d" % id_a2)
    check("A8 DELETE existing -> 200", st == 200, st)
    st, resp = api(base, "GET", "/api/items/%d" % id_a2)
    code, msg, field = err_fields((st, resp))
    check("A8 GET deleted id -> 404 NOT_FOUND", st == 404 and code == "NOT_FOUND",
          (st, resp))

    # ---- A9: search q (case-insensitive, title+description), status ------
    seed = [
        {"title": "Alpha release", "description": "beta channel rollout",
         "status": "todo", "priority": "high"},
        {"title": "Beta bugfix", "description": "",
         "status": "in_progress", "priority": "medium"},
        {"title": "中文事项", "description": "mixed English 描述",
         "status": "done", "priority": "low"},
    ]
    for s in seed:
        api(base, "POST", "/api/items", s)
    st, resp = api(base, "GET", "/api/items?q=ALPHA&page_size=100")
    titles = [i["title"] for i in resp.get("items", [])]
    check("A9 q=ALPHA matches title case-insensitively",
          st == 200 and titles == ["Alpha release"], (st, titles))
    st, resp = api(base, "GET", "/api/items?q=beta&page_size=100")
    titles = sorted(i["title"] for i in resp.get("items", []))
    check("A9 q=beta matches title AND description",
          st == 200 and titles == ["Alpha release", "Beta bugfix"], (st, titles))
    st, resp = api(base, "GET", "/api/items?status=in_progress&page_size=100")
    items = resp.get("items", [])
    titles = sorted(i["title"] for i in items)
    check("A9 status=in_progress filter",
          st == 200
          and all(i["status"] == "in_progress" for i in items)
          and titles == sorted(["Beta bugfix", "改名后"]),  # 改名后 was PUT to in_progress in A7
          (st, titles))
    st, resp = api(base, "GET", "/api/items?q=beta&status=todo&page_size=100")
    titles = [i["title"] for i in resp.get("items", [])]
    check("A9 q+status combination", st == 200 and titles == ["Alpha release"],
          (st, titles))
    st, resp = api(base, "GET", "/api/items?q=%25nomatch&page_size=100")
    check("A9 q with no match -> 200 empty items",
          st == 200 and resp.get("items") == [] and resp.get("total") == 0,
          (st, resp))
    st, resp = api(base, "GET", "/api/items?status=bogus")
    check("A9 invalid status filter -> 400", st == 400, (st, resp))

    # ---- A10: pagination --------------------------------------------------
    for n in range(9):
        api(base, "POST", "/api/items", {"title": "分页项 %d" % n})
    st, resp = api(base, "GET", "/api/items?page=1&page_size=5")
    ok = (st == 200 and len(resp["items"]) == 5 and resp["page"] == 1
          and resp["page_size"] == 5 and resp["total"] >= 12
          and resp["total_pages"] == -(-resp["total"] // 5))
    check("A10 page=1&page_size=5 -> 5 items, total/total_pages correct", ok,
          (st, resp if st != 200 else {k: resp[k] for k in resp if k != "items"}))
    st1, r1 = api(base, "GET", "/api/items?page=1&page_size=5")
    st2, r2 = api(base, "GET", "/api/items?page=2&page_size=5")
    ids1 = {i["id"] for i in r1["items"]}
    ids2 = {i["id"] for i in r2["items"]}
    check("A10 page 2 differs from page 1", st2 == 200 and not (ids1 & ids2))
    st, resp = api(base, "GET", "/api/items?page=9999&page_size=5")
    check("A10 out-of-range page -> 200 with empty items",
          st == 200 and resp["items"] == [], (st, resp))
    for label, query in [("page=0", "page=0"), ("page=-1", "page=-1"),
                         ("page_size=0", "page_size=0"),
                         ("page_size=101", "page_size=101"),
                         ("page=abc", "page=abc"), ("page_size=1.5", "page_size=1.5")]:
        st, resp = api(base, "GET", "/api/items?" + query)
        check("A10 invalid %s -> 400" % label, st == 400, (st, resp))
    # sort order: most recently updated first
    st, resp = api(base, "GET", "/api/items?page=1&page_size=100")
    keys = [(i["updated_at"], i["id"]) for i in resp["items"]]
    check("A10 list sorted by updated_at DESC, id DESC",
          keys == sorted(keys, reverse=True), keys[:3])

    # ---- A11: bad JSON / unknown route / wrong method ---------------------
    st, resp = api(base, "POST", "/api/items", raw_body="this is not json{")
    code, msg, field = err_fields((st, resp))
    check("A11 POST non-JSON body -> 400 VALIDATION_ERROR",
          st == 400 and code == "VALIDATION_ERROR", (st, resp))
    st, resp = api(base, "GET", "/api/unknown")
    code, msg, field = err_fields((st, resp))
    check("A11 unknown /api route -> 404 NOT_FOUND",
          st == 404 and code == "NOT_FOUND", (st, resp))
    st, resp = api(base, "DELETE", "/api/items")
    code, msg, field = err_fields((st, resp))
    check("A11 DELETE /api/items -> 405 METHOD_NOT_ALLOWED",
          st == 405 and code == "METHOD_NOT_ALLOWED", (st, resp))
    st, resp = api(base, "POST", "/api/items/%d" % id_a1)
    check("A11 POST /api/items/{id} -> 405", st == 405, (st, resp))
    st, resp = api(base, "GET", "/nonexistent-page")
    check("A11 unknown static path -> 404", st == 404, st)

    # ---- A12: persistence across restart ----------------------------------
    st, before = api(base, "GET", "/api/items?page=1&page_size=100")
    snapshot = sorted((i["id"], i["title"], i["status"], i["priority"],
                       i["description"], i["created_at"], i["updated_at"])
                      for i in before["items"])
    total_before = before["total"]
    print("  (restarting server for persistence check ...)", flush=True)
    srv.stop()
    srv.start()
    st, after = api(base, "GET", "/api/items?page=1&page_size=100")
    snapshot_after = sorted((i["id"], i["title"], i["status"], i["priority"],
                             i["description"], i["created_at"], i["updated_at"])
                            for i in after["items"])
    check("A12 data identical after server restart",
          st == 200 and after["total"] == total_before
          and snapshot_after == snapshot,
          (total_before, after.get("total")))
    st, resp = api(base, "GET", "/api/items/%d" % id_a2)
    check("A12 deleted item stays deleted after restart", st == 404, st)
    st, resp = api(base, "POST", "/api/items", {"title": "重启后新增"})
    check("A12 server writable after restart -> 201", st == 201, (st, resp))


if __name__ == "__main__":
    sys.exit(main())
