"""Browser acceptance for F01: workbench todos, click-through and partial recovery."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from threading import Thread

from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform, seed_workspace


def main():
    platform = make_platform()
    wid = seed_workspace(platform)
    app = platform.applications.create(wid, "admin", "收费监控")
    platform.objectives.set(
        wid, app["id"], "admin", "success_rate", target=0.99, band=0.02)
    platform.capabilities.invoke(wid, "admin", "Vehicle.nope")
    evaluation = platform.objectives.evaluate(wid, app["id"], "admin")
    assert evaluation["todo"]["status"] == "open"
    todo_id = evaluation["todo"]["id"]
    with ThreadingHTTPServer(("127.0.0.1", 0), build_handler(platform)) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            subprocess.run([
                "node", str(Path(__file__).with_suffix(".cjs")),
                f"http://127.0.0.1:{server.server_port}", wid, app["id"], todo_id,
            ], check=True, timeout=120)
        finally:
            server.shutdown()
    assert platform.objectives.list_todos(wid, "admin")[0]["id"] == todo_id


if __name__ == "__main__":
    main()
