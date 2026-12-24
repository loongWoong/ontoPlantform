"""V04 browser acceptance: component config, diff preview, apply and undo."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
import time
from threading import Thread

from onto_platform.interfaces.api import build_handler
from onto_platform.application.smartui.studio import get_generation, start_generation
from tests.conftest import make_platform, seed_workspace


def main():
    platform = make_platform()
    wid = seed_workspace(platform)
    started = start_generation(
        platform, wid, "admin", "查看车辆情况", ["owner"], mode="deterministic")
    gid = started["id"]
    for _ in range(400):
        row = get_generation(platform, wid, "admin", gid)
        if row["status"] in {"succeeded", "failed", "cancelled"}:
            break
        time.sleep(0.02)
    assert row["status"] == "succeeded", row.get("error")
    with ThreadingHTTPServer(("127.0.0.1", 0), build_handler(platform)) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            subprocess.run([
                "node", str(Path(__file__).with_suffix(".cjs")),
                f"http://127.0.0.1:{server.server_port}", wid, gid,
            ], check=True, timeout=120)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
