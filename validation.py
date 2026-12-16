from __future__ import annotations

from datetime import datetime

from game_titles import clean_title, parse_duration


class FormError(ValueError):
    pass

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


def parse_optional_rating(value: str) -> float | None:
    text = (value or "").strip()
    if not text or text in {"0", "0.0"}:
        return None
    try:
        rating = float(text)
    except ValueError as exc:
        raise FormError("Choose a rating from 0.5 to 5.") from exc
    if rating < 0.5 or rating > 5 or (rating * 2) % 1 != 0:
        raise FormError("Choose a rating in 0.5 increments from 0.5 to 5.")
    return rating


def format_rating(value: float | int | None) -> str:
    if value is None:
        return ""
    number = float(value)
    return f"{number:g}"
