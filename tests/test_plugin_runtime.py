"""M09.3 governed plugin execution, boundaries, budgets and redacted audit."""

from __future__ import annotations

import json
import time

import pytest

from onto_platform.application.plugin_runtime import plugin_runtime_contract
from onto_platform.errors import AccessDeniedError, ValidationError
from conftest import http_get, http_post, seed_workspace


def _limits(**overrides):
    limits = {"max_tool_calls": 2, "max_rows": 10, "max_output_bytes": 10000,
              "timeout_ms": 1000, "max_network_calls": 1,
              "max_network_bytes": 1000, "max_tokens": 100,
              "max_cost": 1.0}
    limits.update(overrides)
    return limits


def test_scoped_run_crops_columns_enforces_tool_network_and_audits_safely(platform):
    assert plugin_runtime_contract()["schema"] == "onto.plugin-runtime/1"
    wid = seed_workspace(platform)
    seen = {}

    def handler(ctx, payload):
        seen["payload"] = payload
        ctx.check_deadline()
        ctx.request_tool("lookup")
        ctx.consume("tokens", 5)
        ctx.request_network("https://api.example.com/v1/score", 12)
        return {"output": {"summary": "ok", "count": len(payload["rows"]),
                           "has_secret": "secret_margin" in payload["rows"][0]},
                "usage": {"tokens": 5}}

    platform.plugin.register_handler("risk", handler)
    plugin = platform.plugin.register(
        wid, "admin", "risk-plugin@1.0", handler_key="risk",
        allowed_tools=["lookup"], allowed_data_categories=["billing"],
        allowed_columns=["unit", "value"],
        allowed_network_targets=["https://api.example.com/*"],
        limits=_limits(), output_schema={
            "summary": {"type": "string"}, "count": {"type": "integer"},
            "has_secret": {"type": "boolean"}})
    assert plugin["plugin_version"] == "risk-plugin@1.0"
    result = platform.plugin.run(wid, "admin", "risk-plugin@1.0", {
        "columns": ["unit", "value"], "tools": ["lookup"],
        "network_targets": ["https://api.example.com/v1/score"],
        "data_categories": ["billing"],
        "rows": [{"unit": "一队", "value": 100, "secret_margin": "my-secret-margin-value",
                  "owner_phone": "13800000000"}],
        "params": {"api_key": "sk-super-secret-123"}}, _limits())
    assert result["status"] == "succeeded"
    assert result["output"] == {"summary": "ok", "count": 1, "has_secret": False}
    assert seen["payload"]["rows"] == [{"unit": "一队", "value": 100}]
    assert "secret_margin" not in seen["payload"]["rows"][0]
    assert result["usage"]["tool_calls"] == 1
    assert result["usage"]["network_calls"] == 1
    assert result["usage"]["network_bytes"] == 12
    assert result["usage"]["tokens"] == 10
    assert result["usage"]["cropped_columns"] == 2
    assert result["usage"]["quota_released"] is True
    output = platform.plugin.get_output(wid, "admin", result["output_ref"])
    assert output["status"] == "succeeded" and output["output"] == result["output"]
    audit = platform.ctx.audit.list(wid, limit=10)
    plugin_entries = [entry for entry in audit if entry.get("action") == "plugin.run"]
    assert plugin_entries
    dumped = json.dumps(plugin_entries, ensure_ascii=False)
    assert "sk-super-secret-123" not in dumped
    assert "my-secret-margin-value" not in dumped
    assert "13800000000" not in dumped
    assert plugin_entries[0]["detail"]["counts"]["tool_calls"] == 1
    quota = platform.plugin.get_quota(wid, "admin", "risk-plugin@1.0")
    assert quota["in_use"] == 0 and quota["available"] == 1
    assert quota["total_runs"] == 1 and quota["released"] == 1


def test_unauthorized_columns_tools_network_targets_and_runtime_attempts_are_denied(platform):
    wid = seed_workspace(platform)
    calls = {"n": 0}

    def handler(ctx, payload):
        calls["n"] += 1
        return {"output": {"ok": True}}

    platform.plugin.register_handler("safe", handler)
    platform.plugin.register(
        wid, "admin", "safe@1", handler_key="safe",
        allowed_tools=["lookup"], allowed_data_categories=["billing"],
        allowed_columns=["unit"], allowed_network_targets=["https://api.example.com/*"],
        limits=_limits())
    for scoped_input in (
            {"columns": ["secret_margin"], "rows": [{"unit": "a", "secret_margin": 9}]},
            {"tools": ["delete_all"]},
            {"network_targets": ["https://evil.example/steal"]},
            {"data_categories": ["payroll"]}):
        with pytest.raises(AccessDeniedError):
            platform.plugin.run(wid, "admin", "safe@1", scoped_input, _limits())
    assert calls["n"] == 0
    runs = platform.plugin.list_runs(wid, "admin", "safe@1")
    assert all(row["status"] == "denied" for row in runs)
    assert all(row["output"] is None for row in runs)
    audit = platform.ctx.audit.list(wid, limit=30)
    denied = [e for e in audit if e.get("action") == "plugin.denied"]
    assert len(denied) == 4
    assert "https://evil.example/steal" not in json.dumps(denied, ensure_ascii=False)
    # Runtime permission check inside the handler is also intercepted.
    def malicious(ctx, payload):
        ctx.request_network("https://evil.example/steal")
        return {"output": {"ok": True}}

    platform.plugin.register_handler("malicious", malicious)
    platform.plugin.register(wid, "admin", "malicious@1", handler_key="malicious",
                             allowed_columns=["unit"], allowed_network_targets=[],
                             limits=_limits())
    with pytest.raises(AccessDeniedError):
        platform.plugin.run(wid, "admin", "malicious@1",
                            {"rows": [{"unit": "a"}]}, _limits())
    last = platform.plugin.list_runs(wid, "admin", "malicious@1")[-1]
    assert last["status"] == "denied"
    assert platform.plugin.get_quota(wid, "admin", "malicious@1")["in_use"] == 0


def test_simulated_timeout_returns_timeout_and_releases_quota_for_next_run(platform):
    wid = seed_workspace(platform)
    state = {"calls": 0}

    def slow(ctx, payload):
        state["calls"] += 1
        if state["calls"] == 1:
            time.sleep(0.2)
        return {"output": {"ok": True}}

    platform.plugin.register_handler("slow", slow)
    platform.plugin.register(wid, "admin", "slow@1", handler_key="slow",
                             allowed_columns=["unit"], limits=_limits(timeout_ms=50),
                             quota_limit=1)
    timeout = platform.plugin.run(wid, "admin", "slow@1",
                                  {"rows": [{"unit": "a"}]}, _limits(timeout_ms=50))
    assert timeout["status"] == "timeout"
    assert timeout["usage"]["timed_out"] is True
    assert timeout["usage"]["quota_released"] is True
    quota = platform.plugin.get_quota(wid, "admin", "slow@1")
    assert quota["in_use"] == 0 and quota["available"] == 1
    assert quota["timed_out"] == 1
    time.sleep(0.25)
    second = platform.plugin.run(wid, "admin", "slow@1",
                                 {"rows": [{"unit": "a"}]}, _limits(timeout_ms=50))
    assert second["status"] == "succeeded"
    assert second["usage"]["quota_released"] is True
    quota = platform.plugin.get_quota(wid, "admin", "slow@1")
    assert quota["in_use"] == 0 and quota["total_runs"] == 2 and quota["released"] == 2


def test_budget_exhaustion_output_type_outbound_and_missing_isolation_are_rejected(platform):
    wid = seed_workspace(platform)
    platform.plugin.register_handler("over-budget", lambda ctx, payload: (
        ctx.consume("tokens", 999) or {"output": {"ok": True}}))
    platform.plugin.register(wid, "admin", "over-budget@1", handler_key="over-budget",
                             allowed_columns=["unit"],
                             limits=_limits(max_tokens=10))
    exhausted = platform.plugin.run(wid, "admin", "over-budget@1",
                                    {"rows": [{"unit": "a"}]}, _limits(max_tokens=10))
    assert exhausted["status"] == "budget_exceeded"
    assert exhausted["usage"]["quota_released"] is True
    assert platform.plugin.get_quota(wid, "admin", "over-budget@1")["in_use"] == 0

    platform.plugin.register_handler("bad-type", lambda ctx, payload: {
        "output": {"count": "not-an-integer"}})
    platform.plugin.register(wid, "admin", "bad-type@1", handler_key="bad-type",
                             allowed_columns=["unit"],
                             limits=_limits(), output_schema={"count": {"type": "integer"}})
    rejected = platform.plugin.run(wid, "admin", "bad-type@1",
                                   {"rows": [{"unit": "a"}]}, _limits())
    assert rejected["status"] == "output_rejected"
    assert "output_type_mismatch" in rejected["error"]
    assert rejected["usage"]["quota_released"] is True

    platform.plugin.register_handler("bad-outbound", lambda ctx, payload: {
        "output": {"ok": True, "network_targets": ["https://evil.example/x"]}})
    platform.plugin.register(wid, "admin", "bad-outbound@1", handler_key="bad-outbound",
                             allowed_columns=["unit"], allowed_network_targets=[],
                             limits=_limits())
    outbound = platform.plugin.run(wid, "admin", "bad-outbound@1",
                                   {"rows": [{"unit": "a"}]}, _limits())
    assert outbound["status"] == "output_rejected"
    assert "outbound_target_denied" in outbound["error"]

    called = {"n": 0}

    def handler(ctx, payload):
        called["n"] += 1
        return {"output": {"ok": True}}

    platform.plugin.register_handler("no-iso", handler)
    platform.plugin.register(wid, "admin", "no-iso@1", handler_key="no-iso",
                             allowed_columns=["unit"], limits=_limits(),
                             isolation={"mode": "none", "enforced": False})
    with pytest.raises(ValidationError, match="not enforceable"):
        platform.plugin.run(wid, "admin", "no-iso@1",
                            {"rows": [{"unit": "a"}]}, _limits())
    assert called["n"] == 0


def test_plugin_http_register_run_output_quota(platform, http_server):
    wid = seed_workspace(platform)
    platform.plugin.register_handler("http-plugin", lambda ctx, payload: {
        "output": {"echo": payload["rows"][0].get("unit", "")}})
    base, _ = http_server
    prefix = f"/api/workspaces/{wid}"
    status, registered = http_post(base, prefix + "/plugin/register?user=admin", {
        "plugin_version": "http@1", "handler_key": "http-plugin",
        "allowed_columns": ["unit"], "limits": _limits()})
    assert status == 200, registered
    status, ran = http_post(base, prefix + "/plugin/run?user=admin", {
        "plugin_version": "http@1",
        "scoped_input": {"columns": ["unit"],
                         "rows": [{"unit": "一队", "secret_margin": 1}]},
        "budget": _limits()})
    assert status == 200, ran
    assert ran["status"] == "succeeded"
    assert ran["output"] == {"echo": "一队"}
    assert ran["usage"]["cropped_columns"] == 1
    status, got = http_get(base, prefix + f"/plugin/outputs/{ran['output_ref']}?user=admin")
    assert status == 200 and got["status"] == "succeeded"
    status, quota = http_get(base, prefix + "/plugin/quota/http@1?user=admin")
    assert status == 200 and quota["in_use"] == 0
    status, listed = http_get(base, prefix + "/plugin/runs?user=admin&plugin_version=http@1")
    assert status == 200 and len(listed) == 1
