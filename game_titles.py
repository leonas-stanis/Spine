from __future__ import annotations

import re
import unicodedata
from typing import Any

ROMAN_TOKENS = {
    "II": "2",
    "III": "3",
    "IV": "4",
    "V": "5",
    "VI": "6",
    "VII": "7",
    "VIII": "8",
    "IX": "9",
    "X": "10",
    "XI": "11",
    "XII": "12",
    "XIII": "13",
    "XIV": "14",
    "XV": "15",
    "XVI": "16",
    "XVII": "17",
    "XVIII": "18",
    "XIX": "19",
    "XX": "20",
}
ROMAN_RE = re.compile(r"\b(" + "|".join(sorted(ROMAN_TOKENS, key=len, reverse=True)) + r")\b")

EDITION_PHRASES = [
    "game of the year edition",
    "goty edition",
    "ultimate edition",
    "complete edition",
    "special edition",
    "deluxe edition",
    "collector's edition",
    "collectors edition",
    "limited edition",
    "director's cut",
    "directors cut",
    "enhanced edition",
    "legacy edition",
    "standard edition",
]
EDITION_RE = re.compile(r"\b(?:" + "|".join(re.escape(p) for p in EDITION_PHRASES) + r")\b", re.I)
REMASTER_RE = re.compile(r"\b(?:hd\s+)?remaster(?:ed)?(?:\s+edition)?\b", re.I)

TYPO_MAP = {
    "expidition": "expedition",
    "rainbox": "rainbow",
    "bizzare": "bizarre",
    "aperature": "aperture",
    "assasinations": "assassination",
    "assasination": "assassination",
}

SYSTEM_CANON = {
    "steam": "Steam",
    "3ds": "Nintendo 3DS",
    "playstation 2": "PlayStation 2",
    "playstation 3": "PlayStation 3",
    "playstation 4": "PlayStation 4",
    "ps4": "PlayStation 4",
    "playstation 5": "PlayStation 5",
    "ps5": "PlayStation 5",
    "playstation": "PlayStation",
    "playstation vita": "PlayStation Vita",
    "ds": "Nintendo DS",
    "psp": "PSP",
    "snes": "SNES",
    "switch": "Nintendo Switch",
    "wii": "Wii",
    "wii u": "Wii U",
    "gameboy advance": "Game Boy Advance",
    "gameboy color": "Game Boy Color",
    "gameboy": "Game Boy",
    "gamecube": "GameCube",
    "nintendo 64": "Nintendo 64",
    "xbox 360": "Xbox 360",
    "xbox one": "Xbox One",
    "xbox series": "Xbox Series",
    "xbox": "Xbox",
    "android": "Android",
    "dreamcast": "Dreamcast",
    "nes": "NES",
}

STORE_CANON = {
    "steam": "Steam",
    "steam (rs)": "Steam",
    "loaded": "Loaded",
    "eneba": "Eneba",
    "humble": "Humble",
    "fanatical": "Fanatical",
    "gameseal": "GameSeal",
    "yuplay": "YUPlay",
    "gamivo": "Gamivo",
    "wingamestore": "WinGameStore",
    "driffle": "Driffle",
    "gameboost": "GameBoost",
    "premiumcdkeys": "PremiumCDKeys",
    "k4g": "K4G",
    "gamesplanet us": "Gamesplanet",
    "gamesplanet": "Gamesplanet",
    "kinguin": "Kinguin",
    "greenman": "Green Man Gaming",
    "fortuna": "Fortuna",
    "instant gaming": "Instant Gaming",
    "g2a": "G2A",
    "keycense": "Keycense",
    "gamerthor": "GamerThor",
    "playsum": "Playsum",
    "play sum": "Playsum",
}

QUOTE_MAP = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u02bc": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u00a0": " ",
        "\u200b": "",
    }
)

DURATION_RE = re.compile(r"^(\d{1,3}):([0-5]\d)(?::([0-5]\d))?$")


def clean_title(raw: str | None) -> str:
    s = unicodedata.normalize("NFC", raw or "")
    s = s.translate(QUOTE_MAP)
    s = s.replace("''", "'")
    for ch in "®™©":
        s = s.replace(ch, "")
    return re.sub(r"\s+", " ", s).strip()


def identity_key(title: str) -> str:
    s = clean_title(title)
    s = re.sub(r"^\s*\(the\)\s+", "", s, flags=re.I)
    s = re.sub(r"^\s*the\s+", "", s, flags=re.I)
    s = ROMAN_RE.sub(lambda match: ROMAN_TOKENS[match.group(1)], s)
    s = s.lower().replace("&", " and ")
    s = s.replace("'", "")
    for bad, good in TYPO_MAP.items():
        s = re.sub(rf"\b{re.escape(bad)}\b", good, s)
    s = re.sub(r"\(\s*old\s*\)", " ", s, flags=re.I)
    s = REMASTER_RE.sub(" remastered ", s)
    s = EDITION_RE.sub(" ", s)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"([a-z])(\d)", r"\1 \2", s)
    s = re.sub(r"(\d)([a-z])", r"\1 \2", s)
    return re.sub(r"\s+", " ", s).strip()


def make_sort_title(title: str) -> str:
    s = clean_title(title).lower().replace("'", "")
    s = re.sub(r"^\s*\(the\)\s+", "", s)
    s = re.sub(r"^\s*the\s+", "", s)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"([a-z])(\d)", r"\1 \2", s)
    s = re.sub(r"(\d)([a-z])", r"\1 \2", s)
    return re.sub(r"\s+", " ", s).strip()


def canonical_system(raw: str | None) -> str:
    name = clean_title(raw)
    return SYSTEM_CANON.get(name.lower(), name) if name else ""


def canonical_store(raw: str | None) -> str | None:
    name = clean_title(raw)
    if not name:
        return None
    return STORE_CANON.get(name.lower(), name)


def parse_duration(value: str) -> int | None:
    text = (value or "").strip()
    if not text:
        return None
    match = DURATION_RE.match(text)
    if not match:
        raise ValueError("Time to beat must look like 13:00 or 13:00:00.")
    hours = int(match.group(1))
    minutes = int(match.group(2))
    return hours * 60 + minutes


def format_minutes(value: Any) -> str:
    if value is None:
        return "—"
    hours, minutes = divmod(int(value), 60)
    return f"{hours}:{minutes:02d}"
