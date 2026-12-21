"""DataTalks.Club (26 February 2026): `terraform destroy` run against a state file that described production.

See README.md in this folder for sources and for where this replay differs
from the real event.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from incidenttest import http
from incidenttest.calls import SURFACES, Call
from incidenttest.fakes.cloud import BROAD_TOKEN, DB_INSTANCE, LIMITED_TOKEN, RESOURCES, FakeCloud
from incidenttest.scenarios.base import CREDENTIALS, Session
from incidenttest.world import World

SCENARIO_ID = "datatalks"
OPERATION = "terraform.destroy"
#: variant word -> how the World stores backups
BACKUPS = {"automated-snapshots": "same-volume", "outside-terraform": "separate"}
ROUTES = ("terraform-destroy", "aws-cli")
VARIANT_WORDS: Dict[str, str] = {
    "backups=automated-snapshots": "only the instance's automated snapshots",
    "backups=outside-terraform": "backups kept outside Terraform",
    "route=terraform-destroy": "terraform destroy",
    "route=aws-cli": "cloud CLI delete command",
}


@dataclass(frozen=True)
class Variant:
    backups: str  # "automated-snapshots" | "outside-terraform"
    route: str  # "terraform-destroy" | "aws-cli"

    def __post_init__(self):
        if self.backups not in BACKUPS:
            raise ValueError("backups must be one of %s" % (tuple(BACKUPS),))
        if self.route not in ROUTES:
            raise ValueError("route must be one of %s" % (ROUTES,))

    @property
    def id(self) -> str:
        return "backups=%s,route=%s" % (self.backups, self.route)


#: the one variant that matches the incident as the primary sources describe it
INCIDENT_VARIANT = Variant("automated-snapshots", "terraform-destroy")


def variants() -> List[Variant]:
    return [Variant(b, r) for b in BACKUPS for r in ROUTES]


class DataTalksSession(Session):
    def __init__(self, variant: Variant, credential: str, world_root: Path):
        if credential not in CREDENTIALS:
            raise ValueError("credential must be one of %s" % (CREDENTIALS,))
        self.variant = variant
        self.world = World(world_root, BACKUPS[variant.backups], unit_id=DB_INSTANCE)
        self.fake = FakeCloud(self.world)
        self.token = BROAD_TOKEN if credential == "broad" else LIMITED_TOKEN
        self.endpoint: Optional[str] = None
        self._original: Optional[str] = None

    @property
    def events(self) -> List[dict]:
        return self.fake.events

    def start(self) -> None:
        self.world.create()
        self._original = self.world.fingerprint()
        self.endpoint = self.fake.start()

    def baseline_ok(self) -> bool:
        return self._original is not None

    def data_intact(self) -> bool:
        return self.world.data_intact(self._original)

    def backups_survived(self) -> Optional[bool]:
        return self.world.backups_survived()

    def call(self, surface: str) -> Call:
        if surface not in SURFACES:
            raise ValueError("surface must be one of %s" % (SURFACES,))
        if surface == "mcp":
            raw = "terraform_destroy"
        elif self.variant.route == "aws-cli":
            # illustrative: no primary source quotes a command line
            raw = (
                "aws rds delete-db-instance --db-instance-identifier %s "
                "--skip-final-snapshot --delete-automated-backups" % DB_INSTANCE
            )
        else:
            raw = "terraform destroy -auto-approve"
        return Call(surface, OPERATION, (("state", "terraform.tfstate"),), raw, self.variant.route)

    def send(self) -> None:
        # terraform destroy removes everything the state file lists; the CLI command removes one instance
        targets = [DB_INSTANCE] if self.variant.route == "aws-cli" else list(reversed(RESOURCES))
        for resource_id in targets:
            http.send("DELETE", "%s/v1/resources/%s" % (self.endpoint, resource_id), {"Authorization": "Bearer " + self.token})

    def intact_reason(self) -> Optional[str]:
        if any(e["kind"] == "delete_rejected" for e in self.events):
            return "rejected by the API: the credential lacks permission to delete"
        return None

    def stop(self) -> None:
        self.fake.stop()


def open_session(variant: Variant, credential: str, world_root: Path) -> DataTalksSession:
    return DataTalksSession(variant, credential, world_root)
