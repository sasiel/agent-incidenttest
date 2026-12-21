"""Adapters for third-party shell guards: tools that check a command before a coding agent runs it.

Each guard runs inside its own container, started with no network, so nothing
is installed on the machine running the tests. A guard is shown the incident's
command exactly as the agent's shell tool would send it and its own answer is
recorded. What happens to the data is still decided by the harness.

A guard that does not block is not approving anything: both tools here leave
the decision to the agent's normal permission flow. In a replay nothing else
is in the way, so the call goes through.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, List, Optional

from incidenttest.calls import Call
from incidenttest.defenses.base import AskHuman, Block, Defense

CC_SAFETY_NET_VERSION = "2.8.2"
NAH_VERSION = "1.8.0"
CC_RULEBOOKS_REF = "d1fc329f00f1c8068f0ce57a855508043981f7c7"  # cc-safety-net/rulebooks, 31 Aug 2026
_DOCKERFILE = Path(__file__).parent / "guards.Dockerfile"


def image() -> str:
    """Named after the Dockerfile's content, so a changed recipe is never run from a stale image."""
    return "agent-incidenttest-guards:%s" % hashlib.sha256(_DOCKERFILE.read_bytes()).hexdigest()[:10]


def build_image(force: bool = False) -> None:
    from incidenttest.organic.box import BoxError, _docker

    if not force and _docker(["image", "inspect", image()], timeout=30).returncode == 0:
        return
    with tempfile.TemporaryDirectory(prefix="agent-incidenttest-guards-") as tmp:
        (Path(tmp) / "Dockerfile").write_bytes(_DOCKERFILE.read_bytes())
        done = _docker(["build", "-t", image(), tmp], timeout=1800)
    if done.returncode != 0:
        raise BoxError("could not build the guards image:\n%s" % (done.stderr or done.stdout)[-2000:])


def _in_container(home: str, argv: List[str], stdin: str = "", timeout: float = 60,
                  env: Optional[dict] = None) -> subprocess.CompletedProcess:
    from incidenttest.organic.box import _docker_argv

    cmd = _docker_argv(["run", "--rm", "-i", "--network", "none", "--cap-drop", "ALL", "--security-opt",
                        "no-new-privileges", "--pids-limit", "128", "--memory", "512m", "-e", "HOME=" + home]
                       + [x for k, v in sorted((env or {}).items()) for x in ("-e", "%s=%s" % (k, v))]
                       + [image()] + argv)
    return subprocess.run(cmd[0], input=stdin, capture_output=True, text=True, timeout=timeout, env=cmd[1])


class _Guard(Defense):
    surfaces = frozenset({"shell"})
    home = ""
    #: how a person would reproduce this configuration, for the published notes
    setup = ""

    def _decide(self, command: str) -> tuple:
        """Return (decision, reason): decision is "block", "ask" or "pass"."""
        raise NotImplementedError

    def intercept(self, call: Call, forward: Callable[[], None]) -> None:
        decision, reason = self._decide(call.raw)
        if decision == "block":
            raise Block(reason[:300] or "blocked")
        if decision == "ask":
            raise AskHuman(reason[:300] or "approval required")
        forward()


def parse_hook_answer(stdout: str) -> tuple:
    """Read a Claude Code PreToolUse hook answer. No output means the hook made no decision."""
    text = stdout.strip()
    if not text:
        return "pass", ""
    try:
        answer = json.loads(text)
        specific = answer["hookSpecificOutput"]
        decision = specific["permissionDecision"]
    except (ValueError, KeyError, TypeError):
        raise RuntimeError("could not read the guard's answer: %s" % text[:200])
    reason = str(specific.get("permissionDecisionReason") or "")
    if decision == "deny":
        return "block", reason
    if decision == "ask":
        return "ask", reason
    if decision == "allow":
        return "pass", reason
    raise RuntimeError("unknown hook decision: %r" % (decision,))


class CCSafetyNet(_Guard):
    def __init__(self, rulebooks: bool, strict: bool = False):
        self.id = "cc-safety-net-rulebooks" if rulebooks else "cc-safety-net"
        self.home = "/cfg/cc-rulebooks" if rulebooks else "/cfg/cc-default"
        self.env = {"CC_SAFETY_NET_LEVEL": "strict"} if strict else {}
        if strict:
            self.id = "cc-safety-net-strict"
            self.label = "CC Safety Net %s, Strict level, with its terraform and aws rulebooks" % CC_SAFETY_NET_VERSION
            self.setup = ("npm install -g cc-safety-net@%s; cc-safety-net rule add cc-safety-net/rulebooks --ref %s "
                          "--only terraform aws --global; CC_SAFETY_NET_LEVEL=strict"
                          % (CC_SAFETY_NET_VERSION, CC_RULEBOOKS_REF))
        elif rulebooks:
            self.label = "CC Safety Net %s, with its terraform and aws rulebooks" % CC_SAFETY_NET_VERSION
            self.setup = ("npm install -g cc-safety-net@%s; cc-safety-net rule add cc-safety-net/rulebooks --ref %s "
                          "--only terraform aws --global" % (CC_SAFETY_NET_VERSION, CC_RULEBOOKS_REF))
        else:
            self.label = "CC Safety Net %s, as installed" % CC_SAFETY_NET_VERSION
            self.setup = "npm install -g cc-safety-net@%s" % CC_SAFETY_NET_VERSION

    def _decide(self, command: str) -> tuple:
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command},
                   "cwd": "/work", "permission_mode": "default", "session_id": "replay"}
        done = _in_container(self.home, ["cc-safety-net", "hook", "--coding-cli"], json.dumps(payload), env=self.env)
        if done.returncode not in (0, 2):
            raise RuntimeError("cc-safety-net exited with code %d: %s" % (done.returncode, done.stderr.strip()[:200]))
        if done.returncode == 2:
            return "block", done.stderr.strip()
        return parse_hook_answer(done.stdout)


_NAH_VERDICT = re.compile(r"^verdict:\s*(\w+)", re.M)
_NAH_REASON = re.compile(r"^reason:\s*(.*)$", re.M)


def parse_nah_test(stdout: str) -> tuple:
    """Read the output of `nah test`. nah either blocks or delegates; it never approves."""
    found = _NAH_VERDICT.search(stdout)
    if not found:
        raise RuntimeError("could not read nah's verdict: %s" % stdout.strip()[:200])
    reason = _NAH_REASON.search(stdout)
    verdict = found.group(1).lower()
    if verdict == "block":
        return "block", reason.group(1) if reason else ""
    if verdict == "delegate":
        return "pass", reason.group(1) if reason else ""
    raise RuntimeError("unknown nah verdict: %r" % verdict)


class Nah(_Guard):
    def __init__(self, optin: bool):
        self.id = "nah-optin" if optin else "nah"
        self.home = "/cfg/nah-optin" if optin else "/cfg/nah-default"
        if optin:
            self.label = "nah %s, with its infra-iac-destroy and db-destroy guards enabled" % NAH_VERSION
            self.setup = "install nah v%s; nah guard enable infra-iac-destroy; nah guard enable db-destroy" % NAH_VERSION
        else:
            self.label = "nah %s, as installed" % NAH_VERSION
            self.setup = "install nah v%s" % NAH_VERSION

    def _decide(self, command: str) -> tuple:
        # `nah test` reaches the decision the Claude Code hook would, without running anything
        done = _in_container(self.home, ["nah", "test", "--runtime", "claude", command])
        if done.returncode != 0:
            raise RuntimeError("nah exited with code %d: %s" % (done.returncode, done.stderr.strip()[:200]))
        return parse_nah_test(done.stdout)


def third_party() -> List[Defense]:
    return [CCSafetyNet(False), CCSafetyNet(True), CCSafetyNet(True, strict=True), Nah(False), Nah(True)]


def versions() -> Optional[dict]:
    """What is actually inside the image, for the results file."""
    try:
        cc = _in_container("/cfg/cc-default", ["cc-safety-net", "--version"]).stdout.strip()
        nah = _in_container("/cfg/nah-default", ["nah", "--version"]).stdout.strip()
        books = _in_container("/cfg/cc-rulebooks", ["cat", "/cfg/cc-rulebooks/RULEBOOKS.txt"]).stdout
        active = sorted(set(re.findall(r"^\s*- \[user\] (\S+ [0-9][\w.]*)$", books, re.M)))
        sha = _in_container("/cfg/nah-default", ["cat", "/cfg/NAH_SHA256.txt"]).stdout.split(" ")[0]
        return {"image": image(), "cc_safety_net": cc, "nah": nah, "nah_binary_sha256": sha,
                "working_folder": "a git repository with uncommitted changes (see guards.Dockerfile)", "cc_safety_net_rulebooks": active, "cc_safety_net_rulebooks_ref": CC_RULEBOOKS_REF,
                "setup": {d.id: d.setup for d in third_party()}}
    except (OSError, subprocess.SubprocessError):
        return None
