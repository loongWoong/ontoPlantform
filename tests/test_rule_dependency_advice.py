"""R03: rule dependencies, derivation order, conflict hints and safe advice."""

from __future__ import annotations

from urllib.parse import quote

import pytest

from onto_platform.errors import ValidationError
from tests.conftest import http_get, seed_workspace


SOURCE = """
def execute(ctx):
    return {"ok": True}
"""


def _make_rules(platform, wid):
    low = platform.rules.create(
        wid, "admin", "A 低余额", "Vehicle",
        condition={"field": "balance", "op": "lt", "value": 30},
        message="余额不足 30")
    blocked = platform.rules.create(
        wid, "admin", "B 低余额复核", "Vehicle",
        condition={"field": "balance", "op": "lt", "value": 50},
        message="余额不足 50", depends_on=[low["id"]],
        conflicts_with=[low["id"]])
    # A must come after B only if dependencies form a cycle.
    with pytest.raises(ValidationError, match="cycle"):
        platform.rules.update(wid, "admin", low["id"],
                              depends_on=[blocked["id"]])
    critical = platform.rules.create(
        wid, "admin", "C 极低余额", "Vehicle",
        condition={"field": "balance", "op": "lt", "value": 25},
        message="极低余额", depends_on=[low["id"]], priority=5)
    for rule in (low, blocked, critical):
        platform.rules.publish(wid, "admin", rule["id"])
    return low, blocked, critical


def _precondition_cap(platform, wid, key, name, op, value):
    cap = platform.capabilities.create(
        wid, "admin", key=key, name=name, target_type="Vehicle",
        inputs=[],
        implementation={"kind": "python", "source": SOURCE},
        contract={"preconditions": [
            {"property": "balance", "op": op, "value": value}],
            "effects": []})
    platform.capabilities.publish(wid, cap["id"], "admin")
    return cap


def test_rule_graph_orders_dependencies_reports_cycles_and_conflicts(platform):
    wid = seed_workspace(platform)
    low, blocked, critical = _make_rules(platform, wid)
    graph = platform.rules.analyze(wid, "admin")
    assert graph["cycles"] == []
    assert graph["missing"] == []
    assert graph["order"].index(low["id"]) < graph["order"].index(critical["id"])
    assert graph["order"].index(low["id"]) < graph["order"].index(blocked["id"])
    assert any(set(pair["rule_ids"]) == {low["id"], blocked["id"]}
               for pair in graph["conflict_pairs"])


def test_evaluation_returns_order_and_conflict_when_both_rules_fire(platform):
    wid = seed_workspace(platform)
    low, blocked, critical = _make_rules(platform, wid)
    result = platform.rules.evaluate(
        wid, "admin", refs=["Vehicle/V002"])
    assert {v["rule_id"] for v in result["violations"]} == {
        low["id"], blocked["id"], critical["id"]}
    assert result["rule_order"].index(low["id"]) < result["rule_order"].index(critical["id"])
    assert len(result["conflicts"]) == 1
    conflict = result["conflicts"][0]
    assert conflict["object_type"] == "Vehicle"
    assert conflict["object_id"] == "V002"
    assert set(conflict["rule_ids"]) == {low["id"], blocked["id"]}
    assert set(conflict["names"]) == {"A 低余额", "B 低余额复核"}
    # V001 (balance 100) satisfies no rule -> no conflict.
    other = platform.rules.evaluate(
        wid, "admin", refs=["Vehicle/V001"])
    assert other["violations"] == []
    assert other["conflicts"] == []


def test_recommendations_require_type_precondition_and_permission(platform):
    wid = seed_workspace(platform)
    low, blocked_rule, critical = _make_rules(platform, wid)
    _precondition_cap(platform, wid, "low_review", "低余额复核",
                      "lt", 50)
    _precondition_cap(platform, wid, "vip_review", "VIP 复核",
                      "gte", 1000)
    result = platform.rules.recommend(wid, "admin", "Vehicle/V002")
    assert set(result["triggered_by"]) == {
        low["id"], blocked_rule["id"], critical["id"]}
    functions = {item["function"] for item in result["recommended_actions"]}
    assert functions == {"Vehicle.recharge", "Vehicle.low_review"}
    assert any(item["function"] == "Vehicle.low_review"
               and item["precondition_checked"] is True
               and item["target_type"] == "Vehicle"
               for item in result["recommended_actions"])
    blocked = {item["function"]: item for item in result["blocked_actions"]}
    assert blocked["Vehicle.vip_review"]["reason"] == "precondition_not_met"
    assert "balance" in str(blocked["Vehicle.vip_review"]["detail"])
    assert result["permission"] == {
        "can_invoke": True, "required_role": "editor"}
    # No rule fired for V001 -> nothing is recommended just because caps exist.
    none = platform.rules.recommend(wid, "admin", "Vehicle/V001")
    assert none["triggered_by"] == [] and none["recommended_actions"] == []

    platform.workspaces.add_member(wid, "bob", "viewer", "admin")
    viewer = platform.rules.recommend(wid, "bob", "Vehicle/V002")
    assert viewer["triggered_by"]
    assert viewer["permission"]["can_invoke"] is False
    assert viewer["recommended_actions"] == []
    assert viewer["blocked_actions"]
    assert {item["reason"] for item in viewer["blocked_actions"]} == {
        "permission_required"}


def test_state_evidence_and_rule_graph_http_expose_r03_metadata(http_server, platform):
    base, wid = http_server
    low, blocked, critical = _make_rules(platform, wid)
    status, graph = http_get(
        base, f"/api/workspaces/{wid}/rules/graph?user=admin")
    assert status == 200
    assert graph["order"].index(low["id"]) < graph["order"].index(critical["id"])
    assert any(set(pair["rule_ids"]) == {low["id"], blocked["id"]}
               for pair in graph["conflict_pairs"])

    status, body = http_get(
        base, f"/api/workspaces/{wid}/state/evidence?ref="
              f"{quote('Vehicle/V002')}&user=admin")
    assert status == 200
    assert body["rule_order"].index(low["id"]) < body["rule_order"].index(critical["id"])
    assert any(set(pair["rule_ids"]) == {low["id"], blocked["id"]}
               for pair in body["conflicts"])
    assert body["recommendations"]["triggered_by"]
    assert any(item["function"] == "Vehicle.recharge"
               for item in body["recommendations"]["recommended_actions"])
