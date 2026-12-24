"""Browser acceptance for O02: full object overview with explicit missing-data reasons."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from threading import Thread

from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform, seed_workspace


def main():
    platform = make_platform()
    wid = seed_workspace(platform)
    platform.business_metrics.create(
        wid, "admin", "vehicle_balance_total", "车辆余额合计", "Vehicle", "sum",
        field="balance", unit="元", precision=2)
    platform.state.update_object(wid, "admin", "Vehicle/V001", {"balance": 101})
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
