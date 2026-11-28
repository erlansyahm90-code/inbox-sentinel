"""Meeting-time extraction (stdlib only, deterministic).

Parses a proposed meeting time out of an email body, relative to the
email's own date. Supported forms:

  * ISO:            "2026-12-03T14:00", "2026-12-03 14:00"
  * Month names:    "December 3 at 14:00", "3 December 14:00"
  * Relative days:  "tomorrow at 14:00", "today 09:30"
  * Weekdays:       "Monday at 10:30", "next Monday 10:30"
  * Duration:       "for 45 minutes", "for 1 hour" (default 30 minutes)

Anything else — "sometime next week", two different concrete times, a
malformed date like 2026-13-45 — returns ambiguous with a reason. The
agent never guesses: ambiguous means a human decides.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

DEFAULT_DURATION_MIN = 30
MIN_PLAUSIBLE_YEAR = 2020
MAX_PLAUSIBLE_YEAR = 2030

_WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5,
    "june": 6, "july": 7, "august": 8, "september": 9, "october": 10,
    "november": 11, "december": 12,
}

_ISO_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})")
_DATE_ONLY_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_MONTH_DAY_RE = re.compile(
    r"\b(" + "|".join(_MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b"
    r"|\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(_MONTHS) + r")\b",
    re.IGNORECASE,
)
_WEEKDAY_RE = re.compile(
    r"\b(next\s+)?(" + "|".join(_WEEKDAYS) + r")\b", re.IGNORECASE)
_DURATION_RE = re.compile(
    r"for\s+(\d+)\s*(minutes?|mins?|hours?|hrs?|h)\b", re.IGNORECASE)
_VAGUE_RE = re.compile(
    r"\b(sometime|some time|whenever|soon|next week|coming days|"
    r"at your convenience|when you(?:'re| are) free)\b", re.IGNORECASE)


@dataclass
class ParsedTime:
    start: datetime | None
    end: datetime | None
    ambiguous: bool
    reason: str = ""


def _duration_minutes(body: str) -> int:
    m = _DURATION_RE.search(body)
    if not m:
        return DEFAULT_DURATION_MIN
    value = int(m.group(1))
    return value * 60 if m.group(2).lower().startswith("h") else value


def _first_time(body: str) -> tuple[int, int] | None:
    m = _TIME_RE.search(body)
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    if hour > 23 or minute > 59:
        return None
    return hour, minute


def _all_iso_starts(body: str, ref: datetime) -> list[datetime] | None:
    """All ISO datetimes in the body; None signals a malformed ISO date."""
    starts = []
    for m in _ISO_RE.finditer(body):
        try:
            dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                          int(m.group(4)), int(m.group(5)),
                          tzinfo=ref.tzinfo)
        except ValueError:
            return None
        starts.append(dt)
    return starts


def parse_meeting_time(body: str, ref: datetime) -> ParsedTime:
    """Extract one concrete meeting start from *body* relative to *ref*."""
    duration = _duration_minutes(body)

    def ok(start: datetime) -> ParsedTime:
        return ParsedTime(start, start + timedelta(minutes=duration), False)

    def bad(reason: str) -> ParsedTime:
        return ParsedTime(None, None, True, reason)

    iso = _all_iso_starts(body, ref)
    if iso is None:
        return bad("malformed date in email body")
    if len(set(iso)) > 1:
        return bad("multiple different times proposed in one email")
    if iso:
        return ok(iso[0])

    time_of_day = _first_time(body)

    date_only = _DATE_ONLY_RE.findall(body)
    if date_only:
        if len(set(date_only)) > 1:
            return bad("multiple different dates proposed in one email")
        year, month, day = (int(p) for p in date_only[0])
        try:
            datetime(year, month, day)
        except ValueError:
            return bad("malformed date in email body")
        if time_of_day is None:
            return bad("a date was given without a usable time of day")
        return ok(datetime(year, month, day, *time_of_day,
                           tzinfo=ref.tzinfo))
    lowered = body.lower()

    month_match = _MONTH_DAY_RE.search(body)
    if month_match and time_of_day:
        if month_match.group(1):
            month = _MONTHS[month_match.group(1).lower()]
            day = int(month_match.group(2))
        else:
            day = int(month_match.group(3))
            month = _MONTHS[month_match.group(4).lower()]
        try:
            start = datetime(ref.year, month, day, *time_of_day,
                             tzinfo=ref.tzinfo)
        except ValueError:
            return bad("malformed date in email body")
        if start < ref - timedelta(days=1):
            start = start.replace(year=ref.year + 1)
        return ok(start)

    if "tomorrow" in lowered and time_of_day:
        day = (ref + timedelta(days=1)).date()
        return ok(datetime(day.year, day.month, day.day, *time_of_day,
                           tzinfo=ref.tzinfo))

    if "today" in lowered and time_of_day:
        day = ref.date()
        return ok(datetime(day.year, day.month, day.day, *time_of_day,
                           tzinfo=ref.tzinfo))

    weekday_match = _WEEKDAY_RE.search(body)
    if weekday_match and time_of_day:
        target = _WEEKDAYS[weekday_match.group(2).lower()]
        days_ahead = (target - ref.weekday()) % 7
        if weekday_match.group(1):  # "next <weekday>" always means +>=1 week-ish
            if days_ahead == 0:
                days_ahead = 7
        elif days_ahead == 0:
            candidate = datetime(ref.year, ref.month, ref.day, *time_of_day,
                                 tzinfo=ref.tzinfo)
            if candidate <= ref:
                days_ahead = 7
        day = (ref + timedelta(days=days_ahead)).date()
        return ok(datetime(day.year, day.month, day.day, *time_of_day,
                           tzinfo=ref.tzinfo))

    if _VAGUE_RE.search(body):
        return bad("time is vague ('sometime / next week') with no "
                   "concrete day and time")
    return bad("no concrete meeting time found")
