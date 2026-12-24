"""G02: workspace diagnostics covers query, source, rule, action and freshness."""

from __future__ import annotations

import sqlite3
import time

import pytest

from examples.highway_settlement.zero_etl import PARAMS, bind_route, setup
from onto_platform.errors import QuerySourceTimeoutError
from onto_platform.infrastructure.datasource.query import SQLiteReader
from tests.conftest import http_get, seed_workspace


def test_successful_route_exposes_query_latency_and_source_requests(platform, tmp_path):
    wid, aid, spec = setup(platform, tmp_path)
    bind_route(platform, wid, aid, spec)
    result = platform.applications.run_query(wid, aid, "admin", "route", PARAMS)
    assert result["meta"]["outcome"] == "ok"

    diag = platform.diagnostics(wid, "admin", window_seconds=3600)
    query = diag["query"]
    assert query["total"] == 1
    assert query["failed"] == 0
    assert query["latency"]["samples"] == 1
    assert query["latency"]["avg_ms"] is not None
    assert query["latency"]["max_ms"] >= query["latency"]["avg_ms"]
    assert query["source_request_count"] == 3
    requests = query["source_requests"]
    assert [item["asset"] for item in requests] == [
        "passes", "gantries", "sections"]
    assert requests[0]["trace_id"] == result["meta"]["trace_id"]
    assert all(item["elapsed_ms"] is not None for item in requests)
    assert all(item["source_id"] and item["read_at"] for item in requests)
    assert any(item["path"] == ["enters", "has_gantry"] for item in requests)
    assert requests[0]["application_name"] == "实时清分核对"
    assert diag["data_freshness"]["latest_external_read_at"] == max(
        item["read_at"] for item in requests)


def test_timeout_drill_points_to_the_failed_source_step(platform, tmp_path, monkeypatch):
    wid, aid, spec = setup(platform, tmp_path)
    plan = bind_route(platform, wid, aid, spec)
    plan["timeout_ms"] = 300
    platform.applications.read_plans.configure(wid, aid, "admin", "route", plan)
    original = SQLiteReader.scan

    def fail_scan(self, request):
        time.sleep(0.35)
        raise sqlite3.OperationalError("interrupted")

    monkeypatch.setattr(SQLiteReader, "scan", fail_scan)
    with pytest.raises(QuerySourceTimeoutError):
        platform.applications.run_query(wid, aid, "admin", "route", PARAMS)
    diag = platform.diagnostics(wid, "admin", window_seconds=3600)
    timeout = diag["drill"]["timeout"]
    assert timeout is not None
    assert timeout["error_code"] == "query_source_timeout"
    assert timeout["retryable"] is True
    assert timeout["alias"] == "route"
    assert timeout["duration_ms"] >= 300
    step = timeout["failure_step"]
    assert step["asset"] == "passes"
    assert step["source_name"] == "passes"
    assert step["kind"] == "sqlite"
    assert step["operation"] == "scan"
    assert step["path"] == []
    assert step["source_id"]
    assert diag["query"]["failed"] == 1
    assert diag["query"]["timeout_count"] == 1
    assert diag["query"]["recent_failures"][0]["failure_step"] == step
    assert diag["query"]["source_request_count"] == 0
    monkeypatch.setattr(SQLiteReader, "scan", original)


def test_rule_duration_action_failures_and_data_freshness(platform):
    wid = seed_workspace(platform)
    rule = platform.rules.create(
        wid, "admin", "低余额", "Vehicle",
        condition={"field": "balance", "op": "lt", "value": 120},
        message="低余额")
    platform.rules.publish(wid, "admin", rule["id"])
    evaluated = platform.rules.evaluate(wid, "admin", object_type="Vehicle")
    assert evaluated["violations"]
    failed = platform.capabilities.invoke(
        wid, "admin", "Vehicle.nope", target="Vehicle/V001",
        args={}, idempotency_key="diagnostic-bad")
    assert failed["status"] == "failed"

    diag = platform.diagnostics(wid, "admin", window_seconds=3600)
    rules = diag["rules"]
    assert rules["total"] == 1
    assert rules["evaluated_objects"] == 2
    assert rules["violations"] == len(evaluated["violations"])
    assert rules["latency"]["samples"] == 1
    assert rules["latency"]["avg_ms"] is not None

    actions = diag["actions"]
    assert actions["total"] == 1
    assert actions["statuses"]["failed"] == 1
    assert actions["failure_count"] == 1
    failure = actions["failures"][0]
    assert failure["function"] == "Vehicle.nope"
    assert failure["target"] == "Vehicle/V001"
    assert "FunctionNotFound" in failure["error"]
    assert failure["duration_ms"] is not None

    freshness = diag["data_freshness"]
    projection, = freshness["projections"]
    assert projection["projection_name"] == "主数据投影"
    assert projection["datasource_name"] == "交易库"
    assert projection["last_status"] == "succeeded"
    assert projection["last_run_id"]
    assert projection["age_seconds"] is not None and projection["age_seconds"] >= 0
    assert projection["stale"] is False
    assert projection["reason"] == ""
    assert freshness["latest_change_seq"] >= 1


def test_diagnostics_http_route(http_server):
    base, wid = http_server
    status, body = http_get(
        base, f"/api/workspaces/{wid}/diagnostics?window_seconds=3600&user=admin")
    assert status == 200
    assert body["workspace_id"] == wid
    assert body["data_freshness"]["projections"]
    assert body["query"]["latency"]["samples"] == 0
    assert body["actions"]["total"] == 0
