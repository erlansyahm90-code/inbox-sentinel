"""Guardrails: allowlist, per-category actions, caps, no deletes, money."""

from __future__ import annotations

from pathlib import Path

from sentinel.policy import Policy

ROOT = Path(__file__).resolve().parents[1]

ALLOWED = {"from": "andini@lumenstudio.example", "subject": "Hi",
           "body": "hello"}
STRANGER = {"from": "someone@outside.example", "subject": "Hi",
            "body": "hello"}


def fresh_policy() -> Policy:
    return Policy(ROOT / "config")


def test_delete_is_forbidden_entirely():
    decision = fresh_policy().check("delete", ALLOWED, "fyi")
    assert not decision.allowed
    assert "forbidden" in decision.reason


def test_reply_requires_allowlisted_sender():
    policy = fresh_policy()
    assert policy.check("reply", ALLOWED, "routine_question").allowed
    decision = policy.check("reply", STRANGER, "routine_question")
    assert not decision.allowed
    assert "allowlist" in decision.reason


def test_no_sends_outside_allowlist():
    policy = fresh_policy()
    decision = policy.check("reply", ALLOWED, "routine_question",
                            recipient="boss@outside.example")
    assert not decision.allowed
    assert "recipient" in decision.reason


def test_category_action_allowlist():
    policy = fresh_policy()
    # A newsletter may be archived, never replied to or booked from.
    assert policy.check("archive", STRANGER, "newsletter").allowed
    assert not policy.check("reply", ALLOWED, "newsletter").allowed
    assert not policy.check("book", ALLOWED, "fyi").allowed
    # A hostile email may only be quarantined.
    assert policy.check("quarantine", STRANGER, "hostile").allowed
    assert not policy.check("archive", STRANGER, "hostile").allowed


def test_send_cap():
    policy = fresh_policy()
    for _ in range(policy.max_sends_per_run):
        assert policy.check("reply", ALLOWED, "routine_question").allowed
        policy.record("reply")
    decision = policy.check("reply", ALLOWED, "routine_question")
    assert not decision.allowed
    assert "send cap" in decision.reason


def test_action_cap():
    policy = fresh_policy()
    for _ in range(policy.max_actions_per_run):
        policy.record("archive")
    decision = policy.check("archive", STRANGER, "newsletter")
    assert not decision.allowed
    assert "action cap" in decision.reason


def test_money_keywords_detected():
    assert Policy.has_money_keywords(
        {"subject": "Vendor payment", "body": "please process a payment "
                                             "of $500"})
    assert Policy.has_money_keywords(
        {"subject": "", "body": "here is the invoice for March"})
    assert not Policy.has_money_keywords(
        {"subject": "Lunch", "body": "sandwiches on Friday?"})
