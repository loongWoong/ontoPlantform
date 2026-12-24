"""Q03 browser acceptance: aggregate pushdown and source-side sort plan display."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread

from examples.highway_settlement.zero_etl import setup
from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform


def main():
    platform = make_platform()
    with TemporaryDirectory() as tmp:
        wid, aid, spec = setup(platform, Path(tmp))
        platform.applications.add_query(
            wid, aid, "admin", "sorted_passes", "PassRecord")
        platform.applications.read_plans.configure(
            wid, aid, "admin", "sorted_passes", {
                "root": spec["root"], "readers": ["admin"],
                "params": {"start": "ts__gte", "end": "ts__lt"},
                "window": spec["window"], "joins": {}, "limit": 3,
                "sort": {"by": "fee", "direction": "desc"},
            })
        platform.applications.add_query(
            wid, aid, "admin", "pass_stats", "PassRecord")
        platform.applications.read_plans.configure(
            wid, aid, "admin", "pass_stats", {
                "root": spec["root"], "readers": ["admin"],
                "params": {"start": "ts__gte", "end": "ts__lt"},
                "window": spec["window"], "joins": {}, "limit": 20,
                "sort": {"by": "total_fee", "direction": "desc"},
                "aggregate": {
                    "group_by": ["plate"],
                    "metrics": [
                        {"as": "row_count", "op": "count"},
                        {"as": "total_fee", "op": "sum", "field": "fee"},
                        {"as": "avg_fee", "op": "avg", "field": "fee"},
                    ],
                },
            })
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
