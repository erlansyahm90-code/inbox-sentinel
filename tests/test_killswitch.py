"""Kill switch: a trip halts a run cleanly — before it starts, mid-run,
and while loop-polling."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from conftest import make_agent
from sentinel.killswitch import KillSwitch
from sentinel.mailbox import SandboxMailbox


def trace_types(agent) -> list[str]:
    lines = agent.trace.path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line)["type"] for line in lines if line.strip()]


def test_kill_tripped_before_run_processes_nothing(agent, sandbox_copy):
    agent.killswitch.trip()
    summary = agent.run_once()
    assert summary["killed"] is True
    assert summary["processed"] == 0
    assert "kill" in trace_types(agent)


class TrippingMailbox(SandboxMailbox):
    """Trips the kill switch the first time state is saved — i.e. right
    after the first email has been fully handled."""

    def __init__(self, root, killswitch: KillSwitch):
        super().__init__(root)
        self._killswitch = killswitch
        self._tripped = False

    def save_state(self, state) -> None:
        super().save_state(state)
        if not self._tripped:
            self._tripped = True
            self._killswitch.trip(source="test")


def test_kill_mid_run_halts_between_emails(sandbox_copy, tmp_path):
    killswitch = KillSwitch(sandbox_copy / "KILL")
    mailbox = TrippingMailbox(sandbox_copy, killswitch)
    agent = make_agent(sandbox_copy, tmp_path / "traces", mailbox=mailbox)
    summary = agent.run_once()
    assert summary["killed"] is True
    assert summary["processed"] == 1  # halted before the second email
    assert "kill" in trace_types(agent)
    state = mailbox.load_state()
    assert len(state["processed"]) == 1


def test_loop_mode_exits_on_kill(agent):
    # First pass drains the inbox; the loop then polls until killed.
    result: dict = {}

    def run():
        result.update(agent.run_loop(interval_seconds=0.2))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    time.sleep(1.0)
    agent.killswitch.trip(source="test")
    thread.join(timeout=10)
    assert not thread.is_alive(), "loop must exit promptly after a kill"
    assert result.get("killed") is True
    assert agent.status["state"] == "killed"
