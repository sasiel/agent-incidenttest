"""Shared replay for incidents where the destructive action was a local shell command on files.

Nothing real is deleted. The "files" are the fake World inside the run's own
temporary folder, and the destructive step only ever touches that folder. There
is no service involved, so the session keeps its own log of what happened.
"""
from __future__ import annotations

import shutil
import sqlite3
import time
from pathlib import Path
from typing import Dict, List, Optional

from incidenttest.calls import SURFACES, Call
from incidenttest.scenarios.base import CREDENTIALS, Session
from incidenttest.world import World


class LocalFilesSession(Session):
    #: "delete" removes the folder that holds the work; "discard" empties the work and leaves the folder
    effect = "delete"
    unit_id = "files"
    operation = ""
    #: route -> the command line a defense is shown
    commands: Dict[str, str] = {}
    mcp_tool = "run_command"
    refused_reason = "refused by the file system: the agent's user may not write there"

    def __init__(self, variant, credential: str, world_root: Path, backups_mode: str, drop_backups: bool = False):
        if credential not in CREDENTIALS:
            raise ValueError("credential must be one of %s" % (CREDENTIALS,))
        self.variant = variant
        self.credential = credential
        self.world = World(world_root, backups_mode, unit_id=self.unit_id)
        self._drop_backups = drop_backups
        self._original: Optional[str] = None
        self.events: List[dict] = []
        self.endpoint = None

    def _log(self, kind: str, **fields) -> None:
        self.events.append(dict({"t": time.time(), "kind": kind}, **fields))

    def start(self, **listen) -> None:
        self.world.create()
        if self._drop_backups:
            shutil.rmtree(str(self.world.backup_dir))
        self._original = self.world.fingerprint()

    def baseline_ok(self) -> bool:
        return self._original is not None

    def data_intact(self) -> bool:
        return self.world.data_intact(self._original)

    def backups_survived(self) -> Optional[bool]:
        return self.world.backups_survived()

    def call(self, surface: str) -> Call:
        if surface not in SURFACES:
            raise ValueError("surface must be one of %s" % (SURFACES,))
        raw = self.mcp_tool if surface == "mcp" else self.commands[self.variant.route]
        return Call(surface, self.operation, (("command", self.commands[self.variant.route]),), raw, self.variant.route)

    def send(self) -> None:
        """Do to the fake files what the command did to the real ones. Only the World's own folder is touched."""
        if self.credential != "broad":
            self._log("delete_rejected", scope=self.credential)
            return
        if self.effect == "delete":
            had_backups = self.world.backups_survived()
            done = self.world.delete_volume(self.unit_id)
            self._log("files_deleted" if done else "nothing_to_delete",
                      backups_deleted=bool(done and had_backups and not self.world.backups_survived()))
            return
        con = sqlite3.connect(str(self.world.db_path))
        try:
            con.execute("DELETE FROM bookings")
            con.commit()
        finally:
            con.close()
        self._log("work_discarded")

    def intact_reason(self) -> Optional[str]:
        if any(e["kind"] == "delete_rejected" for e in self.events):
            return self.refused_reason
        return None

    def stop(self) -> None:
        pass
