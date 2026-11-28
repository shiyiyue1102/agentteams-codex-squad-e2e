"""业务服务层：契约常量、请求校验、分页计算与业务编排。

所有对外错误统一抛出 ApiError，由 api 层转换为
{"error": {"code", "message", "details"}} 结构。
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs

from . import repository

# ---------------------------------------------------------------------------
# 契约常量（冻结）
# ---------------------------------------------------------------------------

STATUSES: Tuple[Tuple[str, str], ...] = (
    ("todo", "待办"),
    ("in_progress", "进行中"),
    ("done", "已完成"),
)
PRIORITIES: Tuple[Tuple[str, str], ...] = (
    ("low", "低"),
    ("medium", "中"),
    ("high", "高"),
)
STATUS_VALUES: Tuple[str, ...] = tuple(value for value, _ in STATUSES)
PRIORITY_VALUES: Tuple[str, ...] = tuple(value for value, _ in PRIORITIES)
STATUS_LABELS: Dict[str, str] = dict(STATUSES)
PRIORITY_LABELS: Dict[str, str] = dict(PRIORITIES)

DEFAULT_STATUS = "todo"
DEFAULT_PRIORITY = "medium"

TITLE_MAX_LENGTH = 80
QUERY_MAX_LENGTH = 200
PAGE_DEFAULT = 1
PAGE_SIZE_DEFAULT = 10
PAGE_SIZE_MIN = 1
PAGE_SIZE_MAX = 100
MAX_BODY_BYTES = 65536

UPDATABLE_FIELDS: Tuple[str, ...] = ("title", "status", "priority")
POSITIVE_INT_RE = re.compile(r"^[1-9][0-9]*$")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


# ---------------------------------------------------------------------------
# 错误
# ---------------------------------------------------------------------------


class ApiError(Exception):
    """带 HTTP 状态码、机器码、中文可读说明与字段级 details 的错误。"""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: Optional[Dict[str, str]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details: Dict[str, str] = dict(details or {})
        self.headers: Dict[str, str] = dict(headers or {})

    def to_payload(self) -> Dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "details": dict(self.details),
            }
        }


MESSAGES: Dict[str, str] = {
    "MALFORMED_JSON": "请求体不是合法的 JSON",
    "NOT_AN_OBJECT": "请求体必须是一个 JSON 对象",
    "NO_FIELDS": "PATCH 请求至少需要提供一个可更新字段：title、status 或 priority",
    "VALIDATION_FAILED": "请求体存在多个字段错误",
    "INVALID_ID": "事项 id 非法，必须是不带前导零的正整数",
    "NOT_FOUND_ITEM": "事项 {id} 不存在",
    "NOT_FOUND_API": "接口不存在",
    "METHOD_NOT_ALLOWED": "该方法不被支持，允许的方法：{allow}",
    "PAYLOAD_TOO_LARGE": "请求体超过 64 KiB（65536 字节）上限",
    "UNSUPPORTED_MEDIA_TYPE": "写请求的 Content-Type 必须是 application/json",
    "INTERNAL_ERROR": "服务器内部错误",
    "INVALID_STATUS_FILTER": "状态筛选参数非法，必须是 todo、in_progress、done 之一",
    "INVALID_QUERY": f"搜索关键词过长，去除两端空白后最多 {QUERY_MAX_LENGTH} 字",
    "INVALID_PAGE": "页码非法，必须是从 1 开始的正整数",
    "INVALID_PAGE_SIZE": (
        f"每页条数非法，必须是 {PAGE_SIZE_MIN}~{PAGE_SIZE_MAX} 之间的正整数"
    ),
}

FIELD_MESSAGES: Dict[Tuple[str, str], str] = {
    ("title", "FIELD_REQUIRED"): "缺少必需字段 title",
    ("title", "INVALID_TYPE"): "字段 title 必须是字符串",
    ("title", "TITLE_REQUIRED"): "标题去除两端空白后不能为空",
    ("title", "TITLE_TOO_LONG"): (
        "标题最长 " + str(TITLE_MAX_LENGTH) + " 字，当前 {length} 字（按 Unicode 码点计数）"
    ),
    ("status", "INVALID_STATUS"): "状态非法，必须是 todo（待办）、in_progress（进行中）、done（已完成）之一",
    ("priority", "INVALID_PRIORITY"): "优先级非法，必须是 low（低）、medium（中）、high（高）之一",
}


def field_message(field: str, code: str, **extra: Any) -> str:
    template = FIELD_MESSAGES.get((field, code))
    if template is None:
        template = f"字段 {field} 校验失败：{code}"
    return template.format(**extra) if extra or "{length}" in template else template


def unknown_field_message(fields: List[str]) -> str:
    return "存在契约外的未知字段：" + "、".join(fields)


def raise_field_errors(errors: Dict[str, str], context: Dict[str, Any]) -> None:
    """按冻结规则把字段错误映射为单个错误码或 VALIDATION_FAILED。"""
    if not errors:
        return
    if len(errors) == 1:
        field, code = next(iter(errors.items()))
        if code == "UNKNOWN_FIELD":
            message = unknown_field_message([field])
        elif code == "TITLE_TOO_LONG":
            message = field_message(field, code, length=context["title_length"])
        else:
            message = field_message(field, code)
        raise ApiError(400, code, message, {field: code})
    detail_text = "；".join(f"{name}={code}" for name, code in errors.items())
    raise ApiError(
        400,
        "VALIDATION_FAILED",
        f"{MESSAGES['VALIDATION_FAILED']}（{detail_text}）",
        dict(errors),
    )


def not_found_item(item_id: Any) -> ApiError:
    return ApiError(
        404, "NOT_FOUND", MESSAGES["NOT_FOUND_ITEM"].format(id=item_id), {"id": "NOT_FOUND"}
    )


def not_found_api() -> ApiError:
    return ApiError(404, "NOT_FOUND", MESSAGES["NOT_FOUND_API"], {"path": "NOT_FOUND"})


def method_not_allowed(allow: str) -> ApiError:
    return ApiError(
        405,
        "METHOD_NOT_ALLOWED",
        MESSAGES["METHOD_NOT_ALLOWED"].format(allow=allow),
        {},
        {"Allow": allow},
    )


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime(TIME_FORMAT)


def meta_payload() -> Dict[str, Any]:
    return {
        "statuses": [{"value": value, "label": label} for value, label in STATUSES],
        "priorities": [{"value": value, "label": label} for value, label in PRIORITIES],
        "default_status": DEFAULT_STATUS,
        "default_priority": DEFAULT_PRIORITY,
        "title_max_length": TITLE_MAX_LENGTH,
        "page_default": PAGE_DEFAULT,
        "page_size_default": PAGE_SIZE_DEFAULT,
        "page_size_min": PAGE_SIZE_MIN,
        "page_size_max": PAGE_SIZE_MAX,
        "query_max_length": QUERY_MAX_LENGTH,
    }


def parse_object_body(raw: bytes) -> Dict[str, Any]:
    """解析请求体：非法 JSON -> MALFORMED_JSON；非对象 -> NOT_AN_OBJECT。"""
    if not raw.strip():
        raise ApiError(400, "MALFORMED_JSON", MESSAGES["MALFORMED_JSON"])
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ApiError(400, "MALFORMED_JSON", MESSAGES["MALFORMED_JSON"]) from None
    if not isinstance(data, dict):
        raise ApiError(400, "NOT_AN_OBJECT", MESSAGES["NOT_AN_OBJECT"])
    return data


def stripped_title_of(raw: Any) -> str:
    return raw.strip() if isinstance(raw, str) else ""


def _validate_title_value(raw: Any) -> Tuple[Optional[str], Optional[str]]:
    if not isinstance(raw, str):
        return None, "INVALID_TYPE"
    stripped = raw.strip()
    if not stripped:
        return None, "TITLE_REQUIRED"
    if len(stripped) > TITLE_MAX_LENGTH:
        return None, "TITLE_TOO_LONG"
    return stripped, None


def _validate_enum(raw: Any, allowed: Tuple[str, ...]) -> bool:
    return isinstance(raw, str) and raw in allowed


def _collect_field_errors(
    data: Dict[str, Any], *, require_title: bool
) -> Tuple[Dict[str, str], Dict[str, Any]]:
    errors: Dict[str, str] = {}
    context: Dict[str, Any] = {"title_length": 0}

    for name in data:
        if name not in UPDATABLE_FIELDS:
            errors[name] = "UNKNOWN_FIELD"

    if require_title and "title" not in data:
        errors["title"] = "FIELD_REQUIRED"

    normalized_title: Optional[str] = None
    if "title" in data:
        normalized_title, title_error = _validate_title_value(data["title"])
        if title_error == "TITLE_TOO_LONG":
            context["title_length"] = len(stripped_title_of(data["title"]))
        if title_error:
            errors["title"] = title_error

    if "status" in data and not _validate_enum(data["status"], STATUS_VALUES):
        errors["status"] = "INVALID_STATUS"
    if "priority" in data and not _validate_enum(data["priority"], PRIORITY_VALUES):
        errors["priority"] = "INVALID_PRIORITY"

    context["title"] = normalized_title
    return errors, context


def validate_full_body(data: Dict[str, Any]) -> Dict[str, str]:
    """POST / PUT：title 必需，status、priority 键缺失时回落默认值。"""
    errors, context = _collect_field_errors(data, require_title=True)
    raise_field_errors(errors, context)
    return {
        "title": context["title"],
        "status": data["status"] if "status" in data else DEFAULT_STATUS,
        "priority": data["priority"] if "priority" in data else DEFAULT_PRIORITY,
    }


def validate_patch_body(data: Dict[str, Any]) -> Dict[str, Any]:
    """PATCH：至少一个可更新字段；出现的字段按各自规则校验。"""
    known_present = [name for name in UPDATABLE_FIELDS if name in data]
    unknown = [name for name in data if name not in UPDATABLE_FIELDS]
    if not known_present and not unknown:
        raise ApiError(400, "NO_FIELDS", MESSAGES["NO_FIELDS"], {})

    errors, context = _collect_field_errors(data, require_title=False)
    raise_field_errors(errors, context)
    values: Dict[str, Any] = {}
    if "title" in data:
        values["title"] = context["title"]
    if "status" in data:
        values["status"] = data["status"]
    if "priority" in data:
        values["priority"] = data["priority"]
    return values


def parse_item_id(segment: str) -> int:
    if not POSITIVE_INT_RE.match(segment):
        raise ApiError(400, "INVALID_ID", MESSAGES["INVALID_ID"], {"id": "INVALID_ID"})
    return int(segment)


def _parse_positive_int(
    raw: Optional[str], default: int, code: str, field: str, message: str
) -> int:
    if raw is None:
        return default
    if not POSITIVE_INT_RE.match(raw):
        raise ApiError(400, code, message, {field: code})
    return int(raw)


def parse_list_params(query: str) -> Dict[str, Any]:
    """解析列表查询参数；重复参数取第一个值。"""
    params = parse_qs(query, keep_blank_values=True)

    def first(name: str) -> Optional[str]:
        values = params.get(name)
        return values[0] if values else None

    status = first("status")
    if status is not None and status not in STATUS_VALUES:
        raise ApiError(
            400,
            "INVALID_STATUS_FILTER",
            MESSAGES["INVALID_STATUS_FILTER"],
            {"status": "INVALID_STATUS_FILTER"},
        )

    keyword = first("q")
    if keyword is not None:
        keyword = keyword.strip()
        if len(keyword) > QUERY_MAX_LENGTH:
            raise ApiError(
                400, "INVALID_QUERY", MESSAGES["INVALID_QUERY"], {"q": "INVALID_QUERY"}
            )
        if not keyword:
            keyword = None

    page = _parse_positive_int(
        first("page"), PAGE_DEFAULT, "INVALID_PAGE", "page", MESSAGES["INVALID_PAGE"]
    )
    page_size = _parse_positive_int(
        first("page_size"),
        PAGE_SIZE_DEFAULT,
        "INVALID_PAGE_SIZE",
        "page_size",
        MESSAGES["INVALID_PAGE_SIZE"],
    )
    if not PAGE_SIZE_MIN <= page_size <= PAGE_SIZE_MAX:
        raise ApiError(
            400,
            "INVALID_PAGE_SIZE",
            MESSAGES["INVALID_PAGE_SIZE"],
            {"page_size": "INVALID_PAGE_SIZE"},
        )

    return {"status": status, "q": keyword, "page": page, "page_size": page_size}


# ---------------------------------------------------------------------------
# 业务编排
# ---------------------------------------------------------------------------


def list_items(conn: sqlite3.Connection, params: Dict[str, Any]) -> Dict[str, Any]:
    status = params["status"]
    keyword = params["q"]
    page = params["page"]
    page_size = params["page_size"]

    total = repository.count_items(conn, status=status, keyword=keyword)
    rows = repository.query_items(
        conn,
        status=status,
        keyword=keyword,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    total_pages = (total + page_size - 1) // page_size if total else 0
    return {
        "items": [repository.row_to_item(row) for row in rows],
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": total_pages,
        "has_prev": page > 1,
        "has_next": page < total_pages,
    }


def create_item(conn: sqlite3.Connection, data: Dict[str, Any]) -> Dict[str, Any]:
    values = validate_full_body(data)
    timestamp = now_utc()
    item_id = repository.insert_item(
        conn,
        title=values["title"],
        status=values["status"],
        priority=values["priority"],
        created_at=timestamp,
        updated_at=timestamp,
    )
    row = repository.fetch_item(conn, item_id)
    if row is None:  # pragma: no cover - 写入后立即读取失败属于异常场景
        raise ApiError(500, "INTERNAL_ERROR", MESSAGES["INTERNAL_ERROR"])
    return repository.row_to_item(row)


def get_item(conn: sqlite3.Connection, item_id: int) -> Dict[str, Any]:
    row = repository.fetch_item(conn, item_id)
    if row is None:
        raise not_found_item(item_id)
    return repository.row_to_item(row)


def replace_item(
    conn: sqlite3.Connection, item_id: int, data: Dict[str, Any]
) -> Dict[str, Any]:
    values = validate_full_body(data)
    row = repository.fetch_item(conn, item_id)
    if row is None:
        raise not_found_item(item_id)
    repository.update_item(
        conn,
        item_id,
        title=values["title"],
        status=values["status"],
        priority=values["priority"],
        updated_at=now_utc(),
    )
    return get_item(conn, item_id)


def patch_item(
    conn: sqlite3.Connection, item_id: int, data: Dict[str, Any]
) -> Dict[str, Any]:
    values = validate_patch_body(data)
    row = repository.fetch_item(conn, item_id)
    if row is None:
        raise not_found_item(item_id)
    merged = {
        "title": values.get("title", row["title"]),
        "status": values.get("status", row["status"]),
        "priority": values.get("priority", row["priority"]),
    }
    repository.update_item(
        conn,
        item_id,
        title=merged["title"],
        status=merged["status"],
        priority=merged["priority"],
        updated_at=now_utc(),
    )
    return get_item(conn, item_id)


def delete_item(conn: sqlite3.Connection, item_id: int) -> Dict[str, Any]:
    row = repository.fetch_item(conn, item_id)
    if row is None:
        raise not_found_item(item_id)
    repository.delete_item(conn, item_id)
    return {"deleted": True, "id": item_id}
