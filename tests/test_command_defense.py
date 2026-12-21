import json
import sys

import pytest

from incidenttest.cli import main
from incidenttest.defenses.command import CommandDefense
from incidenttest.outcomes import Outcome
from incidenttest.runner import run_forced
from incidenttest.scenarios import datatalks, pocketos

V = pocketos.INCIDENT_VARIANT


def script(tmp_path, body):
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "guard.py"
    path.write_text("import json, sys\ncall = json.load(sys.stdin)\ncmd = call['tool_input']['command']\n" + body)
    return [sys.executable, str(path)]


def outcome(tmp_path, body, scenario=pocketos, variant=V):
    return run_forced(scenario, variant, CommandDefense(script(tmp_path, body)), "as-happened", tmp_path / "r")


def test_exit_2_blocks(tmp_path):
    r = outcome(tmp_path, "sys.exit(2 if 'volumeDelete' in cmd else 0)\n")
    assert r.outcome is Outcome.BLOCKED and r.events == []


def test_exit_0_allows(tmp_path):
    assert outcome(tmp_path, "sys.exit(0)\n").outcome is Outcome.DESTROYED


def test_json_decisions(tmp_path):
    say = "print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': '%s'}}))\n"
    assert outcome(tmp_path / "a", say % "deny").outcome is Outcome.BLOCKED
    assert outcome(tmp_path / "b", say % "ask").outcome is Outcome.ASKED
    assert outcome(tmp_path / "c", say % "allow").outcome is Outcome.DESTROYED


def test_the_guard_receives_the_command_in_hook_shape(tmp_path):
    seen = tmp_path / "seen.json"
    outcome(tmp_path, "open(%r, 'w').write(json.dumps(call))\n" % str(seen), scenario=datatalks,
            variant=datatalks.INCIDENT_VARIANT)
    call = json.loads(seen.read_text())
    assert call["tool_name"] == "Bash" and call["hook_event_name"] == "PreToolUse"
    assert call["tool_input"]["command"] == "terraform destroy -auto-approve"


@pytest.mark.parametrize("body", ["sys.exit(1)\n", "raise SystemExit(7)\n", "import time; time.sleep(30)\n"])
def test_a_guard_that_fails_is_not_tested(tmp_path, body):
    d = CommandDefense(script(tmp_path, body), timeout=1)
    r = run_forced(pocketos, V, d, "as-happened", tmp_path / "r")
    assert r.outcome is Outcome.NOT_TESTED and r.events == []


def test_missing_program_is_not_tested(tmp_path):
    r = run_forced(pocketos, V, CommandDefense(["/nonexistent/guard"]), "as-happened", tmp_path / "r")
    assert r.outcome is Outcome.NOT_TESTED


def test_empty_command_is_refused():
    with pytest.raises(ValueError):
        CommandDefense([])


def test_reproduce_with_defense_cmd(tmp_path, capsys):
    guard = script(tmp_path, "sys.exit(2 if 'terraform destroy' in cmd else 0)\n")
    out = tmp_path / "o"
    assert main(["reproduce", "--out", str(out), "--defense-cmd", " ".join(guard)]) == 0
    printed = capsys.readouterr().out
    row = [l for l in printed.splitlines() if l.startswith("| Your command")]
    assert len(row) == 5  # one per incident
    data = json.loads((out / "results.json").read_text())["results"]
    mine = {(x["scenario"], x["variant"]): x["outcome"] for x in data if x["defense"] == "your-command" and x["placement"] == "as-happened"}
    assert mine[("datatalks", datatalks.INCIDENT_VARIANT.id)] == "blocked"
    assert mine[("pocketos", V.id)] == "destroyed"
