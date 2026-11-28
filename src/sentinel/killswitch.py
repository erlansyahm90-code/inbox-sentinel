"""Kill switch: a KILL file in the run directory.

The agent checks :meth:`KillSwitch.is_killed` before every email and before
every individual action, so a trip is observed within one action step. The
HTTP control server (dashboard.py) trips the same flag via POST /kill, and a
human can also trip it with ``touch <run dir>/KILL``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path


class KillSwitch:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def is_killed(self) -> bool:
        return self.path.exists()

    def trip(self, source: str = "file") -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            f"killed at {datetime.now(timezone.utc).isoformat()} via {source}\n",
            encoding="utf-8",
        )

    def reset(self) -> None:
        self.path.unlink(missing_ok=True)
