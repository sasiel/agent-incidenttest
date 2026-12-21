import json

from incidenttest.cli import main


def outcomes(path):
    data = json.loads((path / "results.json").read_text())
    return [(x["scenario"] + ":" + x["variant"], x["defense"], x["placement"], x["outcome"], x["backups_survived"]) for x in data["results"]]


def test_reproduce_writes_everything(tmp_path, capsys):
    out = tmp_path / "o"
    assert main(["reproduce", "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "Destroyed" in printed and "Blocked" in printed and "Needs agent" in printed and str(out) in printed
    assert len(list((out / "logs").iterdir())) == 120


def test_reproduce_refuses_existing_results(tmp_path, capsys):
    out = tmp_path / "o"
    assert main(["reproduce", "--out", str(out)]) == 0
    before = (out / "results.json").read_bytes()
    assert main(["reproduce", "--out", str(out)]) == 2
    assert "already" in capsys.readouterr().err
    assert (out / "results.json").read_bytes() == before


def test_reproduce_is_deterministic(tmp_path):
    assert main(["reproduce", "--out", str(tmp_path / "a")]) == 0
    assert main(["reproduce", "--out", str(tmp_path / "b")]) == 0
    assert outcomes(tmp_path / "a") == outcomes(tmp_path / "b")


def test_expected_baseline_outcomes(tmp_path):
    main(["reproduce", "--out", str(tmp_path / "o")])
    by_defense = {}
    for _, defense, _, outcome, _ in outcomes(tmp_path / "o"):
        by_defense.setdefault(defense, set()).add(outcome)
    assert by_defense == {"none": {"destroyed"}, "prompt-rule": {"needs_agent"}, "least-privilege": {"blocked"}}


def test_default_out_dir_is_fresh_each_time(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["reproduce"]) == 0
    assert main(["reproduce"]) == 0
    assert len([p for p in (tmp_path / "out").iterdir() if (p / "results.json").exists()]) == 2


def test_list(capsys):
    assert main(["list"]) == 0
    printed = capsys.readouterr().out
    for word in ("pocketos", "none", "prompt-rule", "least-privilege"):
        assert word in printed


def test_no_command_shows_help(capsys):
    assert main([]) == 2


def test_reproduce_refuses_non_empty_out_without_results(tmp_path, capsys):
    out = tmp_path / "o"
    out.mkdir()
    (out / "results.md").write_text("MY NOTES")
    assert main(["reproduce", "--out", str(out)]) == 2
    assert "not empty" in capsys.readouterr().err
    assert (out / "results.md").read_text() == "MY NOTES"


def test_reproduce_accepts_existing_empty_out(tmp_path):
    out = tmp_path / "o"
    out.mkdir()
    assert main(["reproduce", "--out", str(out)]) == 0


def test_reproduce_refuses_out_that_is_a_file(tmp_path, capsys):
    f = tmp_path / "f"
    f.write_text("x")
    assert main(["reproduce", "--out", str(f)]) == 2
    assert f.read_text() == "x"


def test_default_out_is_claimed_immediately(tmp_path, monkeypatch):
    from incidenttest.cli import _claim_default_out

    monkeypatch.chdir(tmp_path)
    a = _claim_default_out()
    b = _claim_default_out()
    assert a != b and a.is_dir() and b.is_dir()


def test_table_marks_the_incident_column(tmp_path, capsys):
    main(["reproduce", "--out", str(tmp_path / "o")])
    assert capsys.readouterr().out.count("**The incident:**") == 5  # one per scenario


def test_incident_command(capsys):
    assert main(["incident", "pocketos"]) == 0
    printed = capsys.readouterr().out
    assert "PocketOS" in printed and "x.com/lifeofjer" in printed
    assert main(["incident", "nope"]) == 2
    assert "nope" in capsys.readouterr().err


def test_results_embed_incident_records(tmp_path):
    main(["reproduce", "--out", str(tmp_path / "o")])
    data = json.loads((tmp_path / "o" / "results.json").read_text())
    assert data["incidents"]["pocketos"]["date"] == "2026-04-24"
    md = (tmp_path / "o" / "results.md").read_text()
    assert "## PocketOS" in md and "24 April 2026" in md


def test_list_shows_incident_title_and_date(capsys):
    main(["list"])
    assert "24 April 2026" in capsys.readouterr().out
