"""Browser acceptance for A01/A02 action forms, constraints and risk confirmation."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from threading import Thread

from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform, seed_workspace


INPUTS = [
    {"name": "amount", "type": "number", "minimum": 1, "maximum": 1000},
    {"name": "day", "type": "date", "minimum": "2026-01-01", "maximum": "2026-12-31"},
    {"name": "reason", "type": "string", "enum": ["维护", "测试"]},
    {"name": "approver", "type": "object_ref", "object_type": "Vehicle"},
    {"name": "memo", "type": "string", "required": False},
]

SOURCE = '''
def execute(ctx):
    vehicle = ctx.object()
    balance = vehicle.get("balance") or 0
    ctx.set(vehicle.ref, "balance", balance + ctx.args["amount"])
    return {"success": True, "reason": ctx.args["reason"],
            "day": ctx.args["day"], "approver": ctx.args["approver"],
            "memo": ctx.args.get("memo")}
'''


def main():
    platform = make_platform()
    wid = seed_workspace(platform)
    capability = platform.capabilities.create(
        wid, "admin", key="typed_action_ui", name="高风险受约束动作",
        target_type="Vehicle", inputs=INPUTS,
        implementation={"kind": "python", "source": SOURCE},
        contract={"preconditions": [{"property": "balance", "op": "gte", "value": 0}],
                  "effects": ["balance"]},
        risk="high",
    )
    platform.capabilities.publish(wid, capability["id"], "admin")
    with ThreadingHTTPServer(("127.0.0.1", 0), build_handler(platform)) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            subprocess.run([
                "node", str(Path(__file__).with_suffix(".cjs")),
                f"http://127.0.0.1:{server.server_port}", wid,
            ], check=True, timeout=120)
        finally:
            server.shutdown()
    vehicle = platform.ctx.gateway_for(wid).get_object("Vehicle/V001")
    assert vehicle["properties"]["balance"] == 130


if __name__ == "__main__":
    main()
