"""M09.2 approval bindings, R0–R5 policy, independent approval and consume."""

from __future__ import annotations

from copy import deepcopy

import pytest

from onto_platform.application.execution_ledger import ExecutionLedger, args_fingerprint
from onto_platform.application.security.approval import RISK_POLICIES, approval_contract
from onto_platform.errors import ValidationError


SOURCE = """
def execute(ctx):
    vehicle = ctx.object()
    ctx.set(vehicle.ref, 'balance', (vehicle.get('balance') or 0) + ctx.args['amount'])
    return {'ok': True}
"""


def make_approval_capability(platform, wid, *, key="approval_tune", risk="high"):
    cap = platform.capabilities.create(
        wid, "admin", key=key, name="审批测试动作", target_type="Vehicle",
        inputs=[{"name": "amount", "type": "number", "required": True}],
        implementation={"kind": "python", "source": SOURCE},
        contract={"effects": ["balance"]}, risk=risk)
    platform.capabilities.publish(wid, cap["id"], "admin")
    return cap


def preview_for(platform, wid, cap_id, amount=10, target="Vehicle/V001"):
    return platform.capabilities.validate(
        wid, "admin", cap_id, {"amount": amount}, target=target)


def claim(platform, wid, execution_id, amount=10, key=None):
    return ExecutionLedger(platform.ctx).claim(
        wid, "admin", "Vehicle.approval_tune", "Vehicle/V001",
        {"amount": amount}, key or execution_id)


def balance(platform, wid):
    return platform.ctx.gateway_for(wid).get_object("Vehicle/V001")["properties"]["balance"]


def test_risk_policy_covers_r0_to_r5_and_low_tiers_need_no_approval(platform, workspace_id):
    contract = approval_contract()
    assert set(contract["risk_tiers"]) == {"R0", "R1", "R2", "R3", "R4", "R5"}
    assert RISK_POLICIES["R0"]["label"] == "定义、说明、帮助"
    assert RISK_POLICIES["R4"]["requires_independent_approval"] is True
    assert RISK_POLICIES["R5"]["requires_controlled_management"] is True
    assert RISK_POLICIES["R5"]["ai_can_execute"] is False
    assert RISK_POLICIES["R3"]["requires_confirmation"] is True
    assert "one transaction" in contract["constraints"]

    cap = make_approval_capability(platform, workspace_id, risk="normal")
    preview = preview_for(platform, workspace_id, cap["id"])
    low = platform.approvals.request(workspace_id, "admin", preview["preview_ref"])
    assert low["required"] is False and low["approval_ref"] is None
    assert low["risk_tier"] == "R2"

    with pytest.raises(ValidationError, match="downgraded"):
        platform.approvals.request(
            workspace_id, "admin", preview_for(platform, workspace_id, make_approval_capability(
                platform, workspace_id, key="approval_high", risk="high")["id"])["preview_ref"],
            risk_tier="R1")
    with pytest.raises(ValidationError, match="risk_tier"):
        platform.approvals.request(
            workspace_id, "admin", preview["preview_ref"], risk_tier="R9")


def test_r3_preview_confirmation_is_requester_only_and_binds_payload(platform, workspace_id):
    cap = make_approval_capability(platform, workspace_id, risk="normal")
    preview = preview_for(platform, workspace_id, cap["id"], amount=10)
    request = platform.approvals.request(
        workspace_id, "admin", preview["preview_ref"], risk_tier="R3")
    assert request["status"] == "pending_confirmation"
    platform.workspaces.add_member(workspace_id, "approver", "editor", "admin")
    with pytest.raises(ValidationError, match="only the requester"):
        platform.approvals.confirm(workspace_id, "approver", request["approval_ref"])
    confirmed = platform.approvals.confirm(
        workspace_id, "admin", request["approval_ref"], comment="preview checked")
    assert confirmed["status"] == "confirmed"
    before = balance(platform, workspace_id)

    # A different argument payload has a different digest and cannot consume.
    swapped = claim(platform, workspace_id, "exec-swapped", amount=20, key="ap-swap")
    with pytest.raises(ValidationError, match="payload digest"):
        platform.approvals.consume(
            workspace_id, preview["preview_ref"], request["approval_ref"],
            swapped.record["execution_id"])
    assert balance(platform, workspace_id) == before
    assert platform.ctx.repo.get("approval", workspace_id,
                                 request["approval_ref"])["status"] == "confirmed"

    good = claim(platform, workspace_id, "exec-good", amount=10, key="ap-good")
    decision = platform.approvals.consume(
        workspace_id, preview["preview_ref"], request["approval_ref"],
        good.record["execution_id"])
    assert decision["allow"] is True and decision["replayed"] is False
    assert decision["decision_ref"].startswith("approval_decision_")
    assert decision["risk_tier"] == "R3"
    assert decision.get("approver") == "admin"

    # Same execution may re-read the original decision; a new execution cannot.
    replay = platform.approvals.consume(
        workspace_id, preview["preview_ref"], request["approval_ref"],
        good.record["execution_id"])
    assert replay["replayed"] is True and replay["decision_ref"] == decision["decision_ref"]
    other = claim(platform, workspace_id, "exec-other", amount=10, key="ap-other")
    with pytest.raises(ValidationError, match="different execution"):
        platform.approvals.consume(
            workspace_id, preview["preview_ref"], request["approval_ref"],
            other.record["execution_id"])
    with pytest.raises(ValidationError, match="boolean"):
        platform.approvals.consume(
            workspace_id, preview["preview_ref"], True, good.record["execution_id"])


def test_r4_requires_independent_approval_and_rejects_self_approval(platform, workspace_id):
    cap = make_approval_capability(platform, workspace_id, risk="high")
    preview = preview_for(platform, workspace_id, cap["id"], amount=10)
    request = platform.approvals.request(workspace_id, "admin", preview["preview_ref"])
    assert request["risk_tier"] == "R4" and request["status"] == "pending_approval"
    with pytest.raises(ValidationError, match="self-approval"):
        platform.approvals.decide(
            workspace_id, "admin", request["approval_ref"], approved=True)
    platform.workspaces.add_member(workspace_id, "approver", "editor", "admin")
    approved = platform.approvals.decide(
        workspace_id, "approver", request["approval_ref"], approved=True,
        comment="two-person check")
    assert approved["status"] == "approved" and approved["approver"] == "approver"
    execution = claim(platform, workspace_id, "exec-r4", amount=10, key="ap-r4")
    decision = platform.approvals.consume(
        workspace_id, preview["preview_ref"], request["approval_ref"],
        execution.record["execution_id"])
    assert decision["allow"] is True and decision["approver"] == "approver"
    assert decision["risk_tier"] == "R4"
    assert platform.approvals.get_decision(
        workspace_id, "admin", decision["decision_ref"])["allow"] is True


def test_r4_expired_and_r5_controlled_management_cannot_consume(platform, workspace_id):
    cap = make_approval_capability(platform, workspace_id, risk="high")
    preview = preview_for(platform, workspace_id, cap["id"], amount=10)
    request = platform.approvals.request(workspace_id, "admin", preview["preview_ref"])
    platform.workspaces.add_member(workspace_id, "approver", "editor", "admin")
    platform.approvals.decide(workspace_id, "approver", request["approval_ref"], True)
    # Move the approval beyond its bound validity window directly (clock's
    # seconds resolution makes a zero-TTL request expire at creation time).
    row, version = platform.ctx.load_versioned("approval", workspace_id,
                                               request["approval_ref"])
    row["expires_at"] = "2000-01-01T00:00:00+00:00"
    platform.ctx.save_versioned("approval", row, version)
    execution = claim(platform, workspace_id, "exec-exp", amount=10, key="ap-exp")
    before = balance(platform, workspace_id)
    with pytest.raises(ValidationError, match="expired"):
        platform.approvals.consume(
            workspace_id, preview["preview_ref"], request["approval_ref"],
            execution.record["execution_id"])
    assert balance(platform, workspace_id) == before

    r5 = platform.approvals.request(
        workspace_id, "admin", preview_for(platform, workspace_id, make_approval_capability(
            platform, workspace_id, key="approval_r5", risk="high")["id"])["preview_ref"],
        risk_tier="R5")
    assert r5["risk_tier"] == "R5"
    with pytest.raises(ValidationError, match="controlled management"):
        platform.approvals.decide(workspace_id, "approver", r5["approval_ref"], True)
    with pytest.raises(ValidationError, match="controlled management"):
        platform.approvals.consume(workspace_id, r5["preview_ref"], r5["approval_ref"],
                                   execution.record["execution_id"])


def test_approval_http_routes(platform, workspace_id, http_server):
    from conftest import http_post
    cap = make_approval_capability(platform, workspace_id, risk="normal")
    base, wid = http_server
    preview = preview_for(platform, workspace_id, cap["id"], amount=9)
    status, request = http_post(
        base, f"/api/workspaces/{wid}/approvals/request?user=admin",
        {"preview_ref": preview["preview_ref"], "risk_tier": "R3"})
    assert status == 200 and request["status"] == "pending_confirmation"
    status, confirmed = http_post(
        base, f"/api/workspaces/{wid}/approvals/{request['approval_ref']}/confirm?user=admin", {})
    assert status == 200 and confirmed["status"] == "confirmed"
    execution = claim(platform, workspace_id, "exec-http", amount=9, key="ap-http")
    status, decision = http_post(
        base, f"/api/workspaces/{wid}/approvals/consume?user=admin",
        {"preview_ref": preview["preview_ref"],
         "approval_ref": request["approval_ref"],
         "execution_id": execution.record["execution_id"]})
    assert status == 200 and decision["allow"] is True
