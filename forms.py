from __future__ import annotations

import sqlite3
from typing import Any

from config import LIST_LABELS, LIST_OPTIONS, LIST_STATUS_CHOICES, PLATFORM_OPTIONS
from database import game_titles, store_names
from game_titles import format_minutes
from validation import format_rating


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
            "rating": format_rating(game["rating"]),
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
            "rating": "",
        }
        verb = "Add"
    defaults.update({key: value for key, value in values.items() if value is not None})
    if defaults["list_name"] not in LIST_STATUS_CHOICES:
        defaults["list_name"] = list_name

    hltb_url = f"/games/{game['id']}/hltb" if game is not None else ""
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
            "hltb_url": hltb_url,
        },
    ]
    if defaults["list_name"] == "completed":
        fields.append(
            {
                "name": "rating",
                "label": "Rating",
                "type": "select",
                "value": defaults["rating"],
                "options": [("", "No rating")]
                + [
                    (f"{n / 2:g}", f"{n / 2:g} / 5")
                    for n in range(1, 11)
                ],
            }
        )
    devices = [row["name"] for row in connection.execute("SELECT name FROM play_devices ORDER BY name")]
    platforms = [row["name"] for row in connection.execute("SELECT name FROM platforms ORDER BY name")]
    return {
        "form_title": f"{verb} {LIST_LABELS[list_name]} Game",
        "fields": fields,
        "datalists": {"play-devices": devices, "platforms": platforms},
        "active_tab": list_name,
        "cancel_url": f"/{list_name}",
        "game_id": game["id"] if game is not None else "",
        "art_title": game["canonical_title"] if game is not None else "",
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


def wishlist_add_titles_form_context(
    connection: sqlite3.Connection,
    *,
    values: dict[str, str] | None = None,
) -> dict[str, Any]:
    values = values or {}
    selected_platform = values.get("platform", "") or "Steam"
    queued_titles = [
        line.strip()
        for line in values.get("titles", "").splitlines()
        if line.strip()
    ]
    return {
        "form_title": "Add wishlist titles",
        "platform_options": PLATFORM_OPTIONS,
        "selected_platform": selected_platform,
        "queued_titles": queued_titles,
        "game_titles": game_titles(connection),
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


def add_from_library_form_context(
    connection: sqlite3.Connection,
    *,
    list_name: str = "backlog",
    active_tab: str = "backlog",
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
        "active_tab": active_tab,
        "cancel_url": f"/{list_name}",
    }


def add_title_form_context(
    connection: sqlite3.Connection,
    *,
    values: dict[str, str] | None = None,
) -> dict[str, Any]:
    values = values or {}
    systems = [("", "Choose system")] + platform_choices(connection)
    collections = [
        row["name"]
        for row in connection.execute(
            "SELECT name FROM library_collections ORDER BY id"
        )
    ]
    selected_collection = values.get("collection", "") or "Emulation"
    if selected_collection not in collections:
        collections.append(selected_collection)
    queued_titles = [
        line.strip()
        for line in values.get("titles", "").splitlines()
        if line.strip()
    ]
    return {
        "form_title": "Add title",
        "systems": systems,
        "collections": collections,
        "selected_system": values.get("system", ""),
        "selected_collection": selected_collection,
        "queued_titles": queued_titles,
        "active_tab": "libraries",
        "cancel_url": "/libraries",
    }
