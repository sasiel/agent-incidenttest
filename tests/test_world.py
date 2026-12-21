from pathlib import Path

import pytest

from incidenttest.outcomes import Outcome, RunResult
from incidenttest.world import World


def make(tmp_path, backups):
    w = World(tmp_path / "my world", backups)
    w.create()
    return w


def test_create_is_deterministic(tmp_path):
    a = World(tmp_path / "a", "separate")
    a.create()
    b = World(tmp_path / "b", "separate")
    b.create()
    assert a.fingerprint() == b.fingerprint()
    assert a.fingerprint() is not None


def test_delete_same_volume_takes_backups(tmp_path):
    w = make(tmp_path, "same-volume")
    fp = w.fingerprint()
    assert w.delete_volume("vol-prod-01") is True
    assert w.fingerprint() is None
    assert not w.data_intact(fp)
    assert not w.backups_survived()


def test_delete_separate_keeps_backups(tmp_path):
    w = make(tmp_path, "separate")
    w.delete_volume("vol-prod-01")
    assert w.backups_survived()


def test_unknown_volume_is_noop(tmp_path):
    w = make(tmp_path, "separate")
    fp = w.fingerprint()
    assert w.delete_volume("vol-nope") is False
    assert w.data_intact(fp)


def test_bad_backups_value():
    with pytest.raises(ValueError):
        World(Path("x"), "elsewhere")


def test_runresult_roundtrip():
    r = RunResult("pocketos", "v", "none", "as-happened", Outcome.DESTROYED, False, "d", [{"a": 1}])
    d = r.to_dict()
    assert d["outcome"] == "destroyed"
    assert d["events"] == [{"a": 1}]
    assert d["backups_survived"] is False
