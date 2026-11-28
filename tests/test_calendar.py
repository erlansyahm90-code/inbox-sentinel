"""Busy-interval conflict logic."""

from __future__ import annotations

from datetime import datetime

from sentinel.calendar import SandboxCalendar

TZ = "+07:00"


def dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


def make_calendar(tmp_path) -> SandboxCalendar:
    cal = SandboxCalendar(tmp_path / "calendar.json")
    cal.book({
        "id": "evt-1", "title": "Existing",
        "start": f"2026-12-01T09:30:00{TZ}", "end": f"2026-12-01T10:30:00{TZ}",
        "attendees": [],
    })
    return cal


def test_exact_overlap_conflicts(tmp_path):
    cal = make_calendar(tmp_path)
    hits = cal.conflicts(dt(f"2026-12-01T09:30:00{TZ}"),
                         dt(f"2026-12-01T10:30:00{TZ}"))
    assert len(hits) == 1


def test_partial_overlap_conflicts(tmp_path):
    cal = make_calendar(tmp_path)
    assert cal.conflicts(dt(f"2026-12-01T10:00:00{TZ}"),
                         dt(f"2026-12-01T11:00:00{TZ}"))
    assert cal.conflicts(dt(f"2026-12-01T09:00:00{TZ}"),
                         dt(f"2026-12-01T09:45:00{TZ}"))


def test_back_to_back_is_free(tmp_path):
    cal = make_calendar(tmp_path)
    # Ends exactly when the existing event starts, and vice versa.
    assert cal.conflicts(dt(f"2026-12-01T08:30:00{TZ}"),
                         dt(f"2026-12-01T09:30:00{TZ}")) == []
    assert cal.conflicts(dt(f"2026-12-01T10:30:00{TZ}"),
                         dt(f"2026-12-01T11:00:00{TZ}")) == []


def test_book_persists(tmp_path):
    cal = make_calendar(tmp_path)
    cal.book({"title": "New", "start": f"2026-12-02T13:00:00{TZ}",
              "end": f"2026-12-02T13:30:00{TZ}", "attendees": []})
    reloaded = SandboxCalendar(tmp_path / "calendar.json")
    assert len(reloaded.events()) == 2
    assert reloaded.events()[1]["id"]  # an id was assigned
