from __future__ import annotations

import asyncio
import os
from collections import Counter
from urllib.parse import urlencode, urlsplit

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from config import PLATFORM_OPTIONS, WISHLIST_SORTS, templates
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
    GGDEALS_REGIONS,
    IntegrationError,
    fetch_game_grid_options,
    fetch_ggdeals_prices,
    fetch_grid,
    fetch_grid_options,
    fetch_igdb_cover,
    fetch_sgdb_games,
    fetch_steam_capsule,
    fetch_steam_capsule_by_appid,
    fetch_steam_prices,
    fetch_steam_store_items,
    fetch_steam_wishlist,
)
from progress import create_job, finish_job, spawn, update_job
from validation import FormError
from web import (
    build_sort_links,
    is_ajax,
    parse_sort,
    read_form,
    render_form,
    safe_return_to,
)


_GGDEALS_SYMBOLS = {
    "AUD": "A$",
    "BGN": "\u043b\u0432",
    "BRL": "R$",
    "CAD": "C$",
    "CHF": "CHF",
    "CZK": "K\u010d",
    "DKK": "kr",
    "EUR": "\u20ac",
    "GBP": "\u00a3",
    "HUF": "Ft",
    "NOK": "kr",
    "PLN": "z\u0142",
    "RON": "lei",
    "SEK": "kr",
    "USD": "$",
}
_GGDEALS_SUFFIX = {"BGN", "CHF", "CZK", "DKK", "HUF", "NOK", "PLN", "RON", "SEK"}


def _format_price(value: float | None, currency: str) -> str:
    if value is None:
        return ""
    code = (currency or "").upper()
    symbol = _GGDEALS_SYMBOLS.get(code)
    if not symbol:
        return f"{value:,.2f} {code}".strip()
    if code in _GGDEALS_SUFFIX:
        return f"{value:,.2f} {symbol}"
    return f"{symbol}{value:,.2f}"


def _wishlist_price_summary(row) -> dict | None:
    steam = row["steam_price"]
    steam_currency = (row["steam_currency"] or "").upper()
    retail = row["current_retail"]
    keyshop = row["current_keyshops"]
    gg_currency = (row["currency"] or "").upper()

    options = []
    if steam is not None:
        options.append(("steam", steam, steam_currency))
    if retail is not None:
        options.append(("retail", retail, gg_currency))
    if keyshop is not None:
        options.append(("keyshop", keyshop, gg_currency))
    if not options:
        return None

    currency = gg_currency or steam_currency
    comparable = [
        option for option in options if not option[2] or option[2] == currency
    ]
    if not comparable:
        currency = options[0][2]
        comparable = [
            option for option in options if not option[2] or option[2] == currency
        ]

    kind, best, _ = min(comparable, key=lambda item: item[1])
    parts = []
    if steam is not None:
        parts.append(f"Steam {_format_price(steam, steam_currency)}")
    if retail is not None:
        parts.append(f"Retail {_format_price(retail, gg_currency)}")
    if keyshop is not None:
        parts.append(f"Keyshop {_format_price(keyshop, gg_currency)}")
    if row["historical_retail"] is not None:
        parts.append(
            f"Low retail {_format_price(row['historical_retail'], gg_currency)}"
        )
    if row["historical_keyshops"] is not None:
        parts.append(
            f"Low keyshop {_format_price(row['historical_keyshops'], gg_currency)}"
        )

    app_id = row["steam_app_id"]
    url = row["price_url"] or ""
    if kind == "steam" and app_id:
        url = f"https://store.steampowered.com/app/{app_id}/"
    elif not url:
        url = "https://gg.deals/"

    display = "Free" if best == 0 else _format_price(best, currency)
    return {
        "display": display,
        "value": float(best),
        "is_keyshop": kind == "keyshop",
        "is_steam": kind == "steam",
        "source": kind,
        "url": url,
        "tooltip": " | ".join(parts) or "Price data",
        "currency": currency,
    }


def _wishlist_price_detail(row) -> dict:
    steam_currency = (row["steam_currency"] or "").upper()
    gg_currency = (row["currency"] or "").upper()
    app_id = row["steam_app_id"]
    return {
        "summary": _wishlist_price_summary(row),
        "steam": _format_price(row["steam_price"], steam_currency),
        "retail": _format_price(row["current_retail"], gg_currency),
        "keyshop": _format_price(row["current_keyshops"], gg_currency),
        "low_retail": _format_price(row["historical_retail"], gg_currency),
        "low_keyshop": _format_price(row["historical_keyshops"], gg_currency),
        "steam_url": (
            f"https://store.steampowered.com/app/{app_id}/" if app_id else ""
        ),
        "gg_url": row["price_url"] or "",
        "updated": _short_timestamp(row["price_fetched_at"]),
        "currency": row["currency"] or row["steam_currency"] or "",
        "has_steam": row["steam_price"] is not None,
        "has_ggdeals": any(
            row[key] is not None
            for key in (
                "current_retail",
                "current_keyshops",
                "historical_retail",
                "historical_keyshops",
            )
        ),
    }


def _short_timestamp(value: str | None) -> str:
    if not value:
        return ""
    return value[:16]


def wishlist_statistics(rows: list[dict]) -> dict:
    priced = [row for row in rows if row.get("price")]
    unpriced_items = len(rows) - len(priced)
    free_items = sum(1 for row in priced if row["price"]["value"] <= 0)

    currency_counts = Counter(
        row["price"]["currency"].upper()
        for row in priced
        if (row["price"].get("currency") or "").strip()
    )
    currency = currency_counts.most_common(1)[0][0] if currency_counts else "EUR"

    def in_currency(row: dict) -> bool:
        code = (row["price"].get("currency") or "").strip()
        return not code or code.upper() == currency

    value_rows = [row for row in priced if in_currency(row)]
    values = [float(row["price"]["value"]) for row in value_rows]
    total_value = sum(values)
    average_price = total_value / len(values) if values else 0.0

    ordered = sorted(values)
    if not ordered:
        median_price = 0.0
    elif len(ordered) % 2:
        median_price = ordered[len(ordered) // 2]
    else:
        middle = len(ordered) // 2
        median_price = (ordered[middle - 1] + ordered[middle]) / 2

    def item_summary(row: dict) -> dict:
        value = float(row["price"]["value"])
        return {
            "title": row["canonical_title"] or row["raw_title"],
            "platform": row["platform_label"] or "Unassigned",
            "price": value,
            "price_display": _format_price(value, currency),
            "currency": currency,
            "source": row["price"]["source"],
        }

    most_expensive = max(
        (item_summary(row) for row in value_rows),
        key=lambda item: item["price"],
        default=None,
    )
    cheapest_paid = min(
        (item_summary(row) for row in value_rows if row["price"]["value"] > 0),
        key=lambda item: item["price"],
        default=None,
    )

    potential_savings = 0.0
    savings_candidates = []
    at_historical_low = 0
    for row in value_rows:
        lows = [
            float(row[key])
            for key in ("historical_retail", "historical_keyshops")
            if row.get(key) is not None
        ]
        if not lows:
            continue
        low = min(lows)
        current = float(row["price"]["value"])
        if current <= low:
            at_historical_low += 1
            continue
        saving = current - low
        potential_savings += saving
        savings_candidates.append((saving, low, row))

    best_saving_item = None
    if savings_candidates:
        saving, low, row = max(savings_candidates, key=lambda entry: entry[0])
        best_saving_item = {
            **item_summary(row),
            "saving": saving,
            "saving_display": _format_price(saving, currency),
            "low": low,
            "low_display": _format_price(low, currency),
        }

    platform_stats: dict[str, dict] = {}
    for row in rows:
        platform = row["platform_label"] or "Unassigned"
        entry = platform_stats.setdefault(
            platform,
            {
                "platform": platform,
                "item_count": 0,
                "priced": 0,
                "total_value": 0.0,
                "value_items": 0,
            },
        )
        entry["item_count"] += 1
        if not row.get("price"):
            continue
        entry["priced"] += 1
        if in_currency(row):
            entry["total_value"] += float(row["price"]["value"])
            entry["value_items"] += 1

    platforms = []
    for entry in platform_stats.values():
        entry["average_price"] = (
            entry["total_value"] / entry["value_items"] if entry["value_items"] else 0.0
        )
        entry["total_value_display"] = _format_price(entry["total_value"], currency)
        entry["average_price_display"] = _format_price(entry["average_price"], currency)
        entry["share"] = entry["item_count"] / len(rows) * 100 if rows else 0.0
        platforms.append(entry)
    platforms.sort(key=lambda entry: (-entry["item_count"], entry["platform"].casefold()))

    range_definitions = [
        ("Free", None, 0.0),
        ("Under 5", 0.0, 5.0),
        ("5–10", 5.0, 10.0),
        ("10–20", 10.0, 20.0),
        ("20–30", 20.0, 30.0),
        ("30–50", 30.0, 50.0),
        ("50+", 50.0, None),
    ]
    range_buckets = {
        label: {"label": label, "item_count": 0, "total_value": 0.0}
        for label, _low, _high in range_definitions
    }
    for row in value_rows:
        value = float(row["price"]["value"])
        if value <= 0:
            label = "Free"
        elif value < 5:
            label = "Under 5"
        elif value < 10:
            label = "5–10"
        elif value < 20:
            label = "10–20"
        elif value < 30:
            label = "20–30"
        elif value < 50:
            label = "30–50"
        else:
            label = "50+"
        range_buckets[label]["item_count"] += 1
        range_buckets[label]["total_value"] += value

    price_ranges = []
    for label, _low, _high in range_definitions:
        entry = range_buckets[label]
        if not entry["item_count"]:
            continue
        entry["share"] = (
            entry["item_count"] / len(value_rows) * 100 if value_rows else 0.0
        )
        entry["total_value_display"] = _format_price(entry["total_value"], currency)
        price_ranges.append(entry)

    source_labels = {"steam": "Steam", "retail": "Retail", "keyshop": "Keyshop"}
    source_counts: Counter[str] = Counter()
    for row in priced:
        if row["price"]["value"] <= 0:
            source_counts["Free"] += 1
        else:
            source_counts[source_labels.get(row["price"]["source"], "Other")] += 1
    sources = [
        {
            "source": source,
            "item_count": count,
            "share": count / len(priced) * 100 if priced else 0.0,
        }
        for source, count in source_counts.most_common()
    ]

    top_items = sorted(
        (item_summary(row) for row in value_rows),
        key=lambda item: (-item["price"], item["title"].casefold()),
    )[:5]

    latest_update = max(
        (
            row["price_fetched_at"]
            for row in priced
            if row.get("price_fetched_at")
        ),
        default="",
    )

    return {
        "item_count": len(rows),
        "priced_items": len(priced),
        "unpriced_items": unpriced_items,
        "free_items": free_items,
        "linked_items": sum(1 for row in rows if row["game_id"]),
        "steam_linked_items": sum(1 for row in rows if row["steam_app_id"]),
        "currency": currency,
        "other_currency_items": len(priced) - len(value_rows),
        "total_value": total_value,
        "total_value_display": _format_price(total_value, currency),
        "average_price": average_price,
        "average_price_display": _format_price(average_price, currency),
        "median_price": median_price,
        "median_price_display": _format_price(median_price, currency),
        "potential_savings": potential_savings,
        "potential_savings_display": _format_price(potential_savings, currency),
        "savings_share": (
            potential_savings / total_value * 100 if total_value else 0.0
        ),
        "at_historical_low": at_historical_low,
        "most_expensive": most_expensive,
        "cheapest_paid": cheapest_paid,
        "best_saving_item": best_saving_item,
        "latest_update": _short_timestamp(latest_update),
        "platforms": platforms,
        "price_ranges": price_ranges,
        "sources": sources,
        "top_items": top_items,
    }


def wishlists(request: Request):
    q = request.query_params.get("q", "").strip()
    sort, direction = parse_sort(request, WISHLIST_SORTS, "platform", "asc")
    sort_links = build_sort_links(
        "/wishlists",
        {"q": q},
        WISHLIST_SORTS,
        sort,
        direction,
    )

    params: list[str] = []
    search_sql = ""
    if q:
        like = f"%{q}%"
        search_sql = " AND (w.raw_title LIKE ? OR COALESCE(g.canonical_title, '') LIKE ?)"
        params = [like, like]

    select_sql = """
        SELECT
            w.id,
            w.game_id,
            w.raw_title,
            w.platform_label,
            w.steam_app_id,
            w.source_row,
            g.canonical_title,
            g.sort_title,
            g.status,
            g.time_to_beat_minutes,
            COALESCE(wc.url, gc.thumb, gc.url) AS cover_url,
            wp.steam_price,
            wp.steam_currency,
            wp.current_retail,
            wp.current_keyshops,
            wp.historical_retail,
            wp.historical_keyshops,
            wp.currency,
            wp.url AS price_url,
            wp.title AS price_title,
            wp.fetched_at AS price_fetched_at
        FROM wishlist_items w
        LEFT JOIN games g ON g.id = w.game_id
        LEFT JOIN wishlist_covers wc ON wc.wishlist_id = w.id
        LEFT JOIN game_covers gc ON gc.game_id = w.game_id
        LEFT JOIN wishlist_prices wp ON wp.steam_app_id = w.steam_app_id
        WHERE 1 = 1
    """
    order_sql = "ORDER BY w.platform_label, w.raw_title"
    sql = f"{select_sql} {search_sql} {order_sql}"
    stats_sql = f"{select_sql} {order_sql}"
    with db() as connection:
        raw_rows = connection.execute(sql, params).fetchall()
        stats_raw_rows = (
            raw_rows if not q else connection.execute(stats_sql).fetchall()
        )

    def build_rows(source_rows) -> list[dict]:
        built: list[dict] = []
        for raw in source_rows:
            row = dict(raw)
            row["price"] = _wishlist_price_summary(raw)
            built.append(row)
        return built

    rows = build_rows(raw_rows)
    stats_rows = build_rows(stats_raw_rows)
    price_updated = max(
        (
            row["price_fetched_at"]
            for row in rows
            if row["price"] and row["price_fetched_at"]
        ),
        default="",
    )

    def sort_value(row):
        if sort == "price":
            return row["price"]["value"] if row["price"] else None
        if sort == "time":
            return row["time_to_beat_minutes"]
        if sort == "status":
            return row["status"] or None
        if sort == "added":
            return row["source_row"]
        if sort == "platform":
            return (row["platform_label"] or "").casefold()
        return (row["sort_title"] or row["raw_title"] or "").casefold()

    def title_value(row):
        return (row["sort_title"] or row["raw_title"] or "").casefold()

    populated = [row for row in rows if sort_value(row) is not None]
    empty = [row for row in rows if sort_value(row) is None]
    populated.sort(
        key=lambda row: (sort_value(row), title_value(row)),
        reverse=direction == "desc",
    )
    rows = populated + empty

    grouped: dict[str, list] = {}
    for row in rows:
        platform = row["platform_label"] or "Unassigned"
        grouped.setdefault(platform, []).append(row)
    wishlist_groups = []
    for platform, items in grouped.items():
        if platform.casefold() == "steam":
            priced_rows = [row for row in items if row["price"]]
            unpriced_rows = [row for row in items if not row["price"]]
        else:
            priced_rows = items
            unpriced_rows = []
        wishlist_groups.append(
            {
                "platform": platform,
                "rows": items,
                "priced_rows": priced_rows,
                "unpriced_rows": unpriced_rows,
            }
        )

    region = (os.environ.get("GGDEALS_REGION") or "eu").strip().lower()
    if region not in GGDEALS_REGIONS:
        region = "eu"

    price_has_steam = any(row["steam_price"] is not None for row in rows)
    price_has_ggdeals = any(
        row["current_retail"] is not None
        or row["current_keyshops"] is not None
        or row["historical_retail"] is not None
        or row["historical_keyshops"] is not None
        for row in rows
    )

    stats = wishlist_statistics(stats_rows)

    return templates.TemplateResponse(
        request,
        "wishlists.html",
        {
            "request": request,
            "active_tab": "wishlists",
            "rows": rows,
            "wishlist_groups": wishlist_groups,
            "stats": stats,
            "open_stats": request.query_params.get("stats") == "1",
            "q": q,
            "steam_enabled": bool((os.environ.get("STEAM_ID") or "").strip()),
            "steam_notice": (request.query_params.get("steam_notice") or "").strip(),
            "steam_error": (request.query_params.get("steam_error") or "").strip(),
            "ggdeals_region": region,
            "prices_enabled": any(row["steam_app_id"] for row in rows),
            "price_has_steam": price_has_steam,
            "price_has_ggdeals": price_has_ggdeals,
            "show_price_credit": any(row["price"] for row in rows),
            "price_updated": _short_timestamp(price_updated),
            "price_notice": (request.query_params.get("price_notice") or "").strip(),
            "price_error": (request.query_params.get("price_error") or "").strip(),
            "check_notice": (
                request.query_params.get("check_notice")
                or request.query_params.get("waitlist_notice")
                or ""
            ).strip(),
            "sort": sort,
            "dir": direction,
            "sort_links": sort_links,
        },
    )


def wishlist_detail(request: Request):
    if request.query_params.get("modal") != "1":
        return RedirectResponse("/wishlists", status_code=303)

    item_id = request.path_params["item_id"]
    with db() as connection:
        row = connection.execute(
            """
            SELECT
                w.id,
                w.game_id,
                w.raw_title,
                w.platform_label,
                w.steam_app_id,
                g.canonical_title,
                COALESCE(wc.url, gc.thumb, gc.url) AS cover_url,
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
            LEFT JOIN games g ON g.id = w.game_id
            LEFT JOIN wishlist_covers wc ON wc.wishlist_id = w.id
            LEFT JOIN game_covers gc ON gc.game_id = w.game_id
            LEFT JOIN wishlist_prices wp ON wp.steam_app_id = w.steam_app_id
            WHERE w.id = ?
            """,
            (item_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404)

    item = dict(row)
    return templates.TemplateResponse(
        request,
        "wishlist_detail_modal.html",
        {
            "request": request,
            "item": item,
            "price": _wishlist_price_detail(row),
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
    counts = {
        "added": 0,
        "adopted": 0,
        "removed": 0,
        "skipped": 0,
        "waitlisted": 0,
        "moved": 0,
        "returned": 0,
    }
    if not items:
        return counts

    existing = {
        int(row["steam_app_id"]): row
        for row in connection.execute(
            """
            SELECT id, game_id, raw_title, steam_app_id
            FROM wishlist_items
            WHERE steam_app_id IS NOT NULL AND platform_label != 'Waitlist'
            """
        )
    }
    waitlist_by_appid: dict[int, object] = {}
    waitlist_by_key: dict[str, object] = {}
    waitlist_keys: set[str] = set()
    for row in connection.execute(
        """
        SELECT id, steam_app_id, raw_title
        FROM wishlist_items
        WHERE platform_label = 'Waitlist'
        """
    ):
        key = identity_key(row["raw_title"])
        if key:
            waitlist_keys.add(key)
        if row["steam_app_id"] is not None:
            waitlist_by_appid[int(row["steam_app_id"])] = row
        elif key and key not in waitlist_by_key:
            waitlist_by_key[key] = row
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
        if appid in existing:
            continue
        title = str((names.get(appid) or {}).get("name") or "").strip()
        key = identity_key(title) if title else None

        waitlist_row = waitlist_by_appid.get(appid)
        if waitlist_row is None and key:
            candidate = waitlist_by_key.get(key)
            if candidate is not None:
                stored_appid = candidate["steam_app_id"]
                if stored_appid is None or int(stored_appid) == appid:
                    waitlist_row = candidate

        if waitlist_row is not None:
            connection.execute(
                """
                UPDATE wishlist_items
                SET platform_label = 'Steam',
                    steam_app_id = ?,
                    raw_title = COALESCE(NULLIF(?, ''), raw_title)
                WHERE id = ?
                """,
                (appid, title, waitlist_row["id"]),
            )
            if key:
                waitlist_by_key.pop(key, None)
            counts["returned"] += 1
            continue

        if key and key in waitlist_keys:
            counts["waitlisted"] += 1
            continue
        if not title:
            counts["skipped"] += 1
            continue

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
        connection.execute(
            """
            UPDATE wishlist_items
            SET platform_label = 'Waitlist'
            WHERE id = ?
            """,
            (row["id"],),
        )
        counts["moved"] += 1

    return counts


def _steam_url(**params: str) -> str:
    return "/wishlists?" + urlencode(params)


def _price_url(**params: str) -> str:
    return "/wishlists?" + urlencode(params)


def _waitlist_url(**params: str) -> str:
    return "/wishlists?" + urlencode(params)


def _steam_redirect(**params: str) -> RedirectResponse:
    return RedirectResponse(_steam_url(**params), status_code=303)


def _price_redirect(**params: str) -> RedirectResponse:
    return RedirectResponse(_price_url(**params), status_code=303)


def _sync_steam_operation(progress=None) -> str:
    steam_id = (os.environ.get("STEAM_ID") or "").strip()
    if not steam_id:
        return _steam_url(
            steam_error="Set STEAM_ID in .env and restart Spine to sync Steam."
        )

    if progress:
        progress(0, "Fetching Steam wishlist...")
    try:
        wishlist = fetch_steam_wishlist(steam_id)
        items = wishlist.get("items") or []
        if not items:
            return _steam_url(
                steam_error=(
                    "No Steam wishlist items were found. Make sure your Steam "
                    "wishlist is public and not empty."
                )
            )
        if progress:
            progress(
                1, f"Found {len(items)} items; resolving game names..."
            )
        catalog = fetch_steam_store_items([int(item["appid"]) for item in items])
        names = catalog.get("items") or {}
        if progress:
            progress(2, f"Updating {len(items)} wishlist items...")
        with db(write=True) as connection:
            counts = _apply_steam_wishlist(connection, items, names)
        if progress:
            progress(3, "Saving changes...")
    except IntegrationError as exc:
        return _steam_url(steam_error=str(exc))

    message = (
        f"Steam wishlist synced: {counts['added']} new, "
        f"{counts['adopted']} matched"
    )
    if counts["moved"]:
        message += f", {counts['moved']} moved to Waitlist"
    if counts["returned"]:
        message += f", {counts['returned']} moved back to Steam"
    if counts["removed"]:
        message += f", {counts['removed']} removed"
    if counts["skipped"]:
        message += f", {counts['skipped']} skipped"
    if counts["waitlisted"]:
        message += f", {counts['waitlisted']} waitlisted"
    if progress:
        progress(4, "Done")
    return _steam_url(steam_notice=message)


def _sync_steam_job(job_id: str) -> None:
    try:
        url = _sync_steam_operation(
            lambda current, message: update_job(
                job_id, current=current, message=message
            )
        )
        finish_job(job_id, redirect=url)
    except Exception:
        finish_job(job_id, error="Steam sync failed unexpectedly.")


def _check_purchased_operation(platform_label: str) -> str:
    with db(write=True) as connection:
        candidates = connection.execute(
            """
            SELECT w.id, w.game_id, w.raw_title, g.identity_key AS game_key
            FROM wishlist_items w
            LEFT JOIN games g ON g.id = w.game_id
            WHERE w.platform_label = ?
            """,
            (platform_label,),
        ).fetchall()
        if not candidates:
            return _waitlist_url(
                check_notice=f"No {platform_label} wishlist items to check."
            )

        purchase_game_ids = {
            int(row["game_id"])
            for row in connection.execute(
                "SELECT DISTINCT game_id FROM purchases"
            )
        }
        purchase_keys: set[str] = set()
        for row in connection.execute(
            """
            SELECT p.raw_title, g.identity_key AS game_key
            FROM purchases p
            JOIN games g ON g.id = p.game_id
            """
        ):
            key = identity_key(row["raw_title"])
            if key:
                purchase_keys.add(key)
            if row["game_key"]:
                purchase_keys.add(str(row["game_key"]))

        removed = 0
        for row in candidates:
            matched = (
                row["game_id"] is not None
                and int(row["game_id"]) in purchase_game_ids
            )
            if not matched:
                item_key = row["game_key"] or identity_key(row["raw_title"])
                matched = bool(item_key and item_key in purchase_keys)
            if not matched:
                continue
            connection.execute(
                "DELETE FROM wishlist_items WHERE id = ?", (row["id"],)
            )
            if row["game_id"]:
                cleanup_game_if_orphan(connection, int(row["game_id"]))
            removed += 1

    if removed:
        suffix = "" if removed == 1 else "s"
        return _waitlist_url(
            check_notice=f"Removed {removed} purchased game{suffix} from {platform_label}."
        )
    return _waitlist_url(
        check_notice=f"No {platform_label} games found in purchases."
    )


async def wishlists_check_waitlist(request: Request):
    url = await asyncio.to_thread(_check_purchased_operation, "Waitlist")
    return RedirectResponse(url, status_code=303)


async def wishlists_check_steam(request: Request):
    url = await asyncio.to_thread(_check_purchased_operation, "Steam")
    return RedirectResponse(url, status_code=303)


async def wishlists_sync_steam(request: Request):
    if is_ajax(request):
        job = create_job(
            "Sync Steam", total=4, message="Starting Steam sync..."
        )
        spawn(asyncio.to_thread(_sync_steam_job, job.id))
        return JSONResponse({"job_id": job.id})
    url = await asyncio.to_thread(_sync_steam_operation)
    return RedirectResponse(url, status_code=303)


def _refresh_prices_operation(progress=None) -> str:
    region = (os.environ.get("GGDEALS_REGION") or "eu").strip().lower()
    if region not in GGDEALS_REGIONS:
        region = "eu"

    with db() as connection:
        rows = connection.execute(
            """
            SELECT
                w.steam_app_id,
                MAX(wp.fetched_at) AS fetched_at
            FROM wishlist_items w
            LEFT JOIN wishlist_prices wp ON wp.steam_app_id = w.steam_app_id
            WHERE w.steam_app_id IS NOT NULL
            GROUP BY w.steam_app_id
            ORDER BY fetched_at IS NOT NULL, fetched_at, w.steam_app_id
            """
        ).fetchall()
    app_ids = [int(row["steam_app_id"]) for row in rows]
    if not app_ids:
        return _price_url(
            price_error="No Steam-linked wishlist items. Run Sync Steam first."
        )

    batch = app_ids[:100]
    api_key = (os.environ.get("GGDEALS_API_KEY") or "").strip()
    steam_result = None
    gg_result = None
    errors: list[str] = []

    if progress:
        progress(0, f"Fetching Steam prices for {len(batch)} items...")
    try:
        steam_result = fetch_steam_prices(batch, region=region)
    except IntegrationError as exc:
        errors.append(f"Steam: {exc}")

    if progress:
        if api_key:
            progress(1, "Fetching GG.deals prices...")
        else:
            progress(1, "Skipping GG.deals (no API key)...")
    if api_key:
        try:
            gg_result = fetch_ggdeals_prices(batch, region=region, key=api_key)
        except IntegrationError as exc:
            errors.append(f"GG.deals: {exc}")

    if steam_result is None and gg_result is None:
        return _price_url(
            price_error="; ".join(errors) or "Could not fetch prices."
        )

    if progress:
        progress(2, "Saving prices...")
    steam_items = (steam_result or {}).get("items") or {}
    gg_items = (gg_result or {}).get("items") or {}
    with db(write=True) as connection:
        for app_id in batch:
            if steam_result is not None:
                steam_item = steam_items.get(app_id) or {}
                connection.execute(
                    """
                    INSERT INTO wishlist_prices
                        (steam_app_id, steam_price, steam_currency, fetched_at)
                    VALUES (?, ?, ?, datetime('now'))
                    ON CONFLICT(steam_app_id) DO UPDATE SET
                        steam_price = excluded.steam_price,
                        steam_currency = excluded.steam_currency,
                        fetched_at = datetime('now')
                    """,
                    (
                        app_id,
                        steam_item.get("price"),
                        steam_item.get("currency")
                        or steam_result.get("currency"),
                    ),
                )
            if gg_result is None:
                continue
            gg_item = gg_items.get(app_id)
            if gg_item:
                connection.execute(
                    """
                    INSERT INTO wishlist_prices
                        (steam_app_id, title, url, current_retail,
                         current_keyshops, historical_retail,
                         historical_keyshops, currency, fetched_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                    ON CONFLICT(steam_app_id) DO UPDATE SET
                        title = excluded.title,
                        url = excluded.url,
                        current_retail = excluded.current_retail,
                        current_keyshops = excluded.current_keyshops,
                        historical_retail = excluded.historical_retail,
                        historical_keyshops = excluded.historical_keyshops,
                        currency = excluded.currency,
                        fetched_at = datetime('now')
                    """,
                    (
                        app_id,
                        gg_item.get("title") or None,
                        gg_item.get("url") or None,
                        gg_item.get("current_retail"),
                        gg_item.get("current_keyshops"),
                        gg_item.get("historical_retail"),
                        gg_item.get("historical_keyshops"),
                        gg_item.get("currency") or None,
                    ),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO wishlist_prices (steam_app_id, fetched_at)
                    VALUES (?, datetime('now'))
                    ON CONFLICT(steam_app_id) DO UPDATE SET
                        title = NULL,
                        url = NULL,
                        current_retail = NULL,
                        current_keyshops = NULL,
                        historical_retail = NULL,
                        historical_keyshops = NULL,
                        currency = NULL,
                        fetched_at = datetime('now')
                    """,
                    (app_id,),
                )

    steam_count = len(steam_items) if steam_result is not None else 0
    gg_count = len(gg_items) if gg_result is not None else 0
    parts = []
    if steam_result is not None:
        parts.append(f"{steam_count} Steam prices")
    if gg_result is not None:
        parts.append(f"{gg_count} GG.deals prices")
    message = "Updated " + " and ".join(parts) if parts else "No prices updated"
    if not api_key:
        message += ". Set GGDEALS_API_KEY for retail/keyshop prices."
    if gg_result is not None:
        missing_gg = len(gg_result.get("missing") or [])
        if missing_gg:
            message += f" ({missing_gg} not on GG.deals)"
    remaining = len(app_ids) - len(batch)
    if remaining > 0:
        message += (
            f". {remaining} more queued; refresh again for the next batch."
        )
    if progress:
        progress(3, "Done")
    if errors:
        return _price_url(price_error="; ".join(errors) + ". " + message)
    return _price_url(price_notice=message)


def _refresh_prices_job(job_id: str) -> None:
    try:
        url = _refresh_prices_operation(
            lambda current, message: update_job(
                job_id, current=current, message=message
            )
        )
        finish_job(job_id, redirect=url)
    except Exception:
        finish_job(job_id, error="Price refresh failed unexpectedly.")


async def wishlists_refresh_prices(request: Request):
    if is_ajax(request):
        job = create_job(
            "Refresh prices", total=3, message="Starting price refresh..."
        )
        spawn(asyncio.to_thread(_refresh_prices_job, job.id))
        return JSONResponse({"job_id": job.id})
    url = await asyncio.to_thread(_refresh_prices_operation)
    return RedirectResponse(url, status_code=303)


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
            LEFT JOIN wishlist_prices wp ON wp.steam_app_id = w.steam_app_id
            WHERE w.id = ?
            """,
            (item_id,),
        ).fetchone()
        if not item:
            raise HTTPException(status_code=404)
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
    return RedirectResponse(
        safe_return_to(data.get("return_to"), "/wishlists"),
        status_code=303,
    )


async def wishlists_move_to_waitlist(request: Request):
    item_id = request.path_params["item_id"]
    with db(write=True) as connection:
        item = connection.execute(
            "SELECT id, platform_label FROM wishlist_items WHERE id = ?",
            (item_id,),
        ).fetchone()
        if not item:
            raise HTTPException(status_code=404)
        if item["platform_label"] == "Steam":
            connection.execute(
                """
                UPDATE wishlist_items
                SET platform_label = 'Waitlist'
                WHERE id = ?
                """,
                (item_id,),
            )
    return RedirectResponse("/wishlists", status_code=303)
