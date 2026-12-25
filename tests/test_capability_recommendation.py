"""M02.3 contextual capability recommendation and resumable form handoff."""

from __future__ import annotations

import pytest

from onto_platform.application.capability_recommendation import recommendation_contract
from onto_platform.errors import AccessDeniedError, ConcurrencyConflictError, ValidationError

SOURCE = """
def execute(ctx):
    vehicle = ctx.object()
    balance = vehicle.get("balance") or 0
    ctx.set(vehicle.ref, "balance", balance + ctx.args["amount"])
    return {"success": True}
"""


def _cap(platform, wid, key, name, description="", *, inputs=None, contract=None,
         target_type="Vehicle"):
    cap = platform.capabilities.create(
        wid, "admin", key=key, name=name, target_type=target_type,
        description=description, inputs=inputs or [],
        implementation={"kind": "python", "source": SOURCE},
        contract=contract or {})
    platform.capabilities.publish(wid, cap["id"], "admin")
    return cap


def _context(platform, wid, task_id="rec-task"):
    return platform.context.resolve(
        wid, "admin", task_id, ["Vehicle/V001"])["context_ref"]


def test_search_filters_authorization_precondition_and_lists_only_relevant(platform, workspace_id):
    context_ref = _context(platform, workspace_id)
    fast = _cap(platform, workspace_id, "recharge_fast", "车辆快速充值",
                "充值车辆余额", inputs=[{"name": "amount", "type": "number",
                                           "required": True}])
    _cap(platform, workspace_id, "annual_check", "车辆年检", "车辆年检预约")
    _cap(platform, workspace_id, "insurance", "车辆保险", "车辆续保")
    blocked = _cap(platform, workspace_id, "recharge_blocked", "车辆充值冻结",
                   "充值余额", contract={"preconditions": [
                       {"property": "balance", "op": "gte", "value": 999999}]})
    assert recommendation_contract()["schema"] == "onto.capability-search/1"
    result = platform.capabilities.search(
        workspace_id, "admin", "给车辆充值", context_ref, limit=8)
    names = {row["name"] for row in result["candidates"]}
    assert names == {"车辆充值", "车辆快速充值"}
    assert result["total"] == 2 and len(result["candidates"]) == 2
    assert result["next_cursor"] is None
    candidate = next(row for row in result["candidates"] if row["capability_id"] == fast["id"])
    assert candidate["function"] == "Vehicle.recharge_fast"
    assert candidate["score"] > 0 and "intent" in candidate["reasons"]
    assert candidate["missing_inputs"] == ["amount"]
    assert candidate["defaults"] == {}
    assert candidate["preview"]["preview_ref"]
    assert candidate["understanding"]["focus_refs"] == ["Vehicle/V001"]
    assert candidate["evidence"]["context_ref"] == context_ref
    assert candidate["step_ref"] == candidate["form"]["step_ref"]
    assert candidate["form"]["fields"][0]["name"] == "amount"
    assert candidate["manual_entry"]["deep_link"].startswith(f"#/w/{workspace_id}/capability")
    assert all(row["capability_id"] != blocked["id"] for row in result["candidates"])


def test_search_authorization_filter_and_cursor_cap(platform, workspace_id, monkeypatch):
    context_ref = _context(platform, workspace_id)
    created = []
    for i in range(10):
        created.append(_cap(platform, workspace_id, f"topup_{i}",
                            f"车辆充值方案{i}", "充值车辆余额"))
    original = platform.policy.check

    def deny_one(ws, actor, subject, resource, operation, **kwargs):
        result = original(ws, actor, subject, resource, operation, **kwargs)
        if isinstance(resource, dict) and resource.get("id") == created[0]["id"]:
            return {**result, "allow": False}
        return result

    monkeypatch.setattr(platform.policy, "check", deny_one)
    first = platform.capabilities.search(
        workspace_id, "admin", "车辆充值", context_ref, limit=100)
    assert len(first["candidates"]) == 8
    assert first["limit"] == 8 and first["next_cursor"] == "8"
    assert all(row["capability_id"] != created[0]["id"] for row in first["candidates"])
    second = platform.capabilities.search(
        workspace_id, "admin", "车辆充值", context_ref,
        first["next_cursor"], limit=100)
    ids = [row["capability_id"] for row in first["candidates"] + second["candidates"]]
    assert len(ids) == len(set(ids))
    assert second["next_cursor"] is None
    assert second["total"] == first["total"]


def test_form_keeps_same_step_and_wrong_tool_never_executes(platform, workspace_id):
    context_ref = _context(platform, workspace_id)
    fast = _cap(platform, workspace_id, "recharge_fast", "车辆快速充值",
                "充值车辆余额", inputs=[{"name": "amount", "type": "number",
                                           "required": True}])
    result = platform.capabilities.search(workspace_id, "admin", "给车辆充值", context_ref)
    candidate = next(row for row in result["candidates"] if row["capability_id"] == fast["id"])
    step_ref = candidate["step_ref"]
    form = platform.capabilities.open_form(workspace_id, "admin", step_ref)
    assert form["status"] == "needs_input" and form["missing_inputs"] == ["amount"]
    assert form["task_id"] == "rec-task" and form["context_ref"] == context_ref
    ready = platform.capabilities.submit_form(workspace_id, "admin", step_ref,
                                               {"amount": 5})
    assert ready["step_ref"] == step_ref and ready["task_id"] == "rec-task"
    assert ready["status"] == "ready" and ready["missing_inputs"] == []
    assert ready["preview"]["ready"] is True
    assert ready["preview_ref"] == ready["preview"]["preview_ref"]

    balance = platform.ctx.gateway_for(workspace_id).get_object("Vehicle/V001")["properties"]["balance"]
    with pytest.raises(ValidationError, match="does not match"):
        platform.capabilities.execute(workspace_id, "admin", step_ref,
                                      candidate_id="wrong-tool",
                                      idempotency_key="wrong-tool-key")
    assert platform.ctx.gateway_for(workspace_id).get_object(
        "Vehicle/V001")["properties"]["balance"] == balance
    execution = platform.capabilities.execute(
        workspace_id, "admin", step_ref, candidate_id=fast["id"],
        idempotency_key="rec-form-1")
    assert execution["ok"] is True and execution["execution_id"]
    assert platform.ctx.gateway_for(workspace_id).get_object(
        "Vehicle/V001")["properties"]["balance"] == balance + 5


def test_stale_context_rejects_form_and_rechecks_authorization(platform, workspace_id):
    context_ref = _context(platform, workspace_id)
    result = platform.capabilities.search(workspace_id, "admin", "车辆充值", context_ref)
    step_ref = result["candidates"][0]["step_ref"]
    platform.context.resolve(workspace_id, "admin", "rec-task", ["Vehicle/V001"],
                             {"status": "active"})
    with pytest.raises(ConcurrencyConflictError):
        platform.capabilities.open_form(workspace_id, "admin", step_ref)

    fresh = _context(platform, workspace_id, "auth-task")
    form = platform.capabilities.search(
        workspace_id, "admin", "车辆充值", fresh)["candidates"][0]["step_ref"]
    platform.workspaces.add_member(workspace_id, "bob", "viewer", "admin")
    platform.workspaces.add_member(workspace_id, "carol", "editor", "admin")
    # The form is still readable for a member, but its capability may be denied
    # by policy; a denied actor must not be able to submit.
    original = platform.policy.check
    def deny(ws, actor, subject, resource, operation, **kwargs):
        if actor == "carol":
            return {"allow": False}
        return original(ws, actor, subject, resource, operation, **kwargs)
    platform.policy.check = deny
    with pytest.raises(AccessDeniedError):
        platform.capabilities.submit_form(workspace_id, "carol", form, {"amount": 1})


def test_http_search_form_and_execute_roundtrip(platform, workspace_id, http_server):
    from conftest import http_get, http_post
    base, wid = http_server
    context_ref = _context(platform, wid, "http-rec-task")
    cap = _cap(platform, wid, "recharge_fast", "车辆快速充值", "充值车辆余额",
               inputs=[{"name": "amount", "type": "number", "required": True}])
    status, found = http_post(base, f"/api/workspaces/{wid}/capabilities/search?user=admin",
                              {"intent": "给车辆充值", "context_ref": context_ref})
    assert status == 200 and found["total"] == 2
    candidate = next(row for row in found["candidates"]
                     if row["capability_id"] == cap["id"])
    status, form = http_get(
        base, f"/api/workspaces/{wid}/capability-steps/{candidate['step_ref']}?user=admin")
    assert status == 200 and form["status"] == "needs_input"
    status, filled = http_post(
        base, f"/api/workspaces/{wid}/capability-steps/{candidate['step_ref']}/input?user=admin",
        {"inputs": {"amount": 2}})
    assert status == 200 and filled["status"] == "ready"
    status, result = http_post(
        base, f"/api/workspaces/{wid}/capability-steps/{candidate['step_ref']}/execute?user=admin",
        {"candidate_id": cap["id"], "idempotency_key": "http-rec-key"})
    assert status == 200 and result["ok"] is True
