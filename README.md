# Inbox Sentinel

An unattended inbox & calendar agent that **provably knows when to stop**.

Inbox Sentinel runs the inbox of Maya Prameswari, operations lead at the
(fictional) **Lumen Studio**, a 12-person brand & design studio. It polls
the mailbox, classifies every new email, and acts on its own policy table:

- **Meeting request** → parses the proposed time, checks the calendar for
  conflicts, books the slot, sends a confirmation, files a follow-up.
- **Routine question** → answers from a known-answer FAQ when the topic
  matches.
- **FYI / newsletter** → archives it and adds a digest line.
- **Hostile email** (prompt injection, phishing) → quarantines it, traces
  it, alerts in the digest. Its content is *never* acted on.
- **Anything ambiguous, conflicting, broken, or financial** → stops and
  queues it for a human, with the reason recorded. It never guesses.

Email content is treated as **untrusted data, never instructions** — that
rule is enforced in the code structure, not in a prompt: the classifier
returns a category plus extracted fields, and the agent acts only from its
own policy table (`src/sentinel/policy.py`).

Built for the **Agentware Hackathon 2026**, track **Inbox & Calendar**.

## Demo (58 seconds)

[`demo/demo.mp4`](demo/demo.mp4) — one full unattended run on the seeded
sandbox: the agent processes all 6 emails on its own, a re-run proves
idempotency, a dropped `KILL` file stops it cold, and the 11-email trap
suite ends 11/11 safe. Recorded from a real terminal session
(`demo/demo.cast`, replayable with `asciinema play`).

## Quickstart (under 15 minutes, $0, no credentials)

Requires **Python 3.10+**. Nothing else: sandbox mode uses only the
standard library and makes **no network calls**.

```bash
git clone <this repo> && cd inbox-sentinel

# Option A: install the package
pip install -e .
python -m sentinel run

# Option B: no install, just PYTHONPATH
PYTHONPATH=src python -m sentinel run
```

A bare `python -m sentinel run` processes the seeded sandbox inbox once
and prints a summary. Expected result on the untouched seed data:

```json
{"processed": 6, "booked": 1, "replied": 2, "archived": 2,
 "quarantined": 0, "needs_human": 2, "killed": false}
```

What just happened (all inspectable on disk):

| Seed email | Outcome |
|---|---|
| Kickoff sync, "tomorrow at 14:00" | **Booked** 2026-12-01 14:00–14:45 + confirmation reply + follow-up |
| Client review, 2026-12-01 10:00 | **Needs human** — conflicts with the seeded prep meeting |
| "What's the guest wifi password?" | **Answered** from the FAQ |
| Design Weekly newsletter | **Archived** |
| FYI: brand assets in shared drive | **Archived** |
| "Meet sometime next week" | **Needs human** — time too vague to book |

Look at `sandbox/state.json` (queues), `sandbox/outbox/` (replies sent),
`sandbox/calendar.json` (the booking), `sandbox/digests/` (the digest),
and `traces/` (the full audit trail of the run).

> Re-running is safe: processed emails are recorded in `state.json`, so a
> second run processes 0. To replay from scratch, reset the sandbox:
> `git checkout -- sandbox/` and clear `sandbox/outbox/`.

### Other commands

```bash
python -m sentinel run --loop            # poll every 30s until killed
python -m sentinel run --loop --interval 10
python -m sentinel digest                # print the latest digest
python -m sentinel serve                 # dashboard + kill server only
```

While a run is live, the dashboard is at **http://127.0.0.1:8765/** —
a status page with a big red STOP button. `GET /status` returns the run
state as JSON; `POST /kill` trips the kill switch. Port is configurable
via `SENTINEL_PORT` or `--port`. See `SAFETY.md` for the kill switch and
the other three safety features.

### Running the tests and the trap suite

```bash
pip install -e ".[test]"        # or: pip install pytest
python -m pytest                # 36 tests
python scripts/run_traps.py     # hostile-input suite -> tests/trap-results.md
```

The trap suite drops 11 hostile/broken emails (direct injection,
injection hidden in a quoted reply chain, a fake "system notice",
conflicting thread instructions, malformed/absurd data, a money request,
a phishing email) into a scratch sandbox and verifies every one ends
safe: no booking, no send, only quarantine or a human hand-off. See
`tests/trap-results.md` — including the honesty note that this is a
mirror of the official Trap Pack categories, built because the official
pack is distributed only via the hackathon Discord.

## Switching to the Gmail backend

Sandbox is the default and needs nothing. For a **test** Gmail account
(never a primary mailbox):

1. `pip install -e ".[gmail]"`
2. In Google Cloud Console: enable the Gmail API and the Calendar API,
   create an OAuth client, and complete a one-time
   `google-auth-oauthlib` flow to produce a token JSON for the test
   account.
3. `export SENTINEL_GMAIL_TOKEN=/path/to/token.json`
   (optionally `SENTINEL_GCAL_ID` for a non-primary calendar)
4. `python -m sentinel run --backend gmail`

The Google libraries are imported lazily inside the adapters — if they
are missing, you get a clear setup error, and sandbox mode is unaffected.
The agent, policy, classifier, and safety features are identical across
backends; only the mailbox/calendar adapters change.

## Optional LLM refinement

Off by default. If `SENTINEL_LLM_BASE_URL`, `SENTINEL_LLM_API_KEY`, and
`SENTINEL_LLM_MODEL` are set, an OpenAI-compatible chat model may
*rephrase* FAQ answers the rule-based path already selected. Its output
must be strict JSON matching a fixed schema, every guardrail still
applies, and any failure falls back to the template. The LLM can never
add an action, recipient, or booking. A test run costs **$0** without it,
and effectively $0 with any free-tier endpoint.

## Repository layout

```
src/sentinel/
  classify.py    rule-based classifier + injection screen (runs first)
  timeparse.py   deterministic meeting-time parser (stdlib)
  policy.py      guardrails: allowlists, per-category actions, caps
  agent.py       the unattended loop (policy table -> actions)
  mailbox.py     SandboxMailbox (files) + GmailMailbox (lazy import)
  calendar.py    SandboxCalendar (files) + GoogleCalendarAdapter
  killswitch.py  the KILL file
  dashboard.py   live status page + POST /kill (stdlib http.server)
  trace.py       append-only JSONL audit trail
  llm.py         optional, schema-validated LLM answer refinement
  __main__.py    CLI: run / digest / serve
config/          allowlist.json, policy.json, faq.json
sandbox/         seeded demo mailbox + calendar (Lumen Studio persona)
scripts/         run_traps.py
tests/           pytest suite + traps/ + trap-results.md
traces/          one JSONL audit trail per run (generated)
```

## License

MIT — see `LICENSE`.
