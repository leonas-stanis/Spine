from __future__ import annotations

from typing import Any

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import RedirectResponse

from config import PURCHASE_SORTS, templates
from database import (
    PURCHASE_STAT_SETTING_DEFAULTS,
    db,
    delete_game_record,
    get_or_create_store,
    get_purchase,
    purchase_statistics,
    save_purchase,
    store_names,
)
from forms import purchase_form_context
from game_titles import canonical_store, clean_title
from validation import FormError
from web import (
    build_sort_links,
    build_view_links,
    chip_json,
    is_ajax,
    parse_sort,
    read_form,
    render_form,
    safe_return_to,
)


def purchases(request: Request):
    q = request.query_params.get("q", "").strip()
    view = request.query_params.get("view", "table")
    if view not in {"table", "capsule"}:
        view = "table"
    view_links = build_view_links(request)
    sort, direction = parse_sort(request, PURCHASE_SORTS, "purchased", "desc")
    sort_links = build_sort_links(
        "/purchases",
        {"q": q, "view": view},
        PURCHASE_SORTS,
        sort,
        direction,
    )

    direction_sql = "DESC" if direction == "desc" else "ASC"
    if sort == "purchased":
        group_direction = direction_sql
        within_order = "p.source_row DESC"
    else:
        group_direction = "DESC"
        within_order = (
            f"({PURCHASE_SORTS[sort]} IS NULL) ASC, "
            f"{PURCHASE_SORTS[sort]} {direction_sql}, p.source_row DESC"
        )
    order_by = (
        f"ORDER BY (p.purchased_on IS NULL) ASC, "
        f"p.purchased_on {group_direction}, {within_order}"
    )

    params: list[str] = []
    search_sql = ""
    if q:
        like = f"%{q}%"
        search_sql = """
            AND (
                p.raw_title LIKE ?
                OR g.canonical_title LIKE ?
                OR COALESCE(s.name, '') LIKE ?
                OR COALESCE(p.store_raw, '') LIKE ?
            )
        """
        params = [like, like, like, like]

    sql = f"""
        SELECT
            p.id,
            p.raw_title,
            p.price,
            p.store_raw,
            p.purchased_on,
            p.purchase_date_confidence,
            s.name AS store_name,
            g.id AS game_id,
            g.canonical_title,
            g.time_to_beat_minutes
        FROM purchases p
        JOIN games g ON g.id = p.game_id
        LEFT JOIN stores s ON s.id = p.store_id
        WHERE 1 = 1
        {search_sql}
        {order_by}
    """
    with db() as connection:
        rows = connection.execute(sql, params).fetchall()
        chip_options = {"stores": store_names(connection)}
        stats = purchase_statistics(connection)

    total = sum(float(row["price"] or 0) for row in rows)

    purchase_groups: list[dict[str, Any]] = []
    for row in rows:
        key = row["purchased_on"]
        if not purchase_groups or purchase_groups[-1]["key"] != key:
            purchase_groups.append(
                {
                    "key": key,
                    "date": key,
                    "rows": [],
                    "count": 0,
                    "total": 0.0,
                }
            )
        group = purchase_groups[-1]
        group["rows"].append(row)
        group["count"] += 1
        group["total"] += float(row["price"] or 0)

    for group in purchase_groups:
        group["average"] = group["total"] / group["count"] if group["count"] else 0.0
        group.pop("key", None)

    return templates.TemplateResponse(
        request,
        "purchases.html",
        {
            "request": request,
            "active_tab": "purchases",
            "rows": rows,
            "purchase_groups": purchase_groups,
            "q": q,
            "total": total,
            "chip_options": chip_options,
            "stats": stats,
            "open_stats": request.query_params.get("stats") == "1",
            "sort": sort,
            "dir": direction,
            "sort_links": sort_links,
            "view": view,
            "view_links": view_links,
        },
    )

async def update_purchase_field(request: Request):
    purchase_id = request.path_params["purchase_id"]
    data = await read_form(request)
    field = (data.get("field") or "").strip()
    value = clean_title(data.get("value", ""))
    return_to = data.get("return_to")

    if field != "store":
        raise HTTPException(status_code=400)

    with db(write=True) as connection:
        purchase = connection.execute("SELECT id FROM purchases WHERE id = ?", (purchase_id,)).fetchone()
        if not purchase:
            raise HTTPException(status_code=404)
        store_id = get_or_create_store(connection, value) if value else None
        connection.execute(
            "UPDATE purchases SET store_id = ?, store_raw = ? WHERE id = ?",
            (store_id, value or None, purchase_id),
        )
        if is_ajax(request):
            display = canonical_store(value) if value else ""
            return chip_json(field, display)

    return RedirectResponse(safe_return_to(return_to, "/purchases"), status_code=303)

def purchases_new(request: Request):
    with db() as connection:
        context = purchase_form_context(connection)
    return render_form(
        request,
        action="/purchases/new",
        submit_label="Add purchase",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


async def purchases_create(request: Request):
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            save_purchase(connection, data=data)
        return RedirectResponse("/purchases", status_code=303)
    except FormError as exc:
        with db() as connection:
            context = purchase_form_context(connection, values=data)
        return render_form(
            request,
            action="/purchases/new",
            submit_label="Add purchase",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )


def purchases_edit(request: Request):
    purchase_id = request.path_params["purchase_id"]
    with db() as connection:
        purchase = get_purchase(connection, purchase_id)
        if not purchase:
            raise HTTPException(status_code=404)
        context = purchase_form_context(connection, purchase=purchase)
    return render_form(
        request,
        action=f"/purchases/{purchase_id}/edit",
        submit_label="Save changes",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


async def purchases_update(request: Request):
    purchase_id = request.path_params["purchase_id"]
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            save_purchase(connection, data=data, purchase_id=purchase_id)
        return RedirectResponse("/purchases", status_code=303)
    except FormError as exc:
        with db() as connection:
            purchase = get_purchase(connection, purchase_id)
            if not purchase:
                raise HTTPException(status_code=404)
            context = purchase_form_context(connection, purchase=purchase, values=data)
        return render_form(
            request,
            action=f"/purchases/{purchase_id}/edit",
            submit_label="Save changes",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )


async def purchases_delete(request: Request):
    purchase_id = request.path_params["purchase_id"]
    data = await read_form(request)
    with db(write=True) as connection:
        purchase = connection.execute("SELECT game_id FROM purchases WHERE id = ?", (purchase_id,)).fetchone()
        if not purchase:
            raise HTTPException(status_code=404)
        delete_game_record(connection, int(purchase["game_id"]))
    return RedirectResponse(safe_return_to(data.get("return_to"), "/purchases"), status_code=303)


async def update_purchase_statistics(request: Request):
    data = await read_form(request)
    values: dict[str, str] = {}
    for key in PURCHASE_STAT_SETTING_DEFAULTS:
        raw = (data.get(key) or "").replace("€", "").replace(" ", "")
        if "," in raw and "." not in raw:
            raw = raw.replace(",", ".")
        try:
            value = max(0.0, float(raw))
        except ValueError:
            value = PURCHASE_STAT_SETTING_DEFAULTS[key]
        values[key] = f"{value:.2f}"

    with db(write=True) as connection:
        for key, value in values.items():
            connection.execute(
                """
                INSERT INTO app_settings (key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    return RedirectResponse("/purchases?stats=1", status_code=303)
