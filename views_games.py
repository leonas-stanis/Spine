from __future__ import annotations

from urllib.parse import urlsplit

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from config import STATUS_LABELS, templates
from database import db, get_game, get_or_create_play_device, set_game_platforms
from game_titles import format_minutes, clean_title, identity_key, make_sort_title
from integrations import (
    fetch_description,
    fetch_game_grid_options,
    fetch_grid,
    fetch_grid_options,
    fetch_hltb_times,
    fetch_igdb_cover,
    fetch_sgdb_games,
    fetch_steam_capsule,
    get_game_media,
)
from validation import (
    FormError,
    format_rating,
    parse_optional_duration,
    parse_optional_rating,
)
from web import is_ajax, read_form, safe_return_to


def _game_detail_context(
    request: Request,
    game_id: str,
    *,
    form_values: dict[str, str] | None = None,
) -> dict:
    with db() as connection:
        game = get_game(connection, game_id)
        if not game:
            raise HTTPException(status_code=404)
        saved_cover = connection.execute(
            """
            SELECT
                url, thumb, width, height, sgdb_game_id, source, steam_app_id,
                igdb_game_id, igdb_slug
            FROM game_covers
            WHERE game_id = ?
            """,
            (game_id,),
        ).fetchone()
        library_items = connection.execute(
            """
            SELECT li.id, lc.name AS collection
            FROM library_items li
            JOIN library_collections lc ON lc.id = li.collection_id
            WHERE li.game_id = ?
            ORDER BY lc.id
            """,
            (game_id,),
        ).fetchall()
        collections = [row["collection"] for row in library_items]
        library_item = library_items[0] if library_items else None
        all_collections = [
            row["name"]
            for row in connection.execute(
                "SELECT name FROM library_collections ORDER BY id"
            )
        ]
        collection_options = []
        if library_item is not None:
            occupied = set(collections)
            collection_options = [
                name
                for name in all_collections
                if name == library_item["collection"] or name not in occupied
            ]
        platforms = [
            row["name"]
            for row in connection.execute("SELECT name FROM platforms ORDER BY name")
        ]
        play_devices = [
            row["name"]
            for row in connection.execute("SELECT name FROM play_devices ORDER BY name")
        ]
        current_play_device = game["play_device"] or ""
        if current_play_device and current_play_device not in play_devices:
            play_devices.append(current_play_device)
        current_system = game["systems"] or ""
        if current_system and current_system not in platforms:
            platforms.append(current_system)

    if saved_cover:
        media = {
            "grid": {
                "status": "ok",
                "url": saved_cover["url"],
                "thumb": saved_cover["thumb"],
                "width": int(saved_cover["width"] or 0),
                "height": int(saved_cover["height"] or 0),
                "game_id": saved_cover["sgdb_game_id"],
                "steam_app_id": saved_cover["steam_app_id"],
                "igdb_game_id": saved_cover["igdb_game_id"],
                "igdb_slug": saved_cover["igdb_slug"],
                "source": saved_cover["source"] or "steamgriddb",
                "author": "",
            },
            "description": fetch_description(game["canonical_title"]),
        }
    else:
        media = get_game_media(game["canonical_title"])
        if media["grid"].get("status") != "ok":
            steam_cover = fetch_steam_capsule(game["canonical_title"])
            if steam_cover.get("status") == "ok":
                media["grid"] = steam_cover
            else:
                igdb_cover = fetch_igdb_cover(game["canonical_title"])
                if igdb_cover.get("status") == "ok":
                    media["grid"] = igdb_cover
    list_name = game["list_name"]
    if list_name in {"backlog", "completed"}:
        back_url = f"/{list_name}"
        list_label = "Backlog" if list_name == "backlog" else "Completed"
        active_tab = list_name
    else:
        back_url = "/libraries"
        list_label = "Library"
        active_tab = "libraries"

    referer = request.headers.get("referer", "")
    return_to = f"/games/{game_id}"
    if referer:
        parts = urlsplit(referer)
        candidate = parts.path + (f"?{parts.query}" if parts.query else "")
        return_to = safe_return_to(candidate, return_to)

    time_to_beat_value = ""
    if form_values is not None and "time_to_beat" in form_values:
        time_to_beat_value = form_values.get("time_to_beat", "")
    elif game["time_to_beat_minutes"] is not None:
        time_to_beat_value = format_minutes(game["time_to_beat_minutes"])

    rating_value = ""
    if form_values is not None and "rating" in form_values:
        rating_value = form_values.get("rating", "")
    elif game["rating"] is not None:
        rating_value = format_rating(game["rating"])
    rating_options = [("", "No rating")] + [
        (f"{n / 2:g}", f"{n / 2:g} / 5") for n in range(1, 11)
    ]

    return {
        "request": request,
        "active_tab": active_tab,
        "game": game,
        "time_to_beat_value": time_to_beat_value,
        "rating_value": rating_value,
        "rating_options": rating_options,
        "collections": collections,
        "library_item": library_item,
        "collection_options": collection_options,
        "back_url": back_url,
        "list_label": list_label,
        "media": media,
        "platforms": platforms,
        "system_options": [("", "—")]
        + [(name, name) for name in platforms],
        "play_devices": play_devices,
        "play_on_options": [("", "—")]
        + [(name, name) for name in play_devices],
        "return_to": return_to,
        "form_values": form_values or {},
        "status_options": [("", "No status")]
        + [(value, label) for value, label in STATUS_LABELS.items()],
        "is_modal": request.query_params.get("modal") == "1",
    }


def game_detail(request: Request):
    context = _game_detail_context(request, request.path_params["game_id"])
    return templates.TemplateResponse(
        request,
        "game_detail_modal.html"
        if request.query_params.get("modal") == "1"
        else "game_detail.html",
        context,
    )


async def game_note_update(request: Request):
    game_id = request.path_params["game_id"]
    data = await read_form(request)
    note = (data.get("note") or "").strip() or None
    with db(write=True) as connection:
        game = get_game(connection, game_id)
        if not game:
            raise HTTPException(status_code=404)
        connection.execute(
            "UPDATE games SET note = ?, updated_at = datetime('now') WHERE id = ?",
            (note, game_id),
        )
    if is_ajax(request):
        context = _game_detail_context(request, game_id)
        return templates.TemplateResponse(request, "game_detail_modal.html", context)
    return RedirectResponse(
        safe_return_to(data.get("return_to"), f"/games/{game_id}"),
        status_code=303,
    )


async def game_hltb(request: Request):
    game_id = request.path_params["game_id"]
    with db() as connection:
        game = get_game(connection, game_id)
        if not game:
            raise HTTPException(status_code=404)
    return JSONResponse(await fetch_hltb_times(game["canonical_title"]))


def _valid_cover_url(value: str) -> bool:
    parts = urlsplit(value)
    return (
        parts.scheme == "https"
        and parts.netloc in {"cdn2.steamgriddb.com", "cdn.steamgriddb.com"}
    )


def _store_igdb_cover(connection, game_id: str, cover: dict) -> None:
    connection.execute(
        """
        INSERT INTO game_covers
            (game_id, url, thumb, width, height, sgdb_game_id,
             source, steam_app_id, igdb_game_id, igdb_slug)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(game_id) DO UPDATE SET
            url = excluded.url,
            thumb = excluded.thumb,
            width = excluded.width,
            height = excluded.height,
            sgdb_game_id = excluded.sgdb_game_id,
            source = excluded.source,
            steam_app_id = excluded.steam_app_id,
            igdb_game_id = excluded.igdb_game_id,
            igdb_slug = excluded.igdb_slug,
            fetched_at = datetime('now')
        """,
        (
            game_id,
            cover["url"],
            cover["thumb"],
            cover.get("width"),
            cover.get("height"),
            None,
            "igdb",
            None,
            cover.get("igdb_game_id"),
            cover.get("igdb_slug"),
        ),
    )


def game_cover(request: Request):
    game_id = request.path_params["game_id"]
    with db() as connection:
        game = get_game(connection, game_id)
        if not game:
            raise HTTPException(status_code=404)
        cover = connection.execute(
            "SELECT url, thumb FROM game_covers WHERE game_id = ?",
            (game_id,),
        ).fetchone()
    if cover and (cover["thumb"] or cover["url"]):
        return JSONResponse(
            {"status": "ok", "url": cover["thumb"] or cover["url"]}
        )

    grid = fetch_grid(game["canonical_title"])
    if grid.get("status") == "ok":
        cover_url = grid["url"]
        cover_thumb = grid.get("thumb") or cover_url
        with db(write=True) as connection:
            connection.execute(
                """
                INSERT INTO game_covers
                    (game_id, url, thumb, width, height, sgdb_game_id,
                     source, steam_app_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(game_id) DO UPDATE SET
                    url = excluded.url,
                    thumb = excluded.thumb,
                    width = excluded.width,
                    height = excluded.height,
                    sgdb_game_id = excluded.sgdb_game_id,
                    source = excluded.source,
                    steam_app_id = excluded.steam_app_id,
                    fetched_at = datetime('now')
                """,
                (
                    game_id,
                    cover_url,
                    cover_thumb,
                    grid.get("width"),
                    grid.get("height"),
                    grid.get("game_id"),
                    "steamgriddb",
                    None,
                ),
            )
        return JSONResponse({"status": "ok", "url": cover_thumb})

    steam_cover = fetch_steam_capsule(game["canonical_title"])
    if steam_cover.get("status") == "ok":
        with db(write=True) as connection:
            connection.execute(
                """
                INSERT INTO game_covers
                    (game_id, url, thumb, width, height, sgdb_game_id,
                     source, steam_app_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(game_id) DO UPDATE SET
                    url = excluded.url,
                    thumb = excluded.thumb,
                    width = excluded.width,
                    height = excluded.height,
                    sgdb_game_id = excluded.sgdb_game_id,
                    source = excluded.source,
                    steam_app_id = excluded.steam_app_id,
                    fetched_at = datetime('now')
                """,
                (
                    game_id,
                    steam_cover["url"],
                    steam_cover["thumb"],
                    steam_cover.get("width"),
                    steam_cover.get("height"),
                    None,
                    "steam",
                    steam_cover.get("steam_app_id"),
                ),
            )
        return JSONResponse({"status": "ok", "url": steam_cover["thumb"]})

    igdb_cover = fetch_igdb_cover(game["canonical_title"])
    if igdb_cover.get("status") == "ok":
        with db(write=True) as connection:
            _store_igdb_cover(connection, game_id, igdb_cover)
        return JSONResponse({"status": "ok", "url": igdb_cover["thumb"]})

    return JSONResponse(
        {
            "status": igdb_cover.get("status")
            or steam_cover.get("status")
            or "not-found",
            "message": igdb_cover.get("message")
            or steam_cover.get("message")
            or grid.get("message")
            or "",
        }
    )


def game_igdb_cover(request: Request):
    game_id = request.path_params["game_id"]
    with db() as connection:
        game = get_game(connection, game_id)
    if not game:
        raise HTTPException(status_code=404)
    return JSONResponse(fetch_igdb_cover(game["canonical_title"]))


async def game_igdb_cover_save(request: Request):
    game_id = request.path_params["game_id"]
    with db() as connection:
        game = get_game(connection, game_id)
    if not game:
        raise HTTPException(status_code=404)
    cover = fetch_igdb_cover(game["canonical_title"])
    if cover.get("status") == "ok":
        with db(write=True) as connection:
            _store_igdb_cover(connection, game_id, cover)
        return JSONResponse({"status": "ok", "url": cover["thumb"]})
    return JSONResponse(cover)


def game_grids(request: Request):
    game_id = request.path_params["game_id"]
    with db() as connection:
        game = get_game(connection, game_id)
    if not game:
        raise HTTPException(status_code=404)
    sgdb_game_id = request.query_params.get("sgdb_game_id", "").strip()
    if sgdb_game_id:
        try:
            selected_id = int(sgdb_game_id)
        except ValueError as exc:
            raise HTTPException(status_code=400) from exc
        return JSONResponse(fetch_game_grid_options(selected_id))
    query = request.query_params.get("q", "").strip()
    return JSONResponse(fetch_grid_options(query or game["canonical_title"]))


def game_sgdb_games(request: Request):
    game_id = request.path_params["game_id"]
    with db() as connection:
        game = get_game(connection, game_id)
    if not game:
        raise HTTPException(status_code=404)
    query = request.query_params.get("q", "").strip()
    return JSONResponse(fetch_sgdb_games(query or game["canonical_title"]))


async def game_cover_save(request: Request):
    game_id = request.path_params["game_id"]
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

    with db(write=True) as connection:
        game = get_game(connection, game_id)
        if not game:
            raise HTTPException(status_code=404)
        connection.execute(
            """
            INSERT INTO game_covers
                (game_id, url, thumb, width, height, sgdb_game_id,
                 source, steam_app_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(game_id) DO UPDATE SET
                url = excluded.url,
                thumb = excluded.thumb,
                width = excluded.width,
                height = excluded.height,
                sgdb_game_id = excluded.sgdb_game_id,
                source = excluded.source,
                steam_app_id = excluded.steam_app_id,
                fetched_at = datetime('now')
            """,
            (
                game_id,
                url,
                thumb,
                parse_int("width"),
                parse_int("height"),
                parse_int("sgdb_game_id"),
                "steamgriddb",
                None,
            ),
        )
    return JSONResponse({"status": "ok", "url": url, "thumb": thumb})


async def game_details_update(request: Request):
    game_id = request.path_params["game_id"]
    form = await request.form()
    data = {key: str(value).strip() for key, value in form.items()}
    systems = (data.get("systems") or "").strip()
    status = (data.get("status") or "").strip()
    list_name = None
    if status:
        list_name = "completed" if status in {"completed", "dropped"} else "backlog"
    title = clean_title(data.get("title", ""))
    key = identity_key(title)

    try:
        if status and status not in STATUS_LABELS:
            raise FormError("Choose a valid status.")
        if not title:
            raise FormError("Enter a title.")
        if not key:
            raise FormError("That title cannot be used.")
        time_to_beat = parse_optional_duration(data.get("time_to_beat", ""))
        has_rating = "rating" in data
        rating = None
        if has_rating:
            rating = parse_optional_rating(data.get("rating") or "")

        with db(write=True) as connection:
            game = get_game(connection, game_id)
            if not game:
                raise HTTPException(status_code=404)
            if not has_rating:
                rating = game["rating"]
            duplicate = connection.execute(
                "SELECT id FROM games WHERE identity_key = ? AND id <> ?",
                (key, game_id),
            ).fetchone()
            if duplicate:
                raise FormError("A game with that title already exists.")
            play_device_id = get_or_create_play_device(
                connection, data.get("play_on", "")
            )
            connection.execute(
                """
                UPDATE games
                SET identity_key = ?, canonical_title = ?, sort_title = ?,
                    status = ?, status_source = ?, list_name = ?, play_device_id = ?,
                    time_to_beat_minutes = ?, note = ?, rating = ?,
                    updated_at = datetime('now')
                WHERE id = ?
                """,
                (
                    key,
                    title,
                    make_sort_title(title),
                    status or None,
                    list_name,
                    list_name,
                    play_device_id,
                    time_to_beat,
                    (data.get("note") or "").strip() or None,
                    rating,
                    game_id,
                ),
            )
            connection.execute(
                "UPDATE title_aliases SET identity_key = ? WHERE game_id = ?",
                (key, game_id),
            )
            set_game_platforms(connection, game_id, systems)

            library_item_id = (data.get("library_item_id") or "").strip()
            if library_item_id:
                try:
                    item_id = int(library_item_id)
                except ValueError as exc:
                    raise FormError("Could not update the collection.") from exc
                collection = (data.get("collection") or "").strip()
                collection_row = connection.execute(
                    "SELECT id FROM library_collections WHERE name = ?",
                    (collection,),
                ).fetchone()
                if not collection_row:
                    raise FormError("Choose a valid collection.")
                duplicate = connection.execute(
                    """
                    SELECT id FROM library_items
                    WHERE game_id = ? AND collection_id = ? AND id <> ?
                    """,
                    (game_id, collection_row["id"], item_id),
                ).fetchone()
                if duplicate:
                    raise FormError("That game is already in that collection.")
                connection.execute(
                    """
                    UPDATE library_items
                    SET collection_id = ?
                    WHERE id = ? AND game_id = ?
                    """,
                    (collection_row["id"], item_id, game_id),
                )
    except FormError as exc:
        context = _game_detail_context(
            request,
            game_id,
            form_values=data,
        )
        context["error"] = str(exc)
        return templates.TemplateResponse(
            request,
            "game_detail_modal.html",
            context,
            status_code=400,
        )

    return RedirectResponse(
        safe_return_to(data.get("return_to"), f"/games/{game_id}"),
        status_code=303,
    )
