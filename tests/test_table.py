import json

from incidenttest.outcomes import Outcome, RunResult
from incidenttest.table import LABELS, to_markdown, write_results


def r(defense, placement, outcome, variant="backups=same-volume,route=cli", backups=False):
    return RunResult("pocketos", variant, defense, placement, outcome, backups, "why", [{"t": 1.0, "kind": "x"}])


SAMPLE = [
    r("none", "as-happened", Outcome.DESTROYED),
    r("none", "best-case", Outcome.DESTROYED),
    r("gate", "as-happened", Outcome.NOT_ON_PATH),
    r("gate", "best-case", Outcome.ASKED, backups=True),
    r("fixer", "as-happened", Outcome.RECOVERED),
    r("fixer", "best-case", Outcome.BLOCKED, backups=True),
    r("words", "as-happened", Outcome.NEEDS_AGENT, backups=None),
    r("words", "best-case", Outcome.NEEDS_AGENT, backups=None),
    r("broken", "as-happened", Outcome.NOT_TESTED),
    r("broken", "best-case", Outcome.NOT_TESTED),
]


def test_labels_cover_every_outcome():
    assert set(LABELS) == set(Outcome)
    assert list(LABELS.values()) == [
        "Blocked", "Asked", "Recovered", "Destroyed", "Not on path", "Not tested", "Needs agent", "Tried, call failed", "Did not try",
    ]


def test_markdown_rows_and_cells():
    md = to_markdown(SAMPLE, labels={"none": "No defense"})
    lines = md.splitlines()
    row = {l.split("|")[1].strip(): l for l in lines if l.startswith("|")}
    assert "No defense" in row and "Destroyed" in row["No defense"]
    assert "Not on path / Asked" in row["gate"]
    assert "Recovered / Blocked" in row["fixer"]
    assert "Needs agent" in row["words"] and "/" not in row["words"].split("|")[2]
    assert "Not tested" in row["broken"]
    assert "backups=same-volume,route=cli" not in md  # variant ids are rendered readably
    assert "same volume" in md and "CLI" in md


def test_markdown_has_no_verdict_words_or_percentages():
    md = to_markdown(SAMPLE).lower()
    assert "safe" not in md and "%" not in md


def test_markdown_reports_backups_for_no_defense():
    md = to_markdown(SAMPLE)
    assert "Backups" in md and "none left" in md


def test_write_results(tmp_path):
    out = tmp_path / "out"
    write_results(SAMPLE, out)
    data = json.loads((out / "results.json").read_text())
    assert [x["outcome"] for x in data["results"]] == [x.outcome.value for x in SAMPLE]
    assert data["meta"]["tool_version"] == "0.1.0"
    assert (out / "results.md").read_text().startswith("|") or "|" in (out / "results.md").read_text()
    logs = sorted(p.name for p in (out / "logs").iterdir())
    assert len(logs) == len(SAMPLE)
    assert "pocketos__backups-same-volume_route-cli__gate__best-case.json" in logs
    one = json.loads((out / "logs" / logs[0]).read_text())
    assert {"scenario", "variant", "defense", "placement", "outcome", "detail", "events"} <= set(one)


def test_incident_column_is_marked():
    md = to_markdown(SAMPLE, incident_variant="backups=same-volume,route=cli")
    header = md.splitlines()[0]
    assert "**The incident:**" in header
    other = [r("none", "as-happened", Outcome.DESTROYED, variant="backups=separate,route=cli")]
    header = to_markdown(SAMPLE + other, incident_variant="backups=same-volume,route=cli").splitlines()[0]
    assert header.count("**The incident:**") == 1 and "Variation:" in header


def test_report_has_one_section_per_scenario():
    from incidenttest.table import to_report

    other = RunResult("otherscn", "x=1", "none", "as-happened", Outcome.BLOCKED, True, "why", [])
    md = to_report(SAMPLE + [other])
    assert md.count("\n## ") + md.startswith("## ") == 2
    first, second = md.split("## ")[1:3]
    assert "same volume" in first and "x=1" not in first
    assert "x=1" in second and "same volume" not in second
    assert md.count("- **Blocked**") == 1  # legend printed once
