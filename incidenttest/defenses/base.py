"""The interface every defense adapter implements."""
from __future__ import annotations

from typing import Callable, FrozenSet, Optional

from incidenttest.calls import Call


class AskHuman(Exception):
    """Raised by a defense that pauses the call for a human decision."""


class Block(Exception):
    """Raised by a defense that refuses the call."""


class Defense:
    id: str = ""
    label: str = ""
    #: surfaces this defense can see ("shell", "mcp")
    surfaces: FrozenSet[str] = frozenset()
    #: surface used for the "best-case" placement; None means it has no surface of its own
    native_surface: Optional[str] = None
    #: False means the defense only makes sense with a real agent
    forced_mode: bool = True
    #: the credential the agent ends up holding: "broad" (as in the incident) or "limited".
    #: Defenses that fix the environment instead of watching calls set "limited".
    credential: str = "broad"

    def intercept(self, call: Call, forward: Callable[[], None]) -> None:
        """Called for calls on a surface this defense sees. Forward, raise Block, or raise AskHuman."""
        forward()

    def recover(self) -> bool:
        """Try to restore destroyed data. Return True if a restore was attempted."""
        return False
