"""A01/A02: action input contract, server-side validation and risk metadata."""

from __future__ import annotations

import pytest

from conftest import http_post
from onto_platform.errors import ValidationError


INPUTS = [
    {"name": "amount", "type": "number", "required": True,
     "minimum": 1, "maximum": 1000},
    {"name": "day", "type": "date", "required": True,
     "minimum": "2026-01-01", "maximum": "2026-12-31"},
    {"name": "reason", "type": "string", "required": True,
     "enum": ["维护", "测试"]},
    {"name": "approver", "type": "object_ref", "required": True,
     "object_type": "Vehicle"},
    {"name": "memo", "type": "string", "required": False},
]

SOURCE = """
def execute(ctx):
    vehicle = ctx.object()
    balance = vehicle.get("balance") or 0
    ctx.set(vehicle.ref, "balance", balance + ctx.args["amount"])
    return {
        "success": True,
        "reason": ctx.args["reason"],
        "day": ctx.args["day"],
        "approver": ctx.args["approver"],
        "memo": ctx.args.get("memo"),
    }
"""


def make_action(platform, wid, **overrides):
    options = dict(
        key="typed_action", name="受约束的动作", target_type="Vehicle",
        description="A01 参数表单基础能力",
        inputs=INPUTS,
        implementation={"kind": "python", "source": SOURCE},
        contract={"preconditions": [
            {"property": "balance", "op": "gte", "value": 0}],
            "effects": ["balance"]},
        risk="high",
    )
    options.update(overrides)
    return platform.capabilities.create(wid, "admin", **options)


def normalized_inputs(items=None):
    return [
        {
            "name": item["name"], "type": item.get("type", "string"),
            "description": item.get("description", ""),
            "required": item.get("required", True), "enum": item.get("enum"),
            "minimum": item.get("minimum"), "maximum": item.get("maximum"),
            "object_type": item.get("object_type"),
        }
        for item in (items or INPUTS)
    ]


def valid_args():
    return {
        "amount": 30, "day": "2026-12-24", "reason": "维护",
        "approver": "Vehicle/V001",
    }


def test_input_contract_and_risk_round_trip(platform, workspace_id):
    created = make_action(platform, workspace_id)
    assert created["risk"] == "high"
    assert created["inputs"] == normalized_inputs()
    stored = platform.capabilities.list(workspace_id, "admin")[-1]
    assert stored["inputs"] == normalized_inputs() and stored["risk"] == "high"

    clone = platform.capabilities.clone(
        workspace_id, "admin", created["id"], key="typed_clone")
    assert clone["inputs"] == normalized_inputs() and clone["risk"] == "high"

    changed = platform.capabilities.update(
        workspace_id, "admin", clone["id"], risk="normal",
        inputs=[dict(INPUTS[-1], required=True)])
    assert changed["risk"] == "normal"
    assert changed["inputs"][0]["required"] is True
    with pytest.raises(ValidationError, match="risk"):
        platform.capabilities.update(
            workspace_id, "admin", clone["id"], risk="extreme")


@pytest.mark.parametrize(("inputs", "fragment"), [
    ([{"name": "x", "type": "float"}], "type"),
    ([{"name": "x", "type": "number"}, {"name": "x", "type": "integer"}],
     "duplicate input name"),
    ([{"name": "x", "type": "number", "enum": []}], "non-empty list"),
    ([{"name": "x", "type": "number", "enum": ["bad"]}], "must match type"),
    ([{"name": "x", "type": "integer", "minimum": 5, "maximum": 1}],
     "minimum must not exceed maximum"),
    ([{"name": "x", "type": "date", "minimum": "2026-02-31"}], "YYYY-MM-DD"),
    ([{"name": "x", "type": "object_ref", "object_type": "Spaceship"}],
     "not an object type"),
    ([{"name": "x", "type": "string", "object_type": "Vehicle"}],
     "only valid for object_ref"),
    ([{"name": "x", "type": "number", "required": "yes"}], "required"),
])
def test_invalid_input_contract_is_rejected(platform, workspace_id, inputs, fragment):
    with pytest.raises(ValidationError, match=fragment):
        make_action(platform, workspace_id, inputs=inputs)


def test_server_validates_arguments_and_target_before_writing(platform, workspace_id):
    created = make_action(platform, workspace_id)
    platform.capabilities.publish(workspace_id, created["id"], "admin")
    gateway = platform.ctx.gateway_for(workspace_id)

    def balance():
        return gateway.get_object("Vehicle/V001")["properties"]["balance"]

    assert balance() == 100
    bad_cases = [
        ({}, "amount is required"),
        ({"amount": "30"}, "amount must be number"),
        ({"amount": 0}, "amount must be >= 1"),
        ({"amount": 1001}, "amount must be <= 1000"),
        ({"day": "2026-02-31"}, "day must be date"),
        ({"day": "2025-12-31"}, "day must be on or after 2026-01-01"),
        ({"reason": "其他"}, "reason must be one of"),
        ({"approver": "TollStation/ST001"}, "approver must reference Vehicle"),
        ({"approver": "Vehicle/V999"}, "references missing object"),
    ]
    for patch, fragment in bad_cases:
        args = {} if not patch else {**valid_args(), **patch}
        result = platform.capabilities.invoke(
            workspace_id, "admin", "Vehicle.typed_action",
            target="Vehicle/V001", args=args)
        assert result["ok"] is False and result["status"] == "failed"
        assert result["retryable"] is False and result["contract_failed"] is False
        assert "InvalidArgument" in result["error"] and fragment in result["error"]
        assert result["changes"] == []
        assert balance() == 100

    missing = platform.capabilities.invoke(
        workspace_id, "admin", "Vehicle.typed_action",
        target="Vehicle/V999", args=valid_args())
    assert missing["ok"] is False and "ObjectNotFound" in missing["error"]
    wrong_type = platform.capabilities.invoke(
        workspace_id, "admin", "Vehicle.typed_action",
        target="TollStation/ST001", args=valid_args())
    assert wrong_type["ok"] is False
    assert "target must be Vehicle/<id>" in wrong_type["error"]
    assert balance() == 100
    audits = [entry for entry in platform.ctx.audit.list(workspace_id, limit=500)
              if entry["action"] == "capability.invoke"]
    assert any("InvalidArgument" in str(entry.get("detail", {}).get("error"))
               for entry in audits)

    ok = platform.capabilities.invoke(
        workspace_id, "admin", "Vehicle.typed_action",
        target="Vehicle/V001", args=valid_args())
    assert ok["ok"] is True and ok["status"] == "succeeded"
    assert ok["output"] == {
        "success": True, "reason": "维护", "day": "2026-12-24",
        "approver": "Vehicle/V001", "memo": "",
    }
    assert balance() == 130


def test_http_carries_input_contract_and_rejects_invalid_invoke(http_server, platform):
    base, wid = http_server
    body = {
        "key": "typed_http", "name": "HTTP 参数动作", "target_type": "Vehicle",
        "inputs": INPUTS,
        "implementation": {"kind": "python", "source": SOURCE},
        "risk": "high",
    }
    status, created = http_post(
        base, f"/api/workspaces/{wid}/capabilities", body)
    assert status == 200, created
    assert created["risk"] == "high" and created["inputs"] == normalized_inputs()
    platform.capabilities.publish(wid, created["id"], "admin")

    status, result = http_post(base, f"/api/workspaces/{wid}/invoke", {
        "function": "Vehicle.typed_http", "target": "Vehicle/V001",
        "args": {"amount": 0, "day": "bad", "reason": "其他", "memo": "x"},
    })
    assert status == 200 and result["ok"] is False
    assert "InvalidArgument" in result["error"]
    assert "amount must be >= 1" in result["error"]

    status, result = http_post(base, f"/api/workspaces/{wid}/invoke", {
        "function": "Vehicle.typed_http", "target": "Vehicle/V001",
        "args": valid_args(),
    })
    assert status == 200 and result["ok"] is True, result
