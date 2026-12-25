"""M05.2 relation checks, multi-path explanation and pinned path selection."""

from __future__ import annotations

import pytest

from onto_platform.application.ontology_relations import relation_contract
from onto_platform.errors import ValidationError


def _draft(platform, wid):
    result = platform.ontologies.draft(wid, "admin", type_patch=[
        {"object_type": "TollStation", "properties": [
            {"name": "station_id", "type": "string"}], "identity": ["station_id"]},
        {"object_type": "Operator", "description": "运营单位", "properties": [
            {"name": "operator_id", "type": "string"},
            {"name": "name", "type": "string"},
            {"name": "operator_rank", "type": "integer"}],
         "identity": ["operator_id"]},
        {"object_type": "Region", "description": "片区", "properties": [
            {"name": "region_id", "type": "string"},
            {"name": "operator_id", "type": "string"}], "identity": ["region_id"]},
    ])
    return result["draft_ref"]


def test_relation_contract_and_check_validates_endpoints_keys_and_cardinality(platform, workspace_id):
    assert relation_contract()["schema"] == "onto.ontology-relation/1"
    ref = _draft(platform, workspace_id)
    missing = platform.relation.check(workspace_id, "admin", ref,
                                      ["Ghost", "Operator"], "many-to-one")
    assert missing["paths"] == []
    assert any(v["code"] == "missing_endpoint" for v in missing["violations"])
    bad_key = platform.relation.check(
        workspace_id, "admin", ref, ["TollStation", "Operator"], "many-to-one",
        keys=["station_id", "missing_key"])
    assert any(v["code"] == "missing_key_field" for v in bad_key["violations"])
    mismatch = platform.relation.check(
        workspace_id, "admin", ref, ["TollStation", "Operator"], "many-to-one",
        keys=["station_id", "operator_rank"])
    assert any(v["code"] == "key_type_mismatch" for v in mismatch["violations"])
    invalid = platform.relation.check(workspace_id, "admin", ref,
                                      ["TollStation", "Operator"], "bad-cardinality")
    assert any(v["code"] == "invalid_cardinality" for v in invalid["violations"])
    no_path = platform.relation.check(workspace_id, "admin", ref,
                                      ["TollStation", "Operator"], "many-to-one")
    assert any(v["code"] == "no_path" for v in no_path["violations"])
    with pytest.raises(ValidationError):
        platform.relation.check(workspace_id, "admin", ref, "bad", "many-to-one")


def test_direct_and_two_hop_paths_are_both_shown_and_pinned_selection_is_fixed(platform, workspace_id):
    ref = _draft(platform, workspace_id)
    platform.relation.define(
        workspace_id, "admin", ref, "operated_by", ["TollStation", "Operator"],
        "many-to-one", inverse_name="operates", description="收费站直接归属运营单位",
        keys=["station_id", "operator_id"])
    platform.relation.define(
        workspace_id, "admin", ref, "belongs_to", ["TollStation", "Region"],
        "many-to-one", inverse_name="contains_stations", description="收费站属于片区",
        keys=["station_id", "region_id"])
    platform.relation.define(
        workspace_id, "admin", ref, "manages", ["Region", "Operator"],
        "many-to-one", inverse_name="manages_regions", description="片区由运营单位管理",
        keys=["operator_id", "operator_id"])
    checked = platform.relation.check(
        workspace_id, "admin", ref, ["TollStation", "Operator"], "many-to-one")
    paths = checked["paths"]
    assert len(paths) == 2 and checked["requires_choice"] is True
    assert checked["auto_selected"] is None
    assert any(v["code"] == "multiple_paths" for v in checked["violations"])
    assert sorted(path["hops"] for path in paths) == [1, 2]
    direct = next(path for path in paths if path["hops"] == 1)
    indirect = next(path for path in paths if path["hops"] == 2)
    assert direct["edges"][0]["relation"] == "operated_by"
    assert [edge["relation"] for edge in indirect["edges"]] == ["belongs_to", "manages"]
    assert "Region" in indirect["semantics"][0]
    assert checked["samples"].keys() == {"source", "target"}

    selection = platform.relation.select_path(
        workspace_id, "admin", ref, "TollStation", "Operator", indirect["path_id"])
    assert selection["path_id"] == indirect["path_id"]
    assert selection["path_version"].startswith("pathver_")
    assert len(selection["edges"]) == 2
    pinned = platform.relation.check(
        workspace_id, "admin", ref, ["TollStation", "Operator"], "many-to-one",
        path_version=selection["path_version"])
    assert pinned["pinned"] is True
    assert len(pinned["paths"]) == 1
    assert pinned["paths"][0]["path_id"] == indirect["path_id"]
    assert platform.relation.selected_path(
        workspace_id, "admin", ref, "TollStation", "Operator")["path_version"] == selection["path_version"]
    with pytest.raises(ValidationError):
        platform.relation.select_path(workspace_id, "admin", ref, "TollStation", "Operator", "path_missing")


def test_duplicate_relation_cardinality_conflict_and_explicit_update(platform, workspace_id):
    ref = _draft(platform, workspace_id)
    platform.relation.define(
        workspace_id, "admin", ref, "operated_by", ["TollStation", "Operator"],
        "many-to-one", inverse_name="operates", keys=["station_id", "operator_id"])
    with pytest.raises(ValidationError, match="already exists"):
        platform.relation.define(
            workspace_id, "admin", ref, "operated_by", ["TollStation", "Operator"],
            "many-to-one", inverse_name="operates", keys=["station_id", "operator_id"])
    conflict = platform.relation.check(
        workspace_id, "admin", ref, ["TollStation", "Operator"], "one-to-one",
        name="operated_by", inverse="operates")
    assert any(v["code"] == "cardinality_conflict" for v in conflict["violations"])
    updated = platform.relation.define(
        workspace_id, "admin", ref, "operated_by", ["TollStation", "Operator"],
        "many-to-one", inverse_name="operates", keys=["station_id", "operator_id"],
        description="更新说明", mode="update")
    relation = updated["relations"]["operated_by"]
    assert relation["description"] == "更新说明"
    assert relation["source_key"] == "station_id" and relation["target_key"] == "operator_id"


def test_relation_http_check_define_select_and_selected_path(platform, workspace_id, http_server):
    from conftest import http_get, http_post
    base, wid = http_server
    status, created = http_post(base, f"/api/workspaces/{wid}/ontology/drafts?user=admin",
                                {"type_patch": [
                                    {"object_type": "TollStation", "properties": [
                                        {"name": "station_id", "type": "string"}]},
                                    {"object_type": "Operator", "properties": [
                                        {"name": "operator_id", "type": "string"}]},
                                ]})
    assert status == 200
    ref = created["draft_ref"]
    status, defined = http_post(
        base, f"/api/workspaces/{wid}/ontology/drafts/{ref}/relations/define?user=admin",
        {"name": "operated_by", "endpoints": ["TollStation", "Operator"],
         "cardinality": "many-to-one", "inverse_name": "operates",
         "keys": ["station_id", "operator_id"]})
    assert status == 200 and "operated_by" in defined["relations"]
    status, checked = http_post(
        base, f"/api/workspaces/{wid}/ontology/drafts/{ref}/relations/check?user=admin",
        {"endpoints": ["TollStation", "Operator"], "cardinality": "many-to-one"})
    assert status == 200 and len(checked["paths"]) == 1
    path_id = checked["paths"][0]["path_id"]
    status, selected = http_post(
        base, f"/api/workspaces/{wid}/ontology/drafts/{ref}/paths/select?user=admin",
        {"source": "TollStation", "target": "Operator", "path_id": path_id})
    assert status == 200 and selected["path_id"] == path_id
    status, pinned = http_get(
        base, f"/api/workspaces/{wid}/ontology/drafts/{ref}/paths?source=TollStation&target=Operator&user=admin")
    assert status == 200 and pinned["path_version"] == selected["path_version"]
