"""M08.3 local page patches, inverse operations, undo and conflict comparison."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json

import pytest

from onto_platform.application.page_patching import page_patch_contract
from onto_platform.errors import ConcurrencyConflictError
from conftest import http_get, http_post, seed_workspace

RANK_ID = "component_1_ranking"
TREND_ID = "component_2_trend"


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def _query(platform, wid, ref, *, sort="-value", dimensions=("unit",)):
    platform.ctx.repo.put("saved_query", wid, ref, {
        "id": ref, "query_ref": ref, "workspace_id": wid, "version": 1,
        "kind": "metric", "metric_version": "fee@v1",
        "dimensions": list(dimensions), "sort": sort,
        "window": {"start": "2026-12-18T00:00:00+00:00",
                   "end": "2026-12-25T00:00:00+00:00"},
        "detail_filter": {"field": "region", "op": "eq", "value": "华东"},
        "post_filter": {"field": "value", "op": "gt", "value": 10000},
        "evidence_ref": f"query_evidence_{ref}",
        "result_ref": f"metric_result_{ref}",
        "result": {"unit": "元"},
    })


def _base(platform, wid, *, draft_id="page_draft_base", shared=False):
    _query(platform, wid, "query_rank")
    _query(platform, wid, "query_trend", sort="time_bucket",
           dimensions=("unit", "time_bucket"))
    planned = platform.page_plan.plan(wid, "admin", {
        "question": "收费异常排行", "dimensions": ["unit"], "metrics": ["fee"]},
        None, ["query_rank"])
    base = deepcopy(planned["page_draft"])
    rank = deepcopy(base["components"][0])
    trend = deepcopy(rank)
    trend.update({"component_id": TREND_ID, "type": "trend", "title": "趋势",
                  "query_ref": "query_trend"})
    trend["binding"].update({"query_ref": "query_trend",
                             "dimension_field": "time_bucket",
                             "x_field": "time_bucket",
                             "evidence_ref": "query_evidence_query_trend",
                             "result_ref": "metric_result_query_trend"})
    trend["evidence_entry"].update({"query_ref": "query_trend",
                                    "evidence_ref": "query_evidence_query_trend",
                                    "result_ref": "metric_result_query_trend"})
    trend["layout"] = {"x": 0, "y": 4, "w": 12, "h": 4}
    base["components"] = [rank]
    if shared:
        copy = deepcopy(rank)
        copy.update({"component_id": "component_3_copy", "title": "排名副本"})
        copy["layout"] = {"x": 0, "y": 8, "w": 12, "h": 4}
        base["components"].append(copy)
    base["components"].append(trend)
    base["query_refs"] = ["query_rank", "query_trend"]
    base["shared_filters"] = [
        {"id": "region_filter", "query_refs": ["query_rank", "query_trend"],
         "field": "region", "label": "区域"},
        {"id": "unit_filter", "query_refs": ["query_other"],
         "field": "unit", "label": "单位"},
    ]
    base.update({"id": draft_id, "page_draft_ref": draft_id, "draft_ref": draft_id,
                 "draft_version": 1})
    base["page_draft_digest"] = _digest({"components": base["components"],
                                         "query_refs": base["query_refs"],
                                         "unresolved": base["unresolved"]})
    platform.ctx.repo.put("page_plan_draft", wid, draft_id, base)
    return base


def test_threshold_patch_only_changes_ranking_and_inverse_undo_restores_snapshot(platform):
    assert page_patch_contract()["schema"] == "onto.page-patch/1"
    wid = seed_workspace(platform)
    base = _base(platform, wid)
    base_ref = base["id"]
    assert platform.view.compile(wid, "admin", base_ref, "0.1.0")["status"] == "compiled"
    patched = platform.page.patch(wid, "admin", base_ref, RANK_ID,
                                  {"options": {"threshold": 20000}})
    new_ref = patched["new_ref"]
    assert new_ref != base_ref
    assert patched["affected_ids"] == [RANK_ID, "query:query_rank", "filter:region_filter"]
    assert TREND_ID not in patched["affected_ids"]
    assert "query:query_trend" not in patched["affected_ids"]
    assert "filter:unit_filter" not in patched["affected_ids"]
    new = platform.page_plan.get_draft(wid, "admin", new_ref)
    old = platform.page_plan.get_draft(wid, "admin", base_ref)
    rank_new = next(c for c in new["components"] if c["component_id"] == RANK_ID)
    rank_old = next(c for c in old["components"] if c["component_id"] == RANK_ID)
    trend_new = next(c for c in new["components"] if c["component_id"] == TREND_ID)
    trend_old = next(c for c in old["components"] if c["component_id"] == TREND_ID)
    assert rank_new["options"]["threshold"] == 20000
    assert rank_new["layout"] == rank_old["layout"]
    assert trend_new == trend_old
    assert "options" not in rank_old
    assert "options" not in next(c for c in platform.page_plan.get_draft(
        wid, "admin", base_ref)["components"] if c["component_id"] == RANK_ID)
    assert new["parent_draft_ref"] == base_ref and new["before_ref"] == base_ref
    assert new["after_ref"] == new_ref
    compiled = platform.view.compile(wid, "admin", new_ref, "0.1.0")
    assert compiled["status"] == "compiled" and compiled["diagnostics"] == []
    comparison = platform.page.compare(wid, "admin", base_ref, new_ref)
    assert comparison["changed_component_ids"] == [RANK_ID]
    assert comparison["components"][0]["diff"][0]["path"] == "options"
    inverse = patched["inverse_patch"]
    assert inverse["from_ref"] == new_ref
    undone = platform.page.undo(wid, "admin", new_ref, inverse)
    assert undone["undo"] is True and undone["compiled"] is True
    assert undone["validation"]["status"] == "compiled"
    restored_ref = undone["new_ref"]
    restored = platform.page_plan.get_draft(wid, "admin", restored_ref)
    restored_rank = next(c for c in restored["components"] if c["component_id"] == RANK_ID)
    assert restored_rank == rank_old
    assert restored["page_draft_digest"] == base["page_draft_digest"]
    assert platform.page.compare(wid, "admin", base_ref, restored_ref)["identical"] is True
    with pytest.raises(ConcurrencyConflictError):
        platform.page.undo(wid, "admin", restored_ref, inverse)


def test_binding_patch_marks_shared_query_components_and_shared_filters(platform):
    wid = seed_workspace(platform)
    base = _base(platform, wid, draft_id="page_draft_shared", shared=True)
    patched = platform.page.patch(wid, "admin", base["id"], RANK_ID,
                                  {"binding": {"unit": "万元"}})
    affected = patched["affected_ids"]
    assert RANK_ID in affected and "component_3_copy" in affected
    assert "query:query_rank" in affected and "filter:region_filter" in affected
    assert TREND_ID not in affected and "query:query_trend" not in affected
    assert "filter:unit_filter" not in affected
    new = platform.page_plan.get_draft(wid, "admin", patched["new_ref"])
    rank = next(c for c in new["components"] if c["component_id"] == RANK_ID)
    copy = next(c for c in new["components"] if c["component_id"] == "component_3_copy")
    trend = next(c for c in new["components"] if c["component_id"] == TREND_ID)
    assert rank["binding"]["unit"] == "万元"
    assert copy["binding"]["unit"] == "元" and trend["binding"]["unit"] == "元"
    assert copy["layout"] == {"x": 0, "y": 8, "w": 12, "h": 4}
    assert len(patched["affected_shared_filters"]) == 1
    assert patched["affected_shared_filters"][0]["id"] == "region_filter"
    # The inverse patch only needs to change the modified binding.
    undone = platform.page.undo(wid, "admin", patched["new_ref"], patched["inverse_patch"])
    restored = platform.page_plan.get_draft(wid, "admin", undone["new_ref"])
    assert next(c for c in restored["components"]
                if c["component_id"] == RANK_ID)["binding"]["unit"] == "元"


def test_inverse_patch_rejects_nonmatching_successor_and_compare_shows_two_versions(platform):
    wid = seed_workspace(platform)
    base = _base(platform, wid, draft_id="page_draft_conflict")
    first = platform.page.patch(wid, "admin", base["id"], RANK_ID,
                                {"options": {"threshold": 15000}})
    second = platform.page.patch(wid, "admin", first["new_ref"], RANK_ID,
                                 {"options": {"threshold": 25000}})
    assert second["new_ref"] != first["new_ref"]
    with pytest.raises(ConcurrencyConflictError):
        platform.page.undo(wid, "admin", second["new_ref"], first["inverse_patch"])
    comparison = platform.page.compare(wid, "admin", first["new_ref"], second["new_ref"])
    assert comparison["changed_component_ids"] == [RANK_ID]
    entry = comparison["components"][0]
    assert entry["left"]["options"]["threshold"] == 15000
    assert entry["right"]["options"]["threshold"] == 25000
    assert entry["diff"] == [{"path": "options.threshold", "before": 15000, "after": 25000}]
    # The inverse for the actual latest successor still works.
    undone = platform.page.undo(wid, "admin", second["new_ref"], second["inverse_patch"])
    restored = platform.page_plan.get_draft(wid, "admin", undone["new_ref"])
    assert next(c for c in restored["components"]
                if c["component_id"] == RANK_ID)["options"]["threshold"] == 15000


def test_page_patch_http_patch_get_undo_compare(platform, http_server):
    wid = seed_workspace(platform)
    base = _base(platform, wid, draft_id="page_draft_http")
    base_url = f"/api/workspaces/{wid}"
    status, patched = http_post(http_server[0], base_url + "/page/patch?user=admin", {
        "draft_ref": base["id"], "component_id": RANK_ID,
        "changes": {"options": {"threshold": 8888}}})
    assert status == 200, patched
    status, got = http_get(http_server[0],
        base_url + f"/page/patches/{patched['patch_ref']}?user=admin")
    assert status == 200 and got["new_ref"] == patched["new_ref"]
    status, compared = http_post(http_server[0], base_url + "/page/compare?user=admin", {
        "left_ref": base["id"], "right_ref": patched["new_ref"]})
    assert status == 200 and compared["changed_component_ids"] == [RANK_ID]
    status, undone = http_post(http_server[0], base_url + "/page/undo?user=admin", {
        "draft_ref": patched["new_ref"], "inverse_patch": patched["inverse_patch"]})
    assert status == 200, undone
    assert undone["undo"] is True and undone["compiled"] is True
