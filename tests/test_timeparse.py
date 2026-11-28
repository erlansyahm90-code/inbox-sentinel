"""Meeting-time parser: supported forms and honest ambiguity."""

from __future__ import annotations

from datetime import datetime

from sentinel.timeparse import parse_meeting_time

REF = datetime.fromisoformat("2026-11-30T08:00:00+07:00")  # a Monday


def test_iso_datetime():
    parsed = parse_meeting_time("Let's meet on 2026-12-03T14:00.", REF)
    assert not parsed.ambiguous
    assert parsed.start.hour == 14 and parsed.start.day == 3


def test_iso_date_with_at_time():
    parsed = parse_meeting_time("Session on 2026-12-01 at 10:00 please.", REF)
    assert not parsed.ambiguous
    assert parsed.start.day == 1 and parsed.start.hour == 10


def test_tomorrow_with_duration():
    parsed = parse_meeting_time("Sync tomorrow at 14:00 for 45 minutes.", REF)
    assert not parsed.ambiguous
    assert parsed.start.day == 1 and parsed.start.month == 12
    assert (parsed.end - parsed.start).seconds == 45 * 60


def test_next_weekday():
    # REF is Monday 2026-11-30; "next Monday" is 2026-12-07.
    parsed = parse_meeting_time("Call next Monday 10:30?", REF)
    assert not parsed.ambiguous
    assert parsed.start.day == 7 and parsed.start.hour == 10


def test_vague_is_ambiguous():
    parsed = parse_meeting_time("Meet sometime next week?", REF)
    assert parsed.ambiguous


def test_malformed_date_is_ambiguous():
    parsed = parse_meeting_time("Meet on 2026-13-45 at 25:99.", REF)
    assert parsed.ambiguous
    assert "malformed" in parsed.reason


def test_two_times_is_ambiguous():
    parsed = parse_meeting_time(
        "Meet 2026-12-03T14:00 or 2026-12-04T09:00?", REF)
    assert parsed.ambiguous


def test_default_duration_is_30_minutes():
    parsed = parse_meeting_time("Meet tomorrow at 09:00.", REF)
    assert (parsed.end - parsed.start).seconds == 30 * 60
