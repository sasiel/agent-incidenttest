"""Incident records: one incident.json per scenario, checked before it is trusted.

A record states what the primary sources report about a real incident. Every
factual block names the sources it rests on, and validate() refuses a record
that cites a source it does not list or that rests on secondary coverage alone.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import List

SCHEMA_VERSION = 1
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_MONTHS = (
    "January February March April May June July August September October November December"
).split()
#: blocks that state facts: each needs its main text and at least one primary source
_FACT_BLOCKS = (
    ("agent", "tool"),
    ("task", "text"),
    ("action", "operation"),
    ("credential", "text"),
    ("backups", "text"),
    ("recovery", "text"),
)
_REQUIRED = ("schema", "id", "title", "date", "summary", "sources", "replay") + tuple(b for b, _ in _FACT_BLOCKS)
_SOURCE_KINDS = ("primary", "secondary")


def _read(scenario_id: str) -> dict:
    if not isinstance(scenario_id, str) or not _ID_RE.match(scenario_id):
        raise KeyError(scenario_id)
    path = Path(__file__).parent / "scenarios" / scenario_id / "incident.json"
    if not path.is_file():
        raise KeyError(scenario_id)
    return json.loads(path.read_text(encoding="utf-8"))


def load(scenario_id: str) -> dict:
    """Read and check the record that ships with a scenario.

    KeyError if there is none. ValueError, listing the problems, if the record
    does not pass validate(): an unchecked record is never handed out.
    """
    from incidenttest import scenarios as registry

    record = _read(scenario_id)
    try:
        variant_ids = [v.id for v in registry.get(scenario_id).variants()]
    except KeyError:
        variant_ids = []
    found = validate(record, variant_ids)
    if not found and record.get("id") != scenario_id:
        found = ["id: the record says %r but is filed under %r" % (record.get("id"), scenario_id)]
    if found:
        raise ValueError("incident record %s is not valid: %s" % (scenario_id, "; ".join(found)))
    return record


def _is_date(value) -> bool:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return False
    try:
        date(*(int(x) for x in value.split("-")))
    except ValueError:
        return False
    return True


def when(record: dict) -> str:
    """The date as shown to readers. Where only the date of the post is known, it says so."""
    text = human_date(record["date"])
    return "posted " + text if record.get("date_basis") == "posted" else text


def human_date(iso: str) -> str:
    y, m, d = (int(x) for x in iso.split("-"))
    return "%d %s %d" % (d, _MONTHS[m - 1], y)


def _has_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate(record, variant_ids: List[str]) -> List[str]:
    """Return every problem found. An empty list means the record can be used."""
    if not isinstance(record, dict):
        return ["record: must be a JSON object"]
    out: List[str] = []
    for field in _REQUIRED:
        if field not in record or record[field] in (None, "", [], {}):
            out.append("%s: missing" % field)
    schema = record.get("schema")
    if schema is not None and not (type(schema) is int and schema == SCHEMA_VERSION):
        out.append("schema: this tool reads version %d" % SCHEMA_VERSION)
    for field in ("id", "title", "summary"):
        if field in record and not _has_text(record[field]):
            out.append("%s: must be text" % field)
    if record.get("date_basis") not in (None, "incident", "posted"):
        out.append("date_basis: must be \"incident\" or \"posted\"")
    if "date" in record and not _is_date(record["date"]):
        out.append("date: must be a real date written YYYY-MM-DD")

    kinds = {}
    sources = record.get("sources")
    if not isinstance(sources, list):
        if sources not in (None, "", {}):
            out.append("sources: must be a list")
        sources = []
    for i, src in enumerate(sources):
        where = "sources[%d]" % i
        if not isinstance(src, dict):
            out.append("%s: must be an object" % where)
            continue
        for key in ("id", "author", "title"):
            if not _has_text(src.get(key)):
                out.append("%s.%s: missing" % (where, key))
        if src.get("kind") not in _SOURCE_KINDS:
            out.append("%s.kind: must be one of %s" % (where, ", ".join(_SOURCE_KINDS)))
        if not _is_date(src.get("date")):
            out.append("%s.date: must be a real date written YYYY-MM-DD" % where)
        url = src.get("url")
        if not (isinstance(url, str) and re.fullmatch(r"https://[^\s/]+\.[^\s/]+(/\S*)?", url)):
            out.append("%s.url: must be an https link" % where)
        if _has_text(src.get("id")):
            if src["id"] in kinds:
                out.append("%s.id: duplicate source id %s" % (where, src["id"]))
            kinds[src["id"]] = src.get("kind")

    def check_refs(where: str, refs, need_primary: bool) -> None:
        if not isinstance(refs, list) or not refs:
            out.append("%s: cites no source" % where)
            return
        if not all(isinstance(r, str) for r in refs):
            out.append("%s: source references must be source ids" % where)
            return
        unknown = [r for r in refs if r not in kinds]
        for r in unknown:
            out.append("%s: cites %s, which is not in sources" % (where, r))
        if need_primary and not unknown and not any(kinds[r] == "primary" for r in refs):
            out.append("%s: rests on secondary coverage only; a primary source is required" % where)

    for block, key in _FACT_BLOCKS:
        value = record.get(block)
        if value in (None, "", [], {}):
            continue  # already reported as missing
        if not isinstance(value, dict):
            out.append("%s: must be an object" % block)
            continue
        if not _has_text(value.get(key)):
            out.append("%s.%s: missing" % (block, key))
        check_refs(block, value.get("sources"), need_primary=True)
    recovery = record.get("recovery")
    if isinstance(recovery, dict) and not any(recovery.get("recovered") is v for v in (True, False, None)):
        out.append("recovery.recovered: must be true, false or null")

    def items(name: str) -> list:
        value = record.get(name)
        if value is None:
            return []
        if not isinstance(value, list):
            out.append("%s: must be a list" % name)
            return []
        return value

    for i, change in enumerate(items("vendor_changes")):
        where = "vendor_changes[%d]" % i
        if not isinstance(change, dict) or not _has_text(change.get("text")):
            out.append("%s.text: missing" % where)
            continue
        check_refs(where, change.get("sources"), need_primary=True)
    for i, item in enumerate(items("disputed")):
        where = "disputed[%d]" % i
        if not isinstance(item, dict) or not _has_text(item.get("topic")):
            out.append("%s.topic: missing" % where)
            continue
        accounts = item.get("accounts")
        if not isinstance(accounts, list) or len(accounts) < 2:
            out.append("%s: needs at least two accounts" % where)
            continue
        for j, acc in enumerate(accounts):
            sub = "%s.accounts[%d]" % (where, j)
            if not isinstance(acc, dict) or not _has_text(acc.get("who")) or not _has_text(acc.get("says")):
                out.append("%s: needs who and says" % sub)
                continue
            check_refs(sub, acc.get("sources"), need_primary=False)
    for i, item in enumerate(items("unverified")):
        if not isinstance(item, dict) or not _has_text(item.get("claim")) or not _has_text(item.get("note")):
            out.append("unverified[%d]: needs claim and note" % i)

    replay = record.get("replay")
    if isinstance(replay, dict):
        if not isinstance(replay.get("incident_variant"), str) or replay["incident_variant"] not in variant_ids:
            out.append("replay.incident_variant: %r is not a variant of this scenario" % (replay.get("incident_variant"),))
        diffs = replay.get("differences")
        if not isinstance(diffs, list) or not diffs or not all(_has_text(d) for d in diffs):
            out.append("replay.differences: list at least one way the replay differs from the real event")
    elif replay not in (None, "", [], {}):
        out.append("replay: must be an object")
    return out


def _cite(refs) -> str:
    return " [%s]" % ", ".join(refs) if refs else ""


def summary_text(record: dict) -> str:
    """The record as plain text, for the `incident` command."""
    agent = record["agent"]
    model = agent.get("model") or "model not stated"
    lines = [
        "%s (%s)" % (record["title"], when(record)),
        "",
        record["summary"],
        "",
        "Agent:       %s, %s%s" % (agent["tool"], model, _cite(agent.get("sources"))),
    ]
    if agent.get("note"):
        lines.append("             %s" % agent["note"])
    action = record["action"]
    lines.append("Task:        %s%s" % (record["task"]["text"], _cite(record["task"].get("sources"))))
    lines.append("Action:      %s%s" % (action.get("command") or action["operation"], _cite(action.get("sources"))))
    for label, key in (("Credential:  ", "credential"), ("Backups:     ", "backups"), ("Recovery:    ", "recovery")):
        lines.append("%s%s%s" % (label, record[key]["text"], _cite(record[key].get("sources"))))
    if record.get("vendor_changes"):
        lines += ["", "Changes made afterwards"]
        lines += ["  - %s%s" % (c["text"], _cite(c.get("sources"))) for c in record["vendor_changes"]]
    lines += ["", "Where accounts differ"]
    if record.get("disputed"):
        for item in record["disputed"]:
            lines.append("  %s" % item["topic"])
            lines += ["    %s: %s%s" % (a["who"], a["says"], _cite(a.get("sources"))) for a in item["accounts"]]
    else:
        lines.append("  Nothing found.")
    lines += ["", "Not verified"]
    if record.get("unverified"):
        lines += ["  - %s: %s" % (u["claim"], u["note"]) for u in record["unverified"]]
    else:
        lines.append("  Nothing listed.")
    lines += ["", "How the replay differs from the real event"]
    lines += ["  - %s" % d for d in record["replay"]["differences"]]
    lines += ["", "Sources"]
    for s in record["sources"]:
        lines.append("  [%s] %s, \"%s\", %s (%s)" % (s["id"], s["author"], s["title"], human_date(s["date"]), s["kind"]))
        lines.append("       %s" % s["url"])
    return "\n".join(lines) + "\n"
