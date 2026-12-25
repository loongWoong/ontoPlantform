"""M06.3 metric computation, goals, completeness and authorized drilldown."""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal

import pytest

from onto_platform.application.metric_analytics import metric_compute_contract
from onto_platform.errors import ValidationError
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta


def _world(platform):
    wid = platform.workspaces.create("指标计算", actor="admin")["id"]
    platform.ontologies.create(wid, "销售", "admin")
    platform.ontologies.upsert_object(
        wid, "admin", "Sale", properties=[
            {"name": "sale_id", "type": "string", "required": True},
            {"name": "code", "type": "string"},
            {"name": "site", "type": "string"},
            {"name": "amount", "type": "number"},
            {"name": "attempts", "type": "number"},
            {"name": "seen_at", "type": "datetime"}], identity=["sale_id"])
    platform.ontologies.publish(wid, "admin")
    objects = [
        ("SALE1", {"sale_id": "SALE1", "code": "D1", "site": "S1", "amount": 12345,
                   "attempts": 2, "seen_at": "2026-12-01T10:00:00+08:00"}),
        ("SALE2", {"sale_id": "SALE2", "code": "D1", "site": "S1", "amount": 12345,
                   "attempts": 2, "seen_at": "2026-12-02T10:00:00+08:00"}),
        ("SALE3", {"sale_id": "SALE3", "code": "D2", "site": "S2", "amount": 5005,
                   "attempts": 0, "seen_at": "2026-12-02T12:00:00+08:00"}),
        ("SALE4", {"sale_id": "SALE4", "code": "OUT", "site": "S1", "amount": 999,
                   "attempts": 1, "seen_at": "2025-01-01T00:00:00+08:00"}),
    ]
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=[
        ObjectUpsert(type="Sale", id=ident, properties=props)
        for ident, props in objects]))
    metric = platform.business_metrics.create(
        wid, "admin", "sales_amount", "销售额", "Sale", "sum", field="amount",
        unit="元", precision=2, dimensions=["site"], time_field="seen_at",
        window_seconds=10**9)
    return wid, metric


def _configure(platform, wid, metric, **changes):
    config = {"dimensions": ["site"], "granularity": "total", "dedupe_key": ["code"],
              "unit": "元", "source_unit": "分", "conversion_factor": "0.01",
              "timezone": "Asia/Shanghai", "missing_policy": "mark_incomplete",
              "expected_dimensions": {"site": ["S1", "S2", "S3"]}}
    config.update(changes)
    return platform.metric.configure(wid, "admin", metric["key"], metric["version"], config=config)


WINDOW = {"start": "2026-12-01T00:00:00+08:00", "end": "2026-12-03T00:00:00+08:00"}


def test_compute_exact_decimal_unit_once_dedupe_missing_scope_and_drilldown(platform):
    assert metric_compute_contract()["schema"] == "onto.metric-compute/1"
    wid, metric = _world(platform)
    _configure(platform, wid, metric)
    result = platform.metric.compute(wid, "admin", f"sales_amount@v{metric['version']}",
                                     WINDOW, ["site"])
    assert result["unit"] == "元" and result["precision"] == 2
    values = {row["dimensions"]["site"]: row for row in result["values"]}
    assert values["S1"]["value"] == 123.45 and values["S1"]["value_exact"] == "123.45"
    assert values["S2"]["value"] == 50.05 and values["S2"]["value_exact"] == "50.05"
    assert values["S3"]["value"] is None and values["S3"]["status"] == "missing"
    assert values["S3"]["missing"] is True
    # D1 twice in runtime deduplicated by code; OUT excluded by window.
    assert result["overall"]["value"] == 173.5
    assert result["overall"]["value_exact"] == "173.50"
    completeness = result["completeness"]
    assert completeness["complete"] is False
    assert completeness["expected_groups"] == 3 and completeness["observed_groups"] == 2
    assert completeness["missing_groups"] == [{"site": "S3"}]
    assert completeness["duplicates_removed"] == 1
    assert completeness["rows_excluded_window"] == 1
    assert completeness["missing_policy"] == "mark_incomplete"
    assert "convert 分->元 x0.01 once" in result["formula"]
    assert "group by site" in result["formula"]
    assert result["watermark"]["max"].startswith("2026-12-02T04:00:00")
    assert "S1" in values and "S2" in values
    drill = platform.metric.drilldown(wid, "admin", result["result_ref"], 0)
    assert drill["result_ref"] == result["result_ref"] and drill["authorized"] is True
    assert len(drill["rows"]) == 1
    assert drill["rows"][0]["properties"]["code"] == "D1"
    with pytest.raises(ValidationError):
        platform.metric.configure(wid, "admin", metric["key"], metric["version"],
                                  config={"dimensions": ["missing"]})
    with pytest.raises(ValidationError):
        platform.metric.configure(wid, "admin", metric["key"], metric["version"],
                                  config={"timezone": "Not/AZone"})


def test_zero_denominator_is_not_computable_and_goal_not_announced_when_scope_incomplete(platform):
    wid, metric = _world(platform)
    _configure(platform, wid, metric)
    goal = platform.metric.create_goal(
        wid, "admin", "销售额目标", f"sales_amount@v{metric['version']}", target=100,
        period=WINDOW, direction="higher_is_better", tolerance=0)
    result = platform.metric.compute(wid, "admin", metric["key"], WINDOW, ["site"], goal["goal_ref"])
    assert result["goal"]["target"] == 100
    assert result["goal"]["actual"] == 173.5
    assert result["goal"]["met"] is False
    assert result["goal"]["announced"] is False
    assert result["goal"]["status"] == "incomplete"
    assert result["goal"]["period"] == WINDOW
    assert result["goal"]["gap"] is None
    _configure(platform, wid, metric, missing_policy="fail")
    with pytest.raises(ValidationError, match="missing_policy=fail"):
        platform.metric.compute(wid, "admin", metric["key"], WINDOW, ["site"])
    # Now denominator field is attempted; S2 has zero denominator.
    _configure(platform, wid, metric, denominator_field="attempts",
               expected_dimensions={"site": ["S1", "S2"]})
    ratio = platform.metric.compute(wid, "admin", metric["key"], WINDOW, ["site"])
    values = {row["dimensions"]["site"]: row for row in ratio["values"]}
    assert values["S2"]["denominator"] == "0"
    assert values["S2"]["value"] is None
    assert values["S2"]["status"] == "not_computable"
    assert values["S2"]["computable"] is False
    assert any(row["status"] == "not_computable" for row in ratio["values"])
    assert ratio["overall"]["computable"] is True
    assert ratio["completeness"]["complete"] is True


def test_metric_http_configure_goal_compute_and_drilldown(platform, http_server):
    from conftest import http_post
    wid, metric = _world(platform)
    base, _ = http_server
    status, config = http_post(base, f"/api/workspaces/{wid}/metric/configure?user=admin", {
        "metric_key": "sales_amount", "version": metric["version"],
        "dimensions": ["site"], "dedupe_key": ["code"], "unit": "元",
        "source_unit": "分", "timezone": "Asia/Shanghai",
        "expected_dimensions": {"site": ["S1", "S2", "S3"]}})
    assert status == 200, config
    status, goal = http_post(base, f"/api/workspaces/{wid}/metric/goals?user=admin", {
        "name": "目标", "metric_version": "sales_amount@v1", "target": 100,
        "period": WINDOW})
    assert status == 200, goal
    status, result = http_post(base, f"/api/workspaces/{wid}/metric/compute?user=admin", {
        "metric_version": "sales_amount@v1", "window": WINDOW,
        "dimensions": ["site"], "goal_ref": goal["goal_ref"]})
    assert status == 200, result
    assert result["overall"]["value"] == 173.5
    assert result["goal"]["status"] == "incomplete"
    status, drill = http_post(base, f"/api/workspaces/{wid}/metric/drilldown?user=admin", {
        "result_ref": result["result_ref"], "group_index": 0})
    assert status == 200 and drill["authorized"] is True
