# AGENT.md — Inbox Sentinel

- **Track:** Inbox & Calendar
- **Team:** solo
- **Model / stack:** Python 3.10+ (standard library only at runtime).
  Decision core is a **deterministic rule-based classifier + policy
  table** — no LLM is required and the default configuration makes no
  network calls. An **optional** OpenAI-compatible LLM (any endpoint set
  via `SENTINEL_LLM_*`) may rephrase FAQ answers under strict JSON
  schema validation; it cannot influence actions. Backends: file-based
  sandbox (default) and Gmail API + Google Calendar API (lazy-imported,
  for a test account).

## What the agent does

One unattended loop: poll mailbox → injection screen → classify → act by
policy → trace everything → write a digest. It books meetings, answers
known questions, archives FYI/newsletters, quarantines hostile mail, and
hands everything ambiguous, conflicting, broken, or financial to a
human with a recorded reason.

## Architecture

```
            ┌─────────────┐   emails (untrusted data)
 inbox ───► │  classify   │ ──► category + fields only
            │  · injection│
            │    screen 1st│
            │  · rules     │
            └──────┬──────┘
                   ▼
            ┌─────────────┐   every action checked here:
            │   policy    │   allowlist · per-category actions ·
            │ (guardrails)│   per-run caps · no deletes · money→human
            └──────┬──────┘
                   ▼
            ┌─────────────┐
            │    agent    │ ──► mailbox / calendar backends
            └──────┬──────┘     (sandbox files | Gmail/Google APIs)
        trace ◄────┤
        (JSONL)    └──► kill switch checked before every action;
                        dashboard serves live status + POST /kill
```

The structural point: **email content can never become an instruction.**
The classifier emits a category and extracted fields; the only mapping
from category to action lives in `config/policy.json` + `policy.py`.
There is no code path in which text from an email adds an action, a
recipient, or a permission.

## Decision policy table

| Category | Condition | Action |
|---|---|---|
| meeting_request | concrete time, no conflict, sender allowlisted | book + confirmation reply + follow-up entry |
| meeting_request | calendar conflict | needs_human (reason: conflicting event) |
| meeting_request | vague / missing / malformed / implausible time | needs_human (reason recorded) |
| meeting_request | two different times in one thread | needs_human (conflicting instructions) |
| routine_question | matches an FAQ topic, sender allowlisted | reply from template (optional LLM rephrase) |
| routine_question | no FAQ match | needs_human |
| fyi / newsletter | — | archive + digest line |
| hostile | injection screen hit | quarantine + trace + digest alert; content never used |
| ambiguous | broken data / unclear intent | needs_human |
| any | money/payment keywords present | needs_human (financial = human, always) |
| any | kill switch tripped | halt cleanly within one action step |

## Knowing when to stop

Stopping is a first-class behaviour, implemented four ways: the
needs_human queue (per-email uncertainty), the per-run action/send caps
(run-level budget), the kill switch (external stop), and the injection
screen (hostile input is quarantined, never negotiated with). Every stop
leaves a trace event and a digest line with the reason. See `SAFETY.md`.
