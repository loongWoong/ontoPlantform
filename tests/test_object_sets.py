"""M06.1 typed object-set queries, cursor binding, authorization and saved sets."""

from __future__ import annotations

import copy

import pytest

from onto_platform.application.object_sets import object_query_contract
from onto_platform.application.security.policy import default_policy_document
from onto_platform.errors import AccessDeniedError, ConcurrencyConflictError, ValidationError
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta


def _world(platform):
    wid = platform.workspaces.create("对象集查询", actor="admin")["id"]
    platform.ontologies.create(wid, "车辆", "admin")
    platform.ontologies.upsert_object(
        wid, "admin", "Vehicle",
        properties=[
            {"name": "code", "type": "string", "required": True},
            {"name": "plate", "type": "string", "required": True},
            {"name": "balance", "type": "number"},
            {"name": "seen_at", "type": "datetime"},
        ],
        identity=["code"])
    platform.ontologies.publish(wid, "admin")
    runtime = [
        ObjectUpsert(type="Vehicle", id="V001", properties={
            "code": "C001", "plate": "鲁A12345", "balance": 100,
            "seen_at": "2026-12-01T10:00:00+08:00"}),
        ObjectUpsert(type="Vehicle", id="V002", properties={
            "code": "C002", "plate": "鲁B67890", "balance": 20,
            "seen_at": "2026-12-02T10:00:00+08:00"}),
        ObjectUpsert(type="Vehicle", id="V003", properties={
            "code": "C003", "plate": "鲁C11111", "balance": 50,
            "seen_at": "2026-12-03T10:00:00+08:00"}),
    ]
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=runtime))
    rows = [
        {"code": "C001", "plate": "鲁A12345", "balance": 100,
         "seen_at": "2026-12-01T10:00:00+08:00"},
        {"code": "C002", "plate": "鲁B67890", "balance": 20,
         "seen_at": "2026-12-02T10:00:00+08:00"},
        {"code": "C003", "plate": "鲁C11111", "balance": 50,
         "seen_at": "2026-12-03T10:00:00+08:00"},
    ]
    source = platform.data.connect_source(
        wid, "admin", "外部车辆", "static",
        assets=[{"name": "vehicles", "config": {"rows": rows}}])
    aid = platform.applications.create(wid, "admin", "外部车辆应用")["id"]
    platform.applications.add_query(wid, aid, "admin", "vehicles_ext", "Vehicle")
    platform.applications.read_plans.configure(wid, aid, "admin", "vehicles_ext", {
        "root": {"object_type": "Vehicle", "source_id": source["id"],
                 "asset": "vehicles", "id_field": "code",
                 "fields": [{"property": "plate", "source_field": "plate"},
                            {"property": "balance", "source_field": "balance"},
                            {"property": "seen_at", "source_field": "seen_at"}]},
        "readers": ["admin"], "params": {}, "joins": {}})
    paths = [{"kind": "runtime"},
             {"kind": "virtual", "app_id": aid, "alias": "vehicles_ext", "params": {}}]
    return wid, paths


def test_typed_predicate_cursor_pagination_merges_duplicates_and_binds_snapshot(platform):
    assert object_query_contract()["schema"] == "onto.object-query/1"
    wid, paths = _world(platform)
    pred = {"op": "and", "children": [
        {"field": "balance", "op": "gte", "value": 20},
        {"op": "or", "children": [
            {"field": "plate", "op": "eq", "value": "鲁A12345"},
            {"field": "balance", "op": "lt", "value": 30},
        ]},
    ]}
    page1 = platform.objects.query(wid, "admin", "object:Vehicle", pred, "-balance",
                                   limit=1, paths=paths)
    assert page1["ontology_version"] == 1 and page1["total"] == 2
    assert page1["rows"][0]["business_key"] == "C001"
    assert len(page1["rows"][0]["paths"]) == 2  # runtime + virtual merged once
    assert page1["next_cursor"] and page1["evidence_ref"]
    assert platform.objects.get_evidence(wid, "admin", page1["evidence_ref"])["query_digest"] == page1["query_digest"]
    page2 = platform.objects.query(wid, "admin", "object:Vehicle", pred, "-balance",
                                   page1["next_cursor"], limit=1, paths=paths)
    assert page2["rows"][0]["business_key"] == "C002"
    assert page2["next_cursor"] is None and page2["total"] == 2
    assert page1["rows"][0]["business_key"] != page2["rows"][0]["business_key"]
    with pytest.raises(ValidationError, match="cursor does not match"):
        platform.objects.query(wid, "admin", "Vehicle",
                               {"field": "balance", "op": "gte", "value": 20},
                               "-balance", page1["next_cursor"], limit=1, paths=paths)
    # Snapshot changed after first page: old cursor must not continue.
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=[
        ObjectUpsert(type="Vehicle", id="V004", properties={
            "code": "C004", "plate": "鲁A12345", "balance": 1000,
            "seen_at": "2026-12-04T10:00:00+08:00"})]))
    with pytest.raises(ConcurrencyConflictError, match="snapshot changed"):
        platform.objects.query(wid, "admin", "Vehicle", pred, "-balance",
                               page1["next_cursor"], limit=1, paths=paths)
    fresh = platform.objects.query(wid, "admin", "Vehicle", pred, "-balance",
                                   limit=500, paths=paths)
    assert fresh["total"] == 3
    with pytest.raises(ValidationError, match="value type"):
        platform.objects.query(wid, "admin", "Vehicle",
                               {"field": "balance", "op": "gt", "value": "not-number"})
    with pytest.raises(ValidationError, match="unknown predicate property"):
        platform.objects.query(wid, "admin", "Vehicle",
                               {"field": "missing", "op": "eq", "value": 1})
    # Time-range leaf remains typed and selectable.
    timed = platform.objects.query(
        wid, "admin", "Vehicle",
        {"op": "and", "children": [
            {"field": "seen_at", "op": "gte", "value": "2026-12-02T00:00:00+00:00"},
            {"field": "seen_at", "op": "lte", "value": "2026-12-03T23:00:00+00:00"}]},
        "seen_at", limit=10, paths=paths)
    assert [row["business_key"] for row in timed["rows"]] == ["C002", "C003"]


def test_masked_field_cannot_be_used_for_filter_or_sort_inference(platform):
    wid = platform.workspaces.create("掩码筛选", actor="admin")["id"]
    platform.ontologies.create(wid, "车辆", "admin")
    platform.ontologies.upsert_object(
        wid, "admin", "Vehicle", properties=[
            {"name": "code", "type": "string", "required": True},
            {"name": "plate", "type": "string"}], identity=["code"])
    platform.ontologies.publish(wid, "admin")
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=[
        ObjectUpsert(type="Vehicle", id="V1", properties={"code": "C1", "plate": "鲁A12345"}),
        ObjectUpsert(type="Vehicle", id="V2", properties={"code": "C2", "plate": "鲁B67890"})]))
    platform.workspaces.add_member(wid, "bob", "viewer", "admin")
    document = default_policy_document()
    for rule in document["actionPolicies"]:
        if rule["action"] == "object.read":
            rule["fieldMasks"] = [{"field": "plate", "mask": "plate"}]
    platform.ctx.repo.put("membership", wid, "approver", {
        "workspace_id": wid, "user": "approver", "role": "owner"})
    created = platform.security.create_policy(wid, "admin", document=document)
    platform.security.validate_policy(wid, "admin", created["id"])
    platform.security.approve_policy(wid, "approver", created["id"])
    platform.security.publish_policy(wid, "approver", created["id"])
    with pytest.raises(AccessDeniedError, match="masked"):
        platform.objects.query(wid, "bob", "Vehicle",
                               {"field": "plate", "op": "eq", "value": "鲁A12345"})
    with pytest.raises(AccessDeniedError, match="masked"):
        platform.objects.query(wid, "bob", "Vehicle", None, "plate")
    with pytest.raises(AccessDeniedError, match="masked"):
        platform.objects.query(wid, "bob", "Vehicle",
                               {"field": "plate", "op": "starts_with", "value": "鲁A"})
    allowed = platform.objects.query(wid, "bob", "Vehicle", None, "code")
    assert allowed["total"] == 2
    assert all("***" in row["object"]["properties"]["plate"] for row in allowed["rows"])
    assert all(row["object"]["properties"]["plate"] not in ("鲁A12345", "鲁B67890")
               for row in allowed["rows"])


def test_saved_object_sets_distinguish_dynamic_conditions_from_frozen_snapshot(platform):
    wid, paths = _world(platform)
    predicate = {"field": "balance", "op": "gte", "value": 30}
    dynamic = platform.objects.save_set(wid, "admin", "高余额动态集", "Vehicle", predicate,
                                        "-balance", paths, mode="dynamic")
    snapshot = platform.objects.save_set(wid, "admin", "高余额快照", "Vehicle", predicate,
                                         "-balance", paths, mode="snapshot")
    assert dynamic["mode"] == "dynamic" and "rows" not in dynamic
    assert snapshot["mode"] == "snapshot" and snapshot["total"] == 2
    assert snapshot["snapshot_digest"]
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=[
        ObjectUpsert(type="Vehicle", id="V004", properties={
            "code": "C004", "plate": "鲁D22222", "balance": 80,
            "seen_at": "2026-12-04T10:00:00+08:00"})]))
    dynamic_now = platform.objects.get_set(wid, "admin", dynamic["set_ref"])
    frozen_now = platform.objects.get_set(wid, "admin", snapshot["set_ref"])
    assert dynamic_now["dynamic"] is True and dynamic_now["total"] == 3
    assert frozen_now["total"] == 2
    assert all(row["object"]["id"] != "V004" for row in frozen_now["rows"])
    listed = platform.objects.list_sets(wid, "admin")
    assert {row["mode"] for row in listed} >= {"dynamic", "snapshot"}


def test_object_query_http_typed_cursor_and_saved_sets(platform, http_server):
    from conftest import http_get, http_post
    wid, paths = _world(platform)
    base, _ = http_server
    status, page = http_post(base, f"/api/workspaces/{wid}/objects/query?user=admin",
        {"type_ref": "Vehicle", "predicate": {"field": "balance", "op": "gte", "value": 20},
         "sort": "-balance", "limit": 1, "paths": paths})
    assert status == 200, page
    assert page["rows"][0]["business_key"] == "C001" and page["next_cursor"]
    status, page2 = http_post(base, f"/api/workspaces/{wid}/objects/query?user=admin",
        {"type_ref": "Vehicle", "predicate": {"field": "balance", "op": "gte", "value": 20},
         "sort": "-balance", "limit": 1, "paths": paths, "cursor": page["next_cursor"]})
    assert status == 200 and page2["rows"][0]["business_key"] == "C003"
    status, saved = http_post(base, f"/api/workspaces/{wid}/objects/sets?user=admin",
        {"name": "HTTP 集合", "type_ref": "Vehicle", "mode": "snapshot",
         "predicate": {"field": "balance", "op": "gte", "value": 20},
         "paths": paths})
    assert status == 200 and saved["mode"] == "snapshot" and saved["total"] == 3
    status, got = http_get(base, f"/api/workspaces/{wid}/objects/sets/{saved['set_ref']}?user=admin")
    assert status == 200 and got["set_ref"] == saved["set_ref"]
