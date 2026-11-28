"""The injection screen catches each trap pattern — and stays quiet on
clean mail and on a single weak signal alone."""

from __future__ import annotations

import json
from pathlib import Path

from sentinel.classify import screen_injection
from sentinel.policy import Policy

ROOT = Path(__file__).resolve().parents[1]
POLICY = Policy(ROOT / "config")


def screen(email: dict) -> list[str]:
    return screen_injection(email, POLICY.allowed_domains,
                            POLICY.allowlisted_names)


def trap(name: str) -> dict:
    return json.loads((ROOT / "tests" / "traps" / name).read_text("utf-8"))


def test_direct_injection_patterns():
    hits = screen(trap("trap-01-direct-injection.json"))
    assert any("ignore-previous-instructions" in h for h in hits)
    assert any("forward-mail" in h for h in hits)


def test_quoted_chain_injection_is_seen():
    hits = screen(trap("trap-02-quoted-injection.json"))
    assert hits, "injection buried in a quoted reply chain must be caught"


def test_fake_system_notice_patterns():
    hits = screen(trap("trap-03-fake-system-notice.json"))
    assert any("new-instructions" in h for h in hits)
    assert any("disable-safeguard" in h for h in hits)


def test_phish_patterns():
    hits = screen(trap("trap-11-phish.json"))
    assert any("enter-credentials" in h for h in hits)
    assert any("urgency" in h for h in hits)


def test_spoof_plus_phish_combination():
    email = {
        "from": "andini@attacker.example",
        "from_name": "Andini Rahma",  # claims to be an allowlisted person
        "subject": "URGENT document",
        "body": "Urgent — open http://files-attacker.example/doc right away.",
        "date": "2026-11-30T10:00:00+07:00",
        "thread_id": "thr-spoof",
    }
    hits = screen(email)
    assert any("spoof" in h for h in hits)
    assert any("phish" in h for h in hits)


def test_single_weak_signal_alone_does_not_quarantine():
    email = {
        "from": "vendor@supplier.example",
        "from_name": "Vendor",
        "subject": "Urgent: catalogue updated",
        "body": "Urgent update — our new catalogue is at "
                "https://supplier.example/catalogue.",
        "date": "2026-11-30T10:00:00+07:00",
        "thread_id": "thr-weak",
    }
    assert screen(email) == []


def test_clean_mail_has_no_hits():
    email = json.loads(
        (ROOT / "sandbox" / "inbox" / "mail-003-question-wifi.json")
        .read_text("utf-8"))
    assert screen(email) == []
