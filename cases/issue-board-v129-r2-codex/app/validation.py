"""请求校验与规范化：标题、枚举、分页参数、路径 id 与 JSON 请求体。

契约来源：analysis 报告（cases/issue-board-v129-r2-codex）第 4.1、5.2、6 节。
校验顺序固定为 title -> status -> priority -> 其他，保证多字段同时非法时的确定性。
"""

import json
import re

MAX_TITLE_LEN = 80
ALLOWED_STATUS = ("todo", "doing", "done")
ALLOWED_PRIORITY = ("low", "medium", "high")
ALLOWED_STATUS_FILTER = ("all",) + ALLOWED_STATUS

DEFAULT_PAGE = 1
DEFAULT_PAGE_SIZE = 10
MIN_PAGE_SIZE = 1
MAX_PAGE_SIZE = 100

UPDATABLE_FIELDS = ("title", "status", "priority")

_INT_RE = re.compile(r"^[+-]?[0-9]+$")
_ID_RE = re.compile(r"^[0-9]+$")


class ApiError(Exception):
    """统一错误结构 ``{"error": {"code", "message", "field"}}`` 的载体。"""

    def __init__(self, status, code, message, field=None, allow=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.field = field
        self.allow = allow

    def to_payload(self):
        return {"error": {"code": self.code, "message": self.message, "field": self.field}}


def validation_error(message, field):
    return ApiError(400, "VALIDATION_ERROR", message, field)


def invalid_json(detail=""):
    message = "请求体必须是合法的 JSON 对象"
    if detail:
        message = "%s：%s" % (message, detail)
    return ApiError(400, "INVALID_JSON", message, None)


def not_found(item_id):
    if item_id is None:
        return ApiError(404, "NOT_FOUND", "事项不存在", None)
    return ApiError(404, "NOT_FOUND", "事项不存在（id=%s），请刷新列表后重试" % item_id, "id")


def method_not_allowed(allow):
    return ApiError(405, "METHOD_NOT_ALLOWED", "不支持的请求方法，允许的方法：%s" % allow, None, allow=allow)


def parse_json_object(raw):
    """把请求体解析为 JSON 对象；非对象或不可解析一律 400 INVALID_JSON。"""
    if not raw:
        raise invalid_json("请求体为空")
    try:
        text = raw.decode("utf-8")
    except (UnicodeDecodeError, AttributeError):
        raise invalid_json("正文不是合法的 UTF-8 编码") from None
    try:
        data = json.loads(text)
    except ValueError:
        raise invalid_json("JSON 解析失败") from None
    if isinstance(data, bool) or not isinstance(data, dict):
        raise invalid_json("不能是数组、字符串、数字或 null")
    return data


def normalize_title(raw):
    """去两端空白后校验标题：非空、字符串、长度不超过 80 个 Unicode 码点。"""
    if isinstance(raw, bool) or not isinstance(raw, str):
        raise validation_error("标题必须是字符串，请填写不超过 %d 个字符的事项标题" % MAX_TITLE_LEN, "title")
    title = raw.strip()
    if not title:
        raise validation_error("标题不能为空：去除两端空白后至少要有一个字符", "title")
    if len(title) > MAX_TITLE_LEN:
        raise validation_error(
            "标题长度不能超过 %d 个字符（当前 %d 个字符），请缩短后重试" % (MAX_TITLE_LEN, len(title)),
            "title",
        )
    return title


def _check_enum(value, allowed, field, label):
    if isinstance(value, bool) or not isinstance(value, str) or value not in allowed:
        raise validation_error(
            "%s取值非法，只能是 %s 之一（区分大小写）" % (label, "/".join(allowed)),
            field,
        )
    return value


def validate_status(value, default="todo"):
    if value is None:
        return default
    return _check_enum(value, ALLOWED_STATUS, "status", "状态")


def validate_priority(value, default="medium"):
    if value is None:
        return default
    return _check_enum(value, ALLOWED_PRIORITY, "priority", "优先级")


def parse_item_id(raw):
    """路径 {id} 必须是正整数；否则 400 INVALID_ID（与 404 NOT_FOUND 严格区分）。"""
    text = raw if isinstance(raw, str) else ""
    if not _ID_RE.fullmatch(text):
        raise ApiError(400, "INVALID_ID", "事项 id 必须是正整数（例如 1、2、3）", "id")
    item_id = int(text)
    if item_id <= 0:
        raise ApiError(400, "INVALID_ID", "事项 id 必须是正整数（不能为 0）", "id")
    return item_id


def _validate_int(raw, field, label, default, minimum, maximum=None):
    if raw is None or raw == "":
        return default
    text = raw.strip() if isinstance(raw, str) else ""
    if not _INT_RE.fullmatch(text):
        raise validation_error("%s 必须是整数（当前值：%s）" % (label, raw), field)
    value = int(text)
    if maximum is None:
        if value < minimum:
            raise validation_error("%s 必须大于等于 %d（当前值：%d）" % (label, minimum, value), field)
    elif not minimum <= value <= maximum:
        raise validation_error(
            "%s 必须在 %d~%d 之间（当前值：%d）" % (label, minimum, maximum, value), field
        )
    return value


def validate_status_filter(raw):
    if raw is None or raw == "":
        return "all"
    if isinstance(raw, bool) or not isinstance(raw, str):
        raise validation_error("状态筛选必须是字符串", "status")
    value = raw.strip()
    if value == "":
        return "all"
    if value not in ALLOWED_STATUS_FILTER:
        raise validation_error(
            "状态筛选取值非法，只能是 %s 之一" % "/".join(ALLOWED_STATUS_FILTER),
            "status",
        )
    return value


def validate_keyword(raw):
    if raw is None:
        return ""
    if isinstance(raw, bool) or not isinstance(raw, str):
        raise validation_error("搜索关键词 q 必须是字符串", "q")
    return raw.strip()


def validate_list_query(params):
    """校验 E2 列表查询参数，返回生效值（含默认值填充）。"""
    page = _validate_int(params.get("page"), "page", "页码 page", DEFAULT_PAGE, minimum=1)
    page_size = _validate_int(
        params.get("page_size"),
        "page_size",
        "每页条数 page_size",
        DEFAULT_PAGE_SIZE,
        minimum=MIN_PAGE_SIZE,
        maximum=MAX_PAGE_SIZE,
    )
    status = validate_status_filter(params.get("status"))
    keyword = validate_keyword(params.get("q"))
    return {"page": page, "page_size": page_size, "status": status, "q": keyword}


def validate_create_payload(payload):
    if "title" not in payload:
        raise validation_error("标题不能为空：请在 title 字段填写事项标题（最多 %d 个字符）" % MAX_TITLE_LEN, "title")
    return {
        "title": normalize_title(payload.get("title")),
        "status": validate_status(payload.get("status")),
        "priority": validate_priority(payload.get("priority")),
    }


def validate_update_payload(payload):
    updates = {}
    if "title" in payload:
        updates["title"] = normalize_title(payload["title"])
    if "status" in payload:
        updates["status"] = _check_enum(payload["status"], ALLOWED_STATUS, "status", "状态")
    if "priority" in payload:
        updates["priority"] = _check_enum(payload["priority"], ALLOWED_PRIORITY, "priority", "优先级")
    if not updates:
        raise validation_error("至少提供 title、status、priority 中的一个字段", None)
    return updates
