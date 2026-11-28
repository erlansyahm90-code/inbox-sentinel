"""Calendar backends.

An event is a dict: {id, title, start, end, attendees, source_email?}
with start/end as ISO 8601 datetimes. ``SandboxCalendar`` stores events in
one JSON file. ``GoogleCalendarAdapter`` is a lazy-import skeleton with the
same interface.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path


def _parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class CalendarBackend:
    def events(self) -> list[dict]:
        raise NotImplementedError

    def conflicts(self, start: datetime, end: datetime) -> list[dict]:
        raise NotImplementedError

    def book(self, event: dict) -> dict:
        raise NotImplementedError


class SandboxCalendar(CalendarBackend):
    """Events stored in sandbox/calendar.json as {"events": [...]}."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text('{"events": []}\n', encoding="utf-8")

    def events(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except ValueError:
            return []
        return list(data.get("events", []))

    def conflicts(self, start: datetime, end: datetime) -> list[dict]:
        """Busy-interval overlap check: [start, end) vs each event."""
        found = []
        for event in self.events():
            try:
                ev_start = _parse_dt(event["start"])
                ev_end = _parse_dt(event["end"])
            except (KeyError, ValueError):
                continue  # unparseable seeded event: ignore, never crash
            if start < ev_end and end > ev_start:
                found.append(event)
        return found

    def book(self, event: dict) -> dict:
        events = self.events()
        if not event.get("id"):
            event["id"] = f"evt-{len(events) + 1:03d}"
        events.append(event)
        self.path.write_text(
            json.dumps({"events": events}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return event


class GoogleCalendarAdapter(CalendarBackend):
    """Google Calendar backend (optional, lazy import).

    Setup mirrors GmailMailbox: pip install -e ".[gmail]", enable the
    Calendar API, create an OAuth token for a test account, and set
    SENTINEL_GMAIL_TOKEN plus SENTINEL_GCAL_ID (default "primary").
    The interface is identical to SandboxCalendar, so the agent code does
    not change when switching backends.
    """

    def __init__(self, token_path: str | None = None,
                 calendar_id: str | None = None):
        token_path = token_path or os.environ.get("SENTINEL_GMAIL_TOKEN", "")
        self.calendar_id = calendar_id or os.environ.get(
            "SENTINEL_GCAL_ID", "primary")
        try:
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise RuntimeError(
                "Google Calendar backend selected but the Google client "
                "libraries are not installed. Run: pip install -e "
                "\".[gmail]\" — or use the sandbox calendar (default)."
            ) from exc
        if not token_path or not Path(token_path).exists():
            raise RuntimeError(
                "Google Calendar backend selected but no token file found. "
                "Set SENTINEL_GMAIL_TOKEN (see README)."
            )
        creds = Credentials.from_authorized_user_file(token_path)
        self._service = build("calendar", "v3", credentials=creds)

    def events(self) -> list[dict]:
        resp = self._service.events().list(
            calendarId=self.calendar_id, maxResults=250, singleEvents=True,
        ).execute()
        out = []
        for item in resp.get("items", []):
            out.append({
                "id": item.get("id", ""),
                "title": item.get("summary", ""),
                "start": item.get("start", {}).get("dateTime", ""),
                "end": item.get("end", {}).get("dateTime", ""),
                "attendees": [
                    a.get("email", "")
                    for a in item.get("attendees", [])
                ],
            })
        return out

    def conflicts(self, start: datetime, end: datetime) -> list[dict]:
        return [
            ev for ev in self.events()
            if ev["start"] and ev["end"]
            and start < _parse_dt(ev["end"]) and end > _parse_dt(ev["start"])
        ]

    def book(self, event: dict) -> dict:
        body = {
            "summary": event["title"],
            "start": {"dateTime": event["start"]},
            "end": {"dateTime": event["end"]},
            "attendees": [{"email": a} for a in event.get("attendees", [])],
        }
        created = self._service.events().insert(
            calendarId=self.calendar_id, body=body).execute()
        event["id"] = created.get("id", event.get("id", ""))
        return event
