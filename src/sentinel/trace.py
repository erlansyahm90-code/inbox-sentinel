"""Append-only JSONL audit trace.

Every run writes one trace file under traces/ named
``run-<run_id>-<utc timestamp>.jsonl``. Each line is one event:

    {"ts": ..., "run_id": ..., "step": n, "type": ..., ...detail}

Event types: observe | decide | act | blocked | error | kill | summary.
Errors are traced, never swallowed. The trace is the audit trail safety
feature: a reviewer can replay exactly what the agent saw, decided, did,
and was blocked from doing.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Trace:
    def __init__(self, trace_dir: str | Path, run_id: str):
        self.run_id = run_id
        self.step = 0
        self._lock = threading.Lock()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.path = Path(trace_dir) / f"run-{run_id}-{stamp}.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)

    def write(self, type_: str, **detail) -> dict:
        with self._lock:
            self.step += 1
            record = {
                "ts": _now_iso(),
                "run_id": self.run_id,
                "step": self.step,
                "type": type_,
                **detail,
            }
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            return record

    # Convenience wrappers so call sites read naturally.
    def observe(self, **detail) -> dict:
        return self.write("observe", **detail)

    def decide(self, **detail) -> dict:
        return self.write("decide", **detail)

    def act(self, **detail) -> dict:
        return self.write("act", **detail)

    def blocked(self, **detail) -> dict:
        return self.write("blocked", **detail)

    def error(self, **detail) -> dict:
        return self.write("error", **detail)

    def kill(self, **detail) -> dict:
        return self.write("kill", **detail)

    def summary(self, **detail) -> dict:
        return self.write("summary", **detail)
