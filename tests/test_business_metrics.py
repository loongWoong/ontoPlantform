"""R01: declarative business metrics, versioning and manual recomputation."""

from __future__ import annotations

import pytest

from conftest import http_call, http_get, http_post
from onto_platform.application.metric_usecases import MetricUseCases
from onto_platform.errors import (
    AccessDeniedError,
    ConcurrencyConflictError,
    NotFoundError,
    ValidationError,
)
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta


AT = "2026-01-01T10:10:00+00:00"


@pytest.fixture
def orders(platform):
    wid = platform.workspaces.create("指标样例", actor="admin")["id"]
    platform.ontologies.create(wid, "订单", actor="admin")
    platform.ontologies.upsert_object(
        wid, "admin", "Order",
        properties=[
            {"name": "region", "type": "string"},
            {"name": "amount", "type": "number"},
            {"name": "quantity", "type": "integer"},
            {"name": "ordered_at", "type": "datetime"},
        ],
    )
    platform.ontologies.publish(wid, "admin")
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=(
        ObjectUpsert(type="Order", id="O1", properties={
            "region": "north", "amount": 10, "quantity": 1,
            "ordered_at": "2026-01-01T10:00:00+00:00"}),
        ObjectUpsert(type="Order", id="O2", properties={
            "region": "north", "amount": 20, "quantity": 2,
            "ordered_at": "2026-01-01T10:05:00+00:00"}),
        ObjectUpsert(type="Order", id="O3", properties={
            "region": "south", "quantity": 1,
            "ordered_at": "2026-01-01T10:07:00+00:00"}),
        ObjectUpsert(type="Order", id="O4", properties={
            "region": "south", "amount": 30, "quantity": 4,
            "ordered_at": "2026-01-01T09:50:00+00:00"}),
        ObjectUpsert(type="Order", id="O5", properties={
            "amount": 40, "quantity": 5}),
    )))
    return wid


def make_metric(platform, wid, actor="admin", **overrides):
    options = dict(
        key="order_amount", name="订单金额", object_type="Order",
        aggregation="sum", field="amount", unit="CNY", precision=0,
        dimensions=["region"], time_field="ordered_at",
        window_seconds=600, null_handling="skip",
    )
    options.update(overrides)
    return platform.business_metrics.create(wid, actor, **options)


def test_manual_recompute_window_null_handling_and_dimensions(platform, orders):
    wid = orders
    metric = make_metric(platform, wid)
    assert metric["version"] == 1
    result = platform.business_metrics.evaluate(wid, "admin", "order_amount", at=AT)

    # Raw snapshot: O1(10)+O2(20)+O3(null) in window; O4 is outside, O5 has no time.
    assert result["rows_total"] == 5
    assert result["rows_considered"] == 3
    assert result["rows_excluded_window"] == 1
    assert result["rows_missing_time"] == 1
    assert result["null_values"] == 1
    assert result["included_values"] == 2
    assert result["value"] == 30
    assert result["formula"] == (
        "sum(Order.amount) group by region where ordered_at in last 600s")
    assert result["unit"] == "CNY"
    assert result["window"]["start"] == "2026-01-01T10:00:00+00:00"
    assert result["window"]["inclusive_end"] is True
    north = next(group for group in result["groups"]
                 if group["group"] == {"region": "north"})
    south = next(group for group in result["groups"]
                 if group["group"] == {"region": "south"})
    assert north["value"] == 30 and north["rows"] == 2
    assert south["value"] == 0 and south["null_values"] == 1

    avg = make_metric(platform, wid, key="avg_amount", name="平均金额",
                      aggregation="avg", precision=1, dimensions=[])
    skipped = platform.business_metrics.evaluate(wid, "admin", "avg_amount", at=AT)
    assert skipped["value"] == 15.0 and skipped["included_values"] == 2
    zero = platform.business_metrics.update(
        wid, "admin", "avg_amount", {"null_handling": "zero"})
    assert zero["version"] == 2
    replaced = platform.business_metrics.evaluate(wid, "admin", "avg_amount", at=AT)
    assert replaced["value"] == 10.0
    assert replaced["value"] != skipped["value"] and replaced["null_values"] == 1


def test_count_and_dimension_missing_group_without_window(platform, orders):
    wid = orders
    make_metric(platform, wid, key="order_count", name="订单数",
                aggregation="count", field=None, precision=0,
                dimensions=["region"], time_field=None, window_seconds=None,
                null_handling="skip")
    result = platform.business_metrics.evaluate(wid, "admin", "order_count")
    assert result["value"] == 5
    groups = {tuple(sorted(g["group"].items())): g["value"] for g in result["groups"]}
    assert groups == {
        (("region", "north"),): 2,
        (("region", "south"),): 2,
        (("region", None),): 1,
    }
    assert result["window"] is None
    assert result["rows_total"] == result["rows_considered"] == 5


def test_versions_are_immutable_and_validation_does_not_overwrite(platform, orders):
    wid = orders
    first = make_metric(platform, wid)
    updated = platform.business_metrics.update(
        wid, "admin", "order_amount", {"precision": 1},
        expected_version=1)
    assert updated["version"] == 2 and updated["precision"] == 1
    assert platform.business_metrics.get(wid, "admin", "order_amount",
                                         version=1)["precision"] == 0
    history = platform.business_metrics.versions(wid, "admin", "order_amount")
    assert [row["version"] for row in history] == [1, 2]
    assert platform.business_metrics.evaluate(
        wid, "admin", "order_amount", at=AT)["value"] == 30.0
    assert platform.business_metrics.evaluate(
        wid, "admin", "order_amount", version=1, at=AT)["value"] == 30
    assert len(platform.business_metrics.list(wid, "admin")) == 1

    with pytest.raises(ValidationError):
        platform.business_metrics.update(
            wid, "admin", "order_amount", {"field": "region"})
    with pytest.raises(ConcurrencyConflictError):
        platform.business_metrics.update(
            wid, "admin", "order_amount", {"precision": 3}, expected_version=1)
    assert platform.business_metrics.get(
        wid, "admin", "order_amount")["version"] == 2
    with pytest.raises(NotFoundError):
        platform.business_metrics.get(wid, "admin", "order_amount", version=99)


@pytest.mark.parametrize(("overrides", "fragment"), [
    ({"aggregation": "median"}, "aggregation"),
    ({"aggregation": "sum", "field": "region"}, "number or integer"),
    ({"aggregation": "count", "field": "amount"}, "must not declare a field"),
    ({"aggregation": "count", "null_handling": "zero"}, "does not accept null_handling"),
    ({"field": "missing"}, "not a property"),
    ({"dimensions": ["missing"]}, "dimension"),
    ({"dimensions": ["region", "region"]}, "duplicate dimension"),
    ({"time_field": "region"}, "datetime or date"),
    ({"window_seconds": 60, "time_field": None}, "requires time_field"),
    ({"time_field": "ordered_at", "window_seconds": None}, "requires window_seconds"),
    ({"window_seconds": 0}, "positive integer"),
    ({"precision": True}, "precision"),
    ({"precision": 13}, "precision"),
    ({"null_handling": "drop"}, "null_handling"),
])
def test_invalid_definitions_are_rejected(platform, orders, overrides, fragment):
    with pytest.raises(ValidationError, match=fragment):
        make_metric(platform, orders, **overrides)


def test_metric_permissions_and_audit(platform, orders):
    wid = orders
    platform.workspaces.add_member(wid, "reader", "viewer", "admin")
    with pytest.raises(AccessDeniedError):
        make_metric(platform, wid, actor="reader", key="reader_try")
    make_metric(platform, wid)
    assert platform.business_metrics.evaluate(
        wid, "reader", "order_amount", at=AT)["value"] == 30
    with pytest.raises(AccessDeniedError):
        platform.business_metrics.update(
            wid, "reader", "order_amount", {"precision": 2})
    actions = [entry["action"] for entry in platform.ctx.audit.list(wid, limit=200)]
    assert "metric.create" in actions and "metric.evaluate" in actions


def test_http_create_list_get_evaluate_and_patch(http_server):
    base, wid = http_server
    status, created = http_post(base, f"/api/workspaces/{wid}/business-metrics", {
        "key": "vehicle_balance", "name": "车辆余额合计",
        "object_type": "Vehicle", "aggregation": "sum", "field": "balance",
        "unit": "元", "precision": 2, "dimensions": [],
    })
    assert status == 200 and created["version"] == 1, created
    status, body = http_get(base, f"/api/workspaces/{wid}/business-metrics")
    assert status == 200 and body["metrics"][0]["key"] == "vehicle_balance"
    status, body = http_get(
        base, f"/api/workspaces/{wid}/business-metrics/vehicle_balance")
    assert status == 200 and body["version"] == 1
    status, body = http_post(
        base, f"/api/workspaces/{wid}/business-metrics/vehicle_balance/evaluate",
        {"at": "2026-12-24T10:00:00+00:00"})
    assert status == 200 and body["value"] == 120.0

    status, _headers, updated = http_call(
        "PATCH", base,
        f"/api/workspaces/{wid}/business-metrics/vehicle_balance",
        {"precision": 0, "expected_version": 1})
    assert status == 200 and updated["version"] == 2
    status, _headers, history = http_call(
        "GET", base,
        f"/api/workspaces/{wid}/business-metrics/vehicle_balance/versions")
    assert status == 200
    assert [row["version"] for row in history["versions"]] == [1, 2]
