"""M04.3 bounded live previews, pushdown and projection freshness."""

from __future__ import annotations

import copy
import json

import pytest

from onto_platform.application.binding_preview import preview_contract
from onto_platform.application.semantic_query import digest as plan_digest
from onto_platform.errors import AccessDeniedError, ValidationError


def _source(platform, wid):
    return platform.ctx.repo.list("datasource", wid)[0]


def _read_plan(platform, wid, alias="vehicles", readers=("admin",), fields=None):
    source = _source(platform, wid)
    app_id = "app1"
    plan_id = plan_digest([app_id, alias])
    spec = {
        "readers": list(readers), "limit": 20, "timeout_ms": 5000,
        "root": {"object_type": "Vehicle", "source_id": source["id"],
                 "asset": "vehicles", "id_field": "vid",
                 "fields": fields or [
                     {"property": "plate", "source_field": "plate"},
                     {"property": "balance", "source_field": "balance"},
                 ]},
        "joins": {}, "params": {},
    }
    platform.ctx.repo.put("read_plan", wid, plan_id, {
        "id": plan_id, "workspace_id": wid, "app_id": app_id, "alias": alias,
        "revision": "rev-1", "spec": spec})
    return plan_id, f"{app_id}:{alias}"


def test_live_preview_reads_fresh_rows_with_filter_pushdown_and_watermark(platform, workspace_id):
    assert preview_contract()["schema"] == "onto.binding-preview/1"
    plan_id, composite = _read_plan(platform, workspace_id)
    result = platform.binding.preview(
        workspace_id, "admin", composite,
        filters={"balance__gte": 50}, budget={"max_rows": 10})
    assert result["status"] == "ok" and result["live"] is True
    assert result["mode"] == "live" and result["realtime"] is True
    assert result["executed"] is True and result["plan_ref"].startswith("preview_plan_")
    assert result["row_count"] == 1 and result["rows"][0]["vid"] == "V001"
    assert result["watermark"].startswith("sha256:")
    assert result["lineage"]["alias"] == "vehicles"
    assert result["lineage"]["source_id"] == _source(platform, workspace_id)["id"]
    filter_push = next(x for x in result["pushdown"] if x["operation"] == "filter")
    assert filter_push["location"] == "source" and filter_push["fields"] == ["balance"]
    assert next(x for x in result["pushdown"] if x["operation"] == "pagination")["location"] == "source"
    with pytest.raises(AccessDeniedError):
        platform.binding.preview(workspace_id, "bob", plan_id, budget={"max_rows": 2})
    with pytest.raises(ValidationError, match="unmapped filter"):
        platform.binding.preview(workspace_id, "admin", plan_id, filters={"nope": 1})

    # A live read observes the source change immediately.
    source = platform.ctx.repo.get("datasource", workspace_id, _source(platform, workspace_id)["id"])
    rows = copy.deepcopy(source["assets"]["vehicles"]["config"]["rows"])
    rows.append({"vid": "V003", "plate": "鲁C00000", "balance": 200, "segment": "B"})
    source["assets"]["vehicles"]["config"]["rows"] = rows
    platform.ctx.repo.put("datasource", workspace_id, source["id"], source)
    fresh = platform.binding.preview(workspace_id, "admin", plan_id,
                                     filters={"balance__gte": 50}, budget={"max_rows": 10})
    assert {row["vid"] for row in fresh["rows"]} >= {"V001", "V003"}
    assert fresh["watermark"] != result["watermark"]


def test_preview_budget_over_limit_does_not_execute(platform, workspace_id):
    plan_id, _ = _read_plan(platform, workspace_id)
    result = platform.binding.preview(
        workspace_id, "admin", plan_id, budget={"max_rows": 5, "max_scan_rows": 1})
    assert result["status"] == "budget_exceeded"
    assert result["executed"] is False and result["rows"] == []
    assert result["live"] is False and result["realtime"] is False
    assert result["plan_ref"].startswith("preview_plan_")


def test_preview_sort_and_aggregate_pushdown(platform, workspace_id):
    source = _source(platform, workspace_id)
    source["assets"]["vehicles"]["config"]["rows"] = [
        {"vid": "V001", "plate": "鲁A12345", "balance": 100, "segment": "A"},
        {"vid": "V002", "plate": "鲁B67890", "balance": 20, "segment": "A"},
        {"vid": "V003", "plate": "鲁C00000", "balance": 200, "segment": "B"},
    ]
    platform.ctx.repo.put("datasource", workspace_id, source["id"], source)
    plan_id, _ = _read_plan(platform, workspace_id,
                            fields=[{"property": "segment", "source_field": "segment"},
                                    {"property": "balance", "source_field": "balance"}])
    ordered = platform.binding.preview(
        workspace_id, "admin", plan_id,
        budget={"max_rows": 10}, sort={"by": "balance", "direction": "desc"})
    assert ordered["rows"][0]["balance"] == 200
    assert next(x for x in ordered["pushdown"] if x["operation"] == "sort")["location"] == "source"
    aggregate = platform.binding.preview(
        workspace_id, "admin", plan_id, budget={"max_rows": 10},
        aggregate={"group_by": ["segment"], "metrics": [
            {"op": "count", "as": "rows"}, {"op": "sum", "field": "balance", "as": "total"}]})
    assert aggregate["status"] in ("ok", "budget_exceeded")
    assert next(x for x in aggregate["pushdown"] if x["operation"] == "aggregate")["location"] == "source"
    if aggregate["status"] == "ok":
        by_segment = {row["segment"]: row for row in aggregate["rows"]}
        assert by_segment["A"]["rows"] == 2
        assert by_segment["A"]["total"] == 120


def test_projection_preview_is_explicitly_not_live_and_marks_stale_offline(platform, workspace_id, monkeypatch):
    projection = platform.ctx.repo.list("projection", workspace_id)[0]
    up = platform.binding.preview(workspace_id, "admin", projection["id"],
                                  budget={"max_rows": 5})
    assert up["mode"] == "projection" and up["live"] is False and up["realtime"] is False
    assert up["cached"] is True and up["refreshed_at"] and up["watermark"]
    assert up["lineage"]["projection_id"] == projection["id"]
    assert up["status"] == "up_to_date" and up["stale"] is False

    source = platform.ctx.repo.get("datasource", workspace_id, projection["datasource_id"])
    rows = copy.deepcopy(source["assets"]["vehicles"]["config"]["rows"])
    rows[0]["balance"] = 999
    source["assets"]["vehicles"]["config"]["rows"] = rows
    platform.ctx.repo.put("datasource", workspace_id, source["id"], source)
    stale = platform.binding.preview(workspace_id, "admin", projection["id"],
                                     budget={"max_rows": 5})
    assert stale["live"] is False and stale["stale"] is True
    assert stale["status"] == "stale" and stale["lag_reason"] == "source_watermark_changed"
    assert stale["watermark"] != stale["source_watermark"]

    monkeypatch.setattr("onto_platform.application.data_usecases._source_connector",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("network down")))
    offline = platform.binding.preview(workspace_id, "admin", projection["id"],
                                       budget={"max_rows": 5})
    assert offline["status"] == "stale_offline" and offline["stale"] is True
    assert offline["live"] is False and offline["realtime"] is False
    assert offline["cached"] is True and offline["source_available"] is False
    assert "not realtime" in offline["message"].lower() or "不是实时数据" in offline["message"]


def test_binding_preview_http_roundtrip(platform, workspace_id, http_server):
    from conftest import http_get, http_post
    base, wid = http_server
    plan_id, composite = _read_plan(platform, wid)
    status, desc = http_get(base, f"/api/workspaces/{wid}/binding/describe?user=admin")
    assert status == 200 and desc["schema"] == "onto.binding-preview/1"
    status, result = http_post(base, f"/api/workspaces/{wid}/binding/preview?user=admin",
                               {"binding_ref": composite, "filters": {"balance__gte": 50},
                                "budget": {"max_rows": 5}})
    assert status == 200 and result["live"] is True and result["row_count"] == 1
    status, projection = http_post(base, f"/api/workspaces/{wid}/bindings/preview?user=admin",
                                   {"binding_ref": platform.ctx.repo.list("projection", wid)[0]["id"],
                                    "budget": {"max_rows": 2}})
    assert status == 200 and projection["mode"] == "projection"
