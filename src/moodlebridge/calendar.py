"""Local RFC 5545 export of authorized deadline records."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Sequence
from datetime import UTC, datetime

from .models import Deadline


def _text(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = "".join(c for c in value if c == "\n" or unicodedata.category(c) != "Cc")
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> bytes:
    """Fold at 75 UTF-8 octets without splitting a code point."""
    result = bytearray()
    width = 0
    for char in line:
        encoded = char.encode("utf-8")
        if width + len(encoded) > 75:
            result.extend(b"\r\n ")
            width = 1
        result.extend(encoded)
        width += len(encoded)
    return bytes(result)


def _utc(value: datetime) -> str:
    if value.utcoffset() is None:
        raise ValueError("Calendar timestamps must be timezone-aware.")
    return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _uid(item: Deadline, site: str, user_id: int) -> str:
    # Timeline IDs are site-local. Fallback records have no event ID, but
    # their activity URLs contain a stable course-module ID.
    identity = (
        ["event", item.event_id]
        if item.event_id
        else ["activity", item.course_id, item.activity, item.url]
    )
    payload = json.dumps([site, user_id, identity], separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest() + "@moodlebridge"


def render_calendar(
    items: Sequence[Deadline], *, site: str, user_id: int, stamp: datetime
) -> bytes:
    """Serialize a snapshot, without copying remote URLs or account details."""
    if not items:
        raise ValueError("An iCalendar export requires at least one event.")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//MoodleBridge//Deadlines//EN"]
    timestamp = _utc(stamp)
    for item in items:
        lines.extend(
            [
                "BEGIN:VEVENT",
                "UID:" + _uid(item, site, user_id),
                "DTSTAMP:" + timestamp,
                "DTSTART:" + _utc(item.due),
                # Explicit positive duration preserves time in clients that
                # interpret a missing end/duration as an all-day event.
                "DURATION:PT1M",
                "TRANSP:TRANSPARENT",
                "SUMMARY:" + _text(item.name),
                "DESCRIPTION:" + _text(item.course_name),
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    return b"\r\n".join(_fold(line) for line in lines) + b"\r\n"
