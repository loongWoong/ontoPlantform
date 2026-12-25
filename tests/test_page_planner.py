"""M08.1 intent -> query-bound page plan draft tests."""

from __future__ import annotations

import json

from onto_platform.application.page_planner import page_plan_contract
from conftest import http_get, http_post, seed_workspace


def _query(platform, wid, query_ref, *, kind="metric", metric_version="fee@v1",
           dimensions=("unit",), sort="-value", unit="元", evidence_ref=None):
    platform.ctx.repo.put("saved_query", wid, query_ref, {
        "id": query_ref, "query_ref": query_ref, "workspace_id": wid,
        "version": 1, "kind": kind, "metric_version": metric_version,
        "dimensions": list(dimensions), "sort": sort,
        "window": {"start": "2026-12-18T00:00:00+00:00",
                   "end": "2026-12-25T00:00:00+00:00"},
        "detail_filter": {"field": "region", "op": "eq", "value": "华东"},
        "post_filter": {"field": "value", "op": "gt", "value": 10000},
        "evidence_ref": evidence_ref or f"query_evidence_{query_ref}",
        "result_ref": f"metric_result_{query_ref}",
        "result": {"unit": unit, "values": [{"dimensions": {"unit": "一队"},
                                               "value": 16000.0}]},
    })


def test_ranking_plan_binds_query_refs_units_evidence_and_safe_empty_error_states(platform):
    assert page_plan_contract()["schema"] == "onto.page-plan/1"
    wid = seed_workspace(platform)
    context = platform.context.resolve(wid, "admin", "page-task-1", ["TollStation/ST001"])
    _query(platform, wid, "query_rank")
    intent = {"question": "收费异常排行", "audience": "运营经理",
              "object_type": "TollStation", "dimensions": ["unit"],
              "metrics": ["fee", "amount"], "time": {"last_days": 7},
              "values": [{"unit": "假值", "value": 999999}]}
    planned = platform.page_plan.plan(wid, "admin", intent,
                                      context["context_ref"], ["query_rank"])
    assert planned["compilable"] is True and planned["unresolved"] == []
    draft = planned["page_draft"]
    assert draft["status"] == "ready" and draft["compilable"] is True
    assert draft["audience"] == "运营经理" and draft["context_ref"] == context["context_ref"]
    assert draft["query_refs"] == ["query_rank"]
    assert len(draft["components"]) == 1
    component = draft["components"][0]
    assert component["type"] == "ranking" and component["query_ref"] == "query_rank"
    binding = component["binding"]
    assert binding["query_ref"] == "query_rank"
    assert binding["dimension_field"] == "unit" and binding["value_field"] == "value"
    assert binding["unit"] == "元" and binding["data_source"] == "query_ref"
    assert binding["evidence_ref"] == "query_evidence_query_rank"
    assert binding["result_ref"] == "metric_result_query_rank"
    assert binding["filter_stages"]["detail_filter"]["value"] == "华东"
    assert component["states"]["empty"] == {"kind": "empty", "text": "无匹配", "zero_fill": False}
    assert component["states"]["error"]["show_reason"] is True
    assert component["evidence_entry"]["enabled"] is True
    assert component["evidence_entry"]["per_value_reference"] is True
    assert "999999" not in json.dumps(planned, ensure_ascii=False)
    assert "假值" not in json.dumps(planned, ensure_ascii=False)
    stored = platform.page_plan.get_draft(wid, "admin", planned["page_draft_ref"])
    assert stored["components"] == draft["components"]
    assert [row["page_draft_ref"] for row in
            platform.page_plan.list_drafts(wid, "admin")] == [planned["page_draft_ref"]]


def test_missing_statistical_definition_and_invalid_query_refs_ask_instead_of_compiling(platform):
    wid = seed_workspace(platform)
    missing = platform.page_plan.plan(wid, "admin", "收费异常排行", None, [])
    assert missing["page_draft"]["status"] == "needs_clarification"
    assert missing["compilable"] is False
    assert missing["page_draft"]["compilable"] is False
    assert missing["page_draft"]["components"] == []
    assert any(row["code"] == "missing_statistical_definition"
               and "统计口径" in row["question"] for row in missing["unresolved"])
    bad_ref = platform.page_plan.plan(wid, "admin",
        {"question": "收费异常排行", "metrics": ["fee"]}, None, ["query_not_found"])
    assert bad_ref["compilable"] is False
    assert any(row["code"] == "missing_query_binding"
               and row["query_ref"] == "query_not_found" for row in bad_ref["unresolved"])
    assert bad_ref["page_draft"]["components"] == []
    missing_context = platform.page_plan.plan(wid, "admin",
        {"question": "收费异常排行", "metrics": ["fee"]}, "context://missing", ["query_not_found"])
    assert any(row["code"] == "missing_context" for row in missing_context["unresolved"])


def test_component_type_selection_trend_table_ranking_and_axis_binding(platform):
    wid = seed_workspace(platform)
    _query(platform, wid, "query_rank")
    _query(platform, wid, "query_trend", dimensions=("unit", "time_bucket"),
           sort="time_bucket", evidence_ref="ev_trend")
    _query(platform, wid, "query_detail", kind="object", metric_version=None,
           dimensions=(), sort=None, unit="", evidence_ref="ev_detail")
    trend = platform.page_plan.plan(wid, "admin", "近七天收费趋势", None, ["query_trend"])
    component = trend["page_draft"]["components"][0]
    assert component["type"] == "trend"
    assert component["binding"]["x_field"] == "time_bucket"
    assert trend["compilable"] is True
    detail = platform.page_plan.plan(wid, "admin", "收费异常明细", None, ["query_detail"])
    assert detail["page_draft"]["components"][0]["type"] == "table"
    ranking = platform.page_plan.plan(wid, "admin", "收费异常排行", None, ["query_rank"])
    assert ranking["page_draft"]["components"][0]["type"] == "ranking"
    assert ranking["page_draft"]["components"][0]["binding"]["order"] == "desc"


def test_page_plan_http_roundtrip(platform, http_server):
    wid = seed_workspace(platform)
    _query(platform, wid, "query_http_rank")
    base, _ = http_server
    status, planned = http_post(base, f"/api/workspaces/{wid}/page/plan?user=admin", {
        "intent": {"question": "收费异常排行", "audience": "运营",
                   "metrics": ["fee"], "dimensions": ["unit"]},
        "query_refs": ["query_http_rank"]})
    assert status == 200, planned
    assert planned["page_draft"]["components"][0]["type"] == "ranking"
    ref = planned["page_draft_ref"]
    status, got = http_get(base, f"/api/workspaces/{wid}/page/drafts/{ref}?user=admin")
    assert status == 200 and got["page_draft_ref"] == ref
    status, listed = http_get(base, f"/api/workspaces/{wid}/page/drafts?user=admin")
    assert status == 200 and any(row["page_draft_ref"] == ref for row in listed)
