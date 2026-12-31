from __future__ import annotations

import csv
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any

from starlette.exceptions import HTTPException

from config import (
    ALIASES_PATH,
    DB_PATH,
    DEFAULT_LIBRARY_COLLECTIONS,
    DEFAULT_PLATFORMS,
    LIST_LABELS,
    LIST_STATUS_CHOICES,
    LIST_STATUSES,
    SOURCE_ALIASES_PATH,
    STATUS_LABELS,
)
from game_titles import (
    canonical_store,
    canonical_system,
    clean_title,
    identity_key,
    make_sort_title,
)
from validation import (
    FormError,
    parse_optional_date,
    parse_optional_duration,
    parse_optional_rating,
    parse_price,
    required_text,
)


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


_status_schema_lock = threading.Lock()


def _ensure_status_schema(connection: sqlite3.Connection) -> None:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'games'"
    ).fetchone()
    if not row or "'to_play'" in (row["sql"] or ""):
        return

    with _status_schema_lock:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'games'"
        ).fetchone()
        if not row or "'to_play'" in (row["sql"] or ""):
            return

        index_sql = [
            item["sql"]
            for item in connection.execute(
                """
                SELECT sql FROM sqlite_master
                WHERE type = 'index' AND tbl_name = 'games' AND sql IS NOT NULL
                """
            )
        ]
        trigger_sql = [
            item["sql"]
            for item in connection.execute(
                """
                SELECT sql FROM sqlite_master
                WHERE type = 'trigger' AND tbl_name = 'games' AND sql IS NOT NULL
                """
            )
        ]

        connection.commit()
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("PRAGMA legacy_alter_table = ON")
        try:
            connection.execute("BEGIN")
            connection.execute("ALTER TABLE games RENAME TO games_old")
            connection.execute(
                """
                CREATE TABLE games (
                    id                   INTEGER PRIMARY KEY,
                    identity_key         TEXT NOT NULL UNIQUE,
                    canonical_title      TEXT NOT NULL,
                    sort_title           TEXT NOT NULL,
                    status               TEXT CHECK (status IN ('unplayed', 'playing', 'to_play', 'completed', 'dropped') OR status IS NULL),
                    status_source        TEXT,
                    list_name            TEXT CHECK (list_name IN ('backlog', 'completed') OR list_name IS NULL),
                    time_to_beat_minutes INTEGER,
                    play_device_id       INTEGER REFERENCES play_devices(id),
                    note                 TEXT,
                    rating               INTEGER,
                    created_at           TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at           TEXT NOT NULL DEFAULT (datetime('now'))
                )
                """
            )
            connection.execute(
                """
                INSERT INTO games (
                    id,
                    identity_key,
                    canonical_title,
                    sort_title,
                    status,
                    status_source,
                    list_name,
                    time_to_beat_minutes,
                    play_device_id,
                    note,
                    rating,
                    created_at,
                    updated_at
                )
                SELECT
                    id,
                    identity_key,
                    canonical_title,
                    sort_title,
                    status,
                    status_source,
                    list_name,
                    time_to_beat_minutes,
                    play_device_id,
                    note,
                    rating,
                    created_at,
                    updated_at
                FROM games_old
                """
            )
            connection.execute("DROP TABLE games_old")
            for sql in index_sql + trigger_sql:
                connection.execute(sql)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.execute("PRAGMA legacy_alter_table = OFF")
            connection.execute("PRAGMA foreign_keys = ON")


def db_connect() -> sqlite3.Connection:
    connection = sqlite3.connect(str(DB_PATH))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(games)")
    }
    if "note" not in columns:
        connection.execute("ALTER TABLE games ADD COLUMN note TEXT")
        connection.commit()
    if "rating" not in columns:
        connection.execute("ALTER TABLE games ADD COLUMN rating INTEGER")
        connection.commit()
    _ensure_status_schema(connection)
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS game_covers (
            game_id      INTEGER PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
            url          TEXT NOT NULL,
            thumb        TEXT,
            width        INTEGER,
            height       INTEGER,
            sgdb_game_id INTEGER,
            source       TEXT,
            steam_app_id INTEGER,
            igdb_game_id INTEGER,
            igdb_slug    TEXT,
            fetched_at   TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    cover_columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(game_covers)")
    }
    if "thumb" not in cover_columns:
        connection.execute("ALTER TABLE game_covers ADD COLUMN thumb TEXT")
    if "sgdb_game_id" not in cover_columns:
        connection.execute("ALTER TABLE game_covers ADD COLUMN sgdb_game_id INTEGER")
    if "source" not in cover_columns:
        connection.execute("ALTER TABLE game_covers ADD COLUMN source TEXT")
    if "steam_app_id" not in cover_columns:
        connection.execute("ALTER TABLE game_covers ADD COLUMN steam_app_id INTEGER")
    if "igdb_game_id" not in cover_columns:
        connection.execute("ALTER TABLE game_covers ADD COLUMN igdb_game_id INTEGER")
    if "igdb_slug" not in cover_columns:
        connection.execute("ALTER TABLE game_covers ADD COLUMN igdb_slug TEXT")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS wishlist_covers (
            wishlist_id INTEGER PRIMARY KEY REFERENCES wishlist_items(id) ON DELETE CASCADE,
            url         TEXT NOT NULL,
            width       INTEGER,
            height      INTEGER,
            fetched_at  TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS wishlist_prices (
            steam_app_id        INTEGER PRIMARY KEY,
            title               TEXT,
            url                 TEXT,
            current_retail      REAL,
            current_keyshops    REAL,
            historical_retail   REAL,
            historical_keyshops REAL,
            steam_price         REAL,
            steam_currency      TEXT,
            currency            TEXT,
            fetched_at          TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    price_columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(wishlist_prices)")
    }
    if "steam_price" not in price_columns:
        connection.execute(
            "ALTER TABLE wishlist_prices ADD COLUMN steam_price REAL"
        )
    if "steam_currency" not in price_columns:
        connection.execute(
            "ALTER TABLE wishlist_prices ADD COLUMN steam_currency TEXT"
        )
    wishlist_columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(wishlist_items)")
    }
    if "steam_app_id" not in wishlist_columns:
        connection.execute("ALTER TABLE wishlist_items ADD COLUMN steam_app_id INTEGER")
    connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_wishlist_items_steam_app
        ON wishlist_items(steam_app_id)
        WHERE steam_app_id IS NOT NULL
        """
    )
    cart_columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(cart_items)")
    }
    if cart_columns and "source" not in cart_columns:
        connection.execute("ALTER TABLE cart_items ADD COLUMN source TEXT")
        connection.execute(
            "UPDATE cart_items SET source = 'manual' WHERE source IS NULL"
        )
        connection.commit()
    connection.execute("INSERT OR IGNORE INTO stores (name) VALUES ('Playsum')")
    for platform_name in DEFAULT_PLATFORMS:
        connection.execute(
            "INSERT OR IGNORE INTO platforms (name) VALUES (?)",
            (platform_name,),
        )
    for collection_name in DEFAULT_LIBRARY_COLLECTIONS:
        connection.execute(
            "INSERT OR IGNORE INTO library_collections (name) VALUES (?)",
            (collection_name,),
        )
    connection.commit()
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


def ensure_game_in_completed(connection: sqlite3.Connection, game_id: int) -> None:
    game = connection.execute("SELECT list_name FROM games WHERE id = ?", (game_id,)).fetchone()
    if game and game["list_name"] == "completed":
        return
    connection.execute(
        """
        UPDATE games
        SET list_name = 'completed', status = 'completed', status_source = 'completed',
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
    has_rating = "rating" in data
    rating = parse_optional_rating(data.get("rating") or "") if has_rating else None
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
                (identity_key, canonical_title, sort_title, status, status_source, list_name, time_to_beat_minutes, play_device_id, rating)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                rating,
            ),
        )
        game_id = int(cursor.lastrowid)
    else:
        if not has_rating:
            current_rating = connection.execute(
                "SELECT rating FROM games WHERE id = ?", (game_id,)
            ).fetchone()
            rating = current_rating["rating"] if current_rating else None
        connection.execute(
            """
            UPDATE games
            SET identity_key = ?, canonical_title = ?, sort_title = ?, status = ?, status_source = ?,
                list_name = ?, time_to_beat_minutes = ?, play_device_id = ?, rating = ?,
                updated_at = datetime('now')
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
                rating,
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
    if platform not in {"Steam", "Switch 2", "Waitlist"}:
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
            INSERT INTO cart_items (title, price, platform_label, source)
            VALUES (?, ?, ?, 'manual')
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
    store_rows = connection.execute(
        """
        SELECT
            COALESCE(s.name, NULLIF(p.store_raw, ''), '—') AS store,
            COUNT(*) AS games,
            COALESCE(SUM(CASE WHEN p.price > 0 THEN 1 ELSE 0 END), 0) AS paid_games,
            COALESCE(SUM(p.price), 0) AS total_spent
        FROM purchases p
        LEFT JOIN stores s ON s.id = p.store_id
        GROUP BY store
        ORDER BY total_spent DESC, store COLLATE NOCASE
        """
    ).fetchall()
    paid_prices = [
        float(row["price"])
        for row in connection.execute(
            "SELECT price FROM purchases WHERE price > 0 ORDER BY price"
        )
    ]
    top_purchases = connection.execute(
        """
        SELECT
            g.canonical_title AS title,
            p.price,
            p.purchased_on,
            COALESCE(s.name, NULLIF(p.store_raw, ''), '—') AS store
        FROM purchases p
        JOIN games g ON g.id = p.game_id
        LEFT JOIN stores s ON s.id = p.store_id
        ORDER BY p.price DESC, p.source_row DESC
        LIMIT 5
        """
    ).fetchall()
    cheapest_paid = connection.execute(
        """
        SELECT
            g.canonical_title AS title,
            p.price,
            p.purchased_on,
            COALESCE(s.name, NULLIF(p.store_raw, ''), '—') AS store
        FROM purchases p
        JOIN games g ON g.id = p.game_id
        LEFT JOIN stores s ON s.id = p.store_id
        WHERE p.price > 0
        ORDER BY p.price ASC, p.source_row DESC
        LIMIT 1
        """
    ).fetchone()
    biggest_day = connection.execute(
        """
        SELECT
            purchased_on,
            COUNT(*) AS games,
            COALESCE(SUM(price), 0) AS total_spent
        FROM purchases
        WHERE purchased_on IS NOT NULL AND purchased_on <> ''
        GROUP BY purchased_on
        ORDER BY total_spent DESC, games DESC
        LIMIT 1
        """
    ).fetchone()
    price_rows = connection.execute(
        """
        SELECT
            CASE
                WHEN price <= 0 THEN 'Free'
                WHEN price < 5 THEN 'Under €5'
                WHEN price < 10 THEN '€5–€10'
                WHEN price < 20 THEN '€10–€20'
                WHEN price < 30 THEN '€20–€30'
                WHEN price < 50 THEN '€30–€50'
                ELSE '€50+'
            END AS label,
            COUNT(*) AS games,
            COALESCE(SUM(price), 0) AS total_spent
        FROM purchases
        GROUP BY label
        ORDER BY MIN(price)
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

    stores = [
        {
            "store": row["store"],
            "games": int(row["games"] or 0),
            "paid_games": int(row["paid_games"] or 0),
            "total_spent": float(row["total_spent"] or 0),
            "average_price": (
                float(row["total_spent"] or 0) / int(row["paid_games"])
                if int(row["paid_games"] or 0)
                else 0.0
            ),
            "share": (
                float(row["total_spent"] or 0) / total_spent * 100
                if total_spent
                else 0.0
            ),
        }
        for row in store_rows
    ]

    price_ranges = [
        {
            "label": row["label"],
            "games": int(row["games"] or 0),
            "total_spent": float(row["total_spent"] or 0),
            "share": (
                int(row["games"] or 0) / int(summary["games"] or 0) * 100
                if summary["games"]
                else 0.0
            ),
        }
        for row in price_rows
    ]

    median_paid_price = 0.0
    if paid_prices:
        middle = len(paid_prices) // 2
        if len(paid_prices) % 2:
            median_paid_price = paid_prices[middle]
        else:
            median_paid_price = (paid_prices[middle - 1] + paid_prices[middle]) / 2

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

    top_year = max(years, key=lambda year: year["total_spent"]) if years else None
    most_expensive = (
        {
            "title": top_purchases[0]["title"],
            "price": float(top_purchases[0]["price"] or 0),
            "purchased_on": top_purchases[0]["purchased_on"],
            "store": top_purchases[0]["store"],
        }
        if top_purchases
        else None
    )
    top_purchase_rows = [
        {
            "title": row["title"],
            "price": float(row["price"] or 0),
            "purchased_on": row["purchased_on"],
            "store": row["store"],
        }
        for row in top_purchases
    ]
    cheapest_paid_row = (
        {
            "title": cheapest_paid["title"],
            "price": float(cheapest_paid["price"] or 0),
            "purchased_on": cheapest_paid["purchased_on"],
            "store": cheapest_paid["store"],
        }
        if cheapest_paid
        else None
    )
    biggest_day_row = (
        {
            "purchased_on": biggest_day["purchased_on"],
            "games": int(biggest_day["games"] or 0),
            "total_spent": float(biggest_day["total_spent"] or 0),
        }
        if biggest_day
        else None
    )

    total_games = int(summary["games"] or 0)
    free_games = int(summary["free_games"] or 0)

    return {
        "total_spent": total_spent,
        "steamdb_lowest": steamdb_lowest,
        "highest_price": highest_price,
        "amount_saved": amount_saved,
        "percentage_saved": percentage_saved,
        "games": total_games,
        "paid_games": paid_games,
        "free_games": free_games,
        "free_share": free_games / total_games * 100 if total_games else 0.0,
        "median_paid_price": median_paid_price,
        "average_game_price": total_spent / paid_games if paid_games else 0.0,
        "average_per_year": total_spent / len(years) if years else 0.0,
        "average_per_month": total_spent / month_count if month_count else 0.0,
        "average_per_day": total_spent / days_span,
        "average_games_per_year": total_games / len(years) if years else 0.0,
        "average_games_per_month": total_games / month_count if month_count else 0.0,
        "years": years,
        "stores": stores,
        "price_ranges": price_ranges,
        "most_expensive": most_expensive,
        "cheapest_paid": cheapest_paid_row,
        "biggest_day": biggest_day_row,
        "top_year": top_year,
        "top_purchases": top_purchase_rows,
    }

def game_list_statistics(
    connection: sqlite3.Connection,
    list_name: str,
) -> dict[str, Any]:
    params = (list_name,)
    summary = connection.execute(
        """
        SELECT
            COUNT(*) AS games,
            COALESCE(SUM(CASE WHEN status = 'unplayed' THEN 1 ELSE 0 END), 0) AS unplayed,
            COALESCE(SUM(CASE WHEN status = 'playing' THEN 1 ELSE 0 END), 0) AS playing,
            COALESCE(SUM(CASE WHEN time_to_beat_minutes IS NOT NULL THEN 1 ELSE 0 END), 0) AS with_time,
            COALESCE(SUM(time_to_beat_minutes), 0) AS total_minutes,
            COALESCE(AVG(time_to_beat_minutes), 0) AS average_minutes,
            MIN(time_to_beat_minutes) AS shortest_minutes,
            MAX(time_to_beat_minutes) AS longest_minutes
        FROM games
        WHERE list_name = ?
        """,
        params,
    ).fetchone()

    status_rows = connection.execute(
        """
        SELECT
            status,
            COUNT(*) AS games,
            COALESCE(SUM(time_to_beat_minutes), 0) AS total_minutes,
            COALESCE(AVG(time_to_beat_minutes), 0) AS average_minutes
        FROM games
        WHERE list_name = ?
        GROUP BY status
        ORDER BY status
        """,
        params,
    ).fetchall()
    system_rows = connection.execute(
        """
        SELECT
            system,
            COUNT(*) AS games,
            COALESCE(SUM(time_to_beat_minutes), 0) AS total_minutes
        FROM (
            SELECT DISTINCT
                g.id,
                g.time_to_beat_minutes,
                COALESCE(p.name, '—') AS system
            FROM games g
            LEFT JOIN game_platforms gp ON gp.game_id = g.id
            LEFT JOIN platforms p ON p.id = gp.platform_id
            WHERE g.list_name = ?
        )
        GROUP BY system
        ORDER BY games DESC, system COLLATE NOCASE
        """,
        params,
    ).fetchall()
    device_rows = connection.execute(
        """
        SELECT
            COALESCE(pd.name, '—') AS play_device,
            COUNT(*) AS games,
            COALESCE(SUM(g.time_to_beat_minutes), 0) AS total_minutes
        FROM games g
        LEFT JOIN play_devices pd ON pd.id = g.play_device_id
        WHERE g.list_name = ?
        GROUP BY pd.id, pd.name
        ORDER BY games DESC, play_device COLLATE NOCASE
        """,
        params,
    ).fetchall()
    longest_rows = connection.execute(
        """
        SELECT id, canonical_title, status, time_to_beat_minutes
        FROM games
        WHERE list_name = ? AND time_to_beat_minutes IS NOT NULL
        ORDER BY time_to_beat_minutes DESC, sort_title
        LIMIT 5
        """,
        params,
    ).fetchall()

    games = int(summary["games"] or 0)

    def share(count: int) -> float:
        return count / games * 100 if games else 0.0

    statuses = []
    for row in status_rows:
        count = int(row["games"] or 0)
        statuses.append(
            {
                "status": row["status"],
                "games": count,
                "share": share(count),
                "total_minutes": int(row["total_minutes"] or 0),
                "average_minutes": round(float(row["average_minutes"] or 0)),
            }
        )

    systems = []
    for row in system_rows:
        count = int(row["games"] or 0)
        systems.append(
            {
                "system": row["system"],
                "games": count,
                "share": share(count),
                "total_minutes": int(row["total_minutes"] or 0),
            }
        )

    play_devices = []
    for row in device_rows:
        count = int(row["games"] or 0)
        play_devices.append(
            {
                "play_device": row["play_device"],
                "games": count,
                "share": share(count),
                "total_minutes": int(row["total_minutes"] or 0),
            }
        )

    return {
        "games": games,
        "unplayed": int(summary["unplayed"] or 0),
        "playing": int(summary["playing"] or 0),
        "with_time": int(summary["with_time"] or 0),
        "missing_time": games - int(summary["with_time"] or 0),
        "total_minutes": int(summary["total_minutes"] or 0),
        "average_minutes": round(float(summary["average_minutes"] or 0)),
        "shortest_minutes": summary["shortest_minutes"],
        "longest_minutes": summary["longest_minutes"],
        "statuses": statuses,
        "systems": systems,
        "play_devices": play_devices,
        "longest_games": [
            {
                "id": row["id"],
                "title": row["canonical_title"],
                "status": row["status"],
                "minutes": int(row["time_to_beat_minutes"] or 0),
            }
            for row in longest_rows
        ],
    }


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
