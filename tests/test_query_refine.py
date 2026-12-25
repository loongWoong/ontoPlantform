"""M06.4 follow-up query refinement, post-aggregation filter and evidence."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from onto_platform.application.query_refine import query_refine_contract
from onto_platform.errors import ValidationError
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta


def _now(platform):
    return datetime.fromisoformat(platform.ctx.clock().replace("Z", "+00:00")).astimezone(timezone.utc)


def _at(base, days):
    return (base + timedelta(days=days)).isoformat(timespec="seconds")


def _world(platform):
    wid = platform.workspaces.create("追问与证据", actor="admin")["id"]
    platform.ontologies.create(wid, "营收", "admin")
    platform.ontologies.upsert_object(
        wid, "admin", "Revenue", properties=[
            {"name": "code", "type": "string", "required": True},
            {"name": "region", "type": "string"},
            {"name": "unit", "type": "string"},
            {"name": "amount", "type": "number"},
            {"name": "occurred_at", "type": "datetime"}], identity=["code"])
    platform.ontologies.publish(wid, "admin")
    now = _now(platform)
    rows = [
        ("R1", {"code": "R1", "region": "华东", "unit": "一队", "amount": 1600000,
                "occurred_at": _at(now, -1)}),
        ("R2", {"code": "R2", "region": "华东", "unit": "二队", "amount": 1000000,
                "occurred_at": _at(now, -2)}),
        ("R3", {"code": "R3", "region": "华东", "unit": "三队", "amount": 1200000,
                "occurred_at": _at(now, -3)}),
        ("R4", {"code": "R4", "region": "华南", "unit": "四队", "amount": 2000000,
                "occurred_at": _at(now, -1)}),
        ("R5", {"code": "R5", "region": "华东", "unit": "一队", "amount": 9000000,
                "occurred_at": _at(now, -9)}),
    ]
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=[
        ObjectUpsert(type="Revenue", id=ident, properties=props)
        for ident, props in rows]))
    metric = platform.business_metrics.create(
        wid, "admin", "unit_revenue", "单位营收", "Revenue", "sum", field="amount",
        unit="元", precision=2, dimensions=["unit"], time_field="occurred_at",
        window_seconds=10**9)
    platform.metric.configure(wid, "admin", metric["key"], metric["version"], config={
        "dimensions": ["unit"], "dedupe_key": ["code"], "unit": "元",
        "source_unit": "分", "conversion_factor": "0.01", "timezone": "UTC",
        "missing_policy": "mark_incomplete"})
    window = {"start": _at(now, -7), "end": _at(now, 1)}
    return wid, metric, window


def test_refine_keeps_region_window_and_only_changes_explicit_post_sort_conditions(platform):
    assert query_refine_contract()["schema"] == "onto.query-refine/1"
    wid, metric, window = _world(platform)
    detail = {"field": "region", "op": "eq", "value": "华东"}
    created = platform.query.create(
        wid, "admin", kind="metric", metric_version=f"unit_revenue@v{metric['version']}",
        window=window, dimensions=["unit"], detail_filter=detail)
    first_ref = created["query_ref"]
    initial = created["result"]
    assert len(initial["values"]) == 3
    by_unit = {row["dimensions"]["unit"]: row["value"] for row in initial["values"]}
    assert by_unit == {"一队": 16000.0, "二队": 10000.0, "三队": 12000.0}
    assert initial["detail_filter"] == detail

    filtered = platform.query.refine(wid, "admin", first_ref, {
        "post_filter": {"field": "value", "op": "gt", "value": 10000}})
    assert filtered["diff"]["changed"] is True and filtered["diff"]["count"] == 1
    assert filtered["diff"]["changes"][0]["path"] == "post_filter"
    assert filtered["diff"]["changes"][0]["before"] is None
    assert [row["dimensions"]["unit"] for row in filtered["result"]["values"]] == ["一队", "三队"]
    # boundary 10000 is strictly excluded; region and window are inherited.
    assert all(row["value"] != 10000.0 for row in filtered["result"]["values"])
    assert filtered["result"]["detail_filter"] == detail
    assert filtered["result"]["window"]["start"] == window["start"]
    assert filtered["result"]["window"]["end"] == window["end"]
    assert filtered["query"]["detail_filter"] == detail
    assert filtered["query"]["window"] == window
    ref2 = filtered["query_ref"]

    ordered = platform.query.refine(wid, "admin", ref2, {"sort": "-value"})
    assert ordered["diff"]["changed"] is True and ordered["diff"]["count"] == 1
    assert ordered["diff"]["changes"][0]["path"] == "sort"
    assert [row["value"] for row in ordered["result"]["values"]] == [16000.0, 12000.0]
    assert ordered["query"]["detail_filter"] == detail
    assert ordered["query"]["window"] == window
    assert ordered["query"]["post_filter"] == {"field": "value", "op": "gt", "value": 10000}
    # Original query record is immutable; each refine got a new version.
    original = platform.query.get(wid, "admin", first_ref)
    assert original.get("post_filter") is None and original.get("sort") is None
    assert original["version"] == 1 and ordered["query"]["version"] == 3
    assert ordered["query"]["root_ref"] == first_ref and ordered["query"]["parent_ref"] == ref2

    evidence = platform.query.get_evidence(wid, "admin", ordered["evidence_ref"])
    assert evidence["versions"]["metric_version"] == metric["version"]
    assert evidence["window"]["start"] == window["start"]
    assert evidence["window"]["end"] == window["end"]
    assert evidence["rules"]["detail_filter"] == detail
    assert evidence["rules"]["post_filter"]["op"] == "gt"
    assert evidence["rules"]["sort"] == "-value" or evidence["rules"]["sort"] == [{"field": "value", "order": "desc"}]
    assert evidence["rules"]["unit"] == "元" and evidence["rules"]["dedupe_key"] == ["code"]
    assert evidence["input_digest"] and evidence["result_ref"]
    assert evidence["result_digest"] and evidence["parent_evidence_ref"]
    assert platform.query.refine(wid, "admin", first_ref, {"post_filter": {"field": "value", "op": "gt", "value": 1}})["result"]["values"] != []
    # Adding a detail filter is a separate before-aggregation stage.
    detail_only = platform.query.refine(wid, "admin", first_ref, {
        "detail_filter": {"field": "unit", "op": "eq", "value": "一队"}})
    assert [row["dimensions"]["unit"] for row in detail_only["result"]["values"]] == ["一队"]
    assert detail_only["diff"]["changes"][0]["path"] == "detail_filter"


def test_ambiguous_filter_returns_candidates_without_changing_original(platform):
    wid, metric, window = _world(platform)
    created = platform.query.create(
        wid, "admin", kind="metric", metric_version=f"unit_revenue@v{metric['version']}",
        window=window, dimensions=["unit"])
    before = platform.query.get(wid, "admin", created["query_ref"])
    result = platform.query.refine(wid, "admin", created["query_ref"], {
        "filter": {"field": "unit", "op": "eq", "value": "一队"}})
    assert result["ambiguous"] is True
    assert result["query_ref"] == created["query_ref"]
    assert result["diff"]["changed"] is False
    assert {row["patch_key"] for row in result["candidates"]} == {"detail_filter", "post_filter"}
    after = platform.query.get(wid, "admin", created["query_ref"])
    assert after == before
    with pytest.raises(ValidationError):
        platform.query.refine(wid, "admin", created["query_ref"], {"unknown_patch": 1})
    with pytest.raises(ValidationError):
        platform.query.refine(wid, "admin", created["query_ref"], {})


def test_feedback_and_recompute_keep_original_and_same_input_digest(platform):
    wid, metric, window = _world(platform)
    created = platform.query.create(
        wid, "admin", kind="metric", metric_version=f"unit_revenue@v{metric['version']}",
        window=window, dimensions=["unit"],
        post_filter={"field": "value", "op": "gt", "value": 10000})
    ref = created["query_ref"]
    original = platform.query.get(wid, "admin", ref)
    recomputed = platform.query.recompute(wid, "admin", ref)
    assert recomputed["query_ref"] == ref and recomputed["recomputed"] is True
    assert recomputed["original_unchanged"] is True
    assert platform.query.get(wid, "admin", ref) == original
    old_evidence = platform.query.get_evidence(wid, "admin", original["evidence_ref"])
    new_evidence = platform.query.get_evidence(wid, "admin", recomputed["evidence_ref"])
    assert new_evidence["evidence_ref"] != old_evidence["evidence_ref"]
    assert new_evidence["input_digest"] == old_evidence["input_digest"]
    assert new_evidence["parent_evidence_ref"] == old_evidence["evidence_ref"]
    feedback = platform.query.feedback(
        wid, "admin", ref, "incorrect", "边界应改成 ≥10000",
        correction={"post_filter": {"field": "value", "op": "gte", "value": 10000}})
    assert feedback["verdict"] == "incorrect"
    assert feedback["correction"]["post_filter"]["op"] == "gte"
    saved = platform.query.list_feedback(wid, "admin", ref)
    assert len(saved) == 1 and saved[0]["feedback_ref"] == feedback["feedback_ref"]


def test_query_refine_http_roundtrip(platform, http_server):
    from conftest import http_get, http_post
    wid, metric, window = _world(platform)
    base, _ = http_server
    status, created = http_post(base, f"/api/workspaces/{wid}/query-refine/create?user=admin", {
        "kind": "metric", "metric_version": "unit_revenue@v1", "window": window,
        "dimensions": ["unit"],
        "detail_filter": {"field": "region", "op": "eq", "value": "华东"}})
    assert status == 200, created
    ref = created["query_ref"]
    status, refined = http_post(base, f"/api/workspaces/{wid}/query-refine/refine?user=admin", {
        "query_ref": ref,
        "patch": {"post_filter": {"field": "value", "op": "gt", "value": 10000},
                  "sort": "-value"}})
    assert status == 200, refined
    assert [row["value"] for row in refined["result"]["values"]] == [16000.0, 12000.0]
    status, got = http_get(base, f"/api/workspaces/{wid}/query-refine/{ref}?user=admin")
    assert status == 200 and got.get("post_filter") is None
    status, evidence = http_get(
        base, f"/api/workspaces/{wid}/query-refine/evidence/{refined['evidence_ref']}?user=admin")
    assert status == 200 and evidence["rules"]["detail_filter"]["value"] == "华东"
    status, feedback = http_post(base, f"/api/workspaces/{wid}/query-refine/feedback?user=admin", {
        "query_ref": ref, "verdict": "partial", "comment": "保留聚合后过滤"})
    assert status == 200 and feedback["feedback_ref"]
