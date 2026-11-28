"""业务逻辑：校验、CRUD、搜索/筛选/分页。

所有校验错误通过 ``ApiError`` 抛出，携带 HTTP 状态码、错误码 code 与中文
message（见 analysis.md 2.4 错误码表）。SQL 一律参数化查询。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

# ---- 枚举与常量 -----------------------------------------------------------

STATUS_VALUES = ("todo", "in_progress", "done")
PRIORITY_VALUES = ("high", "medium", "low")

STATUS_LABELS = {"todo": "待办", "in_progress": "进行中", "done": "完成"}
PRIORITY_LABELS = {"high": "高", "medium": "中", "low": "低"}

TITLE_MAX_LENGTH = 80
DESCRIPTION_MAX_LENGTH = 2000
PAGE_SIZE_DEFAULT = 10
PAGE_SIZE_MIN = 1
PAGE_SIZE_MAX = 100

DEFAULT_STATUS = "todo"
DEFAULT_PRIORITY = "medium"


class ApiError(Exception):
    """统一 API 错误：携带 http_status、code、message。"""

    def __init__(self, http_status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message

    def to_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message}}


def now_iso() -> str:
    """返回 ISO-8601 UTC 秒级精度字符串，如 2026-11-28T20:34:56Z。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- 字段校验 -------------------------------------------------------------

def _validate_title(raw) -> str:
    if raw is None:
        raise ApiError(400, "TITLE_REQUIRED", "标题去除首尾空白后不能为空")
    if not isinstance(raw, str):
        raise ApiError(400, "TITLE_REQUIRED", "标题必须为字符串且去除首尾空白后不能为空")
    title = raw.strip()
    if not title:
        raise ApiError(400, "TITLE_REQUIRED", "标题去除首尾空白后不能为空")
    if len(title) > TITLE_MAX_LENGTH:
        raise ApiError(
            400,
            "TITLE_TOO_LONG",
            f"标题最长 {TITLE_MAX_LENGTH} 字（当前 {len(title)} 字）",
        )
    return title


def _validate_description(raw) -> str:
    # 缺省或 null 视为空串；必须为字符串；长度上限 2000；原样保存不去空白。
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ApiError(400, "INVALID_DESCRIPTION", "描述必须为字符串")
    if len(raw) > DESCRIPTION_MAX_LENGTH:
        raise ApiError(
            400,
            "DESCRIPTION_TOO_LONG",
            f"描述最长 {DESCRIPTION_MAX_LENGTH} 字（当前 {len(raw)} 字）",
        )
    return raw


def _validate_status(raw) -> str:
    if raw is None:
        return DEFAULT_STATUS
    if not isinstance(raw, str) or raw not in STATUS_VALUES:
        raise ApiError(
            400,
            "INVALID_STATUS",
            f"状态必须是 {'/'.join(STATUS_VALUES)} 之一",
        )
    return raw


def _validate_priority(raw) -> str:
    if raw is None:
        return DEFAULT_PRIORITY
    if not isinstance(raw, str) or raw not in PRIORITY_VALUES:
        raise ApiError(
            400,
            "INVALID_PRIORITY",
            f"优先级必须是 {'/'.join(PRIORITY_VALUES)} 之一",
        )
    return raw


def parse_positive_id(raw) -> int:
    """路径 {id} 必须为正整数字面量，否则 400 INVALID_ID。"""
    if isinstance(raw, bool):
        raise ApiError(400, "INVALID_ID", "事项 ID 必须为正整数")
    try:
        value = int(str(raw))
    except (TypeError, ValueError):
        raise ApiError(400, "INVALID_ID", "事项 ID 必须为正整数")
    if value <= 0:
        raise ApiError(400, "INVALID_ID", "事项 ID 必须为正整数")
    return value


# ---- 行 → dict ------------------------------------------------------------

_COLUMNS = ("id", "title", "description", "status", "priority", "created_at", "updated_at")


def _row_to_dict(row: sqlite3.Row) -> dict:
    return {key: row[key] for key in _COLUMNS}


# ---- CRUD -----------------------------------------------------------------

def create_issue(conn: sqlite3.Connection, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ApiError(400, "INVALID_JSON", "请求体必须为 JSON 对象")

    title = _validate_title(payload.get("title"))
    description = _validate_description(payload.get("description"))
    status = _validate_status(payload.get("status"))
    priority = _validate_priority(payload.get("priority"))

    ts = now_iso()
    try:
        cur = conn.execute(
            """
            INSERT INTO issues (title, description, status, priority, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (title, description, status, priority, ts, ts),
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        raise ApiError(500, "INTERNAL_ERROR", f"创建事项失败：{exc}")
    new_id = cur.lastrowid
    return get_issue(conn, new_id)


def get_issue(conn: sqlite3.Connection, issue_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM issues WHERE id = ?",
        (issue_id,),
    ).fetchone()
    if row is None:
        raise ApiError(404, "ISSUE_NOT_FOUND", f"事项 {issue_id} 不存在")
    return _row_to_dict(row)


def update_issue(conn: sqlite3.Connection, issue_id: int, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ApiError(400, "INVALID_JSON", "请求体必须为 JSON 对象")

    updatable = ("title", "description", "status", "priority")
    updates: dict = {}

    if "title" in payload:
        updates["title"] = _validate_title(payload["title"])
    if "description" in payload:
        # PUT 时显式给出 description：null 视为清空为空串，仍走类型/长度校验。
        updates["description"] = _validate_description(payload["description"])
    if "status" in payload:
        # PUT 给出 status 时必须为枚举之一；缺省不改动。
        raw = payload["status"]
        if not isinstance(raw, str) or raw not in STATUS_VALUES:
            raise ApiError(
                400,
                "INVALID_STATUS",
                f"状态必须是 {'/'.join(STATUS_VALUES)} 之一",
            )
        updates["status"] = raw
    if "priority" in payload:
        raw = payload["priority"]
        if not isinstance(raw, str) or raw not in PRIORITY_VALUES:
            raise ApiError(
                400,
                "INVALID_PRIORITY",
                f"优先级必须是 {'/'.join(PRIORITY_VALUES)} 之一",
            )
        updates["priority"] = raw

    if not updates:
        raise ApiError(400, "EMPTY_UPDATE", "没有需要更新的有效字段")

    # 先确认存在性：不存在 → 404（固定顺序 INVALID_ID → 请求体校验 → 404）。
    get_issue(conn, issue_id)

    set_clause = ", ".join(f"{key} = ?" for key in updates)
    params = list(updates.values())
    params.append(now_iso())
    params.append(issue_id)
    try:
        conn.execute(
            f"UPDATE issues SET {set_clause}, updated_at = ? WHERE id = ?",
            params,
        )
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        raise ApiError(500, "INTERNAL_ERROR", f"更新事项失败：{exc}")
    return get_issue(conn, issue_id)


def delete_issue(conn: sqlite3.Connection, issue_id: int) -> dict:
    # 先确认存在性：不存在 → 404（重复删除第二次返回 404）。
    get_issue(conn, issue_id)
    try:
        conn.execute("DELETE FROM issues WHERE id = ?", (issue_id,))
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        raise ApiError(500, "INTERNAL_ERROR", f"删除事项失败：{exc}")
    return {"ok": True, "id": issue_id}


# ---- 列表：搜索 / 筛选 / 分页 ---------------------------------------------

def _escape_like(value: str) -> str:
    """转义 SQL LIKE 通配符，使 %、_、\\ 按字面量匹配。"""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def parse_pagination(raw_page, raw_page_size):
    """校验并返回 (page, page_size)。"""
    # page 默认 1
    if raw_page is None or raw_page == "":
        page = 1
    else:
        try:
            page = int(str(raw_page))
        except (TypeError, ValueError):
            raise ApiError(400, "INVALID_PAGE", "页码必须为 ≥1 的整数")
        if page < 1:
            raise ApiError(400, "INVALID_PAGE", "页码必须为 ≥1 的整数")

    # page_size 默认 10，范围 1-100
    if raw_page_size is None or raw_page_size == "":
        page_size = PAGE_SIZE_DEFAULT
    else:
        try:
            page_size = int(str(raw_page_size))
        except (TypeError, ValueError):
            raise ApiError(400, "INVALID_PAGE_SIZE", f"每页条数必须为 {PAGE_SIZE_MIN}-{PAGE_SIZE_MAX} 的整数")
        if page_size < PAGE_SIZE_MIN or page_size > PAGE_SIZE_MAX:
            raise ApiError(400, "INVALID_PAGE_SIZE", f"每页条数必须为 {PAGE_SIZE_MIN}-{PAGE_SIZE_MAX} 的整数")

    return page, page_size


def parse_status_filter(raw_status):
    """校验状态筛选参数；空/缺省返回 None 表示不过滤。"""
    if raw_status is None or raw_status == "":
        return None
    if raw_status not in STATUS_VALUES:
        raise ApiError(
            400,
            "INVALID_STATUS",
            f"状态必须是 {'/'.join(STATUS_VALUES)} 之一",
        )
    return raw_status


def list_issues(
    conn: sqlite3.Connection,
    keyword: str = "",
    status: str | None = None,
    page: int = 1,
    page_size: int = PAGE_SIZE_DEFAULT,
) -> dict:
    where_clauses = []
    params: list = []

    if keyword:
        # 对 title 与 description 做子串匹配（OR）；LIKE 大小写不敏感（ASCII）。
        pattern = f"%{_escape_like(keyword)}%"
        where_clauses.append("(title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')")
        params.extend([pattern, pattern])

    if status:
        where_clauses.append("status = ?")
        params.append(status)

    where_sql = (" WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

    total_row = conn.execute(
        f"SELECT COUNT(*) AS c FROM issues{where_sql}",
        params,
    ).fetchone()
    total = int(total_row["c"])

    total_pages = (total + page_size - 1) // page_size if total > 0 else 0
    offset = (page - 1) * page_size

    rows = conn.execute(
        f"""
        SELECT * FROM issues{where_sql}
        ORDER BY created_at DESC, id DESC
        LIMIT ? OFFSET ?
        """,
        [*params, page_size, offset],
    ).fetchall()

    items = [_row_to_dict(r) for r in rows]
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": total_pages,
    }


# ---- 元数据 ---------------------------------------------------------------

def get_meta() -> dict:
    return {
        "statuses": [{"value": v, "label": STATUS_LABELS[v]} for v in STATUS_VALUES],
        "priorities": [{"value": v, "label": PRIORITY_LABELS[v]} for v in PRIORITY_VALUES],
        "page_size_default": PAGE_SIZE_DEFAULT,
        "title_max_length": TITLE_MAX_LENGTH,
    }
