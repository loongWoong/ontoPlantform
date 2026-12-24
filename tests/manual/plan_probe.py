"""Run from the repository with the examples and tests on PYTHONPATH.

Use a temporary platform only. Never point a mutation test at the user's API.
"""
from http.server import ThreadingHTTPServer
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread

from tests.conftest import make_platform, seed_workspace
from examples.highway_settlement.zero_etl import setup, bind_route
from onto_platform.application.rule_usecases import RuleUseCases
from onto_platform.application.smartui.studio import start_generation
from onto_platform.interfaces.api import build_handler


def main():
    platform = make_platform()
    wid = seed_workspace(platform)
    platform.applications.create(wid, "admin", "对象集合测试")
    rules = RuleUseCases(platform.ctx)
    rule = rules.create(wid, "admin", "低余额", "Vehicle",
                        condition={"field": "balance", "op": "lt", "value": 120},
                        message="低余额")
    rules.publish(wid, "admin", rule["id"])
    start_generation(platform, wid, "admin", "查看趋势", ["owner"], mode="rule")
    with TemporaryDirectory() as tmp:
        other, app, spec = setup(platform, Path(tmp))
        bind_route(platform, other, app, spec)
        with ThreadingHTTPServer(("127.0.0.1", 0), build_handler(platform)) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            args = ["node", str(Path(__file__).with_suffix(".cjs")),
                    f"http://127.0.0.1:{server.server_port}", wid, other]
            try:
                subprocess.run([*args, "before"], check=True, timeout=90)
                with sqlite3.connect(Path(tmp) / "splits.db") as db:
                    db.execute("UPDATE splits SET amount=14.99 WHERE id='SPL-P001-SEC-A'")
                subprocess.run([*args, "after"], check=True, timeout=45)
                assert not platform.ctx.gateway_for(other).find_objects("PassRecord")
            finally:
                server.shutdown()


if __name__ == "__main__":
    main()
