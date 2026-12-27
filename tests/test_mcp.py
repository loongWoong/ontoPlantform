"""MCP adapter acceptance: governed AI surface, evidence envelope and skill contract.

The optional MCP SDK is required.  Install the mcp extra and run this file
explicitly in CI; skipping in a lane without the extra must not be reported as
a passing MCP regression.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

import pytest

pytest.importorskip("mcp.server.fastmcp")

from onto_platform.bootstrap import build_platform  # noqa: E402
from onto_platform.errors import ValidationError  # noqa: E402
from onto_platform.infrastructure.llm.echo import EchoLLMProvider  # noqa: E402
from onto_platform.interfaces.mcp import build_server  # noqa: E402
from tests.conftest import make_platform, seed_workspace  # noqa: E402
from tests.test_application_pages import _app_with_pages  # noqa: E402
from tests.test_security import _viewer_document  # noqa: E402


@pytest.fixture()
def read_server(platform, workspace_id):
    return build_server(platform=platform, workspace_id=workspace_id,
                        actor="admin", enable_write=False)


@pytest.fixture()
def write_server(platform, workspace_id):
    return build_server(platform=platform, workspace_id=workspace_id,
                        actor="admin", enable_write=True)


def test_actor_must_be_bound_to_the_connection(platform, workspace_id,
                                               monkeypatch):
    monkeypatch.delenv("ONTO_MCP_ACTOR", raising=False)
    with pytest.raises(ValidationError, match="actor must be bound"):
        build_server(platform=platform, workspace_id=workspace_id)


def _call(server, tool: str, arguments: dict | None = None) -> tuple[dict, bool]:
    result = asyncio.run(server.call_tool(tool, arguments or {}))
    if hasattr(result, "structuredContent"):
        return result.structuredContent, bool(result.isError)
    # Compatibility with pre-1.30 FastMCP payloads used by some installs.
    if isinstance(result, tuple):
        content = result[0]
    else:
        content = result
    payload = json.loads(content[0].text)
    return payload, not payload.get("ok", True)


def _ok(server, tool: str, arguments: dict | None = None) -> dict:
    payload, error = _call(server, tool, arguments)
    assert error is False, (tool, payload.get("error"))
    assert payload["ok"] is True
    return payload


def _resource(server, uri: str) -> dict:
    chunks = asyncio.run(server.read_resource(uri))
    first = list(chunks)[0]
    return json.loads(first.content)


def _mask_plate_policy(platform, wid: str) -> None:
    platform.workspaces.add_member(wid, "approver", "owner", actor="admin")
    document = _viewer_document()
    for rule in document["actionPolicies"]:
        if rule.get("action") == "object.read" and rule.get("resource") == "*":
            rule["fieldMasks"] = [{"field": "plate", "mask": "plate"}]
    created = platform.security.create_policy(
        wid, "admin", document=document)
    platform.security.validate_policy(wid, "admin", created["id"])
    platform.security.approve_policy(wid, "approver", created["id"])
    platform.security.publish_policy(wid, "approver", created["id"])


def test_default_read_surface_is_context_bound_and_has_no_write_tools(read_server):
    tools = asyncio.run(read_server.list_tools())
    by_name = {tool.name: tool for tool in tools}
    required = {
        "platform_describe", "ontology_describe", "object_type_describe",
        "objects_query", "object_get", "object_related", "state_history",
        "evidence_get", "rules_evaluate", "rules_recommend",
        "diagnostics_get", "lineage_get", "applications_list", "app_query_run",
        "app_page_preview", "metric_evaluate", "ask", "capability_list",
        "capability_describe", "platform_schema", "platform_read",
        "workspace_describe", "workspace_find",
        "workspace_get", "workspace_related", "workspace_ask",
    }
    assert required <= set(by_name)
    assert len(by_name) == 26
    assert "capability_invoke" not in by_name and "agent_run" not in by_name
    assert "platform_manage" not in by_name
    assert all(tool.annotations.readOnlyHint is True for tool in tools)
    for tool in tools:
        props = (tool.inputSchema or {}).get("properties") or {}
        assert "actor" not in props and "workspace_id" not in props, tool.name
    # Actor/workspace live in the deployment context, not in a tool argument.
    assert "actor" not in json.dumps(tools[0].inputSchema)


def test_platform_and_type_description_expose_real_capabilities(read_server):
    described = _ok(read_server, "platform_describe")["data"]
    assert described["workspace"]["id"]
    assert described["actor"] == "admin"
    assert "owner" in described["actor_roles"]
    assert described["write_enabled"] is False
    assert described["tool_scopes"]["write"] == []
    assert described["api_version"] == 3

    ontology = _ok(read_server, "ontology_describe")["data"]
    assert "Vehicle" in ontology["objects"]
    assert "passes" in ontology["relations"]
    vehicle = _ok(read_server, "object_type_describe",
                  {"object_type": "Vehicle"})["data"]
    assert vehicle["properties"]["balance"]["type"] == "number"
    assert any(rel["name"] == "passes" for rel in vehicle["relations"])
    assert any(cap["function"] == "Vehicle.recharge"
               for cap in vehicle["capabilities"])
    payload, error = _call(read_server, "object_type_describe",
                           {"object_type": "NoSuchType"})
    assert error is True and payload["error"]["code"] == "not_found"
    assert payload["data"] is None


def test_objects_and_legacy_aliases_respect_actor_masks(read_server, platform,
                                                         workspace_id):
    platform.workspaces.add_member(workspace_id, "bob", "viewer", actor="admin")
    raw_before_mask = _ok(read_server, "object_get", {
        "ref": "Vehicle/V002"})["data"]["object"]
    assert raw_before_mask["properties"]["plate"] == "鲁B67890"
    _mask_plate_policy(platform, workspace_id)
    from onto_platform.interfaces.mcp import build_server as build

    bob = build(platform=platform, workspace_id=workspace_id, actor="bob")
    admin_obj = _ok(read_server, "object_get", {"ref": "Vehicle/V002"})["data"]["object"]
    bob_obj = _ok(bob, "object_get", {"ref": "Vehicle/V002"})["data"]["object"]
    # An all-actor mask applies to admin too; the important check is that the
    # MCP path never returns the raw value after the policy is published.
    assert "***" in admin_obj["properties"]["plate"]
    assert bob_obj["properties"]["plate"] != "鲁B67890"
    assert "***" in bob_obj["properties"]["plate"]

    bob_query = _ok(bob, "objects_query", {
        "object_type": "Vehicle", "filters": {"balance__lt": 50}})["data"]
    assert bob_query["total"] == 1
    assert "***" in bob_query["records"][0]["object"]["properties"]["plate"]
    old_find = _ok(bob, "workspace_find", {
        "object_type": "Vehicle", "filters": {"balance__lt": 50}})["data"]
    assert "***" in old_find["records"][0]["object"]["properties"]["plate"]
    old_get = _ok(bob, "workspace_get", {"ref": "Vehicle/V002"})["data"]["object"]
    assert "***" in old_get["properties"]["plate"]

    related = _ok(read_server, "object_related", {
        "ref": "Vehicle/V001", "relation": "passes"})["data"]
    assert {obj["id"] for obj in related["objects"]} == {"ST001", "ST002"}
    old_related = _ok(read_server, "workspace_related", {
        "ref": "Vehicle/V001", "relation": "passes"})["data"]
    assert {obj["id"] for obj in old_related["objects"]} == {"ST001", "ST002"}
    missing = _ok(read_server, "object_get", {"ref": "Vehicle/NOPE"})["data"]
    assert missing["object"] is None
    assert missing["missing_reason"] == "not_found_or_not_visible"


def test_viewer_cannot_write_even_when_write_tools_are_enabled(platform,
                                                                workspace_id):
    platform.workspaces.add_member(workspace_id, "bob", "viewer", actor="admin")
    server = build_server(platform=platform, workspace_id=workspace_id,
                          actor="bob", enable_write=True)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert {"platform_manage", "capability_invoke", "agent_run"} <= names
    payload, error = _call(server, "capability_invoke", {
        "function": "Vehicle.recharge", "target": "Vehicle/V001",
        "args": {"amount": 10}, "idempotency_key": "viewer-attempt"})
    assert error is True
    assert payload["ok"] is False
    assert payload["error"]["code"] == "access_denied"
    assert payload["error"]["retryable"] is False
    current = platform.ctx.gateway_for(workspace_id).get_object("Vehicle/V001")
    assert current["properties"]["balance"] == 100


def test_capability_contract_and_idempotent_invoke(write_server):
    listed = _ok(write_server, "capability_list")["data"]
    assert any(item["function"] == "Vehicle.recharge" for item in listed)
    assert all("implementation" not in item for item in listed)
    described = _ok(write_server, "capability_describe", {
        "function": "Vehicle.recharge"})["data"]
    assert described["inputs"][0]["name"] == "amount"
    assert described["inputs"][0]["required"] is True
    assert described["idempotency_required"] is True
    assert "implementation" not in described
    assert described["requires_confirmation"] is False

    payload, error = _call(write_server, "capability_invoke", {
        "function": "Vehicle.recharge", "target": "Vehicle/V001",
        "args": {"amount": 10}})
    assert error is True and payload["error"]["code"] == "validation"
    assert payload["data"] is None

    first = _ok(write_server, "capability_invoke", {
        "function": "Vehicle.recharge", "target": "Vehicle/V001",
        "args": {"amount": 10}, "idempotency_key": "mcp-idem-1"})["data"]
    assert first["ok"] is True and first["status"] == "succeeded"
    assert first["changes"][0]["new"] == 110
    assert first["execution_id"]
    replay = _ok(write_server, "capability_invoke", {
        "function": "Vehicle.recharge", "target": "Vehicle/V001",
        "args": {"amount": 10}, "idempotency_key": "mcp-idem-1"})["data"]
    assert replay["idempotent_replay"] is True
    assert replay["execution_id"] == first["execution_id"]
    after = _ok(write_server, "object_get", {"ref": "Vehicle/V001"})["data"]["object"]
    assert after["properties"]["balance"] == 110


def test_rules_evidence_diagnostics_and_lineage(read_server, platform,
                                                 workspace_id):
    rule = platform.rules.create(
        workspace_id, "admin", "低余额", "Vehicle",
        condition={"field": "balance", "op": "lt", "value": 50},
        message="余额不足")
    platform.rules.publish(workspace_id, "admin", rule["id"])
    evidence = _ok(read_server, "evidence_get",
                   {"ref": "Vehicle/V002"})["data"]
    assert any(item["ruleId"] == rule["id"] and item["hit"] is True
               for item in evidence["evaluations"])
    assert evidence["rule_order"] == [rule["id"]]
    assert "recommendations" in evidence

    evaluated = _ok(read_server, "rules_evaluate", {
        "refs": ["Vehicle/V002"]})["data"]
    assert evaluated["violations"][0]["rule_id"] == rule["id"]
    assert evaluated["rule_order"] == [rule["id"]]
    recommended = _ok(read_server, "rules_recommend",
                      {"ref": "Vehicle/V002"})["data"]
    assert recommended["triggered_by"] == [rule["id"]]
    assert any(item["function"] == "Vehicle.recharge"
               for item in recommended["recommended_actions"])

    diagnostics = _ok(read_server, "diagnostics_get", {
        "window_seconds": 60})["data"]
    assert diagnostics["window_seconds"] == 60
    assert "query" in diagnostics and "rules" in diagnostics
    lineage = _ok(read_server, "lineage_get", {
        "kind": "property", "object_type": "Vehicle",
        "property": "balance"})["data"]
    assert lineage["sources"]
    missing, error = _call(read_server, "lineage_get", {"kind": "property"})
    assert error is True and missing["error"]["code"] == "validation"


def test_application_query_page_and_metric(read_server, platform):
    wid, aid = _app_with_pages(platform)
    server = build_server(platform=platform, workspace_id=wid,
                          actor="admin", enable_write=False)
    apps = _ok(server, "applications_list")["data"]
    assert apps[0]["id"] == aid and apps[0]["page_count"] == 2
    preview = _ok(server, "app_page_preview", {
        "app_id": aid, "page_id": "vehicles",
        "params": {"max_balance": 200}})["data"]
    assert {row["id"] for row in preview["components"][0]["objects"]} == {
        "V001", "V002"}
    platform.applications.add_query(
        wid, aid, "admin", "low_balance", object_type="Vehicle",
        filters={"balance__lt": 50})
    query = _ok(server, "app_query_run", {
        "app_id": aid, "alias": "low_balance"})["data"]
    assert [row["id"] for row in query["objects"]] == ["V002"]
    assert query["query"] == "low_balance"

    platform.business_metrics.create(
        wid, "admin", key="balance_sum", name="余额", object_type="Vehicle",
        aggregation="sum", field="balance", unit="CNY", precision=0,
        dimensions=[], time_field=None, window_seconds=None,
        null_handling="skip")
    metric = _ok(server, "metric_evaluate", {"key": "balance_sum"})["data"]
    assert metric["value"] == 120
    assert metric["version"] == 1
    assert metric["included_values"] == 2


def test_resources_and_prompts_are_read_only_methods(read_server):
    resources = asyncio.run(read_server.list_resources())
    uris = {str(item.uri) for item in resources}
    assert {"onto://workspace", "onto://workspace/ontology",
            "onto://workspace/applications",
            "onto://workspace/capabilities"} <= uris
    templates = asyncio.run(read_server.list_resource_templates())
    assert any(item.uriTemplate == "onto://workspace/ontology/{object_type}"
               for item in templates)
    workspace = _resource(read_server, "onto://workspace")
    assert workspace["ok"] is True and workspace["data"]["actor"] == "admin"
    vehicle = _resource(read_server,
                        "onto://workspace/ontology/Vehicle")
    assert vehicle["ok"] is True and vehicle["data"]["name"] == "Vehicle"
    bad = _resource(read_server, "onto://workspace/ontology/NoSuchType")
    assert bad["ok"] is False and bad["error"]["code"] == "not_found"

    prompts = asyncio.run(read_server.list_prompts())
    assert {item.name for item in prompts} >= {
        "investigate_object", "suggest_actions", "compare_metric",
        "explain_failure"}
    got = asyncio.run(read_server.get_prompt(
        "investigate_object", {"ref": "Vehicle/V002"}))
    text = got.messages[0].content.text
    assert "Vehicle/V002" in text and "evidence_get" in text
    assert "Do not invoke any capability" in text


def test_agent_run_without_model_explains_fallback(write_server):
    payload, error = _call(write_server, "agent_run", {"goal": "检查"})
    assert error is True
    assert payload["error"]["code"] == "validation"
    assert "no LLM provider configured" in payload["error"]["message"]
    assert "deterministic rule-pack templates" in payload["error"]["message"]


def test_agent_run_with_configured_model(write_server, platform):
    platform.configure_llm(EchoLLMProvider([
        '{"think": "答", "answer": "ST001 拥堵"}',
    ]))
    payload = _ok(write_server, "agent_run", {"goal": "检查拥堵"})
    assert payload["data"]["ok"] is True
    assert payload["data"]["answer"] == "ST001 拥堵"
    assert payload["data"]["tool_calls"]


def test_stdio_entrypoint_completes_a_real_mcp_handshake(tmp_path, request):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from onto_platform.bootstrap import PlatformConfig, build_platform
    from tests.conftest import seed_workspace

    db = str(tmp_path / "platform.db")
    platform = build_platform(PlatformConfig(store="sqlite", db_path=db))
    request.addfinalizer(platform.close)
    wid = seed_workspace(platform)

    async def scenario():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "onto_platform.interfaces.mcp", "--db", db,
                  "--workspace", wid, "--actor", "admin"],
            env=dict(os.environ),
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert len(tools.tools) == 26
                result = await session.call_tool("platform_describe", {})
                assert result.isError is False
                assert result.structuredContent["ok"] is True
                assert result.structuredContent["data"]["workspace"]["id"] == wid
                assert result.structuredContent["data"]["write_enabled"] is False

    asyncio.run(scenario())
