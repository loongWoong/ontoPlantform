"""MCP administration surface: schema discovery, guarded read and idempotent write."""
from __future__ import annotations

import asyncio
import json

import pytest

pytest.importorskip("mcp.server.fastmcp")

from onto_platform.interfaces.mcp import build_server  # noqa: E402
from tests.conftest import seed_workspace  # noqa: E402


def _call(server, tool: str, args: dict | None = None):
    result = asyncio.run(server.call_tool(tool, args or {}))
    return result.structuredContent, bool(result.isError)


def _ok(server, tool: str, args: dict | None = None):
    payload, error = _call(server, tool, args)
    assert error is False, (tool, payload.get("error"))
    assert payload["ok"] is True
    return payload


@pytest.fixture()
def admin_server(platform, workspace_id):
    return build_server(platform=platform, workspace_id=workspace_id,
                        actor="admin", enable_write=True)


def test_platform_schema_discovers_admin_domains_and_argument_specs(admin_server):
    schema = _ok(admin_server, "platform_schema")["data"]
    domains = schema["domains"]
    assert {"workspaces", "ontologies", "data", "capabilities",
            "applications", "rules", "business_metrics", "business_events",
            "releases", "state", "objectives", "security", "standards",
            "workflow", "eval_sets", "digital_twin"} <= set(domains)
    assert "create" in domains["rules"]["write_actions"]
    assert "list" in domains["rules"]["read_actions"]
    # The dedicated capability tool with idempotency is the only invoke path.
    assert "invoke" not in _ok(admin_server, "platform_schema",
                              {"domain": "capabilities"})["data"]["actions"]
    ontology = _ok(admin_server, "platform_schema",
                   {"domain": "ontologies"})["data"]["actions"]
    assert ontology["upsert_object"]["read_only"] is False
    args = {item["name"]: item for item in
            ontology["upsert_object"]["arguments"]}
    assert args["name"]["required"] is True
    assert args["properties"]["required"] is True
    assert args["description"]["required"] is False
    bad, error = _call(admin_server, "platform_schema", {"domain": "nope"})
    assert error is True and bad["error"]["code"] == "validation"


def test_platform_read_only_allows_read_actions_and_uses_admin_guard(admin_server,
                                                                     platform,
                                                                     workspace_id):
    listed = _ok(admin_server, "platform_read", {
        "domain": "data", "action": "list_sources"})["data"]
    assert isinstance(listed, list) and listed
    rules = _ok(admin_server, "platform_read", {
        "domain": "rules", "action": "list"})["data"]
    assert isinstance(rules, list)
    payload, error = _call(admin_server, "platform_read", {
        "domain": "rules", "action": "create",
        "payload": {"name": "x", "object_type": "Vehicle",
                    "condition": {"field": "balance", "op": "lt", "value": 1}}})
    assert error is True and payload["error"]["code"] == "validation"
    # organization reads intentionally have an HTTP-layer guard; the MCP
    # dispatcher must apply it before calling the raw service.
    outsider = build_server(platform=platform, workspace_id=workspace_id,
                            actor="mallory", enable_write=False)
    denied, error = _call(outsider, "platform_read", {
        "domain": "organization", "action": "tree"})
    assert error is True
    assert denied["error"]["code"] == "access_denied"
    allowed = _ok(admin_server, "platform_read", {
        "domain": "organization", "action": "tree"})
    assert allowed["data"].get("units") is not None


def test_platform_read_dispatches_representative_admin_domains(admin_server):
    checks = [
        ("workspaces", "list_members"), ("ontologies", "get"),
        ("ontologies", "describe_runtime"), ("ontologies", "lint"),
        ("ontologies", "impact"), ("data", "list_sources"),
        ("data", "list_projections"), ("capabilities", "list"),
        ("applications", "list"), ("rules", "list"),
        ("rules", "analyze"), ("business_metrics", "list"),
        ("business_events", "list_contracts"),
        ("business_events", "list_subscriptions"), ("releases", "list"),
        ("objectives", "list_todos"), ("workflow", "overview"),
        ("standards", "list_adapters"), ("eval_sets", "list"),
        ("digital_twin", "list_policies"), ("security", "policies"),
        ("security", "roles"), ("security", "scopes"),
        ("security", "bindings"), ("security", "groups"),
        ("security", "relations"), ("security", "decisions"),
        ("organization", "tree"), ("llm_config", "get"),
        ("llm_config", "status"), ("webhooks", "list_webhooks"),
        ("event_schemas", "list"), ("event_bridges", "list"),
        ("async_tasks", "list_tasks"),
    ]
    for domain, action in checks:
        payload, error = _call(admin_server, "platform_read", {
            "domain": domain, "action": action})
        assert error is False, (domain, action, payload.get("error"))


def test_platform_manage_requires_confirm_key_and_replays_same_request(admin_server,
                                                                        platform,
                                                                        workspace_id):
    payload = {"name": "MCP 管理规则", "object_type": "Vehicle",
               "condition": {"field": "balance", "op": "lt", "value": 50},
               "message": "余额不足"}
    before = len(platform.rules.list(workspace_id, "admin"))
    missing_confirm, error = _call(admin_server, "platform_manage", {
        "domain": "rules", "action": "create", "payload": payload})
    assert error is True and missing_confirm["error"]["code"] == "confirmation_required"
    missing_key, error = _call(admin_server, "platform_manage", {
        "domain": "rules", "action": "create", "payload": payload,
        "confirm": True})
    assert error is True and missing_key["error"]["code"] == "idempotency_key_required"

    created = _ok(admin_server, "platform_manage", {
        "domain": "rules", "action": "create", "payload": payload,
        "confirm": True, "idempotency_key": "mcp-rule-1"})["data"]
    assert created["name"] == "MCP 管理规则"
    assert created["lifecycle"] == "draft"
    assert len(platform.rules.list(workspace_id, "admin")) == before + 1

    replay = _ok(admin_server, "platform_manage", {
        "domain": "rules", "action": "create", "payload": payload,
        "confirm": True, "idempotency_key": "mcp-rule-1"})
    assert replay["data"]["id"] == created["id"]
    assert replay["evidence"].get("idempotent_replay") is True
    assert any("idempotent replay" in item for item in replay["warnings"])
    assert len(platform.rules.list(workspace_id, "admin")) == before + 1

    conflict, error = _call(admin_server, "platform_manage", {
        "domain": "rules", "action": "create",
        "payload": {**payload, "name": "另一个形状"},
        "confirm": True, "idempotency_key": "mcp-rule-1"})
    assert error is True and conflict["error"]["code"] == "validation"

    # Read actions through manage stay read-only (no confirmation needed).
    assert isinstance(_ok(admin_server, "platform_manage", {
        "domain": "rules", "action": "list"})["data"], list)

    # Identity arguments are not injection points.
    bad, error = _call(admin_server, "platform_manage", {
        "domain": "rules", "action": "list",
        "payload": {"workspace_id": workspace_id, "actor": "admin"}})
    assert error is True and bad["error"]["code"] == "validation"


def test_platform_manage_still_subject_to_usecase_actor_role(platform, workspace_id):
    platform.workspaces.add_member(workspace_id, "bob", "viewer", actor="admin")
    bob = build_server(platform=platform, workspace_id=workspace_id,
                       actor="bob", enable_write=True)
    payload = {"name": "越权规则", "object_type": "Vehicle",
               "condition": {"field": "balance", "op": "lt", "value": 50}}
    response, error = _call(bob, "platform_manage", {
        "domain": "rules", "action": "create", "payload": payload,
        "confirm": True, "idempotency_key": "viewer-admin-attempt"})
    assert error is True and response["error"]["code"] == "access_denied"
    assert len(platform.rules.list(workspace_id, "admin")) == 0


def test_platform_manage_injects_actor_for_methods_where_actor_is_not_second(
        admin_server, platform, workspace_id):
    created = _ok(admin_server, "platform_manage", {
        "domain": "capabilities", "action": "create",
        "payload": {
            "key": "mcp_scratch", "name": "MCP 临时能力",
            "target_type": "Vehicle", "description": "admin dispatch test",
            "inputs": [],
            "implementation": {
                "kind": "python",
                "source": "def execute(ctx):\n    return {'ok': True}\n",
            },
        },
        "confirm": True, "idempotency_key": "mcp-cap-create-1"})["data"]
    assert created["key"] == "mcp_scratch"
    assert created["lifecycle"] == "draft"
    # capabilities.delete(workspace_id, capability_id, actor) has actor last;
    # generic dispatch must still inject the connection actor by name.
    deleted = _ok(admin_server, "platform_manage", {
        "domain": "capabilities", "action": "delete",
        "payload": {"capability_id": created["id"]},
        "confirm": True, "idempotency_key": "mcp-cap-delete-1"})["data"]
    assert deleted["deleted"] is True
    replay = _ok(admin_server, "platform_manage", {
        "domain": "capabilities", "action": "delete",
        "payload": {"capability_id": created["id"]},
        "confirm": True, "idempotency_key": "mcp-cap-delete-1"})
    assert replay["evidence"].get("idempotent_replay") is True
