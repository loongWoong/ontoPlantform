"""M10.4-B CI cadence plan, coverage diffs, report bridges and release preflight."""

from __future__ import annotations

from copy import deepcopy

from onto_platform.application.ci_orchestrator import ci_contract
from conftest import http_get, http_post, seed_workspace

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
MODEL_METRICS = {
    "model_offline_success_rate": {"numerator": 9, "denominator": 10},
    "model_small_success_rate": {"numerator": 19, "denominator": 20},
    "model_medium_success_rate": {"numerator": 19, "denominator": 20},
    "model_strong_success_rate": {"numerator": 39, "denominator": 40},
}


def _manifest(platform):
    return platform.fixtures.freeze(
        "highway_toll", "oracle.highway_toll", "2026-06-08.1")


def _report(platform, manifest_ref, suite, *, metrics=None, coverage=None,
            status="passed", ref=None):
    manifest = platform.fixtures.get(manifest_ref)
    row = {"report_ref": ref or f"ci-{suite}",
           "suite": suite, "manifest_ref": manifest_ref,
           "manifest_digest": manifest["digest"], "revision": manifest["revision"],
           "status": status, "generated_at": platform.ctx.clock(),
           "metrics": deepcopy(metrics if metrics is not None else BASE_METRICS),
           "coverage": deepcopy(coverage if coverage is not None else {
               "required": ["capability.contract", "capability.permission"],
               "covered": ["capability.contract", "capability.permission"]})}
    return row


def _full_release_reports(platform, manifest_ref):
    suites = ["contract", "permissions", "changes", "cross_entry", "browser",
              "model_matrix", "recovery", "rollback"]
    reports = []
    for suite in suites:
        metrics = deepcopy(BASE_METRICS)
        metrics.update(MODEL_METRICS)
        reports.append(_report(platform, manifest_ref, suite, metrics=metrics))
    return reports


def test_commit_plan_evaluate_coverage_diff_and_missing_capability_block(platform):
    assert ci_contract()["schema"] == "onto.ci-orchestrator/1"
    wid = seed_workspace(platform)
    manifest_ref = _manifest(platform)
    plan = platform.ci.plan(wid, "admin", manifest_ref, "commit")
    assert plan["required_suites"] == ["contract", "permissions", "changes"]
    assert "commit-gates" == plan["stages"][0]["workflow_job"]
    reports = [_report(platform, manifest_ref, suite)
               for suite in ("contract", "permissions", "changes")]
    first = platform.ci.evaluate(wid, "admin", manifest_ref, reports, "commit")
    assert first["decision"] == "pass" and first["allow"] is True
    assert first["failures"] == [] and first["unverified"] == []
    assert first["coverage_diff"]["missing"] == []
    assert first["coverage_diff"]["compared_to"] is None
    broken_reports = deepcopy(reports)
    for report in broken_reports:
        report["coverage"] = {"required": ["capability.contract", "capability.permission"],
                              "covered": ["capability.contract"]}
    broken = platform.ci.evaluate(wid, "admin", manifest_ref, broken_reports,
                                   "commit", baseline_ref=first["evaluation_ref"])
    assert broken["decision"] == "block"
    assert broken["coverage_diff"]["missing"] == ["capability.permission"]
    assert "capability.permission" in broken["coverage_diff"]["removed"]
    assert any(row["code"] == "coverage_gap" for row in broken["unverified"])
    fixed = platform.ci.evaluate(wid, "admin", manifest_ref, reports, "commit",
                                  baseline_ref=broken["evaluation_ref"])
    assert fixed["decision"] == "pass"
    assert "capability.permission" in fixed["coverage_diff"]["added"]


def test_scheduled_missing_model_matrix_is_unverified_then_passes_when_complete(platform):
    wid = seed_workspace(platform)
    manifest_ref = _manifest(platform)
    plan = platform.ci.plan(wid, "admin", manifest_ref, "scheduled")
    assert plan["required_suites"] == ["cross_entry", "browser", "model_matrix"]
    assert "scheduled-matrix" == plan["stages"][0]["workflow_job"]
    reports = [_report(platform, manifest_ref, "cross_entry"),
               _report(platform, manifest_ref, "browser")]
    missing = platform.ci.evaluate(wid, "admin", manifest_ref, reports, "scheduled")
    assert missing["decision"] == "block"
    assert any(row["code"] == "missing_report_suite"
               and row["suite"] == "model_matrix" for row in missing["unverified"])
    reports.append(_report(
        platform, manifest_ref, "model_matrix", metrics=MODEL_METRICS,
        coverage={"required": ["capability.contract", "capability.permission",
                               "model.small"],
                  "covered": ["capability.contract", "capability.permission",
                              "model.small"]}))
    passed = platform.ci.evaluate(wid, "admin", manifest_ref, reports, "scheduled",
                                   baseline_ref=missing["evaluation_ref"])
    assert passed["decision"] == "pass"
    assert passed["coverage_diff"]["added"] == ["model.small"]
    assert passed["coverage_diff"]["compared_to"] == missing["evaluation_ref"]


def test_release_preflight_requires_passed_rollback_drill_and_all_suites(platform):
    wid = seed_workspace(platform)
    manifest_ref = _manifest(platform)
    plan = platform.ci.plan(wid, "admin", manifest_ref, "release")
    assert "rollback" in plan["required_suites"] and "recovery" in plan["required_suites"]
    assert plan["stages"][0]["workflow_job"] == "release-preflight"
    reports = _full_release_reports(platform, manifest_ref)
    passed = platform.ci.evaluate(wid, "admin", manifest_ref, reports, "release")
    assert passed["decision"] == "pass", passed
    assert passed["rollback_drill"]["present"] is True
    assert passed["rollback_drill"]["passed"] is True
    without_rollback = [r for r in reports if r["suite"] != "rollback"]
    blocked = platform.ci.evaluate(wid, "admin", manifest_ref,
                                    without_rollback, "release")
    assert blocked["decision"] == "block"
    assert blocked["rollback_drill"]["present"] is False
    assert any(row["code"] == "missing_report_suite"
               and row["suite"] == "rollback" for row in blocked["unverified"])
    failed_rollback = [dict(r) for r in reports if r["suite"] == "rollback"]
    failed_rollback[0] = deepcopy(failed_rollback[0])
    failed_rollback[0]["metrics"] = {"rollback_drill": "failed"}
    bad = platform.ci.evaluate(wid, "admin", manifest_ref,
                               [r for r in reports if r["suite"] != "rollback"] +
                               failed_rollback, "release")
    assert bad["decision"] == "block"
    assert bad["rollback_drill"]["present"] is True
    assert bad["rollback_drill"]["passed"] is False


def test_report_bridges_from_eval_fault_and_rollback_reports(platform):
    wid = seed_workspace(platform)
    manifest_ref = _manifest(platform)
    run = platform.eval.run(wid, "admin", manifest_ref, "matrix", 5,
                            {"repeats": 1}, entries=["assistant"])
    eval_report = platform.ci.report_from_eval_run(wid, "admin", run["run_ref"])
    assert eval_report["suite"] == "model_matrix"
    assert eval_report["manifest_ref"] == manifest_ref
    for profile in ("offline", "small", "medium", "strong"):
        assert f"model_{profile}_success_rate" in eval_report["metrics"]
    stored = platform.ci.get_report(wid, "admin", eval_report["report_ref"])
    assert stored["report"]["suite"] == "model_matrix"
    platform.fault.prepare_case(wid, "admin", "ci-fault-case")
    normal = platform.fault.replay(wid, "admin", "ci-fault-case",
                                   "duplicate_submit", 3)
    timed = platform.fault.replay(wid, "admin", "ci-fault-case", "write", 4)
    fault_report = platform.ci.report_from_fault_replays(
        wid, "admin", manifest_ref, [normal["replay_ref"], timed["replay_ref"]])
    assert fault_report["suite"] == "recovery"
    assert fault_report["metrics"]["recovery_success_rate"] == {
        "numerator": 2, "denominator": 2}
    assert fault_report["metrics"]["fault_timeouts"] == 1
    assert fault_report["metrics"]["ai_false_success_count"] == 0
    rollback = platform.ci.report_from_rollback_drill(
        wid, "admin", manifest_ref, True, "rehearse://v0.3/local")
    assert rollback["suite"] == "rollback"
    assert rollback["metrics"]["rollback_drill"] == "passed"
    assert rollback["source_refs"] == ["rehearse://v0.3/local"]


def test_ci_http_describe_plan_evaluate_and_report(platform, http_server):
    wid = seed_workspace(platform)
    manifest_ref = _manifest(platform)
    base, _ = http_server
    prefix = f"/api/workspaces/{wid}"
    status, described = http_get(base, prefix + "/ci/describe?user=admin")
    assert status == 200 and described["schema"] == "onto.ci-orchestrator/1"
    status, plan = http_post(base, prefix + "/ci/plan?user=admin", {
        "manifest_ref": manifest_ref, "mode": "commit"})
    assert status == 200 and plan["required_suites"] == ["contract", "permissions", "changes"]
    reports = [_report(platform, manifest_ref, suite)
               for suite in ("contract", "permissions", "changes")]
    status, result = http_post(base, prefix + "/ci/evaluate?user=admin", {
        "manifest_ref": manifest_ref, "mode": "commit", "reports": reports})
    assert status == 200, result
    assert result["decision"] == "pass"
    status, got = http_get(base, prefix + f"/ci/evaluations/{result['evaluation_ref']}?user=admin")
    assert status == 200 and got["decision"] == "pass"
    status, rollback = http_post(base, prefix + "/ci/reports/from-rollback-drill?user=admin", {
        "manifest_ref": manifest_ref, "passed": True, "evidence_ref": "rehearse://http"})
    assert status == 200 and rollback["report_ref"]
    status, report = http_get(base, prefix + f"/ci/reports/{rollback['report_ref']}?user=admin")
    assert status == 200 and report["report"]["suite"] == "rollback"


def test_release_bundle_rejects_simulation_and_missing_suite(platform):
    import pytest
    from scripts.check_release_reports import check
    from onto_platform.application.industry_fixtures import FIXTURES

    bundle = {"commit": "review", "reports": {}}
    for key, fixture in FIXTURES.items():
        manifest = platform.fixtures.freeze(key, fixture["oracle_ref"], fixture["revision"])
        rows = _full_release_reports(platform, manifest)
        for row in rows:
            row.update(source="live", source_refs=["receipt"])
        bundle["reports"][key] = rows
    assert all(r["allow"] for r in check(platform, bundle, "review").values())
    rows = next(iter(bundle["reports"].values()))
    matrix = next(r for r in rows if r["suite"] == "model_matrix")
    matrix["source"] = "simulation"
    with pytest.raises(ValueError, match="live model"):
        check(platform, bundle, "review")
    matrix["source"] = "live"
    rows.pop()
    with pytest.raises(ValueError, match="one report"):
        check(platform, bundle, "review")
