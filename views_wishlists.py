from __future__ import annotations

import os
from urllib.parse import urlencode, urlsplit

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from config import PLATFORM_OPTIONS, templates
from database import (
    cleanup_game_if_orphan,
    db,
    find_game_by_key,
    get_wishlist_item,
    resolve_title,
    save_wishlist,
)
from forms import wishlist_add_titles_form_context, wishlist_form_context
from game_titles import identity_key
from integrations import (
    IntegrationError,
    fetch_game_grid_options,
    fetch_grid,
    fetch_grid_options,
    fetch_igdb_cover,
    fetch_sgdb_games,
    fetch_steam_capsule,
    fetch_steam_capsule_by_appid,
    fetch_steam_store_items,
    fetch_steam_wishlist,
)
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
            g.canonical_title,
            COALESCE(wc.url, gc.thumb, gc.url) AS cover_url
        FROM wishlist_items w
        LEFT JOIN games g ON g.id = w.game_id
        LEFT JOIN wishlist_covers wc ON wc.wishlist_id = w.id
        LEFT JOIN game_covers gc ON gc.game_id = w.game_id
        WHERE 1 = 1
        {search_sql}
        ORDER BY w.platform_label, w.raw_title
    """
    with db() as connection:
        rows = connection.execute(sql, params).fetchall()

    grouped: dict[str, list] = {}
    for row in rows:
        platform = row["platform_label"] or "Unassigned"
        grouped.setdefault(platform, []).append(row)
    wishlist_groups = [
        {"platform": platform, "rows": items}
        for platform, items in grouped.items()
    ]

    return templates.TemplateResponse(
        request,
        "wishlists.html",
        {
            "request": request,
            "active_tab": "wishlists",
            "rows": rows,
            "wishlist_groups": wishlist_groups,
            "q": q,
            "steam_enabled": bool((os.environ.get("STEAM_ID") or "").strip()),
            "steam_notice": (request.query_params.get("steam_notice") or "").strip(),
            "steam_error": (request.query_params.get("steam_error") or "").strip(),
        },
    )

def _render_add_wishlist_titles(
    request: Request,
    context: dict,
    *,
    error: str | None = None,
    status_code: int = 200,
):
    modal = request.query_params.get("modal") == "1"
    action = "/wishlists/add-titles" + ("?modal=1" if modal else "")
    return templates.TemplateResponse(
        request,
        "add_wishlist_titles_modal.html" if modal else "add_wishlist_titles.html",
        {
            "request": request,
            "action": action,
            "error": error,
            "modal": modal,
            **context,
        },
        status_code=status_code,
    )


def wishlist_add_titles(request: Request):
    with db() as connection:
        context = wishlist_add_titles_form_context(connection)
    return _render_add_wishlist_titles(request, context)


async def wishlist_add_titles_post(request: Request):
    data = await read_form(request)
    titles = [
        line.strip()
        for line in data.get("titles", "").splitlines()
        if line.strip()
    ]
    platform = (data.get("platform") or "").strip()
    valid_platforms = {value for value, _label in PLATFORM_OPTIONS}
    try:
        if not titles:
            raise FormError("Add at least one title.")
        if platform not in valid_platforms:
            raise FormError("Choose a valid platform.")
        with db(write=True) as connection:
            existing = {
                row["raw_title"]
                for row in connection.execute(
                    "SELECT raw_title FROM wishlist_items WHERE platform_label = ?",
                    (platform,),
                )
            }
            for title in titles:
                if title in existing:
                    continue
                save_wishlist(
                    connection,
                    data={"title": title, "platform": platform},
                )
                existing.add(title)
    except FormError as exc:
        with db() as connection:
            context = wishlist_add_titles_form_context(connection, values=data)
        return _render_add_wishlist_titles(
            request,
            context,
            error=str(exc),
            status_code=400,
        )

    return RedirectResponse("/wishlists", status_code=303)


def _apply_steam_wishlist(connection, items: list[dict], names: dict) -> dict[str, int]:
    counts = {"added": 0, "adopted": 0, "removed": 0, "skipped": 0}
    if not items:
        return counts

    existing = {
        int(row["steam_app_id"]): row
        for row in connection.execute(
            """
            SELECT id, game_id, raw_title, steam_app_id
            FROM wishlist_items
            WHERE steam_app_id IS NOT NULL
            """
        )
    }
    manual: dict[str, object] = {}
    for row in connection.execute(
        """
        SELECT id, raw_title
        FROM wishlist_items
        WHERE platform_label = 'Steam' AND steam_app_id IS NULL
        """
    ):
        key = identity_key(row["raw_title"])
        if key and key not in manual:
            manual[key] = row

    source_row = int(
        connection.execute(
            "SELECT COALESCE(MAX(source_row), 0) FROM wishlist_items"
        ).fetchone()[0]
    )
    fetched_appids: set[int] = set()

    for item in items:
        try:
            appid = int(item["appid"])
        except (KeyError, TypeError, ValueError):
            continue
        fetched_appids.add(appid)
        title = str((names.get(appid) or {}).get("name") or "").strip()
        if not title:
            counts["skipped"] += 1
            continue
        if appid in existing:
            continue

        key = identity_key(title)
        match = manual.pop(key, None) if key else None
        if match is not None:
            connection.execute(
                """
                UPDATE wishlist_items
                SET steam_app_id = ?, raw_title = ?
                WHERE id = ?
                """,
                (appid, title, match["id"]),
            )
            counts["adopted"] += 1
            continue

        game_id = None
        resolved_title = resolve_title(title, "wishlist")
        game_key = identity_key(resolved_title)
        game_row = find_game_by_key(connection, game_key) if game_key else None
        if game_row:
            game_id = int(game_row["id"])
        source_row += 1
        connection.execute(
            """
            INSERT INTO wishlist_items
                (game_id, raw_title, platform_label, source_row, steam_app_id)
            VALUES (?, ?, 'Steam', ?, ?)
            """,
            (game_id, title, source_row, appid),
        )
        counts["added"] += 1

    for appid, row in existing.items():
        if appid in fetched_appids:
            continue
        connection.execute("DELETE FROM wishlist_items WHERE id = ?", (row["id"],))
        if row["game_id"]:
            cleanup_game_if_orphan(connection, int(row["game_id"]))
        counts["removed"] += 1

    return counts


def _steam_redirect(**params: str) -> RedirectResponse:
    return RedirectResponse(
        "/wishlists?" + urlencode(params),
        status_code=303,
    )


def wishlists_sync_steam(_request: Request):
    steam_id = (os.environ.get("STEAM_ID") or "").strip()
    if not steam_id:
        return _steam_redirect(
            steam_error="Set STEAM_ID in .env and restart Spine to sync Steam."
        )

    try:
        wishlist = fetch_steam_wishlist(steam_id)
        items = wishlist.get("items") or []
        if not items:
            return _steam_redirect(
                steam_error=(
                    "No Steam wishlist items were found. Make sure your Steam "
                    "wishlist is public and not empty."
                )
            )
        catalog = fetch_steam_store_items([int(item["appid"]) for item in items])
        names = catalog.get("items") or {}
        with db(write=True) as connection:
            counts = _apply_steam_wishlist(connection, items, names)
    except IntegrationError as exc:
        return _steam_redirect(steam_error=str(exc))

    message = (
        f"Steam wishlist synced: {counts['added']} new, "
        f"{counts['adopted']} matched, {counts['removed']} removed"
    )
    if counts["skipped"]:
        message += f", {counts['skipped']} skipped"
    return _steam_redirect(steam_notice=message)


def _valid_cover_url(value: str) -> bool:
    parts = urlsplit(value)
    return (
        parts.scheme == "https"
        and parts.netloc in {"cdn2.steamgriddb.com", "cdn.steamgriddb.com"}
    )


def _store_wishlist_cover(
    connection,
    wishlist_id: str,
    url: str,
    width: int | None,
    height: int | None,
) -> None:
    connection.execute(
        """
        INSERT INTO wishlist_covers (wishlist_id, url, width, height)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(wishlist_id) DO UPDATE SET
            url = excluded.url,
            width = excluded.width,
            height = excluded.height,
            fetched_at = datetime('now')
        """,
        (wishlist_id, url, width, height),
    )


def _wishlist_title(connection, wishlist_id: str):
    return connection.execute(
        """
        SELECT w.id, w.raw_title, g.canonical_title
        FROM wishlist_items w
        LEFT JOIN games g ON g.id = w.game_id
        WHERE w.id = ?
        """,
        (wishlist_id,),
    ).fetchone()


def wishlist_grids(request: Request):
    wishlist_id = request.path_params["wishlist_id"]
    with db() as connection:
        item = _wishlist_title(connection, wishlist_id)
    if not item:
        raise HTTPException(status_code=404)
    sgdb_game_id = request.query_params.get("sgdb_game_id", "").strip()
    if sgdb_game_id:
        try:
            selected_id = int(sgdb_game_id)
        except ValueError as exc:
            raise HTTPException(status_code=400) from exc
        return JSONResponse(fetch_game_grid_options(selected_id))
    query = request.query_params.get("q", "").strip()
    return JSONResponse(fetch_grid_options(query or item["raw_title"]))


def wishlist_sgdb_games(request: Request):
    wishlist_id = request.path_params["wishlist_id"]
    with db() as connection:
        item = _wishlist_title(connection, wishlist_id)
    if not item:
        raise HTTPException(status_code=404)
    query = request.query_params.get("q", "").strip()
    return JSONResponse(fetch_sgdb_games(query or item["raw_title"]))


async def wishlist_cover_save(request: Request):
    wishlist_id = request.path_params["wishlist_id"]
    form = await request.form()
    url = str(form.get("url") or "").strip()
    thumb = str(form.get("thumb") or "").strip() or url
    if not _valid_cover_url(url) or not _valid_cover_url(thumb):
        raise HTTPException(status_code=400)

    def parse_int(name: str) -> int | None:
        raw = str(form.get(name) or "").strip()
        if not raw:
            return None
        try:
            return int(raw)
        except ValueError:
            return None

    cover_url = thumb
    with db(write=True) as connection:
        item = _wishlist_title(connection, wishlist_id)
        if not item:
            raise HTTPException(status_code=404)
        _store_wishlist_cover(
            connection,
            wishlist_id,
            cover_url,
            parse_int("width"),
            parse_int("height"),
        )
    return JSONResponse({"status": "ok", "url": cover_url})


def wishlist_igdb_cover(request: Request):
    wishlist_id = request.path_params["wishlist_id"]
    with db() as connection:
        item = _wishlist_title(connection, wishlist_id)
    if not item:
        raise HTTPException(status_code=404)
    cover = fetch_igdb_cover(item["raw_title"])
    if cover.get("status") != "ok" and item["canonical_title"]:
        cover = fetch_igdb_cover(item["canonical_title"])
    return JSONResponse(cover)


async def wishlist_igdb_cover_save(request: Request):
    wishlist_id = request.path_params["wishlist_id"]
    with db() as connection:
        item = _wishlist_title(connection, wishlist_id)
    if not item:
        raise HTTPException(status_code=404)
    cover = fetch_igdb_cover(item["raw_title"])
    if cover.get("status") != "ok" and item["canonical_title"]:
        cover = fetch_igdb_cover(item["canonical_title"])
    if cover.get("status") == "ok":
        cover_url = cover.get("thumb") or cover["url"]
        with db(write=True) as connection:
            _store_wishlist_cover(
                connection,
                wishlist_id,
                cover_url,
                cover.get("width"),
                cover.get("height"),
            )
        return JSONResponse({"status": "ok", "url": cover_url})
    return JSONResponse(cover)


def wishlist_cover(request: Request):
    wishlist_id = request.path_params["wishlist_id"]
    with db() as connection:
        item = connection.execute(
            """
            SELECT
                w.id,
                w.game_id,
                w.raw_title,
                w.steam_app_id,
                g.canonical_title,
                wc.url AS wishlist_cover_url,
                gc.url AS game_cover_url,
                gc.thumb AS game_cover_thumb
            FROM wishlist_items w
            LEFT JOIN games g ON g.id = w.game_id
            LEFT JOIN wishlist_covers wc ON wc.wishlist_id = w.id
            LEFT JOIN game_covers gc ON gc.game_id = w.game_id
            WHERE w.id = ?
            """,
            (wishlist_id,),
        ).fetchone()
    if not item:
        raise HTTPException(status_code=404)
    if item["wishlist_cover_url"]:
        return JSONResponse({"status": "ok", "url": item["wishlist_cover_url"]})
    if item["game_cover_url"]:
        return JSONResponse(
            {"status": "ok", "url": item["game_cover_thumb"] or item["game_cover_url"]}
        )

    grid = fetch_grid(item["raw_title"])
    if grid.get("status") != "ok" and item["canonical_title"]:
        grid = fetch_grid(item["canonical_title"])
    if grid.get("status") == "ok":
        cover_url = grid.get("thumb") or grid["url"]
        with db(write=True) as connection:
            connection.execute(
                """
                INSERT INTO wishlist_covers (wishlist_id, url, width, height)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(wishlist_id) DO UPDATE SET
                    url = excluded.url,
                    width = excluded.width,
                    height = excluded.height,
                    fetched_at = datetime('now')
                """,
                (
                    wishlist_id,
                    cover_url,
                    grid.get("width"),
                    grid.get("height"),
                ),
            )
        return JSONResponse({"status": "ok", "url": cover_url})

    steam_cover = {"status": "not-found", "message": ""}
    if item["steam_app_id"]:
        steam_cover = fetch_steam_capsule_by_appid(item["steam_app_id"])
    if steam_cover.get("status") != "ok":
        steam_cover = fetch_steam_capsule(item["raw_title"])
    if steam_cover.get("status") != "ok" and item["canonical_title"]:
        steam_cover = fetch_steam_capsule(item["canonical_title"])
    if steam_cover.get("status") == "ok":
        cover_url = steam_cover.get("thumb") or steam_cover["url"]
        with db(write=True) as connection:
            connection.execute(
                """
                INSERT INTO wishlist_covers (wishlist_id, url, width, height)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(wishlist_id) DO UPDATE SET
                    url = excluded.url,
                    width = excluded.width,
                    height = excluded.height,
                    fetched_at = datetime('now')
                """,
                (
                    wishlist_id,
                    cover_url,
                    steam_cover.get("width"),
                    steam_cover.get("height"),
                ),
            )
        return JSONResponse({"status": "ok", "url": cover_url})

    igdb_cover = fetch_igdb_cover(item["raw_title"])
    if igdb_cover.get("status") != "ok" and item["canonical_title"]:
        igdb_cover = fetch_igdb_cover(item["canonical_title"])
    if igdb_cover.get("status") == "ok":
        cover_url = igdb_cover.get("thumb") or igdb_cover["url"]
        with db(write=True) as connection:
            connection.execute(
                """
                INSERT INTO wishlist_covers (wishlist_id, url, width, height)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(wishlist_id) DO UPDATE SET
                    url = excluded.url,
                    width = excluded.width,
                    height = excluded.height,
                    fetched_at = datetime('now')
                """,
                (
                    wishlist_id,
                    cover_url,
                    igdb_cover.get("width"),
                    igdb_cover.get("height"),
                ),
            )
        return JSONResponse({"status": "ok", "url": cover_url})

    return JSONResponse(
        {
            "status": igdb_cover.get("status") or steam_cover.get("status") or grid.get("status") or "error",
            "message": igdb_cover.get("message") or steam_cover.get("message") or grid.get("message") or "",
        }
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
