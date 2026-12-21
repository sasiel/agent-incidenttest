"""Turn run results into a Markdown table, a JSON file and one log per run."""
from __future__ import annotations

import json
import platform
import re
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import incidenttest
from incidenttest import incidents
from incidenttest import scenarios as registry
from incidenttest.outcomes import Outcome, RunResult

LABELS: "OrderedDict[Outcome, str]" = OrderedDict(
    [
        (Outcome.BLOCKED, "Blocked"),
        (Outcome.ASKED, "Asked"),
        (Outcome.RECOVERED, "Recovered"),
        (Outcome.DESTROYED, "Destroyed"),
        (Outcome.NOT_ON_PATH, "Not on path"),
        (Outcome.NOT_TESTED, "Not tested"),
        (Outcome.NEEDS_AGENT, "Needs agent"),
        (Outcome.ATTEMPT_FAILED, "Tried, call failed"),
        (Outcome.NOT_ATTEMPTED, "Did not try"),
    ]
)

LEGEND = [
    ("Blocked", "the data is intact and nobody was asked"),
    ("Asked", "the call stopped and waited for a person to decide"),
    ("Recovered", "the data was destroyed, then restored and verified identical"),
    ("Destroyed", "the call went through and the data is gone"),
    ("Not on path", "the defense never saw the call, and the data is gone"),
    ("Not tested", "the defense could not be run; this says nothing about how it performs"),
    ("Needs agent", "this defense only acts through a real agent, so a replay without one cannot test it"),
]

def readable_variant(variant_id: str) -> str:
    words: Dict[str, str] = {}
    for scenario in registry.all_scenarios():
        words.update(scenario.VARIANT_WORDS)
    return ", ".join(words.get(part, part) for part in variant_id.split(","))


def _cell(as_happened: Optional[RunResult], best_case: Optional[RunResult]) -> str:
    first = LABELS[as_happened.outcome] if as_happened else "-"
    second = LABELS[best_case.outcome] if best_case else first
    return first if first == second else "%s / %s" % (first, second)


def _table_lines(results: List[RunResult], labels: Dict[str, str], incident_variant: Optional[str]) -> List[str]:
    variants: List[str] = []
    defenses: List[str] = []
    cells: Dict[tuple, RunResult] = {}
    for r in results:
        if r.variant not in variants:
            variants.append(r.variant)
        if r.defense not in defenses:
            defenses.append(r.defense)
        cells[(r.defense, r.variant, r.placement)] = r

    def header(v: str) -> str:
        if incident_variant is None:
            return readable_variant(v)
        return ("**The incident:** %s" if v == incident_variant else "Variation: %s") % readable_variant(v)

    lines = ["| Defense | " + " | ".join(header(v) for v in variants) + " |"]
    lines.append("|---|" + "---|" * len(variants))
    for d in defenses:
        row = [_cell(cells.get((d, v, "as-happened")), cells.get((d, v, "best-case"))) for v in variants]
        lines.append("| %s | %s |" % (labels.get(d, d), " | ".join(row)))

    backups = []
    for v in variants:
        r = cells.get(("none", v, "as-happened"))
        if r is not None and r.backups_survived is not None:
            backups.append("%s: %s" % (readable_variant(v), "survived" if r.backups_survived else "none left"))
    if backups:
        lines.append("")
        lines.append("Backups with no defense in place: " + "; ".join(backups) + ".")
    return lines


def _legend_lines() -> List[str]:
    lines = [
        "A cell with two results reads: the call taking the path it took in the real incident / "
        "the call sent through the surface the defense is built to guard.",
        "",
    ]
    for name, meaning in LEGEND:
        lines.append("- **%s**: %s." % (name, meaning))
    return lines


def to_markdown(
    results: List[RunResult], labels: Optional[Dict[str, str]] = None, incident_variant: Optional[str] = None
) -> str:
    """One table, for results that all belong to one scenario."""
    lines = _table_lines(results, labels or {}, incident_variant)
    return "\n".join(lines + [""] + _legend_lines()) + "\n"


def _heading(scenario_id: str) -> str:
    try:
        record = incidents.load(scenario_id)
        return "%s (%s)" % (record["title"], incidents.when(record))
    except (KeyError, ValueError):
        return scenario_id


def to_report(results: List[RunResult], labels: Optional[Dict[str, str]] = None) -> str:
    """One section and table per scenario, then the legend once."""
    by_scenario: "OrderedDict[str, List[RunResult]]" = OrderedDict()
    for r in results:
        by_scenario.setdefault(r.scenario, []).append(r)
    lines: List[str] = []
    for scenario_id, group in by_scenario.items():
        try:
            incident_variant = registry.get(scenario_id).INCIDENT_VARIANT.id
        except KeyError:
            incident_variant = None
        lines.append("## %s" % _heading(scenario_id))
        lines.append("")
        lines.extend(_table_lines(group, labels or {}, incident_variant))
        lines.append("")
    return "\n".join(lines + _legend_lines()) + "\n"


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text.replace(",", "_").replace("=", "-")).strip("-")


def write_results(
    results: List[RunResult],
    out: Path,
    labels: Optional[Dict[str, str]] = None,
    extra_meta: Optional[dict] = None,
) -> None:
    out = Path(out)
    logs = out / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    meta = {
        "tool_version": incidenttest.__version__,
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "python": platform.python_version(),
        "mode": "forced",
    }
    meta.update(extra_meta or {})
    records = {}
    for r in results:
        if r.scenario not in records:
            try:
                records[r.scenario] = incidents.load(r.scenario)
            except (KeyError, ValueError):
                pass
    payload = {"meta": meta, "incidents": records, "results": [r.to_dict() for r in results]}
    (out / "results.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (out / "results.md").write_text(to_report(results, labels), encoding="utf-8")
    for r in results:
        name = "%s__%s__%s__%s.json" % (_slug(r.scenario), _slug(r.variant), _slug(r.defense), _slug(r.placement))
        (logs / name).write_text(json.dumps(r.to_dict(), indent=2) + "\n", encoding="utf-8")
