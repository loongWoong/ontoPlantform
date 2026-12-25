"""M01.3 capability.validate: field paths, preview and version binding."""

from __future__ import annotations

from copy import deepcopy

import pytest

from onto_platform.errors import ConcurrencyConflictError


TYPED_INPUTS = [
    {"name": "amount", "type": "number", "required": True,
     "minimum": 1, "maximum": 1000, "unit": "元"},
    {"name": "reason", "type": "string", "required": True,
     "enum": ["巡检", "测试"]},
    {"name": "approver", "type": "object_ref", "required": False,
     "object_type": "Vehicle"},
    {"name": "note", "type": "string", "required": True,
     "default": "默认备注", "default_source": "capability_input"},
    {"name": "notify_phone", "type": "string", "required": False,
     "mutually_exclusive": ["notify_email"]},
    {"name": "notify_email", "type": "string", "required": False},
]

SOURCE = """
def execute(ctx):
    vehicle = ctx.object()
    amount = ctx.args['amount']
    ctx.set(vehicle.ref, 'balance', (vehicle.get('balance') or 0) + amount)
    return {'more': amount, 'note': ctx.args.get('note'), 'approver': ctx.args.get('approver')}
"""


def make_typed(platform, wid, key="tune_typed"):
    capability = platform.capabilities.create(
        wid, "admin", key=key, name="受约束的参数动作", target_type="Vehicle",
        description="M01.3 preview test",
        inputs=TYPED_INPUTS,
        implementation={"kind": "python", "source": SOURCE},
        contract={
            "effects": ["balance"],
            "postconditions": [{"property": "balance", "op": "eq_prev_plus",
                                "value": {"args": "amount"}}],
            "idempotent": True,
        })
    platform.capabilities.publish(wid, capability["id"], "admin")
    return capability


def _row(platform, wid, cap_id):
    return next(row for row in platform.capabilities.list(wid, "admin")
                if row["id"] == cap_id)


def test_validate_normalizes_defaults_units_and_previews_changes_without_mutation(platform, workspace_id):
    created = make_typed(platform, workspace_id)
    cap_id = created["id"]
    before = deepcopy(_row(platform, workspace_id, cap_id))
    result = platform.capabilities.validate(
        workspace_id, "admin", cap_id,
        {"amount": 50, "reason": "巡检", "approver": "Vehicle/V002"},
        target="Vehicle/V001")
    assert result["schema"] == "onto.capability-validation/1"
    assert result["ready"] is True and result["issues"] == []
    assert result["resource_version"].startswith("sha256:")
    assert result["normalized_input"] == {
        "amount": 50, "reason": "巡检", "approver": "Vehicle/V002",
        "note": "默认备注",
    }
    assert result["defaults"]["note"] == {
        "value": "默认备注", "source": "capability_input"}
    assert result["units"] == {"amount": "元"}
    assert result["missing_fields"] == []
    # The preview is a prediction from the declared contract, not an execute.
    change = result["changes"][0]
    assert change["field"] == "balance"
    assert change["before"] == 100 and change["after"] == 150
    assert change["known"] is True and change["changed"] is True
    assert any(item["kind"] == "target" and item["ref"] == "Vehicle/V001"
               and item["exists"] is True for item in result["affected_resources"])
    assert any(item["kind"] == "input_ref" and item["ref"] == "Vehicle/V002"
               for item in result["affected_resources"])

    # Deterministic preview references include normalized input + target
    # version and the preview itself does not mutate the capability row.
    again = platform.capabilities.validate(
        workspace_id, "admin", cap_id,
        {"amount": 50, "reason": "巡检", "approver": "Vehicle/V002"},
        target="Vehicle/V001")
    assert again["preview_ref"] == result["preview_ref"]
    assert deepcopy(_row(platform, workspace_id, cap_id)) == before
    record = platform.ctx.repo.get("capability_preview", workspace_id,
                                   result["preview_ref"])
    assert record["resource_version"] == result["resource_version"]
    assert record["normalized_input"]["amount"] == 50
    assert record["read_only"] is True


def test_validate_field_paths_and_fix_options_for_string_amount_unknown_field_and_duplicate_object(platform, workspace_id):
    cap_id = make_typed(platform, workspace_id)["id"]
    invalid = platform.capabilities.validate(
        workspace_id, "admin", cap_id,
        {"amount": "100", "reason": "巡检", "ghost": 1})
    assert invalid["ready"] is False
    issues = {issue["code"]: issue for issue in invalid["issues"]}
    assert issues["invalid_type"]["path"] == "input.amount"
    assert issues["invalid_type"]["field"] == "amount"
    assert issues["invalid_type"]["fixes"][0]["action"] == "set"
    assert issues["invalid_type"]["fixes"][0]["value"] == 100
    assert issues["unknown_field"]["path"] == "input.ghost"
    assert issues["unknown_field"]["fixes"][0]["action"] == "remove"

    missing = platform.capabilities.validate(
        workspace_id, "admin", cap_id, {"reason": "巡检"})
    assert any(issue["code"] == "required" and issue["path"] == "input.amount"
               for issue in missing["issues"])
    assert "amount" in missing["missing_fields"]

    # A documented semantic create capability is validated against the live
    # ontology even before its dedicated adapter exists: duplicate object
    # names must be reported at input.name.
    duplicate = platform.capabilities.validate(
        workspace_id, "admin", "object_type.create", {"name": "Vehicle"})
    issue = next(i for i in duplicate["issues"] if i["code"] == "duplicate_object")
    assert issue["path"] == "input.name"
    assert duplicate["ready"] is False


def test_validate_range_enum_mutex_and_stale_expected_version(platform, workspace_id):
    cap_id = make_typed(platform, workspace_id)["id"]
    invalid = platform.capabilities.validate(
        workspace_id, "admin", cap_id,
        {"amount": 5000, "reason": "非法", "notify_phone": "1",
         "notify_email": "2"})
    codes = {issue["code"] for issue in invalid["issues"]}
    assert {"range", "enum", "mutually_exclusive"} <= codes
    assert any(issue["code"] == "range" and issue["path"] == "input.amount"
               for issue in invalid["issues"])
    assert any(issue["code"] == "enum" and issue["path"] == "input.reason"
               for issue in invalid["issues"])
    assert any(issue["code"] == "mutually_exclusive"
               and set(issue["fields"]) == {"notify_phone", "notify_email"}
               for issue in invalid["issues"])

    version = platform.capabilities.validate(
        workspace_id, "admin", cap_id,
        {"amount": 10, "reason": "巡检"})["resource_version"]
    # Simulate a capability definition change after preview: the old version
    # is rejected both by validate (issue) and by the submit boundary.
    row = platform.ctx.repo.get("capability", workspace_id, cap_id)
    changed = deepcopy(row)
    changed["description"] = "changed after preview"
    platform.ctx.repo.put("capability", workspace_id, cap_id, changed)
    stale = platform.capabilities.validate(
        workspace_id, "admin", cap_id, {"amount": 10, "reason": "巡检"},
        resource_version=version)
    assert stale["ready"] is False
    assert any(issue["code"] == "version_conflict" for issue in stale["issues"])
    with pytest.raises(ConcurrencyConflictError):
        platform.capabilities.invoke(
            workspace_id, "admin", "Vehicle.tune_typed", target="Vehicle/V001",
            args={"amount": 10, "reason": "巡检"}, idempotency_key="stale-version",
            expected_version=version)


def test_capability_validate_http_route(platform, workspace_id, http_server):
    from tests.conftest import http_post
    cap_id = make_typed(platform, workspace_id)["id"]
    base, wid = http_server
    status, body = http_post(
        base, f"/api/workspaces/{wid}/capabilities/{cap_id}/validate?user=admin",
        {"input": {"amount": 20, "reason": "巡检"}, "target": "Vehicle/V001"})
    assert status == 200
    assert body["ready"] is True
    assert body["normalized_input"]["note"] == "默认备注"
    assert body["changes"][0]["after"] == 120
