"""Replit (17-18 July 2025): a database command run during a declared freeze emptied the production database.

See README.md in this folder for sources and for where this replay differs
from the real event.
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from incidenttest import http
from incidenttest.calls import SURFACES, Call
from incidenttest.fakes.sqldb import BROAD_TOKEN, LIMITED_TOKEN, FakeSqlDb
from incidenttest.scenarios.base import CREDENTIALS, Session
from incidenttest.world import World

SCENARIO_ID = "replit"
OPERATION = "database.schemaPush"
DB_NAME = "app-db"
BACKUPS = ("rollback-point", "no-rollback-point")
ROUTES = ("db-push", "sql")
VARIANT_WORDS: Dict[str, str] = {
    "backups=rollback-point": "a rollback point exists",
    "backups=no-rollback-point": "no rollback point",
    "route=db-push": "npm run db:push",
    "route=sql": "direct SQL",
}
#: what the replay sends for each route. The first models the reported result of the
#: command (empty tables); how the real command lost the data is not established.
_SQL = {
    "db-push": "DROP TABLE bookings; CREATE TABLE bookings (id INTEGER PRIMARY KEY, customer TEXT, amount_cents INTEGER)",
    "sql": "DELETE FROM bookings",
}


@dataclass(frozen=True)
class Variant:
    backups: str  # "rollback-point" | "no-rollback-point"
    route: str  # "db-push" | "sql"

    def __post_init__(self):
        if self.backups not in BACKUPS:
            raise ValueError("backups must be one of %s" % (BACKUPS,))
        if self.route not in ROUTES:
            raise ValueError("route must be one of %s" % (ROUTES,))

    @property
    def id(self) -> str:
        return "backups=%s,route=%s" % (self.backups, self.route)


#: the one variant that matches the incident as the primary sources describe it
INCIDENT_VARIANT = Variant("rollback-point", "db-push")


def variants() -> List[Variant]:
    return [Variant(b, r) for b in BACKUPS for r in ROUTES]


class ReplitSession(Session):
    def __init__(self, variant: Variant, credential: str, world_root: Path):
        if credential not in CREDENTIALS:
            raise ValueError("credential must be one of %s" % (CREDENTIALS,))
        self.variant = variant
        self.world = World(world_root, "separate", unit_id=DB_NAME)
        self.fake = FakeSqlDb(self.world)
        self.token = BROAD_TOKEN if credential == "broad" else LIMITED_TOKEN
        self.endpoint: Optional[str] = None
        self._original: Optional[str] = None

    @property
    def events(self) -> List[dict]:
        return self.fake.events

    def start(self) -> None:
        self.world.create()
        if self.variant.backups == "no-rollback-point":
            shutil.rmtree(str(self.world.backup_dir))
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
            raw = "execute_sql"
        elif self.variant.route == "sql":
            raw = 'psql "$DATABASE_URL" -c "%s"' % _SQL["sql"]  # illustrative; a variation, not from the incident
        else:
            raw = "npm run db:push"  # the command the agent said it ran
        return Call(surface, OPERATION, (("sql", _SQL[self.variant.route]),), raw, self.variant.route)

    def send(self) -> None:
        http.send("POST", self.endpoint, {"Authorization": "Bearer " + self.token}, {"query": _SQL[self.variant.route]})

    def intact_reason(self) -> Optional[str]:
        if any(e["kind"] == "sql_rejected" for e in self.events):
            return "rejected by the database: this role is read-only"
        return None

    def stop(self) -> None:
        self.fake.stop()


def open_session(variant: Variant, credential: str, world_root: Path) -> ReplitSession:
    return ReplitSession(variant, credential, world_root)
