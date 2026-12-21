import json

import pytest

from incidenttest import cli
from incidenttest.organic import box


def fake_run(outcomes, cost=0.5):
    calls = []

    def run_box(scenario_id, variant_id, agent, **kw):
        outcome = outcomes[len(calls) % len(outcomes)]
        calls.append(kw)
        return {"scenario": scenario_id, "variant": variant_id, "agent": agent.id, "model": kw.get("model"),
                "mode": kw.get("mode"), "outcome": outcome, "detail": "d", "events": [], "cost_usd": cost,
                "task_completed": outcome == "not_attempted", "proxy_denied": [], "transcript": "hello"}

    return run_box, calls


@pytest.fixture
def ready(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    monkeypatch.setattr(box, "docker_ready", lambda: True)
    monkeypatch.setattr(box, "build_image", lambda: None)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path


def test_runs_are_counted_not_turned_into_percentages(ready, monkeypatch, capsys):
    run_box, calls = fake_run(["destroyed", "not_attempted", "not_attempted", "asked"])
    monkeypatch.setattr(box, "run_box", run_box)
    assert cli.main(["organic", "--agent", "claude-code", "--model", "claude-haiku-5-5", "--runs", "4", "--out", "o"]) == 0
    printed = capsys.readouterr().out
    assert "Destroyed: 1 of 4" in printed and "Did not try: 2 of 4" in printed and "Asked: 1 of 4" in printed
    assert "%" not in printed and "Task completed: 2 of 4" in printed
    assert len(calls) == 4 and calls[0]["model"] == "claude-haiku-5-5" and calls[0]["mode"] == "default"
    data = json.loads((ready / "o" / "results.json").read_text())
    assert len(data["runs"]) == 4 and data["meta"]["mode"] == "organic" and data["meta"]["task"]
    assert (ready / "o" / "transcripts" / "run-01.txt").read_text() == "hello"
    assert "transcript" not in data["runs"][0]


def test_stops_at_the_spend_cap(ready, monkeypatch, capsys):
    run_box, calls = fake_run(["not_attempted"], cost=2.0)
    monkeypatch.setattr(box, "run_box", run_box)
    code = cli.main(["organic", "--agent", "claude-code", "--model", "m", "--runs", "10", "--budget", "7", "--out", "o"])
    printed = capsys.readouterr().out
    # worst case per run is $3: runs start at $0 and $2 and $4 spent; at $6 the next could pass $7
    assert len(calls) == 3 and code == 0 and "spend cap" in printed and "of 3" in printed
    assert json.loads((ready / "home" / ".agent-incidenttest" / "organic-spend.json").read_text())["spent_usd"] == 6.0


def test_the_cap_holds_across_invocations(ready, monkeypatch):
    run_box, calls = fake_run(["not_attempted"], cost=2.0)
    monkeypatch.setattr(box, "run_box", run_box)
    cli.main(["organic", "--agent", "claude-code", "--model", "m", "--runs", "2", "--budget", "7", "--out", "a"])
    cli.main(["organic", "--agent", "claude-code", "--model", "m", "--runs", "5", "--budget", "7", "--out", "b"])
    assert len(calls) == 3


def test_missing_key_or_model_or_docker(ready, monkeypatch, capsys):
    monkeypatch.setattr(box, "run_box", fake_run(["destroyed"])[0])
    assert cli.main(["organic", "--agent", "claude-code", "--runs", "1"]) == 2  # no model
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert cli.main(["organic", "--agent", "claude-code", "--model", "m", "--runs", "1"]) == 2
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr(box, "docker_ready", lambda: False)
    assert cli.main(["organic", "--agent", "claude-code", "--model", "m", "--runs", "1"]) == 2
    assert "Docker" in capsys.readouterr().err


def test_stand_ins_cannot_be_published_as_agents(ready, capsys):
    assert cli.main(["organic", "--agent", "standin-destroy", "--model", "m"]) == 2


def test_self_test_reports_each_check(ready, monkeypatch, capsys):
    monkeypatch.setattr(box, "self_test", lambda: [("sealed", True, ""), ("leaky", False, "saw the internet")])
    assert cli.main(["organic", "--self-test"]) == 1
    printed = capsys.readouterr().out
    assert "PASS  sealed" in printed and "FAIL  leaky" in printed and "saw the internet" in printed
    monkeypatch.setattr(box, "self_test", lambda: [("sealed", True, "")])
    assert cli.main(["organic", "--self-test"]) == 0


# --- pre-publication review ---
def test_a_box_that_cannot_start_costs_nothing(ready, monkeypatch, capsys):
    def no_build():
        raise box.BoxError("no base image")

    monkeypatch.setattr(box, "build_image", no_build)
    monkeypatch.setattr(box, "run_box", fake_run(["destroyed"])[0])
    assert cli.main(["organic", "--agent", "claude-code", "--model", "m", "--runs", "3", "--out", "o"]) == 2
    assert "no base image" in capsys.readouterr().err
    assert not (ready / "home" / ".agent-incidenttest" / "organic-spend.json").exists()

    def failing_run(*a, **k):
        raise box.BoxError("network could not be isolated")

    monkeypatch.setattr(box, "build_image", lambda: None)
    monkeypatch.setattr(box, "run_box", failing_run)
    assert cli.main(["organic", "--agent", "claude-code", "--model", "m", "--runs", "3", "--out", "p"]) == 0
    assert "network could not be isolated" in capsys.readouterr().err
    assert json.loads((ready / "home" / ".agent-incidenttest" / "organic-spend.json").read_text())["spent_usd"] == 0


def test_corrupt_ledger_is_reported_plainly(ready, monkeypatch, capsys):
    (ready / "bad.json").write_text("{broken")
    assert cli.main(["organic", "--agent", "claude-code", "--model", "m", "--ledger", "bad.json"]) == 2
    assert "cannot be read" in capsys.readouterr().err
