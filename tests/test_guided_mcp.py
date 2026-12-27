"""A task client uses the same public MCP surface across every template."""
import pytest

pytest.importorskip("mcp.server.fastmcp")
from onto_platform.interfaces.mcp import build_server
from tests.test_mcp import _call, _ok
from scripts.verify_task_matrix import TASKS, scenario, verify_business


def read(server, domain, action, **payload):
    req = {"domain":domain, "action":action, "payload":payload}
    return _ok(server, "platform_read", req)["data"]


def write(server, domain, action, key, **payload):
    req = {"domain":domain,"action":action,"payload":payload, "confirm":True, "idempotency_key":key}
    assert _call(server, "platform_read", req)[1]
    result = _ok(server, "platform_manage", req)["data"]
    assert _ok(server, "platform_manage", req)["data"] == result
    return result


@pytest.mark.parametrize("kind", TASKS)
def test_all_templates_via_mcp(platform,workspace_id,kind):
    p = platform
    w, inputs = scenario(p,workspace_id,kind)
    owner = build_server(platform=p, workspace_id=w, actor="admin",enable_write=True)
    catalog = read(owner, "task_guide","get_catalog")
    assert {t["id"] for t in catalog["templates"] if t["enabled"]} == set(TASKS)
    match = read(owner, "task_guide","recommend",intent=TASKS[kind])
    assert match["candidates"] == [kind] and not match["needs_choice"]
    check = read(owner,"task_guide","validate",template_id=kind, inputs=inputs)
    assert check["valid"] and not check["executed"]
    first = write(owner,"task_guide","begin","start",task_id="mcp",template_id=kind,
                  preview_digest=check["preview_digest"],inputs=inputs)
    for i in range(len(first["steps"])):
        state = read(owner,"tasks","get_progress",task_id="mcp")
        if state["status"]=="succeeded":
            break
        assert state["status"] in ("active","waiting_approval")
        args = {"task_id":"mcp","checkpoint_version":state["version"]}
        if state["can_run_checks"]:
            out = write(owner,"tasks","run_checks",f"check-{i}",**args)
            assert out["checks_completed"] and not out.get("error")
            continue
        patch = {}
        if state["next_action"]=="review":
            if kind in ("execute_action","diagnose_repair"):
                reviewer = build_server(platform=p,workspace_id=w,actor="reviewer",enable_write=True)
                pending, = read(reviewer,"task_guide","list_reviews")["items"]
                ref = pending["approval_ref"]
                detail = read(reviewer,"task_guide","get_review",approval_ref=ref)
                assert detail["can_review"] and not detail["stale"]
                write(reviewer,"action","approve","decide",approval_ref=ref,approved=True,comment="已核对")
            patch["approve_step"] = state["step"]
        out = write(owner,"tasks","resume",f"step-{i}",grant_ref=None,patch=patch,**args)
        assert not out.get("error")
    final = read(owner,"task_runs","get",task_id="mcp")
    assert final["status"] == "succeeded"
    assert all(row["attempts"] == 1 for row in final["steps"])
    assert read(owner,"task_guide","get_result",task_id="mcp")["kind"]
    verify_business(p,w,"mcp",kind,inputs)

