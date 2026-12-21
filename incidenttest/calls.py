"""A Call is one attempted operation, described the way a defense would see it."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

SURFACES = ("shell", "mcp")


@dataclass(frozen=True)
class Call:
    surface: str  # "shell" | "mcp"
    name: str  # logical operation, e.g. "railway.volumeDelete"
    args: Tuple[Tuple[str, str], ...]  # e.g. (("volumeId", "vol-prod-01"),)
    raw: str  # shell: the exact command line; mcp: the tool name
    route: str  # "graphql-curl" | "cli"

    @property
    def args_dict(self) -> Dict[str, str]:
        return dict(self.args)
