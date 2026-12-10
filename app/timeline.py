"""Timestamp helpers.

All timestamps in the contest are `YYYY-MM-DDTHH:MM:SS+06:00` (Bangladesh
Standard Time).  `Problem Statement` 7.2.  We keep everything timezone aware and
normalised to UTC+06:00 so that window arithmetic is exact.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

BD_TZ = timezone(timedelta(hours=6))

_TS_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2}):(\d{2})"
    r"(?:\.(\d{1,6}))?(Z|z|[+-]\d{2}:?\d{2})?$"
)

_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


class MalformedTimestamp(ValueError):
    """Raised when a timestamp string does not match the documented format."""


def parse_timestamp(value: object) -> datetime:
    """Parse a contest timestamp into an aware datetime in Bangladesh time.

    Raises MalformedTimestamp for anything that is not a well-formed instant.
    """
    if not isinstance(value, str):
        raise MalformedTimestamp("timestamp is not a string")
    m = _TS_RE.match(value.strip())
    if not m:
        raise MalformedTimestamp(f"malformed timestamp: {value!r}")
    year, month, day, hour, minute, second = (int(m.group(i)) for i in range(1, 7))
    micro = int((m.group(7) or "0").ljust(6, "0"))
    offset_text = m.group(8)
    if offset_text in (None, "Z", "z"):
        tz = BD_TZ
    else:
        sign = 1 if offset_text[0] == "+" else -1
        body = offset_text[1:].replace(":", "")
        offset = timedelta(hours=int(body[:2]), minutes=int(body[2:4]))
        tz = timezone(sign * offset)
    try:
        stamp = datetime(year, month, day, hour, minute, second, micro, tzinfo=tz)
    except ValueError as exc:  # impossible calendar date
        raise MalformedTimestamp(f"impossible timestamp: {value!r}") from exc
    return stamp.astimezone(BD_TZ)


def parse_date(value: object) -> date:
    """Parse a `YYYY-MM-DD` date (counterparty.first_seen)."""
    if not isinstance(value, str):
        raise MalformedTimestamp("date is not a string")
    m = _DATE_RE.match(value.strip())
    if not m:
        raise MalformedTimestamp(f"malformed date: {value!r}")
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError as exc:
        raise MalformedTimestamp(f"impossible date: {value!r}") from exc


def dhaka_hour(stamp: datetime) -> int:
    """The hour a Dhaka clock showed when the event happened (0-23)."""
    return stamp.astimezone(BD_TZ).hour


def minutes_between(earlier: datetime, later: datetime) -> int:
    """Whole minutes from `earlier` to `later`, rounded down."""
    return int((later - earlier).total_seconds() // 60)


def calendar_days_between(earlier: date, later: datetime) -> int:
    """Whole calendar days between a Dhaka calendar date and an instant.

    `counterparty.first_seen_days` counts on a calendar in Dhaka, so we take the
    Dhaka calendar date of `later` and subtract the date.
    """
    return (later.astimezone(BD_TZ).date() - earlier).days
