"""Small time helpers shared by the parsers and the UI."""

from __future__ import annotations

import re
from datetime import datetime

_NULL_VALUES = {"", "N/A", "NA", "NONE", "NULL", "(NULL)", "UNKNOWN", "NOT_SET", "INVALID", "UNLIMITED"}


def parse_duration(value: str | None) -> int | None:
    """Parse Slurm's ``D-HH:MM:SS`` / ``HH:MM:SS`` / ``MM:SS`` format.

    Also accepts the ``etime`` format printed by ``ps``. Returns ``None`` for
    sentinel values such as ``UNLIMITED`` or ``NOT_SET``.
    """
    if value is None:
        return None
    text = value.strip()
    if not text or text.upper() in _NULL_VALUES:
        return None

    match = re.fullmatch(r"(\d+)-(\d+):(\d+)(?::(\d+))?", text)
    if match:
        days, hours, minutes, seconds = match.groups()
        return (
            int(days) * 86400
            + int(hours) * 3600
            + int(minutes) * 60
            + int(seconds or 0)
        )

    parts = text.split(":")
    if 1 <= len(parts) <= 3 and all(part.isdigit() for part in parts):
        numbers = [int(part) for part in parts]
        if len(numbers) == 3:
            hours, minutes, seconds = numbers
            return hours * 3600 + minutes * 60 + seconds
        if len(numbers) == 2:
            minutes, seconds = numbers
            return minutes * 60 + seconds
        return numbers[0]
    return None


def format_duration(seconds: int | float | None) -> str:
    """Render a duration compactly, e.g. ``2h 13m`` or ``3d 4h``."""
    if seconds is None:
        return "—"
    total = max(0, int(seconds))
    days, remainder = divmod(total, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def parse_datetime(value: str | None) -> datetime | None:
    """Parse the timestamps emitted by ``squeue`` / ``scontrol``."""
    if not value:
        return None
    text = value.strip()
    if text.upper() in _NULL_VALUES:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def humanize_bytes_mib(mib: int | float | None) -> str:
    """Turn MiB into a compact GiB string used by the GPU table."""
    if mib is None:
        return "—"
    value = float(mib)
    if value >= 1024:
        return f"{value / 1024:.1f}G"
    return f"{value:.0f}M"
