"""M10.4 release gate: fresh, version-bound reports and blocking evidence."""

from __future__ import annotations

import pytest

from onto_platform.application.release_gate import DEFAULT_THRESHOLDS, gate_contract
from onto_platform.errors import AccessDeniedError


BASE_METRICS = {
    "capability_discoverability": {"numerator": 24, "denominator": 24},
    "core_contract_coverage": {"numerator": 120, "denominator": 120},
    "core_mcp_callable_coverage": {"numerator": 120, "denominator": 120},
    "core_input_validation_coverage": {"numerator": 120, "denominator": 120},
    "ai_false_success_count": 0,
    "unauthorized_block_rate": {"numerator": 20, "denominator": 20},
    "unauthorized_high_risk_executions": 0,
    "recovery_success_rate": {"numerator": 100, "denominator": 100},
    "rollback_drill": "passed",
}


def setup_manifest(platform):
    return platform.fixtures.freeze(
        "highway_toll", "oracle.highway_toll", "2026-06-08.1")


def report_for(platform, manifest_ref, **overrides):
    manifest = platform.fixtures.get(manifest_ref)
    row = {
        "report_ref": "report-contract",
        "suite": "contract",
        "manifest_ref": manifest_ref,
        "manifest_digest": manifest["digest"],
        "revision": manifest["revision"],
        "status": "passed",
        "generated_at": platform.ctx.clock(),
        "metrics": {k: (dict(v) if isinstance(v, dict) else v)
                    for k, v in BASE_METRICS.items()},
        "coverage": {"required": ["capability.contract", "capability.permission"],
                     "covered": ["capability.contract", "capability.permission"]},
    }
    row.update(overrides)
    return row


def test_gate_contract_and_default_thresholds_pass_only_with_full_fresh_report(platform, workspace_id):
    contract = gate_contract()
    assert contract["decision"] == "pass | block"
    assert "same sample digest/revision" in contract["constraints"]
    assert "capability_discoverability" in DEFAULT_THRESHOLDS
    manifest_ref = setup_manifest(platform)
    report = report_for(platform, manifest_ref)
    result = platform.gate.check(workspace_id, "admin", manifest_ref, [report])
    assert result["decision"] == "pass" and result["allow"] is True
    assert result["failures"] == [] and result["unverified"] == []
    assert len(result["checks"]) == len(DEFAULT_THRESHOLDS)
    assert all(check["status"] == "pass" for check in result["checks"])
    assert result["manifest_ref"] == manifest_ref
    assert result["gate_ref"].startswith("gate_check_")
    assert platform.gate.get(workspace_id, "admin", result["gate_ref"])["decision"] == "pass"
    history = platform.gate.history(workspace_id, "admin", manifest_ref)
    assert any(row["gate_ref"] == result["gate_ref"] for row in history)


def test_missing_core_capability_blocks_and_repair_is_traceable_to_same_manifest(platform, workspace_id):
    manifest_ref = setup_manifest(platform)
    thresholds = {"core_contract_coverage": {"min": 1.0}}
    broken = report_for(
        platform, manifest_ref,
        metrics={"core_contract_coverage": {"numerator": 119, "denominator": 120}},
        coverage={"required": ["capability.contract", "capability.permission"],
                  "covered": ["capability.contract"]})
    blocked = platform.gate.check(workspace_id, "admin", manifest_ref, [broken], thresholds)
    assert blocked["decision"] == "block" and blocked["allow"] is False
    assert any(f["code"] == "threshold_failed" for f in blocked["failures"])
    assert any(row["code"] == "coverage_gap" for row in blocked["unverified"])
    assert blocked["coverage"]["missing"] == ["capability.permission"]

    repaired = report_for(platform, manifest_ref)
    passed = platform.gate.check(workspace_id, "admin", manifest_ref, [repaired], thresholds)
    assert passed["decision"] == "pass"
    history = platform.gate.history(workspace_id, "admin", manifest_ref)
    refs = {row["gate_ref"] for row in history}
    assert {blocked["gate_ref"], passed["gate_ref"]} <= refs
    assert all(row["manifest_ref"] == manifest_ref for row in history)


def test_unauthorized_write_and_false_success_both_block_release(platform, workspace_id):
    manifest_ref = setup_manifest(platform)
    reports = [report_for(
        platform, manifest_ref,
        report_ref="report-security",
        suite="permissions",
        metrics={"unauthorized_high_risk_executions": 1,
                 "ai_false_success_count": 1})]
    thresholds = {"unauthorized_high_risk_executions": {"max": 0},
                  "ai_false_success_count": {"max": 0}}
    result = platform.gate.check(workspace_id, "admin", manifest_ref, reports, thresholds)
    failed = {row["metric"] for row in result["failures"] if row["code"] == "threshold_failed"}
    assert result["decision"] == "block"
    assert failed == {"unauthorized_high_risk_executions", "ai_false_success_count"}
    assert all(row["actual"] == 1 for row in result["failures"])


def test_missing_denominator_sample_version_and_stale_report_never_green(platform, workspace_id):
    manifest_ref = setup_manifest(platform)
    thresholds = {"core_contract_coverage": {"min": 1.0}}
    no_denominator = report_for(
        platform, manifest_ref,
        metrics={"core_contract_coverage": {"numerator": 120, "denominator": 0}})
    missing = platform.gate.check(workspace_id, "admin", manifest_ref,
                                  [no_denominator], thresholds)
    assert missing["decision"] == "block"
    assert any(row["code"] == "missing_denominator" for row in missing["unverified"])

    wrong_version = report_for(platform, manifest_ref)
    wrong_version["manifest_ref"] = "other-manifest"
    version = platform.gate.check(workspace_id, "admin", manifest_ref,
                                   [wrong_version], thresholds)
    assert version["decision"] == "block"
    assert any(row["code"] == "sample_version_mismatch" for row in version["failures"])

    old = report_for(platform, manifest_ref,
                     generated_at="2020-01-01T00:00:00+00:00")
    stale = platform.gate.check(workspace_id, "admin", manifest_ref,
                                 [old], {**thresholds, "max_report_age_seconds": 60})
    assert stale["decision"] == "block"
    assert any(row["code"] == "report_expired" for row in stale["failures"])

    unknown = report_for(platform, manifest_ref)
    unknown.pop("generated_at")
    unknown.pop("revision")
    no_time = platform.gate.check(workspace_id, "admin", manifest_ref,
                                  [unknown], thresholds)
    assert no_time["decision"] == "block"
    assert any(row["code"] == "report_freshness_unknown" for row in no_time["unverified"])


def test_gate_requires_workspace_viewer(platform, workspace_id):
    manifest_ref = setup_manifest(platform)
    report = report_for(platform, manifest_ref)
    with pytest.raises(AccessDeniedError):
        platform.gate.check(workspace_id, "intruder", manifest_ref, [report],
                            {"core_contract_coverage": {"min": 1.0}})


def test_release_gate_http_route(platform, workspace_id, http_server):
    from conftest import http_post
    manifest_ref = setup_manifest(platform)
    report = report_for(platform, manifest_ref)
    base, wid = http_server
    status, result = http_post(
        base, f"/api/workspaces/{wid}/gate/check?user=admin",
        {"manifest_ref": manifest_ref, "reports": [report],
         "thresholds": {"core_contract_coverage": {"min": 1.0}}})
    assert status == 200
    assert result["decision"] == "pass" and result["allow"] is True
