"""G01: history/as-of/change-log follow the same row scope and field masks."""

from __future__ import annotations

import json

from onto_platform.application.security.policy import default_policy_document
from tests.conftest import http_get, seed_workspace


def _publish(platform, wid, document, *, approver="approver"):
    platform.ctx.repo.put("membership", wid, approver, {
        "workspace_id": wid, "user": approver, "role": "owner"})
    created = platform.security.create_policy(wid, "admin", document=document)
    platform.security.validate_policy(wid, "admin", created["id"])
    platform.security.approve_policy(wid, approver, created["id"])
    return platform.security.publish_policy(wid, approver, created["id"])


def _with_field_mask(field="plate"):
    document = default_policy_document()
    for rule in document["actionPolicies"]:
        if rule.get("action") == "object.read" and rule.get("resource") == "*":
            rule["fieldMasks"] = [{"field": field, "mask": "plate"}]
    return document


def _with_row_scope():
    document = default_policy_document()
    document["scopes"]["rich_only"] = {"filter": {"all": [
        {"field": "tenant_id", "op": "eq",
         "valueFrom": "context.tenant_id"},
        {"field": "balance", "op": "gt", "value": 50},
    ]}}
    for rule in document["actionPolicies"]:
        if rule.get("action") == "object.read" and rule.get("resource") == "*":
            rule.update({"resource": "Vehicle", "allowRoles": ["viewer"],
                         "scope": "rich_only"})
    return document


def test_as_of_and_history_apply_field_masks(platform):
    wid = seed_workspace(platform)
    platform.workspaces.add_member(wid, "bob", "viewer", "admin")
    before = platform.ctx.gateway_for(wid).observe_changes(0)[-1]["seq"]
    platform.state.update_object(
        wid, "admin", "Vehicle/V001", {"plate": "鲁A99999"})
    _publish(platform, wid, _with_field_mask("plate"))

    snapshot = platform.history.object_as_of(
        wid, "bob", "Vehicle/V001", before)
    assert snapshot is not None
    assert "鲁A12345" not in json.dumps(snapshot, ensure_ascii=False)
    assert snapshot["properties"]["plate"].startswith("鲁A")
    assert "*" in snapshot["properties"]["plate"]

    history = platform.history.changes_for(wid, "bob", "Vehicle/V001")
    history_text = json.dumps(history, ensure_ascii=False)
    assert "鲁A12345" not in history_text and "鲁A99999" not in history_text
    assert "*" in history_text
    prop_change = next(change for entry in history["changes"]
                       for change in entry["changes"]
                       if change.get("kind") == "set_property")
    assert "*" in prop_change["old"] and "*" in prop_change["new"]
    assert prop_change["old"] != "鲁A12345"
    assert prop_change["new"] != "鲁A99999"

    current = platform.history.object_as_of(
        wid, "bob", "Vehicle/V001", before + 1)
    assert current is not None
    assert current["properties"]["plate"] != "鲁A99999"
    assert "鲁A99999" not in json.dumps(current, ensure_ascii=False)


def test_row_scope_hides_as_of_history_and_change_stream(platform):
    wid = seed_workspace(platform)
    platform.workspaces.add_member(wid, "bob", "viewer", "admin")
    _publish(platform, wid, _with_row_scope())
    raw = platform.ctx.gateway_for(wid)
    before = raw.observe_changes(0)[-1]["seq"]
    assert platform.ctx.security.filter_objects(
        wid, "bob",
        [raw.get_object("Vehicle/V001"), raw.get_object("Vehicle/V002")],
        resource_type="Vehicle")
    visible = platform.ctx.security.filter_objects(
        wid, "bob",
        [raw.get_object("Vehicle/V001"), raw.get_object("Vehicle/V002")],
        resource_type="Vehicle")
    assert [obj["id"] for obj in visible] == ["V001"]

    hidden = platform.history.object_as_of(
        wid, "bob", "Vehicle/V002", before)
    assert hidden is None
    assert platform.history.changes_for(
        wid, "bob", "Vehicle/V002")["changes"] == []
    changes = platform.history.visible_changes(wid, "bob")
    text = json.dumps(changes, ensure_ascii=False)
    assert "Vehicle/V002" not in text
    assert "鲁B67890" not in text
    # V001 stays readable (balance 100 > 50) and its history remains intact.
    shown = platform.history.object_as_of(
        wid, "bob", "Vehicle/V001", before)
    assert shown is not None and shown["properties"]["balance"] == 100


def test_history_http_does_not_leak_masked_values(http_server, platform):
    base, wid = http_server
    platform.workspaces.add_member(wid, "bob", "viewer", "admin")
    before = platform.ctx.gateway_for(wid).observe_changes(0)[-1]["seq"]
    platform.state.update_object(
        wid, "admin", "Vehicle/V001", {"plate": "鲁A99999"})
    _publish(platform, wid, _with_field_mask("plate"))

    status, snapshot = http_get(
        base,
        f"/api/workspaces/{wid}/state/as-of?ref=Vehicle/V001&seq={before}"
        "&user=bob")
    assert status == 200
    assert "鲁A12345" not in json.dumps(snapshot, ensure_ascii=False)
    assert "*" in snapshot["properties"]["plate"]
    status, history = http_get(
        base,
        f"/api/workspaces/{wid}/state/history?ref=Vehicle/V001&user=bob")
    assert status == 200
    assert "鲁A12345" not in json.dumps(history, ensure_ascii=False)
    status, changes = http_get(
        base, f"/api/workspaces/{wid}/changes?user=bob")
    assert status == 200
    assert "鲁A12345" not in json.dumps(changes, ensure_ascii=False)
    # The published mask applies to the wildcard object.read rule for all
    # matching roles, so admin sees the same protected change stream.
    status, admin_changes = http_get(
        base, f"/api/workspaces/{wid}/changes?user=admin")
    assert status == 200
    assert "鲁A12345" not in json.dumps(admin_changes, ensure_ascii=False)
    assert "*" in json.dumps(admin_changes, ensure_ascii=False)


def test_audit_http_masks_state_values_and_action_diffs(http_server, platform):
    base, wid = http_server
    platform.workspaces.add_member(wid, "bob", "viewer", "admin")
    platform.state.update_object(
        wid, "admin", "Vehicle/V001", {"plate": "鲁A99999"})
    platform.capabilities.invoke(
        wid, "admin", "Vehicle.recharge", target="Vehicle/V001",
        args={"amount": 5})
    document = default_policy_document()
    for rule in document["actionPolicies"]:
        if rule.get("action") == "object.read" and rule.get("resource") == "*":
            rule["fieldMasks"] = [
                {"field": "plate", "mask": "plate"},
                {"field": "balance", "mask": "strip"},
            ]
    _publish(platform, wid, document)

    status, audit = http_get(
        base, f"/api/workspaces/{wid}/audit?limit=500&user=bob")
    assert status == 200
    text = json.dumps(audit, ensure_ascii=False)
    assert "鲁A12345" not in text and "鲁A99999" not in text
    updates = [entry for entry in audit
               if entry.get("action") == "state.object.update"]
    update = next(entry for entry in updates
                  if entry.get("target") == "Vehicle/V001")
    assert "*" in update["detail"]["properties"]["plate"]
    invoked = [entry for entry in audit
               if entry.get("action") == "capability.invoke"]
    invoke = invoked[-1]
    change = invoke["detail"]["changes"][0]
    assert change["kind"] == "set_property" and change["property"] == "balance"
    assert "old" not in change and "new" not in change
    assert change.get("masked") is True
    # Stored evidence stays immutable and complete for forensic use.
    stored = platform.ctx.audit.list(wid, limit=500)
    raw = [entry for entry in stored
           if entry.get("action") == "state.object.update"]
    assert any(entry["detail"].get("properties", {}).get("plate") == "鲁A99999"
               for entry in raw)
