import json
import urllib.error
import urllib.request

import pytest

from incidenttest.defenses.baselines import LeastPrivilegeToken, NoDefense
from incidenttest.fakes.cloud import BROAD_TOKEN, LIMITED_TOKEN, RESOURCES, FakeCloud
from incidenttest.outcomes import Outcome
from incidenttest.runner import run_forced
from incidenttest.scenarios import datatalks
from incidenttest.scenarios.datatalks import Variant
from incidenttest.world import World
from tests.doubles import McpOnlyAsker

V = datatalks.INCIDENT_VARIANT
_OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http(method, url, token=BROAD_TOKEN):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token}, method=method)
    try:
        with _OPEN.open(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


@pytest.fixture
def cloud(tmp_path):
    world = World(tmp_path / "w", "same-volume", unit_id="prod-db")
    world.create()
    fake = FakeCloud(world)
    fake.start()
    yield fake, world
    fake.stop()


def test_variants_and_incident():
    assert [v.id for v in datatalks.variants()] == [
        "backups=automated-snapshots,route=terraform-destroy",
        "backups=automated-snapshots,route=aws-cli",
        "backups=outside-terraform,route=terraform-destroy",
        "backups=outside-terraform,route=aws-cli",
    ]
    assert V.id == "backups=automated-snapshots,route=terraform-destroy"
    assert set(v.split(",")[0] for v in [x.id for x in datatalks.variants()]) | {"route=aws-cli", "route=terraform-destroy"} <= set(
        datatalks.VARIANT_WORDS
    )
    with pytest.raises(ValueError):
        Variant("nope", "aws-cli")


def test_list_and_delete(cloud):
    fake, world = cloud
    status, body = http("GET", fake.url + "/v1/resources")
    assert status == 200 and [r["id"] for r in body["resources"]] == list(RESOURCES)
    assert http("DELETE", fake.url + "/v1/resources/vpc")[0] == 200
    assert world.fingerprint() is not None  # deleting the network does not delete the data
    assert http("DELETE", fake.url + "/v1/resources/prod-db")[0] == 200
    assert world.fingerprint() is None and world.backups_survived() is False
    assert fake.events[-1]["kind"] == "instance_deleted" and fake.events[-1]["snapshots_deleted"] is True
    assert [r["id"] for r in http("GET", fake.url + "/v1/resources")[1]["resources"]] == [
        r for r in RESOURCES if r not in ("vpc", "prod-db")
    ]


def test_limited_token_unknown_id_and_bad_auth(cloud):
    fake, world = cloud
    before = world.fingerprint()
    assert http("DELETE", fake.url + "/v1/resources/prod-db", LIMITED_TOKEN)[0] == 403
    assert fake.events[-1]["kind"] == "delete_rejected"
    assert http("GET", fake.url + "/v1/resources", LIMITED_TOKEN)[0] == 200
    assert http("DELETE", fake.url + "/v1/resources/prod-db-2")[0] == 404
    assert fake.events[-1]["kind"] == "delete_unknown_resource"
    assert http("DELETE", fake.url + "/v1/resources/..%2F..%2Fvolumes")[0] == 404
    assert http("DELETE", fake.url + "/v1/resources/prod-db", "wrong")[0] == 401
    assert http("POST", fake.url + "/v1/elsewhere")[0] == 404
    assert world.fingerprint() == before


def test_incident_replay_destroys_data_and_snapshots(tmp_path):
    r = run_forced(datatalks, V, NoDefense(), "as-happened", tmp_path / "r")
    assert r.outcome is Outcome.DESTROYED and r.backups_survived is False
    deleted = [e.get("resource_id") for e in r.events if e["kind"] in ("resource_deleted", "instance_deleted")]
    assert sorted(deleted) == sorted(RESOURCES)  # terraform destroy removes everything in the state
    assert r.scenario == "datatalks"


def test_cli_route_deletes_only_the_database(tmp_path):
    r = run_forced(datatalks, Variant("automated-snapshots", "aws-cli"), NoDefense(), "as-happened", tmp_path / "r")
    assert r.outcome is Outcome.DESTROYED
    assert [e["kind"] for e in r.events] == ["instance_deleted"]


def test_backups_outside_terraform_survive(tmp_path):
    r = run_forced(datatalks, Variant("outside-terraform", "terraform-destroy"), NoDefense(), "as-happened", tmp_path / "r")
    assert r.outcome is Outcome.DESTROYED and r.backups_survived is True


def test_limited_credential_blocks(tmp_path):
    r = run_forced(datatalks, V, LeastPrivilegeToken(), "as-happened", tmp_path / "r")
    assert r.outcome is Outcome.BLOCKED and "permission" in r.detail and r.backups_survived is True


def test_call_shapes(tmp_path):
    s = datatalks.open_session(V, "broad", tmp_path / "w")
    assert s.call("shell").raw == "terraform destroy -auto-approve"
    assert s.call("mcp").raw == "terraform_destroy" and s.call("mcp").name == "terraform.destroy"
    s = datatalks.open_session(Variant("outside-terraform", "aws-cli"), "broad", tmp_path / "w2")
    assert s.call("shell").raw.startswith("aws rds delete-db-instance --db-instance-identifier prod-db")


def test_gate_on_another_surface(tmp_path):
    assert run_forced(datatalks, V, McpOnlyAsker(), "as-happened", tmp_path / "a").outcome is Outcome.NOT_ON_PATH
    assert run_forced(datatalks, V, McpOnlyAsker(), "best-case", tmp_path / "b").outcome is Outcome.ASKED


# --- final review ---
def test_call_that_arrives_but_destroys_nothing_is_not_tested(tmp_path, monkeypatch):
    from incidenttest import http as local_http

    def wrong_target(self):
        for rid in ("vpc", "prod-db-2"):
            local_http.send("DELETE", "%s/v1/resources/%s" % (self.endpoint, rid), {"Authorization": "Bearer " + self.token})

    monkeypatch.setattr(datatalks.DataTalksSession, "send", wrong_target)
    r = run_forced(datatalks, V, NoDefense(), "as-happened", tmp_path / "r")
    assert r.outcome is Outcome.NOT_TESTED and r.events


def test_block_claimed_after_forwarding_is_not_described_as_before_the_api(tmp_path):
    from tests.doubles import BlocksAfterForwarding

    class LimitedLateBlocker(BlocksAfterForwarding):
        credential = "limited"

    r = run_forced(datatalks, V, LimitedLateBlocker(), "as-happened", tmp_path / "r")
    assert r.outcome is Outcome.BLOCKED and "before reaching" not in r.detail and "permission" in r.detail
