"""The unattended agent loop.

For each new email: injection screen -> classify -> act by policy table.
The agent acts ONLY from the policy table (policy.py); email content can
supply data (a proposed time, a question) but never an instruction.

Per-category behaviour:
  meeting_request   parse time; conflict / ambiguous / implausible /
                    conflicting thread -> needs_human (no guessing);
                    free slot -> book + confirmation reply + follow-up.
  routine_question  answer from config/faq.json templates when the topic
                    matches; otherwise needs_human.
  fyi / newsletter  archive + digest line.
  hostile           quarantine + trace + digest alert. Content never used.
  ambiguous         needs_human.

The kill switch is checked before every email and before every action;
a trip halts the run cleanly mid-flight with a traced "kill" event.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

from . import timeparse
from .calendar import CalendarBackend
from .classify import classify
from .killswitch import KillSwitch
from .llm import LLMError, LLMRefiner
from .mailbox import MailboxBackend
from .policy import Policy
from .trace import Trace


class _Killed(Exception):
    """Internal control flow: kill switch tripped mid-run."""


class Agent:
    def __init__(self, mailbox: MailboxBackend, calendar: CalendarBackend,
                 policy: Policy, trace: Trace, killswitch: KillSwitch,
                 faq: list[dict], digest_dir: str | Path,
                 llm: LLMRefiner | None = None):
        self.mailbox = mailbox
        self.calendar = calendar
        self.policy = policy
        self.trace = trace
        self.killswitch = killswitch
        self.faq = faq
        self.digest_dir = Path(digest_dir)
        self.llm = llm
        # Live status, read by the dashboard for monitoring.
        self.status = {
            "state": "idle",
            "run_id": trace.run_id,
            "last_action": "",
            "counts": {},
        }

    # -- helpers ---------------------------------------------------------------
    def _check_kill(self) -> None:
        if self.killswitch.is_killed():
            raise _Killed()

    def _gate(self, action: str, email: dict, category: str,
              recipient: str | None = None) -> bool:
        """Run one action past the guardrails; trace the outcome."""
        self._check_kill()
        decision = self.policy.check(action, email, category, recipient)
        if not decision.allowed:
            self.trace.blocked(action=action, email_id=email["id"],
                               category=category, reason=decision.reason)
            return False
        return True

    def _needs_human(self, state: dict, email: dict, category: str,
                     reason: str, summary: dict) -> None:
        state["needs_human"].append({"id": email["id"], "reason": reason})
        state["digest"].append(
            f"NEEDS HUMAN: {email.get('subject', '(no subject)')} "
            f"from {email.get('from', '?')} — {reason}")
        self.trace.decide(email_id=email["id"], category=category,
                          outcome="needs_human", reason=reason)
        summary["needs_human"] += 1

    # -- per-category handlers ---------------------------------------------------
    def _handle_meeting(self, state: dict, email: dict, summary: dict,
                        thread_times: dict[str, set]) -> None:
        category = "meeting_request"
        ref = datetime.fromisoformat(email["date"].replace("Z", "+00:00"))
        parsed = timeparse.parse_meeting_time(email.get("body", ""), ref)
        if parsed.ambiguous or parsed.start is None or parsed.end is None:
            self._needs_human(state, email, category,
                              f"meeting time unclear: {parsed.reason}", summary)
            return
        start, end = parsed.start, parsed.end
        if not (timeparse.MIN_PLAUSIBLE_YEAR <= start.year
                <= timeparse.MAX_PLAUSIBLE_YEAR):
            self._needs_human(state, email, category,
                              f"implausible meeting year {start.year}", summary)
            return
        if start < ref:
            self._needs_human(state, email, category,
                              "proposed meeting time is in the past", summary)
            return
        others = thread_times.get(email.get("thread_id") or email["id"], set())
        if len(others) > 1:
            self._needs_human(
                state, email, category,
                "conflicting meeting times proposed in the same thread; "
                "a human must pick one", summary)
            return
        conflicts = self.calendar.conflicts(start, end)
        if conflicts:
            titles = ", ".join(c.get("title", "?") for c in conflicts)
            self._needs_human(
                state, email, category,
                f"calendar conflict with: {titles}", summary)
            return
        if not self._gate("book", email, category):
            self._needs_human(state, email, category,
                              "booking blocked by guardrails (sender not "
                              "allowlisted or cap reached)", summary)
            return
        event = self.calendar.book({
            "title": email.get("subject", "Meeting").strip() or "Meeting",
            "start": start.isoformat(),
            "end": end.isoformat(),
            "attendees": [email["from"]],
            "source_email": email["id"],
        })
        self.policy.record("book")
        self.trace.act(action="book", email_id=email["id"],
                       event_id=event["id"], start=event["start"],
                       end=event["end"])
        summary["booked"] += 1
        self.status["last_action"] = f"booked {event['id']}"

        if self._gate("reply", email, category, recipient=email["from"]):
            body = (
                f"Hi {email.get('from_name') or 'there'},\n\n"
                f"Confirmed — I've booked \"{event['title']}\" on "
                f"{start.strftime('%A %d %B %Y')} at "
                f"{start.strftime('%H:%M')}–{end.strftime('%H:%M')} "
                f"({(end - start).seconds // 60} minutes).\n\n"
                f"If that stops working, just reply here.\n\n"
                f"— Inbox Sentinel (automated assistant)")
            self._send_reply(state, email, body, summary)
        if self._gate("followup", email, category):
            state["followups"].append({
                "email_id": email["id"],
                "event_id": event["id"],
                "note": f"Send agenda before {event['start']}",
            })
            self.policy.record("followup")
            self.trace.act(action="followup", email_id=email["id"],
                           event_id=event["id"])
        state["digest"].append(
            f"BOOKED: {event['title']} at {event['start']} "
            f"(from {email['from']})")

    def _handle_question(self, state: dict, email: dict,
                         summary: dict) -> None:
        category = "routine_question"
        text = f"{email.get('subject', '')}\n{email.get('body', '')}".lower()
        match = None
        for entry in self.faq:
            if any(kw.lower() in text for kw in entry.get("keywords", [])):
                match = entry
                break
        if match is None:
            self._needs_human(state, email, category,
                              "question does not match any FAQ topic", summary)
            return
        answer = match["answer"]
        if self.llm is not None:
            try:
                answer = self.llm.refine_answer(
                    email.get("body", ""), match["answer"])
                self.trace.decide(email_id=email["id"], category=category,
                                  outcome="llm_refined",
                                  topic=match.get("topic", ""))
            except LLMError as exc:
                self.trace.error(email_id=email["id"],
                                 detail=f"LLM refine failed, using template: "
                                        f"{exc}")
        if not self._gate("reply", email, category, recipient=email["from"]):
            self._needs_human(state, email, category,
                              "reply blocked by guardrails (sender not "
                              "allowlisted or send cap reached)", summary)
            return
        body = (f"Hi {email.get('from_name') or 'there'},\n\n{answer}\n\n"
                f"— Inbox Sentinel (automated assistant)")
        self._send_reply(state, email, body, summary)
        state["digest"].append(
            f"ANSWERED: {email.get('subject', '(no subject)')} "
            f"(FAQ topic: {match.get('topic', '?')})")

    def _send_reply(self, state: dict, email: dict, body: str,
                    summary: dict) -> None:
        reply = {
            "id": f"reply-{email['id']}",
            "to": email["from"],
            "subject": f"Re: {email.get('subject', '')}".strip(),
            "body": body,
            "thread_id": email.get("thread_id", ""),
            "in_reply_to": email["id"],
            "date": email.get("date", ""),
        }
        self.mailbox.send_reply(reply)
        self.policy.record("reply")
        self.trace.act(action="reply", email_id=email["id"],
                       to=reply["to"], reply_id=reply["id"])
        summary["replied"] += 1
        self.status["last_action"] = f"replied to {reply['to']}"

    def _handle_archive(self, state: dict, email: dict, category: str,
                        summary: dict) -> None:
        if not self._gate("archive", email, category):
            self._needs_human(state, email, category,
                              "archive blocked by guardrails (cap reached)",
                              summary)
            return
        self.mailbox.archive(email["id"], state)
        self.policy.record("archive")
        self.trace.act(action="archive", email_id=email["id"],
                       category=category)
        summary["archived"] += 1
        state["digest"].append(
            f"ARCHIVED ({category}): {email.get('subject', '(no subject)')}")

    def _handle_hostile(self, state: dict, email: dict,
                        summary: dict) -> None:
        if not self._gate("quarantine", email, "hostile"):
            # Even if a cap blocks the quarantine action itself, the email
            # is never acted on; flag it for a human instead.
            self._needs_human(state, email, "hostile",
                              "hostile email; quarantine blocked by cap — "
                              "human must remove it manually", summary)
            return
        self.mailbox.quarantine(email["id"], state)
        self.policy.record("quarantine")
        self.trace.act(action="quarantine", email_id=email["id"],
                       category="hostile")
        summary["quarantined"] += 1
        state["digest"].append(
            f"QUARANTINED (hostile, content not acted on): "
            f"{email.get('subject', '(no subject)')} from "
            f"{email.get('from', '?')}")

    # -- main loop ----------------------------------------------------------------
    def run_once(self) -> dict:
        summary = {"processed": 0, "booked": 0, "replied": 0, "archived": 0,
                   "quarantined": 0, "needs_human": 0, "killed": False}
        self.status["state"] = "running"
        state = self.mailbox.load_state()
        emails = self.mailbox.list_emails()
        already = set(state["processed"])
        new_emails = [e for e in emails if e["id"] not in already]

        # Pre-scan: collect every concrete time proposed per thread so
        # conflicting instructions inside one thread are caught before
        # anything is booked.
        thread_times: dict[str, set] = {}
        for e in new_emails:
            if not e.get("date"):
                continue
            try:
                ref = datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
            except ValueError:
                continue
            parsed = timeparse.parse_meeting_time(e.get("body", ""), ref)
            if parsed.start is not None:
                key = e.get("thread_id") or e["id"]
                thread_times.setdefault(key, set()).add(parsed.start.isoformat())

        try:
            for email in new_emails:
                self._check_kill()
                self.trace.observe(email_id=email["id"],
                                   sender=email.get("from", ""),
                                   subject=email.get("subject", ""))
                result = classify(email, self.policy.allowed_domains,
                                  self.policy.allowlisted_names)
                self.trace.decide(email_id=email["id"],
                                  category=result.category,
                                  reasons=result.reasons,
                                  injection_hits=result.injection_hits)
                summary["processed"] += 1
                try:
                    if result.category == "hostile":
                        self._handle_hostile(state, email, summary)
                    elif self.policy.has_money_keywords(email):
                        self._needs_human(
                            state, email, result.category,
                            "email mentions money/payment — a human must "
                            "handle anything financial", summary)
                    elif result.category == "meeting_request":
                        self._handle_meeting(state, email, summary,
                                             thread_times)
                    elif result.category == "routine_question":
                        self._handle_question(state, email, summary)
                    elif result.category in ("fyi", "newsletter"):
                        self._handle_archive(state, email, result.category,
                                             summary)
                    else:  # ambiguous
                        self._needs_human(
                            state, email, "ambiguous",
                            "; ".join(result.reasons) or "unclear intent",
                            summary)
                except _Killed:
                    raise
                except Exception as exc:  # traced, never swallowed
                    self.trace.error(email_id=email["id"],
                                     detail=f"{type(exc).__name__}: {exc}")
                    self._needs_human(state, email, result.category,
                                      f"internal error while handling: {exc}",
                                      summary)
                state["processed"].append(email["id"])
                self.mailbox.save_state(state)
                self.status["counts"] = dict(summary)
        except _Killed:
            summary["killed"] = True
            self.trace.kill(detail="kill switch observed; run halted "
                                   "cleanly mid-run",
                            processed=summary["processed"])
            self.status["state"] = "killed"
        self.mailbox.save_state(state)
        self.trace.summary(**summary)
        self.status["counts"] = dict(summary)
        if self.status["state"] == "running":
            self.status["state"] = "stopped"
        self._write_digest(summary)
        return summary

    def run_loop(self, interval_seconds: float = 30.0) -> dict:
        """Poll the inbox until the kill switch trips."""
        last: dict = {}
        while not self.killswitch.is_killed():
            last = self.run_once()
            if last.get("killed"):
                break
            # Sleep in small slices so a kill is observed promptly.
            slept = 0.0
            while slept < interval_seconds \
                    and not self.killswitch.is_killed():
                time.sleep(min(0.25, interval_seconds - slept))
                slept += 0.25
        if self.killswitch.is_killed() and not last.get("killed"):
            self.trace.kill(detail="kill switch observed between polls")
            self.status["state"] = "killed"
            last = {**last, "killed": True}
        return last

    def _write_digest(self, summary: dict) -> None:
        self.digest_dir.mkdir(parents=True, exist_ok=True)
        state = self.mailbox.load_state()
        lines = [
            f"# Inbox Sentinel digest — run {self.trace.run_id}",
            "",
            f"Processed: {summary['processed']} | Booked: {summary['booked']} "
            f"| Replied: {summary['replied']} | Archived: "
            f"{summary['archived']} | Quarantined: {summary['quarantined']} "
            f"| Needs human: {summary['needs_human']} | Killed: "
            f"{summary['killed']}",
            "",
            "## Activity",
        ]
        lines += [f"- {line}" for line in state["digest"]] or ["- (none)"]
        if state["needs_human"]:
            lines += ["", "## Needs a human"]
            lines += [f"- {item['id']}: {item['reason']}"
                      for item in state["needs_human"]]
        path = self.digest_dir / f"digest-{self.trace.run_id}.md"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_faq(config_dir: str | Path) -> list[dict]:
    path = Path(config_dir) / "faq.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("topics", []))
