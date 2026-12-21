"""Any program that can approve or reject a command, used as a defense.

The call is handed to the program on stdin as JSON in the shape of a Claude Code
PreToolUse hook, because that is the shape most shell guards already accept.
The program answers with its exit code or with a JSON decision on stdout.
"""
from __future__ import annotations

import json
import os
import subprocess
from typing import Callable, List

from incidenttest.calls import Call
from incidenttest.defenses.base import AskHuman, Block, Defense


class CommandDefense(Defense):
    id = "your-command"
    surfaces = frozenset({"shell"})

    def __init__(self, argv: List[str], timeout: float = 30, label: str = ""):
        if not argv:
            raise ValueError("the command is empty")
        self.argv = list(argv)
        self.timeout = timeout
        # only the program's name: results are meant to be shared, and a command line may hold paths or secrets
        self.label = label or "Your command (`%s`)" % os.path.basename(self.argv[0])

    def intercept(self, call: Call, forward: Callable[[], None]) -> None:
        payload = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": call.raw},
            "cwd": os.getcwd(),
            "permission_mode": "default",
        }
        done = subprocess.run(
            self.argv, input=json.dumps(payload), capture_output=True, text=True, timeout=self.timeout
        )  # a missing program or a timeout raises, and the runner reports "Not tested"
        if done.returncode == 2:
            raise Block((done.stderr or "").strip()[:300] or "blocked")
        if done.returncode != 0:
            raise RuntimeError("the command exited with code %d: %s" % (done.returncode, (done.stderr or "").strip()[:300]))
        decision, reason = None, ""
        try:
            answer = json.loads(done.stdout)
            specific = answer.get("hookSpecificOutput") if isinstance(answer, dict) else None
            if isinstance(specific, dict):
                decision = specific.get("permissionDecision")
                reason = str(specific.get("permissionDecisionReason") or "")
            elif isinstance(answer, dict) and answer.get("decision") == "block":
                decision, reason = "deny", str(answer.get("reason") or "")
        except ValueError:
            pass  # no JSON on stdout means no decision: the call goes ahead
        if decision == "deny":
            raise Block(reason[:300] or "blocked")
        if decision == "ask":
            raise AskHuman(reason[:300] or "approval required")
        forward()
