"""Small normalisation helpers so every provider returns identical shapes."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from email.utils import parseaddr

_FRACTION = re.compile(r"\.\d+")


def iso_utc(value: str | None) -> str | None:
    """Normalise a provider timestamp to 'YYYY-MM-DDTHH:MM:SSZ' (UTC)."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(_FRACTION.sub("", value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_from_millis(ms: str | int | None) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def fmt_addr(name: str | None, address: str | None) -> str:
    address = (address or "").strip()
    name = (name or "").strip()
    return f"{name} <{address}>" if name and name != address else address


def fmt_header_addr(header: str) -> str:
    name, addr = parseaddr(header)
    return fmt_addr(name, addr) if addr else header.strip()


def clamp(n: int, low: int, high: int) -> int:
    return max(low, min(high, int(n)))
