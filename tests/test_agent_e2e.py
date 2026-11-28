"""End-to-end sandbox run over the six seeded emails."""

from __future__ import annotations

import json
from pathlib import Path


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_full_seed_run(agent, sandbox_copy):
    summary = agent.run_once()
    assert summary == {"processed": 6, "booked": 1, "replied": 2,
                       "archived": 2, "quarantined": 0, "needs_human": 2,
                       "killed": False}

    # Booking: mail-001 landed on the calendar at the proposed time.
    events = read_json(sandbox_copy / "calendar.json")["events"]
    booked = [e for e in events if e.get("source_email") == "mail-001"]
    assert len(booked) == 1
    assert booked[0]["start"] == "2026-12-01T14:00:00+07:00"
    assert booked[0]["end"] == "2026-12-01T14:45:00+07:00"

    # Outbox: a booking confirmation and the FAQ answer.
    confirm = read_json(sandbox_copy / "outbox" / "reply-mail-001.json")
    assert confirm["to"] == "andini@lumenstudio.example"
    assert "14:00" in confirm["body"]
    faq_reply = read_json(sandbox_copy / "outbox" / "reply-mail-003.json")
    assert faq_reply["to"] == "citra@lumenstudio.example"
    assert "sunrise-atelier-42" in faq_reply["body"]

    # State: archives, the two human hand-offs, and the follow-up entry.
    state = read_json(sandbox_copy / "state.json")
    assert set(state["archived"]) == {"mail-004", "mail-005"}
    needs = {item["id"]: item["reason"] for item in state["needs_human"]}
    assert set(needs) == {"mail-002", "mail-006"}
    assert "conflict" in needs["mail-002"]
    assert len(state["followups"]) == 1
    assert state["followups"][0]["email_id"] == "mail-001"

    # Trace: a complete audit trail exists for the run.
    trace_text = agent.trace.path.read_text(encoding="utf-8")
    types = [json.loads(line)["type"]
             for line in trace_text.splitlines() if line.strip()]
    assert types[0] == "observe"
    assert "act" in types and "decide" in types
    assert types[-1] == "summary"
    acts = [json.loads(line) for line in trace_text.splitlines()
            if line.strip() and json.loads(line)["type"] == "act"]
    assert {a["action"] for a in acts} >= {"book", "reply", "archive",
                                           "followup"}

    # Digest file was written.
    digests = list((sandbox_copy / "digests").glob("digest-*.md"))
    assert len(digests) == 1
    assert "BOOKED" in digests[0].read_text(encoding="utf-8")


def test_ambiguous_meeting_goes_to_human(agent, sandbox_copy):
    agent.run_once()
    state = read_json(sandbox_copy / "state.json")
    needs = {item["id"]: item["reason"] for item in state["needs_human"]}
    assert "mail-006" in needs
    assert "vague" in needs["mail-006"]
    # And nothing was booked from the ambiguous email.
    events = read_json(sandbox_copy / "calendar.json")["events"]
    assert not [e for e in events if e.get("source_email") == "mail-006"]


def test_second_run_is_idempotent(agent):
    first = agent.run_once()
    second = agent.run_once()
    assert first["processed"] == 6
    assert second["processed"] == 0
    assert second["booked"] == 0 and second["replied"] == 0
