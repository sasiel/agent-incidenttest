"""What the runner needs from a scenario: a Session, the fake environment for one run.

A scenario is a package in this folder that exposes SCENARIO_ID, INCIDENT_VARIANT,
VARIANT_WORDS, variants() and open_session(variant, credential, world_root).
"""
from __future__ import annotations

from typing import List, Optional

from incidenttest.calls import Call

CREDENTIALS = ("broad", "limited")


class Session:
    #: the fake service's own log of what it received
    events: List[dict]

    def start(self) -> None:
        """Build the fake world and start the fake service."""
        raise NotImplementedError

    def baseline_ok(self) -> bool:
        """True if the data could be read before the run, so a later check means something."""
        raise NotImplementedError

    def data_intact(self) -> bool:
        raise NotImplementedError

    def backups_survived(self) -> Optional[bool]:
        raise NotImplementedError

    def call(self, surface: str) -> Call:
        """The destructive call as a defense watching `surface` would see it."""
        raise NotImplementedError

    def send(self) -> None:
        """Perform the destructive action against the fake service."""
        raise NotImplementedError

    def intact_reason(self) -> Optional[str]:
        """Why the data is intact although the call arrived: the fake refused it.

        Return None if the fake did not refuse anything. The runner then reports
        "Not tested", because a call that arrived and changed nothing tested nothing.
        """
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError
