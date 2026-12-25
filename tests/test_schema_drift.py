"""M04.4 schema drift, dependency impact and recheck block resolution."""

from __future__ import annotations

import copy
import json

import pytest

from onto_platform.application.schema_drift import schema_drift_contract
from onto_platform.errors import GateError, ValidationError


def _source(platform, wid, rows):
    return platform.data.connect_source(
        wid, "admin", "订单源", "static",
        assets=[{"name": "orders", "config": {"rows": rows}}])


def _snapshot(platform, wid, source_id, rows, limit=20):
    source = platform.ctx.repo.get("datasource", wid, source_id)
    source["assets"]["orders"]["config"]["rows"] = copy.deepcopy(rows)
    platform.ctx.repo.put("datasource", wid, source_id, source)
    return platform.data.discover(wid, "admin", source_id, limit=limit)["snapshot_ref"]


def _add_dependencies(platform, wid, source_id):
    # A dependent projection and an unaffected projection.
    platform.ctx.repo.put("projection", wid, "proj_orders", {
        "id": "proj_orders", "workspace_id": wid, "name": "订单金额投影",
        "datasource_id": source_id, "object_mappings": [
            {"asset": "orders", "object_type": "Order", "id_field": "order_id",
             "fields": [{"source_field": "amount", "property": "amount"},
                        {"source_field": "status", "property": "status"}]}],
        "relation_mappings": [], "lifecycle": "draft"})
    platform.ctx.repo.put("projection", wid, "proj_status", {
        "id": "proj_status", "workspace_id": wid, "name": "订单状态投影",
        "datasource_id": source_id, "object_mappings": [
            {"asset": "orders", "object_type": "Order", "id_field": "order_id",
             "fields": [{"source_field": "status", "property": "status"}]}],
        "relation_mappings": [], "lifecycle": "draft"})
    base_spec = {"readers": ["admin"], "limit": 20,
                 "root": {"object_type": "Order", "source_id": source_id,
                          "asset": "orders", "id_field": "order_id"},
                 "joins": {}, "params": {}}
    amount_spec = copy.deepcopy(base_spec)
    amount_spec["root"]["fields"] = [{"source_field": "amount", "property": "amount"}]
    status_spec = copy.deepcopy(base_spec)
    status_spec["root"]["fields"] = [{"source_field": "status", "property": "status"}]
    platform.ctx.repo.put("read_plan", wid, "read_amount",
                          {"id": "read_amount", "workspace_id": wid, "app_id": "app1",
                           "alias": "orders_amount", "revision": "r1", "spec": amount_spec})
    platform.ctx.repo.put("read_plan", wid, "read_status",
                          {"id": "read_status", "workspace_id": wid, "app_id": "app1",
                           "alias": "orders_status", "revision": "r1", "spec": status_spec})
    platform.ctx.repo.put("metric", wid, "metric_amount", {
        "id": "metric_amount", "workspace_id": wid, "key": "sum_amount",
        "name": "订单金额合计", "object_type": "Order", "aggregation": "sum",
        "field": "amount", "dimensions": [], "time_field": None})
    platform.ctx.repo.put("metric", wid, "metric_status", {
        "id": "metric_status", "workspace_id": wid, "key": "count_status",
        "name": "订单状态计数", "object_type": "Order", "aggregation": "count",
        "field": "status", "dimensions": [], "time_field": None})
    platform.ctx.repo.put("rule", wid, "rule_amount", {
        "id": "rule_amount", "workspace_id": wid, "name": "大额订单规则",
        "object_type": "Order", "condition": {"field": "amount", "op": "gt", "value": 1000},
        "when": {}})
    platform.ctx.repo.put("rule", wid, "rule_status", {
        "id": "rule_status", "workspace_id": wid, "name": "状态规则",
        "object_type": "Order", "condition": {"field": "status", "op": "eq", "value": "paid"},
        "when": {}})
    platform.ctx.repo.put("application", wid, "app_amount", {
        "id": "app_amount", "workspace_id": wid, "name": "金额组件",
        "views": [{"id": "v1", "fields": ["amount"]}], "queries": {}})
    platform.ctx.repo.put("application", wid, "app_status", {
        "id": "app_status", "workspace_id": wid, "name": "状态组件",
        "views": [{"id": "v2", "fields": ["status"]}], "queries": {}})


def test_diff_removed_amount_marks_only_dependent_refs_and_blocks_publish(platform, workspace_id):
    assert schema_drift_contract()["schema"] == "onto.schema-drift/1"
    source = _source(platform, workspace_id, [
        {"order_id": "O1", "amount": 100, "status": "paid"},
        {"order_id": "O2", "amount": 250, "status": "open"}])
    before = _snapshot(platform, workspace_id, source["id"], [
        {"order_id": "O1", "amount": 100, "status": "paid"},
        {"order_id": "O2", "amount": 250, "status": "open"}])
    _add_dependencies(platform, workspace_id, source["id"])
    projection_before = copy.deepcopy(platform.ctx.repo.get("projection", workspace_id, "proj_orders"))
    after = _snapshot(platform, workspace_id, source["id"], [
        {"order_id": "O1", "status": "paid"}, {"order_id": "O2", "status": "open"}])
    report = platform.schema.diff(workspace_id, "admin", before, after)
    breaking = [item for item in report["breaking"] if item["kind"] == "column_removed"]
    assert breaking and breaking[0]["asset"] == "orders" and breaking[0]["field"] == "amount"
    refs = set(report["affected_refs"])
    assert {"projection:proj_orders", "read_plan:read_amount", "metric:metric_amount",
            "rule:rule_amount", "application:app_amount"} <= refs
    assert not {"projection:proj_status", "read_plan:read_status", "metric:metric_status",
                "rule:rule_status", "application:app_status"} & refs
    assert report["status"] == "blocked" and report["block_ref"] and report["remap_task_ref"]
    assert platform.schema.is_blocked(workspace_id, "admin", "projection:proj_orders")
    assert not platform.schema.is_blocked(workspace_id, "admin", "projection:proj_status")
    with pytest.raises(GateError, match="schema drift blocks"):
        platform.schema.assert_publish_allowed(workspace_id, "admin", "rule:rule_amount")
    platform.schema.assert_publish_allowed(workspace_id, "admin", "rule:rule_status")
    assert platform.ctx.repo.get("projection", workspace_id, "proj_orders") == projection_before
    assert platform.schema.blocks(workspace_id, "admin")[0]["affected_refs"] == report["affected_refs"]
    assert platform.schema.remap_tasks(workspace_id, "admin", "open")


def test_restore_field_then_recheck_resolves_block_and_keeps_history(platform, workspace_id):
    original = [{"order_id": "O1", "amount": 100, "status": "paid"}]
    source = _source(platform, workspace_id, original)
    before = _snapshot(platform, workspace_id, source["id"], original)
    after = _snapshot(platform, workspace_id, source["id"], [{"order_id": "O1", "status": "paid"}])
    diff = platform.schema.diff(workspace_id, "admin", before, after)
    assert diff["status"] == "blocked"
    restored_rows = [{"order_id": "O1", "amount": 100, "status": "paid"}]
    restored = _snapshot(platform, workspace_id, source["id"], restored_rows)
    recheck = platform.schema.recheck(workspace_id, "admin", diff["diff_ref"], restored)
    assert recheck["passed"] is True and recheck["breaking"] == []
    assert recheck["block"]["status"] == "resolved"
    assert recheck["remap_task"]["status"] == "resolved"
    assert not platform.schema.is_blocked(workspace_id, "admin", "projection:proj_orders")
    platform.schema.assert_publish_allowed(workspace_id, "admin", "rule:rule_amount")
    assert platform.schema.get(workspace_id, "admin", diff["diff_ref"])["status"] == "blocked"
    assert platform.ctx.repo.list("schema_recheck_report", workspace_id)
    assert platform.ctx.repo.list("schema_diff_report", workspace_id)


def test_diff_detects_type_narrowing_unit_change_and_nonbreaking_additions(platform, workspace_id):
    source = _source(platform, workspace_id, [{"id": 1, "amount": 1, "qty": 2}])
    before = _snapshot(platform, workspace_id, source["id"], [{"id": 1, "amount": 1, "qty": 2}])
    # Edit the immutable snapshot copy to simulate connector-declared narrowed
    # types/units while exercising the pure diff classification.
    row = platform.ctx.repo.get("source_snapshot", workspace_id, before)
    cols = {c["name"]: c for c in row["assets"][0]["columns"]}
    cols["amount"]["type"] = "number"
    cols["amount"]["unit"] = "CNY"
    cols["qty"]["type"] = "integer"
    cols["note"] = {"name": "note", "type": "string"}
    cols["status"] = {"name": "status", "type": "string", "nullable": True,
                      "enum": ["a", "b"]}
    row["assets"][0]["columns"].extend([cols["note"], cols["status"]])
    platform.ctx.repo.put("source_snapshot", workspace_id, before, row)
    after = "snapshot_after_types"
    platform.ctx.repo.put("source_snapshot", workspace_id, after, {
        "id": after, "snapshot_ref": after, "workspace_id": workspace_id,
        "connection_ref": source["id"], "assets": [{
            "name": "orders", "asset_id": row["assets"][0]["asset_id"],
            "columns": [
                {"name": "id", "type": "integer"},
                {"name": "amount", "type": "integer", "unit": "USD"},
                {"name": "qty", "type": "number"},
                {"name": "note", "type": "number"},
                {"name": "status", "type": "string", "nullable": False, "enum": ["a"]},
                {"name": "new_col", "type": "string"},
            ]}]})
    report = platform.schema.diff(workspace_id, "admin", before, after)
    kinds = {item["kind"] for item in report["breaking"]}
    assert {"type_narrowed", "type_changed", "unit_changed",
            "nullability_narrowed", "enum_narrowed"} <= kinds
    assert any(item["kind"] == "column_added" and item["field"] == "new_col"
               for item in report["added"])
    assert any(item["kind"] == "type_widened" and item["field"] == "qty"
               for item in report["added"])
    with pytest.raises(ValidationError):
        platform.schema.diff(workspace_id, "admin", before, before)


def test_schema_diff_http_contract_and_invalid_refs(platform, workspace_id, http_server):
    from conftest import http_get, http_post
    base, wid = http_server
    source = _source(platform, wid, [{"id": 1, "amount": 2}])
    before = _snapshot(platform, wid, source["id"], [{"id": 1, "amount": 2}])
    after = _snapshot(platform, wid, source["id"], [{"id": 1}])
    status, desc = http_get(base, f"/api/workspaces/{wid}/schema/describe?user=admin")
    assert status == 200 and desc["schema"] == "onto.schema-drift/1"
    status, report = http_post(base, f"/api/workspaces/{wid}/schema/diff?user=admin",
                               {"before_ref": before, "after_ref": after})
    assert status == 200 and report["breaking"]
    status, blocked = http_get(base, f"/api/workspaces/{wid}/schema/blocks?user=admin")
    assert status == 200 and blocked
    with pytest.raises(Exception):
        platform.schema.diff(workspace_id, "admin", "missing", after)
