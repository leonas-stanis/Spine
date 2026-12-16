from __future__ import annotations

import asyncio
from urllib.parse import urlencode

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from config import (
    BACKLOG_SORTS,
    BACKLOG_STATUS_OPTIONS,
    COMPLETED_SORTS,
    COMPLETED_STATUS_OPTIONS,
    PLATFORMS_SUBQUERY,
    STATUS_LABELS,
    templates,
)
from database import (
    db,
    delete_game_record,
    ensure_game_in_backlog,
    ensure_game_in_completed,
    game_chip_options,
    game_list_statistics,
    get_game,
    get_or_create_play_device,
    remove_game_from_list,
    save_game,
    set_game_platforms,
)
from forms import add_from_library_form_context, game_form_context
from game_titles import clean_title, format_minutes
from integrations import fetch_hltb_times
from progress import create_job, finish_job, spawn, update_job
from validation import FormError
from web import (
    build_order_by,
    build_sort_links,
    build_view_links,
    chip_json,
    game_search,
    is_ajax,
    parse_sort,
    read_form,
    render_form,
    safe_return_to,
    status_filter,
)


def backlog(request: Request):
    q = request.query_params.get("q", "").strip()
    status = request.query_params.get("status", "").strip()
    if status not in {value for value, _label in BACKLOG_STATUS_OPTIONS}:
        status = ""
    view = request.query_params.get("view", "table")
    if view not in {"table", "capsule"}:
        view = "table"
    view_links = build_view_links(request)
    sort, direction = parse_sort(request, BACKLOG_SORTS, "status", "asc")
    order_by = build_order_by(BACKLOG_SORTS[sort], direction, "g.sort_title ASC")
    sort_links = build_sort_links(
        "/backlog",
        {"q": q, "status": status, "view": view},
        BACKLOG_SORTS,
        sort,
        direction,
    )

    search_sql, params = game_search(q)
    status_sql, status_params = status_filter(status)
    params.extend(status_params)

    sql = f"""
        SELECT
            g.id,
            g.canonical_title,
            g.status,
            g.time_to_beat_minutes,
            pd.name AS play_device,
            {PLATFORMS_SUBQUERY} AS platforms
        FROM games g
        LEFT JOIN play_devices pd ON pd.id = g.play_device_id
        WHERE g.list_name = 'backlog'
        {search_sql}
        {status_sql}
        {order_by}
    """
    with db() as connection:
        rows = connection.execute(sql, params).fetchall()
        chip_options = game_chip_options(connection, "backlog")
        stats = game_list_statistics(connection, "backlog")

    grouped: dict[str, list] = {}
    for row in rows:
        grouped.setdefault(row["status"] or "", []).append(row)
    status_order = {
        value: index for index, (value, _label) in enumerate(BACKLOG_STATUS_OPTIONS)
    }
    backlog_groups = []
    for status_value, items in grouped.items():
        times = [
            int(item["time_to_beat_minutes"])
            for item in items
            if item["time_to_beat_minutes"] is not None
        ]
        backlog_groups.append(
            {
                "status": status_value,
                "label": STATUS_LABELS.get(status_value, "No status"),
                "rows": items,
                "count": len(items),
                "total_minutes": sum(times),
                "average_minutes": round(sum(times) / len(times)) if times else 0,
            }
        )
    backlog_groups.sort(key=lambda group: status_order.get(group["status"], 99))
    if sort == "status":
        backlog_groups.sort(
            key=lambda group: (group["status"] or "").casefold(),
            reverse=direction == "desc",
        )

    random_games = [
        {
            "id": int(row["id"]),
            "title": row["canonical_title"],
            "time": (
                format_minutes(row["time_to_beat_minutes"])
                if row["time_to_beat_minutes"] is not None
                else ""
            ),
            "detail_url": f"/games/{row['id']}",
        }
        for row in rows
    ]

    return templates.TemplateResponse(
        request,
        "backlog.html",
        {
            "request": request,
            "active_tab": "backlog",
            "rows": rows,
            "backlog_groups": backlog_groups,
            "q": q,
            "status": status,
            "status_options": BACKLOG_STATUS_OPTIONS,
            "chip_options": chip_options,
            "sort": sort,
            "dir": direction,
            "sort_links": sort_links,
            "stats": stats,
            "open_stats": request.query_params.get("stats") == "1",
            "view": view,
            "view_links": view_links,
            "random_games": random_games,
            "hltb_notice": (request.query_params.get("hltb_notice") or "").strip(),
            "hltb_error": (request.query_params.get("hltb_error") or "").strip(),
        },
    )


async def _run_hltb_check(games, already, progress=None):
    updates: list[tuple[int, int]] = []
    not_found = 0
    errors = 0
    total = len(games)
    for index, (game_id, title) in enumerate(games):
        if progress:
            progress(
                index, f'Checking "{title}" ({index + 1}/{total})...'
            )
        try:
            result = await fetch_hltb_times(title)
        except Exception:
            result = {"status": "error"}
        status = result.get("status")
        if status == "ok":
            options = result.get("options") or []
            if options:
                updates.append((int(options[0]["minutes"]), int(game_id)))
                outcome = "filled"
            else:
                not_found += 1
                outcome = "not found"
        elif status == "not-found":
            not_found += 1
            outcome = "not found"
        else:
            errors += 1
            outcome = "error"
        if progress:
            progress(index + 1, f'Checked "{title}" - {outcome}')
        if index < total - 1:
            await asyncio.sleep(0.25)

    if updates:
        with db(write=True) as connection:
            for minutes, game_id in updates:
                connection.execute(
                    """
                    UPDATE games
                    SET time_to_beat_minutes = ?, updated_at = datetime('now')
                    WHERE id = ? AND time_to_beat_minutes IS NULL
                    """,
                    (minutes, game_id),
                )

    message = f"HLTB check: {len(updates)} filled, {already} already set"
    if not_found:
        message += f", {not_found} not found"
    if errors:
        message += f", {errors} errors"
    key = "hltb_error" if errors and not updates else "hltb_notice"
    return message, key


async def backlog_check_hltb(request: Request):
    with db() as connection:
        total = int(
            connection.execute(
                "SELECT COUNT(*) FROM games WHERE list_name = 'backlog'"
            ).fetchone()[0]
        )
        missing = connection.execute(
            """
            SELECT id, canonical_title
            FROM games
            WHERE list_name = 'backlog' AND time_to_beat_minutes IS NULL
            ORDER BY sort_title
            """
        ).fetchall()

    already = total - len(missing)
    if not missing:
        url = "/backlog?" + urlencode(
            {
                "hltb_notice": (
                    f"HLTB check: all {total} backlog games already have a time to beat."
                )
            }
        )
        if is_ajax(request):
            return JSONResponse({"redirect": url})
        return RedirectResponse(url, status_code=303)

    games = [
        (int(game["id"]), game["canonical_title"]) for game in missing
    ]
    if is_ajax(request):
        job = create_job(
            "Check HLTB",
            total=len(games),
            message="Starting HLTB check...",
        )

        async def runner():
            try:
                message, key = await _run_hltb_check(
                    games,
                    already,
                    lambda current, text: update_job(
                        job.id, current=current, message=text
                    ),
                )
                finish_job(
                    job.id,
                    redirect="/backlog?" + urlencode({key: message}),
                )
            except Exception:
                finish_job(job.id, error="HLTB check failed unexpectedly.")

        spawn(runner())
        return JSONResponse({"job_id": job.id})

    message, key = await _run_hltb_check(games, already)
    return RedirectResponse(
        "/backlog?" + urlencode({key: message}), status_code=303
    )


def completed(request: Request):
    q = request.query_params.get("q", "").strip()
    status = request.query_params.get("status", "").strip()
    if status not in {value for value, _label in COMPLETED_STATUS_OPTIONS}:
        status = ""
    view = request.query_params.get("view", "table")
    if view not in {"table", "capsule"}:
        view = "table"
    view_links = build_view_links(request)
    sort, direction = parse_sort(request, COMPLETED_SORTS, "status", "asc")
    order_by = build_order_by(COMPLETED_SORTS[sort], direction, "g.sort_title ASC")
    sort_links = build_sort_links(
        "/completed",
        {"q": q, "status": status, "view": view},
        COMPLETED_SORTS,
        sort,
        direction,
    )

    search_sql, params = game_search(q)
    status_sql, status_params = status_filter(status)
    params.extend(status_params)

    sql = f"""
        SELECT
            g.id,
            g.canonical_title,
            g.status,
            g.rating,
            g.time_to_beat_minutes,
            pd.name AS play_device,
            {PLATFORMS_SUBQUERY} AS platforms
        FROM games g
        LEFT JOIN play_devices pd ON pd.id = g.play_device_id
        WHERE g.list_name = 'completed'
        {search_sql}
        {status_sql}
        {order_by}
    """
    with db() as connection:
        rows = connection.execute(sql, params).fetchall()
        chip_options = game_chip_options(connection, "completed")
        stats = game_list_statistics(connection, "completed")

    completed_groups = []
    for status_value, label in (("completed", "Completed"), ("dropped", "Dropped")):
        items = [row for row in rows if row["status"] == status_value]
        if items:
            completed_groups.append(
                {
                    "status": status_value,
                    "label": label,
                    "rows": items,
                    "count": len(items),
                }
            )
    other_rows = [
        row for row in rows if row["status"] not in {"completed", "dropped"}
    ]
    if other_rows:
        completed_groups.append(
            {
                "status": "",
                "label": "No status",
                "rows": other_rows,
                "count": len(other_rows),
            }
        )

    return templates.TemplateResponse(
        request,
        "completed.html",
        {
            "request": request,
            "active_tab": "completed",
            "rows": rows,
            "completed_groups": completed_groups,
            "q": q,
            "status": status,
            "status_options": COMPLETED_STATUS_OPTIONS,
            "chip_options": chip_options,
            "sort": sort,
            "dir": direction,
            "sort_links": sort_links,
            "stats": stats,
            "open_stats": request.query_params.get("stats") == "1",
            "view": view,
            "view_links": view_links,
        },
    )

def game_new_form(request: Request, list_name: str):
    with db() as connection:
        context = game_form_context(connection, list_name=list_name)
    return render_form(
        request,
        action=f"/{list_name}/new",
        submit_label="Add game",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


async def game_create(request: Request, list_name: str):
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            _, saved_list = save_game(connection, data=data, default_list=list_name)
        return RedirectResponse(f"/{saved_list}", status_code=303)
    except FormError as exc:
        with db() as connection:
            context = game_form_context(connection, list_name=list_name, values=data)
        return render_form(
            request,
            action=f"/{list_name}/new",
            submit_label="Add game",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )


def game_edit_form(request: Request, list_name: str):
    game_id = request.path_params["game_id"]
    with db() as connection:
        game = get_game(connection, game_id)
        if not game or game["list_name"] != list_name:
            raise HTTPException(status_code=404)
        context = game_form_context(connection, list_name=list_name, game=game)
    return render_form(
        request,
        action=f"/{list_name}/{game_id}/edit",
        submit_label="Save changes",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


async def game_update(request: Request, list_name: str):
    game_id = request.path_params["game_id"]
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            game = get_game(connection, game_id)
            if not game or game["list_name"] != list_name:
                raise HTTPException(status_code=404)
            _, saved_list = save_game(connection, data=data, game_id=game_id, default_list=list_name)
        return RedirectResponse(f"/{saved_list}", status_code=303)
    except FormError as exc:
        with db() as connection:
            game = get_game(connection, game_id)
            if not game:
                raise HTTPException(status_code=404)
            context = game_form_context(connection, list_name=list_name, game=game, values=data)
        return render_form(
            request,
            action=f"/{list_name}/{game_id}/edit",
            submit_label="Save changes",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )


async def game_delete(request: Request, list_name: str):
    game_id = request.path_params["game_id"]
    data = await read_form(request)
    with db(write=True) as connection:
        game = get_game(connection, game_id)
        if not game or game["list_name"] != list_name:
            raise HTTPException(status_code=404)
        remove_game_from_list(connection, game_id)
    return RedirectResponse(safe_return_to(data.get("return_to"), f"/{list_name}"), status_code=303)


async def delete_game_from_database(request: Request):
    game_id = request.path_params["game_id"]
    data = await read_form(request)
    with db(write=True) as connection:
        game = get_game(connection, game_id)
        if not game:
            raise HTTPException(status_code=404)
        delete_game_record(connection, game_id)
    return RedirectResponse(safe_return_to(data.get("return_to"), "/backlog"), status_code=303)


async def update_game_field(request: Request):
    game_id = request.path_params["game_id"]
    data = await read_form(request)
    field = (data.get("field") or "").strip()
    value = clean_title(data.get("value", ""))
    return_to = data.get("return_to")

    with db(write=True) as connection:
        game = get_game(connection, game_id)
        if not game:
            raise HTTPException(status_code=404)

        if field == "status":
            if value not in STATUS_LABELS:
                raise HTTPException(status_code=400)
            list_name = "completed" if value in {"completed", "dropped"} else "backlog"
            connection.execute(
                """
                UPDATE games
                SET status = ?, list_name = ?, status_source = ?, updated_at = datetime('now')
                WHERE id = ?
                """,
                (value, list_name, list_name, game_id),
            )
            if is_ajax(request):
                return chip_json(
                    field, value, STATUS_LABELS.get(value, value), list_name=list_name
                )
            target = f"/{list_name}"
            if game["list_name"] == list_name:
                target = safe_return_to(return_to, target)
            return RedirectResponse(target, status_code=303)

        if field == "rating":
            raw = (data.get("value") or "").strip()
            if raw in {"", "0"}:
                rating = None
            else:
                try:
                    rating = int(raw)
                except ValueError:
                    raise HTTPException(status_code=400)
                if rating < 1 or rating > 5:
                    raise HTTPException(status_code=400)
            connection.execute(
                "UPDATE games SET rating = ?, updated_at = datetime('now') WHERE id = ?",
                (rating, game_id),
            )
            if is_ajax(request):
                return chip_json(
                    field,
                    "" if rating is None else str(rating),
                    display="",
                )
            target = safe_return_to(
                return_to, f"/{game['list_name'] or 'completed'}"
            )
            return RedirectResponse(target, status_code=303)

        if field == "play_on":
            play_device_id = get_or_create_play_device(connection, value)
            connection.execute(
                "UPDATE games SET play_device_id = ?, updated_at = datetime('now') WHERE id = ?",
                (play_device_id, game_id),
            )
            if is_ajax(request):
                return chip_json(field, value)
            target = safe_return_to(return_to, f"/{game['list_name'] or 'backlog'}")
            return RedirectResponse(target, status_code=303)

        if field == "systems":
            set_game_platforms(connection, game_id, value)
            connection.execute(
                "UPDATE games SET updated_at = datetime('now') WHERE id = ?",
                (game_id,),
            )
            platform_names = connection.execute(
                """
                SELECT group_concat(p.name, ', ')
                FROM game_platforms gp
                JOIN platforms p ON p.id = gp.platform_id
                WHERE gp.game_id = ?
                """,
                (game_id,),
            ).fetchone()[0] or ""
            if is_ajax(request):
                return chip_json(field, platform_names)
            target = safe_return_to(return_to, f"/{game['list_name'] or 'backlog'}")
            return RedirectResponse(target, status_code=303)

        raise HTTPException(status_code=400)

def backlog_new(request: Request):
    return game_new_form(request, "backlog")


async def backlog_create(request: Request):
    return await game_create(request, "backlog")


def _add_from_library_form(
    request: Request,
    list_name: str,
    *,
    values: dict[str, str] | None = None,
    error: str | None = None,
    status_code: int = 200,
):
    submit_label = (
        "Add to Completed" if list_name == "completed" else "Add to Backlog"
    )
    with db() as connection:
        context = add_from_library_form_context(
            connection,
            list_name=list_name,
            active_tab=list_name,
            values=values,
        )
    return render_form(
        request,
        action=f"/{list_name}/add-from-library",
        submit_label=submit_label,
        error=error,
        status_code=status_code,
        modal=request.query_params.get("modal") == "1",
        **context,
    )


def backlog_add_from_library(request: Request):
    return _add_from_library_form(request, "backlog")


async def _add_from_library_post(request: Request, list_name: str):
    data = await read_form(request)
    try:
        with db(write=True) as connection:
            try:
                game_id = int(data.get("game_id", ""))
            except ValueError as exc:
                raise FormError("Choose a library game.") from exc
            game = connection.execute(
                """
                SELECT g.id, g.list_name
                FROM games g
                WHERE g.id = ?
                  AND EXISTS (SELECT 1 FROM library_items li WHERE li.game_id = g.id)
                """,
                (game_id,),
            ).fetchone()
            if not game:
                raise FormError("That game is not in the library.")
            if game["list_name"] is not None:
                raise FormError("That game is already in a list.")
            if list_name == "completed":
                ensure_game_in_completed(connection, game_id)
            else:
                ensure_game_in_backlog(connection, game_id)
    except FormError as exc:
        return _add_from_library_form(
            request,
            list_name,
            values=data,
            error=str(exc),
            status_code=400,
        )

    return RedirectResponse(f"/{list_name}", status_code=303)


async def backlog_add_from_library_post(request: Request):
    return await _add_from_library_post(request, "backlog")


async def completed_add_from_library_post(request: Request):
    return await _add_from_library_post(request, "completed")


def completed_add_from_library(request: Request):
    return _add_from_library_form(request, "completed")


def backlog_edit(request: Request):
    return game_edit_form(request, "backlog")


async def backlog_update(request: Request):
    return await game_update(request, "backlog")


async def backlog_delete(request: Request):
    return await game_delete(request, "backlog")


def completed_new(request: Request):
    return game_new_form(request, "completed")


async def completed_create(request: Request):
    return await game_create(request, "completed")


def completed_edit(request: Request):
    return game_edit_form(request, "completed")


async def completed_update(request: Request):
    return await game_update(request, "completed")


async def completed_delete(request: Request):
    return await game_delete(request, "completed")
