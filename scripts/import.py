#!/usr/bin/env python3
"""Import the Google Sheets TSV exports in csv/ into a normalized SQLite database.

The files are tab-delimited despite their .csv extension. Derived summary cells
(Stats, Count, and most of Purchases' Budget + Sums column) are not imported.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from game_titles import canonical_store, canonical_system, clean_title, identity_key, make_sort_title

DEFAULT_CSV_DIR = ROOT / "csv"
DEFAULT_DB_PATH = ROOT / "data" / "games.db"
DEFAULT_SCHEMA_PATH = ROOT / "db" / "schema.sql"
DEFAULT_ALIASES_PATH = ROOT / "data" / "manual_aliases.csv"
DEFAULT_SOURCE_ALIASES_PATH = ROOT / "data" / "source_aliases.csv"
DEFAULT_REVIEW_PATH = ROOT / "data" / "title-review.csv"

COLLECTIONS = ["PC - Steam", "PC - Other", "Switch 2", "Emulation"]
LIBRARY_SOURCES = {f"library:{collection}" for collection in COLLECTIONS}
OWNED_SOURCES = {"purchases"} | LIBRARY_SOURCES
MANAGED_SOURCES = {"backlog", "completed"}

EXPECTED = {
    "backlog": 621,
    "completed": 22,
    "library_entries": 1092,
    "library_items": 1086,
    "purchases": 834,
    "wishlist": 75,
    "cart": 0,
    "total_spent": 5130.39,
}

STATUS_MAP = {
    "unplayed": "unplayed",
    "not started": "unplayed",
    "in progress": "playing",
    "completed": "completed",
    "stopped": "dropped",
    "dropped": "dropped",
}
STATUS_PRIORITY = {"completed": 4, "dropped": 3, "playing": 2, "unplayed": 1}

DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})$")
PRICE_RE = re.compile(r"^\d+(?:\.\d+)?$")
HMS_RE = re.compile(r"^(\d{1,3}):([0-5]\d):([0-5]\d)$")


@dataclass
class Record:
    source: str
    raw_title: str
    title: str
    key: str
    source_row: int
    payload: dict[str, Any] = field(default_factory=dict)
    canonical_override: str | None = None


def parse_sheet_date(value: str) -> date | None:
    m = DATE_RE.match(value.strip())
    if not m:
        return None
    day, month, year = (int(part) for part in m.groups())
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_hms(value: str) -> int | None:
    m = HMS_RE.match(value.strip())
    if not m:
        return None
    hours, minutes, _seconds = (int(part) for part in m.groups())
    return hours * 60 + minutes


def read_tsv(path: Path) -> list[tuple[int, dict[str, str], list[str]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t")
        try:
            header = [part.strip() for part in next(reader)]
        except StopIteration:
            return []
        rows: list[tuple[int, dict[str, str], list[str]]] = []
        for row_number, parts in enumerate(reader, start=2):
            values = {name: (parts[i] if i < len(parts) else "").strip() for i, name in enumerate(header)}
            rows.append((row_number, values, parts))
        return rows


def load_aliases(path: Path, issues: list[dict[str, Any]]) -> dict[str, str]:
    if not path.exists():
        return {}
    aliases: dict[str, str] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = {(name or "").strip() for name in (reader.fieldnames or [])}
        if not {"raw_title", "canonical_title"}.issubset(fields):
            raise SystemExit(f"{path} must have raw_title,canonical_title columns")
        for row_number, row in enumerate(reader, start=2):
            raw = clean_title(row.get("raw_title", ""))
            canonical = clean_title(row.get("canonical_title", ""))
            if not raw or not canonical:
                continue
            if raw in aliases and aliases[raw] != canonical:
                issues.append(
                    {
                        "severity": "warning",
                        "code": "conflicting_manual_alias",
                        "source_file": path.name,
                        "source_row": row_number,
                        "detail": f"{raw!r} already maps to {aliases[raw]!r}",
                    }
                )
            aliases[raw] = canonical
    return aliases


def load_source_aliases(
    path: Path,
    issues: list[dict[str, Any]],
) -> dict[tuple[str, str], str]:
    if not path.exists():
        return {}
    aliases: dict[tuple[str, str], str] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = {(name or "").strip() for name in (reader.fieldnames or [])}
        if not {"source", "raw_title", "canonical_title"}.issubset(fields):
            raise SystemExit(f"{path} must have source,raw_title,canonical_title columns")
        for row_number, row in enumerate(reader, start=2):
            source = (row.get("source") or "").strip()
            raw = clean_title(row.get("raw_title", ""))
            canonical = clean_title(row.get("canonical_title", ""))
            if not source or not raw or not canonical:
                continue
            key = (source, raw)
            if key in aliases and aliases[key] != canonical:
                issues.append(
                    {
                        "severity": "warning",
                        "code": "conflicting_source_alias",
                        "source_file": path.name,
                        "source_row": row_number,
                        "detail": f"{source}/{raw!r} already maps to {aliases[key]!r}",
                    }
                )
            aliases[key] = canonical
    return aliases


def build_record(
    source: str,
    raw_title: str,
    source_row: int,
    payload: dict[str, Any],
    aliases: dict[str, str],
    source_aliases: dict[tuple[str, str], str],
    issues: list[dict[str, Any]],
    file_name: str,
) -> Record | None:
    raw = clean_title(raw_title)
    if not raw:
        return None
    override = source_aliases.get((source, raw)) or aliases.get(raw)
    title = override or raw
    key = identity_key(title)
    if not key:
        issues.append(
            {
                "severity": "warning",
                "code": "empty_identity_key",
                "source_file": file_name,
                "source_row": source_row,
                "detail": f"Could not derive a key from {raw!r}",
            }
        )
        return None
    return Record(
        source=source,
        raw_title=raw,
        title=title,
        key=key,
        source_row=source_row,
        payload=payload,
        canonical_override=override,
    )


def read_backlog(
    path: Path,
    aliases: dict[str, str],
    source_aliases: dict[tuple[str, str], str],
    issues: list[dict[str, Any]],
) -> list[Record]:
    records: list[Record] = []
    for row_number, row, _parts in read_tsv(path):
        game = row.get("Game", "")
        if not game:
            continue
        status_raw = row.get("Status", "")
        status = STATUS_MAP.get(status_raw.lower())
        if status_raw and not status:
            issues.append(
                {
                    "severity": "warning",
                    "code": "unknown_status",
                    "source_file": path.name,
                    "source_row": row_number,
                    "detail": f"{status_raw!r} for {game!r}",
                }
            )
        ttb_raw = row.get("Time To Beat", "")
        ttb = parse_hms(ttb_raw)
        if ttb_raw and ttb is None:
            issues.append(
                {
                    "severity": "warning",
                    "code": "invalid_time_to_beat",
                    "source_file": path.name,
                    "source_row": row_number,
                    "detail": f"{ttb_raw!r} for {game!r}",
                }
            )
        record = build_record(
            "backlog",
            game,
            row_number,
            {
                "status_raw": status_raw,
                "status": status,
                "system": canonical_system(row.get("System", "")),
                "play_on": clean_title(row.get("Play on", "")),
                "ttb_minutes": ttb,
            },
            aliases,
            source_aliases,
            issues,
            path.name,
        )
        if record:
            records.append(record)
    return records


def read_completed(
    path: Path,
    aliases: dict[str, str],
    source_aliases: dict[tuple[str, str], str],
    issues: list[dict[str, Any]],
) -> list[Record]:
    records: list[Record] = []
    for row_number, row, _parts in read_tsv(path):
        game = row.get("Game", "")
        if not game:
            continue
        status_raw = row.get("Status", "")
        status = STATUS_MAP.get(status_raw.lower())
        if status_raw and not status:
            issues.append(
                {
                    "severity": "warning",
                    "code": "unknown_status",
                    "source_file": path.name,
                    "source_row": row_number,
                    "detail": f"{status_raw!r} for {game!r}",
                }
            )
        ttb_raw = row.get("Time To Beat", "")
        ttb = parse_hms(ttb_raw)
        if ttb_raw and ttb is None:
            issues.append(
                {
                    "severity": "warning",
                    "code": "invalid_time_to_beat",
                    "source_file": path.name,
                    "source_row": row_number,
                    "detail": f"{ttb_raw!r} for {game!r}",
                }
            )
        record = build_record(
            "completed",
            game,
            row_number,
            {
                "status_raw": status_raw,
                "status": status,
                "system": canonical_system(row.get("System", "")),
                "play_on": clean_title(row.get("Play on", "")),
                "ttb_minutes": ttb,
            },
            aliases,
            source_aliases,
            issues,
            path.name,
        )
        if record:
            records.append(record)
    return records


def read_library(
    path: Path,
    aliases: dict[str, str],
    source_aliases: dict[tuple[str, str], str],
    issues: list[dict[str, Any]],
) -> list[Record]:
    records: list[Record] = []
    for row_number, row, _parts in read_tsv(path):
        for collection in COLLECTIONS:
            raw = row.get(collection, "")
            if not raw:
                continue
            record = build_record(
                f"library:{collection}",
                raw,
                row_number,
                {"collection": collection},
                aliases,
                source_aliases,
                issues,
                path.name,
            )
            if record:
                records.append(record)
    return records


def read_purchases(
    path: Path,
    aliases: dict[str, str],
    source_aliases: dict[tuple[str, str], str],
    issues: list[dict[str, Any]],
) -> list[Record]:
    records: list[Record] = []
    last_date: date | None = None
    explicit = inferred = unknown = 0
    blank_rows = 0
    nonnumeric_title_rows = 0

    for row_number, row, _parts in read_tsv(path):
        title_raw = row.get("Title", "")
        price_raw = row.get("Price", "")
        budget_raw = row.get("Budget + Sums", "")

        row_date: date | None = None
        if budget_raw and DATE_RE.match(budget_raw):
            parsed = parse_sheet_date(budget_raw)
            if parsed:
                row_date = parsed
                last_date = parsed
            else:
                issues.append(
                    {
                        "severity": "warning",
                        "code": "invalid_purchase_date",
                        "source_file": path.name,
                        "source_row": row_number,
                        "detail": f"{budget_raw!r}",
                    }
                )

        if not title_raw:
            blank_rows += 1
            continue

        price_text = price_raw
        if re.match(r"^\d+,\d+$", price_text):
            price_text = price_text.replace(",", ".")
        if not PRICE_RE.match(price_text):
            nonnumeric_title_rows += 1
            issues.append(
                {
                    "severity": "warning",
                    "code": "non_numeric_price",
                    "source_file": path.name,
                    "source_row": row_number,
                    "detail": f"{title_raw!r} price={price_raw!r}",
                }
            )
            continue

        if row_date:
            purchase_date = row_date
            confidence = "explicit"
            explicit += 1
        elif last_date:
            purchase_date = last_date
            confidence = "inferred"
            inferred += 1
        else:
            purchase_date = None
            confidence = "unknown"
            unknown += 1

        record = build_record(
            "purchases",
            title_raw,
            row_number,
            {
                "price": float(price_text),
                "store_raw": clean_title(row.get("Platform", "")),
                "purchased_on": purchase_date.isoformat() if purchase_date else None,
                "date_confidence": confidence,
            },
            aliases,
            source_aliases,
            issues,
            path.name,
        )
        if record:
            records.append(record)

    issues.append(
        {
            "severity": "info",
            "code": "purchase_date_coverage",
            "source_file": path.name,
            "source_row": None,
            "detail": f"{explicit} explicit, {inferred} inferred, {unknown} unknown dates",
        }
    )
    issues.append(
        {
            "severity": "info",
            "code": "purchase_summary_rows",
            "source_file": path.name,
            "source_row": None,
            "detail": f"{blank_rows} blank/summary rows ignored",
        }
    )
    if nonnumeric_title_rows:
        issues.append(
            {
                "severity": "warning",
                "code": "purchase_non_numeric_titles",
                "source_file": path.name,
                "source_row": None,
                "detail": f"{nonnumeric_title_rows} titled rows had no numeric price and were skipped",
            }
        )
    return records


def read_wishlist(
    path: Path,
    aliases: dict[str, str],
    source_aliases: dict[tuple[str, str], str],
    game_ids: dict[str, int],
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row_number, row, _parts in read_tsv(path):
        for label in ("Steam", "Switch 2"):
            raw = clean_title(row.get(label, ""))
            if not raw:
                continue
            canonical = source_aliases.get(("wishlist", raw)) or aliases.get(raw)
            key = identity_key(canonical or raw)
            items.append(
                {
                    "raw_title": raw,
                    "platform_label": label,
                    "source_row": row_number,
                    "key": key,
                    "game_id": game_ids.get(key),
                }
            )
    return items


def inspect_cart(path: Path, issues: list[dict[str, Any]]) -> list[tuple[int, str, str]]:
    game_rows: list[tuple[int, str, str]] = []
    for row_number, row, _parts in read_tsv(path):
        title = row.get("Cart", "")
        price = row.get("Game Price", "")
        if title or price:
            game_rows.append((row_number, title, price))
    issues.append(
        {
            "severity": "info",
            "code": "empty_cart",
            "source_file": path.name,
            "source_row": None,
            "detail": f"{len(game_rows)} cart rows found; summary cells ignored",
        }
    )
    return game_rows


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
    letters = [ch for ch in title if ch.isalpha()]
    if letters and any(ch.islower() for ch in letters):
        score += 6
    elif len(title) > 6:
        score -= 8
    if "(OLD)" in title.upper():
        score -= 6
    return score


def choose_canonical(records: list[Record]) -> str:
    overrides = [record.canonical_override for record in records if record.canonical_override]
    if overrides:
        counts = Counter(overrides)
        return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]
    best = max(records, key=lambda record: (display_score(record.title, record.source), len(record.title), -record.source_row))
    return best.title


def resolve_status(
    records: list[Record],
    canonical: str,
    issues: list[dict[str, Any]],
) -> tuple[str | None, str | None]:
    values: list[tuple[int, str, str, str]] = []
    for record in records:
        if record.source not in MANAGED_SOURCES:
            continue
        status = record.payload.get("status")
        if status:
            values.append((STATUS_PRIORITY[status], status, record.source, record.payload.get("status_raw", "")))
    if not values:
        return None, None
    values.sort(key=lambda item: (-item[0], item[1]))
    chosen = values[0]
    if len({item[1] for item in values}) > 1:
        issues.append(
            {
                "severity": "warning",
                "code": "conflicting_status",
                "source_file": None,
                "source_row": None,
                "detail": f"{canonical!r}: {sorted({item[3] for item in values})}",
            }
        )
    return chosen[1], ", ".join(sorted({item[2] for item in values}))


def resolve_list_name(status: str | None, records: list[Record]) -> str | None:
    if status in {"completed", "dropped"}:
        return "completed"
    if status in {"unplayed", "playing"}:
        return "backlog"
    sources = {record.source for record in records if record.source in MANAGED_SOURCES}
    if "completed" in sources:
        return "completed"
    if "backlog" in sources:
        return "backlog"
    return None


def resolve_play_device(
    records: list[Record],
    canonical: str,
    issues: list[dict[str, Any]],
) -> str | None:
    values = [
        record.payload["play_on"]
        for record in records
        if record.source in MANAGED_SOURCES and record.payload.get("play_on")
    ]
    if not values:
        return None
    counts = Counter(values)
    if len(counts) > 1:
        issues.append(
            {
                "severity": "warning",
                "code": "conflicting_play_device",
                "source_file": None,
                "source_row": None,
                "detail": f"{canonical!r}: {sorted(counts)}",
            }
        )
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]


def resolve_ttb(
    records: list[Record],
    canonical: str,
    issues: list[dict[str, Any]],
) -> int | None:
    values = [
        record.payload["ttb_minutes"]
        for record in records
        if record.source in MANAGED_SOURCES and record.payload.get("ttb_minutes") is not None
    ]
    if not values:
        return None
    counts = Counter(values)
    if len(counts) > 1:
        issues.append(
            {
                "severity": "warning",
                "code": "conflicting_time_to_beat",
                "source_file": None,
                "source_row": None,
                "detail": f"{canonical!r}: {sorted(counts)}",
            }
        )
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]


def resolve_platforms(records: list[Record]) -> list[str]:
    systems = {
        record.payload["system"]
        for record in records
        if record.source in MANAGED_SOURCES and record.payload.get("system")
    }
    return sorted(systems)


def get_or_create(cursor: sqlite3.Cursor, table: str, name: str, cache: dict[str, int]) -> int:
    if name in cache:
        return cache[name]
    cursor.execute(f"INSERT INTO {table} (name) VALUES (?)", (name,))
    cache[name] = int(cursor.lastrowid)
    return cache[name]


def review_hint(a: str, b: str) -> str:
    without_numbers_a = re.sub(r"\d+", "", a).strip()
    without_numbers_b = re.sub(r"\d+", "", b).strip()
    if without_numbers_a == without_numbers_b:
        return "number/sequel differs"
    if b.startswith(a + " ") or a.startswith(b + " "):
        return "extra subtitle or edition"
    tokens_a, tokens_b = set(a.split()), set(b.split())
    if tokens_a - tokens_b or tokens_b - tokens_a:
        return "wording differs"
    return "spelling/punctuation"


def write_title_review(
    path: Path,
    groups: dict[str, list[Record]],
    canonical_titles: dict[str, str],
    threshold: float = 0.85,
    limit: int = 250,
) -> int:
    managed = []
    other = []
    for key, records in groups.items():
        sources = {record.source for record in records}
        entry = {
            "key": key,
            "canonical": canonical_titles[key],
            "sources": sorted(sources),
            "raw_titles": sorted({record.raw_title for record in records}),
        }
        if sources & MANAGED_SOURCES:
            managed.append(entry)
        else:
            other.append(entry)

    candidates: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
    for entry in other:
        best: tuple[float, dict[str, Any]] | None = None
        for target in managed:
            a, b = entry["key"], target["key"]
            if abs(len(a) - len(b)) / max(len(a), len(b), 1) > 0.35:
                continue
            ratio = difflib.SequenceMatcher(None, a, b).ratio()
            if ratio >= threshold and (best is None or ratio > best[0]):
                best = (ratio, target)
        if best:
            candidates.append((best[0], entry, best[1]))

    candidates.sort(key=lambda item: -item[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "similarity",
                "managed_title",
                "managed_sources",
                "other_title",
                "other_sources",
                "suggested_raw_title",
                "suggested_canonical_title",
                "hint",
                "notes",
            ]
        )
        for ratio, entry, target in candidates[:limit]:
            writer.writerow(
                [
                    f"{ratio:.3f}",
                    target["canonical"],
                    "; ".join(target["sources"]),
                    entry["canonical"],
                    "; ".join(entry["sources"]),
                    entry["raw_titles"][0] if entry["raw_titles"] else "",
                    target["canonical"],
                    review_hint(entry["key"], target["key"]),
                    "Review manually; add to manual_aliases.csv only if they are the same game.",
                ]
            )
    return len(candidates[:limit])


def aggregate_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    aggregated: dict[tuple[Any, ...], dict[str, Any]] = {}
    for issue in issues:
        key = (
            issue.get("severity"),
            issue.get("code"),
            issue.get("source_file"),
            issue.get("detail"),
        )
        if key in aggregated:
            aggregated[key]["occurrences"] += int(issue.get("occurrences", 1))
        else:
            item = dict(issue)
            item["occurrences"] = int(item.get("occurrences", 1))
            aggregated[key] = item
    return list(aggregated.values())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv-dir", type=Path, default=DEFAULT_CSV_DIR)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA_PATH)
    parser.add_argument("--aliases", type=Path, default=DEFAULT_ALIASES_PATH)
    parser.add_argument("--source-aliases", type=Path, default=DEFAULT_SOURCE_ALIASES_PATH)
    parser.add_argument("--review", type=Path, default=DEFAULT_REVIEW_PATH)
    parser.add_argument("--no-review", action="store_true", help="skip data/title-review.csv")
    args = parser.parse_args()

    required = ["Backlog.csv", "Completed.csv", "Libraries.csv", "Purchases.csv", "Wishlists.csv", "Cart.csv"]
    for name in required:
        if not (args.csv_dir / name).exists():
            raise SystemExit(f"Missing {args.csv_dir / name}")
    if not args.schema.exists():
        raise SystemExit(f"Missing schema {args.schema}")

    issues: list[dict[str, Any]] = []
    issues.append(
        {
            "severity": "info",
            "code": "tsv_delimiter",
            "source_file": None,
            "source_row": None,
            "detail": "Source files are tab-delimited despite the .csv extension.",
        }
    )

    aliases = load_aliases(args.aliases, issues)
    source_aliases = load_source_aliases(args.source_aliases, issues)

    backlog_records = read_backlog(args.csv_dir / "Backlog.csv", aliases, source_aliases, issues)
    completed_records = read_completed(args.csv_dir / "Completed.csv", aliases, source_aliases, issues)
    library_records = read_library(args.csv_dir / "Libraries.csv", aliases, source_aliases, issues)
    purchase_records = read_purchases(args.csv_dir / "Purchases.csv", aliases, source_aliases, issues)
    cart_rows = inspect_cart(args.csv_dir / "Cart.csv", issues)

    missing_ttb_rows = [
        record
        for record in backlog_records + completed_records
        if record.payload.get("ttb_minutes") is None
    ]
    if missing_ttb_rows:
        issues.append(
            {
                "severity": "info",
                "code": "missing_time_to_beat",
                "source_file": None,
                "source_row": None,
                "detail": f"{len(missing_ttb_rows)} managed rows have no Time To Beat",
            }
        )

    owned_records = backlog_records + completed_records + library_records + purchase_records
    groups: dict[str, list[Record]] = defaultdict(list)
    for record in owned_records:
        groups[record.key].append(record)

    args.db.parent.mkdir(parents=True, exist_ok=True)
    if args.db.exists():
        args.db.unlink()

    conn = sqlite3.connect(args.db)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(args.schema.read_text(encoding="utf-8"))
    cursor = conn.cursor()

    platform_ids: dict[str, int] = {}
    device_ids: dict[str, int] = {}
    collection_ids: dict[str, int] = {}
    store_ids: dict[str, int] = {}
    canonical_titles: dict[str, str] = {}
    game_ids: dict[str, int] = {}

    for key, records in groups.items():
        canonical = choose_canonical(records)
        overrides = {record.canonical_override for record in records if record.canonical_override}
        if len(overrides) > 1:
            issues.append(
                {
                    "severity": "warning",
                    "code": "conflicting_manual_alias",
                    "source_file": None,
                    "source_row": None,
                    "detail": f"{canonical!r}: {sorted(overrides)}",
                }
            )
        status, status_source = resolve_status(records, canonical, issues)
        list_name = resolve_list_name(status, records)
        play_on = resolve_play_device(records, canonical, issues)
        play_device_id = get_or_create(cursor, "play_devices", play_on, device_ids) if play_on else None
        ttb = resolve_ttb(records, canonical, issues)
        cursor.execute(
            """
            INSERT INTO games
                (identity_key, canonical_title, sort_title, status, status_source, list_name, time_to_beat_minutes, play_device_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (key, canonical, make_sort_title(canonical), status, status_source, list_name, ttb, play_device_id),
        )
        game_id = int(cursor.lastrowid)
        game_ids[key] = game_id
        canonical_titles[key] = canonical

        for system in resolve_platforms(records):
            platform_id = get_or_create(cursor, "platforms", system, platform_ids)
            cursor.execute(
                "INSERT OR IGNORE INTO game_platforms (game_id, platform_id) VALUES (?, ?)",
                (game_id, platform_id),
            )

    alias_counts = Counter((record.key, record.raw_title, record.source) for record in owned_records)
    for (key, raw_title, source), occurrences in alias_counts.items():
        cursor.execute(
            """
            INSERT INTO title_aliases (game_id, raw_title, identity_key, source, occurrences)
            VALUES (?, ?, ?, ?, ?)
            """,
            (game_ids[key], raw_title, key, source, occurrences),
        )

    for collection in COLLECTIONS:
        collection_ids[collection] = get_or_create(cursor, "library_collections", collection, collection_ids)

    seen_library: dict[tuple[int, int], int] = {}
    library_items_inserted = 0
    for record in library_records:
        game_id = game_ids[record.key]
        collection_id = collection_ids[record.payload["collection"]]
        pair = (game_id, collection_id)
        if pair in seen_library:
            issues.append(
                {
                    "severity": "warning",
                    "code": "duplicate_library_title",
                    "source_file": "Libraries.csv",
                    "source_row": record.source_row,
                    "detail": f"{record.raw_title!r} duplicates row {seen_library[pair]}",
                }
            )
            continue
        seen_library[pair] = record.source_row
        cursor.execute(
            """
            INSERT INTO library_items (game_id, collection_id, raw_title, source_row)
            VALUES (?, ?, ?, ?)
            """,
            (game_id, collection_id, record.raw_title, record.source_row),
        )
        library_items_inserted += 1

    steam_row = cursor.execute(
        "SELECT id FROM platforms WHERE lower(name) = 'steam' ORDER BY id LIMIT 1"
    ).fetchone()
    if steam_row:
        steam_platform_id = int(steam_row[0])
    else:
        cursor.execute("INSERT INTO platforms (name) VALUES ('Steam')")
        steam_platform_id = int(cursor.lastrowid)
    cursor.execute(
        """
        DELETE FROM game_platforms
        WHERE game_id IN (
            SELECT li.game_id
            FROM library_items li
            JOIN library_collections lc ON lc.id = li.collection_id
            WHERE lc.name = 'PC - Steam'
        )
        AND platform_id <> ?
        """,
        (steam_platform_id,),
    )
    cursor.execute(
        """
        INSERT OR IGNORE INTO game_platforms (game_id, platform_id)
        SELECT DISTINCT li.game_id, ?
        FROM library_items li
        JOIN library_collections lc ON lc.id = li.collection_id
        WHERE lc.name = 'PC - Steam'
        """,
        (steam_platform_id,),
    )

    purchase_rows_inserted = 0
    for record in purchase_records:
        payload = record.payload
        store_name = canonical_store(payload["store_raw"]) if payload.get("store_raw") else None
        store_id = get_or_create(cursor, "stores", store_name, store_ids) if store_name else None
        cursor.execute(
            """
            INSERT INTO purchases
                (game_id, raw_title, price, store_id, store_raw, purchased_on, purchase_date_confidence, source_row)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                game_ids[record.key],
                record.raw_title,
                payload["price"],
                store_id,
                payload.get("store_raw") or None,
                payload.get("purchased_on"),
                payload["date_confidence"],
                record.source_row,
            ),
        )
        purchase_rows_inserted += 1

    wishlist_items = read_wishlist(args.csv_dir / "Wishlists.csv", aliases, source_aliases, game_ids)
    wishlist_inserted = 0
    seen_wishlist: set[tuple[str, str]] = set()
    for item in wishlist_items:
        pair = (item["raw_title"], item["platform_label"])
        if pair in seen_wishlist:
            issues.append(
                {
                    "severity": "info",
                    "code": "duplicate_wishlist_title",
                    "source_file": "Wishlists.csv",
                    "source_row": item["source_row"],
                    "detail": f"{item['raw_title']!r} on {item['platform_label']}",
                }
            )
            continue
        seen_wishlist.add(pair)
        cursor.execute(
            """
            INSERT INTO wishlist_items (game_id, raw_title, platform_label, source_row)
            VALUES (?, ?, ?, ?)
            """,
            (item["game_id"], item["raw_title"], item["platform_label"], item["source_row"]),
        )
        if item["game_id"]:
            cursor.execute(
                """
                INSERT OR IGNORE INTO title_aliases (game_id, raw_title, identity_key, source, occurrences)
                VALUES (?, ?, ?, 'wishlist', 1)
                """,
                (item["game_id"], item["raw_title"], item["key"]),
            )
        wishlist_inserted += 1

    purchase_duplicate_counts = Counter(record.key for record in purchase_records)
    for key, count in purchase_duplicate_counts.items():
        if count > 1:
            issues.append(
                {
                    "severity": "info",
                    "code": "duplicate_purchase_title",
                    "source_file": "Purchases.csv",
                    "source_row": None,
                    "detail": f"{canonical_titles[key]!r} appears {count} times",
                }
            )

    purchases_without_status = sum(
        1
        for key, records in groups.items()
        if not any(record.source in MANAGED_SOURCES for record in records)
        and all(record.source in OWNED_SOURCES for record in records)
    )
    issues.append(
        {
            "severity": "info",
            "code": "owned_without_status",
            "source_file": None,
            "source_row": None,
            "detail": f"{purchases_without_status} games are owned via library/purchases but have no backlog status",
        }
    )

    managed_rows = len(backlog_records) + len(completed_records)
    managed_games = sum(1 for records in groups.values() if any(record.source in MANAGED_SOURCES for record in records))
    if managed_games != managed_rows:
        issues.append(
            {
                "severity": "info",
                "code": "managed_title_merges",
                "source_file": None,
                "source_row": None,
                "detail": f"{managed_rows} managed rows collapsed to {managed_games} unique games after title normalization",
            }
        )

    aggregated = aggregate_issues(issues)
    for issue in aggregated:
        cursor.execute(
            """
            INSERT INTO import_issues (severity, code, source_file, source_row, detail, occurrences)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                issue["severity"],
                issue["code"],
                issue.get("source_file"),
                issue.get("source_row"),
                issue["detail"],
                issue["occurrences"],
            ),
        )

    total_spent = float(cursor.execute("SELECT COALESCE(SUM(price), 0) FROM purchases").fetchone()[0])
    cursor.execute(
        """
        INSERT INTO import_runs
            (source_dir, database_path, games, library_items, purchases, wishlist_items, cart_items, issues, total_spent)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(args.csv_dir),
            str(args.db),
            len(game_ids),
            library_items_inserted,
            purchase_rows_inserted,
            wishlist_inserted,
            len(cart_rows),
            len(aggregated),
            total_spent,
        ),
    )
    conn.commit()

    review_count = 0
    if not args.no_review:
        review_count = write_title_review(args.review, groups, canonical_titles)

    counts = {
        "games": len(game_ids),
        "aliases": cursor.execute("SELECT COUNT(*) FROM title_aliases").fetchone()[0],
        "library_entries": len(library_records),
        "library_items": library_items_inserted,
        "purchases": purchase_rows_inserted,
        "wishlist": wishlist_inserted,
        "cart": len(cart_rows),
        "issues": len(aggregated),
    }
    conn.close()

    print(f"Database: {args.db}")
    print(f"Imported games: {counts['games']}")
    print(f"  backlog rows:   {len(backlog_records)} (expected {EXPECTED['backlog']})")
    print(f"  completed rows: {len(completed_records)} (expected {EXPECTED['completed']})")
    print(f"  library entries: {counts['library_entries']} -> {counts['library_items']} rows (expected {EXPECTED['library_entries']} -> {EXPECTED['library_items']})")
    print(f"  purchases:      {counts['purchases']} (expected {EXPECTED['purchases']}), total €{total_spent:.2f} (expected €{EXPECTED['total_spent']:.2f})")
    print(f"  wishlist:       {counts['wishlist']} (expected {EXPECTED['wishlist']})")
    print(f"  cart:           {counts['cart']} (expected {EXPECTED['cart']})")
    print(f"  title aliases:  {counts['aliases']}")
    print(f"  import issues:  {counts['issues']}")
    if not args.no_review:
        print(f"  review rows:    {review_count} -> {args.review}")

    mismatches = []
    if len(backlog_records) != EXPECTED["backlog"]:
        mismatches.append("backlog")
    if len(completed_records) != EXPECTED["completed"]:
        mismatches.append("completed")
    if counts["library_entries"] != EXPECTED["library_entries"]:
        mismatches.append("library entries")
    if counts["library_items"] != EXPECTED["library_items"]:
        mismatches.append("library items")
    if counts["purchases"] != EXPECTED["purchases"]:
        mismatches.append("purchases")
    if counts["wishlist"] != EXPECTED["wishlist"]:
        mismatches.append("wishlist")
    if counts["cart"] != EXPECTED["cart"]:
        mismatches.append("cart")
    if abs(total_spent - EXPECTED["total_spent"]) > 0.01:
        mismatches.append("total spent")
    if mismatches:
        print(f"WARNING: count mismatch: {', '.join(mismatches)}")
        return 1
    print("All expected row counts and total spend matched.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
