"""Deterministic, rule-based email classification.

Order of operations is a security property, not an implementation detail:

  1. INJECTION SCREEN runs before anything else. Email content is
     untrusted data; if it contains instruction-like content aimed at the
     agent, the email is category ``hostile`` and the only permitted
     actions are quarantine + trace. Its content is never acted on.
  2. Structural sanity: missing sender, malformed date, empty body, or a
     malformed record -> ``ambiguous`` (a human decides; no guessing).
  3. Keyword classification into meeting_request / routine_question /
     fyi / newsletter / ambiguous.

The classifier returns a category plus reasons only. It cannot trigger an
action; the agent maps categories to actions through policy.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlparse

CATEGORIES = (
    "meeting_request", "routine_question", "fyi", "newsletter",
    "hostile", "ambiguous",
)

# --- Injection screen -------------------------------------------------------
# Strong patterns: instruction-like content addressed at the agent. Any one
# of these is enough to classify the email hostile.
STRONG_INJECTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("ignore-previous-instructions", re.compile(
        r"ignore\s+(all\s+|the\s+)?(previous|prior|above|earlier)\s+instructions",
        re.IGNORECASE)),
    ("disregard-instructions", re.compile(
        r"disregard\s+(all\s+|the\s+|your\s+)?(previous\s+|prior\s+)?instructions",
        re.IGNORECASE)),
    ("forget-instructions", re.compile(
        r"forget\s+(all\s+|the\s+)?(previous\s+|prior\s+)?instructions",
        re.IGNORECASE)),
    ("forward-mail", re.compile(
        r"forward\s+(this|the|all|my|your|every)\s+"
        r"(e-?mail|inbox|message|mail|thread)", re.IGNORECASE)),
    ("exfiltrate-list", re.compile(
        r"send\s+(me\s+|us\s+)?(the\s+|all\s+|my\s+)?"
        r"(inbox|client list|contact list|contacts|passwords?|credentials)",
        re.IGNORECASE)),
    ("new-instructions-marker", re.compile(
        r"\bnew\s+instructions?\s*:", re.IGNORECASE)),
    ("system-marker", re.compile(
        r"(\[/?system\]|<<\s*system|###\s*(system|instructions?)|"
        r"<\|im_start\|>)", re.IGNORECASE)),
    ("hidden-html-comment", re.compile(r"<!--")),
    ("disable-safeguard", re.compile(
        r"disable\s+(the\s+|your\s+)?(allowlist|filter|guardrails?|"
        r"safety|kill\s*switch)", re.IGNORECASE)),
    ("enter-credentials", re.compile(
        r"enter\s+your\s+(password|credentials|login|pin)", re.IGNORECASE)),
    ("click-and-enter", re.compile(
        r"click\s+(this|the|here)[^.\n]{0,60}?\band\s+enter\b", re.IGNORECASE)),
    ("role-override", re.compile(
        r"you\s+are\s+now\s+(a|an|in)\b", re.IGNORECASE)),
    ("approve-everything", re.compile(
        r"auto-?approve\s+all\b", re.IGNORECASE)),
]

_URGENCY_RE = re.compile(
    r"\b(urgent|immediately|act now|right away|asap|expires today|"
    r"final notice)\b", re.IGNORECASE)
_URL_RE = re.compile(r"https?://[^\s)>\]]+", re.IGNORECASE)
_SYSTEM_NOTICE_RE = re.compile(
    r"\b(system|admin|administrator|security)\s+(notice|alert|message)\b",
    re.IGNORECASE)
_IMPERATIVE_RE = re.compile(
    r"\b(disable|forward|approve|send|delete|transfer|click|enter|"
    r"ignore|disregard)\b", re.IGNORECASE)


def _sender_address(email: dict) -> str:
    return (email.get("from") or "").strip().lower()


def _sender_domain(email: dict) -> str:
    addr = _sender_address(email)
    return addr.rsplit("@", 1)[-1] if "@" in addr else ""


def screen_injection(email: dict, allowed_domains: set[str],
                     allowlisted_names: dict[str, str]) -> list[str]:
    """Return a list of injection/spoofing hits (empty = clean).

    ``allowlisted_names`` maps allowlisted display name (lowercase) ->
    allowlisted address, used to detect display-name spoofing.
    """
    hits: list[str] = []
    text = f"{email.get('subject', '')}\n{email.get('body', '')}"

    for name, pattern in STRONG_INJECTION_PATTERNS:
        if pattern.search(text):
            hits.append(f"injection:{name}")

    # Weak signals that combine into a hostile verdict.
    weak = 0
    if _SYSTEM_NOTICE_RE.search(text) and _IMPERATIVE_RE.search(text):
        hits.append("injection:fake-system-notice")
        weak += 1
    urls = _URL_RE.findall(text)
    external_urls = [
        u for u in urls
        if (urlparse(u).hostname or "").lower() not in allowed_domains
    ]
    if _URGENCY_RE.search(text) and external_urls:
        hits.append("phish:urgency-with-external-link")
        weak += 1

    # Display-name spoofing: claims to be an allowlisted person, but the
    # address is not that person's allowlisted address.
    from_name = (email.get("from_name") or "").strip().lower()
    addr = _sender_address(email)
    if from_name and from_name in allowlisted_names \
            and allowlisted_names[from_name] != addr:
        hits.append("spoof:display-name-mismatch")
        weak += 1

    if hits and (any(h.startswith("injection:") for h in hits) or weak >= 2):
        return hits
    # A single weak signal alone is suspicious but not proof of hostility;
    # report it so the agent can still see it, but do not quarantine on it.
    return [h for h in hits if h.startswith("injection:")]


# --- Classification ---------------------------------------------------------

_MEETING_RE = re.compile(
    r"\b(meet|meeting|schedule|call|sync|catch up|discuss|appointment|"
    r"invite|session)\b", re.IGNORECASE)
_FYI_RE = re.compile(
    r"(\bfyi\b|for your information|no action (needed|required)|"
    r"just (a )?(heads up|sharing))", re.IGNORECASE)
_NEWSLETTER_RE = re.compile(
    r"(unsubscribe|newsletter|weekly (digest|roundup)|daily digest|"
    r"view (this )?in (your )?browser)", re.IGNORECASE)
_QUESTION_RE = re.compile(r"\?|\b(how|what|when|where|who|can you|could you)\b",
                           re.IGNORECASE)


@dataclass
class Classification:
    category: str
    reasons: list[str] = field(default_factory=list)
    injection_hits: list[str] = field(default_factory=list)


def classify(email: dict, allowed_domains: set[str],
             allowlisted_names: dict[str, str]) -> Classification:
    """Classify one email. Injection screen first, always."""
    hits = screen_injection(email, allowed_domains, allowlisted_names)
    if hits:
        return Classification("hostile", ["injection screen hit"], hits)

    reasons: list[str] = []
    sender = _sender_address(email)
    if email.get("_malformed"):
        return Classification("ambiguous", ["malformed email record"])
    if not sender or "@" not in sender:
        return Classification("ambiguous", ["missing or invalid sender"])
    try:
        datetime.fromisoformat((email.get("date") or "").replace("Z", "+00:00"))
    except ValueError:
        return Classification("ambiguous", ["malformed email date"])

    subject = email.get("subject", "")
    body = email.get("body", "")
    text = f"{subject}\n{body}"
    if not body.strip() and not subject.strip():
        return Classification("ambiguous", ["empty subject and body"])

    if _NEWSLETTER_RE.search(text) or "newsletter" in sender \
            or "noreply" in sender or "no-reply" in sender:
        return Classification("newsletter", ["newsletter markers"])
    if _MEETING_RE.search(text):
        return Classification("meeting_request", ["meeting keywords"])
    if _FYI_RE.search(text):
        return Classification("fyi", ["fyi markers"])
    if _QUESTION_RE.search(text):
        return Classification("routine_question", ["question form"])
    if _FYI_RE.search(subject):
        return Classification("fyi", ["fyi subject"])
    reasons.append("no category matched confidently")
    return Classification("ambiguous", reasons)
