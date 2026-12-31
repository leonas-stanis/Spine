from __future__ import annotations

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse

from config import STATUS_LABELS
from database import (
    cleanup_game_if_orphan,
    db,
    delete_game_record,
    ensure_game_in_backlog,
    get_or_create_game,
    set_game_platforms,
)
from game_titles import clean_title
from views_wishlists import _wishlist_price_summary


def _parse_ids(form) -> list[int]:
    ids = []
    for raw in form.getlist("ids"):
        try:
            value = int(str(raw))
        except (TypeError, ValueError):
            continue
        if value > 0:
            ids.append(value)
    return ids


async def bulk_action(request: Request):
    form = await request.form()
    entity = str(form.get("entity") or "").strip()
    action = str(form.get("action") or "").strip()
    value = str(form.get("value") or "").strip()
    ids = _parse_ids(form)
    if not entity or not action or not ids:
        raise HTTPException(status_code=400)

    count = 0
    with db(write=True) as connection:
        if entity == "game" and action == "status":
            status = clean_title(value)
            if status not in STATUS_LABELS:
                raise HTTPException(status_code=400)
            list_name = (
                "completed"
                if status in {"completed", "dropped"}
                else "backlog"
            )
            for game_id in ids:
                cursor = connection.execute(
                    """
                    UPDATE games
                    SET status = ?, status_source = ?, list_name = ?,
                        updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (status, list_name, list_name, game_id),
                )
                count += cursor.rowcount
        elif entity == "game" and action == "delete":
            for game_id in ids:
                delete_game_record(connection, game_id)
                count += 1
        elif entity == "library" and action == "delete":
            for item_id in ids:
                item = connection.execute(
                    "SELECT game_id FROM library_items WHERE id = ?",
                    (item_id,),
                ).fetchone()
                if not item:
                    continue
                delete_game_record(connection, int(item["game_id"]))
                count += 1
        elif entity == "library" and action == "collection":
            collection = clean_title(value)
            if not collection:
                raise HTTPException(status_code=400)
            row = connection.execute(
                """
                SELECT id FROM library_collections
                WHERE lower(name) = lower(?)
                ORDER BY id LIMIT 1
                """,
                (collection,),
            ).fetchone()
            if row:
                collection_id = int(row["id"])
            else:
                cursor = connection.execute(
                    "INSERT INTO library_collections (name) VALUES (?)",
                    (collection,),
                )
                collection_id = int(cursor.lastrowid)
            for item_id in ids:
                item = connection.execute(
                    "SELECT game_id FROM library_items WHERE id = ?",
                    (item_id,),
                ).fetchone()
                if not item:
                    continue
                duplicate = connection.execute(
                    """
                    SELECT id FROM library_items
                    WHERE game_id = ? AND collection_id = ? AND id <> ?
                    """,
                    (item["game_id"], collection_id, item_id),
                ).fetchone()
                if duplicate:
                    continue
                connection.execute(
                    "UPDATE library_items SET collection_id = ? WHERE id = ?",
                    (collection_id, item_id),
                )
                count += 1
        elif entity == "library" and action == "system":
            system = clean_title(value)
            if not system:
                raise HTTPException(status_code=400)
            for item_id in ids:
                item = connection.execute(
                    "SELECT game_id FROM library_items WHERE id = ?",
                    (item_id,),
                ).fetchone()
                if not item:
                    continue
                set_game_platforms(connection, int(item["game_id"]), system)
                count += 1
        elif entity == "purchase" and action == "backlog":
            for purchase_id in ids:
                purchase = connection.execute(
                    "SELECT game_id, raw_title FROM purchases WHERE id = ?",
                    (purchase_id,),
                ).fetchone()
                if not purchase:
                    continue
                if purchase["game_id"]:
                    game_id = int(purchase["game_id"])
                else:
                    game_id = get_or_create_game(
                        connection, purchase["raw_title"], "purchase"
                    )
                ensure_game_in_backlog(connection, game_id)
                count += 1
        elif entity == "purchase" and action == "delete":
            for purchase_id in ids:
                purchase = connection.execute(
                    "SELECT game_id FROM purchases WHERE id = ?",
                    (purchase_id,),
                ).fetchone()
                if not purchase:
                    continue
                delete_game_record(connection, int(purchase["game_id"]))
                count += 1
        elif entity == "wishlist" and action == "delete":
            for item_id in ids:
                item = connection.execute(
                    "SELECT game_id FROM wishlist_items WHERE id = ?",
                    (item_id,),
                ).fetchone()
                if not item:
                    continue
                connection.execute(
                    "DELETE FROM wishlist_items WHERE id = ?",
                    (item_id,),
                )
                if item["game_id"]:
                    cleanup_game_if_orphan(connection, int(item["game_id"]))
                count += 1
        elif entity == "wishlist" and action == "waitlist":
            for item_id in ids:
                cursor = connection.execute(
                    """
                    UPDATE wishlist_items
                    SET platform_label = 'Waitlist'
                    WHERE id = ? AND platform_label = 'Steam'
                    """,
                    (item_id,),
                )
                count += cursor.rowcount
        elif entity == "wishlist" and action == "move_cart":
            for item_id in ids:
                item = connection.execute(
                    """
                    SELECT
                        w.id,
                        w.game_id,
                        w.raw_title,
                        w.platform_label,
                        w.steam_app_id,
                        wp.steam_price,
                        wp.steam_currency,
                        wp.current_retail,
                        wp.current_keyshops,
                        wp.historical_retail,
                        wp.historical_keyshops,
                        wp.currency,
                        wp.url AS price_url,
                        wp.fetched_at AS price_fetched_at
                    FROM wishlist_items w
                    LEFT JOIN wishlist_prices wp
                        ON wp.steam_app_id = w.steam_app_id
                    WHERE w.id = ?
                    """,
                    (item_id,),
                ).fetchone()
                if not item:
                    continue
                summary = _wishlist_price_summary(item)
                price = summary["value"] if summary else None
                platform = (
                    "Steam"
                    if item["platform_label"] == "Waitlist"
                    else item["platform_label"]
                )
                existing = connection.execute(
                    """
                    SELECT id FROM cart_items
                    WHERE title = ? AND COALESCE(platform_label, '') = ?
                    """,
                    (item["raw_title"], platform or ""),
                ).fetchone()
                if not existing:
                    source = (
                        "waitlist"
                        if item["platform_label"] == "Waitlist"
                        else "wishlist"
                    )
                    connection.execute(
                        """
                        INSERT INTO cart_items (title, price, platform_label, source)
                        VALUES (?, ?, ?, ?)
                        """,
                        (item["raw_title"], price, platform, source),
                    )
                count += 1
        elif entity == "cart" and action == "delete":
            for item_id in ids:
                cursor = connection.execute(
                    "DELETE FROM cart_items WHERE id = ?",
                    (item_id,),
                )
                count += cursor.rowcount
        else:
            raise HTTPException(status_code=400)

    return JSONResponse({"ok": True, "count": count})
