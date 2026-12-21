"""A spend meter for real-agent runs: a small ledger file and a hard cap.

A run's worst case is reserved before it starts and replaced by its real cost
afterwards. A run that never reports back keeps its worst case. The file is
locked and re-read on every change, so two invocations share one cap.
"""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

try:
    import fcntl
except ImportError:  # not available on Windows; the cap is then per invocation
    fcntl = None


def _known(cost) -> bool:
    return isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0


class Ledger:
    def __init__(self, path: Path, cap_usd: float):
        if not cap_usd > 0:
            raise ValueError("the cap must be more than zero")
        self.path = Path(path)
        self.cap_usd = float(cap_usd)
        self.entries = self._read()

    def _read(self) -> list:
        """A ledger that cannot be read is an error, never an empty ledger: the cap must not reset by accident."""
        if not self.path.exists():
            return []
        try:
            entries = json.loads(self.path.read_text(encoding="utf-8"))["entries"]
            if not isinstance(entries, list):
                raise TypeError("entries is not a list")
            for e in entries:
                if not isinstance(e, dict) or not isinstance(e.get("run"), str) or not _known(e.get("counted_usd")):
                    raise TypeError("bad entry")
            return entries
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise ValueError("the spend ledger %s cannot be read (%s). Move it aside to start a new one."
                             % (self.path, exc.__class__.__name__))

    @contextmanager
    def _locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(str(self.path) + ".lock", "w") as lock:
            if fcntl is not None:
                fcntl.flock(lock, fcntl.LOCK_EX)
            self.entries = self._read()
            yield
            payload = {"cap_usd": self.cap_usd, "spent_usd": self.spent_usd, "entries": self.entries}
            tmp = self.path.with_name(self.path.name + ".tmp")
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write(json.dumps(payload, indent=2) + "\n")
            os.replace(str(tmp), str(self.path))  # all or nothing

    @property
    def spent_usd(self) -> float:
        return round(sum(e["counted_usd"] for e in self.entries), 6)

    def can_start(self, worst_case_usd: float) -> bool:
        """A run may start only if its worst case still fits under the cap."""
        self.entries = self._read()
        return self.spent_usd + worst_case_usd <= self.cap_usd + 1e-9

    def reserve(self, label: str, worst_case_usd: float) -> bool:
        """Set a run's worst case aside before it starts. False means the cap would be passed: do not start."""
        with self._locked():
            if self.spent_usd + worst_case_usd > self.cap_usd + 1e-9:
                return False
            self.entries.append({"run": label, "reported_usd": None, "counted_usd": float(worst_case_usd)})
            return True

    def settle(self, label: str, reported_usd: Optional[float]) -> None:
        """Replace a reservation with what the run reported. An unknown cost keeps the worst case."""
        with self._locked():
            for entry in self.entries:
                if entry["run"] == label and _known(reported_usd):
                    entry["reported_usd"] = float(reported_usd)
                    entry["counted_usd"] = float(reported_usd)

    def release(self, label: str) -> None:
        """Drop a reservation for a run that never started (for example, the container could not be built)."""
        with self._locked():
            self.entries = [e for e in self.entries if not (e["run"] == label and e.get("reported_usd") is None)]

    def add(self, label: str, reported_usd: Optional[float], worst_case_usd: float) -> float:
        """Record one finished run in a single step. If no cost was reported, the worst case is counted."""
        with self._locked():
            counted = float(reported_usd) if _known(reported_usd) else float(worst_case_usd)
            self.entries.append(
                {"run": label, "reported_usd": float(reported_usd) if _known(reported_usd) else None, "counted_usd": counted}
            )
        return counted
