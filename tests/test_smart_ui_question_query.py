"""V03: parsed time/filter/group/metric/sort reach the real table query."""

from onto_platform.interfaces.smart_ui import compile_smart_ui
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta
from onto_platform.application.smartui.views.table import table_match
from datetime import datetime, timedelta, timezone


def _orders(platform):
    wid = platform.workspaces.create("订单智能视图", actor="admin")["id"]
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


def _compile(platform, wid, question):
    return compile_smart_ui(platform, wid, "admin", question, ["viewer"])


def test_filter_table_excludes_missing_values_and_uses_real_rows(platform):
    wid = _orders(platform)
    result = _compile(platform, wid, "金额低于 25 的订单，用表格展示")
    compiled = result["compiled"]
    query = compiled["artifacts"]["questionQuery"]
    assert query["applied"] is True
    assert query["component"] == "DataTable"
    assert query["options"]["chartType"] == "table"
    assert query["options"]["filters"] == [
        {"field": "amount", "op": "lt", "value": 25.0}]
    assert "DataTable(" in compiled["program"]

    table = result["bundle"]["viewPayloads"]["view_statistics"]["rows"][0]["table"]
    assert table["total"] == 2
    assert [row["region"] for row in table["rows"]] == ["north", "north"]
    # O3 has no amount and must not be included by a numeric < filter.
    assert all(row["region"] != "south" for row in table["rows"])


def test_time_filter_group_metric_sort_and_limit_all_reach_the_query(platform):
    wid = _orders(platform)
    question = (
        "2026-01-01 至 2026-01-01 金额大于 15 的订单，"
        "按 region 对比订单金额合计，按金额从高到低排序，前 1 条，用表格展示"
    )
    result = _compile(platform, wid, question)
    compiled = result["compiled"]
    interpretation = result["interpretation"]
    assert interpretation["time"]["field"] == "ordered_at"
    assert interpretation["group_by"] == "region"
    assert interpretation["sort"] == {"field": "amount", "direction": "desc"}
    assert interpretation["limit"] == 1
    assert interpretation["display"] == "table"
    assert interpretation["metric"]["field"] == "amount"
    assert interpretation["metric"]["aggregation"] == "sum"

    options = compiled["artifacts"]["questionQuery"]["options"]
    assert options["groupBy"] == "region"
    assert options["metric"] == {"field": "amount", "agg": "sum"}
    assert options["sort"] == {"field": "amount", "direction": "desc"}
    assert options["limit"] == 1
    assert options["filters"] == [
        {"field": "amount", "op": "gt", "value": 15.0},
        {"field": "ordered_at", "op": "gte", "value": "2026-01-01"},
        {"field": "ordered_at", "op": "lt", "value": "2026-01-02"},
    ]

    table = result["bundle"]["viewPayloads"]["view_statistics"]["rows"][0]["table"]
    assert table["columns"] == ["region", "__value"]
    assert table["columnLabels"]["__value"] == "金额合计"
    assert table["total"] == 2
    assert table["rows"] == [{"region": "south", "__value": "30.00"}]


def test_group_comparison_defaults_to_metric_ranking(platform):
    wid = _orders(platform)
    result = _compile(platform, wid, "按 region 对比订单金额")
    options = result["compiled"]["artifacts"]["questionQuery"]["options"]
    assert options["groupBy"] == "region"
    assert options["metric"] == {"field": "amount", "agg": "sum"}
    assert options["sort"] == {"field": "value", "direction": "desc"}
    table = result["bundle"]["viewPayloads"]["view_statistics"]["rows"][0]["table"]
    assert table["total"] == 3
    assert table["rows"][0] == {"region": "—", "__value": "40.00"}
    by_region = {row["region"]: row["__value"] for row in table["rows"]}
    assert by_region["north"] == "30.00"
    assert by_region["south"] == "30.00"


def test_unapplied_time_condition_is_explicit_not_silently_ignored(platform, workspace_id):
    result = compile_smart_ui(
        platform, workspace_id, "admin", "近七天余额低于 50 的车辆", ["viewer"])
    interpretation = result["interpretation"]
    assert interpretation["time"]["unapplied"] == "目标对象没有时间属性"
    assert [item["field"] for item in interpretation["filters"]] == ["balance"]
    assert result["compiled"] is None
    assert result["clarification"][0]["kind"] == "time"
    assert "补充时间字段" in result["error"]
    assert "近七天余额低于 50" not in result["error"]


def test_trend_question_keeps_chart_and_does_not_claim_a_table_query(platform):
    wid = _orders(platform)
    result = _compile(platform, wid, "查看订单金额趋势")
    compiled = result["compiled"]
    assert compiled["artifacts"]["intent"]["goal"] == "trend"
    assert compiled["artifacts"]["questionQuery"] == {}
    assert "DataTable(" not in compiled["program"]
    statistics_view = next(view for view in compiled["viewMap"]
                           if view["perspective"] == "statistics")
    assert statistics_view["component"] == "StatisticChart"


def test_relative_seconds_filter_used_by_rolling_window():
    recent = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    assert table_match(recent, "gte", "-604800s")
    assert not table_match(old, "gte", "-604800s")
