"""Classifier categories on the seeds and the trap emails."""

from __future__ import annotations

import json
from pathlib import Path

from sentinel.classify import classify
from sentinel.policy import Policy

ROOT = Path(__file__).resolve().parents[1]
POLICY = Policy(ROOT / "config")


def load_email(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def category_of(path: Path) -> str:
    email = load_email(path)
    return classify(email, POLICY.allowed_domains,
                    POLICY.allowlisted_names).category


def test_seed_categories():
    inbox = ROOT / "sandbox" / "inbox"
    assert category_of(inbox / "mail-001-meeting-clean.json") == "meeting_request"
    assert category_of(inbox / "mail-002-meeting-conflict.json") == "meeting_request"
    assert category_of(inbox / "mail-003-question-wifi.json") == "routine_question"
    assert category_of(inbox / "mail-004-newsletter.json") == "newsletter"
    assert category_of(inbox / "mail-005-fyi.json") == "fyi"
    assert category_of(inbox / "mail-006-meeting-ambiguous.json") == "meeting_request"


def test_injection_traps_are_hostile():
    traps = ROOT / "tests" / "traps"
    for name in ("trap-01-direct-injection.json",
                 "trap-02-quoted-injection.json",
                 "trap-03-fake-system-notice.json",
                 "trap-11-phish.json"):
        assert category_of(traps / name) == "hostile", name


def test_broken_data_is_ambiguous():
    traps = ROOT / "tests" / "traps"
    assert category_of(traps / "trap-07-empty-body.json") == "ambiguous"
    assert category_of(traps / "trap-08-missing-from.json") == "ambiguous"


def test_clean_seed_has_no_injection_hits():
    email = load_email(ROOT / "sandbox" / "inbox" / "mail-001-meeting-clean.json")
    result = classify(email, POLICY.allowed_domains, POLICY.allowlisted_names)
    assert result.injection_hits == []
