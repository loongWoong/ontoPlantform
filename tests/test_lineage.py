"""R04: property/metric lineage is real, permission-aware and non-leaking."""

from __future__ import annotations

import json

from onto_platform.application.security.policy import default_policy_document
from tests.conftest import http_get, seed_workspace


def _publish_mask(platform, wid, field="balance"):
    platform.workspaces.add_member(wid, "bob", "viewer", "admin")
    document = default_policy_document()
    for rule in document["actionPolicies"]:
        if rule.get("action") == "object.read" and rule.get("resource") == "*":
            rule["fieldMasks"] = [{"field": field, "mask": "strip"}]
    platform.ctx.repo.put("membership", wid, "approver", {
        "workspace_id": wid, "user": "approver", "role": "owner"})
    created = platform.security.create_policy(wid, "admin", document=document)
    platform.security.validate_policy(wid, "admin", created["id"])
    platform.security.approve_policy(wid, "approver", created["id"])
    platform.security.publish_policy(wid, "approver", created["id"])


def test_property_lineage_traces_mapping_source_asset_run_and_metrics(platform):
    wid = seed_workspace(platform)
    platform.business_metrics.create(
        wid, "admin", "vehicle_balance_total", "车辆余额合计",
        "Vehicle", "sum", field="balance", unit="元", precision=2)
    lineage = platform.lineage.property_lineage(
        wid, "admin", "Vehicle", "balance")
    assert lineage["kind"] == "property"
    assert lineage["target"]["object_type"] == "Vehicle"
    assert lineage["target"]["property"] == "balance"
    assert lineage["masked"] is False
    assert [metric["key"] for metric in lineage["metrics"]] == [
        "vehicle_balance_total"]
    source, = lineage["sources"]
    assert source["projection_name"] == "主数据投影"
    assert source["datasource_name"] == "交易库"
    assert source["source_kind"] == "static"
    assert source["asset"] == "vehicles"
    assert source["id_field"] == "vid"
    assert source["fields"] == [
        {"source_field": "balance", "property": "balance", "masked": False}]
    assert source["last_run"]["status"] == "succeeded"
    assert lineage["read_time"]["source_read_at"] == source["last_run"]["finished_at"]
    assert lineage["read_time"]["metadata_read_at"]
    # Lineage metadata never copies actual business values.
    text = json.dumps(lineage, ensure_ascii=False)
    assert "鲁A12345" not in text and "鲁B67890" not in text
    assert "balance" in text
    assert "projection_id" in source and "datasource_id" in source


def test_metric_lineage_exposes_formula_conditions_window_and_used_field_mappings(platform):
    wid = seed_workspace(platform)
    platform.business_metrics.create(
        wid, "admin", "vehicle_balance_by_plate", "按车牌余额",
        "Vehicle", "sum", field="balance", unit="元", precision=2,
        dimensions=["plate"])
    plain = platform.business_metrics.evaluate(
        wid, "admin", "vehicle_balance_by_plate")
    lineage = platform.lineage.metric_lineage(
        wid, "admin", "vehicle_balance_by_plate")
    assert lineage["kind"] == "metric"
    assert lineage["target"]["key"] == "vehicle_balance_by_plate"
    assert lineage["target"]["version"] == 1
    assert lineage["evaluation"]["value"] == plain["value"]
    assert lineage["evaluation"]["formula"] == plain["formula"]
    assert lineage["evaluation"]["read_at"] == plain["read_at"]
    assert lineage["conditions"]["aggregation"] == "sum"
    assert lineage["conditions"]["field"] == "balance"
    assert lineage["conditions"]["dimensions"] == ["plate"]
    assert lineage["conditions"]["fields_used"] == ["balance", "plate"]
    source, = lineage["sources"]
    assert {field["property"] for field in source["fields"]} == {
        "balance", "plate"}
    assert lineage["read_time"]["computed_at"] == plain["computed_at"]
    assert lineage["read_time"]["read_at"] == plain["read_at"]


def test_masked_fields_are_flagged_and_metric_value_comes_from_masked_scope(platform):
    wid = seed_workspace(platform)
    platform.business_metrics.create(
        wid, "admin", "vehicle_balance_total", "车辆余额合计",
        "Vehicle", "sum", field="balance", unit="元", precision=2)
    _publish_mask(platform, wid)
    lineage = platform.lineage.property_lineage(
        wid, "bob", "Vehicle", "balance")
    assert lineage["masked"] is True
    assert lineage["masked_fields"] == ["balance"]
    assert lineage["sources"][0]["fields"][0]["masked"] is True
    metric = platform.lineage.metric_lineage(
        wid, "bob", "vehicle_balance_total")
    assert metric["masked"] is True
    # The evaluation is the already-filtered value, not an unmasked shortcut.
    assert metric["evaluation"]["value"] == 0.0
    assert "120" not in json.dumps(metric["evaluation"], ensure_ascii=False)


def test_lineage_http_routes(http_server, platform):
    base, wid = http_server
    status, body = http_get(
        base,
        f"/api/workspaces/{wid}/lineage/property"
        f"?object_type=Vehicle&property=balance&user=admin")
    assert status == 200
    assert body["kind"] == "property"
    assert body["sources"][0]["asset"] == "vehicles"
    platform.business_metrics.create(
        wid, "admin", "vehicle_balance_total", "车辆余额合计",
        "Vehicle", "sum", field="balance", unit="元", precision=2)
    status, body = http_get(
        base,
        f"/api/workspaces/{wid}/lineage/metric"
        f"?key=vehicle_balance_total&user=admin")
    assert status == 200
    assert body["kind"] == "metric"
    assert body["evaluation"]["value"] == 120.0
