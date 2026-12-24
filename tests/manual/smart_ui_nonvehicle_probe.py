"""Browser acceptance for V05: a non-vehicle workspace and a proven empty result."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from threading import Thread

from onto_platform.interfaces.api import build_handler
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta
from tests.conftest import make_platform


def main():
    platform = make_platform()
    wid = platform.workspaces.create("产品目录", actor="admin")["id"]
    platform.ontologies.create(wid, "商品", actor="admin")
    platform.ontologies.upsert_object(
        wid, "admin", "Product",
        properties=[
            {"name": "name", "type": "string"},
            {"name": "price", "type": "number"},
            {"name": "category", "type": "string"},
            {"name": "stock", "type": "integer"},
        ],
        description="产品",
    )
    platform.ontologies.publish(wid, "admin")
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=(
        ObjectUpsert(type="Product", id="P1", properties={
            "name": "咖啡豆", "price": 50, "category": "食品", "stock": 10}),
        ObjectUpsert(type="Product", id="P2", properties={
            "name": "茶叶", "price": 120, "category": "食品", "stock": 5}),
        ObjectUpsert(type="Product", id="P3", properties={
            "name": "杯子", "price": 30, "category": "家居", "stock": 0}),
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
