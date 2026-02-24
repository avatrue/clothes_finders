from __future__ import annotations

from datetime import datetime, timezone


def parse_unix_timestamp(value: object) -> datetime | None:
    if value is None:
        return None

    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        if not (stripped.isdigit() or (stripped.startswith("-") and stripped[1:].isdigit())):
            return None
        numeric: float = float(int(stripped))
    elif isinstance(value, (int, float)):
        numeric = float(value)
    else:
        return None

    abs_numeric = abs(numeric)
    if abs_numeric >= 10_000_000_000_000:
        numeric /= 1_000_000
    elif abs_numeric >= 10_000_000_000:
        numeric /= 1_000

    try:
        return datetime.fromtimestamp(numeric, tz=timezone.utc)
    except (OSError, OverflowError, ValueError):
        return None


def parse_iso_datetime(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None

    if text.endswith("Z"):
        text = text[:-1] + "+00:00"

    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None

    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
