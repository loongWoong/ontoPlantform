"""Contract tests for the next-version capability catalogue (next-ai M01.2)."""
from __future__ import annotations

from copy import deepcopy

import pytest

from onto_platform.application.capability_catalog import catalog_contract
from onto_platform.errors import ConcurrencyConflictError, ValidationError


def entry(capability_id: str = "object_type.create", **overrides) -> dict:
    value = {
        "id": capability_id,
        "version": "1.0",
        "name": "创建对象类型草稿",
        "description": "在当前本体草稿中增加一个对象类型。",
        "counterexamples": ["不能在已发布版本上直接改定义。"],
        "preconditions": ["工作空间存在本体草稿"],
        "permission": "ontology.edit",
        "risk": "R2",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string"},
            },
            "required": ["name"],
        },
        "output_schema": {
            "type": "object",
            "properties": {"draft_ref": {"type": "string"}},
            "required": ["draft_ref"],
        },
        "examples": [{"input": {"name": "Vehicle"}, "output": {"draft_ref": "draft:1"}}],
        "errors": [{"code": "VALIDATION_ERROR", "message": "名称为空", "retryable": False}],
        "idempotency": "none",
        "verification": "读取草稿确认对象类型已写入。",
    }
    value.update(overrides)
    return value


def test_catalog_contract_publishes_all_required_fields():
    contract = catalog_contract()
    assert contract["schema"] == "onto.capability-catalog/1"
    assert contract["risk_levels"] == ["R0", "R1", "R2", "R3", "R4", "R5"]
    assert "counterexamples" in contract["required_entry_fields"]
    assert "examples" in contract["required_entry_fields"]
    assert "errors" in contract["required_entry_fields"]
    assert "verification" in contract["required_entry_fields"]


def test_publish_is_whole_batch_atomic_and_history_is_readable(platform, workspace_id):
    catalog = platform.capability_catalog
    assert catalog.get(workspace_id, "admin")["catalog_version"] is None

    first = catalog.publish(workspace_id, "admin", [entry()], base_version="")
    assert first["catalog_version"] == "1"
    assert first["entry_count"] == 1
    assert first["entry_ids"] == ["object_type.create"]

    current = catalog.get(workspace_id, "admin")
    assert current["catalog_version"] == "1"
    assert current["entries"][0]["id"] == "object_type.create"
    described = catalog.describe(workspace_id, "admin", "object_type.create")
    assert described["capability"]["risk"] == "R2"
    assert described["views"]["form"]["fields"][0]["name"] == "name"
    assert described["views"]["form"]["fields"][0]["required"] is True
    assert described["views"]["tool_summary"]["name"] == "object_type.create"
    assert described["views"]["examples"] == described["capability"]["examples"]

    second = catalog.publish(
        workspace_id, "admin", [entry(), entry("object.get", permission=["workspace.read"])],
        base_version="1")
    assert second["catalog_version"] == "2"
    assert catalog.get(workspace_id, "admin")["entry_count"] == 2
    old = catalog.get(workspace_id, "admin", version="1")
    assert [row["id"] for row in old["entries"]] == ["object_type.create"]
    assert [row["catalog_version"] for row in catalog.versions(workspace_id, "admin")] == ["1", "2"]


def test_duplicate_ids_and_invalid_references_leave_current_catalog_untouched(platform, workspace_id):
    catalog = platform.capability_catalog
    catalog.publish(workspace_id, "admin", [entry()], base_version="")

    with pytest.raises(ValidationError, match="duplicate capability id"):
        catalog.publish(workspace_id, "admin",
                        [entry(), entry()], base_version="1")
    with pytest.raises(ValidationError, match="unknown dependency"):
        catalog.publish(workspace_id, "admin",
                        [entry(dependencies=["missing.capability"])],
                        base_version="1")
    with pytest.raises(ValidationError, match="alias .* already a capability id"):
        catalog.publish(workspace_id, "admin",
                        [entry(), entry("other", aliases=["object_type.create"])],
                        base_version="1")
    assert catalog.get(workspace_id, "admin")["catalog_version"] == "1"


def test_destructive_rename_requires_alias_and_alias_resolves_with_deprecation(platform, workspace_id):
    catalog = platform.capability_catalog
    catalog.publish(workspace_id, "admin", [entry()], base_version="")

    renamed = entry("object_type.create.v2")
    with pytest.raises(ValidationError, match="breaking rename or removal without an alias"):
        catalog.publish(workspace_id, "admin", [renamed], base_version="1")

    renamed_alias = entry("object_type.create.v2", aliases=["object_type.create"])
    published = catalog.publish(workspace_id, "admin", [renamed_alias], base_version="1")
    assert published["catalog_version"] == "2"
    resolved = catalog.describe(workspace_id, "admin", "object_type.create")
    assert resolved["resolved_id"] == "object_type.create.v2"
    assert resolved["deprecated_alias"] == "object_type.create"
    assert "已弃用" in resolved["warning"]
    # Removing the kept alias would break an old client again.
    with pytest.raises(ValidationError, match="deprecated alias"):
        catalog.publish(workspace_id, "admin", [entry("object_type.create.v2")],
                        base_version="2")


def test_stale_or_missing_base_version_is_rejected(platform, workspace_id):
    catalog = platform.capability_catalog
    catalog.publish(workspace_id, "admin", [entry()], base_version="")
    with pytest.raises(ConcurrencyConflictError, match="base_version is stale"):
        catalog.publish(workspace_id, "admin", [entry()], base_version="0")
    with pytest.raises(ValidationError, match="base_version is required"):
        catalog.publish(workspace_id, "admin", [entry()], base_version=None)
    assert catalog.get(workspace_id, "admin")["catalog_version"] == "1"


def test_viewer_can_read_but_not_publish(platform, workspace_id):
    platform.workspaces.add_member(workspace_id, "reader", "viewer", actor="admin")
    catalog = platform.capability_catalog
    catalog.publish(workspace_id, "admin", [entry()], base_version="")
    assert catalog.get(workspace_id, "reader")["catalog_version"] == "1"
    with pytest.raises(Exception):
        catalog.publish(workspace_id, "reader", [entry()], base_version="1")


def test_http_catalog_routes(http_server):
    base, wid = http_server
    from tests.conftest import http_get, http_post

    status, current = http_get(base, f"/api/workspaces/{wid}/capability-catalog?user=admin")
    assert status == 200 and current["catalog_version"] is None
    status, published = http_post(
        base, f"/api/workspaces/{wid}/capability-catalog/publish?user=admin",
        {"entries": [entry()], "base_version": ""})
    assert status == 200 and published["catalog_version"] == "1"
    status, current = http_get(base, f"/api/workspaces/{wid}/capability-catalog?user=admin")
    assert status == 200 and current["entry_count"] == 1
    status, described = http_get(
        base, f"/api/workspaces/{wid}/capability-catalog/describe/object_type.create?user=admin")
    assert status == 200 and described["resolved_id"] == "object_type.create"
