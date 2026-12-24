"""Q01: unified materialized/virtual object read protocol and identity merge."""

from __future__ import annotations

import pytest

from onto_platform.errors import ValidationError
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta
from tests.conftest import http_post, seed_workspace


def _world(platform, external_balance=100, external_code=True):
    wid = platform.workspaces.create("统一对象读取", actor="admin")["id"]
    platform.ontologies.create(wid, "车辆", "admin")
    platform.ontologies.upsert_object(
        wid, "admin", "Vehicle",
        properties=[
            {"name": "code", "type": "string", "required": True},
            {"name": "plate", "type": "string", "required": True},
            {"name": "balance", "type": "number"},
        ],
        identity=["code"])
    platform.ontologies.publish(wid, "admin")
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=[
        ObjectUpsert(type="Vehicle", id="V001", properties={
            "code": "C001", "plate": "鲁A12345", "balance": 100}),
        ObjectUpsert(type="Vehicle", id="V002", properties={
            "code": "C002", "plate": "鲁B67890", "balance": 20}),
    ]))
    rows = [
        {"code": "C001", "plate": "鲁A12345",
         "balance": external_balance},
        {"code": "C002", "plate": "鲁B67890", "balance": 20},
    ]
    source = platform.data.connect_source(
        wid, "admin", "外部车辆", "static",
        assets=[{"name": "vehicles", "config": {"rows": rows}}])
    aid = platform.applications.create(wid, "admin", "外部车辆应用")["id"]
    platform.applications.add_query(
        wid, aid, "admin", "vehicles_ext", "Vehicle")
    root = {
        "object_type": "Vehicle", "source_id": source["id"],
        "asset": "vehicles", "id_field": "code",
        "fields": [
            {"property": "plate", "source_field": "plate"},
            {"property": "balance", "source_field": "balance"},
        ],
    }
    platform.applications.read_plans.configure(
        wid, aid, "admin", "vehicles_ext", {
            "root": root, "readers": ["admin"], "params": {}, "joins": {},
        })
    paths = [
        {"kind": "runtime"},
        {"kind": "virtual", "app_id": aid, "alias": "vehicles_ext", "params": {}},
    ]
    return wid, aid, paths


def test_merge_by_declared_identity_counts_each_business_key_once(platform):
    wid, aid, paths = _world(platform)
    result = platform.unified_objects(wid, "admin", "Vehicle", paths=paths)
    assert result["identity"] == ["code"]
    assert result["identity_source"] == "ontology"
    assert result["raw_returned"] == 4
    assert result["total"] == 2
    assert result["duplicate_groups"] == 2
    assert result["merged_duplicates"] == 2
    assert result["conflict_count"] == 0
    records = {row["business_key"]: row for row in result["records"]}
    assert set(records) == {"C001", "C002"}
    chosen = records["C001"]
    assert chosen["object"]["id"] == "V001"
    assert chosen["object"]["properties"]["code"] == "C001"
    assert [path["kind"] for path in chosen["paths"]] == [
        "runtime", "virtual"]
    assert chosen["selection"]["path_id"] == "runtime"
    assert chosen["selection"]["reason"] == "preferred_path_same_identity"
    assert [path["returned"] for path in result["read_paths"]] == [2, 2]
    assert result["read_paths"][1]["app_id"] == aid
    assert result["read_paths"][1]["revision"]
    # Virtual-only reads keep the same business identity and still count two.
    only = platform.unified_objects(
        wid, "admin", "Vehicle",
        paths=[{"kind": "virtual", "app_id": aid, "alias": "vehicles_ext",
                "params": {}}])
    assert only["total"] == 2
    assert only["raw_returned"] == 2
    assert only["records"][0]["business_key"] == "C001"
    assert only["records"][0]["selection"]["reason"] == "only_read_path"


def test_unified_filter_and_offset_pagination_after_dedupe(platform):
    wid, aid, paths = _world(platform)
    high = platform.unified_objects(
        wid, "admin", "Vehicle", paths=paths,
        filters={"balance__gt": 50})
    assert high["total"] == 1 and high["raw_returned"] == 4
    assert high["records"][0]["business_key"] == "C001"
    page1 = platform.unified_objects(
        wid, "admin", "Vehicle", paths=paths, limit=1)
    assert page1["total"] == 2 and page1["returned"] == 1
    assert page1["has_more"] is True and page1["next_offset"] == 1
    assert page1["records"][0]["business_key"] == "C001"
    page2 = platform.unified_objects(
        wid, "admin", "Vehicle", paths=paths, limit=1, offset=1)
    assert page2["has_more"] is False and page2["next_offset"] is None
    assert page2["records"][0]["business_key"] == "C002"
    with pytest.raises(ValidationError, match="unknown filter property"):
        platform.unified_objects(
            wid, "admin", "Vehicle", paths=paths,
            filters={"missing__eq": 1})
    with pytest.raises(ValidationError, match="unsupported filter operator"):
        platform.unified_objects(
            wid, "admin", "Vehicle", paths=paths,
            filters={"balance__nope": 1})


def test_conflicting_property_is_explicit_but_not_double_counted(platform):
    wid, aid, paths = _world(platform, external_balance=999)
    result = platform.unified_objects(wid, "admin", "Vehicle", paths=paths)
    assert result["total"] == 2 and result["raw_returned"] == 4
    record = next(row for row in result["records"]
                  if row["business_key"] == "C001")
    assert record["selection"]["path_id"] == "runtime"
    assert record["selection"]["reason"] == "preferred_path_with_conflict"
    assert record["conflicts"] and record["conflicts"][0]["fields"] == ["balance"]
    assert record["conflicts"][0]["object"]["properties"]["balance"] == 999
    assert result["conflict_count"] == 1


def test_runtime_only_falls_back_to_object_id_identity(platform):
    wid = seed_workspace(platform)
    result = platform.unified_objects(
        wid, "admin", "Vehicle", paths=[{"kind": "runtime"}])
    assert result["identity"] == ["$id"]
    assert result["identity_source"] == "runtime_id"
    assert result["total"] == 2
    assert all(row["paths"][0]["kind"] == "runtime"
               for row in result["records"])
    assert all(row["selection"]["reason"] == "only_read_path"
               for row in result["records"])


def test_unified_query_is_exposed_over_http(http_server):
    base, wid = http_server
    status, body = http_post(
        base, f"/api/workspaces/{wid}/objects/query",
        {"object_type": "Vehicle", "limit": 1, "offset": 0,
         "paths": [{"kind": "runtime"}]})
    assert status == 200, body
    assert body["object_type"] == "Vehicle"
    assert body["total"] == 2
    assert body["returned"] == 1 and body["has_more"] is True
    assert body["records"][0]["selection"]["reason"] == "only_read_path"
