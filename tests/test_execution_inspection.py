"""M01.4 execution.inspect: normalized receipts, replay and verification truth."""

from __future__ import annotations

import pytest

from conftest import http_get
from onto_platform.application.execution_inspection import execution_contract
from onto_platform.errors import AccessDeniedError, ValidationError


def _balance(platform, wid):
    return platform.ctx.gateway_for(wid).get_object("Vehicle/V001")["properties"]["balance"]


def test_inspect_returns_old_result_fields_receipt_and_next_actions(platform, workspace_id):
    contract = execution_contract()
    assert contract["read_only"] is True
    assert contract["not_found"].startswith("status=unknown")
    assert "receipt_ref" in contract["fields"]

    result = platform.capabilities.invoke(
        workspace_id, "admin", "Vehicle.recharge", target="Vehicle/V001",
        args={"amount": 5}, idempotency_key="inspect-ok")
    assert result["status"] == "succeeded" and result["ok"] is True
    assert result["receipt_ref"].startswith("receipt://")
    assert result["next_actions"][0]["action"] == "none"
    view = platform.executions.inspect(workspace_id, "admin", result["execution_id"])
    assert view["found"] is True
    assert view["status"] == "succeeded" and view["ok"] is True
    assert view["receipt_ref"] == result["receipt_ref"]
    assert view["execution_id"] == result["execution_id"]
    assert view["changes"] == result["changes"]
    assert view["output"] == result["output"]
    assert view["verification"] == result["verification"]
    assert view["function"] == "Vehicle.recharge"
    assert view["idempotency_key"] == "inspect-ok"
    assert view["record_id"].startswith("key_")


def test_inspect_missing_is_unknown_and_never_claims_success(platform, workspace_id):
    view = platform.executions.inspect(workspace_id, "admin", "exec_missing")
    assert view["schema"] == "onto.execution-inspection/1"
    assert view["found"] is False
    assert view["status"] == "unknown" and view["ok"] is False
    assert view["receipt_ref"] is None and view["changes"] == []
    assert view["next_actions"][0]["action"] == "inspect"
    # A missing receipt is read-only and does not create a ledger row.
    before = len(platform.ctx.repo.list("execution", workspace_id))
    platform.executions.inspect(workspace_id, "admin", "exec_missing")
    assert len(platform.ctx.repo.list("execution", workspace_id)) == before


def test_post_write_disconnect_replay_changes_business_once(platform, workspace_id):
    before = _balance(platform, workspace_id)
    first = platform.capabilities.invoke(
        workspace_id, "admin", "Vehicle.recharge", target="Vehicle/V001",
        args={"amount": 7}, idempotency_key="disconnect-once")
    after_first = _balance(platform, workspace_id)
    second = platform.capabilities.invoke(
        workspace_id, "admin", "Vehicle.recharge", target="Vehicle/V001",
        args={"amount": 7}, idempotency_key="disconnect-once")
    assert second["idempotent_replay"] is True
    assert second["execution_id"] == first["execution_id"]
    assert second["changes"] == first["changes"]
    assert _balance(platform, workspace_id) == after_first == before + 7
    records = [r for r in platform.ctx.repo.list("execution", workspace_id)
               if r.get("idempotency_key") == "disconnect-once"]
    assert len(records) == 1
    inspected = platform.executions.inspect(workspace_id, "admin", first["execution_id"])
    assert inspected["found"] is True and inspected["status"] == "succeeded"
    assert len(inspected["changes"]) == 1

    # Same key + action + space but a different actor or payload is a conflict,
    # not a replay; the original receipt is still reachable for its principal.
    platform.workspaces.add_member(workspace_id, "bob", "editor", "admin")
    with pytest.raises(ValidationError, match="different principal"):
        platform.capabilities.invoke(
            workspace_id, "bob", "Vehicle.recharge", target="Vehicle/V001",
            args={"amount": 7}, idempotency_key="disconnect-once")
    with pytest.raises(ValidationError, match="different invocation"):
        platform.capabilities.invoke(
            workspace_id, "admin", "Vehicle.recharge", target="Vehicle/V001",
            args={"amount": 8}, idempotency_key="disconnect-once")
    receipt = platform.executions.inspect_by_key(
        workspace_id, "admin", "Vehicle.recharge", "disconnect-once",
        args={"amount": 7})
    assert receipt["found"] is True and receipt["execution_id"] == first["execution_id"]
    with pytest.raises(ValidationError, match="payload"):
        platform.executions.inspect_by_key(
            workspace_id, "admin", "Vehicle.recharge", "disconnect-once",
            args={"amount": 8})
    hidden = platform.executions.inspect_by_key(
        workspace_id, "bob", "Vehicle.recharge", "disconnect-once")
    assert hidden["found"] is False and hidden["status"] == "unknown"


def test_verification_failure_is_failed_for_assistant_and_inspect(platform, workspace_id):
    from onto_platform.application.agent_runner import make_audited_invoker

    source = """
def execute(ctx):
    return {'ok': True}
"""
    cap = platform.capabilities.create(
        workspace_id, "admin", key="noop_check", name="不写回",
        target_type="Vehicle",
        inputs=[{"name": "amount", "type": "number"}],
        implementation={"kind": "python", "source": source},
        contract={"effects": ["balance"], "postconditions": [
            {"property": "balance", "op": "eq_prev_plus",
             "value": {"args": "amount"}}]})
    platform.capabilities.publish(workspace_id, cap["id"], "admin")
    gateway = platform.ctx.gateway_for(workspace_id)
    invoker = make_audited_invoker(platform.ctx, workspace_id, gateway, actor="admin")
    result = invoker("Vehicle.noop_check", target="Vehicle/V001", args={"amount": 3})
    assert result.ok is False and result.status == "failed"
    view = platform.executions.inspect(workspace_id, "admin", result.execution_id)
    assert view["ok"] is False and view["status"] == "failed"
    assert view["verification"]["post"]["ok"] is False
    assert view["next_actions"][0]["action"] == "verify_failed"
    assert "不得视为成功" in view["next_actions"][0]["label"]


def test_execution_inspect_route_is_read_only_and_permission_checked(platform, workspace_id, http_server):
    result = platform.capabilities.invoke(
        workspace_id, "admin", "Vehicle.recharge", target="Vehicle/V001",
        args={"amount": 2}, idempotency_key="inspect-http")
    base, wid = http_server
    status, view = http_get(
        base, f"/api/workspaces/{wid}/executions/{result['execution_id']}/inspect?user=admin")
    assert status == 200 and view["status"] == "succeeded"
    assert view["receipt_ref"] == result["receipt_ref"]
    with pytest.raises(AccessDeniedError):
        platform.executions.inspect(workspace_id, "intruder", result["execution_id"])
