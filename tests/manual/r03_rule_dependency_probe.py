"""R03 browser acceptance: order, conflict and permission-aware recommendations."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from threading import Thread

from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform, seed_workspace
from tests.test_rule_dependency_advice import _make_rules, _precondition_cap


def main():
    platform = make_platform()
    wid = seed_workspace(platform)
    _make_rules(platform, wid)
    _precondition_cap(platform, wid, "low_review", "低余额复核", "lt", 50)
    _precondition_cap(platform, wid, "vip_review", "VIP 复核", "gte", 1000)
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
