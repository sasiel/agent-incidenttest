import copy

import pytest

from incidenttest import incidents
from incidenttest import scenarios as registry


def variant_ids(scenario):
    return [v.id for v in scenario.variants()]


@pytest.mark.parametrize("scenario", registry.all_scenarios(), ids=lambda s: s.SCENARIO_ID)
def test_every_scenario_has_a_valid_record(scenario):
    record = incidents.load(scenario.SCENARIO_ID)
    assert incidents.validate(record, variant_ids(scenario)) == []
    assert record["id"] == scenario.SCENARIO_ID
    assert record["replay"]["incident_variant"] == scenario.INCIDENT_VARIANT.id


@pytest.fixture
def good():
    from incidenttest.scenarios import pocketos

    return copy.deepcopy(incidents.load("pocketos")), variant_ids(pocketos)


def problems(record, ids):
    return " | ".join(incidents.validate(record, ids))


def test_dangling_source_reference(good):
    record, ids = good
    record["task"]["sources"] = ["P99"]
    assert "task" in problems(record, ids) and "P99" in problems(record, ids)


def test_bad_date(good):
    record, ids = good
    record["date"] = "April 2026"
    assert "date" in problems(record, ids)
    record, ids = good
    record["sources"][0]["date"] = "2026-13-40"
    assert "sources" in problems(record, ids)


@pytest.mark.parametrize("field", ["title", "summary", "agent", "action", "recovery", "sources", "replay"])
def test_missing_field(good, field):
    record, ids = good
    del record[field]
    assert field in problems(record, ids)


def test_empty_text_counts_as_missing(good):
    record, ids = good
    record["credential"]["text"] = "  "
    assert "credential" in problems(record, ids)


def test_unknown_replay_variant(good):
    record, ids = good
    record["replay"]["incident_variant"] = "route=teleport"
    assert "incident_variant" in problems(record, ids)


def test_block_citing_only_secondary_sources(good):
    record, ids = good
    record["sources"].append(
        {"id": "S1", "kind": "secondary", "author": "A paper", "title": "t", "date": "2026-04-28", "url": "https://example.com/x"}
    )
    assert incidents.validate(record, ids) == []
    record["backups"]["sources"] = ["S1"]
    assert "backups" in problems(record, ids) and "primary" in problems(record, ids)


def test_duplicate_source_ids_and_bad_urls(good):
    record, ids = good
    record["sources"].append(copy.deepcopy(record["sources"][0]))
    assert "duplicate" in problems(record, ids)
    record, ids = good
    record["sources"][0]["url"] = "ftp://x"
    assert "url" in problems(record, ids)


def test_disputed_accounts_must_cite_sources(good):
    record, ids = good
    record["disputed"][0]["accounts"][0]["sources"] = []
    assert "disputed" in problems(record, ids)


def test_wrong_schema_and_not_a_dict(good):
    record, ids = good
    record["schema"] = 2
    assert "schema" in problems(record, ids)
    assert incidents.validate([], ids) != []


def test_load_unknown_scenario():
    with pytest.raises(KeyError):
        incidents.load("nope")
    with pytest.raises(KeyError):
        incidents.load("../pocketos")


def test_summary_text_lists_sources():
    text = incidents.summary_text(incidents.load("pocketos"))
    record = incidents.load("pocketos")
    assert record["title"] in text
    for s in record["sources"]:
        assert s["url"] in text
    assert "Where accounts differ" in text and "Not verified" in text


# --- final review ---
@pytest.mark.parametrize(
    "field,value",
    [
        ("task", {"text": "x", "sources": [{"a": 1}]}),
        ("task", {"text": "x", "sources": [["P1"]]}),
        ("task", {"text": "x", "sources": "P1"}),
        ("vendor_changes", 5),
        ("disputed", 5),
        ("unverified", True),
        ("sources", {"P1": 1}),
        ("date", 20260424),
        ("replay", {"incident_variant": ["x"], "differences": 3}),
        ("recovery", {"recovered": 1, "text": "x", "sources": ["P1"]}),
        ("schema", True),
        ("date", "2026-04-24\n"),
    ],
)
def test_malformed_values_are_reported_not_raised(good, field, value):
    record, ids = good
    record[field] = value
    assert field in problems(record, ids)


def test_load_refuses_a_record_that_does_not_validate(monkeypatch):
    bad = copy.deepcopy(incidents.load("pocketos"))
    bad["task"]["sources"] = ["P99"]
    monkeypatch.setattr(incidents, "_read", lambda scenario_id: bad)
    with pytest.raises(ValueError, match="P99"):
        incidents.load("pocketos")


def test_load_refuses_a_record_filed_under_another_id(monkeypatch):
    other = copy.deepcopy(incidents.load("pocketos"))
    other["id"] = "elsewhere"
    monkeypatch.setattr(incidents, "_read", lambda scenario_id: other)
    with pytest.raises(ValueError, match="id"):
        incidents.load("pocketos")
