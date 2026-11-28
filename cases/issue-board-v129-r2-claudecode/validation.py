"""Request parsing and field validation for the issue board API.

Implements the frozen error-code table (analysis-report.md §3.8) and the
frozen validation order: parse JSON -> path/query params -> body fields
(title -> description -> status -> priority) -> database operation.
The first error wins.
"""

import json

STATUSES = ("todo", "doing", "done")
PRIORITIES = ("high", "medium", "low")
TITLE_MAX = 80
DESCRIPTION_MAX = 2000
UPDATABLE_FIELDS = ("title", "description", "status", "priority")


class ApiError(Exception):
    """A validation/routing error with HTTP status and contract error code."""

    def __init__(self, http_status, code, message):
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message

    def to_body(self):
        return {"error": {"code": self.code, "message": self.message}}


def err(http_status, code, message):
    return ApiError(http_status, code, message)


# ---- body parsing ---------------------------------------------------------

def parse_json_object(raw_bytes):
    """Body must be a JSON object; Content-Type is not enforced (§3.2)."""
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise err(400, "INVALID_JSON", "请求体不是合法的 JSON，无法解析")
    if not isinstance(data, dict):
        raise err(400, "INVALID_JSON", "请求体必须是 JSON 对象")
    return data


# ---- field validation -----------------------------------------------------

def validate_title(value, required_present=True):
    """Trim both ends (Unicode), require non-empty, <= 80 code points."""
    if value is None:
        if required_present:
            raise err(400, "TITLE_REQUIRED", "标题缺失：标题为必填字段")
        return None
    if not isinstance(value, str):
        raise err(400, "TITLE_REQUIRED", "标题必须是字符串")
    title = value.strip()
    if not title:
        raise err(400, "TITLE_REQUIRED", "标题不能为空（去除两端空白后必填）")
    if len(title) > TITLE_MAX:
        raise err(
            400, "TITLE_TOO_LONG",
            "标题过长：最多 {} 个字符，当前 {} 个".format(TITLE_MAX, len(title)),
        )
    return title


def validate_description(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise err(400, "VALIDATION_ERROR", "description 字段必须是字符串")
    if len(value) > DESCRIPTION_MAX:
        raise err(
            400, "DESCRIPTION_TOO_LONG",
            "描述过长：最多 {} 个字符，当前 {} 个".format(
                DESCRIPTION_MAX, len(value)),
        )
    return value


def validate_status(value):
    if value is None:
        return None
    if not isinstance(value, str) or value not in STATUSES:
        raise err(
            400, "INVALID_STATUS",
            "状态非法：只允许 {}、{}、{}".format(*STATUSES),
        )
    return value


def validate_priority(value):
    if value is None:
        return None
    if not isinstance(value, str) or value not in PRIORITIES:
        raise err(
            400, "INVALID_PRIORITY",
            "优先级非法：只允许 {}、{}、{}".format(*PRIORITIES),
        )
    return value


def validate_create_body(data):
    """POST /api/items: only title required; others take defaults."""
    if "title" not in data:
        raise err(400, "TITLE_REQUIRED", "标题缺失：标题为必填字段")
    title = validate_title(data.get("title"))
    description = validate_description(data.get("description"))
    status = validate_status(data.get("status"))
    priority = validate_priority(data.get("priority"))
    return {
        "title": title,
        "description": "" if description is None else description,
        "status": "todo" if status is None else status,
        "priority": "medium" if priority is None else priority,
    }


def validate_update_body(data):
    """PUT /api/items/{id}: partial update; unknown fields ignored."""
    fields = {}
    if "title" in data:
        fields["title"] = validate_title(data["title"])
    if "description" in data:
        fields["description"] = validate_description(data["description"])
    if "status" in data:
        fields["status"] = validate_status(data["status"])
    if "priority" in data:
        fields["priority"] = validate_priority(data["priority"])
    if not fields:
        raise err(
            400, "NO_UPDATABLE_FIELDS",
            "请求体不含任何可更新字段（可更新：title、description、"
            "status、priority）",
        )
    return fields


# ---- path / query validation ----------------------------------------------

def parse_item_id(raw):
    """Path id must be a positive integer; else 400 INVALID_ID."""
    try:
        item_id = int(raw)
        if str(item_id) != raw.strip():
            raise ValueError
    except (ValueError, AttributeError):
        raise err(400, "INVALID_ID", "记录 id 非法：必须是正整数")
    if item_id <= 0:
        raise err(400, "INVALID_ID", "记录 id 非法：必须是正整数")
    return item_id


def parse_int_param(params, name, lo, hi, default, code, message):
    raw = params.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
        if str(value) != raw.strip():
            raise ValueError
    except ValueError:
        raise err(400, code, message)
    if value < lo or value > hi:
        raise err(400, code, message)
    return value


def validate_list_query(params):
    """Query params for GET /api/items (§3.3). First error wins."""
    status = params.get("status")
    if status is not None:
        if status not in STATUSES:
            raise err(
                400, "INVALID_STATUS",
                "状态筛选非法：只允许 {}、{}、{}".format(*STATUSES),
            )
    q = params.get("q")
    if q is not None:
        q = q.strip()
        if q == "":
            q = None
    page = parse_int_param(
        params, "page", 1, 10**9, 1,
        "INVALID_PAGINATION", "分页参数非法：page 必须是 ≥1 的整数",
    )
    page_size = parse_int_param(
        params, "page_size", 1, 100, 10,
        "INVALID_PAGINATION", "分页参数非法：page_size 必须是 1–100 的整数",
    )
    return status, q, page, page_size
