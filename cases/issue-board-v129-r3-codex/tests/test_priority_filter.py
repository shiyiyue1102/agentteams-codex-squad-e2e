#!/usr/bin/env python3
"""Issue #132 新增功能自测：事项管理「按优先级筛选」组合筛选。

与 tests/test_api.py 并列的独立模块，仅用标准库（unittest + urllib）。
基线 33 项回归用例原样保留在 test_api.py 中不改动；本模块只覆盖
本次新增的优先级筛选行为：单值筛选、与关键词/状态/分页的 AND 组合、
切换筛选后的分页语义、非法值校验、注入安全、重启持久化与写入联动。

本模块自带 setUpModule / tearDownModule（直接复用 test_api 的实现），
因此在独立临时目录与空闲端口拉起自己的服务实例，与基线回归互不干扰。

运行方式（无需手动先启动服务）：
    cd cases/issue-board-v129-r3-codex
    python3 -B -m unittest discover -s tests -v
"""

import os
import sys
import unittest
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_api  # noqa: E402  复用服务生命周期与 HTTP 助手
from test_api import (  # noqa: E402
    ApiTestCase,
    assert_error,
    create,
    http,
    restart_server,
)

setUpModule = test_api.setUpModule
teardownModule = test_api.tearDownModule

VALID_PRIORITY = ("high", "medium", "low")
EXPECTED_MESSAGE = "priority 取值必须是 high / medium / low 之一"

# 非法值样本：大小写不符、逗号列表、空白填充、类型错误、通配符、
# SQL / HTML 注入串、超长串、非 ASCII 枚举
INVALID_PRIORITIES = (
    "bogus",
    "HIGH",
    "High",
    "hIGH",
    "high,low",
    "high,medium,low",
    "high ",
    " high",
    "\thigh",
    "1",
    "0",
    "-1",
    "null",
    "none",
    "true",
    "*",
    "%",
    "_",
    "'",
    '"',
    "high' OR '1'='1",
    "high); DROP TABLE items;--",
    "<script>alert(1)</script>",
    "高",
    "中",
    "x" * 300,
)


def quoted(value):
    """按 UTF-8 百分号编码 query 取值（覆盖空格、引号、通配符与中文）。"""
    return urllib.parse.quote(value, safe="")


def by_priority(priority, extra=""):
    """按优先级查询列表；extra 为以 & 开头的附加 query 片段。"""
    return http("GET", "/api/items?priority=" + quoted(priority) + extra)


def ids_of(payload):
    return [item["id"] for item in payload["items"]]


class TestPriorityFilterBasics(ApiTestCase):
    """优先级单值筛选、默认展示全部、重复参数与大小写敏感。"""

    def _seed(self):
        """high×2、medium×3、low×2，共 7 条。"""
        create("高优先 A", status="todo", priority="high")
        create("高优先 B", status="done", priority="high")
        create("中优先 A", status="todo", priority="medium")
        create("中优先 B", status="in_progress", priority="medium")
        create("中优先 C", status="done", priority="medium")
        create("低优先 A", status="in_progress", priority="low")
        create("低优先 B", status="todo", priority="low")

    def test_each_priority_filters_exactly(self):
        self._seed()
        expected = {"high": 2, "medium": 3, "low": 2}
        for priority, count in expected.items():
            status, data, ct = by_priority(priority)
            self.assertEqual(status, 200, data)
            self.assertEqual(ct, "application/json")
            self.assertEqual(data["total"], count, priority)
            self.assertEqual(len(data["items"]), count, priority)
            self.assertTrue(
                all(item["priority"] == priority for item in data["items"]),
                "筛选结果必须全部为 %s：%s" % (priority, data["items"]),
            )
        # 三个互斥筛选之和等于全量
        _, all_data, _ = http("GET", "/api/items?page_size=100")
        self.assertEqual(sum(expected.values()), all_data["total"])

    def test_default_and_blank_value_show_all(self):
        self._seed()
        _, no_param, _ = http("GET", "/api/items?page_size=100")
        self.assertEqual(no_param["total"], 7)
        _, blank, _ = http("GET", "/api/items?priority=&page_size=100")
        self.assertEqual(blank["total"], 7, "空值等价于不筛选")
        self.assertEqual(ids_of(blank), ids_of(no_param))
        self.assertEqual(blank["page_size"], 100)

    def test_repeated_param_takes_first_value(self):
        self._seed()
        _, first, _ = http("GET", "/api/items?priority=high&priority=low"
                           "&page_size=100")
        _, only_high, _ = by_priority("high", "&page_size=100")
        self.assertEqual(first["total"], 2)
        self.assertEqual(ids_of(first), ids_of(only_high))
        self.assertTrue(all(i["priority"] == "high" for i in first["items"]))

    def test_valid_values_are_case_sensitive(self):
        self._seed()
        for bad in ("HIGH", "High", "hIGH", "MEDIUM", "Low"):
            status, payload, ct = by_priority(bad)
            self.assertEqual(status, 400, "%s 应被拒绝" % bad)
            error = assert_error(self, status, payload, ct, "invalid_input")
            self.assertEqual(error["message"], EXPECTED_MESSAGE)


class TestPriorityCombination(ApiTestCase):
    """优先级与状态、关键词、分页的 AND 组合语义。"""

    def test_status_priority_keyword_combine_with_and(self):
        create("组合 A", status="todo", priority="high")
        create("组合 B", status="done", priority="high")
        create("组合 C", status="todo", priority="medium")
        create("其它 D", status="todo", priority="high")
        create("其它 E", status="todo", priority="low")

        _, todo, _ = http("GET", "/api/items?status=todo&page_size=100")
        self.assertEqual(todo["total"], 4)

        status, data, _ = http("GET", "/api/items?status=todo&priority=high"
                               "&page_size=100")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 2, "status AND priority")
        self.assertEqual(sorted(i["title"] for i in data["items"]),
                         ["其它 D", "组合 A"])
        self.assertTrue(all(i["status"] == "todo" and i["priority"] == "high"
                            for i in data["items"]))

        status, data, _ = http("GET", "/api/items?status=todo&priority=high&q="
                               + quoted("组合") + "&page_size=100")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 1, "status AND priority AND q")
        self.assertEqual(data["items"][0]["title"], "组合 A")
        # 组合条件越多，结果集单调不增
        self.assertLessEqual(data["total"], todo["total"])

    def test_priority_with_pagination_is_consistent(self):
        for i in range(12):
            create("低优先 %02d" % i, priority="low")
        for i in range(4):
            create("高优先 %02d" % i, priority="high")

        status, data, _ = http("GET", "/api/items?priority=low&page=2"
                               "&page_size=5")
        self.assertEqual(status, 200)
        self.assertEqual(data["total"], 12, "total 必须反映筛选后集合")
        self.assertEqual(data["total_pages"], 3)
        self.assertEqual(data["page"], 2)
        self.assertEqual(data["page_size"], 5)
        self.assertEqual(len(data["items"]), 5)
        self.assertTrue(all(i["priority"] == "low" for i in data["items"]))

        paged = []
        for page in (1, 2, 3):
            _, chunk, _ = http("GET", "/api/items?priority=low&page=%d"
                               "&page_size=5" % page)
            paged.extend(ids_of(chunk))
        self.assertEqual(len(paged), 12)
        self.assertEqual(len(set(paged)), 12, "翻页不重不漏")

        _, whole, _ = http("GET", "/api/items?priority=low&page_size=100")
        self.assertEqual(paged, ids_of(whole), "分页顺序与整体排序一致")
        self.assertEqual(ids_of(whole), sorted(ids_of(whole), reverse=True),
                         "排序固定 created_at DESC, id DESC")

    def test_page_beyond_last_returns_empty_200(self):
        create("高优先 A", priority="high")
        create("低优先 A", priority="low")
        status, data, _ = by_priority("high", "&page=99")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["page"], 99)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["total_pages"], 1)

    def test_no_match_combination_returns_empty_200(self):
        create("高优先 A", priority="high")
        create("低优先 A", priority="low")
        status, data, ct = http("GET", "/api/items?priority=low&q="
                                + quoted("高优先"))
        self.assertEqual(status, 200)
        self.assertEqual(ct, "application/json")
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["total_pages"], 1)


class TestPriorityInvalidInput(ApiTestCase):
    """非法优先级值：统一 400 + invalid_input，且不破坏数据。"""

    def test_invalid_values_rejected_with_unified_error(self):
        create("高优先 A", priority="high")
        for bad in INVALID_PRIORITIES:
            status, payload, ct = by_priority(bad)
            self.assertEqual(status, 400, "非法值应 400：%r" % bad)
            error = assert_error(self, status, payload, ct, "invalid_input")
            self.assertEqual(error["message"], EXPECTED_MESSAGE,
                             "message 形态不一致：%r" % bad)

    def test_error_response_shape_lists_allowed_values(self):
        status, payload, ct = by_priority("bogus")
        self.assertEqual(status, 400)
        self.assertEqual(ct, "application/json")
        error = assert_error(self, status, payload, ct, "invalid_input")
        self.assertEqual(list(payload.keys()), ["error"])
        self.assertIn("priority", error["message"])
        for value in VALID_PRIORITY:
            self.assertIn(value, error["message"])
        self.assertEqual(error["message"], EXPECTED_MESSAGE)

    def test_invalid_priority_combined_with_invalid_paging(self):
        for extra in ("&page=0", "&page=-1", "&page=abc",
                      "&page_size=0", "&page_size=101", "&page_size=abc"):
            status, payload, ct = by_priority("bogus", extra)
            self.assertEqual(status, 400, "组合非法参数应 400：%s" % extra)
            error = assert_error(self, status, payload, ct, "invalid_input")
            # 检出顺序 status → priority → page/page_size（server._handle_list）
            self.assertEqual(error["message"], EXPECTED_MESSAGE, extra)
        # 合法优先级 + 非法分页仍按既有行为 400
        status, payload, ct = by_priority("high", "&page=0")
        self.assertEqual(status, 400)
        assert_error(self, status, payload, ct, "invalid_input")

    def test_injection_strings_are_rejected_and_data_intact(self):
        create("注入前 A", priority="high")
        create("注入前 B", priority="low")
        _, before, _ = http("GET", "/api/items?page_size=100")
        before_rows = {item["id"]: item for item in before["items"]}

        for bad in ("high' OR '1'='1", "high); DROP TABLE items;--",
                    "high' UNION SELECT 1,2,3,4,5,6--", "%27%20OR%201%3D1"):
            status, payload, ct = by_priority(bad)
            self.assertEqual(status, 400, "注入串应 400：%r" % bad)
            assert_error(self, status, payload, ct, "invalid_input")

        status, after, ct = http("GET", "/api/items?page_size=100")
        self.assertEqual(status, 200)
        self.assertEqual(ct, "application/json")
        self.assertEqual(after["total"], before["total"], "数据不得被破坏")
        self.assertEqual({item["id"]: item for item in after["items"]},
                         before_rows)
        # 通配符不得被当作 LIKE 模式：?priority=% 仍是非法枚举值
        status, payload, ct = by_priority("%")
        self.assertEqual(status, 400)
        assert_error(self, status, payload, ct, "invalid_input")


class TestPriorityPersistenceAndWrites(ApiTestCase):
    """重启持久化与增删改后筛选结果联动。"""

    def test_filter_result_survives_restart(self):
        create("重启 高 A", priority="high")
        create("重启 中 A", priority="medium")
        create("重启 高 B", priority="high")
        create("重启 低 A", priority="low")
        _, before, _ = by_priority("high", "&page_size=100")
        self.assertEqual(before["total"], 2)
        before_rows = {item["id"]: item for item in before["items"]}

        restart_server()

        _, after, _ = by_priority("high", "&page_size=100")
        self.assertEqual(after["total"], 2, "重启后筛选结果必须一致")
        self.assertEqual(ids_of(after), ids_of(before))
        self.assertEqual({item["id"]: item for item in after["items"]},
                         before_rows, "含 id 与时间戳完全一致")
        _, medium, _ = by_priority("medium", "&page_size=100")
        self.assertEqual(medium["total"], 1)
        _, low, _ = by_priority("low", "&page_size=100")
        self.assertEqual(low["total"], 1)

    def test_create_update_delete_reflected_in_filter(self):
        status, data, _ = create("写入联动 低", priority="low")
        self.assertEqual(status, 201)
        low_id = data["item"]["id"]
        _, low, _ = by_priority("low", "&page_size=100")
        self.assertIn(low_id, ids_of(low))

        status, data, _ = create("写入联动 高", priority="high")
        self.assertEqual(status, 201)
        high_id = data["item"]["id"]
        _, high_before, _ = by_priority("high", "&page_size=100")
        _, low_before, _ = by_priority("low", "&page_size=100")
        self.assertEqual(high_before["total"], 1)
        self.assertEqual(low_before["total"], 1)

        status, data, _ = http("PUT", "/api/items/%d" % high_id,
                               {"priority": "low"})
        self.assertEqual(status, 200)
        self.assertEqual(data["item"]["priority"], "low")
        _, high_after, _ = by_priority("high", "&page_size=100")
        _, low_after, _ = by_priority("low", "&page_size=100")
        self.assertEqual(high_after["total"], high_before["total"] - 1)
        self.assertEqual(low_after["total"], low_before["total"] + 1)
        self.assertIn(high_id, ids_of(low_after))

        status, _, _ = http("DELETE", "/api/items/%d" % low_id)
        self.assertEqual(status, 200)
        _, low_final, _ = by_priority("low", "&page_size=100")
        self.assertEqual(low_final["total"], low_after["total"] - 1)
        self.assertNotIn(low_id, ids_of(low_final))

    def test_created_item_default_priority_is_filterable(self):
        status, data, _ = create("默认优先级")
        self.assertEqual(status, 201)
        self.assertEqual(data["item"]["priority"], "medium")
        _, medium, _ = by_priority("medium", "&page_size=100")
        self.assertEqual(medium["total"], 1)
        self.assertEqual(ids_of(medium), [data["item"]["id"]])
        _, high, _ = by_priority("high", "&page_size=100")
        self.assertEqual(high["total"], 0)


if __name__ == "__main__":
    unittest.main()
