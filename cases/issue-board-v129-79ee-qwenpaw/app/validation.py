"""请求校验与错误模型（对应 design-spec §2.1、§3）。

所有校验失败抛出 ApiError，由 api 层转换为统一 JSON 错误体：
    {"error": {"code": ..., "message": ..., "field": ...}}
字符串长度一律按 Unicode 码点计数（Python len）。
"""

TITLE_MAX = 80
DESCRIPTION_MAX = 2000
STATUS_VALUES = ("todo", "doing", "done")
PRIORITY_VALUES = ("low", "medium", "high")
SORT_VALUES = ("id", "created_at", "updated_at", "priority", "status")
ORDER_VALUES = ("asc", "desc")


class ApiError(Exception):
    def __init__(self, http_status, code, message, field=None):
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message
        self.field = field
        self.message_extra = {}

    def to_body(self):
        error = {"code": self.code, "message": self.message}
        if self.field is not None:
            error["field"] = self.field
        return {"error": error}


def invalid_json(message="请求体不是合法 JSON"):
    return ApiError(400, "INVALID_JSON", message)


def invalid_field(message, field):
    return ApiError(400, "INVALID_FIELD", message, field)


def invalid_query_param(message, field):
    return ApiError(400, "INVALID_QUERY_PARAM", message, field)


def invalid_id(raw):
    return ApiError(400, "INVALID_ID", f"id 必须是正整数，收到：{raw!r}")


def not_found(issue_id):
    return ApiError(404, "NOT_FOUND", f"事项 {issue_id} 不存在")


def parse_body_json(raw_bytes):
    """POST/PATCH 请求体解析：空 body 或非法 JSON → INVALID_JSON。"""
    if raw_bytes is None or len(raw_bytes.strip()) == 0:
        raise invalid_json("请求体不能为空，且必须是合法 JSON 对象")
    try:
        import json
        data = json.loads(raw_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise invalid_json()
    if not isinstance(data, dict):
        raise invalid_json("请求体必须是 JSON 对象")
    return data


def parse_path_id(raw):
    """路径 id：必须为正整数字面量（拒绝 0、-1、abc、1.5、空白等）。"""
    text = raw.strip()
    if not text.isdigit():
        raise invalid_id(raw)
    value = int(text)
    if value < 1:
        raise invalid_id(raw)
    return value


def clean_title(value, required_message="标题必填，且必须是字符串"):
    """title：必须是字符串，去两端空白后 1–80 码点。返回入库值。"""
    if value is None or not isinstance(value, str):
        raise invalid_field(required_message, "title")
    stripped = value.strip()
    if not stripped:
        raise invalid_field("标题去除首尾空白后不能为空", "title")
    if len(stripped) > TITLE_MAX:
        raise invalid_field(
            f"标题最长 {TITLE_MAX} 字（去除首尾空白后当前 {len(stripped)} 字）",
            "title")
    return stripped


def clean_description(value):
    """description：null/缺省 → ""；字符串去空白后 ≤2000 码点。"""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise invalid_field("描述必须是字符串或 null", "description")
    stripped = value.strip()
    if len(stripped) > DESCRIPTION_MAX:
        raise invalid_field(
            f"描述最长 {DESCRIPTION_MAX} 字（去除首尾空白后当前 {len(stripped)} 字）",
            "description")
    return stripped


def clean_status(value, default=None):
    if value is None:
        if default is not None:
            return default
        raise invalid_field(
            f"status 不能为 null，合法取值：{' / '.join(STATUS_VALUES)}", "status")
    if not isinstance(value, str) or value not in STATUS_VALUES:
        raise invalid_field(
            f"status 取值非法：{' / '.join(STATUS_VALUES)}", "status")
    return value


def clean_priority(value, default=None):
    if value is None:
        if default is not None:
            return default
        raise invalid_field(
            f"priority 不能为 null，合法取值：{' / '.join(PRIORITY_VALUES)}",
            "priority")
    if not isinstance(value, str) or value not in PRIORITY_VALUES:
        raise invalid_field(
            f"priority 取值非法：{' / '.join(PRIORITY_VALUES)}", "priority")
    return value


def validate_create_payload(data):
    """POST /api/issues 字段校验，顺序：title → description → status → priority。"""
    if "title" not in data or data["title"] is None:
        raise invalid_field("标题必填（title 不能缺失或为 null）", "title")
    title = clean_title(data["title"])
    description = clean_description(data.get("description"))
    status = clean_status(data.get("status"), default="todo")
    priority = clean_priority(data.get("priority"), default="medium")
    return {"title": title, "description": description,
            "status": status, "priority": priority}


def validate_patch_payload(data):
    """PATCH 字段校验：只处理出现的字段；顺序同 POST。返回 updates dict。"""
    updates = {}
    if "title" in data:
        if data["title"] is None:
            raise invalid_field("标题必填（title 不能为 null）", "title")
        updates["title"] = clean_title(data["title"])
    if "description" in data:
        updates["description"] = clean_description(data["description"])
    if "status" in data:
        updates["status"] = clean_status(data["status"])
    if "priority" in data:
        updates["priority"] = clean_priority(data["priority"])
    return updates


def _parse_positive_int(raw, name, minimum, maximum=None):
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise invalid_query_param(f"{name} 必须是整数，收到：{raw!r}", name)
    if value < minimum or (maximum is not None and value > maximum):
        bound = f"≥{minimum}" if maximum is None else f"{minimum}–{maximum}"
        raise invalid_query_param(f"{name} 必须在 {bound} 范围内，收到：{value}", name)
    return value


def validate_list_params(query):
    """GET /api/issues 查询参数校验与归一化。

    query: dict[str, list[str]]（parse_qs 结果，keep_blank_values=True）。
    返回归一化 dict：keyword/status/page/page_size/sort/order。
    """
    def first(name):
        values = query.get(name)
        return values[0] if values else None

    keyword_raw = first("keyword")
    keyword = keyword_raw.strip() if keyword_raw else ""

    status_raw = first("status")
    status = None
    if status_raw is not None and status_raw.strip() != "":
        status = status_raw.strip()
        if status not in STATUS_VALUES:
            raise invalid_query_param(
                f"status 取值非法：{' / '.join(STATUS_VALUES)}（留空表示全部）",
                "status")

    sort_raw = first("sort")
    sort = "updated_at"
    if sort_raw is not None and sort_raw.strip() != "":
        sort = sort_raw.strip()
        if sort not in SORT_VALUES:
            raise invalid_query_param(
                f"sort 取值非法：{' / '.join(SORT_VALUES)}", "sort")

    order_raw = first("order")
    order = "desc"
    if order_raw is not None and order_raw.strip() != "":
        order = order_raw.strip().lower()
        if order not in ORDER_VALUES:
            raise invalid_query_param(
                f"order 取值非法：{' / '.join(ORDER_VALUES)}", "order")

    page_raw = first("page")
    page = 1 if page_raw is None or page_raw.strip() == "" else \
        _parse_positive_int(page_raw.strip(), "page", 1)

    page_size_raw = first("page_size")
    page_size = 10 if page_size_raw is None or page_size_raw.strip() == "" else \
        _parse_positive_int(page_size_raw.strip(), "page_size", 1, 100)

    return {"keyword": keyword, "status": status, "page": page,
            "page_size": page_size, "sort": sort, "order": order}
