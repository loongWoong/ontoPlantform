"""Browser acceptance for V03: a question drives a real DataTable query."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from threading import Thread

from onto_platform.interfaces.api import build_handler
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta
from tests.conftest import make_platform


def main():
    platform = make_platform()
    wid = platform.workspaces.create("订单视图验收", actor="admin")["id"]
    platform.ontologies.create(wid, "订单", actor="admin")
    platform.ontologies.upsert_object(
        wid, "admin", "Order",
        properties=[
            {"name": "region", "type": "string"},
            {"name": "amount", "type": "number"},
            {"name": "quantity", "type": "integer"},
            {"name": "ordered_at", "type": "datetime"},
        ],
    )
    platform.ontologies.publish(wid, "admin")
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=(
        ObjectUpsert(type="Order", id="O1", properties={
            "region": "north", "amount": 10, "quantity": 1,
            "ordered_at": "2026-01-01T10:00:00+00:00"}),
        ObjectUpsert(type="Order", id="O2", properties={
            "region": "north", "amount": 20, "quantity": 2,
            "ordered_at": "2026-01-01T10:05:00+00:00"}),
        ObjectUpsert(type="Order", id="O3", properties={
            "region": "south", "quantity": 1,
            "ordered_at": "2026-01-01T10:07:00+00:00"}),
        ObjectUpsert(type="Order", id="O4", properties={
            "region": "south", "amount": 30, "quantity": 4,
            "ordered_at": "2026-01-01T09:50:00+00:00"}),
        ObjectUpsert(type="Order", id="O5", properties={
            "amount": 40, "quantity": 5}),
    )))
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
