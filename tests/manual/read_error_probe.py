"""Browser acceptance for Q04 outside the unit suite.

The server owns a temporary highway-settlement platform.  The Node probe uses
the real React console and only talks to the temporary server on localhost.
"""
from http.server import ThreadingHTTPServer
from pathlib import Path
import sqlite3
import subprocess
import time
from tempfile import TemporaryDirectory
from threading import Thread

from onto_platform.infrastructure.datasource.query import SQLiteReader
from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform
from examples.highway_settlement.zero_etl import PARAMS, setup


def probe(base, wid, aid, phase):
    script = str(Path(__file__).with_suffix(".cjs"))
    subprocess.run(
        ["node", script, base, wid, aid, phase],
        check=True, timeout=120,
    )


def main():
    platform = make_platform()
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        wid, aid, spec = setup(platform, directory)
        with ThreadingHTTPServer(("127.0.0.1", 0), build_handler(platform)) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{server.server_port}"
            plan = platform.applications.read_plans
            try:
                # empty -> permission -> stale revision -> unconfigured
                probe(base, wid, aid, "states")

                # The permission probe leaves the plan unbound on purpose.
                plan.configure(wid, aid, "admin", "trace_pass", spec)
                passes = directory / "passes.db"
                with sqlite3.connect(passes) as db:
                    db.execute("ALTER TABLE passes RENAME COLUMN fee TO missing")
                probe(base, wid, aid, "field_drift")
                with sqlite3.connect(passes) as db:
                    db.execute("ALTER TABLE passes RENAME COLUMN missing TO fee")

                # Fail only the first scan past the declared deadline.  The
                # UI's retry must issue a new request and then succeed.
                spec["timeout_ms"] = 300
                plan.configure(wid, aid, "admin", "trace_pass", spec)
                original = SQLiteReader.scan
                calls = {"count": 0}

                def fail_once(self, request):
                    calls["count"] += 1
                    if calls["count"] == 1:
                        time.sleep(0.35)
                        raise sqlite3.OperationalError("interrupted")
                    return original(self, request)

                SQLiteReader.scan = fail_once
                try:
                    probe(base, wid, aid, "timeout")
                finally:
                    SQLiteReader.scan = original
            finally:
                server.shutdown()

        # The query is still usable after the injected failures.
        result = platform.applications.run_query(wid, aid, "admin", "trace_pass", PARAMS)
        assert result["meta"]["outcome"] == "ok" and len(result["objects"]) == 2


if __name__ == "__main__":
    main()
