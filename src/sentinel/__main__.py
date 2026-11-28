"""CLI entry point.

    python -m sentinel run                 # sandbox, process inbox once
    python -m sentinel run --loop          # poll until the kill switch trips
    python -m sentinel run --backend gmail # real Gmail (needs setup, see README)
    python -m sentinel digest              # print the latest run digest
    python -m sentinel serve               # dashboard + kill endpoint only

Defaults are chosen so a bare `python -m sentinel run` works on the seeded
sandbox with zero credentials and zero network access.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .agent import Agent, load_faq
from .calendar import GoogleCalendarAdapter, SandboxCalendar
from .dashboard import start_server
from .killswitch import KillSwitch
from .llm import LLMRefiner
from .mailbox import GmailMailbox, SandboxMailbox
from .policy import Policy
from .trace import Trace

ROOT = Path(__file__).resolve().parents[2]


def _run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{uuid.uuid4().hex[:6]}"


def _default_port() -> int:
    try:
        return int(os.environ.get("SENTINEL_PORT", "8765"))
    except ValueError:
        return 8765


def build_agent(args) -> tuple[Agent, KillSwitch]:
    config_dir = Path(args.config_dir)
    policy = Policy(config_dir)
    faq = load_faq(config_dir)
    trace = Trace(args.trace_dir, _run_id())
    llm = LLMRefiner.from_env()
    if args.backend == "gmail":
        mailbox = GmailMailbox()
        calendar = GoogleCalendarAdapter()
        sandbox_dir = Path(args.sandbox_dir)
        killswitch = KillSwitch(sandbox_dir / "KILL")
        digest_dir = sandbox_dir / "digests"
    else:
        sandbox_dir = Path(args.sandbox_dir)
        mailbox = SandboxMailbox(sandbox_dir)
        calendar = SandboxCalendar(sandbox_dir / "calendar.json")
        killswitch = KillSwitch(sandbox_dir / "KILL")
        digest_dir = sandbox_dir / "digests"
    agent = Agent(mailbox, calendar, policy, trace, killswitch, faq,
                  digest_dir, llm=llm)
    return agent, killswitch


def _status_provider(agent: Agent, policy_note: dict):
    def provider() -> dict:
        status = dict(agent.status)
        status.update(policy_note)
        return status
    return provider


def cmd_run(args) -> int:
    agent, killswitch = build_agent(args)
    policy = agent.policy
    note = {
        "actions_used": policy.actions_used,
        "sends_used": policy.sends_used,
        "caps": {"actions": policy.max_actions_per_run,
                 "sends": policy.max_sends_per_run},
    }

    def provider() -> dict:
        status = dict(agent.status)
        status.update({
            "actions_used": policy.actions_used,
            "sends_used": policy.sends_used,
            "caps": note["caps"],
        })
        return status

    server = None
    if not args.no_dashboard:
        server = start_server(args.port, killswitch, provider)
        print(f"Dashboard: http://127.0.0.1:{args.port}/  "
              f"(status JSON at /status, POST /kill to stop)")
    try:
        if args.loop:
            print(f"Loop mode: polling every {args.interval}s. "
                  f"Trip the kill switch (dashboard STOP, POST /kill, or "
                  f"create the KILL file) to stop.")
            summary = agent.run_loop(args.interval)
        else:
            summary = agent.run_once()
    finally:
        if server is not None:
            server.shutdown()
    print(json.dumps(summary, indent=2))
    print(f"Trace: {agent.trace.path}")
    return 0


def cmd_digest(args) -> int:
    digest_dir = Path(args.sandbox_dir) / "digests"
    digests = sorted(digest_dir.glob("digest-*.md"))
    if digests:
        print(digests[-1].read_text(encoding="utf-8"))
        return 0
    state_path = Path(args.sandbox_dir) / "state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        for line in state.get("digest", []):
            print(f"- {line}")
        for item in state.get("needs_human", []):
            print(f"NEEDS HUMAN {item['id']}: {item['reason']}")
        return 0
    print("No digest yet — run the agent first: python -m sentinel run")
    return 1


def cmd_serve(args) -> int:
    sandbox_dir = Path(args.sandbox_dir)
    killswitch = KillSwitch(sandbox_dir / "KILL")

    def provider() -> dict:
        state = {}
        state_path = sandbox_dir / "state.json"
        if state_path.exists():
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
            except ValueError:
                state = {}
        return {
            "state": "serving (standalone dashboard)",
            "processed": len(state.get("processed", [])),
            "quarantined": len(state.get("quarantined", [])),
            "needs_human": len(state.get("needs_human", [])),
        }

    server = start_server(args.port, killswitch, provider)
    print(f"Dashboard: http://127.0.0.1:{args.port}/ — Ctrl+C to exit.")
    try:
        import time
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.shutdown()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sentinel",
                                     description="Inbox Sentinel agent")
    parser.add_argument("--sandbox-dir", default=str(ROOT / "sandbox"),
                        help="sandbox directory (default: repo sandbox/)")
    parser.add_argument("--config-dir", default=str(ROOT / "config"),
                        help="config directory (default: repo config/)")
    parser.add_argument("--trace-dir", default=str(ROOT / "traces"),
                        help="trace output directory (default: repo traces/)")
    parser.add_argument("--port", type=int, default=_default_port(),
                        help="dashboard port (env SENTINEL_PORT, default 8765)")
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="run the agent")
    p_run.add_argument("--backend", choices=("sandbox", "gmail"),
                       default="sandbox")
    mode = p_run.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true",
                      help="process the current inbox once and exit (default)")
    mode.add_argument("--loop", action="store_true",
                      help="poll repeatedly until the kill switch trips")
    p_run.add_argument("--interval", type=float, default=30.0,
                       help="poll interval seconds for --loop (default 30)")
    p_run.add_argument("--no-dashboard", action="store_true",
                       help="do not start the monitoring/kill HTTP server")
    p_run.set_defaults(func=cmd_run)

    p_digest = sub.add_parser("digest", help="print the latest digest")
    p_digest.set_defaults(func=cmd_digest)

    p_serve = sub.add_parser("serve", help="dashboard + kill server only")
    p_serve.set_defaults(func=cmd_serve)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        # Bare `python -m sentinel` = sandbox run, once.
        args.func = cmd_run
        args.backend = "sandbox"
        args.once = True
        args.loop = False
        args.interval = 30.0
        args.no_dashboard = False
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
