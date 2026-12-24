"""Browser acceptance for F02: data source diagnostics, drift and connection failure."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import copy
import subprocess
from threading import Thread

from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform, seed_workspace


def main():
    platform = make_platform()
    wid = seed_workspace(platform)
    source = next(s for s in platform.data.list_sources(wid, "admin")
                  if s["name"] == "交易库")
    first = platform.data.diagnose_source(wid, "admin", source["id"])
    assert first["previous_snapshot"] is False
    assets = copy.deepcopy(source["assets"])
    rows = assets["vehicles"]["config"]["rows"]
    for row in rows:
        row.pop("plate", None)
        row["score"] = "high"
    rows.append({"vid": "V001", "score": "high", "balance": "not-a-number"})
    platform.data.update_source(
        wid, "admin", source["id"],
        assets=[assets[name] for name in ("vehicles", "stations", "transactions")])
    bad = platform.data.connect_source(
        wid, "admin", "断开的 SQLite", "sqlite",
        config={"path": str(Path(__file__).with_name("no-such-dir") / "x.db")},
        assets=[{"name": "rows", "config": {"query": "SELECT 1"}}],
        test_connection=False)
    with ThreadingHTTPServer(("127.0.0.1", 0), build_handler(platform)) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            subprocess.run([
                "node", str(Path(__file__).with_suffix(".cjs")),
                f"http://127.0.0.1:{server.server_port}", wid, bad["id"],
            ], check=True, timeout=120)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
