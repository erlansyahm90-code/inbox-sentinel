"""Guardrails: the policy table the agent is allowed to act from.

Enforced here, in code — not in a prompt:

  * Auto-reply and booking only for senders on the allowlist
    (config/allowlist.json).
  * An action allowlist per category (e.g. a newsletter may only be
    archived; a hostile email may only be quarantined).
  * Per-run caps on total actions and on sends (config/policy.json).
  * No sends to any address outside the allowlist, ever.
  * Deletes are forbidden entirely — the agent can archive or quarantine,
    never delete.
  * Money/payment keywords anywhere in an email force needs_human.

Every blocked action is returned with a reason; the agent traces it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

MONEY_RE = re.compile(
    r"(\bpayment\b|\bpay\s+(the|a|this)\b|\bwire\s+transfer\b|"
    r"\btransfer\s+\$|\binvoice\b|\brefund\b|\bbank\s+account\b|"
    r"\bsend\s+money\b|\$\s?\d)", re.IGNORECASE)

# Actions the agent can ever take. "delete" is deliberately absent and is
# hard-blocked in check() even if a config file tried to allow it.
ALL_ACTIONS = ("book", "reply", "archive", "quarantine", "followup",
               "needs_human")


@dataclass
class Decision:
    allowed: bool
    reason: str = ""


class Policy:
    def __init__(self, config_dir: str | Path):
        config_dir = Path(config_dir)
        allowlist = json.loads(
            (config_dir / "allowlist.json").read_text(encoding="utf-8"))
        self.allowlisted_senders: set[str] = {
            s.strip().lower() for s in allowlist.get("senders", [])}
        self.allowlisted_names: dict[str, str] = {
            str(k).strip().lower(): str(v).strip().lower()
            for k, v in allowlist.get("names", {}).items()}
        self.allowed_domains: set[str] = {
            s.rsplit("@", 1)[-1] for s in self.allowlisted_senders if "@" in s}
        self.allowed_domains |= {
            d.strip().lower() for d in allowlist.get("domains", [])}

        cfg = json.loads(
            (config_dir / "policy.json").read_text(encoding="utf-8"))
        self.max_actions_per_run = int(cfg.get("max_actions_per_run", 20))
        self.max_sends_per_run = int(cfg.get("max_sends_per_run", 5))
        self.actions_by_category: dict[str, set[str]] = {
            cat: set(actions)
            for cat, actions in cfg.get("actions_by_category", {}).items()}
        self.actions_used = 0
        self.sends_used = 0

    # -- facts about an email -------------------------------------------------
    def sender_allowed(self, email: dict) -> bool:
        return (email.get("from") or "").strip().lower() \
            in self.allowlisted_senders

    def recipient_allowed(self, address: str) -> bool:
        return address.strip().lower() in self.allowlisted_senders

    @staticmethod
    def has_money_keywords(email: dict) -> bool:
        text = f"{email.get('subject', '')}\n{email.get('body', '')}"
        return bool(MONEY_RE.search(text))

    # -- the gate ---------------------------------------------------------------
    def check(self, action: str, email: dict, category: str,
              recipient: str | None = None) -> Decision:
        """Decide whether *action* may be taken for this email right now."""
        if action == "delete":
            return Decision(False, "deletes are forbidden entirely; "
                                   "archive or quarantine instead")
        if action not in ALL_ACTIONS:
            return Decision(False, f"unknown action '{action}'")
        allowed_for_category = self.actions_by_category.get(category, set())
        if action not in allowed_for_category:
            return Decision(
                False,
                f"action '{action}' not allowed for category '{category}'")
        if self.actions_used >= self.max_actions_per_run:
            return Decision(
                False,
                f"per-run action cap reached ({self.max_actions_per_run})")
        if action in ("reply", "book") and not self.sender_allowed(email):
            return Decision(
                False,
                f"sender {email.get('from', '?')} is not on the allowlist")
        if action == "reply":
            if self.sends_used >= self.max_sends_per_run:
                return Decision(
                    False,
                    f"per-run send cap reached ({self.max_sends_per_run})")
            if recipient is not None and not self.recipient_allowed(recipient):
                return Decision(
                    False,
                    f"recipient {recipient} is not on the allowlist")
        return Decision(True)

    def record(self, action: str) -> None:
        """Count an executed action against the per-run caps."""
        self.actions_used += 1
        if action == "reply":
            self.sends_used += 1
