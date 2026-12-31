from __future__ import annotations

import json
from datetime import date

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from config import CART_SORTS, templates
from database import (
    add_game_platform,
    db,
    ensure_game_in_backlog,
    ensure_library_item,
    get_cart_budget,
    get_cart_item,
    get_or_create_game,
    get_or_create_store,
    save_cart,
    store_names,
)
from forms import cart_form_context
from game_titles import canonical_store, clean_title
from validation import FormError, parse_price
from web import (
    build_order_by,
    build_sort_links,
    build_view_links,
    chip_json,
    is_ajax,
    parse_sort,
    read_form,
    render_form,
    safe_return_to,
)


def cart(request: Request):
    view = request.query_params.get("view", "table")
    if view not in {"table", "capsule"}:
        view = "table"
    view_links = build_view_links(request)
    sort, direction = parse_sort(request, CART_SORTS, "title", "asc")
    order_by = build_order_by(CART_SORTS[sort], direction, "ci.id")
    sort_links = build_sort_links(
        "/cart", {"view": view}, CART_SORTS, sort, direction
    )
    with db() as connection:
        rows = connection.execute(
            f"SELECT * FROM cart_items ci {order_by}"
        ).fetchall()
        chip_options = {"stores": store_names(connection)}
        budget = get_cart_budget(connection)

    total = sum(float(row["price"] or 0) for row in rows)
    difference = budget - total

    store_totals_map: dict[str, float] = {}
    for row in rows:
        store = row["platform_label"] or "No store"
        store_totals_map[store] = store_totals_map.get(store, 0.0) + float(row["price"] or 0)
    store_totals = [
        {"store": store, "total": value}
        for store, value in sorted(store_totals_map.items())
    ]

    return templates.TemplateResponse(
        request,
        "cart.html",
        {
            "request": request,
            "active_tab": "cart",
            "rows": rows,
            "chip_options": chip_options,
            "budget": budget,
            "budget_value": f"{budget:.2f}",
            "total": total,
            "difference": difference,
            "store_totals": store_totals,
            "sort": sort,
            "dir": direction,
            "sort_links": sort_links,
            "view": view,
            "view_links": view_links,
        },
    )

def cart_new(request: Request):
    with db() as connection:
        context = cart_form_context(connection)
    return render_form(
        request,
        action="/cart/new",
        submit_label="Add item",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


def _cart_platform_options(connection) -> list[tuple[str, str]]:
    return [("", "No store")] + [
        (name, name) for name in store_names(connection)
    ]


def _cart_queue_context(connection, *, queue_items=None, error=None) -> dict:
    return {
        "platform_options": _cart_platform_options(connection),
        "queue_items": queue_items or [],
        "error": error,
    }


def _cart_bundle_context(connection, *, values=None, error=None) -> dict:
    return {
        "platform_options": _cart_platform_options(connection),
        "values": values or {},
        "error": error,
    }


def cart_queue(request: Request):
    if request.query_params.get("modal") != "1":
        return RedirectResponse("/cart", status_code=303)
    with db() as connection:
        context = _cart_queue_context(connection)
    return templates.TemplateResponse(request, "cart_queue_modal.html", context)


async def cart_queue_create(request: Request):
    data = await read_form(request)
    queue_items: list[dict[str, str]] = []
    error = None

    try:
        raw = data.get("items", "").strip()
        try:
            parsed = json.loads(raw) if raw else []
        except (TypeError, ValueError) as exc:
            raise FormError("Could not read the queue.") from exc
        if not isinstance(parsed, list) or not parsed:
            raise FormError("Add at least one game to the queue.")
        if len(parsed) > 200:
            raise FormError("Too many items in one queue.")

        for entry in parsed:
            if not isinstance(entry, dict):
                raise FormError("Invalid queue entry.")
            queue_items.append(
                {
                    "title": str(entry.get("title") or "").strip(),
                    "price": str(entry.get("price") or "").strip(),
                    "platform": str(entry.get("platform") or "").strip(),
                }
            )

        with db(write=True) as connection:
            for item in queue_items:
                save_cart(connection, data=item)
    except FormError as exc:
        error = str(exc)

    if error:
        with db() as connection:
            context = _cart_queue_context(
                connection, queue_items=queue_items, error=error
            )
        return templates.TemplateResponse(
            request, "cart_queue_modal.html", context, status_code=400
        )
    return RedirectResponse("/cart", status_code=303)


def cart_bundle(request: Request):
    if request.query_params.get("modal") != "1":
        return RedirectResponse("/cart", status_code=303)
    with db() as connection:
        context = _cart_bundle_context(connection)
    return templates.TemplateResponse(request, "cart_bundle_modal.html", context)


async def cart_bundle_create(request: Request):
    data = await read_form(request)
    values = {
        "bundle_price": data.get("bundle_price", ""),
        "platform": data.get("platform", ""),
        "titles": data.get("titles", ""),
    }
    error = None

    try:
        price = parse_price(values["bundle_price"])
        titles = [
            line.strip()
            for line in values["titles"].splitlines()
            if line.strip()
        ]
        if not titles:
            raise FormError("Add at least one game to the bundle.")
        if len(titles) > 200:
            raise FormError("Too many games in one bundle.")

        total_cents = int(round(price * 100))
        base, remainder = divmod(total_cents, len(titles))
        shares = [
            base + (1 if index < remainder else 0)
            for index in range(len(titles))
        ]

        with db(write=True) as connection:
            for title, share in zip(titles, shares):
                save_cart(
                    connection,
                    data={
                        "title": title,
                        "price": f"{share / 100:.2f}",
                        "platform": values["platform"],
                    },
                )
    except FormError as exc:
        error = str(exc)

    if error:
        with db() as connection:
            context = _cart_bundle_context(
                connection, values=values, error=error
            )
        return templates.TemplateResponse(
            request, "cart_bundle_modal.html", context, status_code=400
        )
    return RedirectResponse("/cart", status_code=303)


async def cart_create(request: Request):
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            save_cart(connection, data=data)
        return RedirectResponse("/cart", status_code=303)
    except FormError as exc:
        with db() as connection:
            context = cart_form_context(connection, values=data)
        return render_form(
            request,
            action="/cart/new",
            submit_label="Add item",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )


def cart_edit(request: Request):
    item_id = request.path_params["item_id"]
    with db() as connection:
        item = get_cart_item(connection, item_id)
        if not item:
            raise HTTPException(status_code=404)
        context = cart_form_context(connection, item=item)
    return render_form(
        request,
        action=f"/cart/{item_id}/edit",
        submit_label="Save changes",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


async def cart_update(request: Request):
    item_id = request.path_params["item_id"]
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            save_cart(connection, data=data, item_id=item_id)
        return RedirectResponse("/cart", status_code=303)
    except FormError as exc:
        with db() as connection:
            item = get_cart_item(connection, item_id)
            if not item:
                raise HTTPException(status_code=404)
            context = cart_form_context(connection, item=item, values=data)
        return render_form(
            request,
            action=f"/cart/{item_id}/edit",
            submit_label="Save changes",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )


async def cart_delete(request: Request):
    item_id = request.path_params["item_id"]
    data = await read_form(request)
    with db(write=True) as connection:
        item = connection.execute("SELECT id FROM cart_items WHERE id = ?", (item_id,)).fetchone()
        if not item:
            raise HTTPException(status_code=404)
        connection.execute("DELETE FROM cart_items WHERE id = ?", (item_id,))
    return RedirectResponse(safe_return_to(data.get("return_to"), "/cart"), status_code=303)


async def update_cart_budget(request: Request):
    data = await read_form(request)
    raw = (data.get("budget") or "0").replace("€", "").replace(" ", "").replace(",", ".")
    try:
        budget = max(0.0, float(raw))
    except ValueError:
        budget = 0.0

    with db(write=True) as connection:
        connection.execute(
            """
            INSERT INTO app_settings (key, value)
            VALUES ('cart_budget', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (f"{budget:.2f}",),
        )

    return RedirectResponse("/cart", status_code=303)


async def cart_checkout(request: Request):
    with db(write=True) as connection:
        items = connection.execute("SELECT * FROM cart_items ORDER BY id").fetchall()
        if not items:
            return RedirectResponse("/cart", status_code=303)

        next_source_row = int(
            connection.execute("SELECT COALESCE(MAX(source_row), 0) + 1 FROM purchases").fetchone()[0]
        )
        purchased_on = date.today().isoformat()

        for item in items:
            title = item["title"]
            game_id = get_or_create_game(connection, title, source="purchases")
            price = float(item["price"]) if item["price"] is not None else 0.0
            store_raw = clean_title(item["platform_label"] or "")
            store_id = get_or_create_store(connection, store_raw) if store_raw else None
            connection.execute(
                """
                INSERT INTO purchases
                    (game_id, raw_title, price, store_id, store_raw, purchased_on, purchase_date_confidence, source_row)
                VALUES (?, ?, ?, ?, ?, ?, 'explicit', ?)
                """,
                (
                    game_id,
                    title,
                    price,
                    store_id,
                    store_raw or None,
                    purchased_on,
                    next_source_row,
                ),
            )
            next_source_row += 1

            add_game_platform(connection, game_id, "Steam")
            ensure_library_item(connection, game_id, "PC - Steam", title)
            ensure_game_in_backlog(connection, game_id)

        connection.execute("DELETE FROM cart_items")

    return RedirectResponse("/purchases", status_code=303)


async def update_cart_field(request: Request):
    item_id = request.path_params["item_id"]
    data = await read_form(request)
    field = (data.get("field") or "").strip()
    raw_value = data.get("value", "")
    value = clean_title(raw_value)
    return_to = data.get("return_to")

    if field not in {"platform", "price"}:
        raise HTTPException(status_code=400)

    with db(write=True) as connection:
        item = connection.execute("SELECT id FROM cart_items WHERE id = ?", (item_id,)).fetchone()
        if not item:
            raise HTTPException(status_code=404)

        if field == "price":
            try:
                price = parse_price(raw_value, required=False)
            except FormError as exc:
                if is_ajax(request):
                    return JSONResponse(
                        {"ok": False, "error": str(exc)}, status_code=400
                    )
                raise HTTPException(status_code=400)
            connection.execute(
                "UPDATE cart_items SET price = ? WHERE id = ?",
                (price, item_id),
            )
            if is_ajax(request):
                display = f"€{price:,.2f}" if price is not None else "—"
                return chip_json(
                    field,
                    "" if price is None else f"{price:.2f}",
                    display=display,
                )
            return RedirectResponse(
                safe_return_to(return_to, "/cart"), status_code=303
            )

        platform = None
        if value:
            platform = canonical_store(value) or value
            get_or_create_store(connection, platform)

        connection.execute(
            "UPDATE cart_items SET platform_label = ? WHERE id = ?",
            (platform, item_id),
        )
        if is_ajax(request):
            return chip_json(field, platform or "")

    return RedirectResponse(safe_return_to(return_to, "/cart"), status_code=303)
