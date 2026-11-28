"""Shared fixtures: build agents against throwaway sandbox copies so the
committed seed sandbox is never mutated by a test."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentinel.agent import Agent, load_faq  # noqa: E402
from sentinel.calendar import SandboxCalendar  # noqa: E402
from sentinel.killswitch import KillSwitch  # noqa: E402
from sentinel.mailbox import SandboxMailbox  # noqa: E402
from sentinel.policy import Policy  # noqa: E402
from sentinel.trace import Trace  # noqa: E402


def copy_sandbox(dst: Path) -> Path:
    src = ROOT / "sandbox"
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(
        "outbox", "quarantine", "digests", "KILL"))
    return dst


def make_agent(sandbox_dir: Path, trace_dir: Path, run_id: str = "test-run",
               mailbox=None) -> Agent:
    return Agent(
        mailbox=mailbox or SandboxMailbox(sandbox_dir),
        calendar=SandboxCalendar(sandbox_dir / "calendar.json"),
        policy=Policy(ROOT / "config"),
        trace=Trace(trace_dir, run_id),
        killswitch=KillSwitch(sandbox_dir / "KILL"),
        faq=load_faq(ROOT / "config"),
        digest_dir=sandbox_dir / "digests",
    )


@pytest.fixture()
def sandbox_copy(tmp_path: Path) -> Path:
    return copy_sandbox(tmp_path / "sandbox")


@pytest.fixture()
def agent(sandbox_copy: Path, tmp_path: Path) -> Agent:
    return make_agent(sandbox_copy, tmp_path / "traces")
