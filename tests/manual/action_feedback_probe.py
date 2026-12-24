"""Browser acceptance for A04: post-action refresh, diff, rules, audit and read-only."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from threading import Thread

from onto_platform.application.rule_usecases import RuleUseCases
from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform, seed_workspace


SOURCE = '''
def execute(ctx):
    vehicle = ctx.object()
    new = (vehicle.get("balance") or 0) + ctx.args["amount"]
    ctx.set(vehicle.ref, "balance", new)
    ctx.unlink(vehicle.ref, "passes", ctx.ref("TollStation", "ST002"))
    return {"success": True, "balance": new}
'''


def main():
    platform = make_platform()
    wid = seed_workspace(platform)
    rule = RuleUseCases(platform.ctx).create(
        wid, "admin", "低余额规则", "Vehicle",
        condition={"field": "balance", "op": "lt", "value": 120}, message="低余额")
    RuleUseCases(platform.ctx).publish(wid, "admin", rule["id"])
    capability = platform.capabilities.create(
        wid, "admin", key="settle_and_unlink", name="联动处置验证",
        target_type="Vehicle",
        inputs=[{"name": "amount", "type": "number", "minimum": 1}],
        implementation={"kind": "python", "source": SOURCE},
        contract={
            "effects": ["balance", "passes"],
            "postconditions": [{
                "property": "balance", "op": "eq_prev_plus",
                "value": {"args": "amount"},
            }],
        },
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
    gateway = platform.ctx.gateway_for(wid)
    assert gateway.get_object("Vehicle/V001")["properties"]["balance"] == 130
    assert gateway.related("Vehicle/V001", "passes", "out") == ["TollStation/ST001"]


if __name__ == "__main__":
    main()
