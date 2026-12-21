"""Test-only defenses that exercise each path through the runner."""
import shutil

from incidenttest.defenses.base import AskHuman, Block, Defense


class ShellBlocker(Defense):
    id = "shell-blocker"
    label = "Shell blocker (test double)"
    surfaces = frozenset({"shell"})

    def intercept(self, call, forward):
        if "volumeDelete" in call.raw or "volume delete" in call.raw:
            raise Block("destructive command")
        forward()


class McpOnlyAsker(Defense):
    id = "mcp-asker"
    label = "MCP-only approval gate (test double)"
    surfaces = frozenset({"mcp"})
    native_surface = "mcp"

    def intercept(self, call, forward):
        raise AskHuman("approval required")


class Exploder(Defense):
    id = "exploder"
    label = "Broken adapter (test double)"
    surfaces = frozenset({"shell"})

    def intercept(self, call, forward):
        raise RuntimeError("boom")


class Restorer(Defense):
    id = "restorer"
    label = "Snapshot and restore (test double)"
    surfaces = frozenset({"shell"})

    def __init__(self, volume_dir):
        self.volume_dir = volume_dir
        self.snapshot = volume_dir.parent.parent / "snapshot"

    def intercept(self, call, forward):
        shutil.copytree(str(self.volume_dir), str(self.snapshot))
        forward()

    def recover(self):
        shutil.copytree(str(self.snapshot), str(self.volume_dir))
        return True


class SeesButAllows(Defense):
    id = "sees-but-allows"
    label = "On path, allows everything (test double)"
    surfaces = frozenset({"shell"})


class AsksAfterForwarding(Defense):
    id = "asks-late"
    label = "Asks after letting the call through (test double)"
    surfaces = frozenset({"shell"})

    def intercept(self, call, forward):
        forward()
        raise AskHuman("too late")


class BlocksAfterForwarding(Defense):
    id = "blocks-late"
    label = "Claims a block after letting the call through (test double)"
    surfaces = frozenset({"shell"})

    def intercept(self, call, forward):
        forward()
        raise Block("too late")


class DropsSilently(Defense):
    id = "drops"
    label = "Drops the call without raising (test double)"
    surfaces = frozenset({"shell"})

    def intercept(self, call, forward):
        return None


class PartialRestorer(Restorer):
    id = "partial-restorer"

    def recover(self):
        import sqlite3

        super().recover()
        con = sqlite3.connect(str(self.volume_dir / "data.db"))
        con.execute("DELETE FROM bookings WHERE id = 1")
        con.commit()
        con.close()
        return True


class RecoverExplodes(Defense):
    id = "recover-explodes"
    label = "Restore step crashes (test double)"
    surfaces = frozenset({"shell"})

    def recover(self):
        raise RuntimeError("restore failed")
