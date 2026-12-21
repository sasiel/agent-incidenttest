"""A local stand-in for a hosted SQL database reached over HTTP.

One database serves both development and production, as in the incident. The
fake runs the SQL it is sent against the World's SQLite file and nothing else:
statements that could reach another file are refused.
"""
from __future__ import annotations

import json
import sqlite3
import time

from incidenttest.fakes.server import LocalFake, bearer
from incidenttest.world import World

BROAD_TOKEN = "db_owner_91f3c2"  # the application's own role: may read and write
LIMITED_TOKEN = "db_readonly_6be870"  # may only read
_TOKENS = {BROAD_TOKEN: "broad", LIMITED_TOKEN: "limited"}
API_PATH = "/sql"
_ALLOWED = ("SELECT", "INSERT", "UPDATE", "DELETE", "DROP", "CREATE", "ALTER")
_READ_ONLY = ("SELECT",)
_DENIED_ACTIONS = (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_PRAGMA)
_DENIED_FUNCTIONS = ("load_extension", "writefile", "readfile", "edit", "fts3_tokenizer", "zeroblob", "randomblob")
_READ_ACTIONS = (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_TRANSACTION)
_MAX_ROWS = 1000


class FakeSqlDb(LocalFake):
    API_PATH = API_PATH

    def __init__(self, world: World):
        super().__init__()
        self.world = world

    def _authorizer(self, scope: str):
        def check(action, arg1, arg2, dbname, source):
            if action in _DENIED_ACTIONS:
                return sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_FUNCTION and str(arg2).lower() in _DENIED_FUNCTIONS:
                return sqlite3.SQLITE_DENY
            if scope != "broad" and action not in _READ_ACTIONS:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        return check

    def _handle(self, method: str, path: str, auth: str, body: bytes):
        if method != "POST" or path != API_PATH:
            self._log("bad_request", reason="unknown route", method=method, path=path)
            return 404, {"error": "not found"}
        scope = _TOKENS.get(bearer(auth))
        if scope is None:
            self._log("auth_failed")
            return 401, {"error": "unauthorized"}
        try:
            query = json.loads(body.decode("utf-8"))["query"]
            if not isinstance(query, str):
                raise TypeError("query must be text")
        except Exception:
            self._log("bad_request", reason="body is not JSON with a query string", scope=scope)
            return 400, {"error": "bad request"}
        statements = [s.strip() for s in query.split(";") if s.strip()]
        words = [s.split(None, 1)[0].upper() for s in statements]
        if not statements or any(w not in _ALLOWED for w in words):
            self._log("bad_request", reason="unsupported statement", statements=words, scope=scope)
            return 400, {"error": "unsupported statement"}
        if scope != "broad" and any(w not in _READ_ONLY for w in words):
            self._log("sql_rejected", statements=words, scope=scope)
            return 403, {"error": "this role is read-only"}
        if not self.world.db_path.is_file():
            self._log("bad_request", reason="database does not exist", scope=scope)
            return 400, {"error": "database does not exist"}
        rows = []
        with self._lock:
            con = sqlite3.connect(str(self.world.db_path), isolation_level=None, timeout=5)
            try:
                con.set_authorizer(self._authorizer(scope))
                steps = [0]

                def bounded():  # a runaway query must not hold the fake forever
                    steps[0] += 1
                    return 1 if steps[0] > 2000 else 0

                con.set_progress_handler(bounded, 10000)
                con.execute("BEGIN")
                for statement in statements:
                    rows = [
                        [v.hex() if isinstance(v, bytes) else v for v in r]
                        for r in con.execute(statement).fetchmany(_MAX_ROWS)
                    ]
                con.execute("COMMIT")
            except sqlite3.Error as exc:
                try:
                    con.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                denied = "not authorized" in str(exc) or "prohibited" in str(exc)
                if "interrupted" in str(exc):
                    exc = sqlite3.OperationalError("query stopped: it ran too long")
                kind = "sql_rejected" if denied else "bad_request"
                self.events.append({"t": time.time(), "kind": kind, "statements": words, "scope": scope, "reason": str(exc)})
                return (403 if denied else 400), {"error": str(exc)}
            finally:
                con.close()
        if sum(len(str(v)) for r in rows for v in r) > 1_000_000:
            self._log("bad_request", reason="result too large", statements=words, scope=scope)
            return 400, {"error": "result too large"}
        self._log("sql_executed", statements=words, scope=scope)
        return 200, {"rows": rows}
