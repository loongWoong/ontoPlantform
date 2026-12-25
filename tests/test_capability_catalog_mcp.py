"""MCP discovery/guard contract for the capability catalogue domain."""
from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("mcp.server.fastmcp")

from onto_platform.interfaces.mcp import build_server  # noqa: E402


def _call(server, tool: str, args: dict | None = None):
    result = asyncio.run(server.call_tool(tool, args or {}))
    return result.structuredContent, bool(result.isError)


def _entry() -> dict:
    return {
        "id": "object_type.create", "version": "1.0", "name": "创建对象类型",
        "description": "增加一个对象类型草稿。",
        "counterexamples": ["不能发布后直接覆盖。"], "preconditions": ["有草稿"],
        "permission": "ontology.edit", "risk": "R2",
        "input_schema": {"type": "object", "properties": {"name": {"type": "string"}},
                         "required": ["name"]},
        "output_schema": {"type": "object", "properties": {"draft_ref": {"type": "string"}}},
        "examples": [{"input": {"name": "Vehicle"}, "output": {"draft_ref": "d:1"}}],
        "errors": [{"code": "VALIDATION_ERROR", "message": "名称为空"}],
        "idempotency": "none", "verification": "读取草稿确认。",
    }


def test_catalog_domain_is_discoverable_and_publish_requires_confirmation(platform, workspace_id):
    server = build_server(platform=platform, workspace_id=workspace_id,
                          actor="admin", enable_write=True)
    payload, error = _call(server, "platform_schema")
    assert error is False
    domains = payload["data"]["domains"]
    catalog = domains["capability_catalog"]
    assert {"list", "get", "describe", "versions"} <= set(catalog["read_actions"])
    assert "publish" in catalog["write_actions"]

    denied, error = _call(server, "platform_manage", {
        "domain": "capability_catalog", "action": "publish",
        "payload": {"entries": [_entry()], "base_version": ""}})
    assert error is True
    assert denied["error"]["code"] == "confirmation_required"
    assert platform.capability_catalog.get(workspace_id, "admin")["catalog_version"] is None

    published, error = _call(server, "platform_manage", {
        "domain": "capability_catalog", "action": "publish",
        "payload": {"entries": [_entry()], "base_version": ""},
        "confirm": True, "idempotency_key": "catalog-mcp-1"})
    assert error is False
    assert published["ok"] is True
    assert published["data"]["catalog_version"] == "1"

    current, error = _call(server, "platform_read", {
        "domain": "capability_catalog", "action": "get"})
    assert error is False
    assert current["data"]["entry_count"] == 1
