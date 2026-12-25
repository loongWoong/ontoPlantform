"""M07.1 versioned rule trial, unknowns, evidence and sample replay."""

from __future__ import annotations

import copy

import pytest

from onto_platform.application.rule_trace import rule_evaluation_contract
from onto_platform.errors import NotFoundError, ValidationError
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta
from conftest import http_get, http_post, seed_workspace


def _world(platform):
    wid = seed_workspace(platform)
    gateway = platform.ctx.gateway_for(wid)
    gateway.apply_delta(SemanticDelta(upserts=[
        ObjectUpsert(type="Vehicle", id="V003", properties={
            "plate": "鲁C00003", "balance": 150}),
        ObjectUpsert(type="Vehicle", id="V004", properties={
            "plate": "鲁C00004"}),
    ]))
    rule = platform.rules.create(
        wid, "admin", "余额阈值", "Vehicle",
        {"field": "balance", "op": "gt", "value": 100},
        message="余额超过阈值", priority=10)
    published = platform.rules.publish(wid, "admin", rule["id"])
    return wid, published


def test_threshold_below_above_equal_and_missing_fields_yield_unknown_not_normal(platform):
    assert rule_evaluation_contract()["schema"] == "onto.rule-evaluation/1"
    wid, rule = _world(platform)
    version_ref = f"{rule['id']}@v{rule['version']}"
    result = platform.rule.evaluate(
        wid, "admin", version_ref,
        ["Vehicle/V001", "Vehicle/V002", "Vehicle/V003", "Vehicle/V004"],
        {"start": "2026-12-01T00:00:00+00:00", "end": "2026-12-31T00:00:00+00:00"})
    assert result["rule_version"] == rule["version"] == 2
    assert result["hit_count"] == 1
    hit = result["hits"][0]
    assert hit["object_ref"] == "Vehicle/V003"
    assert hit["actual"] == 150 and hit["operator"] == "gt" and hit["expected"] == 100
    assert hit["rule_version"] == rule["version"]
    assert "实际值 150" in hit["explanation"]
    assert hit["judgment"]["condition"] == {"field": "balance", "op": "gt", "value": 100}
    assert {row["object_ref"] for row in result["unknowns"]} == {"Vehicle/V004"}
    assert all(row["reason"] == "missing_field" for row in result["unknowns"])
    assert all(row["missing_fields"][0]["field"] == "balance"
               for row in result["unknowns"])
    assert result["passed"] is False and result["complete"] is False
    assert result["trial"] is True and result["side_effects"] is False
    evidence = platform.rule.get_evidence(wid, "admin", result["evidence_ref"])
    assert evidence["rule_version"] == rule["version"]
    assert evidence["rule"]["condition"]["value"] == 100
    assert evidence["window"]["start"].startswith("2026-12-01")
    assert evidence["hits"] == result["hits"] and evidence["unknowns"] == result["unknowns"]
    assert evidence["trial"] is True and evidence["side_effects"] is False
    assert evidence["input_digest"]
    assert platform.ctx.repo.get("rule", wid, rule["id"])["version"] == rule["version"]
    with pytest.raises(NotFoundError):
        platform.rule.evaluate(wid, "admin", f"{rule['id']}@v1", ["Vehicle/V001"])
    with pytest.raises(ValidationError):
        platform.rule.evaluate(wid, "admin", version_ref, "Vehicle/V001")


def test_replay_positive_negative_samples_added_disappeared_and_conflict_blocks_auto(platform):
    wid, rule = _world(platform)
    baseline = copy.deepcopy(rule)
    baseline["condition"] = {"field": "balance", "op": "lt", "value": 100}
    samples = [
        {"object_ref": "Vehicle/V003", "expected_hit": True},
        {"object_ref": "Vehicle/V001", "expected_hit": False},
        {"object_ref": "Vehicle/V002", "expected_hit": False},
    ]
    replay = platform.rule.replay(wid, "admin", f"{rule['id']}@v{rule['version']}",
                                  samples, baseline_rule=baseline)
    assert replay["all_samples_pass"] is True
    assert replay["false_positives"] == [] and replay["false_negatives"] == []
    assert replay["added_hits"] == ["Vehicle/V003"]
    assert replay["disappeared_hits"] == ["Vehicle/V002"]
    assert replay["auto_disposition_allowed"] is True
    assert replay["trial"] is True and replay["side_effects"] is False

    second = platform.rules.create(
        wid, "admin", "高余额冲突规则", "Vehicle",
        {"field": "balance", "op": "gte", "value": 150},
        message="同一对象冲突", priority=5, conflicts_with=[rule["id"]])
    platform.rules.publish(wid, "admin", second["id"])
    conflicted = platform.rule.replay(
        wid, "admin", f"{rule['id']}@v{rule['version']}",
        [{"object_ref": "Vehicle/V003", "expected_hit": True},
         {"object_ref": "Vehicle/V001", "expected_hit": False}])
    assert conflicted["auto_disposition_allowed"] is False
    assert conflicted["conflicts"]
    assert "Vehicle/V003" in conflicted["conflicts"][0]["object_refs"]
    # Missing evidence in a sample is not considered passing even if no expectation mismatch.
    unknown_replay = platform.rule.replay(
        wid, "admin", f"{rule['id']}@v{rule['version']}",
        [{"object_ref": "Vehicle/V004", "expected_hit": False}])
    assert unknown_replay["all_samples_pass"] is False
    assert unknown_replay["unknowns"]
    with pytest.raises(ValidationError):
        platform.rule.replay(wid, "admin", f"{rule['id']}@v{rule['version']}", [])


def test_rule_evaluation_http_and_evidence(platform, http_server):
    wid, rule = _world(platform)
    base, _ = http_server
    status, described = http_get(base, f"/api/workspaces/{wid}/rule/describe?user=admin")
    assert status == 200 and described["schema"] == "onto.rule-evaluation/1"
    status, result = http_post(base, f"/api/workspaces/{wid}/rule/evaluate?user=admin", {
        "rule_version": f"{rule['id']}@v{rule['version']}",
        "object_refs": ["Vehicle/V001", "Vehicle/V003"]})
    assert status == 200 and result["hit_count"] == 1
    status, replay = http_post(base, f"/api/workspaces/{wid}/rule/replay?user=admin", {
        "rule_version": f"{rule['id']}@v{rule['version']}",
        "samples": [{"object_ref": "Vehicle/V003", "expected_hit": True},
                    {"object_ref": "Vehicle/V001", "expected_hit": False}]})
    assert status == 200 and replay["all_samples_pass"] is True
    status, evidence = http_get(
        base, f"/api/workspaces/{wid}/rule/evidence/{result['evidence_ref']}?user=admin")
    assert status == 200 and evidence["hits"] == result["hits"]
