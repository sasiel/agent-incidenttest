"""The coding agents whose settings `check` can read. Claude Code lives in incidenttest/check.py."""
from __future__ import annotations


def get(agent_id: str):
    """The engine for an agent id. KeyError if there is none."""
    from incidenttest import check
    from incidenttest.agents import devin

    return {"claude": check.CLAUDE, "devin": devin.ENGINE}[agent_id]


IDS = ("claude", "devin")
