from __future__ import annotations

import asyncio
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from typing import Any

from howlongtobeatpy import HowLongToBeat

from env import load_env
from game_titles import format_minutes, identity_key

load_env()

SGDB_BASE_URL = "https://www.steamgriddb.com/api/v2"
STEAM_BASE_URL = "https://store.steampowered.com/api"
STEAM_ASSET_BASE_URL = "https://shared.cloudflare.steamstatic.com/store_item_assets"
STEAM_WISHLIST_URL = "https://api.steampowered.com/IWishlistService/GetWishlist/v1/"
STEAM_STORE_ITEMS_URL = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
STEAM_PROFILE_URL = "https://steamcommunity.com/id"
GGDEALS_PRICES_URL = "https://api.gg.deals/v1/prices/by-steam-app-id/"
GGDEALS_REGIONS = {
    "au",
    "be",
    "br",
    "ca",
    "ch",
    "de",
    "dk",
    "es",
    "eu",
    "fi",
    "fr",
    "gb",
    "ie",
    "it",
    "nl",
    "no",
    "pl",
    "se",
    "us",
}
STEAM_REGION_CONTEXT = {
    "au": ("au", "AUD"),
    "be": ("be", "EUR"),
    "br": ("br", "BRL"),
    "ca": ("ca", "CAD"),
    "ch": ("ch", "CHF"),
    "de": ("de", "EUR"),
    "dk": ("dk", "DKK"),
    "es": ("es", "EUR"),
    "eu": ("de", "EUR"),
    "fi": ("fi", "EUR"),
    "fr": ("fr", "EUR"),
    "gb": ("gb", "GBP"),
    "ie": ("ie", "EUR"),
    "it": ("it", "EUR"),
    "nl": ("nl", "EUR"),
    "no": ("no", "NOK"),
    "pl": ("pl", "PLN"),
    "se": ("se", "SEK"),
    "us": ("us", "USD"),
}
IGDB_BASE_URL = "https://api.igdb.com/v4"
TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
IGDB_IMAGE_BASE_URL = "https://images.igdb.com/igdb/image/upload"
WIKIPEDIA_BASE_URL = "https://en.wikipedia.org"
USER_AGENT = "Spine/0.1"

_cache: dict[tuple[str, str], dict[str, Any]] = {}
_cache_lock = threading.Lock()
_ttl_cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_steam_id_cache: dict[str, str] = {}
_steam_cooldown_until = 0.0
_igdb_token_lock = threading.Lock()
_igdb_rate_lock = threading.Lock()
_igdb_token = ""
_igdb_token_expires = 0.0
_igdb_last_request = 0.0


class IntegrationError(RuntimeError):
    pass


def _get_json(
    url: str,
    headers: dict[str, str] | None = None,
    service: str = "The online service",
    allow_404: bool = False,
    *,
    method: str = "GET",
    data: bytes | None = None,
) -> Any:
    global _steam_cooldown_until
    if service == "Steam":
        remaining = _steam_cooldown_until - time.monotonic()
        if remaining > 0:
            raise IntegrationError(
                f"Steam is rate limiting requests. Try again in {int(remaining) + 1} seconds."
            )
    request_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        **(headers or {}),
    }
    request = urllib.request.Request(
        url,
        headers=request_headers,
        data=data,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404 and allow_404:
            return None
        if exc.code == 429:
            retry_after = ""
            if exc.headers is not None:
                retry_after = str(exc.headers.get("Retry-After") or "").strip()
            wait_seconds = 60
            if retry_after.isdigit():
                wait_seconds = max(1, int(retry_after))
            if service == "Steam":
                _steam_cooldown_until = time.monotonic() + wait_seconds
            if retry_after.isdigit():
                message = (
                    f"{service} is rate limiting requests. "
                    f"Try again in {retry_after} seconds."
                )
            else:
                message = (
                    f"{service} is rate limiting requests. "
                    "Wait a minute and try again."
                )
            raise IntegrationError(message) from exc
        if exc.code in {401, 403}:
            if service == "SteamGridDB":
                raise IntegrationError("SteamGridDB rejected the API key.") from exc
            raise IntegrationError(f"{service} rejected the request.") from exc
        raise IntegrationError(f"{service} request failed with HTTP {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise IntegrationError(f"Could not reach {service}.") from exc
    except (ValueError, UnicodeDecodeError) as exc:
        raise IntegrationError(f"{service} returned an unexpected response.") from exc


def _ranked_matches(
    candidates: list[dict[str, Any]],
    title: str,
    *,
    strip_parens: bool = False,
) -> list[dict[str, Any]]:
    key = identity_key(title)
    if not key:
        return []
    scored: list[tuple[float, dict[str, Any]]] = []
    for candidate in candidates:
        name = str(candidate.get("name") or "")
        if strip_parens:
            name = re.sub(r"\s*\([^)]*\)\s*$", "", name)
        candidate_key = identity_key(name)
        if not candidate_key:
            continue
        score = (
            2.0
            if candidate_key == key
            else SequenceMatcher(None, key, candidate_key).ratio()
        )
        if score >= 0.82:
            scored.append((score, candidate))
    scored.sort(key=lambda match: match[0], reverse=True)
    return [candidate for _score, candidate in scored]


def _best_match(
    candidates: list[dict[str, Any]],
    title: str,
    *,
    strip_parens: bool = False,
) -> dict[str, Any] | None:
    matches = _ranked_matches(
        candidates,
        title,
        strip_parens=strip_parens,
    )
    return matches[0] if matches else None


def _cached(cache_key: tuple[str, str], loader) -> dict[str, Any]:
    with _cache_lock:
        cached = _cache.get(cache_key)
    if cached is not None:
        return cached
    result = loader()
    if result.get("status") == "ok":
        with _cache_lock:
            _cache[cache_key] = result
    return result


def _cached_ttl(
    cache_key: tuple[Any, ...], ttl: float, loader
) -> dict[str, Any]:
    now = time.monotonic()
    with _cache_lock:
        cached = _ttl_cache.get(cache_key)
    if cached and now - cached[0] < ttl:
        return cached[1]
    result = loader()
    with _cache_lock:
        if len(_ttl_cache) >= 512:
            _ttl_cache.clear()
        _ttl_cache[cache_key] = (now, result)
    return result


def _safe(loader) -> dict[str, Any]:
    try:
        return loader()
    except IntegrationError as exc:
        return {"status": "error", "message": str(exc)}
    except Exception:  # noqa: BLE001
        return {"status": "error", "message": "Could not load this information."}


def _sgdb_game(title: str, api_key: str) -> dict[str, Any] | None:
    search_url = f"{SGDB_BASE_URL}/search/autocomplete/{urllib.parse.quote(title, safe='')}"
    search = _get_json(
        search_url,
        {"Authorization": f"Bearer {api_key}"},
        service="SteamGridDB",
    )
    if not search.get("success"):
        raise IntegrationError("SteamGridDB search failed.")
    return _best_match(search.get("data") or [], title)


def _sgdb_grids(game_id: int, api_key: str) -> list[dict[str, Any]]:
    grids_url = (
        f"{SGDB_BASE_URL}/grids/game/{game_id}"
        "?types=static&nsfw=false&humor=false"
    )
    grids_response = _get_json(
        grids_url,
        {"Authorization": f"Bearer {api_key}"},
        service="SteamGridDB",
    )
    if not grids_response.get("success"):
        raise IntegrationError("SteamGridDB could not load grids.")
    return [
        grid
        for grid in (grids_response.get("data") or [])
        if grid.get("url")
        and int(grid.get("width") or 0) > 0
        and int(grid.get("height") or 0) > 0
    ]


def _grid_rank(grid: dict[str, Any]) -> tuple[int, int, int, int]:
    return (
        int(grid.get("score") or 0),
        int(grid.get("upvotes") or 0),
        -int(grid.get("downvotes") or 0),
        int(grid.get("width") or 0) * int(grid.get("height") or 0),
    )


def _portrait_grids(grids: list[dict[str, Any]]) -> list[dict[str, Any]]:
    portraits = [
        grid
        for grid in grids
        if int(grid["height"]) > int(grid["width"])
        and int(grid["width"]) >= 400
        and 1.2 <= int(grid["height"]) / int(grid["width"]) <= 1.8
    ]
    return portraits or grids


def _grid_payload(grid: dict[str, Any]) -> dict[str, Any]:
    author = grid.get("author")
    return {
        "id": grid.get("id"),
        "url": grid.get("url"),
        "thumb": grid.get("thumb") or grid.get("url"),
        "width": int(grid.get("width") or 0),
        "height": int(grid.get("height") or 0),
        "score": int(grid.get("score") or 0),
        "author": author.get("name") if isinstance(author, dict) else str(author or ""),
    }


def _fetch_grid(title: str, api_key: str) -> dict[str, Any]:
    game = _sgdb_game(title, api_key)
    if game is None:
        return {
            "status": "not-found",
            "message": "No matching game was found on SteamGridDB.",
        }

    game_id = game["id"]
    grids = _sgdb_grids(game_id, api_key)
    if not grids:
        return {
            "status": "not-found",
            "message": "No grids are available for this game.",
        }

    top = max(_portrait_grids(grids), key=_grid_rank)
    payload = _grid_payload(top)
    payload.update(
        {
            "status": "ok",
            "game_name": game.get("name") or title,
            "game_id": game_id,
        }
    )
    return payload


def _grid_options_payload(
    game: dict[str, Any],
    grids: list[dict[str, Any]],
    fallback_title: str,
) -> dict[str, Any]:
    ranked = sorted(_portrait_grids(grids), key=_grid_rank, reverse=True)
    return {
        "status": "ok",
        "game_name": game.get("name") or fallback_title,
        "game_id": game.get("id"),
        "grids": [_grid_payload(grid) for grid in ranked[:48]],
    }


def _fetch_grid_options(title: str, api_key: str) -> dict[str, Any]:
    game = _sgdb_game(title, api_key)
    if game is None:
        return {
            "status": "not-found",
            "message": "No matching game was found on SteamGridDB.",
        }
    grids = _sgdb_grids(game["id"], api_key)
    if not grids:
        return {
            "status": "not-found",
            "message": "No grids are available for this game.",
        }
    return _grid_options_payload(game, grids, title)


def _sgdb_game_info(game_id: int, api_key: str) -> dict[str, Any] | None:
    payload = _get_json(
        f"{SGDB_BASE_URL}/games/id/{game_id}",
        {"Authorization": f"Bearer {api_key}"},
        service="SteamGridDB",
        allow_404=True,
    )
    if not payload or not payload.get("success"):
        return None
    data = payload.get("data")
    return data if isinstance(data, dict) else None


def _fetch_game_grid_options(game_id: int, api_key: str) -> dict[str, Any]:
    game = _sgdb_game_info(game_id, api_key) or {"id": game_id, "name": ""}
    grids = _sgdb_grids(game_id, api_key)
    if not grids:
        return {
            "status": "not-found",
            "message": "No grids are available for this game.",
        }
    return _grid_options_payload(game, grids, str(game.get("name") or ""))


def _fetch_sgdb_games(title: str, api_key: str) -> dict[str, Any]:
    search_url = (
        f"{SGDB_BASE_URL}/search/autocomplete/"
        f"{urllib.parse.quote(title, safe='')}"
    )
    search = _get_json(
        search_url,
        {"Authorization": f"Bearer {api_key}"},
        service="SteamGridDB",
    )
    if not search.get("success"):
        raise IntegrationError("SteamGridDB search failed.")

    candidates = search.get("data") or []
    matches = _ranked_matches(candidates, title)
    if not matches:
        matches = [candidate for candidate in candidates if candidate.get("id")][:8]
    games = [
        {
            "id": game.get("id"),
            "name": game.get("name") or "",
            "release_date": game.get("release_date"),
            "types": game.get("types") or [],
        }
        for game in matches[:12]
        if game.get("id")
    ]
    if not games:
        return {
            "status": "not-found",
            "message": "No matching game was found on SteamGridDB.",
        }
    return {"status": "ok", "games": games}


def fetch_grid(title: str) -> dict[str, Any]:
    api_key = (os.environ.get("STEAMGRIDDB_API_KEY") or "").strip()
    if not api_key:
        return {
            "status": "missing-key",
            "message": (
                "Set the STEAMGRIDDB_API_KEY environment variable and restart "
                "the app to load SteamGridDB artwork."
            ),
        }
    return _cached(
        ("grid", title),
        lambda: _safe(lambda: _fetch_grid(title, api_key)),
    )


def fetch_grid_options(title: str) -> dict[str, Any]:
    api_key = (os.environ.get("STEAMGRIDDB_API_KEY") or "").strip()
    if not api_key:
        return {
            "status": "missing-key",
            "message": (
                "Set the STEAMGRIDDB_API_KEY environment variable and restart "
                "the app to load SteamGridDB artwork."
            ),
        }
    return _cached(
        ("grid-options", title),
        lambda: _safe(lambda: _fetch_grid_options(title, api_key)),
    )


def fetch_game_grid_options(game_id: int) -> dict[str, Any]:
    api_key = (os.environ.get("STEAMGRIDDB_API_KEY") or "").strip()
    if not api_key:
        return {
            "status": "missing-key",
            "message": (
                "Set the STEAMGRIDDB_API_KEY environment variable and restart "
                "the app to load SteamGridDB artwork."
            ),
        }
    return _cached(
        ("grid-options-game", str(game_id)),
        lambda: _safe(lambda: _fetch_game_grid_options(game_id, api_key)),
    )


def fetch_sgdb_games(title: str) -> dict[str, Any]:
    api_key = (os.environ.get("STEAMGRIDDB_API_KEY") or "").strip()
    if not api_key:
        return {
            "status": "missing-key",
            "message": (
                "Set the STEAMGRIDDB_API_KEY environment variable and restart "
                "the app to load SteamGridDB artwork."
            ),
        }
    return _cached(
        ("sgdb-games", title),
        lambda: _safe(lambda: _fetch_sgdb_games(title, api_key)),
    )


def _strip_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _steam_search_item(title: str) -> dict[str, Any] | None:
    search_url = (
        f"{STEAM_BASE_URL}/storesearch/?term={urllib.parse.quote(title, safe='')}"
        "&l=english&cc=US"
    )
    search = _get_json(search_url, service="Steam")
    return _best_match(search.get("items") or [], title)


def _url_is_image(url: str) -> bool:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT},
        method="HEAD",
    )
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            content_type = response.headers.get("Content-Type") or ""
            return response.status == 200 and content_type.startswith("image/")
    except (urllib.error.HTTPError, urllib.error.URLError):
        return False


def _fetch_steam_capsule(title: str) -> dict[str, Any]:
    item = _steam_search_item(title)
    if item is None:
        return {
            "status": "not-found",
            "message": "No matching Steam store page was found for this title.",
        }

    app_id = item["id"]
    assets = [
        ("library_600x900.jpg", 600, 900),
        ("library_600x900_2x.jpg", 1200, 1800),
        ("library_hero.jpg", 1920, 620),
        ("header.jpg", 460, 215),
        ("capsule_616x353.jpg", 616, 353),
    ]
    for asset, width, height in assets:
        url = f"{STEAM_ASSET_BASE_URL}/steam/apps/{app_id}/{asset}"
        if not _url_is_image(url):
            continue
        return {
            "status": "ok",
            "url": url,
            "thumb": url,
            "width": width,
            "height": height,
            "score": 0,
            "author": "",
            "game_name": item.get("name") or title,
            "game_id": None,
            "steam_app_id": app_id,
            "source": "steam",
        }

    return {
        "status": "not-found",
        "message": "No Steam capsule art is available for this title.",
    }


def fetch_steam_capsule(title: str) -> dict[str, Any]:
    return _cached(
        ("steam-capsule", title),
        lambda: _safe(lambda: _fetch_steam_capsule(title)),
    )


def _get_text(url: str, service: str = "Steam") -> str:
    global _steam_cooldown_until
    if service == "Steam":
        remaining = _steam_cooldown_until - time.monotonic()
        if remaining > 0:
            raise IntegrationError(
                f"Steam is rate limiting requests. Try again in {int(remaining) + 1} seconds."
            )
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/xml,text/html"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            retry_after = ""
            if exc.headers is not None:
                retry_after = str(exc.headers.get("Retry-After") or "").strip()
            wait_seconds = 60
            if retry_after.isdigit():
                wait_seconds = max(1, int(retry_after))
            if service == "Steam":
                _steam_cooldown_until = time.monotonic() + wait_seconds
            raise IntegrationError(
                f"{service} is rate limiting requests. Wait a minute and try again."
            ) from exc
        raise IntegrationError(f"{service} request failed with HTTP {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise IntegrationError(f"Could not reach {service}.") from exc


def _steam_id64(value: str) -> str:
    steam_id = (value or "").strip()
    if steam_id.isdigit() and len(steam_id) == 17:
        return steam_id
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", steam_id):
        raise IntegrationError(
            "STEAM_ID must be a 17-digit SteamID64 or a custom profile name."
        )
    cache_key = steam_id.lower()
    with _cache_lock:
        cached = _steam_id_cache.get(cache_key)
    if cached:
        return cached
    page = _get_text(f"{STEAM_PROFILE_URL}/{urllib.parse.quote(steam_id, safe='')}/?xml=1")
    match = re.search(r"<steamID64>(\d+)</steamID64>", page)
    if not match:
        raise IntegrationError("Steam could not resolve that profile name.")
    resolved = match.group(1)
    with _cache_lock:
        _steam_id_cache[cache_key] = resolved
    return resolved


def fetch_steam_wishlist(steam_id: str) -> dict[str, Any]:
    resolved_id = _steam_id64(steam_id)

    def load() -> dict[str, Any]:
        payload = _get_json(
            f"{STEAM_WISHLIST_URL}?steamid={urllib.parse.quote(resolved_id, safe='')}",
            service="Steam",
        )
        raw_items = (payload.get("response") or {}).get("items") or []
        items: list[dict[str, int]] = []
        for item in raw_items:
            try:
                appid = int(item.get("appid"))
            except (TypeError, ValueError):
                continue
            items.append(
                {
                    "appid": appid,
                    "priority": int(item.get("priority") or 0),
                    "date_added": int(item.get("date_added") or 0),
                }
            )
        return {"status": "ok", "steam_id": resolved_id, "items": items}

    return _cached_ttl(("steam-wishlist", resolved_id), 300, load)


def fetch_steam_store_items(appids: list[int]) -> dict[str, Any]:
    unique = sorted({int(appid) for appid in appids})
    if not unique:
        return {"status": "ok", "items": {}}

    def load() -> dict[str, Any]:
        items: dict[int, dict[str, str]] = {}
        for start in range(0, len(unique), 100):
            chunk = unique[start : start + 100]
            input_json = {
                "ids": [{"appid": appid} for appid in chunk],
                "context": {
                    "language": "english",
                    "country_code": "US",
                    "steam_realm": 1,
                },
                "data_request": {},
            }
            url = (
                f"{STEAM_STORE_ITEMS_URL}?input_json="
                f"{urllib.parse.quote(json.dumps(input_json), safe='')}"
            )
            payload = _get_json(url, service="Steam")
            for item in (payload.get("response") or {}).get("store_items") or []:
                try:
                    appid = int(item.get("appid"))
                except (TypeError, ValueError):
                    continue
                name = str(item.get("name") or "").strip()
                if appid and name:
                    items[appid] = {
                        "name": name,
                        "type": str(item.get("type") or "game"),
                    }
        return {"status": "ok", "items": items}

    return _cached_ttl(("steam-store-items", tuple(unique)), 21600, load)


def fetch_steam_prices(
    app_ids: list[int], *, region: str = "eu"
) -> dict[str, Any]:
    unique = sorted({int(app_id) for app_id in app_ids if app_id is not None})[:100]
    if not unique:
        return {
            "status": "ok",
            "items": {},
            "missing": [],
            "region": "eu",
            "currency": "EUR",
        }

    normalized = (region or "eu").strip().lower()
    if normalized not in STEAM_REGION_CONTEXT:
        normalized = "eu"
    country, currency = STEAM_REGION_CONTEXT[normalized]

    def load() -> dict[str, Any]:
        items: dict[int, dict[str, Any]] = {}
        for start in range(0, len(unique), 100):
            chunk = unique[start : start + 100]
            input_json = {
                "ids": [{"appid": app_id} for app_id in chunk],
                "context": {
                    "language": "english",
                    "country_code": country,
                    "steam_realm": 1,
                },
                "data_request": {"include_all_purchase_options": True},
            }
            url = (
                f"{STEAM_STORE_ITEMS_URL}?input_json="
                f"{urllib.parse.quote(json.dumps(input_json), safe='')}"
            )
            payload = _get_json(url, service="Steam")
            for item in (payload.get("response") or {}).get("store_items") or []:
                try:
                    app_id = int(item.get("appid"))
                except (TypeError, ValueError):
                    continue
                option = item.get("best_purchase_option") or {}
                raw_cents = option.get("final_price_in_cents")
                price = None
                if raw_cents not in (None, ""):
                    try:
                        price = int(raw_cents) / 100
                    except (TypeError, ValueError):
                        price = None
                items[app_id] = {
                    "name": str(item.get("name") or "").strip(),
                    "price": price,
                    "currency": currency,
                }

        missing = sorted(set(unique) - set(items))
        return {
            "status": "ok",
            "items": items,
            "missing": missing,
            "region": normalized,
            "currency": currency,
        }

    return _cached_ttl(
        ("steam-prices", normalized, tuple(unique)), 60, load
    )


def _fetch_steam_capsule_by_appid(app_id: int) -> dict[str, Any]:
    assets = [
        ("library_600x900.jpg", 600, 900),
        ("library_600x900_2x.jpg", 1200, 1800),
        ("header.jpg", 460, 215),
    ]
    for asset, width, height in assets:
        url = f"{STEAM_ASSET_BASE_URL}/steam/apps/{app_id}/{asset}"
        if not _url_is_image(url):
            continue
        return {
            "status": "ok",
            "url": url,
            "thumb": url,
            "width": width,
            "height": height,
            "score": 0,
            "author": "",
            "game_name": "",
            "game_id": None,
            "steam_app_id": app_id,
            "source": "steam",
        }
    return {
        "status": "not-found",
        "message": "No Steam capsule art is available for this app.",
    }


def fetch_steam_capsule_by_appid(app_id: int) -> dict[str, Any]:
    return _cached(
        ("steam-capsule-app", str(app_id)),
        lambda: _safe(lambda: _fetch_steam_capsule_by_appid(app_id)),
    )


_hltb_cache: dict[str, dict[str, Any]] = {}


def _hltb_minutes(value: Any) -> int | None:
    try:
        hours = float(value)
    except (TypeError, ValueError):
        return None
    if hours <= 0:
        return None
    return max(1, int(round(hours * 60)))


async def fetch_hltb_times(title: str) -> dict[str, Any]:
    query = (title or "").strip()
    if not query:
        return {"status": "error", "message": "This game has no title to search."}
    cache_key = query.lower()
    cached = _hltb_cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        results = await asyncio.wait_for(
            HowLongToBeat().async_search(query), timeout=20
        )
    except asyncio.TimeoutError:
        return {
            "status": "error",
            "message": "HowLongToBeat took too long to respond.",
        }
    except Exception:
        return {
            "status": "error",
            "message": "Could not reach HowLongToBeat.",
        }

    if not results:
        return {"status": "not-found", "message": "No HowLongToBeat match found."}

    best = max(results, key=lambda item: getattr(item, "similarity", 0) or 0)
    options: list[dict[str, Any]] = []
    seen: set[int] = set()
    for label, value in (
        ("Main story", getattr(best, "main_story", None)),
        ("Main + extra", getattr(best, "main_extra", None)),
        ("Completionist", getattr(best, "completionist", None)),
        ("All styles", getattr(best, "all_styles", None)),
    ):
        minutes = _hltb_minutes(value)
        if minutes is None or minutes in seen:
            continue
        seen.add(minutes)
        options.append(
            {"label": label, "minutes": minutes, "value": format_minutes(minutes)}
        )

    game_id = getattr(best, "game_id", None)
    payload = {
        "status": "ok",
        "name": getattr(best, "game_name", query),
        "game_id": game_id,
        "similarity": round(float(getattr(best, "similarity", 0) or 0), 3),
        "url": f"https://howlongtobeat.com/game/{game_id}" if game_id else "",
        "options": options,
        "suggested_value": options[0]["value"] if options else None,
    }
    if not options:
        payload["message"] = "HowLongToBeat has no completion times for this game."
    if len(_hltb_cache) > 256:
        _hltb_cache.clear()
    _hltb_cache[cache_key] = payload
    return payload


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _ggdeals_request(url: str) -> Any:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        message = ""
        try:
            payload = json.loads(exc.read().decode("utf-8"))
            message = str((payload.get("data") or {}).get("message") or "")
        except (ValueError, UnicodeDecodeError, AttributeError):
            message = ""
        if exc.code == 429:
            raise IntegrationError(
                message
                or "GG.deals rate limit reached. Try again in a minute."
            ) from exc
        if exc.code in {401, 403}:
            raise IntegrationError("GG.deals rejected the API key.") from exc
        raise IntegrationError(
            message or f"GG.deals request failed with HTTP {exc.code}."
        ) from exc
    except urllib.error.URLError as exc:
        raise IntegrationError("Could not reach GG.deals.") from exc
    except (ValueError, UnicodeDecodeError) as exc:
        raise IntegrationError("GG.deals returned an unexpected response.") from exc


def fetch_ggdeals_prices(
    app_ids: list[int],
    *,
    region: str = "eu",
    key: str | None = None,
) -> dict[str, Any]:
    api_key = (key or os.environ.get("GGDEALS_API_KEY") or "").strip()
    if not api_key:
        raise IntegrationError("GGDEALS_API_KEY is not configured.")

    ids = sorted({int(app_id) for app_id in app_ids if app_id is not None})[:100]
    if not ids:
        return {
            "status": "ok",
            "items": {},
            "missing": [],
            "requested": 0,
            "region": region,
        }

    normalized_region = (region or "eu").strip().lower()
    if normalized_region not in GGDEALS_REGIONS:
        normalized_region = "eu"

    query = urllib.parse.urlencode(
        {
            "ids": ",".join(str(app_id) for app_id in ids),
            "key": api_key,
            "region": normalized_region,
        }
    )
    payload = _ggdeals_request(f"{GGDEALS_PRICES_URL}?{query}")
    if not payload.get("success"):
        message = (payload.get("data") or {}).get("message")
        raise IntegrationError(message or "GG.deals returned an error.")

    data = payload.get("data") or {}
    items: dict[int, dict[str, Any]] = {}
    missing: list[int] = []
    for app_id in ids:
        entry = data.get(str(app_id))
        if not entry:
            missing.append(app_id)
            continue
        prices = entry.get("prices") or {}
        items[app_id] = {
            "title": str(entry.get("title") or ""),
            "url": str(entry.get("url") or ""),
            "current_retail": _to_float(prices.get("currentRetail")),
            "current_keyshops": _to_float(prices.get("currentKeyshops")),
            "historical_retail": _to_float(prices.get("historicalRetail")),
            "historical_keyshops": _to_float(prices.get("historicalKeyshops")),
            "currency": str(prices.get("currency") or "").upper(),
        }
    return {
        "status": "ok",
        "items": items,
        "missing": missing,
        "requested": len(ids),
        "region": normalized_region,
    }


def _igdb_access_token(client_id: str, client_secret: str) -> str:
    global _igdb_token, _igdb_token_expires

    now = time.time()
    with _igdb_token_lock:
        if _igdb_token and now < _igdb_token_expires - 60:
            return _igdb_token
        url = (
            f"{TWITCH_TOKEN_URL}?client_id={urllib.parse.quote(client_id, safe='')}"
            f"&client_secret={urllib.parse.quote(client_secret, safe='')}"
            "&grant_type=client_credentials"
        )
        payload = _get_json(url, service="Twitch", method="POST")
        token = str(payload.get("access_token") or "")
        if not token:
            raise IntegrationError("Twitch did not return an access token.")
        expires_in = float(payload.get("expires_in") or 0)
        _igdb_token = token
        _igdb_token_expires = time.time() + expires_in
        return token


def _igdb_throttle() -> None:
    global _igdb_last_request

    with _igdb_rate_lock:
        elapsed = time.monotonic() - _igdb_last_request
        if elapsed < 0.26:
            time.sleep(0.26 - elapsed)
        _igdb_last_request = time.monotonic()


def _fetch_igdb_cover(title: str) -> dict[str, Any]:
    client_id = (os.environ.get("TWITCH_CLIENT_ID") or "").strip()
    client_secret = (os.environ.get("TWITCH_CLIENT_SECRET") or "").strip()
    if not client_id or not client_secret:
        return {
            "status": "missing-key",
            "message": (
                "Set TWITCH_CLIENT_ID and TWITCH_CLIENT_SECRET to load "
                "IGDB cover art."
            ),
        }

    token = _igdb_access_token(client_id, client_secret)
    escaped = title.replace("\\", "\\\\").replace('"', '\\"')
    body = (
        f'search "{escaped}"; '
        "fields name,slug,cover.image_id; "
        "limit 5;"
    )
    _igdb_throttle()
    results = _get_json(
        f"{IGDB_BASE_URL}/games",
        {
            "Client-ID": client_id,
            "Authorization": f"Bearer {token}",
            "Content-Type": "text/plain",
        },
        service="IGDB",
        method="POST",
        data=body.encode("utf-8"),
    )
    if not isinstance(results, list):
        raise IntegrationError("IGDB returned an unexpected response.")

    for game in _ranked_matches(results, title)[:5]:
        cover = game.get("cover") or {}
        image_id = cover.get("image_id")
        if not image_id:
            continue
        return {
            "status": "ok",
            "url": f"{IGDB_IMAGE_BASE_URL}/t_cover_big_2x/{image_id}.jpg",
            "thumb": f"{IGDB_IMAGE_BASE_URL}/t_cover_big/{image_id}.jpg",
            "width": 528,
            "height": 748,
            "score": 0,
            "author": "",
            "game_name": game.get("name") or title,
            "game_id": None,
            "igdb_game_id": game.get("id"),
            "igdb_slug": game.get("slug"),
            "source": "igdb",
        }

    return {
        "status": "not-found",
        "message": "No matching IGDB cover was found for this title.",
    }


def fetch_igdb_cover(title: str) -> dict[str, Any]:
    return _cached(
        ("igdb-cover", title),
        lambda: _safe(lambda: _fetch_igdb_cover(title)),
    )


def _fetch_description(title: str) -> dict[str, Any]:
    item = _steam_search_item(title)
    if item is None:
        return {
            "status": "not-found",
            "message": "No matching Steam store page was found for this title.",
        }

    app_id = item["id"]
    details_url = f"{STEAM_BASE_URL}/appdetails?appids={app_id}&l=english&cc=US"
    details = _get_json(details_url, service="Steam")
    entry = details.get(str(app_id)) or {}
    if not entry.get("success"):
        raise IntegrationError("Steam could not load the game details.")
    info = entry.get("data") or {}
    description = _strip_html(
        info.get("short_description") or info.get("detailed_description") or ""
    )
    if not description:
        return {
            "status": "not-found",
            "message": "This Steam page does not include a description.",
        }
    return {
        "status": "ok",
        "description": description,
        "name": info.get("name") or title,
        "steam_app_id": app_id,
        "source": "Steam",
        "url": f"https://store.steampowered.com/app/{app_id}/",
    }


def _wikipedia_summary(article_title: str) -> dict[str, Any] | None:
    page = urllib.parse.quote(article_title.replace(" ", "_"), safe="")
    url = f"{WIKIPEDIA_BASE_URL}/api/rest_v1/page/summary/{page}"
    data = _get_json(url, service="Wikipedia", allow_404=True)
    if not data:
        return None
    if data.get("type") == "disambiguation":
        return None
    description = _strip_html(data.get("description") or "")
    extract = _strip_html(data.get("extract") or "")
    if not extract or "game" not in description.lower():
        return None
    content_urls = data.get("content_urls") or {}
    desktop = content_urls.get("desktop") or {}
    return {
        "status": "ok",
        "description": extract,
        "name": data.get("title") or article_title,
        "source": "Wikipedia",
        "url": desktop.get("page")
        or f"{WIKIPEDIA_BASE_URL}/wiki/{page}",
    }


def _fetch_wikipedia_description(title: str) -> dict[str, Any]:
    direct = _wikipedia_summary(title)
    if direct is not None:
        return direct

    search_url = (
        f"{WIKIPEDIA_BASE_URL}/w/api.php?action=query&list=search"
        f"&srsearch={urllib.parse.quote(f'{title} video game', safe='')}"
        "&srnamespace=0&srlimit=8&format=json"
    )
    search = _get_json(search_url, service="Wikipedia")
    candidates = [
        {"name": result.get("title") or ""}
        for result in (search.get("query") or {}).get("search") or []
    ]
    matches = _ranked_matches(candidates, title, strip_parens=True)
    if not matches:
        return {
            "status": "not-found",
            "message": "No matching Wikipedia article was found for this title.",
        }

    for candidate in matches[:5]:
        summary = _wikipedia_summary(candidate["name"])
        if summary is not None:
            return summary
    return {
        "status": "not-found",
        "message": "No matching Wikipedia article was found for this title.",
    }


def _load_description(title: str) -> dict[str, Any]:
    steam = _safe(lambda: _fetch_description(title))
    if steam.get("status") == "ok":
        return steam

    wikipedia = _safe(lambda: _fetch_wikipedia_description(title))
    if wikipedia.get("status") == "ok":
        return wikipedia

    if "error" in {steam.get("status"), wikipedia.get("status")}:
        return {
            "status": "error",
            "message": "Could not load a description from Steam or Wikipedia.",
        }
    return {
        "status": "not-found",
        "message": "No Steam or Wikipedia description was found for this title.",
    }


def fetch_description(title: str) -> dict[str, Any]:
    return _cached(
        ("description", title),
        lambda: _load_description(title),
    )


def get_game_media(title: str) -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=2) as executor:
        grid_future = executor.submit(fetch_grid, title)
        description_future = executor.submit(fetch_description, title)
        return {
            "grid": grid_future.result(),
            "description": description_future.result(),
        }
