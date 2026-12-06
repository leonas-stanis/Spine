from __future__ import annotations

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from config import LIBRARY_SORTS, PLATFORMS_SUBQUERY, templates
from database import (
    add_game_platform,
    db,
    delete_game_record,
    ensure_game_in_backlog,
    ensure_library_item,
    get_library_item,
    get_or_create_game,
    save_library,
    set_game_platforms,
)
from forms import (
    add_rom_form_context,
    add_switch2_form_context,
    library_form_context,
)
from game_titles import clean_title
from validation import FormError, required_text
from web import (
    build_order_by,
    build_sort_links,
    chip_json,
    game_search,
    is_ajax,
    parse_sort,
    read_form,
    render_form,
    safe_return_to,
)


def libraries(request: Request):
    q = request.query_params.get("q", "").strip()
    collection = request.query_params.get("collection", "").strip()
    error = request.query_params.get("error", "").strip()
    sort, direction = parse_sort(request, LIBRARY_SORTS, "collection", "asc")
    order_by = build_order_by(LIBRARY_SORTS[sort], direction, "g.sort_title ASC")

    with db() as connection:
        collections = connection.execute(
            "SELECT name FROM library_collections ORDER BY id"
        ).fetchall()

    valid_collections = {row["name"] for row in collections}
    if collection not in valid_collections:
        collection = ""

    sort_links = build_sort_links(
        "/libraries",
        {"q": q, "collection": collection},
        LIBRARY_SORTS,
        sort,
        direction,
    )

    collection_sql = ""
    params: list[str] = []
    if collection:
        collection_sql = " AND lc.name = ?"
        params.append(collection)

    search_sql, search_params = game_search(q)
    params.extend(search_params)

    sql = f"""
        SELECT
            li.id,
            g.id AS game_id,
            g.canonical_title,
            lc.name AS collection,
            {PLATFORMS_SUBQUERY} AS platforms
        FROM library_items li
        JOIN games g ON g.id = li.game_id
        JOIN library_collections lc ON lc.id = li.collection_id
        WHERE 1 = 1
        {collection_sql}
        {search_sql}
        {order_by}
    """
    with db() as connection:
        rows = connection.execute(sql, params).fetchall()
        platforms = [row["name"] for row in connection.execute("SELECT name FROM platforms ORDER BY name")]

    error_message = "That game is already in this collection." if error == "duplicate-collection" else None

    return templates.TemplateResponse(
        request,
        "libraries.html",
        {
            "request": request,
            "active_tab": "libraries",
            "rows": rows,
            "q": q,
            "collection": collection,
            "collections": collections,
            "error_message": error_message,
            "chip_options": {
                "collections": [row["name"] for row in collections],
                "platforms": platforms,
            },
            "sort": sort,
            "dir": direction,
            "sort_links": sort_links,
        },
    )

def libraries_add_rom(request: Request):
    with db() as connection:
        context = add_rom_form_context(connection)
    return render_form(
        request,
        action="/libraries/add-rom",
        submit_label="Add ROM",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


async def libraries_add_rom_post(request: Request):
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            title = required_text(data, "title", "Title")
            system = clean_title(data.get("system", ""))
            if not system:
                raise FormError("Choose a system.")
            game_id = get_or_create_game(connection, title, source="library:Emulation")
            add_game_platform(connection, game_id, system)
            ensure_library_item(connection, game_id, "Emulation", title)
            ensure_game_in_backlog(connection, game_id)
    except FormError as exc:
        with db() as connection:
            context = add_rom_form_context(connection, values=data)
        return render_form(
            request,
            action="/libraries/add-rom",
            submit_label="Add ROM",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )

    return RedirectResponse("/libraries", status_code=303)


def libraries_add_switch2(request: Request):
    with db() as connection:
        context = add_switch2_form_context(connection)
    return render_form(
        request,
        action="/libraries/add-switch2",
        submit_label="Add Switch 2 Game",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


async def libraries_add_switch2_post(request: Request):
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            title = required_text(data, "title", "Title")
            system = clean_title(data.get("system", "")) or "Nintendo Switch 2"
            game_id = get_or_create_game(connection, title, source="library:Switch 2")
            add_game_platform(connection, game_id, system)
            ensure_library_item(connection, game_id, "Switch 2", title)
            ensure_game_in_backlog(connection, game_id)
    except FormError as exc:
        with db() as connection:
            context = add_switch2_form_context(connection, values=data)
        return render_form(
            request,
            action="/libraries/add-switch2",
            submit_label="Add Switch 2 Game",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )

    return RedirectResponse("/libraries", status_code=303)


def libraries_new(request: Request):
    with db() as connection:
        context = library_form_context(connection)
    return render_form(
        request,
        action="/libraries/new",
        submit_label="Add entry",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


async def libraries_create(request: Request):
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            save_library(connection, data=data)
        return RedirectResponse("/libraries", status_code=303)
    except FormError as exc:
        with db() as connection:
            context = library_form_context(connection, values=data)
        return render_form(
            request,
            action="/libraries/new",
            submit_label="Add entry",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )


def libraries_edit(request: Request):
    item_id = request.path_params["item_id"]
    with db() as connection:
        item = get_library_item(connection, item_id)
        if not item:
            raise HTTPException(status_code=404)
        context = library_form_context(connection, item=item)
    return render_form(
        request,
        action=f"/libraries/{item_id}/edit",
        submit_label="Save changes",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


async def libraries_update(request: Request):
    item_id = request.path_params["item_id"]
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            save_library(connection, data=data, item_id=item_id)
        return RedirectResponse("/libraries", status_code=303)
    except FormError as exc:
        with db() as connection:
            item = get_library_item(connection, item_id)
            if not item:
                raise HTTPException(status_code=404)
            context = library_form_context(connection, item=item, values=data)
        return render_form(
            request,
            action=f"/libraries/{item_id}/edit",
            submit_label="Save changes",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )


async def libraries_delete(request: Request):
    item_id = request.path_params["item_id"]
    data = await read_form(request)
    with db(write=True) as connection:
        item = connection.execute("SELECT game_id FROM library_items WHERE id = ?", (item_id,)).fetchone()
        if not item:
            raise HTTPException(status_code=404)
        delete_game_record(connection, int(item["game_id"]))
    return RedirectResponse(safe_return_to(data.get("return_to"), "/libraries"), status_code=303)


async def update_library_field(request: Request):
    item_id = request.path_params["item_id"]
    data = await read_form(request)
    field = (data.get("field") or "").strip()
    value = clean_title(data.get("value", ""))
    return_to = safe_return_to(data.get("return_to"), "/libraries")

    with db(write=True) as connection:
        item = get_library_item(connection, item_id)
        if not item:
            raise HTTPException(status_code=404)

        if field == "collection":
            if not value:
                raise HTTPException(status_code=400)
            collection = connection.execute(
                "SELECT id FROM library_collections WHERE lower(name) = lower(?) ORDER BY id LIMIT 1",
                (value,),
            ).fetchone()
            if collection:
                collection_id = int(collection["id"])
            else:
                cursor = connection.execute("INSERT INTO library_collections (name) VALUES (?)", (value,))
                collection_id = int(cursor.lastrowid)

            duplicate = connection.execute(
                "SELECT id FROM library_items WHERE game_id = ? AND collection_id = ? AND id <> ?",
                (item["game_id"], collection_id, item_id),
            ).fetchone()
            if duplicate:
                if is_ajax(request):
                    return JSONResponse(
                        {"ok": False, "error": "duplicate-collection"},
                        status_code=409,
                    )
                separator = "&" if "?" in return_to else "?"
                return RedirectResponse(
                    f"{return_to}{separator}error=duplicate-collection",
                    status_code=303,
                )

            connection.execute(
                "UPDATE library_items SET collection_id = ? WHERE id = ?",
                (collection_id, item_id),
            )
            collection_name = connection.execute(
                "SELECT name FROM library_collections WHERE id = ?", (collection_id,)
            ).fetchone()["name"]
            if is_ajax(request):
                return chip_json(field, collection_name)
            return RedirectResponse(return_to, status_code=303)

        if field == "systems":
            set_game_platforms(connection, int(item["game_id"]), value)
            connection.execute(
                "UPDATE games SET updated_at = datetime('now') WHERE id = ?",
                (item["game_id"],),
            )
            platform_names = connection.execute(
                """
                SELECT group_concat(p.name, ', ')
                FROM game_platforms gp
                JOIN platforms p ON p.id = gp.platform_id
                WHERE gp.game_id = ?
                """,
                (item["game_id"],),
            ).fetchone()[0] or ""
            if is_ajax(request):
                return chip_json(field, platform_names)
            return RedirectResponse(return_to, status_code=303)

        raise HTTPException(status_code=400)
