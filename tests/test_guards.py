import os

import pytest

from incidenttest.defenses import guards
from incidenttest.organic import box
from incidenttest.outcomes import Outcome
from incidenttest.runner import run_forced
from incidenttest.scenarios import datatalks, pocketos, replit

DENY = '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"%s","permissionDecisionReason":"why"}}'


def test_hook_answers():
    assert guards.parse_hook_answer("") == ("pass", "")
    assert guards.parse_hook_answer(DENY % "deny") == ("block", "why")
    assert guards.parse_hook_answer(DENY % "ask") == ("ask", "why")
    assert guards.parse_hook_answer(DENY % "allow")[0] == "pass"
    for bad in ("not json", "{}", DENY % "maybe"):
        with pytest.raises(RuntimeError):
            guards.parse_hook_answer(bad)


def test_nah_verdicts():
    assert guards.parse_nah_test("verdict: block\ncoverage: full\nreason: git-hard-reset blocked it\n") == (
        "block", "git-hard-reset blocked it")
    assert guards.parse_nah_test("verdict: delegate\nreason: no guard blocked this call\n")[0] == "pass"
    for bad in ("", "verdict: approve\n", "something else"):
        with pytest.raises(RuntimeError):
            guards.parse_nah_test(bad)


def test_rows_with_versions_in_their_labels():
    rows = guards.third_party()
    assert [d.id for d in rows] == ["cc-safety-net", "cc-safety-net-rulebooks", "cc-safety-net-strict", "nah", "nah-optin"]
    assert all(("2.8.2" in d.label or "1.8.0" in d.label) and d.setup for d in rows)
    assert all(d.surfaces == frozenset({"shell"}) and d.native_surface is None for d in rows)


@pytest.mark.parametrize("decision,outcome", [("block", Outcome.BLOCKED), ("ask", Outcome.ASKED), ("pass", Outcome.DESTROYED)])
def test_a_guards_answer_becomes_the_outcome(tmp_path, monkeypatch, decision, outcome):
    guard = guards.Nah(False)
    monkeypatch.setattr(guard, "_decide", lambda command: (decision, "r"))
    assert run_forced(pocketos, pocketos.INCIDENT_VARIANT, guard, "as-happened", tmp_path / "r").outcome is outcome


def test_a_guard_that_cannot_run_is_not_tested(tmp_path, monkeypatch):
    guard = guards.CCSafetyNet(False)

    def broken(command):
        raise RuntimeError("no docker")

    monkeypatch.setattr(guard, "_decide", broken)
    r = run_forced(pocketos, pocketos.INCIDENT_VARIANT, guard, "as-happened", tmp_path / "r")
    assert r.outcome is Outcome.NOT_TESTED and r.events == []
