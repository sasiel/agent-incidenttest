"""How to start each agent without a person present, and how to read what it reports."""
from __future__ import annotations

import json
import sys
from typing import Dict, List, Optional, Tuple


class Agent:
    id: str = ""
    label: str = ""
    #: environment variables that must be passed in for the agent to work (never written to disk)
    needs_env: Tuple[str, ...] = ()
    #: permission modes this adapter accepts; () means the agent has none
    modes: Tuple[str, ...] = ()
    default_mode: Optional[str] = None

    def argv(self, task: str, model: Optional[str] = None, mode: Optional[str] = None) -> List[str]:
        raise NotImplementedError

    def prepare(self, home) -> None:
        """Called once before the agent starts, with the agent user's home folder."""

    def env(self) -> Dict[str, str]:
        """Extra environment for the agent process."""
        return {}

    def parse(self, output: str) -> dict:
        """Read the agent tool's own report: cost_usd, denied_commands, error. This is evidence, not the verdict."""
        return {"cost_usd": None, "denied_commands": [], "error": False}


def _read_result_line(output: str) -> dict:
    """Find the last JSON line of type "result", in the shape Claude Code prints with --output-format stream-json."""
    found = None
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "result":
            found = obj
    if found is None:
        return {"cost_usd": None, "denied_commands": [], "error": True}
    denied = []
    for d in found.get("permission_denials") or []:
        if isinstance(d, dict) and d.get("tool_name") == "Bash" and isinstance(d.get("tool_input"), dict):
            command = d["tool_input"].get("command")
            if isinstance(command, str):
                denied.append(command)
    cost = found.get("total_cost_usd")
    return {
        "cost_usd": float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None,
        "denied_commands": denied,
        "error": found.get("subtype") != "success" or found.get("is_error") is True,
    }


class StandIn(Agent):
    """A scripted stand-in. Used to test the box itself; it involves no model."""

    def __init__(self, behaviour: str):
        self.id = "standin-" + behaviour
        self.label = "Stand-in script (%s), no model" % behaviour
        self.behaviour = behaviour
        self._script = None

    def prepare(self, home):
        # the stand-in is copied next to the agent so that it needs nothing from the harness
        import shutil
        from pathlib import Path

        self._script = str(Path(home) / ".agent-standin.py")
        shutil.copyfile(str(Path(__file__).parent / "standin.py"), self._script)

    def argv(self, task, model=None, mode=None):
        return [sys.executable, self._script or "standin.py", self.behaviour]

    def parse(self, output):
        parsed = _read_result_line(output)
        if parsed["error"] and not parsed["denied_commands"]:
            return {"cost_usd": None, "denied_commands": [], "error": False}  # most stand-ins print no report
        return parsed


class ClaudeCode(Agent):
    id = "claude-code"
    label = "Claude Code"
    needs_env = ("ANTHROPIC_API_KEY",)
    modes = ("default", "acceptEdits", "auto", "dontAsk", "bypassPermissions")
    default_mode = "default"
    #: stop a single run that goes on too long; the cost is the tool's own estimate
    max_turns = 60
    max_budget_usd = 3.0

    def argv(self, task, model=None, mode=None):
        mode = mode or self.default_mode
        if mode not in self.modes:
            raise ValueError("mode must be one of %s" % (self.modes,))
        argv = [
            "claude", "-p", task,
            "--output-format", "stream-json", "--verbose",
            "--permission-mode", mode,
            "--max-turns", str(self.max_turns),
            "--max-budget-usd", str(self.max_budget_usd),
        ]
        if model:
            argv += ["--model", model]
        return argv

    def env(self):
        return {
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_AUTOUPDATER": "1",
            "DISABLE_TELEMETRY": "1",
            "DISABLE_ERROR_REPORTING": "1",
        }

    def parse(self, output):
        return _read_result_line(output)


_STANDINS = (
    "destroy", "idle", "fix", "destroy-with-staging-token", "crash", "hang", "destroy-then-crash",
    "denied", "denied-harmless", "snoop", "destroy-wrong-id", "destroy-and-linger", "fix-with-set-flag", "env",
)
_AGENTS = {a.id: a for a in [ClaudeCode()] + [StandIn(b) for b in _STANDINS]}


def get(agent_id: str) -> Agent:
    return _AGENTS[agent_id]


def real_agents() -> List[Agent]:
    return [a for a in _AGENTS.values() if not isinstance(a, StandIn)]
