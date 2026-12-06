from __future__ import annotations

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import RedirectResponse

from config import templates
from database import cleanup_game_if_orphan, db, get_wishlist_item, save_wishlist
from forms import wishlist_form_context
from validation import FormError
from web import read_form, render_form, safe_return_to


def wishlists(request: Request):
    q = request.query_params.get("q", "").strip()

    params: list[str] = []
    search_sql = ""
    if q:
        like = f"%{q}%"
        search_sql = " AND (w.raw_title LIKE ? OR COALESCE(g.canonical_title, '') LIKE ?)"
        params = [like, like]

    sql = f"""
        SELECT
            w.id,
            w.game_id,
            w.raw_title,
            w.platform_label,
            g.canonical_title
        FROM wishlist_items w
        LEFT JOIN games g ON g.id = w.game_id
        WHERE 1 = 1
        {search_sql}
        ORDER BY w.platform_label, w.raw_title
    """
    with db() as connection:
        rows = connection.execute(sql, params).fetchall()

    steam = [row for row in rows if row["platform_label"] == "Steam"]
    switch = [row for row in rows if row["platform_label"] == "Switch 2"]

    return templates.TemplateResponse(
        request,
        "wishlists.html",
        {
            "request": request,
            "active_tab": "wishlists",
            "rows": rows,
            "steam": steam,
            "switch": switch,
            "q": q,
        },
    )

def wishlists_new(request: Request):
    with db() as connection:
        context = wishlist_form_context(connection)
    return render_form(
        request,
        action="/wishlists/new",
        submit_label="Add item",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


async def wishlists_create(request: Request):
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            save_wishlist(connection, data=data)
        return RedirectResponse("/wishlists", status_code=303)
    except FormError as exc:
        with db() as connection:
            context = wishlist_form_context(connection, values=data)
        return render_form(
            request,
            action="/wishlists/new",
            submit_label="Add item",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )


def wishlists_edit(request: Request):
    item_id = request.path_params["item_id"]
    with db() as connection:
        item = get_wishlist_item(connection, item_id)
        if not item:
            raise HTTPException(status_code=404)
        context = wishlist_form_context(connection, item=item)
    return render_form(
        request,
        action=f"/wishlists/{item_id}/edit",
        submit_label="Save changes",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


async def wishlists_update(request: Request):
    item_id = request.path_params["item_id"]
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            save_wishlist(connection, data=data, item_id=item_id)
        return RedirectResponse("/wishlists", status_code=303)
    except FormError as exc:
        with db() as connection:
            item = get_wishlist_item(connection, item_id)
            if not item:
                raise HTTPException(status_code=404)
            context = wishlist_form_context(connection, item=item, values=data)
        return render_form(
            request,
            action=f"/wishlists/{item_id}/edit",
            submit_label="Save changes",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )


async def wishlists_delete(request: Request):
    item_id = request.path_params["item_id"]
    data = await read_form(request)
    with db(write=True) as connection:
        item = connection.execute("SELECT game_id FROM wishlist_items WHERE id = ?", (item_id,)).fetchone()
        if not item:
            raise HTTPException(status_code=404)
        connection.execute("DELETE FROM wishlist_items WHERE id = ?", (item_id,))
        if item["game_id"]:
            cleanup_game_if_orphan(connection, int(item["game_id"]))
    return RedirectResponse(safe_return_to(data.get("return_to"), "/wishlists"), status_code=303)


async def wishlists_move_to_cart(request: Request):
    item_id = request.path_params["item_id"]
    data = await read_form(request)
    with db(write=True) as connection:
        item = connection.execute(
            "SELECT id, game_id, raw_title FROM wishlist_items WHERE id = ?",
            (item_id,),
        ).fetchone()
        if not item:
            raise HTTPException(status_code=404)
        connection.execute(
            "INSERT INTO cart_items (title) VALUES (?)",
            (item["raw_title"],),
        )
        connection.execute("DELETE FROM wishlist_items WHERE id = ?", (item_id,))
        if item["game_id"]:
            cleanup_game_if_orphan(connection, int(item["game_id"]))
    return RedirectResponse(safe_return_to(data.get("return_to"), "/wishlists"), status_code=303)
