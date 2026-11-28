"""请求校验与统一错误定义。

对应 design-spec：
- §2.1 统一错误响应格式与错误码表
- §3.2 POST 字段校验与确定性校验顺序
- §3.3 列表查询参数校验
- §3.5 PATCH 字段语义

字符串长度一律按 Unicode 码点计数（Python ``len(str)``）。
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, Optional

# ---------------------------------------------------------------------------
# 契约常量
# ---------------------------------------------------------------------------

TITLE_MAX = 80
DESCRIPTION_MAX = 2000

STATUS_VALUES = ("todo", "doing", "done")
PRIORITY_VALUES = ("low", "medium", "high")

DEFAULT_STATUS = "todo"
DEFAULT_PRIORITY = "medium"

DEFAULT_PAGE = 1
DEFAULT_PAGE_SIZE = 10
MIN_PAGE_SIZE = 1
MAX_PAGE_SIZE = 100

SORT_FIELDS = ("id", "created_at", "updated_at", "priority", "status")
DEFAULT_SORT = "updated_at"
ORDER_VALUES = ("asc", "desc")
DEFAULT_ORDER = "desc"

EDITABLE_FIELDS = ("title", "description", "status", "priority")

_ASCII_DIGITS = "0123456789"


# ---------------------------------------------------------------------------
# 统一错误
# ---------------------------------------------------------------------------


class ApiError(Exception):
    """按 design-spec §2.1 的统一错误体抛出的业务异常。"""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        field: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.field = field
        self.headers = headers or {}

    def to_dict(self) -> Dict[str, Any]:
        error: Dict[str, Any] = {"code": self.code, "message": self.message}
        if self.field is not None:
            error["field"] = self.field
        return {"error": error}


def invalid_json(message: str = "请求体不是合法的 JSON") -> ApiError:
    return ApiError(400, "INVALID_JSON", message)


def invalid_field(field: str, message: str) -> ApiError:
    return ApiError(400, "INVALID_FIELD", message, field)


def invalid_query_param(field: str, message: str) -> ApiError:
    return ApiError(400, "INVALID_QUERY_PARAM", message, field)


def invalid_id(raw: str) -> ApiError:
    return ApiError(400, "INVALID_ID", f"路径参数 id 必须是正整数，收到：{raw}")


def not_found_issue(issue_id: Any) -> ApiError:
    return ApiError(404, "NOT_FOUND", f"事项不存在：id={issue_id}")


def not_found_path(path: str) -> ApiError:
    return ApiError(404, "NOT_FOUND", f"路径不存在：{path}")


def method_not_allowed(allow: Iterable[str]) -> ApiError:
    allowed = [item for item in allow]
    return ApiError(
        405,
        "METHOD_NOT_ALLOWED",
        f"该路径不支持此请求方法，允许的方法：{', '.join(allowed)}",
        headers={"Allow": ", ".join(allowed)},
    )


def internal_error(message: str = "服务器内部错误") -> ApiError:
    return ApiError(500, "INTERNAL", message)


# ---------------------------------------------------------------------------
# 请求体解析
# ---------------------------------------------------------------------------


def parse_json_body(raw: Optional[bytes]) -> Dict[str, Any]:
    """解析请求体；完全空 body / 非法 JSON / 截断 JSON → 400 INVALID_JSON。"""
    if raw is None or len(raw.strip()) == 0:
        raise invalid_json("请求体不能为空，必须是合法的 JSON 对象")
    try:
        data = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise invalid_json("请求体必须是 UTF-8 编码的 JSON")
    except ValueError:
        raise invalid_json("请求体不是合法的 JSON（可能已截断或格式错误）")
    if not isinstance(data, dict):
        raise invalid_json("请求体必须是 JSON 对象，例如 {\"title\": \"买牛奶\"}")
    return data


# ---------------------------------------------------------------------------
# 路径参数
# ---------------------------------------------------------------------------


def parse_id(raw: str) -> int:
    """路径 id 必须是正整数；``abc``/``0``/``-1``/``1.5`` → 400 INVALID_ID。"""
    text = raw if isinstance(raw, str) else str(raw)
    if not text or any(ch not in _ASCII_DIGITS for ch in text):
        raise invalid_id(text)
    value = int(text)
    if value < 1:
        raise invalid_id(text)
    return value


# ---------------------------------------------------------------------------
# 字段校验
# ---------------------------------------------------------------------------


def validate_title(value: Any) -> str:
    """标题必填：去两端空白后长度 1–80 码点，入库值为去空白后的结果。"""
    if not isinstance(value, str):
        raise invalid_field("title", "标题必填，且必须是字符串")
    cleaned = value.strip()
    if not cleaned:
        raise invalid_field("title", "标题去除首尾空白后不能为空")
    if len(cleaned) > TITLE_MAX:
        raise invalid_field(
            "title",
            f"标题去除首尾空白后最长 {TITLE_MAX} 字，当前 {len(cleaned)} 字",
        )
    return cleaned


def validate_description(value: Any) -> str:
    """描述可选：缺省或 null → ""；非 null 必须为字符串，去空白后 ≤2000 码点。"""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise invalid_field("description", "描述必须是字符串")
    cleaned = value.strip()
    if len(cleaned) > DESCRIPTION_MAX:
        raise invalid_field(
            "description",
            f"描述去除首尾空白后最长 {DESCRIPTION_MAX} 字，当前 {len(cleaned)} 字",
        )
    return cleaned


def validate_status(value: Any, null_allowed: bool = True) -> str:
    if value is None:
        if null_allowed:
            return DEFAULT_STATUS
        raise invalid_field(
            "status", f"状态取值非法，合法取值：{'/'.join(STATUS_VALUES)}"
        )
    if not isinstance(value, str) or value not in STATUS_VALUES:
        raise invalid_field(
            "status", f"状态取值非法，合法取值：{'/'.join(STATUS_VALUES)}"
        )
    return value


def validate_priority(value: Any, null_allowed: bool = True) -> str:
    if value is None:
        if null_allowed:
            return DEFAULT_PRIORITY
        raise invalid_field(
            "priority", f"优先级取值非法，合法取值：{'/'.join(PRIORITY_VALUES)}"
        )
    if not isinstance(value, str) or value not in PRIORITY_VALUES:
        raise invalid_field(
            "priority", f"优先级取值非法，合法取值：{'/'.join(PRIORITY_VALUES)}"
        )
    return value


def validate_create_body(data: Dict[str, Any]) -> Dict[str, str]:
    """POST 校验顺序：title → description → status → priority。"""
    if "title" not in data:
        raise invalid_field("title", "标题必填，且必须是字符串")
    return {
        "title": validate_title(data["title"]),
        "description": validate_description(data.get("description")),
        "status": validate_status(data.get("status")),
        "priority": validate_priority(data.get("priority")),
    }


def validate_patch_body(data: Dict[str, Any]) -> Dict[str, Any]:
    """PATCH 只校验 body 中出现的字段；status/priority 为 null → 400。"""
    fields: Dict[str, Any] = {}
    if "title" in data:
        fields["title"] = validate_title(data["title"])
    if "description" in data:
        fields["description"] = validate_description(data["description"])
    if "status" in data:
        fields["status"] = validate_status(data["status"], null_allowed=False)
    if "priority" in data:
        fields["priority"] = validate_priority(data["priority"], null_allowed=False)
    return fields


# ---------------------------------------------------------------------------
# 列表查询参数
# ---------------------------------------------------------------------------


class ListQuery(object):
    """归一化后的列表查询参数。"""

    __slots__ = ("keyword", "status", "page", "page_size", "sort", "order")

    def __init__(
        self,
        keyword: str,
        status: Optional[str],
        page: int,
        page_size: int,
        sort: str,
        order: str,
    ) -> None:
        self.keyword = keyword
        self.status = status
        self.page = page
        self.page_size = page_size
        self.sort = sort
        self.order = order

    def as_dict(self) -> Dict[str, Any]:
        return {
            "keyword": self.keyword,
            "status": self.status,
            "page": self.page,
            "page_size": self.page_size,
            "sort": self.sort,
            "order": self.order,
        }


def _first(params: Dict[str, Any], name: str) -> Optional[str]:
    values = params.get(name)
    if values is None:
        return None
    if isinstance(values, (list, tuple)):
        if not values:
            return None
        return values[0]
    return values


def _parse_int_param(raw: str, field: str, minimum: int, maximum: Optional[int]) -> int:
    text = raw.strip()
    try:
        value = int(text)
    except ValueError:
        raise invalid_query_param(field, f"{field} 必须是整数，收到：{raw}")
    if maximum is None:
        if value < minimum:
            raise invalid_query_param(
                field, f"{field} 必须大于等于 {minimum}，收到：{value}"
            )
    elif value < minimum or value > maximum:
        raise invalid_query_param(
            field, f"{field} 必须在 {minimum}–{maximum} 之间，收到：{value}"
        )
    return value


def _parse_choice(raw: Optional[str], field: str, allowed: Iterable[str], default: str) -> str:
    if raw is None:
        return default
    text = raw.strip()
    if text == "":
        return default
    options = tuple(allowed)
    if text not in options:
        raise invalid_query_param(
            field, f"{field} 取值非法，合法取值：{'/'.join(options)}"
        )
    return text


def parse_list_query(params: Dict[str, Any]) -> ListQuery:
    """解析并校验列表查询参数；未知参数一律忽略。"""
    raw_keyword = _first(params, "keyword")
    keyword = raw_keyword.strip() if isinstance(raw_keyword, str) else ""

    raw_status = _first(params, "status")
    status: Optional[str] = None
    if raw_status is not None and raw_status.strip() != "":
        status = _parse_choice(raw_status, "status", STATUS_VALUES, DEFAULT_STATUS)

    raw_page = _first(params, "page")
    page = DEFAULT_PAGE
    if raw_page is not None and raw_page.strip() != "":
        page = _parse_int_param(raw_page, "page", 1, None)

    raw_page_size = _first(params, "page_size")
    page_size = DEFAULT_PAGE_SIZE
    if raw_page_size is not None and raw_page_size.strip() != "":
        page_size = _parse_int_param(
            raw_page_size, "page_size", MIN_PAGE_SIZE, MAX_PAGE_SIZE
        )

    sort = _parse_choice(_first(params, "sort"), "sort", SORT_FIELDS, DEFAULT_SORT)
    order = _parse_choice(_first(params, "order"), "order", ORDER_VALUES, DEFAULT_ORDER)

    return ListQuery(
        keyword=keyword,
        status=status,
        page=page,
        page_size=page_size,
        sort=sort,
        order=order,
    )
