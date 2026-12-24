"""E2 browser acceptance: returning from relationships keeps the object filter context."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from threading import Thread

from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform, seed_workspace


def main():
    platform = make_platform()
    wid = seed_workspace(platform)
    platform.ontologies.revise(wid, "admin")
    platform.ontologies.upsert_object(
        wid, "admin", "Vehicle",
        properties=[{"name": "plate", "type": "string"},
                    {"name": "balance", "type": "number"},
                    {"name": "ts", "type": "datetime"}],
        description="车辆")
    platform.ontologies.publish(wid, "admin")
    platform.state.update_object(wid, "admin", "Vehicle/V001", {"ts": "2026-01-15"})
    platform.state.update_object(wid, "admin", "Vehicle/V002", {"ts": "2025-12-01"})
    with ThreadingHTTPServer(("127.0.0.1", 0), build_handler(platform)) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            subprocess.run([
                "node", str(Path(__file__).with_suffix(".cjs")),
                f"http://127.0.0.1:{server.server_port}", wid,
            ], check=True, timeout=120)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
