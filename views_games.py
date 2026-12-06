from __future__ import annotations

from urllib.parse import urlsplit

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from config import STATUS_LABELS, templates
from database import db, get_game, get_or_create_play_device, set_game_platforms
from integrations import (
    fetch_description,
    fetch_grid,
    fetch_grid_options,
    get_game_media,
)
from web import safe_return_to


def game_detail(request: Request):
    game_id = request.path_params["game_id"]
    with db() as connection:
        game = get_game(connection, game_id)
        if not game:
            raise HTTPException(status_code=404)
        saved_cover = connection.execute(
            """
            SELECT url, thumb, width, height, sgdb_game_id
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
                "author": "",
            },
            "description": fetch_description(game["canonical_title"]),
        }
    else:
        media = get_game_media(game["canonical_title"])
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

    return templates.TemplateResponse(
        request,
        "game_detail_modal.html"
        if request.query_params.get("modal") == "1"
        else "game_detail.html",
        {
            "request": request,
            "active_tab": active_tab,
            "game": game,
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
            "status_options": [("", "No status")]
            + [(value, label) for value, label in STATUS_LABELS.items()],
        },
    )


def _valid_cover_url(value: str) -> bool:
    parts = urlsplit(value)
    return (
        parts.scheme == "https"
        and parts.netloc in {"cdn2.steamgriddb.com", "cdn.steamgriddb.com"}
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
                    (game_id, url, thumb, width, height, sgdb_game_id)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(game_id) DO UPDATE SET
                    url = excluded.url,
                    thumb = excluded.thumb,
                    width = excluded.width,
                    height = excluded.height,
                    sgdb_game_id = excluded.sgdb_game_id,
                    fetched_at = datetime('now')
                """,
                (
                    game_id,
                    cover_url,
                    cover_thumb,
                    grid.get("width"),
                    grid.get("height"),
                    grid.get("game_id"),
                ),
            )
        return JSONResponse({"status": "ok", "url": cover_thumb})

    return JSONResponse(
        {
            "status": grid.get("status") or "error",
            "message": grid.get("message") or "",
        }
    )


def game_grids(request: Request):
    game_id = request.path_params["game_id"]
    with db() as connection:
        game = get_game(connection, game_id)
    if not game:
        raise HTTPException(status_code=404)
    query = request.query_params.get("q", "").strip()
    return JSONResponse(fetch_grid_options(query or game["canonical_title"]))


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
                (game_id, url, thumb, width, height, sgdb_game_id)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(game_id) DO UPDATE SET
                url = excluded.url,
                thumb = excluded.thumb,
                width = excluded.width,
                height = excluded.height,
                sgdb_game_id = excluded.sgdb_game_id,
                fetched_at = datetime('now')
            """,
            (
                game_id,
                url,
                thumb,
                parse_int("width"),
                parse_int("height"),
                parse_int("sgdb_game_id"),
            ),
        )
    return JSONResponse({"status": "ok", "url": url, "thumb": thumb})


async def game_details_update(request: Request):
    game_id = request.path_params["game_id"]
    form = await request.form()
    data = {key: str(value).strip() for key, value in form.items()}
    systems = (data.get("systems") or "").strip()
    status = (data.get("status") or "").strip()
    if status and status not in STATUS_LABELS:
        raise HTTPException(status_code=400)
    list_name = None
    if status:
        list_name = "completed" if status in {"completed", "dropped"} else "backlog"

    with db(write=True) as connection:
        game = get_game(connection, game_id)
        if not game:
            raise HTTPException(status_code=404)
        play_device_id = get_or_create_play_device(
            connection, data.get("play_on", "")
        )
        connection.execute(
            """
            UPDATE games
            SET status = ?, status_source = ?, list_name = ?, play_device_id = ?,
                note = ?, updated_at = datetime('now')
            WHERE id = ?
            """,
            (
                status or None,
                list_name,
                list_name,
                play_device_id,
                (data.get("note") or "").strip() or None,
                game_id,
            ),
        )
        set_game_platforms(connection, game_id, systems)

        library_item_id = (data.get("library_item_id") or "").strip()
        if library_item_id:
            try:
                item_id = int(library_item_id)
            except ValueError as exc:
                raise HTTPException(status_code=400) from exc
            collection = (data.get("collection") or "").strip()
            collection_row = connection.execute(
                "SELECT id FROM library_collections WHERE name = ?",
                (collection,),
            ).fetchone()
            if not collection_row:
                raise HTTPException(status_code=400)
            duplicate = connection.execute(
                """
                SELECT id FROM library_items
                WHERE game_id = ? AND collection_id = ? AND id <> ?
                """,
                (game_id, collection_row["id"], item_id),
            ).fetchone()
            if duplicate:
                raise HTTPException(status_code=400)
            connection.execute(
                """
                UPDATE library_items
                SET collection_id = ?
                WHERE id = ? AND game_id = ?
                """,
                (collection_row["id"], item_id, game_id),
            )

    return RedirectResponse(
        safe_return_to(data.get("return_to"), f"/games/{game_id}"),
        status_code=303,
    )
