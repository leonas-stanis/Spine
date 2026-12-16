from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from starlette.templating import Jinja2Templates

from env import load_env
from game_titles import format_minutes

BASE_DIR = Path(__file__).resolve().parent
load_env(BASE_DIR / ".env")

DB_PATH = BASE_DIR / "data" / "games.db"
ALIASES_PATH = BASE_DIR / "data" / "manual_aliases.csv"
SOURCE_ALIASES_PATH = BASE_DIR / "data" / "source_aliases.csv"
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

if not DB_PATH.exists():
    raise SystemExit("Database not found. Run: uv run --python 3.14 scripts/import.py")


def _cart_count_context(request):
    try:
        from database import db

        with db() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM cart_items"
            ).fetchone()[0]
        return {"cart_count": int(count)}
    except Exception:
        return {"cart_count": 0}


templates = Jinja2Templates(
    directory=str(TEMPLATES_DIR),
    context_processors=[_cart_count_context],
)

STATUS_LABELS = {
    "unplayed": "Unplayed",
    "playing": "In progress",
    "to_play": "To play",
    "completed": "Completed",
    "dropped": "Dropped",
}
BACKLOG_STATUS_OPTIONS = [
    ("", "All statuses"),
    ("unplayed", "Unplayed"),
    ("playing", "In progress"),
    ("to_play", "To play"),
]
COMPLETED_STATUS_OPTIONS = [
    ("", "All statuses"),
    ("completed", "Completed"),
    ("dropped", "Dropped"),
]
LIST_STATUS_CHOICES = {
    "backlog": [
        ("unplayed", "Unplayed"),
        ("playing", "In progress"),
        ("to_play", "To play"),
    ],
    "completed": [("completed", "Completed"), ("dropped", "Dropped")],
}
LIST_STATUSES = {name: {value for value, _label in choices} for name, choices in LIST_STATUS_CHOICES.items()}
LIST_OPTIONS = [("backlog", "Backlog"), ("completed", "Completed")]
LIST_LABELS = dict(LIST_OPTIONS)
PLATFORM_OPTIONS = [
    ("Steam", "Steam"),
    ("Switch 2", "Switch 2"),
    ("Waitlist", "Waitlist"),
]
DEFAULT_PLATFORMS = [
    "PlayStation 4",
    "Xbox One",
    "PlayStation 5",
    "Xbox Series",
    "Android",
]
DEFAULT_LIBRARY_COLLECTIONS = ["Other"]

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
COMPLETED_SORTS = {
    **BACKLOG_SORTS,
    "rating": "g.rating",
}
LIBRARY_SORTS = {
    "game": "g.sort_title",
    "collection": "lc.name COLLATE NOCASE",
    "system": f"{PLATFORMS_SUBQUERY} COLLATE NOCASE",
    "status": "g.status COLLATE NOCASE",
    "time": "g.time_to_beat_minutes",
}
PURCHASE_SORTS = {
    "title": "p.raw_title COLLATE NOCASE",
    "price": "p.price",
    "store": "s.name COLLATE NOCASE",
    "purchased": "p.purchased_on",
    "time": "g.time_to_beat_minutes",
}
CART_SORTS = {
    "title": "ci.title COLLATE NOCASE",
    "price": "ci.price",
    "platform": "ci.platform_label COLLATE NOCASE",
}
WISHLIST_SORTS = {
    "title": "w.raw_title COLLATE NOCASE",
    "platform": "w.platform_label COLLATE NOCASE",
    "status": "g.status COLLATE NOCASE",
    "price": "price",
    "time": "g.time_to_beat_minutes",
    "added": "w.source_row",
}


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


def format_duration(value: Any) -> str:
    if value is None:
        return "—"
    try:
        minutes = max(0, int(value))
    except (TypeError, ValueError):
        return "—"
    if minutes == 0:
        return "0 minutes"

    minutes_per_year = 365 * 24 * 60
    minutes_per_month = minutes_per_year // 12
    years, remainder = divmod(minutes, minutes_per_year)
    months, remainder = divmod(remainder, minutes_per_month)
    days, remainder = divmod(remainder, 24 * 60)
    hours, minutes = divmod(remainder, 60)

    parts = []
    for amount, unit in (
        (years, "year"),
        (months, "month"),
        (days, "day"),
        (hours, "hour"),
        (minutes, "minute"),
    ):
        if amount:
            parts.append(f"{amount} {unit}{'' if amount == 1 else 's'}")
    return ", ".join(parts)


templates.env.filters["hms"] = format_minutes
templates.env.filters["duration"] = format_duration
templates.env.filters["money"] = format_money
templates.env.filters["date"] = format_date
templates.env.filters["status_label"] = status_label
