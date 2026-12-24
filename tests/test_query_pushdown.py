"""Q03: source-side sort, offset paging and aggregate pushdown."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from examples.highway_settlement.zero_etl import PARAMS, setup
from onto_platform.errors import ValidationError


def _params():
    return {"start": PARAMS["start"], "end": PARAMS["end"]}


def _bind(platform, wid, aid, spec, alias, *, root=None, limit=20,
          sort=None, aggregate=None):
    platform.applications.add_query(
        wid, aid, "admin", alias, "PassRecord")
    plan = dict(root=root or spec["root"], readers=["admin"],
                params={"start": "ts__gte", "end": "ts__lt"},
                window=spec["window"], joins={}, limit=limit)
    if sort is not None:
        plan["sort"] = sort
    if aggregate is not None:
        plan["aggregate"] = aggregate
    platform.applications.read_plans.configure(wid, aid, "admin", alias, plan)
    return plan


def test_root_sort_is_pushed_down_and_metadata_is_visible(platform, tmp_path):
    wid, aid, spec = setup(platform, tmp_path)
    _bind(platform, wid, aid, spec, "sorted_passes", limit=3,
          sort={"by": "fee", "direction": "desc"})
    result = platform.applications.run_query(
        wid, aid, "admin", "sorted_passes", params=_params())
    fees = [obj["properties"]["fee"] for obj in result["objects"]]
    assert len(fees) == 3 and fees == sorted(fees, reverse=True)
    step = result["meta"]["steps"][0]
    assert step["order_by"] == "fee"
    assert step["sort_direction"] == "desc"
    assert step["truncated"] is True
    assert step["pushdown"]["sort"]["location"] == "source"
    assert step["pushdown"]["sort"]["direction"] == "desc"
    assert result["meta"]["plan"]["sort"] == {
        "by": "fee", "direction": "desc"}
    assert result["meta"]["complete"] is False
    # A non-identity sort cannot reuse the identity keyset cursor.
    assert result["meta"]["next_cursor"] is None
    with pytest.raises(ValidationError, match="cursor pagination requires"):
        platform.applications.run_query(
            wid, aid, "admin", "sorted_passes", params=_params(),
            cursor="P001")


def test_aggregate_grouped_metrics_are_pushed_down_to_sqlite(platform, tmp_path):
    wid, aid, spec = setup(platform, tmp_path)
    _bind(platform, wid, aid, spec, "pass_stats", limit=20,
          sort={"by": "total_fee", "direction": "desc"},
          aggregate={
              "group_by": ["plate"],
              "metrics": [
                  {"as": "row_count", "op": "count"},
                  {"as": "total_fee", "op": "sum", "field": "fee"},
                  {"as": "avg_fee", "op": "avg", "field": "fee"},
              ],
          })
    result = platform.applications.run_query(
        wid, aid, "admin", "pass_stats", params=_params())
    aggregate = result["meta"]["aggregate"]
    rows = aggregate["rows"]
    assert [row["total_fee"] for row in rows] == sorted(
        [row["total_fee"] for row in rows], reverse=True)
    assert sum(row["row_count"] for row in rows) == 8
    top = rows[0]
    assert top["plate"] == "鲁A12345"
    assert top["row_count"] == 2 and top["total_fee"] == 91.5
    assert top["avg_fee"] == 45.75
    assert result["objects"] == [] and result["expand"] == []
    step = result["meta"]["steps"][0]
    assert step["operation"] == "aggregate"
    assert step["group_by"] == ["plate"]
    assert step["pushdown"]["aggregate"]["location"] == "source"
    assert step["pushdown"]["filter"]["location"] == "source"
    assert step["pushdown"]["pagination"]["mode"] == "offset"
    assert result["meta"]["plan"]["mode"] == "aggregate"
    assert "sum(fee) as total_fee" in result["meta"]["plan"]["expression"]
    # Read-only external aggregate never materializes PassRecord state.
    assert platform.ctx.gateway_for(wid).find_objects("PassRecord") == []


def test_aggregate_limit_offset_and_truncation(platform, tmp_path):
    wid, aid, spec = setup(platform, tmp_path)
    metrics = [{"as": "row_count", "op": "count"},
               {"as": "total_fee", "op": "sum", "field": "fee"}]
    aggregate = {"group_by": ["plate"], "metrics": metrics}
    _bind(platform, wid, aid, spec, "page_stats", limit=2,
          sort={"by": "total_fee", "direction": "desc"},
          aggregate=aggregate)
    first = platform.applications.run_query(
        wid, aid, "admin", "page_stats", params=_params())
    assert len(first["meta"]["aggregate"]["rows"]) == 2
    assert first["meta"]["complete"] is False
    assert first["meta"]["steps"][0]["truncated"] is True
    assert first["meta"]["aggregate"]["offset"] == 0
    assert [row["plate"] for row in first["meta"]["aggregate"]["rows"]] == [
        "鲁A12345", "鲁C·00001"]

    next_plan = _bind(platform, wid, aid, spec, "page_stats", limit=2,
                      sort={"by": "total_fee", "direction": "desc"},
                      aggregate={**aggregate, "offset": 2})
    assert next_plan["aggregate"]["offset"] == 2
    second = platform.applications.run_query(
        wid, aid, "admin", "page_stats", params=_params())
    assert [row["plate"] for row in second["meta"]["aggregate"]["rows"]] == [
        "鲁B67890", "鲁A88888"]
    assert second["meta"]["aggregate"]["offset"] == 2
    assert second["meta"]["complete"] is False
    with pytest.raises(ValidationError, match="keyset cursor"):
        platform.applications.run_query(
            wid, aid, "admin", "page_stats", params=_params(), cursor="P001")


def test_unsupported_connector_operations_have_explicit_reasons(platform, tmp_path):
    wid, aid, spec = setup(platform, tmp_path)
    source = platform.data.connect_source(
        wid, "admin", "只读 REST", "rest",
        config={"base_url": "https://example.invalid"},
        assets=[{"name": "passes", "config": {
            "path": "/passes", "protocol": "scan-v1"}}],
        test_connection=False)
    root = {**spec["root"], "source_id": source["id"]}
    with pytest.raises(ValidationError, match="rest connector does not support sort"):
        _bind(platform, wid, aid, spec, "rest_sort", root=root,
              sort={"by": "fee", "direction": "desc"})
    with pytest.raises(ValidationError, match="rest connector does not support aggregate"):
        _bind(platform, wid, aid, spec, "rest_agg", root=root,
              aggregate={"group_by": ["plate"], "metrics": [
                  {"as": "row_count", "op": "count"}]})


def test_aggregate_plan_rejects_invalid_shapes(platform, tmp_path):
    wid, aid, spec = setup(platform, tmp_path)
    for index, aggregate in enumerate((
        {"group_by": ["not_a_property"], "metrics": [
            {"as": "n", "op": "count"}]},
        {"group_by": ["plate"], "metrics": []},
        {"group_by": ["plate"], "metrics": [
            {"as": "n", "op": "median", "field": "fee"}]},
    )):
        alias = f"bad{index}"
        with pytest.raises(ValidationError):
            _bind(platform, wid, aid, spec, alias, aggregate=aggregate)


@pytest.mark.parametrize("kind", ["mysql", "trino"])
def test_remote_sql_profiles_push_aggregate_sql_and_args(platform, tmp_path,
                                                           monkeypatch, kind):
    from onto_platform.infrastructure.datasource import remote

    wid, aid, spec = setup(platform, tmp_path)
    settings = {"workspace_id": wid, "kind": kind, "connection": {}}
    monkeypatch.setenv("ONTO_QUERY_PROFILES", json.dumps({"agg": settings}))
    captured: list[tuple[str, list]] = []
    db = MagicMock()
    db.cursor.return_value.execute.side_effect = (
        lambda sql, args: captured.append((sql, args)))
    db.cursor.return_value.fetchall.return_value = []
    monkeypatch.setattr(remote, "connect", lambda *args: db)
    source = platform.data.connect_source(
        wid, "admin", kind, kind, config={"profile": "agg"},
        test_connection=False,
        assets=[{"name": "passes", "config": {"table": "passes"}}])
    root = {**spec["root"], "source_id": source["id"]}
    _bind(platform, wid, aid, spec, "remote_stats", root=root,
          sort={"by": "total_fee", "direction": "desc"},
          aggregate={"group_by": ["plate"], "metrics": [
              {"as": "row_count", "op": "count"},
              {"as": "total_fee", "op": "sum", "field": "fee"}]})
    result = platform.applications.run_query(
        wid, aid, "admin", "remote_stats", params=_params())
    assert result["meta"]["aggregate"]["rows"] == []
    sql, args = captured[-1]
    assert "GROUP BY" in sql and "SUM(" in sql and "COUNT(*)" in sql
    assert "ORDER BY" in sql and "DESC" in sql and "LIMIT" in sql
    assert args[-1] == 21  # limit + 1 probe for truncation
    quote = "`" if kind == "mysql" else '"'
    assert f"{quote}plate{quote}" in sql and f"{quote}total_fee{quote}" in sql
    assert PARAMS["plate"] not in sql


def test_elasticsearch_rejects_aggregate_pushdown_with_reason(
        platform, tmp_path, monkeypatch):
    wid, aid, spec = setup(platform, tmp_path)
    settings = {"workspace_id": wid, "kind": "elasticsearch", "connection": {}}
    monkeypatch.setenv("ONTO_QUERY_PROFILES", json.dumps({"es": settings}))
    source = platform.data.connect_source(
        wid, "admin", "es", "elasticsearch", config={"profile": "es"},
        test_connection=False,
        assets=[{"name": "passes", "config": {"table": "passes"}}])
    root = {**spec["root"], "source_id": source["id"]}
    with pytest.raises(ValidationError,
                       match="elasticsearch connector does not support aggregate"):
        _bind(platform, wid, aid, spec, "es_stats", root=root,
              aggregate={"group_by": ["plate"], "metrics": [
                  {"as": "row_count", "op": "count"}]})
