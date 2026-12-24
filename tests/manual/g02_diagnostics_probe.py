"""G02 browser acceptance: diagnostics, action failure and timeout drill."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import sqlite3
import subprocess
import time
from tempfile import TemporaryDirectory
from threading import Thread

from onto_platform.errors import QuerySourceTimeoutError
from onto_platform.infrastructure.datasource.query import SQLiteReader
from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform, seed_workspace
from examples.highway_settlement.zero_etl import PARAMS, bind_route, setup


def main():
    platform = make_platform()
    wid = seed_workspace(platform)
    rule = platform.rules.create(
        wid, "admin", "低余额", "Vehicle",
        condition={"field": "balance", "op": "lt", "value": 120},
        message="低余额")
    platform.rules.publish(wid, "admin", rule["id"])
    platform.rules.evaluate(wid, "admin", object_type="Vehicle")
    platform.capabilities.invoke(
        wid, "admin", "Vehicle.nope", target="Vehicle/V001",
        args={}, idempotency_key="g02-bad")

    with TemporaryDirectory() as tmp:
        other, aid, spec = setup(platform, Path(tmp))
        plan = bind_route(platform, other, aid, spec)
        plan["timeout_ms"] = 300
        platform.applications.read_plans.configure(
            other, aid, "admin", "route", plan)
        original = SQLiteReader.scan
        state = {"calls": 0}

        def fail_once(self, request):
            state["calls"] += 1
            if state["calls"] == 1:
                time.sleep(0.35)
                raise sqlite3.OperationalError("interrupted")
            return original(self, request)

        SQLiteReader.scan = fail_once
        try:
            try:
                platform.applications.run_query(
                    other, aid, "admin", "route", PARAMS)
            except QuerySourceTimeoutError:
                pass
            successful = platform.applications.run_query(
                other, aid, "admin", "route", PARAMS)
            assert successful["meta"]["outcome"] == "ok"
        finally:
            SQLiteReader.scan = original

        with ThreadingHTTPServer(("127.0.0.1", 0), build_handler(platform)) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                subprocess.run([
                    "node", str(Path(__file__).with_suffix(".cjs")),
                    f"http://127.0.0.1:{server.server_port}", wid, other,
                ], check=True, timeout=120)
            finally:
                server.shutdown()


if __name__ == "__main__":
    main()
