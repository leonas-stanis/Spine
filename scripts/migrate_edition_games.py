#!/usr/bin/env python3
"""Split games that were merged with a later edition.

Older title normalization stripped marks such as "remastered" or "definitive
edition", so an original and its later edition shared one games row and
therefore one cover. The current identity rules keep those tokens, so this
one-off migration splits the existing rows. Unrelated manual merges are left
alone, and cover art is copied to the new row so each edition can be changed
independently afterwards.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import DB_PATH
from database import resolve_title
from game_titles import clean_title, identity_key, make_sort_title

MANAGED_SOURCES = {"backlog", "completed"}
SPLIT_SUFFIXES = (" remastered", " definitive edition")


def display_score(title: str, source: str) -> int:
    score = 0
    if source in MANAGED_SOURCES:
        score += 10
    elif source == "purchases":
        score += 4
    elif source.startswith("library:"):
        score += 2
    elif source == "wishlist":
        score += 1
    letters = [char for char in title if char.isalpha()]
    if letters and any(char.islower() for char in letters):
        score += 6
    elif len(title) > 6:
        score -= 8
    if "(OLD)" in title.upper():
        score -= 6
    return score


def choose_canonical(entries: list[tuple[str, str]]) -> str:
    return max(
        entries,
        key=lambda item: (display_score(item[0], item[1]), len(item[0]), item[0]),
    )[0]


def resolved_key(raw_title: str, source: str | None) -> str:
    return identity_key(resolve_title(raw_title, source))


def collect_entries(connection: sqlite3.Connection, game_id: int) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for row in connection.execute(
        "SELECT raw_title, source FROM title_aliases WHERE game_id = ?",
        (game_id,),
    ):
        title = clean_title(row["raw_title"])
        if title:
            entries.append((title, row["source"]))
    for row in connection.execute(
        """
        SELECT li.raw_title, lc.name AS collection
        FROM library_items li
        JOIN library_collections lc ON lc.id = li.collection_id
        WHERE li.game_id = ?
        """,
        (game_id,),
    ):
        title = clean_title(row["raw_title"])
        if title:
            entries.append((title, f"library:{row['collection']}"))
    for row in connection.execute(
        "SELECT raw_title FROM purchases WHERE game_id = ?",
        (game_id,),
    ):
        title = clean_title(row["raw_title"])
        if title:
            entries.append((title, "purchases"))
    for row in connection.execute(
        "SELECT raw_title FROM wishlist_items WHERE game_id = ?",
        (game_id,),
    ):
        title = clean_title(row["raw_title"])
        if title:
            entries.append((title, "wishlist"))
    return entries


def split_edition(
    connection: sqlite3.Connection,
    game: sqlite3.Row,
    entries: list[tuple[str, str]],
) -> str | None:
    game_id = int(game["id"])
    old_key = game["identity_key"]
    grouped: dict[str, list[tuple[str, str]]] = {}
    for title, source in entries:
        key = resolved_key(title, source)
        if key:
            grouped.setdefault(key, []).append((title, source))

    if len(grouped) != 2:
        return None

    keys = list(grouped)
    edition_key = next(
        (
            key
            for key in keys
            if any(
                key.endswith(suffix) and key[: -len(suffix)].strip() in grouped
                for suffix in SPLIT_SUFFIXES
            )
        ),
        None,
    )
    if not edition_key:
        return None
    suffix = next(suffix for suffix in SPLIT_SUFFIXES if edition_key.endswith(suffix))
    base_key = edition_key[: -len(suffix)].strip()
    if base_key not in grouped:
        return None

    base_entries = grouped[base_key]
    edition_entries = grouped[edition_key]
    base_managed = any(source in MANAGED_SOURCES for _, source in base_entries)
    edition_managed = any(source in MANAGED_SOURCES for _, source in edition_entries)

    kept_key = old_key if old_key in grouped else base_key
    new_key = edition_key if kept_key == base_key else base_key
    if connection.execute(
        "SELECT 1 FROM games WHERE identity_key = ?", (new_key,)
    ).fetchone():
        return None
    kept_entries = grouped[kept_key]
    new_entries = grouped[new_key]
    kept_id = game_id

    managed_fields = (
        game["status"],
        game["status_source"],
        game["list_name"],
        game["time_to_beat_minutes"],
        game["play_device_id"],
    )
    kept_managed = base_managed if kept_key == base_key else edition_managed
    new_managed = edition_managed if new_key == edition_key else base_managed

    new_canonical = choose_canonical(new_entries)
    cursor = connection.execute(
        """
        INSERT INTO games
            (identity_key, canonical_title, sort_title, status, status_source,
             list_name, time_to_beat_minutes, play_device_id, note)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            new_key,
            new_canonical,
            make_sort_title(new_canonical),
            managed_fields[0] if new_managed else None,
            managed_fields[1] if new_managed else None,
            managed_fields[2] if new_managed else None,
            managed_fields[3] if new_managed else None,
            managed_fields[4] if new_managed else None,
            game["note"],
        ),
    )
    new_id = int(cursor.lastrowid)

    kept_canonical = choose_canonical(kept_entries)
    connection.execute(
        """
        UPDATE games
        SET identity_key = ?, canonical_title = ?, sort_title = ?,
            status = ?, status_source = ?, list_name = ?,
            time_to_beat_minutes = ?, play_device_id = ?,
            updated_at = datetime('now')
        WHERE id = ?
        """,
        (
            kept_key,
            kept_canonical,
            make_sort_title(kept_canonical),
            managed_fields[0] if kept_managed else None,
            managed_fields[1] if kept_managed else None,
            managed_fields[2] if kept_managed else None,
            managed_fields[3] if kept_managed else None,
            managed_fields[4] if kept_managed else None,
            kept_id,
        ),
    )

    targets = {kept_key: kept_id, new_key: new_id}
    for row in connection.execute(
        "SELECT id, raw_title, source FROM title_aliases WHERE game_id = ?",
        (game_id,),
    ).fetchall():
        key = resolved_key(row["raw_title"], row["source"])
        target_id = targets.get(key)
        if target_id is None:
            continue
        connection.execute(
            "UPDATE title_aliases SET game_id = ?, identity_key = ? WHERE id = ?",
            (target_id, key, row["id"]),
        )

    for row in connection.execute(
        """
        SELECT li.id, li.raw_title, lc.name AS collection
        FROM library_items li
        JOIN library_collections lc ON lc.id = li.collection_id
        WHERE li.game_id = ?
        """,
        (game_id,),
    ).fetchall():
        key = resolved_key(row["raw_title"], f"library:{row['collection']}")
        target_id = targets.get(key)
        if target_id is not None:
            connection.execute(
                "UPDATE library_items SET game_id = ? WHERE id = ?",
                (target_id, row["id"]),
            )

    for table in ("purchases", "wishlist_items"):
        for row in connection.execute(
            f"SELECT id, raw_title FROM {table} WHERE game_id = ?",
            (game_id,),
        ).fetchall():
            key = resolved_key(row["raw_title"], table)
            target_id = targets.get(key)
            if target_id is not None:
                connection.execute(
                    f"UPDATE {table} SET game_id = ? WHERE id = ?",
                    (target_id, row["id"]),
                )

    if kept_managed:
        if new_managed:
            connection.execute(
                """
                INSERT OR IGNORE INTO game_platforms (game_id, platform_id)
                SELECT ?, platform_id FROM game_platforms WHERE game_id = ?
                """,
                (new_id, kept_id),
            )
    elif new_managed:
        connection.execute(
            "UPDATE game_platforms SET game_id = ? WHERE game_id = ?",
            (new_id, kept_id),
        )

    restore_missing_library_items(connection, targets)
    ensure_steam_library_platforms(connection, targets)

    connection.execute(
        """
        INSERT INTO game_covers
            (game_id, url, thumb, width, height, sgdb_game_id, source,
             steam_app_id, igdb_game_id, igdb_slug, fetched_at)
        SELECT ?, url, thumb, width, height, sgdb_game_id, source,
               steam_app_id, igdb_game_id, igdb_slug, fetched_at
        FROM game_covers
        WHERE game_id = ?
        """,
        (new_id, kept_id),
    )

    return f"{game['canonical_title']!r} -> {kept_canonical!r} + {new_canonical!r}"


def restore_missing_library_items(
    connection: sqlite3.Connection,
    targets: dict[str, int],
) -> None:
    placeholders = ",".join("?" for _ in targets)
    for row in connection.execute(
        f"SELECT game_id, raw_title, source FROM title_aliases "
        f"WHERE game_id IN ({placeholders})",
        tuple(targets.values()),
    ).fetchall():
        source = row["source"] or ""
        if not source.startswith("library:"):
            continue
        key = resolved_key(row["raw_title"], source)
        target_id = targets.get(key)
        if target_id is None:
            continue
        collection = source[len("library:") :]
        collection_row = connection.execute(
            "SELECT id FROM library_collections WHERE name = ?", (collection,)
        ).fetchone()
        if not collection_row:
            continue
        exists = connection.execute(
            "SELECT 1 FROM library_items WHERE game_id = ? AND collection_id = ?",
            (target_id, collection_row["id"]),
        ).fetchone()
        if exists:
            continue
        connection.execute(
            """
            INSERT INTO library_items (game_id, collection_id, raw_title, source_row)
            VALUES (?, ?, ?, NULL)
            """,
            (target_id, collection_row["id"], row["raw_title"]),
        )


def ensure_steam_library_platforms(
    connection: sqlite3.Connection,
    targets: dict[str, int],
) -> None:
    steam_row = connection.execute(
        "SELECT id FROM platforms WHERE lower(name) = 'steam' ORDER BY id LIMIT 1"
    ).fetchone()
    if not steam_row:
        return
    for target_id in set(targets.values()):
        in_steam_library = connection.execute(
            """
            SELECT 1 FROM library_items li
            JOIN library_collections lc ON lc.id = li.collection_id
            WHERE li.game_id = ? AND lc.name = 'PC - Steam'
            LIMIT 1
            """,
            (target_id,),
        ).fetchone()
        if not in_steam_library:
            continue
        connection.execute(
            "INSERT OR IGNORE INTO game_platforms (game_id, platform_id) VALUES (?, ?)",
            (target_id, steam_row["id"]),
        )


def update_single_key(connection: sqlite3.Connection, game: sqlite3.Row) -> str | None:
    entries = collect_entries(connection, int(game["id"]))
    keys = {resolved_key(title, source) for title, source in entries}
    keys.discard("")
    if len(keys) != 1:
        return None
    key = next(iter(keys))
    if key == game["identity_key"]:
        return None
    if connection.execute(
        "SELECT 1 FROM games WHERE identity_key = ? AND id <> ?",
        (key, game["id"]),
    ).fetchone():
        return None
    connection.execute(
        "UPDATE games SET identity_key = ?, updated_at = datetime('now') WHERE id = ?",
        (key, game["id"]),
    )
    connection.execute(
        "UPDATE title_aliases SET identity_key = ? WHERE game_id = ?",
        (key, game["id"]),
    )
    return f"{game['canonical_title']!r} key {game['identity_key']!r} -> {key!r}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DB_PATH)
    args = parser.parse_args()
    if not args.db.exists():
        raise SystemExit(f"Missing database: {args.db}")

    connection = sqlite3.connect(str(args.db))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    changes: list[str] = []
    try:
        connection.execute("BEGIN")
        for game in connection.execute(
            "SELECT * FROM games ORDER BY id"
        ).fetchall():
            entries = collect_entries(connection, int(game["id"]))
            result = split_edition(connection, game, entries)
            if result is None:
                result = update_single_key(connection, game)
            if result:
                changes.append(result)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    print(f"Database: {args.db}")
    if not changes:
        print("Nothing to migrate.")
        return 0
    for change in changes:
        print(f"  {change}")
    print(f"Updated {len(changes)} game(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
