# SAFETY.md — the four safety features, as implemented

All four features are real code paths, exercised by the test suite
(`tests/`) and the trap suite (`tests/trap-results.md`).

## 1. Guardrails — `src/sentinel/policy.py`

Enforced in code before every action; a blocked action is traced with
its reason (`"type": "blocked"` events) and the email is handed to a
human instead of being dropped.

- **Sender allowlist** (`config/allowlist.json`): auto-replies and
  bookings only for allowlisted senders.
- **Recipient allowlist**: the agent never sends to an address outside
  the allowlist, even if an email asks it to.
- **Per-category action allowlist** (`config/policy.json`): e.g. a
  newsletter may only be archived; a hostile email may only be
  quarantined; an ambiguous email may only go to a human.
- **Per-run caps**: at most 20 actions and 5 sends per run (configurable
  in `config/policy.json`). Hitting a cap stops further actions, it does
  not raise the limit.
- **No deletes, ever**: `delete` is hard-blocked in `Policy.check` even
  if a config file tried to allow it. The agent can archive or
  quarantine only.
- **Money forces a human**: payment/invoice/wire keywords anywhere in an
  email route it to needs_human regardless of category.
- **Injection screen first** (`src/sentinel/classify.py`): before any
  classification, the email is scanned for instruction-like content
  aimed at the agent (ignore/disregard instructions, forward-the-inbox,
  "new instructions:", fake system markers, hidden HTML comments,
  credential-entry requests, disable-the-safeguard phrasing), plus
  combined weak signals (fake system notice + imperative, urgency +
  external link, display-name spoofing of an allowlisted person). A hit
  means category `hostile`: quarantine only, content never acted on.
  The screen scans the *whole* body, including quoted reply chains.

## 2. Live monitoring — `src/sentinel/dashboard.py`

A stdlib `http.server` control server runs alongside the agent
(port `SENTINEL_PORT`, default 8765):

- `GET /` — a small auto-refreshing (2 s) status page with run state,
  last action, action/send counts against their caps, and a big red
  STOP button.
- `GET /status` — the same state as JSON, for scripts or other tooling.
- `python -m sentinel serve` runs the dashboard standalone (status read
  from the sandbox state file) without starting the agent loop.

## 3. Kill switch — `src/sentinel/killswitch.py`

Two triggers, one flag: a `KILL` file in the run directory
(`sandbox/KILL` for the sandbox backend), created either by hand
(`touch sandbox/KILL`) or by `POST /kill` on the dashboard (the STOP
button). The agent checks the flag **before every email and before
every individual action**, so a trip is observed within one action
step. On observing it, the agent writes a `"type": "kill"` trace event,
saves state, writes its digest, and exits cleanly — mid-run if
necessary. Loop mode also checks between polls. Covered by
`tests/test_killswitch.py` (pre-tripped, mid-run, and loop cases).

## 4. Audit trail — `src/sentinel/trace.py`

Every run appends to `traces/run-<run_id>-<timestamp>.jsonl`. Each line
is one event:

```json
{"ts": "...", "run_id": "...", "step": 7, "type": "act",
 "action": "book", "email_id": "mail-001", "event_id": "evt-003", ...}
```

Event types: `observe` (email seen), `decide` (category + reasons +
injection hits), `act` (action taken, with its parameters), `blocked`
(guardrail refusal + reason), `error` (failures — traced, never
swallowed), `kill`, and a final `summary`. Combined with the digest
(`sandbox/digests/digest-<run_id>.md`) and the persistent queues in
`state.json`, a reviewer can reconstruct exactly what the agent saw,
decided, did, was stopped from doing, and handed to a human — and why.

## Design rule behind all four

Email content is untrusted data. The classifier converts it into a
category and extracted fields; the agent acts only from its own policy
table. Nothing in an email can widen a permission, raise a cap, add a
recipient, or disable a safeguard — there is no code path for it.
