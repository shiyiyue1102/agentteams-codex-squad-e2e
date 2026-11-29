"""前端列表竞态守卫（缺陷 D1）的结构性回归测试。

D1 的根因在 ``app/static/app.js``：列表请求既没有单调递增序号也没有取消保护，
且请求进行中未禁用会改变查询条件的控件，于是慢的旧响应（或被静默丢弃的控件改动）
会让列表、``#page-info`` 与可见控件互相矛盾，观感等同数据丢失。

应用自带测试只使用 Python 标准库（零外部运行依赖），不在此启动浏览器；
本模块对**已交付的 app.js 源码**做结构性断言，确保这些守卫不会在后续改动中被删掉。
真实浏览器下的行为验证由独立测试节点的浏览器场景（S3 / D1 复现脚本）完成。

运行方式（在 case 目录内）：
    python3 -m unittest discover -s tests -v
"""

import re
import unittest
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parents[1]
APP_JS = CASE_DIR / "app" / "static" / "app.js"


def function_body(source, name):
    """按大括号配对切出 ``function name(...) { ... }`` 的函数体。"""
    match = re.search(r"function\s+%s\s*\([^)]*\)\s*\{" % re.escape(name), source)
    if match is None:
        return None
    depth = 0
    for index in range(match.end() - 1, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[match.end():index]
    return None


class RaceGuardTestCase(unittest.TestCase):
    """缺陷 D1：列表并发请求必须只有一个“最新请求”能渲染界面。"""

    @classmethod
    def setUpClass(cls):
        cls.source = APP_JS.read_text(encoding="utf-8")
        cls.request_list = function_body(cls.source, "requestList")
        cls.set_busy = function_body(cls.source, "setBusy")
        cls.api_request = function_body(cls.source, "apiRequest")

    def test_app_js_is_readable(self):
        self.assertTrue(APP_JS.is_file(), "缺少 %s" % APP_JS)
        self.assertTrue(self.source.strip(), "app.js 不应为空")

    def test_list_requests_carry_a_monotonic_sequence(self):
        self.assertIsNotNone(self.request_list, "app.js 应存在统一的 requestList()")
        self.assertIn("listRequestSeq += 1", self.request_list,
                      "每次列表请求都要领取单调递增序号")
        self.assertIn("seq !== listRequestSeq", self.request_list,
                      "渲染前必须判断响应是否已过期")

    def test_stale_response_is_discarded_before_rendering(self):
        guard = self.request_list.index("seq !== listRequestSeq")
        render_list = self.request_list.index("renderList(result.data)")
        render_pagination = self.request_list.index("renderPagination(result.data)")
        self.assertLess(guard, render_list, "过期响应必须在渲染列表之前被丢弃")
        self.assertLess(guard, render_pagination, "过期响应必须在渲染分页信息之前被丢弃")
        self.assertIn("return LIST_SUPERSEDED", self.request_list,
                      "过期响应应静默丢弃，不得当作错误提示用户")

    def test_previous_list_request_is_aborted(self):
        self.assertIn("new AbortController()", self.request_list,
                      "发起新列表请求前应创建 AbortController")
        self.assertIn("activeListController.abort()", self.request_list,
                      "发起新列表请求前应取消上一个在飞请求")
        self.assertIn("requestOptions.signal", self.api_request,
                      "AbortSignal 必须透传给 fetch")
        self.assertIn('error.name === \'AbortError\'', self.request_list,
                      "被取消的请求不得覆盖最新请求的渲染结果")

    def test_abort_is_not_reported_as_connection_failure(self):
        self.assertIn("AbortError", self.api_request,
                      "apiRequest 应区分“被取消”与“连不上服务器”")
        self.assertLess(self.api_request.index("AbortError"),
                        self.api_request.index("无法连接服务器"),
                        "被取消的请求不得向用户提示连接失败")

    def test_all_list_loading_paths_share_the_guard(self):
        for name in ("loadList", "loadListInside"):
            body = function_body(self.source, name)
            self.assertIsNotNone(body, "app.js 应存在 %s()" % name)
            self.assertIn("requestList()", body, "%s() 必须走带守卫的统一请求路径" % name)
        direct_calls = re.findall(r"apiRequest\(\s*'GET'\s*,\s*listUrl\(\)", self.source)
        self.assertEqual(len(direct_calls), 1,
                         "只有 requestList() 可以直接发起列表 GET，其余路径必须复用守卫")
        self.assertIn("apiRequest('GET', listUrl(), undefined, requestOptions)", self.request_list)

    def test_busy_locks_controls_that_change_the_query(self):
        self.assertIsNotNone(self.set_busy, "app.js 应存在 setBusy()")
        for selector in ("search-input", "status-filter", "page-size",
                         "submit-btn", "search-btn", "prev-page", "next-page"):
            self.assertRegex(self.set_busy, r"el\('%s'\)\.disabled" % re.escape(selector),
                             "请求进行中应禁用 #%s" % selector)
        self.assertIn("busyCount", self.set_busy,
                      "busy 应使用引用计数，避免被取消的旧请求提前解禁控件")

    def test_query_handlers_no_longer_drop_user_changes(self):
        for name in ("applySearch", "applyStatusFilter", "applyPageSize", "gotoPage"):
            body = function_body(self.source, name)
            self.assertIsNotNone(body, "app.js 应存在 %s()" % name)
            self.assertNotIn("state.busy", body,
                             "%s() 不得因正在加载而静默丢弃用户改动" % name)
            self.assertIn("loadList()", body, "%s() 必须触发一次新的列表请求" % name)

    def test_write_handlers_keep_double_submit_guard(self):
        for name in ("submitForm", "confirmDelete"):
            body = function_body(self.source, name)
            self.assertIsNotNone(body, "app.js 应存在 %s()" % name)
            self.assertIn("state.busy", body,
                          "%s() 属于写操作，仍需保留防重复提交守卫" % name)


if __name__ == "__main__":
    unittest.main()
