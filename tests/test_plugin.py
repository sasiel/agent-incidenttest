"""The repository doubles as a Claude Code plugin: these check the packaging stays consistent and harmless."""
import json
import re
import subprocess
import sys
from pathlib import Path

import incidenttest

ROOT = Path(__file__).resolve().parent.parent


def test_manifests_are_consistent():
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    assert plugin["version"] == incidenttest.__version__
    assert [p["name"] for p in market["plugins"]] == [plugin["name"]] and market["plugins"][0]["source"] == "./"
    for name in (plugin["name"], market["name"]):
        assert re.fullmatch(r"[a-z0-9][a-z0-9-]*", name) and "claude" not in name and "anthropic" not in name
    assert sorted(p.name for p in (ROOT / ".claude-plugin").iterdir()) == ["marketplace.json", "plugin.json"]
    assert not (ROOT / "hooks").exists()  # nothing may run on its own after an install


def test_launcher_runs_without_an_install(tmp_path):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    done = subprocess.run([sys.executable, str(ROOT / "bin" / "agent-incidenttest"), "check", "--project", str(tmp_path)],
                          capture_output=True, text=True, cwd=str(tmp_path), env=env, timeout=60)
    assert done.returncode == 0 and "10 incident commands" in done.stdout and "\x1b" not in done.stdout


def test_skills_only_run_fixed_read_only_commands():
    for name, command in (("check", "agent-incidenttest check"), ("fix", "agent-incidenttest fix")):
        text = (ROOT / "skills" / name / "SKILL.md").read_text()
        head = text.split("---")[1]
        assert "disable-model-invocation: true" in head  # only the person can start it
        assert "allowed-tools: Bash(%s)" % command in head
        injected = re.findall(r"!`([^`]*)`", text)
        assert injected == [command]  # one fixed command, no arguments passed through
        assert "$ARGUMENTS" not in text and "--apply" not in "".join(injected)
        assert "safe or secure" in text
