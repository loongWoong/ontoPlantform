"""M02.4 model registry, deterministic routing and safe fallback."""

from __future__ import annotations

import json

import pytest

from onto_platform.application.model_router import model_contract
from onto_platform.errors import AccessDeniedError, ValidationError


def _model(platform, wid, *, model_id="m1", tool_support=True,
           context_window=8192, cost_per_1k=1.0, available=True, priority=0):
    return platform.model.register(
        wid, "admin", model_id, "openai", "gpt-4o-mini", version="2026.12",
        credential_ref="vault:openai-prod", available=available,
        tool_support=tool_support, context_window=context_window,
        max_output_tokens=min(1024, context_window),
        cost_per_1k=cost_per_1k, priority=priority)


def test_model_contract_registry_uses_credential_references_only(platform, workspace_id):
    contract = model_contract()
    assert contract["schema"] == "onto.model-route/1"
    assert contract["route"].startswith("model.route")
    with pytest.raises(ValidationError, match="raw secret"):
        platform.model.register(workspace_id, "admin", "m1", "openai", "gpt-4o-mini",
                                credential_ref="env:KEY", api_key="sk-secret-value")
    with pytest.raises(ValidationError, match="credential_ref"):
        platform.model.register(workspace_id, "admin", "m1", "openai", "gpt-4o-mini",
                                credential_ref="sk-raw-secret")
    saved = _model(platform, workspace_id)
    assert saved["credential_ref"] == "vault:openai-prod"
    assert "api_key" not in saved and "secret" not in saved
    raw = platform.ctx.repo.get("model_registry", workspace_id, "m1")
    assert "sk-secret-value" not in json.dumps(raw, ensure_ascii=False)
    listed = platform.models.list_models(workspace_id, "admin")
    assert listed[0]["id"] == "m1" and listed[0]["tool_support"] is True
    with pytest.raises(AccessDeniedError):
        platform.model.register(workspace_id, "intruder", "m2", "openai", "x",
                                credential_ref="env:X")
    with pytest.raises(AccessDeniedError):
        platform.model.set_availability(workspace_id, "bob", "m1", False)


def test_route_falls_back_when_disabled_then_resumes_checkpoint(platform, workspace_id, monkeypatch):
    _model(platform, workspace_id, available=False)
    monkeypatch.setattr(platform.ctx, "llm_for", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("disabled model must not be called")))
    off = platform.model.route(
        workspace_id, "admin", "onboarding-model", "policy-1",
        {"fallback_template": "connect_data", "max_tokens": 500})
    assert off["mode"] == "template" and off["reason"] == "model_unavailable"
    assert off["fallback"]["template_id"] == "connect_data"
    assert off["route_version"] == 1
    plan = platform.task_templates.plan(
        workspace_id, "admin", "connect_data", {"source": "mysql", "dataset": "toll"},
        persist=False, invalidate=False)
    assert plan["status"] == "ready"
    platform.model.set_availability(workspace_id, "admin", "m1", True)
    on = platform.model.route(
        workspace_id, "admin", "onboarding-model", "policy-1",
        {"fallback_template": "connect_data", "max_tokens": 500})
    assert on["mode"] == "model" and on["reason"] == "model_available"
    assert on["model"]["id"] == "m1" and on["model"]["version"] == "2026.12"
    assert on["resumed_from_checkpoint"] is True
    assert on["previous_mode"] == "template" and on["route_version"] == 2
    assert on["route_ref"].startswith("modelroute:")


def test_route_budget_tools_context_and_format_error_choose_manual_or_template(platform, workspace_id):
    _model(platform, workspace_id, tool_support=False, context_window=100,
           cost_per_1k=10.0)
    no_template = {"max_cost": 0.0001, "estimated_cost": 0.01}
    over = platform.model.route(workspace_id, "admin", "budget-task", "p", no_template)
    assert over["mode"] == "manual" and over["reason"] == "over_budget"
    tools = platform.model.route(workspace_id, "admin", "tools-task", "p",
                                 {"requires_tools": True})
    assert tools["mode"] == "manual" and tools["reason"] == "tools_not_supported"
    context = platform.model.route(workspace_id, "admin", "ctx-task", "p",
                                   {"estimated_tokens": 101})
    assert context["mode"] == "manual" and context["reason"] == "context_window_too_small"
    format_error = platform.model.route(workspace_id, "admin", "fmt-task", "p",
                                        {"fallback_template": "connect_data"},
                                        failure="format_error")
    assert format_error["mode"] == "template"
    assert format_error["reason"] == "format_error"
    assert format_error["model"] is None
    manual = platform.model.route(workspace_id, "admin", "manual-task", "p", {},
                                  failure="offline")
    assert manual["mode"] == "manual" and manual["reason"] == "offline"
    assert manual["fallback"]["manual_entry"]["route"] == "workbench"


def test_route_policy_denial_and_logs_never_expose_secret_or_unauthorized_detail(platform, workspace_id):
    _model(platform, workspace_id)
    original = platform.policy.check

    def deny(ws, actor, subject, resource, operation, **kwargs):
        if isinstance(resource, dict) and resource.get("type") == "agent":
            return {**original(ws, actor, subject, resource, operation, **kwargs),
                    "allow": False, "constraints": {"outbound": ["secret-row-ref"]}}
        return original(ws, actor, subject, resource, operation, **kwargs)

    platform.policy.check = deny
    result = platform.model.route(workspace_id, "admin", "denied-task", "policy-x",
                                  {"max_tokens": 10})
    assert result["mode"] == "manual" and result["reason"] == "outbound_policy_denied"
    assert result["model"] is None
    entries = platform.ctx.audit.list(workspace_id, limit=100)
    routed = [entry for entry in entries if entry.get("action") == "model.routed"]
    assert routed and routed[-1]["detail"]["reason"] == "outbound_policy_denied"
    blob = json.dumps(routed[-1], ensure_ascii=False)
    assert "vault:openai-prod" not in blob and "secret-row-ref" not in blob
    assert "credential_ref" not in blob
    assert "budget_keys" in blob and ": 10" not in blob


def test_model_route_http_and_mcp_registry_visibility(platform, workspace_id, http_server):
    from conftest import http_get, http_post
    base, wid = http_server
    status, desc = http_get(base, f"/api/workspaces/{wid}/models/describe?user=admin")
    assert status == 200 and desc["schema"] == "onto.model-route/1"
    status, row = http_post(base, f"/api/workspaces/{wid}/models/register?user=admin",
                            {"model_id": "http-model", "provider": "openai",
                             "model": "gpt-4o-mini", "credential_ref": "env:KEY"})
    assert status == 200 and row["id"] == "http-model"
    status, result = http_post(base, f"/api/workspaces/{wid}/models/route?user=admin",
                               {"task_id": "http-task", "policy_ref": "p", "budget": {}})
    assert status == 200 and result["mode"] == "model"
    status, result = http_post(base, f"/api/workspaces/{wid}/models/http-model/availability?user=admin",
                               {"available": False})
    assert status == 200 and result["available"] is False
    status, listed = http_get(base, f"/api/workspaces/{wid}/models?user=admin")
    assert status == 200 and listed[0]["id"] == "http-model"
