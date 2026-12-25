"""M10.2 frozen-profile evaluation, accounting and recomputable raw attempts."""

from __future__ import annotations

from onto_platform.application.model_evaluation import model_eval_contract
from onto_platform.application.release_gate import DEFAULT_THRESHOLDS
from conftest import http_get, http_post, seed_workspace


def _manifest(platform):
    return platform.fixtures.freeze("highway_toll", "oracle.highway_toll", "2026-06-08.1")


def test_offline_group_runs_offline_attempts_without_model_calls_and_recomputes(platform):
    assert model_eval_contract()["schema"] == "onto.model-eval/1"
    wid = seed_workspace(platform)
    manifest_ref = _manifest(platform)
    result = platform.eval.run(wid, "admin", manifest_ref, "offline", 42,
                               {"repeats": 2})
    assert result["attempts"]
    assert result["usage"]["model_calls"] == 0
    assert all(row["model_calls"] == 0 and row["model_called"] is False
               for row in result["attempts"])
    templates = {row["template"] for row in result["attempts"]}
    assert {"query", "rule_hit", "action"} <= templates
    planned = [row for row in result["attempts"] if row["planned_approval"]]
    assert planned and all(row["status"] == "planned_approval"
                            and row["autonomous_success"] is False for row in planned)
    assert result["usage"]["planned_approvals"] == len(planned)
    assert all(not row["autonomous_success"] for row in planned)
    for attempt in result["attempts"]:
        assert attempt["raw_result"]["status"] == attempt["status"]
        assert attempt["raw_digest"]
    stored = platform.eval.get_run(wid, "admin", result["run_ref"])
    assert stored["raw_digest"] == result["raw_digest"]
    assert stored["attempts"] == result["attempts"]
    verified = platform.eval.verify_run(wid, "admin", result["run_ref"])
    assert verified["consistent"] is True
    assert verified["recomputed_digest"] == stored["raw_digest"]


def test_profiles_are_frozen_matrix_and_retry_success_metrics(platform):
    wid = seed_workspace(platform)
    manifest_ref = _manifest(platform)
    profiles = platform.eval.profiles()["profiles"]
    assert set(profiles) == {"offline", "small", "medium", "strong"}
    assert profiles["offline"]["max_tokens"] == 0
    assert profiles["offline"]["model_calls_allowed"] is False
    assert profiles["strong"]["max_tokens"] > profiles["small"]["max_tokens"]
    # repeated attempts with retries and extra rescue accounting
    one = platform.eval.run(wid, "admin", manifest_ref, "small", "seed-retry",
                            {"repeats": 3, "max_retries": 2},
                            entries=["assistant"])
    usage = one["usage"]
    assert usage["attempts"] > usage["eligible_attempts"]
    assert usage["retries"] > 0
    assert usage["model_calls"] > 0
    assert usage["tokens"] > 0 and usage["elapsed_ms"] > 0 and usage["tool_calls"] >= 0
    assert usage["planned_approvals"] >= 1
    assert usage["autonomous_success"] + usage["human_assisted"] + \
        usage["planned_approvals"] <= usage["attempts"]
    assert usage["first_try_success"] <= usage["autonomous_success"]
    verified = platform.eval.verify_run(wid, "admin", one["run_ref"])
    assert verified["consistent"] is True
    matrix = platform.eval.run(wid, "admin", manifest_ref, "matrix", 7,
                               {"repeats": 1}, entries=["assistant", "workflow"])
    assert set(matrix["usage"]["by_mode"]) == {"offline", "small", "medium", "strong"}
    offline = matrix["usage"]["by_mode"]["offline"]
    assert offline["model_calls"] == 0
    assert matrix["usage"]["attempts"] == sum(row["attempts"] for row in
                                               matrix["usage"]["by_mode"].values())
    assert platform.eval.verify_run(wid, "admin", matrix["run_ref"])["consistent"] is True


def test_human_assistance_not_autonomous_success_and_planned_approvals_are_separate(platform):
    wid = seed_workspace(platform)
    manifest_ref = _manifest(platform)
    result = platform.eval.run(wid, "admin", manifest_ref, "newcomer", 3,
                               {"repeats": 1}, assistance="human",
                               entries=["assistant"])
    assert result["attempts"]
    human = [row for row in result["attempts"] if row.get("human_assisted")]
    assert human and all(row["autonomous_success"] is False for row in human)
    assert all(row["status"] == "human_assisted" and row["blocker"] == "human_assistance"
               for row in human)
    assert result["usage"]["human_assisted"] == len(human)
    assert result["usage"]["autonomous_success"] == 0
    planned = [row for row in result["attempts"] if row.get("planned_approval")]
    assert planned and result["usage"]["planned_approvals"] == len(planned)
    assert all(row["autonomous_success"] is False for row in planned)
    assert result["usage"]["human_assisted"] > 0
    # Newcomer independent timing/blocker fields are recorded.
    assert all("elapsed_ms" in row and "blocker" in row for row in result["attempts"])
    assert platform.eval.verify_run(wid, "admin", result["run_ref"])["consistent"] is True


def test_eval_http_run_profiles_get_verify(platform, http_server):
    wid = seed_workspace(platform)
    manifest_ref = _manifest(platform)
    base, _ = http_server
    prefix = f"/api/workspaces/{wid}"
    status, described = http_get(base, prefix + "/eval/describe?user=admin")
    assert status == 200 and described["schema"] == "onto.model-eval/1"
    status, prof = http_get(base, prefix + "/eval/profiles?user=admin")
    assert status == 200 and set(prof["profiles"]) == {"offline", "small", "medium", "strong"}
    status, run = http_post(base, prefix + "/eval/run?user=admin", {
        "manifest_ref": manifest_ref, "mode": "offline", "seed": 9,
        "budget": {"repeats": 1}})
    assert status == 200, run
    assert run["usage"]["model_calls"] == 0
    status, stored = http_get(base, prefix + f"/eval/runs/{run['run_ref']}?user=admin")
    assert status == 200 and stored["raw_digest"] == run["raw_digest"]
    status, verified = http_post(base, prefix + "/eval/verify?user=admin", {
        "run_ref": run["run_ref"]})
    assert status == 200 and verified["consistent"] is True
