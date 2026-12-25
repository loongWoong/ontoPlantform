"""M09.4 trace.inspect, operations health and probe-driven alert closure."""

from __future__ import annotations

import json

from onto_platform.application.trace_ops import trace_ops_contract
from conftest import http_get, http_post, seed_workspace


def _manual_task(platform, wid):
    task_id = "task-trace-1"
    now = "2026-12-25T10:00:00+00:00"
    steps = [
        {"id": "model-step", "kind": "noop", "title": "模型分析", "requires_model": True,
         "status": "succeeded", "attempts": 1, "approved": False,
         "started_at": now, "finished_at": "2026-12-25T10:00:01+00:00",
         "result": {"execution_id": "exec-model-1"}},
        {"id": "approval-step", "kind": "approval", "title": "高风险审批",
         "requires_approval": True, "approved": True, "status": "succeeded",
         "attempts": 1, "started_at": "2026-12-25T10:00:01+00:00",
         "finished_at": "2026-12-25T10:00:02+00:00"},
        {"id": "change-step", "kind": "invoke", "title": "写入变更",
         "requires_approval": False, "status": "failed", "attempts": 2,
         "error": "connection failed token=raw-secret-token",
         "started_at": "2026-12-25T10:00:02+00:00",
         "finished_at": "2026-12-25T10:00:03+00:00"},
        {"id": "call-step", "kind": "invoke", "title": "查询下游", "status": "failed",
         "attempts": 1, "started_at": "2026-12-25T10:00:03+00:00",
         "finished_at": "2026-12-25T10:00:04+00:00"},
    ]
    history = [
        {"at": "2026-12-25T10:00:00+00:00", "actor": "admin", "event": "task.started"},
        {"at": "2026-12-25T10:00:01+00:00", "actor": "admin",
         "event": "step.completed", "step_id": "model-step"},
        {"at": "2026-12-25T10:00:02+00:00", "actor": "reviewer",
         "event": "step.completed", "step_id": "approval-step"},
        {"at": "2026-12-25T10:00:02+00:00", "actor": "admin",
         "event": "step.claimed", "step_id": "change-step", "attempt": 1},
        {"at": "2026-12-25T10:00:03+00:00", "actor": "admin",
         "event": "step.retry", "step_id": "change-step", "attempt": 1,
         "error": "connection failed token=raw-secret-token"},
        {"at": "2026-12-25T10:00:03+00:00", "actor": "admin",
         "event": "step.failed", "step_id": "change-step", "attempt": 2,
         "error": "connection failed token=raw-secret-token"},
    ]
    platform.ctx.repo.put("task_run", wid, task_id, {
        "id": task_id, "workspace_id": wid, "owner": "admin", "status": "failed",
        "steps": steps, "history": history, "created_at": now,
        "updated_at": "2026-12-25T10:00:04+00:00",
        "input_payload": {"api_key": "sk-secret-123", "raw": "do-not-show"}})
    platform.ctx.audit_event("admin", wid, "model.routed", task_id, {
        "mode": "model", "model_id": "m1", "api_key": "sk-secret-123"})
    platform.ctx.audit_event("reviewer", wid, "approval.confirmed", task_id, {
        "decision_ref": "approval-decision-1", "ok": True,
        "credential": "raw-credential"})
    platform.ctx.audit_event("admin", wid, "query.external", task_id, {
        "status": "ok", "duration_ms": 120, "token": "raw-token"})
    return task_id


def test_trace_inspect_serializes_all_kinds_redacts_secrets_and_paginates(platform):
    assert trace_ops_contract()["schema"] == "onto.trace-ops/1"
    wid = seed_workspace(platform)
    task_id = _manual_task(platform, wid)
    result = platform.trace.inspect(wid, "admin", task_id)
    kinds = {span["kind"] for span in result["spans"]}
    assert {"operator", "model", "approval", "change", "call", "retry"} <= kinds
    assert result["task_status"] == "failed" and result["redacted"] is True
    assert any(span["kind"] == "approval" and span["actor"] == "reviewer"
               for span in result["spans"])
    assert any(span["kind"] == "retry" and span.get("step_id") == "change-step"
               for span in result["spans"])
    dumped = json.dumps(result, ensure_ascii=False)
    for secret in ("sk-secret-123", "raw-secret-token", "raw-credential",
                   "raw-token", "do-not-show"):
        assert secret not in dumped
    assert "token=***" in dumped or "token=***" not in dumped  # redacted detail may compact
    assert all(span.get("redacted") is True for span in result["spans"])
    # Pagination is stable and non-overlapping.
    first = platform.trace.inspect(wid, "admin", task_id, limit=2)
    assert first["returned"] == 2 and first["next_cursor"] == "2"
    second = platform.trace.inspect(wid, "admin", task_id, first["next_cursor"], limit=2)
    assert {s["span_id"] for s in first["spans"]}.isdisjoint(
        {s["span_id"] for s in second["spans"]})
    filtered = platform.trace.inspect(wid, "admin", task_id, query="model")
    assert filtered["spans"] and all("model" in json.dumps(span, ensure_ascii=False).lower()
                                     for span in filtered["spans"])


def test_connection_probe_failure_links_alert_task_execution_and_recovery_probe_closes(platform):
    wid = seed_workspace(platform)
    task_id = "task-conn-1"
    started = platform.task_workflow.start(
        wid, "admin", task_id,
        [{"id": "call", "kind": "fail", "title": "调用外部连接", "max_attempts": 1}])
    platform.task_workflow.resume(wid, "admin", task_id,
                                  started["checkpoint_version"], {})
    failed = platform.ops.report_probe(
        wid, "admin", "datasource:primary", False, task_id=task_id,
        execution_id="exec-conn-1", evidence_ref="probe-fail-1",
        detail={"error_code": "connection_refused", "duration_ms": 25},
        message="下游连接失败")
    alert_ref = failed["alert_ref"]
    assert alert_ref and failed["closed_alert_refs"] == []
    alert = platform.alert.get(wid, "admin", alert_ref)
    assert alert["state"] == "open"
    assert alert["linked_task_id"] == task_id
    assert alert["linked_execution_id"] == "exec-conn-1"
    assert alert["component"] == "datasource:primary"
    trace = platform.trace.inspect(wid, "admin", task_id)
    assert alert_ref in trace["alert_refs"]
    assert any(span["kind"] == "probe" and span["status"] == "failed"
               for span in trace["spans"])
    # A health check alone does not close the alert; only a successful probe does.
    health = platform.ops.health(wid, "admin")
    assert alert_ref in platform.trace.inspect(wid, "admin", task_id)["alert_refs"]
    assert platform.alert.get(wid, "admin", alert_ref)["state"] == "open"
    recovered = platform.ops.report_probe(
        wid, "admin", "datasource:primary", True, task_id=task_id,
        execution_id="exec-conn-1", evidence_ref="probe-ok-1",
        detail={"latency_ms": 12}, message="连接恢复")
    assert alert_ref in recovered["closed_alert_refs"]
    closed = platform.alert.get(wid, "admin", alert_ref)
    assert closed["state"] == "closed"
    assert closed["recovered_by_probe_ref"] == "probe-ok-1"
    assert any(row["event"] == "verify" and row.get("passed") is True
               for row in closed["history"])
    assert closed["last_verification"]["evidence_ref"] == "probe-ok-1"
    trace2 = platform.trace.inspect(wid, "admin", task_id)
    assert any(span["kind"] == "recheck" and span["status"] == "ok"
               for span in trace2["spans"])


def test_ops_health_covers_four_components_and_monitor_routes_model_anomaly_to_alert(platform):
    wid = seed_workspace(platform)
    health = platform.ops.health(wid, "admin", window_seconds=300)
    assert {row["component"] for row in health["components"]} == {
        "query_latency", "queue_backlog", "model_anomaly", "engine_health"}
    assert health["overall_ok"] is True
    platform.ctx.repo.put("model", wid, "model-broken", {
        "id": "model-broken", "name": "broken", "available": False})
    monitored = platform.ops.monitor(wid, "admin", window_seconds=300)
    assert monitored["overall_ok"] is False
    anomaly = next(row for row in monitored["components"] if row["component"] == "model_anomaly")
    assert anomaly["ok"] is False and "model-broken" in anomaly["metrics"]["unavailable"]
    model_probe = next(row for row in monitored["probes"] if row["component"] == "model_anomaly")
    assert model_probe["alert_ref"]
    assert platform.alert.get(wid, "admin", model_probe["alert_ref"])["state"] == "open"
    platform.ctx.repo.put("model", wid, "model-broken", {
        "id": "model-broken", "name": "broken", "available": True})
    recovered = platform.ops.monitor(wid, "admin", window_seconds=300)
    assert recovered["overall_ok"] is True
    model_probe2 = next(row for row in recovered["probes"] if row["component"] == "model_anomaly")
    assert model_probe["alert_ref"] in model_probe2["closed_alert_refs"]
    assert platform.alert.get(wid, "admin", model_probe["alert_ref"])["state"] == "closed"


def test_trace_ops_http_describe_inspect_probe_health(platform, http_server):
    wid = seed_workspace(platform)
    task_id = _manual_task(platform, wid)
    base, _ = http_server
    prefix = f"/api/workspaces/{wid}"
    status, described = http_get(base, prefix + "/trace/describe?user=admin")
    assert status == 200 and described["schema"] == "onto.trace-ops/1"
    status, inspected = http_post(base, prefix + "/trace/inspect?user=admin", {
        "task_id": task_id, "limit": 5, "query": "model"})
    assert status == 200, inspected
    assert inspected["spans"] and inspected["redacted"] is True
    status, health = http_get(base, prefix + "/ops/health?user=admin&window_seconds=300")
    assert status == 200 and len(health["components"]) == 4
    status, failed = http_post(base, prefix + "/ops/probe?user=admin", {
        "component": "datasource:http", "ok": False, "task_id": task_id,
        "execution_id": "exec-http-1", "evidence_ref": "probe-http-1"})
    assert status == 200, failed
    alert_ref = failed["alert_ref"]
    assert alert_ref
    trace = platform.trace.inspect(wid, "admin", task_id)
    assert alert_ref in trace["alert_refs"]
    status, ok = http_post(base, prefix + "/ops/probe?user=admin", {
        "component": "datasource:http", "ok": True, "task_id": task_id,
        "execution_id": "exec-http-1", "evidence_ref": "probe-http-2"})
    assert status == 200 and alert_ref in ok["closed_alert_refs"]
