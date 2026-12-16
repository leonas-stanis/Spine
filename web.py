from __future__ import annotations

from typing import Any
from urllib.parse import urlencode, urlsplit

from starlette.requests import Request
from starlette.responses import JSONResponse

from config import STATUS_LABELS, templates


def render_form(
    request: Request,
    *,
    form_title: str,
    fields: list[dict[str, Any]],
    datalists: dict[str, list[str]],
    action: str,
    cancel_url: str,
    active_tab: str,
    submit_label: str = "Save",
    error: str | None = None,
    status_code: int = 200,
    modal: bool = False,
    **extra: Any,
):
    template_name = "form_modal.html" if modal else "form.html"
    if modal:
        separator = "&" if "?" in action else "?"
        action = f"{action}{separator}modal=1"
    return templates.TemplateResponse(
        request,
        template_name,
        {
            "request": request,
            "active_tab": active_tab,
            "form_title": form_title,
            "fields": fields,
            "datalists": datalists,
            "action": action,
            "cancel_url": cancel_url,
            "submit_label": submit_label,
            "error": error,
            "modal": modal,
            **extra,
        },
        status_code=status_code,
    )


async def read_form(request: Request) -> dict[str, str]:
    form = await request.form()
    return {key: str(value).strip() for key, value in form.items()}


def is_ajax(request: Request) -> bool:
    requested_with = request.headers.get("x-requested-with", "").lower()
    accept = request.headers.get("accept", "").lower()
    return requested_with == "xmlhttprequest" or "application/json" in accept


def chip_json(
    field: str, value: str, display: str | None = None, **extra: Any
) -> JSONResponse:
    return JSONResponse(
        {
            "ok": True,
            "field": field,
            "value": value,
            "display": (value or "—") if display is None else display,
            **extra,
        }
    )


def game_search(q: str) -> tuple[str, list[str]]:
    if not q:
        return "", []
    like = f"%{q}%"
    return (
        """
        AND (
            g.canonical_title LIKE ?
            OR EXISTS (
                SELECT 1
                FROM title_aliases ta
                WHERE ta.game_id = g.id AND ta.raw_title LIKE ?
            )
        )
        """,
        [like, like],
    )


def status_filter(value: str) -> tuple[str, list[str]]:
    if value in STATUS_LABELS:
        return " AND g.status = ?", [value]
    return "", []


def parse_sort(
    request: Request,
    allowed_sorts: dict[str, str],
    default_sort: str,
    default_dir: str,
) -> tuple[str, str]:
    sort = request.query_params.get("sort", "")
    if sort not in allowed_sorts:
        sort = default_sort
    direction = request.query_params.get("dir", "").lower()
    if direction not in {"asc", "desc"}:
        direction = default_dir
    return sort, direction


def build_view_links(request: Request) -> dict[str, str]:
    path = request.url.path
    params = {
        name: value
        for name, value in request.query_params.items()
        if name != "view" and value
    }
    links: dict[str, str] = {}
    for name in ("table", "capsule"):
        query = dict(params)
        query["view"] = name
        links[name] = f"{path}?{urlencode(query)}"
    return links


def build_sort_links(
    path: str,
    base_params: dict[str, str],
    allowed_sorts: dict[str, str],
    sort: str,
    direction: str,
) -> dict[str, str]:
    links: dict[str, str] = {}
    for key in allowed_sorts:
        next_dir = "desc" if key == sort and direction == "asc" else "asc"
        params = {name: value for name, value in base_params.items() if value}
        params["sort"] = key
        params["dir"] = next_dir
        links[key] = f"{path}?{urlencode(params)}"
    return links


def build_order_by(expression: str, direction: str, tie_breaker: str) -> str:
    direction_sql = "DESC" if direction == "desc" else "ASC"
    return f"ORDER BY ({expression} IS NULL) ASC, {expression} {direction_sql}, {tie_breaker}"


def safe_return_to(value: str | None, fallback: str) -> str:
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return fallback
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return fallback
    return value
