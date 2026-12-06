from __future__ import annotations

import csv
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlencode, urlsplit

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates

from game_titles import (
    canonical_store,
    canonical_system,
    clean_title,
    format_minutes,
    identity_key,
    make_sort_title,
    parse_duration,
)

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "data" / "games.db"
ALIASES_PATH = BASE_DIR / "data" / "manual_aliases.csv"
SOURCE_ALIASES_PATH = BASE_DIR / "data" / "source_aliases.csv"
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

if not DB_PATH.exists():
    raise SystemExit("Database not found. Run: uv run --python 3.14 scripts/import.py")

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

STATUS_LABELS = {
    "unplayed": "Unplayed",
    "playing": "In progress",
    "completed": "Completed",
    "dropped": "Dropped",
}
BACKLOG_STATUS_OPTIONS = [
    ("", "All statuses"),
    ("unplayed", "Unplayed"),
    ("playing", "In progress"),
]
COMPLETED_STATUS_OPTIONS = [
    ("", "All statuses"),
    ("completed", "Completed"),
    ("dropped", "Dropped"),
]
LIST_STATUS_CHOICES = {
    "backlog": [("unplayed", "Unplayed"), ("playing", "In progress")],
    "completed": [("completed", "Completed"), ("dropped", "Dropped")],
}
LIST_STATUSES = {name: {value for value, _label in choices} for name, choices in LIST_STATUS_CHOICES.items()}
LIST_OPTIONS = [("backlog", "Backlog"), ("completed", "Completed")]
LIST_LABELS = dict(LIST_OPTIONS)
PLATFORM_OPTIONS = [("Steam", "Steam"), ("Switch 2", "Switch 2")]

PLATFORMS_SUBQUERY = """
    (
        SELECT group_concat(p.name, ', ')
        FROM game_platforms gp
        JOIN platforms p ON p.id = gp.platform_id
        WHERE gp.game_id = g.id
    )
"""
BACKLOG_SORTS = {
    "game": "g.sort_title",
    "system": f"{PLATFORMS_SUBQUERY} COLLATE NOCASE",
    "play_on": "pd.name COLLATE NOCASE",
    "status": "g.status COLLATE NOCASE",
    "time": "g.time_to_beat_minutes",
}
LIBRARY_SORTS = {
    "game": "g.sort_title",
    "collection": "lc.name COLLATE NOCASE",
    "system": f"{PLATFORMS_SUBQUERY} COLLATE NOCASE",
}
PURCHASE_SORTS = {
    "title": "p.raw_title COLLATE NOCASE",
    "price": "p.price",
    "store": "s.name COLLATE NOCASE",
    "purchased": "p.purchased_on",
}


class FormError(ValueError):
    pass


def load_alias_maps() -> tuple[dict[str, str], dict[tuple[str, str], str]]:
    global_aliases: dict[str, str] = {}
    source_aliases: dict[tuple[str, str], str] = {}

    if ALIASES_PATH.exists():
        with ALIASES_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                raw = clean_title(row.get("raw_title", ""))
                canonical = clean_title(row.get("canonical_title", ""))
                if raw and canonical:
                    global_aliases[raw] = canonical

    if SOURCE_ALIASES_PATH.exists():
        with SOURCE_ALIASES_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                source = (row.get("source") or "").strip()
                raw = clean_title(row.get("raw_title", ""))
                canonical = clean_title(row.get("canonical_title", ""))
                if source and raw and canonical:
                    source_aliases[(source, raw)] = canonical

    return global_aliases, source_aliases


GLOBAL_ALIASES, SOURCE_ALIASES = load_alias_maps()


def resolve_title(raw_title: str, source: str | None = None) -> str:
    title = clean_title(raw_title)
    if source:
        canonical = SOURCE_ALIASES.get((source, title))
        if canonical:
            return canonical
    return GLOBAL_ALIASES.get(title, title)


def db_connect() -> sqlite3.Connection:
    connection = sqlite3.connect(str(DB_PATH))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


@contextmanager
def db(write: bool = False) -> Iterator[sqlite3.Connection]:
    connection = db_connect()
    try:
        yield connection
        if write:
            connection.commit()
    except Exception:
        if write:
            connection.rollback()
        raise
    finally:
        connection.close()


CURRENCY_SYMBOL = "€"


def format_money(value: Any) -> str:
    if value is None:
        return "—"
    return f"{CURRENCY_SYMBOL}{float(value):,.2f}"


def format_date(value: Any) -> str:
    if not value:
        return "—"
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").strftime("%d %b %Y")
    except ValueError:
        return str(value)


def status_label(value: Any) -> str:
    if not value:
        return "—"
    return STATUS_LABELS.get(str(value), str(value))


templates.env.filters["hms"] = format_minutes
templates.env.filters["money"] = format_money
templates.env.filters["date"] = format_date
templates.env.filters["status_label"] = status_label


def required_text(data: dict[str, str], key: str, label: str) -> str:
    value = clean_title(data.get(key, ""))
    if not value:
        raise FormError(f"{label} is required.")
    return value


def parse_optional_date(value: str, label: str = "Date") -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date().isoformat()
    except ValueError as exc:
        raise FormError(f"{label} must be a valid date.") from exc


def parse_price(value: str, *, required: bool = True) -> float | None:
    text = (value or "").strip().replace("$", "").replace("€", "").replace(" ", "")
    if not text:
        if required:
            raise FormError("Price is required.")
        return None
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    try:
        price = float(text)
    except ValueError as exc:
        raise FormError("Price must be a number.") from exc
    if price < 0:
        raise FormError("Price cannot be negative.")
    return price


def parse_optional_duration(value: str) -> int | None:
    try:
        return parse_duration(value)
    except ValueError as exc:
        raise FormError(str(exc)) from exc


def get_game(connection: sqlite3.Connection, game_id: int):
    return connection.execute(
        """
        SELECT
            g.*,
            pd.name AS play_device,
            (
                SELECT group_concat(p.name, ', ')
                FROM game_platforms gp
                JOIN platforms p ON p.id = gp.platform_id
                WHERE gp.game_id = g.id
            ) AS systems
        FROM games g
        LEFT JOIN play_devices pd ON pd.id = g.play_device_id
        WHERE g.id = ?
        """,
        (game_id,),
    ).fetchone()


def get_library_item(connection: sqlite3.Connection, item_id: int):
    return connection.execute(
        """
        SELECT
            li.*,
            g.canonical_title,
            lc.name AS collection
        FROM library_items li
        JOIN games g ON g.id = li.game_id
        JOIN library_collections lc ON lc.id = li.collection_id
        WHERE li.id = ?
        """,
        (item_id,),
    ).fetchone()


def get_purchase(connection: sqlite3.Connection, purchase_id: int):
    return connection.execute(
        """
        SELECT p.*, s.name AS store_name
        FROM purchases p
        LEFT JOIN stores s ON s.id = p.store_id
        WHERE p.id = ?
        """,
        (purchase_id,),
    ).fetchone()


def get_wishlist_item(connection: sqlite3.Connection, item_id: int):
    return connection.execute("SELECT * FROM wishlist_items WHERE id = ?", (item_id,)).fetchone()


def get_cart_item(connection: sqlite3.Connection, item_id: int):
    return connection.execute("SELECT * FROM cart_items WHERE id = ?", (item_id,)).fetchone()


def get_or_create_play_device(connection: sqlite3.Connection, raw_name: str) -> int | None:
    name = clean_title(raw_name)
    if not name:
        return None
    row = connection.execute(
        "SELECT id FROM play_devices WHERE lower(name) = lower(?) ORDER BY id LIMIT 1",
        (name,),
    ).fetchone()
    if row:
        return int(row["id"])
    cursor = connection.execute("INSERT INTO play_devices (name) VALUES (?)", (name,))
    return int(cursor.lastrowid)


def get_or_create_platform(connection: sqlite3.Connection, raw_name: str) -> int | None:
    name = canonical_system(raw_name)
    if not name:
        return None
    row = connection.execute(
        "SELECT id FROM platforms WHERE lower(name) = lower(?) ORDER BY id LIMIT 1",
        (name,),
    ).fetchone()
    if row:
        return int(row["id"])
    cursor = connection.execute("INSERT INTO platforms (name) VALUES (?)", (name,))
    return int(cursor.lastrowid)


def get_or_create_store(connection: sqlite3.Connection, raw_name: str) -> int | None:
    name = canonical_store(raw_name)
    if not name:
        return None
    row = connection.execute(
        "SELECT id FROM stores WHERE lower(name) = lower(?) ORDER BY id LIMIT 1",
        (name,),
    ).fetchone()
    if row:
        return int(row["id"])
    cursor = connection.execute("INSERT INTO stores (name) VALUES (?)", (name,))
    return int(cursor.lastrowid)


def set_game_platforms(connection: sqlite3.Connection, game_id: int, systems_text: str) -> None:
    connection.execute("DELETE FROM game_platforms WHERE game_id = ?", (game_id,))
    seen: set[str] = set()
    for part in (systems_text or "").split(","):
        name = clean_title(part)
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        platform_id = get_or_create_platform(connection, name)
        if platform_id:
            connection.execute(
                "INSERT OR IGNORE INTO game_platforms (game_id, platform_id) VALUES (?, ?)",
                (game_id, platform_id),
            )


def find_game_by_key(connection: sqlite3.Connection, key: str):
    return connection.execute(
        "SELECT id, list_name, status FROM games WHERE identity_key = ?",
        (key,),
    ).fetchone()


def get_or_create_game(
    connection: sqlite3.Connection,
    raw_title: str,
    source: str | None = None,
) -> int:
    title = resolve_title(raw_title, source)
    if not title:
        raise FormError("Title is required.")
    key = identity_key(title)
    if not key:
        raise FormError("That title cannot be used.")
    row = find_game_by_key(connection, key)
    if row:
        return int(row["id"])
    cursor = connection.execute(
        """
        INSERT INTO games (identity_key, canonical_title, sort_title)
        VALUES (?, ?, ?)
        """,
        (key, title, make_sort_title(title)),
    )
    return int(cursor.lastrowid)


def remember_alias(connection: sqlite3.Connection, game_id: int, raw_title: str) -> None:
    title = clean_title(raw_title)
    if not title:
        return
    game = connection.execute("SELECT identity_key FROM games WHERE id = ?", (game_id,)).fetchone()
    if not game:
        return
    existing = connection.execute(
        """
        SELECT id FROM title_aliases
        WHERE game_id = ? AND raw_title = ? AND source = 'manual'
        """,
        (game_id, title),
    ).fetchone()
    if existing:
        connection.execute("UPDATE title_aliases SET occurrences = occurrences + 1 WHERE id = ?", (existing["id"],))
    else:
        connection.execute(
            """
            INSERT INTO title_aliases (game_id, raw_title, identity_key, source, occurrences)
            VALUES (?, ?, ?, 'manual', 1)
            """,
            (game_id, title, game["identity_key"]),
        )


def game_reference_count(connection: sqlite3.Connection, game_id: int) -> int:
    return int(
        connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM library_items WHERE game_id = ?) +
                (SELECT COUNT(*) FROM purchases WHERE game_id = ?) +
                (SELECT COUNT(*) FROM wishlist_items WHERE game_id = ?) +
                (SELECT COUNT(*) FROM games WHERE id = ? AND (list_name IS NOT NULL OR status IS NOT NULL))
            """,
            (game_id, game_id, game_id, game_id),
        ).fetchone()[0]
    )


def cleanup_game_if_orphan(connection: sqlite3.Connection, game_id: int) -> None:
    if game_reference_count(connection, game_id) == 0:
        connection.execute("DELETE FROM games WHERE id = ?", (game_id,))


def remove_game_from_list(connection: sqlite3.Connection, game_id: int) -> None:
    connection.execute(
        """
        UPDATE games
        SET list_name = NULL, status = NULL, status_source = NULL, updated_at = datetime('now')
        WHERE id = ?
        """,
        (game_id,),
    )


def delete_game_record(connection: sqlite3.Connection, game_id: int) -> None:
    connection.execute("DELETE FROM games WHERE id = ?", (game_id,))


def add_game_platform(connection: sqlite3.Connection, game_id: int, raw_name: str) -> None:
    platform_id = get_or_create_platform(connection, raw_name)
    if platform_id:
        connection.execute(
            "INSERT OR IGNORE INTO game_platforms (game_id, platform_id) VALUES (?, ?)",
            (game_id, platform_id),
        )


def ensure_library_item(
    connection: sqlite3.Connection,
    game_id: int,
    collection_name: str,
    raw_title: str,
) -> None:
    collection = connection.execute(
        "SELECT id FROM library_collections WHERE name = ?",
        (collection_name,),
    ).fetchone()
    if collection:
        collection_id = int(collection["id"])
    else:
        cursor = connection.execute(
            "INSERT INTO library_collections (name) VALUES (?)",
            (collection_name,),
        )
        collection_id = int(cursor.lastrowid)

    exists = connection.execute(
        "SELECT id FROM library_items WHERE game_id = ? AND collection_id = ?",
        (game_id, collection_id),
    ).fetchone()
    if not exists:
        connection.execute(
            "INSERT INTO library_items (game_id, collection_id, raw_title) VALUES (?, ?, ?)",
            (game_id, collection_id, raw_title),
        )


def ensure_game_in_backlog(connection: sqlite3.Connection, game_id: int) -> None:
    game = connection.execute("SELECT list_name FROM games WHERE id = ?", (game_id,)).fetchone()
    if game and game["list_name"] == "backlog":
        return
    connection.execute(
        """
        UPDATE games
        SET list_name = 'backlog', status = 'unplayed', status_source = 'backlog',
            updated_at = datetime('now')
        WHERE id = ?
        """,
        (game_id,),
    )


def save_game(
    connection: sqlite3.Connection,
    *,
    data: dict[str, str],
    game_id: int | None = None,
    default_list: str = "backlog",
) -> tuple[int, str]:
    title = required_text(data, "title", "Title")
    list_name = (data.get("list_name") or default_list).strip()
    if list_name not in LIST_LABELS:
        raise FormError("Choose a valid list.")
    title = resolve_title(title, list_name)
    status = (data.get("status") or "").strip()
    if status not in STATUS_LABELS:
        raise FormError("Choose a valid status.")
    if status not in LIST_STATUSES[list_name]:
        if list_name == "backlog":
            raise FormError("Backlog games must be Unplayed or In progress.")
        raise FormError("Completed games must be Completed or Dropped.")
    time_to_beat = parse_optional_duration(data.get("time_to_beat", ""))
    key = identity_key(title)
    if not key:
        raise FormError("That title cannot be used.")

    existing = find_game_by_key(connection, key)
    if existing and (game_id is None or int(existing["id"]) != int(game_id)):
        if game_id is None and existing["list_name"] is None:
            game_id = int(existing["id"])
        else:
            raise FormError("A game with that title already exists. Edit that entry instead.")

    play_device_id = get_or_create_play_device(connection, data.get("play_on", ""))

    if game_id is None:
        cursor = connection.execute(
            """
            INSERT INTO games
                (identity_key, canonical_title, sort_title, status, status_source, list_name, time_to_beat_minutes, play_device_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                key,
                title,
                make_sort_title(title),
                status,
                list_name,
                list_name,
                time_to_beat,
                play_device_id,
            ),
        )
        game_id = int(cursor.lastrowid)
    else:
        connection.execute(
            """
            UPDATE games
            SET identity_key = ?, canonical_title = ?, sort_title = ?, status = ?, status_source = ?,
                list_name = ?, time_to_beat_minutes = ?, play_device_id = ?, updated_at = datetime('now')
            WHERE id = ?
            """,
            (
                key,
                title,
                make_sort_title(title),
                status,
                list_name,
                list_name,
                time_to_beat,
                play_device_id,
                game_id,
            ),
        )
        connection.execute("UPDATE title_aliases SET identity_key = ? WHERE game_id = ?", (key, game_id))

    set_game_platforms(connection, game_id, data.get("systems", ""))
    remember_alias(connection, game_id, title)
    return game_id, list_name


def save_library(connection: sqlite3.Connection, *, data: dict[str, str], item_id: int | None = None) -> None:
    title = required_text(data, "title", "Title")
    collection = (data.get("collection") or "").strip()
    collection_row = connection.execute(
        "SELECT id FROM library_collections WHERE name = ?",
        (collection,),
    ).fetchone()
    if not collection_row:
        raise FormError("Choose a valid collection.")

    game_id = get_or_create_game(connection, title, source=f"library:{collection}")
    duplicate = connection.execute(
        "SELECT id FROM library_items WHERE game_id = ? AND collection_id = ?",
        (game_id, collection_row["id"]),
    ).fetchone()
    if duplicate and (item_id is None or int(duplicate["id"]) != int(item_id)):
        raise FormError("That game is already in this collection.")

    if item_id is None:
        connection.execute(
            "INSERT INTO library_items (game_id, collection_id, raw_title) VALUES (?, ?, ?)",
            (game_id, collection_row["id"], title),
        )
    else:
        old = connection.execute("SELECT game_id FROM library_items WHERE id = ?", (item_id,)).fetchone()
        if not old:
            raise HTTPException(status_code=404)
        connection.execute(
            "UPDATE library_items SET game_id = ?, collection_id = ?, raw_title = ? WHERE id = ?",
            (game_id, collection_row["id"], title, item_id),
        )
        if int(old["game_id"]) != game_id:
            cleanup_game_if_orphan(connection, int(old["game_id"]))

    remember_alias(connection, game_id, title)


def save_purchase(connection: sqlite3.Connection, *, data: dict[str, str], purchase_id: int | None = None) -> None:
    title = required_text(data, "title", "Title")
    price = parse_price(data.get("price", ""), required=True)
    store_raw = clean_title(data.get("store", ""))
    store_id = get_or_create_store(connection, store_raw) if store_raw else None
    purchased_on = parse_optional_date(data.get("purchased_on", ""), "Purchased date")
    game_id = get_or_create_game(connection, title, source="purchases")

    if purchase_id is None:
        source_row = int(
            connection.execute("SELECT COALESCE(MAX(source_row), 0) + 1 FROM purchases").fetchone()[0]
        )
        connection.execute(
            """
            INSERT INTO purchases
                (game_id, raw_title, price, store_id, store_raw, purchased_on, purchase_date_confidence, source_row)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                game_id,
                title,
                price,
                store_id,
                store_raw or None,
                purchased_on,
                "explicit" if purchased_on else "unknown",
                source_row,
            ),
        )
    else:
        old = connection.execute("SELECT game_id FROM purchases WHERE id = ?", (purchase_id,)).fetchone()
        if not old:
            raise HTTPException(status_code=404)
        connection.execute(
            """
            UPDATE purchases
            SET game_id = ?, raw_title = ?, price = ?, store_id = ?, store_raw = ?,
                purchased_on = ?, purchase_date_confidence = ?
            WHERE id = ?
            """,
            (
                game_id,
                title,
                price,
                store_id,
                store_raw or None,
                purchased_on,
                "explicit" if purchased_on else "unknown",
                purchase_id,
            ),
        )
        if int(old["game_id"]) != game_id:
            cleanup_game_if_orphan(connection, int(old["game_id"]))

    remember_alias(connection, game_id, title)


def save_wishlist(connection: sqlite3.Connection, *, data: dict[str, str], item_id: int | None = None) -> None:
    title = required_text(data, "title", "Title")
    platform = (data.get("platform") or "").strip()
    if platform not in {"Steam", "Switch 2"}:
        raise FormError("Choose a valid platform.")

    duplicate = connection.execute(
        "SELECT id FROM wishlist_items WHERE raw_title = ? AND platform_label = ?",
        (title, platform),
    ).fetchone()
    if duplicate and (item_id is None or int(duplicate["id"]) != int(item_id)):
        raise FormError("That wishlist item already exists.")

    resolved_title = resolve_title(title, "wishlist")
    key = identity_key(resolved_title)
    game_row = find_game_by_key(connection, key) if key else None
    game_id = int(game_row["id"]) if game_row else None

    if item_id is None:
        source_row = int(
            connection.execute("SELECT COALESCE(MAX(source_row), 0) + 1 FROM wishlist_items").fetchone()[0]
        )
        connection.execute(
            """
            INSERT INTO wishlist_items (game_id, raw_title, platform_label, source_row)
            VALUES (?, ?, ?, ?)
            """,
            (game_id, title, platform, source_row),
        )
    else:
        old = connection.execute("SELECT game_id FROM wishlist_items WHERE id = ?", (item_id,)).fetchone()
        if not old:
            raise HTTPException(status_code=404)
        connection.execute(
            "UPDATE wishlist_items SET game_id = ?, raw_title = ?, platform_label = ? WHERE id = ?",
            (game_id, title, platform, item_id),
        )
        old_game_id = old["game_id"]
        if old_game_id and int(old_game_id) != game_id:
            cleanup_game_if_orphan(connection, int(old_game_id))


def save_cart(connection: sqlite3.Connection, *, data: dict[str, str], item_id: int | None = None) -> None:
    title = required_text(data, "title", "Title")
    price = parse_price(data.get("price", ""), required=False)
    platform_raw = clean_title(data.get("platform", ""))
    platform = canonical_store(platform_raw) if platform_raw else None

    if item_id is None:
        connection.execute(
            """
            INSERT INTO cart_items (title, price, platform_label)
            VALUES (?, ?, ?)
            """,
            (title, price, platform),
        )
    else:
        existing = connection.execute("SELECT id FROM cart_items WHERE id = ?", (item_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404)
        connection.execute(
            """
            UPDATE cart_items
            SET title = ?, price = ?, platform_label = ?
            WHERE id = ?
            """,
            (title, price, platform, item_id),
        )


def game_form_context(
    connection: sqlite3.Connection,
    *,
    list_name: str,
    game=None,
    values: dict[str, str] | None = None,
) -> dict[str, Any]:
    values = values or {}
    if game is not None:
        defaults = {
            "title": game["canonical_title"],
            "list_name": game["list_name"] or list_name,
            "status": game["status"] or ("completed" if list_name == "completed" else "unplayed"),
            "systems": game["systems"] or "",
            "play_on": game["play_device"] or "",
            "time_to_beat": format_minutes(game["time_to_beat_minutes"]) if game["time_to_beat_minutes"] is not None else "",
        }
        verb = "Edit"
    else:
        defaults = {
            "title": "",
            "list_name": list_name,
            "status": "completed" if list_name == "completed" else "unplayed",
            "systems": "",
            "play_on": "",
            "time_to_beat": "",
        }
        verb = "Add"
    defaults.update({key: value for key, value in values.items() if value is not None})
    if defaults["list_name"] not in LIST_STATUS_CHOICES:
        defaults["list_name"] = list_name

    fields = [
        {
            "name": "title",
            "label": "Game title",
            "type": "text",
            "value": defaults["title"],
            "required": True,
            "placeholder": "Game title",
        },
        {
            "name": "list_name",
            "label": "List",
            "type": "select",
            "value": defaults["list_name"],
            "options": LIST_OPTIONS,
            "help": "Controls which tab the game appears in.",
        },
        {
            "name": "status",
            "label": "Status",
            "type": "select",
            "value": defaults["status"],
            "options": LIST_STATUS_CHOICES[defaults["list_name"]],
            "required": True,
        },
        {
            "name": "systems",
            "label": "System(s)",
            "type": "text",
            "value": defaults["systems"],
            "placeholder": "Steam, Nintendo 3DS",
            "list": "platforms",
            "help": "Comma-separated.",
        },
        {
            "name": "play_on",
            "label": "Play on",
            "type": "text",
            "value": defaults["play_on"],
            "placeholder": "PC + Thor + Deck Hybrid",
            "list": "play-devices",
        },
        {
            "name": "time_to_beat",
            "label": "Time to beat",
            "type": "text",
            "value": defaults["time_to_beat"],
            "placeholder": "13:00",
            "help": "Hours:minutes or hours:minutes:seconds.",
        },
    ]
    devices = [row["name"] for row in connection.execute("SELECT name FROM play_devices ORDER BY name")]
    platforms = [row["name"] for row in connection.execute("SELECT name FROM platforms ORDER BY name")]
    return {
        "form_title": f"{verb} {LIST_LABELS[list_name]} Game",
        "fields": fields,
        "datalists": {"play-devices": devices, "platforms": platforms},
        "active_tab": list_name,
        "cancel_url": f"/{list_name}",
    }


def game_titles(connection: sqlite3.Connection) -> list[str]:
    return [
        row["canonical_title"]
        for row in connection.execute("SELECT canonical_title FROM games ORDER BY sort_title")
    ]


def store_names(connection: sqlite3.Connection) -> list[str]:
    return [row["name"] for row in connection.execute("SELECT name FROM stores ORDER BY name")]


def game_chip_options(connection: sqlite3.Connection, list_name: str) -> dict[str, list[str]]:
    return {
        "play-devices": [row["name"] for row in connection.execute("SELECT name FROM play_devices ORDER BY name")],
        "platforms": [row["name"] for row in connection.execute("SELECT name FROM platforms ORDER BY name")],
        "statuses": [value for value, _label in LIST_STATUS_CHOICES[list_name]],
    }


def library_form_context(
    connection: sqlite3.Connection,
    *,
    item=None,
    values: dict[str, str] | None = None,
) -> dict[str, Any]:
    values = values or {}
    collections = connection.execute("SELECT name FROM library_collections ORDER BY id").fetchall()
    collection_options = [(row["name"], row["name"]) for row in collections]
    defaults = {
        "title": item["canonical_title"] if item is not None else "",
        "collection": item["collection"] if item is not None else (collection_options[0][0] if collection_options else ""),
    }
    defaults.update({key: value for key, value in values.items() if value is not None})
    fields = [
        {
            "name": "title",
            "label": "Game title",
            "type": "text",
            "value": defaults["title"],
            "required": True,
            "placeholder": "Start typing a title…",
            "list": "game-titles",
        },
        {
            "name": "collection",
            "label": "Collection",
            "type": "select",
            "value": defaults["collection"],
            "options": collection_options,
            "required": True,
        },
    ]
    return {
        "form_title": "Edit Library Entry" if item is not None else "Add Library Entry",
        "fields": fields,
        "datalists": {"game-titles": game_titles(connection)},
        "active_tab": "libraries",
        "cancel_url": "/libraries",
    }


def purchase_form_context(
    connection: sqlite3.Connection,
    *,
    purchase=None,
    values: dict[str, str] | None = None,
) -> dict[str, Any]:
    values = values or {}
    defaults = {
        "title": purchase["raw_title"] if purchase is not None else "",
        "price": str(purchase["price"]) if purchase is not None else "",
        "store": (purchase["store_raw"] or purchase["store_name"] or "") if purchase is not None else "",
        "purchased_on": (purchase["purchased_on"] or "") if purchase is not None else "",
    }
    defaults.update({key: value for key, value in values.items() if value is not None})
    fields = [
        {
            "name": "title",
            "label": "Title",
            "type": "text",
            "value": defaults["title"],
            "required": True,
            "placeholder": "Start typing a title…",
            "list": "game-titles",
        },
        {
            "name": "price",
            "label": "Price (€)",
            "type": "number",
            "value": defaults["price"],
            "required": True,
            "step": "any",
            "min": "0",
            "placeholder": "19.99",
        },
        {
            "name": "store",
            "label": "Store",
            "type": "text",
            "value": defaults["store"],
            "placeholder": "Steam, Loaded, Eneba…",
            "list": "stores",
        },
        {
            "name": "purchased_on",
            "label": "Purchased on",
            "type": "date",
            "value": defaults["purchased_on"],
            "help": "Leave blank if the date is unknown.",
        },
    ]
    return {
        "form_title": "Edit Purchase" if purchase is not None else "Add Purchase",
        "fields": fields,
        "datalists": {
            "game-titles": game_titles(connection),
            "stores": store_names(connection),
        },
        "active_tab": "purchases",
        "cancel_url": "/purchases",
    }


def wishlist_form_context(
    connection: sqlite3.Connection,
    *,
    item=None,
    values: dict[str, str] | None = None,
) -> dict[str, Any]:
    values = values or {}
    defaults = {
        "title": item["raw_title"] if item is not None else "",
        "platform": item["platform_label"] if item is not None else "Steam",
    }
    defaults.update({key: value for key, value in values.items() if value is not None})
    fields = [
        {
            "name": "title",
            "label": "Title",
            "type": "text",
            "value": defaults["title"],
            "required": True,
            "placeholder": "Start typing a title…",
            "list": "game-titles",
        },
        {
            "name": "platform",
            "label": "Platform",
            "type": "select",
            "value": defaults["platform"],
            "options": PLATFORM_OPTIONS,
            "required": True,
        },
    ]
    return {
        "form_title": "Edit Wishlist Item" if item is not None else "Add Wishlist Item",
        "fields": fields,
        "datalists": {"game-titles": game_titles(connection)},
        "active_tab": "wishlists",
        "cancel_url": "/wishlists",
    }


def cart_form_context(
    connection: sqlite3.Connection,
    *,
    item=None,
    values: dict[str, str] | None = None,
) -> dict[str, Any]:
    values = values or {}
    defaults = {
        "title": item["title"] if item is not None else "",
        "price": str(item["price"]) if item is not None and item["price"] is not None else "",
        "platform": (item["platform_label"] or "") if item is not None else "",
    }
    defaults.update({key: value for key, value in values.items() if value is not None})

    stores = store_names(connection)
    platform_options = [("", "—")] + [(name, name) for name in stores]
    if defaults["platform"] and defaults["platform"] not in stores:
        platform_options.append((defaults["platform"], defaults["platform"]))

    fields = [
        {
            "name": "title",
            "label": "Title",
            "type": "text",
            "value": defaults["title"],
            "required": True,
            "placeholder": "Game title",
        },
        {
            "name": "price",
            "label": "Price (€)",
            "type": "number",
            "value": defaults["price"],
            "step": "any",
            "min": "0",
            "placeholder": "19.99",
        },
        {
            "name": "platform",
            "label": "Platform",
            "type": "select",
            "value": defaults["platform"],
            "options": platform_options,
        },
    ]
    return {
        "form_title": "Edit Cart Item" if item is not None else "Add Cart Item",
        "fields": fields,
        "datalists": {},
        "active_tab": "cart",
        "cancel_url": "/cart",
    }


def platform_choices(connection: sqlite3.Connection, include: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    names = [row["name"] for row in connection.execute("SELECT name FROM platforms ORDER BY name")]
    for name in include:
        if name not in names:
            names.append(name)
    return [(name, name) for name in names]


def backlog_add_from_library_form_context(
    connection: sqlite3.Connection,
    *,
    values: dict[str, str] | None = None,
) -> dict[str, Any]:
    values = values or {}
    options = [
        (str(row["id"]), row["canonical_title"])
        for row in connection.execute(
            """
            SELECT g.id, g.canonical_title
            FROM games g
            WHERE g.list_name IS NULL
              AND EXISTS (SELECT 1 FROM library_items li WHERE li.game_id = g.id)
            ORDER BY g.sort_title
            """
        )
    ]
    if not options:
        options = [("", "No library games available")]
    fields = [
        {
            "name": "game_id",
            "label": "Library game",
            "type": "select",
            "value": values.get("game_id", ""),
            "options": options,
            "required": True,
            "help": "Only games not already in Backlog or Completed are listed.",
        }
    ]
    return {
        "form_title": "Add from Library",
        "fields": fields,
        "datalists": {},
        "active_tab": "backlog",
        "cancel_url": "/backlog",
    }


def add_rom_form_context(
    connection: sqlite3.Connection,
    *,
    values: dict[str, str] | None = None,
) -> dict[str, Any]:
    values = values or {}
    options = [("", "Choose system")] + platform_choices(connection)
    fields = [
        {
            "name": "title",
            "label": "Game title",
            "type": "text",
            "value": values.get("title", ""),
            "required": True,
            "placeholder": "Game title",
        },
        {
            "name": "system",
            "label": "System",
            "type": "select",
            "value": values.get("system", ""),
            "options": options,
            "required": True,
        },
    ]
    return {
        "form_title": "Add ROM",
        "fields": fields,
        "datalists": {},
        "active_tab": "libraries",
        "cancel_url": "/libraries",
    }


def add_switch2_form_context(
    connection: sqlite3.Connection,
    *,
    values: dict[str, str] | None = None,
) -> dict[str, Any]:
    values = values or {}
    options = platform_choices(connection, ("Nintendo Switch 2",))
    fields = [
        {
            "name": "title",
            "label": "Game title",
            "type": "text",
            "value": values.get("title", ""),
            "required": True,
            "placeholder": "Game title",
        },
        {
            "name": "system",
            "label": "System",
            "type": "select",
            "value": values.get("system", "Nintendo Switch 2"),
            "options": options,
            "required": True,
        },
    ]
    return {
        "form_title": "Add Switch 2 Game",
        "fields": fields,
        "datalists": {},
        "active_tab": "libraries",
        "cancel_url": "/libraries",
    }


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


def backlog(request: Request):
    q = request.query_params.get("q", "").strip()
    status = request.query_params.get("status", "").strip()
    if status not in {value for value, _label in BACKLOG_STATUS_OPTIONS}:
        status = ""
    sort, direction = parse_sort(request, BACKLOG_SORTS, "status", "asc")
    order_by = build_order_by(BACKLOG_SORTS[sort], direction, "g.sort_title ASC")
    sort_links = build_sort_links("/backlog", {"q": q, "status": status}, BACKLOG_SORTS, sort, direction)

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

    return templates.TemplateResponse(
        request,
        "backlog.html",
        {
            "request": request,
            "active_tab": "backlog",
            "rows": rows,
            "q": q,
            "status": status,
            "status_options": BACKLOG_STATUS_OPTIONS,
            "chip_options": chip_options,
            "sort": sort,
            "dir": direction,
            "sort_links": sort_links,
        },
    )


def completed(request: Request):
    q = request.query_params.get("q", "").strip()
    status = request.query_params.get("status", "").strip()
    if status not in {value for value, _label in COMPLETED_STATUS_OPTIONS}:
        status = ""
    sort, direction = parse_sort(request, BACKLOG_SORTS, "status", "asc")
    order_by = build_order_by(BACKLOG_SORTS[sort], direction, "g.sort_title ASC")
    sort_links = build_sort_links("/completed", {"q": q, "status": status}, BACKLOG_SORTS, sort, direction)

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
        WHERE g.list_name = 'completed'
        {search_sql}
        {status_sql}
        {order_by}
    """
    with db() as connection:
        rows = connection.execute(sql, params).fetchall()
        chip_options = game_chip_options(connection, "completed")

    return templates.TemplateResponse(
        request,
        "completed.html",
        {
            "request": request,
            "active_tab": "completed",
            "rows": rows,
            "q": q,
            "status": status,
            "status_options": COMPLETED_STATUS_OPTIONS,
            "chip_options": chip_options,
            "sort": sort,
            "dir": direction,
            "sort_links": sort_links,
        },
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


PURCHASE_STAT_SETTING_DEFAULTS = {
    "stats_steamdb_lowest": 5455.0,
    "stats_highest_price": 15978.0,
}


def get_float_setting(
    connection: sqlite3.Connection, key: str, default: float = 0.0
) -> float:
    row = connection.execute(
        "SELECT value FROM app_settings WHERE key = ?", (key,)
    ).fetchone()
    if not row:
        return default
    try:
        return float(row["value"])
    except (TypeError, ValueError):
        return default


def purchase_statistics(connection: sqlite3.Connection) -> dict[str, Any]:
    summary = connection.execute(
        """
        SELECT
            COUNT(*) AS games,
            COALESCE(SUM(CASE WHEN price > 0 THEN 1 ELSE 0 END), 0) AS paid_games,
            COALESCE(SUM(CASE WHEN price <= 0 THEN 1 ELSE 0 END), 0) AS free_games,
            COALESCE(SUM(price), 0) AS total_spent,
            MIN(purchased_on) AS first_purchased_on
        FROM purchases
        """
    ).fetchone()

    year_rows = connection.execute(
        """
        SELECT
            substr(purchased_on, 1, 4) AS year,
            COUNT(*) AS games,
            COALESCE(SUM(CASE WHEN price > 0 THEN 1 ELSE 0 END), 0) AS paid_games,
            COALESCE(SUM(CASE WHEN price <= 0 THEN 1 ELSE 0 END), 0) AS free_games,
            COALESCE(SUM(price), 0) AS total_spent
        FROM purchases
        WHERE purchased_on IS NOT NULL AND purchased_on <> ''
        GROUP BY year
        ORDER BY year
        """
    ).fetchall()
    month_count = connection.execute(
        """
        SELECT COUNT(DISTINCT substr(purchased_on, 1, 7)) AS months
        FROM purchases
        WHERE purchased_on IS NOT NULL AND purchased_on <> ''
        """
    ).fetchone()["months"] or 0

    total_spent = float(summary["total_spent"] or 0)
    paid_games = int(summary["paid_games"] or 0)
    steamdb_lowest = get_float_setting(
        connection,
        "stats_steamdb_lowest",
        PURCHASE_STAT_SETTING_DEFAULTS["stats_steamdb_lowest"],
    )
    highest_price = get_float_setting(
        connection,
        "stats_highest_price",
        PURCHASE_STAT_SETTING_DEFAULTS["stats_highest_price"],
    )
    amount_saved = highest_price - total_spent
    percentage_saved = amount_saved / highest_price * 100 if highest_price > 0 else 0.0

    days_span = 1
    first_purchased_on = summary["first_purchased_on"]
    if first_purchased_on:
        try:
            first_date = datetime.strptime(str(first_purchased_on), "%Y-%m-%d").date()
            days_span = max(1, (date.today() - first_date).days + 1)
        except ValueError:
            days_span = 1

    years = []
    for row in year_rows:
        year_total = float(row["total_spent"] or 0)
        year_paid = int(row["paid_games"] or 0)
        years.append(
            {
                "year": row["year"],
                "total_spent": year_total,
                "games": int(row["games"] or 0),
                "paid_games": year_paid,
                "free_games": int(row["free_games"] or 0),
                "average_price": year_total / year_paid if year_paid else 0.0,
            }
        )

    return {
        "total_spent": total_spent,
        "steamdb_lowest": steamdb_lowest,
        "highest_price": highest_price,
        "amount_saved": amount_saved,
        "percentage_saved": percentage_saved,
        "games": int(summary["games"] or 0),
        "paid_games": paid_games,
        "free_games": int(summary["free_games"] or 0),
        "average_game_price": total_spent / paid_games if paid_games else 0.0,
        "average_per_year": total_spent / len(years) if years else 0.0,
        "average_per_month": total_spent / month_count if month_count else 0.0,
        "average_per_day": total_spent / days_span,
        "years": years,
    }


def purchases(request: Request):
    q = request.query_params.get("q", "").strip()
    sort, direction = parse_sort(request, PURCHASE_SORTS, "purchased", "desc")
    sort_links = build_sort_links("/purchases", {"q": q}, PURCHASE_SORTS, sort, direction)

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
            g.canonical_title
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
        },
    )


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


def get_cart_budget(connection: sqlite3.Connection) -> float:
    row = connection.execute(
        "SELECT value FROM app_settings WHERE key = 'cart_budget'"
    ).fetchone()
    if not row:
        return 0.0
    try:
        return float(row["value"])
    except (TypeError, ValueError):
        return 0.0


def cart(request: Request):
    with db() as connection:
        rows = connection.execute("SELECT * FROM cart_items ORDER BY id").fetchall()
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
        },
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


def backlog_new(request: Request):
    return game_new_form(request, "backlog")


async def backlog_create(request: Request):
    return await game_create(request, "backlog")


def backlog_add_from_library(request: Request):
    with db() as connection:
        context = backlog_add_from_library_form_context(connection)
    return render_form(
        request,
        action="/backlog/add-from-library",
        submit_label="Add to Backlog",
        modal=request.query_params.get("modal") == "1",
        **context,
    )


async def backlog_add_from_library_post(request: Request):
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
            ensure_game_in_backlog(connection, game_id)
    except FormError as exc:
        with db() as connection:
            context = backlog_add_from_library_form_context(connection, values=data)
        return render_form(
            request,
            action="/backlog/add-from-library",
            submit_label="Add to Backlog",
            error=str(exc),
            status_code=400,
            modal=request.query_params.get("modal") == "1",
            **context,
        )

    return RedirectResponse("/backlog", status_code=303)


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
    value = clean_title(data.get("value", ""))
    return_to = data.get("return_to")

    if field != "platform":
        raise HTTPException(status_code=400)

    with db(write=True) as connection:
        item = connection.execute("SELECT id FROM cart_items WHERE id = ?", (item_id,)).fetchone()
        if not item:
            raise HTTPException(status_code=404)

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


def root(_request: Request):
    return RedirectResponse("/backlog", status_code=307)


routes = [
    Route("/", root),
    Route("/backlog", backlog),
    Route("/backlog/new", backlog_new),
    Route("/backlog/new", backlog_create, methods=["POST"]),
    Route("/backlog/add-from-library", backlog_add_from_library),
    Route("/backlog/add-from-library", backlog_add_from_library_post, methods=["POST"]),
    Route("/backlog/{game_id:int}/edit", backlog_edit),
    Route("/backlog/{game_id:int}/edit", backlog_update, methods=["POST"]),
    Route("/backlog/{game_id:int}/delete", backlog_delete, methods=["POST"]),
    Route("/completed", completed),
    Route("/completed/new", completed_new),
    Route("/completed/new", completed_create, methods=["POST"]),
    Route("/completed/{game_id:int}/edit", completed_edit),
    Route("/completed/{game_id:int}/edit", completed_update, methods=["POST"]),
    Route("/completed/{game_id:int}/delete", completed_delete, methods=["POST"]),
    Route("/games/{game_id:int}/field", update_game_field, methods=["POST"]),
    Route("/games/{game_id:int}/delete", delete_game_from_database, methods=["POST"]),
    Route("/libraries", libraries),
    Route("/libraries/new", libraries_new),
    Route("/libraries/new", libraries_create, methods=["POST"]),
    Route("/libraries/add-rom", libraries_add_rom),
    Route("/libraries/add-rom", libraries_add_rom_post, methods=["POST"]),
    Route("/libraries/add-switch2", libraries_add_switch2),
    Route("/libraries/add-switch2", libraries_add_switch2_post, methods=["POST"]),
    Route("/libraries/{item_id:int}/field", update_library_field, methods=["POST"]),
    Route("/libraries/{item_id:int}/edit", libraries_edit),
    Route("/libraries/{item_id:int}/edit", libraries_update, methods=["POST"]),
    Route("/libraries/{item_id:int}/delete", libraries_delete, methods=["POST"]),
    Route("/purchases", purchases),
    Route("/purchases/new", purchases_new),
    Route("/purchases/new", purchases_create, methods=["POST"]),
    Route("/purchases/stats", update_purchase_statistics, methods=["POST"]),
    Route("/purchases/{purchase_id:int}/field", update_purchase_field, methods=["POST"]),
    Route("/purchases/{purchase_id:int}/edit", purchases_edit),
    Route("/purchases/{purchase_id:int}/edit", purchases_update, methods=["POST"]),
    Route("/purchases/{purchase_id:int}/delete", purchases_delete, methods=["POST"]),
    Route("/wishlists", wishlists),
    Route("/wishlists/new", wishlists_new),
    Route("/wishlists/new", wishlists_create, methods=["POST"]),
    Route("/wishlists/{item_id:int}/edit", wishlists_edit),
    Route("/wishlists/{item_id:int}/edit", wishlists_update, methods=["POST"]),
    Route("/wishlists/{item_id:int}/move-to-cart", wishlists_move_to_cart, methods=["POST"]),
    Route("/wishlists/{item_id:int}/delete", wishlists_delete, methods=["POST"]),
    Route("/cart", cart),
    Route("/cart/new", cart_new),
    Route("/cart/new", cart_create, methods=["POST"]),
    Route("/cart/budget", update_cart_budget, methods=["POST"]),
    Route("/cart/checkout", cart_checkout, methods=["POST"]),
    Route("/cart/{item_id:int}/field", update_cart_field, methods=["POST"]),
    Route("/cart/{item_id:int}/edit", cart_edit),
    Route("/cart/{item_id:int}/edit", cart_update, methods=["POST"]),
    Route("/cart/{item_id:int}/delete", cart_delete, methods=["POST"]),
    Mount("/static", app=StaticFiles(directory=str(STATIC_DIR)), name="static"),
]

app = Starlette(routes=routes)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
