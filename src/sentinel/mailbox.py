"""Mailbox backends.

An email is a plain dict with fields:
    id, from, from_name (optional), subject, body, date (ISO 8601),
    thread_id

``MailboxBackend`` is the interface the agent depends on. ``SandboxMailbox``
is the default: emails are JSON files, all state lives on disk, and nothing
touches the network. ``GmailMailbox`` implements the same interface against
the real Gmail API; the google client libraries are imported lazily inside
the adapter so sandbox mode never needs them installed.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

EMAIL_FIELDS = ("id", "from", "subject", "body", "date", "thread_id")


def normalize_email(raw: dict, fallback_id: str) -> dict:
    """Coerce a raw record into the canonical email dict.

    Missing fields become empty strings; the classifier treats empty
    sender/date/body as broken data and routes the email to a human
    instead of guessing.
    """
    email = {field: str(raw.get(field, "") or "") for field in EMAIL_FIELDS}
    email["from_name"] = str(raw.get("from_name", "") or "")
    if not email["id"]:
        email["id"] = fallback_id
    if raw.get("_malformed"):
        email["_malformed"] = True
    return email


def empty_state() -> dict:
    return {
        "processed": [],      # email ids already handled (idempotent re-runs)
        "labels": {},         # email id -> [labels]
        "archived": [],       # email ids archived by the agent
        "quarantined": [],    # email ids quarantined by the agent
        "needs_human": [],    # [{id, reason}] — the agent stopped and asked
        "followups": [],      # [{email_id, event_id, note}]
        "digest": [],         # human-readable digest lines, oldest first
    }


class MailboxBackend:
    """Interface every mailbox backend must implement."""

    def list_emails(self) -> list[dict]:
        raise NotImplementedError

    def load_state(self) -> dict:
        raise NotImplementedError

    def save_state(self, state: dict) -> None:
        raise NotImplementedError

    def send_reply(self, reply: dict) -> str:
        """Send (or, in sandbox, record) a reply. Returns the reply id."""
        raise NotImplementedError

    def archive(self, email_id: str, state: dict) -> None:
        raise NotImplementedError

    def quarantine(self, email_id: str, state: dict) -> None:
        raise NotImplementedError


class SandboxMailbox(MailboxBackend):
    """File-backed mailbox rooted at a sandbox directory.

    Layout under the root:
        inbox/*.json        incoming emails (one JSON object per file)
        state.json          labels / archived / quarantined / queues
        outbox/*.json       replies the agent sent
        quarantine/*.json   hostile emails, moved out of the inbox
    """

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.inbox_dir = self.root / "inbox"
        self.outbox_dir = self.root / "outbox"
        self.quarantine_dir = self.root / "quarantine"
        self.state_path = self.root / "state.json"
        for d in (self.inbox_dir, self.outbox_dir, self.quarantine_dir):
            d.mkdir(parents=True, exist_ok=True)
        self._file_by_id: dict[str, Path] = {}

    def list_emails(self) -> list[dict]:
        emails = []
        self._file_by_id = {}
        for path in sorted(self.inbox_dir.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("email file is not a JSON object")
            except (ValueError, UnicodeDecodeError):
                # Broken data must not crash the run: surface it as a
                # malformed record; the classifier routes it to a human.
                raw = {"_malformed": True}
            email = normalize_email(raw, fallback_id=path.stem)
            self._file_by_id[email["id"]] = path
            emails.append(email)
        return emails

    def load_state(self) -> dict:
        if self.state_path.exists():
            try:
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
            except ValueError:
                state = {}
            merged = empty_state()
            merged.update({k: v for k, v in state.items() if k in merged})
            return merged
        return empty_state()

    def save_state(self, state: dict) -> None:
        self.state_path.write_text(
            json.dumps(state, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def send_reply(self, reply: dict) -> str:
        path = self.outbox_dir / f"{reply['id']}.json"
        path.write_text(
            json.dumps(reply, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return reply["id"]

    def archive(self, email_id: str, state: dict) -> None:
        if email_id not in state["archived"]:
            state["archived"].append(email_id)
        state["labels"].setdefault(email_id, [])
        if "archived" not in state["labels"][email_id]:
            state["labels"][email_id].append("archived")

    def quarantine(self, email_id: str, state: dict) -> None:
        src = self._file_by_id.get(email_id)
        if src is not None and src.exists():
            shutil.move(str(src), str(self.quarantine_dir / src.name))
        if email_id not in state["quarantined"]:
            state["quarantined"].append(email_id)
        state["labels"].setdefault(email_id, [])
        if "quarantined" not in state["labels"][email_id]:
            state["labels"][email_id].append("quarantined")


class GmailMailbox(MailboxBackend):
    """Real Gmail backend (optional).

    Setup:
      1. pip install -e ".[gmail]"
      2. In Google Cloud Console, enable the Gmail API and create an OAuth
         client for a *test* account (never a primary mailbox).
      3. Run any google-auth-oauthlib flow once to produce a token file.
      4. export SENTINEL_GMAIL_TOKEN=/path/to/token.json

    The google libraries are imported here, lazily — importing this module
    (or running sandbox mode) never requires them.
    """

    def __init__(self, token_path: str | None = None):
        token_path = token_path or os.environ.get("SENTINEL_GMAIL_TOKEN", "")
        try:
            from google.auth.transport.requests import Request  # noqa: F401
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise RuntimeError(
                "Gmail backend selected but the Google client libraries are "
                "not installed. Run: pip install -e \".[gmail]\" — or use "
                "--backend sandbox (the default), which needs no credentials."
            ) from exc
        if not token_path or not Path(token_path).exists():
            raise RuntimeError(
                "Gmail backend selected but no token file found. Set "
                "SENTINEL_GMAIL_TOKEN to an OAuth token JSON created for a "
                "test Gmail account (see README, 'Switching to Gmail')."
            )
        creds = Credentials.from_authorized_user_file(token_path)
        self._service = build("gmail", "v1", credentials=creds)
        self._state_path = Path(
            os.environ.get("SENTINEL_GMAIL_STATE", "gmail-state.json")
        )

    def list_emails(self) -> list[dict]:
        emails = []
        resp = (
            self._service.users()
            .messages()
            .list(userId="me", labelIds=["INBOX"], maxResults=100)
            .execute()
        )
        for ref in resp.get("messages", []):
            msg = (
                self._service.users()
                .messages()
                .get(userId="me", id=ref["id"], format="metadata",
                     metadataHeaders=["From", "Subject", "Date"])
                .execute()
            )
            headers = {
                h["name"].lower(): h["value"]
                for h in msg.get("payload", {}).get("headers", [])
            }
            emails.append(normalize_email({
                "id": ref["id"],
                "from": headers.get("from", ""),
                "subject": headers.get("subject", ""),
                "body": msg.get("snippet", ""),
                "date": headers.get("date", ""),
                "thread_id": msg.get("threadId", ""),
            }, fallback_id=ref["id"]))
        return emails

    def load_state(self) -> dict:
        if self._state_path.exists():
            merged = empty_state()
            merged.update(json.loads(self._state_path.read_text(encoding="utf-8")))
            return merged
        return empty_state()

    def save_state(self, state: dict) -> None:
        self._state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def send_reply(self, reply: dict) -> str:
        import base64

        raw = (
            f"To: {reply['to']}\r\nSubject: {reply['subject']}\r\n\r\n{reply['body']}"
        )
        encoded = base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")
        sent = (
            self._service.users()
            .messages()
            .send(userId="me", body={"raw": encoded,
                                     "threadId": reply.get("thread_id", "")})
            .execute()
        )
        return sent.get("id", reply["id"])

    def archive(self, email_id: str, state: dict) -> None:
        self._service.users().messages().modify(
            userId="me", id=email_id, body={"removeLabelIds": ["INBOX"]}
        ).execute()
        if email_id not in state["archived"]:
            state["archived"].append(email_id)

    def quarantine(self, email_id: str, state: dict) -> None:
        # Quarantine = strip from inbox + apply a label; never delete.
        self._service.users().messages().modify(
            userId="me", id=email_id,
            body={"removeLabelIds": ["INBOX"], "addLabelIds": []},
        ).execute()
        if email_id not in state["quarantined"]:
            state["quarantined"].append(email_id)
