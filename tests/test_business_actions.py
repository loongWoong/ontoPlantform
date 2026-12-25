"""M07.3 business action preview, approval, idempotency and reconciliation."""

from __future__ import annotations

from copy import deepcopy

import pytest

from onto_platform.application.business_actions import business_action_contract
from onto_platform.errors import ConcurrencyConflictError, ValidationError
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta
from conftest import http_get, http_post


def _world(platform):
    wid = platform.workspaces.create("业务动作", actor="admin")["id"]
    platform.ontologies.create(wid, "账户", "admin")
    platform.ontologies.upsert_object(
        wid, "admin", "Account", properties=[
            {"name": "account_id", "type": "string", "required": True},
            {"name": "owner", "type": "string"},
            {"name": "balance", "type": "number"}], identity=["account_id"])
    platform.ontologies.publish(wid, "admin")
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=[
        ObjectUpsert(type="Account", id="A1", properties={
            "account_id": "A1", "owner": "alice", "balance": 1000})]))
    platform.workspaces.add_member(wid, "reviewer", "editor", "admin")
    return wid


class DeductHandler:
    def __init__(self, platform, wid):
        self.platform = platform
        self.wid = wid
        self.calls = 0

    def apply(self, intent):
        self.calls += 1
        obj = self.platform.ctx.gateway_for(self.wid).get_object(intent["target_ref"])
        amount = intent["params"]["amount"]
        self.platform.state.update_object(
            self.wid, "admin", intent["target_ref"],
            {"balance": obj["properties"]["balance"] - amount})
        return {"status": "succeeded", "output": {"charged": amount}}


class LostButQueryHandler:
    def __init__(self, platform, wid):
        self.platform = platform
        self.wid = wid
        self.calls = 0
        self.query_calls = 0

    def apply(self, intent):
        self.calls += 1
        obj = self.platform.ctx.gateway_for(self.wid).get_object(intent["target_ref"])
        self.platform.state.update_object(
            self.wid, "admin", intent["target_ref"],
            {"balance": obj["properties"]["balance"] - intent["params"]["amount"]})
        return {"status": "unknown", "error": "downstream applied but response lost"}

    def query(self, intent):
        self.query_calls += 1
        if self.query_calls == 1:
            return None  # first reconciliation attempt cannot query yet
        return {"applied": True, "downstream_ref": "tx-lost-1"}


class UnverifiableHandler:
    def __init__(self, platform, wid):
        self.platform = platform
        self.wid = wid
        self.calls = 0

    def apply(self, intent):
        self.calls += 1
        obj = self.platform.ctx.gateway_for(self.wid).get_object(intent["target_ref"])
        self.platform.state.update_object(
            self.wid, "admin", intent["target_ref"],
            {"balance": obj["properties"]["balance"] - intent["params"]["amount"]})
        return {"status": "unknown", "error": "timeout; cannot query downstream"}


def test_preview_approval_execute_readback_duplicate_and_suggestion(platform):
    assert business_action_contract()["schema"] == "onto.business-action/1"
    wid = _world(platform)
    handler = DeductHandler(platform, wid)
    platform.action.register_handler("deduct", handler)
    action = platform.action.register(
        wid, "admin", "扣款", "Account", handler_key="deduct",
        requires_approval=True, affected_fields=["balance"], rule_ids=["rule-debit"],
        params_schema={"amount": {"type": "number", "required": True}},
        compensation={"supported": True, "max_amount": 500,
                      "description": "可冲正 <=500"})
    preview = platform.action.preview(wid, "admin", action["action_ref"], "Account/A1",
                                     {"amount": 100}, idempotency_key="charge-1")
    assert preview["requires_approval"] is True and preview["compensable"] is True
    assert preview["impact"]["affected_fields"] == ["balance"]
    assert preview["impact"]["before"]["balance"] == 1000
    assert preview["compensation"]["max_amount"] == 500
    assert preview["idempotency_key"] == "charge-1"
    with pytest.raises(ValidationError):
        platform.action.execute(wid, "admin", action["action_ref"], "Account/A1",
                                preview["preview_ref"])
    assert handler.calls == 0
    request = platform.action.request_approval(wid, "admin", preview["preview_ref"])
    with pytest.raises(ValidationError, match="different editor"):
        platform.action.approve(wid, "admin", request["approval_ref"], True)
    approved = platform.action.approve(wid, "reviewer", request["approval_ref"], True, "ok")
    assert approved["status"] == "approved"
    executed = platform.action.execute(
        wid, "admin", action["action_ref"], "Account/A1", preview["preview_ref"],
        approved["approval_ref"])
    assert executed["status"] == "succeeded" and handler.calls == 1
    verification = executed["verification"]
    assert verification["readback_ok"] is True
    assert verification["before"]["balance"] == 1000
    assert verification["after"]["balance"] == 900
    assert any(row["field"] == "balance" and row["before"] == 1000
               and row["after"] == 900 for row in verification["changed_fields"])
    receipt = platform.action.get_receipt(wid, "admin", executed["receipt_ref"])
    assert receipt["intent_ref"] and platform.ctx.repo.get(
        "action_intent", wid, receipt["intent_ref"])["status"] == "pending"
    duplicate = platform.action.execute(
        wid, "admin", action["action_ref"], "Account/A1", preview["preview_ref"],
        approved["approval_ref"])
    assert duplicate["replayed"] is True and duplicate["receipt_ref"] == executed["receipt_ref"]
    assert handler.calls == 1
    assert platform.ctx.gateway_for(wid).get_object("Account/A1")["properties"]["balance"] == 900
    # Rule hit evidence maps to the registered action.
    platform.ctx.repo.put("rule_evaluation_evidence", wid, "rule-evi", {
        "hits": [{"rule_id": "rule-debit", "rule_version": 2,
                  "object_type": "Account", "object_ref": "Account/A1",
                  "explanation": "余额超过阈值"}]})
    suggestions = platform.action.recommend(wid, "admin", "rule-evi")
    assert suggestions["suggestions"][0]["action_ref"] == action["action_ref"]
    assert suggestions["suggestions"][0]["target_ref"] == "Account/A1"


def test_lost_downstream_response_reconciles_on_duplicate_without_double_deduction(platform):
    wid = _world(platform)
    handler = LostButQueryHandler(platform, wid)
    platform.action.register_handler("lost", handler)
    action = platform.action.register(
        wid, "admin", "丢失响应扣款", "Account", handler_key="lost",
        requires_approval=False, queryable=True, idempotent=True,
        affected_fields=["balance"],
        params_schema={"amount": {"type": "number", "required": True}})
    preview = platform.action.preview(wid, "admin", action["action_ref"], "Account/A1",
                                     {"amount": 200}, idempotency_key="lost-1")
    first = platform.action.execute(wid, "admin", action["action_ref"], "Account/A1",
                                    preview["preview_ref"])
    assert first["status"] == "manual_required"
    assert handler.calls == 1 and handler.query_calls == 1
    assert first["receipt"]["needs_reconciliation"] is True
    assert platform.ctx.gateway_for(wid).get_object("Account/A1")["properties"]["balance"] == 800
    duplicate = platform.action.execute(wid, "admin", action["action_ref"], "Account/A1",
                                        preview["preview_ref"])
    assert duplicate["status"] == "succeeded" and duplicate["reconciled"] is True
    assert duplicate["receipt_ref"] == first["receipt_ref"]
    assert handler.calls == 1 and handler.query_calls == 2
    assert duplicate["verification"]["after"]["balance"] == 800
    assert duplicate["receipt"]["downstream_ref"] == "tx-lost-1"
    assert platform.ctx.gateway_for(wid).get_object("Account/A1")["properties"]["balance"] == 800


def test_unverifiable_unknown_stays_manual_required_and_never_auto_retries(platform):
    wid = _world(platform)
    handler = UnverifiableHandler(platform, wid)
    platform.action.register_handler("unverifiable", handler)
    action = platform.action.register(
        wid, "admin", "无法查证扣款", "Account", handler_key="unverifiable",
        requires_approval=False, queryable=False, idempotent=False,
        affected_fields=["balance"],
        params_schema={"amount": {"type": "number", "required": True}})
    preview = platform.action.preview(wid, "admin", action["action_ref"], "Account/A1",
                                     {"amount": 300}, idempotency_key="unknown-1")
    first = platform.action.execute(wid, "admin", action["action_ref"], "Account/A1",
                                    preview["preview_ref"])
    assert first["status"] == "manual_required"
    assert first["receipt"]["needs_reconciliation"] is True
    duplicate = platform.action.execute(wid, "admin", action["action_ref"], "Account/A1",
                                        preview["preview_ref"])
    assert duplicate["status"] == "manual_required"
    assert handler.calls == 1
    balance = platform.ctx.gateway_for(wid).get_object("Account/A1")["properties"]["balance"]
    assert balance == 700
    reconciled = platform.action.reconcile(wid, "admin", first["receipt_ref"])
    assert reconciled["status"] == "manual_required"
    assert handler.calls == 1
    assert platform.ctx.gateway_for(wid).get_object("Account/A1")["properties"]["balance"] == 700


def test_target_change_after_preview_conflicts_before_downstream(platform):
    wid = _world(platform)
    handler = DeductHandler(platform, wid)
    platform.action.register_handler("deduct2", handler)
    action = platform.action.register(
        wid, "admin", "扣款2", "Account", handler_key="deduct2",
        requires_approval=False, affected_fields=["balance"],
        params_schema={"amount": {"type": "number", "required": True}})
    preview = platform.action.preview(wid, "admin", action["action_ref"], "Account/A1",
                                     {"amount": 10}, idempotency_key="conflict-1")
    platform.state.update_object(wid, "admin", "Account/A1", {"balance": 999})
    with pytest.raises(ConcurrencyConflictError):
        platform.action.execute(wid, "admin", action["action_ref"], "Account/A1",
                                preview["preview_ref"])
    assert handler.calls == 0


def test_business_action_http_roundtrip(platform, http_server):
    wid = _world(platform)
    handler = DeductHandler(platform, wid)
    platform.action.register_handler("http-deduct", handler)
    base, _ = http_server
    status, action = http_post(base, f"/api/workspaces/{wid}/action/register?user=admin", {
        "name": "HTTP扣款", "target_type": "Account", "handler_key": "http-deduct",
        "requires_approval": False, "affected_fields": ["balance"],
        "params_schema": {"amount": {"type": "number", "required": True}}})
    assert status == 200, action
    status, preview = http_post(base, f"/api/workspaces/{wid}/action/preview?user=admin", {
        "action_ref": action["action_ref"], "target_ref": "Account/A1",
        "params": {"amount": 5}, "idempotency_key": "http-action-1"})
    assert status == 200, preview
    status, executed = http_post(base, f"/api/workspaces/{wid}/action/execute?user=admin", {
        "action_ref": action["action_ref"], "target_ref": "Account/A1",
        "preview_ref": preview["preview_ref"]})
    assert status == 200 and executed["status"] == "succeeded"
    assert platform.ctx.gateway_for(wid).get_object("Account/A1")["properties"]["balance"] == 995
    status, got = http_get(
        base, f"/api/workspaces/{wid}/action/receipts/{executed['receipt_ref']}?user=admin")
    assert status == 200 and got["status"] == "succeeded"
