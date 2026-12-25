"""M03.1 semantic channel: read adapters, default read-only and unified writes."""

from __future__ import annotations

import json

import pytest

from onto_platform.application.channel_usecases import READ_ROUTES, channel_contract
from onto_platform.errors import AccessDeniedError, NotFoundError, ValidationError


def _recharge(platform, wid):
    return next(row for row in platform.capabilities.list(wid, "admin")
                if row.get("key") == "recharge")


def _balance(platform, wid):
    return platform.ctx.gateway_for(wid).get_object("Vehicle/V001")["properties"]["balance"]


def test_channel_contract_and_semantic_read_aliases_match_underlying_query(platform, workspace_id):
    contract = channel_contract()
    assert contract["schema"] == "onto.channel-invoke/1"
    assert contract["write"].startswith("default read-only")
    assert {"objects.query", "object.get", "capability.list", "policy.check",
            "context.resolve"} <= set(contract["read_routes"])
    assert set(READ_ROUTES) >= {"execution.inspect", "gate.check"}

    direct = platform.unified_objects(workspace_id, "admin", "Vehicle")
    via_channel = platform.channel.invoke(
        workspace_id, "admin", "objects.query",
        {"object_type": "Vehicle", "limit": 50})
    alias = platform.channel.invoke(
        workspace_id, "admin", "objects_query",
        {"object_type": "Vehicle", "limit": 50})
    assert via_channel["read_only"] is True and via_channel["execution_id"] is None
    assert via_channel["result"]["total"] == direct["total"]
    assert {row["object"]["id"] for row in via_channel["result"]["records"]} == {
        row["object"]["id"] for row in direct["records"]}
    assert alias["result"]["total"] == direct["total"]

    one = platform.channel.invoke(workspace_id, "admin", "object.get",
                                  {"ref": "Vehicle/V001"})
    assert one["result"]["object"]["id"] == "V001"
    listing = platform.channel.invoke(workspace_id, "admin", "capability.list", {})
    assert isinstance(listing["result"], list) and listing["result"]
    with pytest.raises(NotFoundError):
        platform.channel.invoke(workspace_id, "admin", "missing.semantic.id", {})


def test_channel_is_read_only_by_default_and_write_needs_idempotency(platform, workspace_id):
    before = _balance(platform, workspace_id)
    payload = {"target": "Vehicle/V001", "args": {"amount": 5},
               "idempotency_key": "channel-write-1"}
    with pytest.raises(AccessDeniedError, match="write is disabled"):
        platform.channel.invoke(workspace_id, "admin", "Vehicle.recharge", payload)
    assert _balance(platform, workspace_id) == before
    with pytest.raises(ValidationError, match="idempotency_key"):
        platform.channel.invoke(workspace_id, "admin", "Vehicle.recharge",
                                {"target": "Vehicle/V001", "args": {"amount": 5}},
                                write=True)
    assert _balance(platform, workspace_id) == before


def test_channel_write_goes_through_capability_validation_and_ledger(platform, workspace_id):
    row = _recharge(platform, workspace_id)
    preview = platform.capabilities.validate(
        workspace_id, "admin", row["id"], {"amount": 5}, target="Vehicle/V001")
    before = _balance(platform, workspace_id)
    payload = {"target": "Vehicle/V001", "args": {"amount": 5},
               "idempotency_key": "channel-write-2"}
    with pytest.raises(ValidationError, match="different input"):
        platform.channel.invoke(
            workspace_id, "admin", "Vehicle.recharge",
            {**payload, "args": {"amount": 6}}, preview["preview_ref"], write=True)
    assert _balance(platform, workspace_id) == before

    result = platform.channel.invoke(
        workspace_id, "admin", "Vehicle.recharge", payload,
        preview["preview_ref"], write=True)
    assert result["ok"] is True and result["status"] == "succeeded"
    assert result["execution_id"] and result["receipt_ref"].startswith("receipt://")
    assert result["read_only"] is False
    assert _balance(platform, workspace_id) == before + 5
    replay = platform.channel.invoke(
        workspace_id, "admin", row["id"], payload, write=True)
    assert replay["result"]["idempotent_replay"] is True
    assert replay["execution_id"] == result["execution_id"]
    assert _balance(platform, workspace_id) == before + 5
    with pytest.raises(ValidationError, match="override"):
        platform.channel.invoke(workspace_id, "admin", "objects.query",
                                {"object_type": "Vehicle", "actor": "root"})


def test_channel_read_and_rest_apply_the_same_actor_field_mask(platform, workspace_id, http_server):
    from conftest import http_post
    from tests.test_security import _publish, _viewer_document

    platform.workspaces.add_member(workspace_id, "bob", "viewer", "admin")
    document = _viewer_document()
    for rule in document["actionPolicies"]:
        if rule.get("action") == "object.read":
            rule["fieldMasks"] = [{"field": "plate", "mask": "plate"}]
    _publish(platform, workspace_id, document, approver="approver")

    channel = platform.channel.invoke(
        workspace_id, "bob", "objects.query", {"object_type": "Vehicle"})
    base, wid = http_server
    status, rest = http_post(
        base, f"/api/workspaces/{wid}/objects/query?user=bob",
        {"object_type": "Vehicle"})
    assert status == 200
    for result in (channel["result"], rest):
        records = result["records"]
        assert records
        plates = [row["object"]["properties"]["plate"] for row in records]
        assert all(plate != "鲁A12345" for plate in plates)
        assert any("***" in plate for plate in plates)


def test_channel_http_route_reports_describe_and_read(platform, workspace_id, http_server):
    from conftest import http_post
    base, wid = http_server
    status, desc = http_post(
        base, f"/api/workspaces/{wid}/channel/describe?user=admin", {})
    assert status == 200 and desc["schema"] == "onto.channel-invoke/1"
    status, result = http_post(
        base, f"/api/workspaces/{wid}/channel/invoke?user=admin",
        {"capability_id": "objects.query",
         "payload": {"object_type": "Vehicle"}})
    assert status == 200 and result["ok"] is True and result["read_only"] is True
    assert result["result"]["total"] >= 1
