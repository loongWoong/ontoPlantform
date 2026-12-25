"""M05.1 ontology edit drafts, suggestions and isolated save."""

from __future__ import annotations

import copy

import pytest

from onto_platform.application.ontology_edit import edit_contract
from onto_platform.errors import ConcurrencyConflictError, ValidationError


def _live(platform, wid):
    return copy.deepcopy(platform.ontologies.get(wid, "admin"))


def test_draft_type_patch_diff_and_live_version_unchanged(platform, workspace_id):
    assert edit_contract()["schema"] == "onto.ontology-edit/1"
    before = _live(platform, workspace_id)
    result = platform.ontologies.draft(workspace_id, "admin", base_version=before["version"],
                                       type_patch={"object_type": "Vehicle", "properties": [
                                           {"name": "amount", "type": "number", "unit": "元",
                                            "description": "订单金额"}]})
    assert result["draft_ref"].startswith("ontology_draft_")
    assert result["draft"]["base_version"] == before["version"]
    assert result["draft"]["objects"]["Vehicle"]["properties"]["amount"]["unit"] == "元"
    assert {"object_type": "Vehicle", "name": "amount"} in result["diff"]["added_properties"]
    assert _live(platform, workspace_id) == before
    with pytest.raises(ConcurrencyConflictError):
        platform.ontologies.draft(workspace_id, "admin", base_version=999)
    with pytest.raises(ValidationError):
        platform.ontologies.draft(workspace_id, "admin",
            type_patch={"object_type": "Vehicle", "properties": [
                {"name": "bad", "type": "money"}]})


def test_field_and_term_suggestions_have_sources_and_full_lifecycle(platform, workspace_id):
    _live_before = _live(platform, workspace_id)
    draft = platform.ontologies.draft(workspace_id, "admin")["draft"]
    ref = draft["draft_ref"]
    out = platform.ontologies.suggest(
        workspace_id, "admin", ref,
        terms=[{"term": "车子", "concept": "Vehicle"},
               {"term": "订单", "create_object": True, "object_name": "Order",
                "description": "业务订单"}],
        fields=[{"object_type": "Vehicle", "name": "amount", "type": "number",
                 "unit": "元", "description": "金额", "source": "sheet!A1"},
                {"object_type": "Vehicle", "name": "vehicle_id", "type": "string",
                 "source": "sheet!A2"}])
    suggestions = out["suggestions"]
    kinds = [row["kind"] for row in suggestions]
    assert "add_alias" in kinds and "add_object" in kinds and "add_property" in kinds
    assert "propose_identity" in kinds
    prop = next(row for row in suggestions if row["kind"] == "add_property")
    assert prop["payload"]["type"] == "number" and prop["payload"]["unit"] == "元"
    assert prop["source"] == {"kind": "field", "field": "amount", "origin": "sheet!A1"}
    alias = next(row for row in suggestions if row["kind"] == "add_alias")
    assert alias["source"]["kind"] == "business_term"
    identity_prop = next(row for row in suggestions if row["kind"] == "propose_identity")
    assert identity_prop["payload"]["fields"] == ["vehicle_id"]

    updated = platform.ontologies.accept_suggestion(workspace_id, "admin", ref, prop["id"])
    assert updated["objects"]["Vehicle"]["properties"]["amount"]["unit"] == "元"
    updated = platform.ontologies.accept_suggestion(workspace_id, "admin", ref, alias["id"])
    assert updated["vocabulary"]["车子"]["concept"] == "Vehicle"
    rejected = platform.ontologies.reject_suggestion(
        workspace_id, "admin", ref, identity_prop["id"], "暂不设标识")
    assert next(row for row in rejected["suggestions"] if row["id"] == identity_prop["id"])["status"] == "rejected"
    assert rejected["objects"]["Vehicle"]["identity"] == _live_before["objects"]["Vehicle"]["identity"]

    obj_sugg = next(row for row in suggestions if row["kind"] == "add_object")
    edited = platform.ontologies.edit_suggestion(workspace_id, "admin", ref, obj_sugg["id"],
                                                 {"description": "订单主数据"})
    assert next(row for row in edited["suggestions"] if row["id"] == obj_sugg["id"])["payload"]["description"] == "订单主数据"
    accepted = platform.ontologies.accept_suggestion(workspace_id, "admin", ref, obj_sugg["id"])
    assert "Order" in accepted["objects"]
    undone = platform.ontologies.undo(workspace_id, "admin", ref)
    assert "Order" not in undone["objects"]
    assert _live(platform, workspace_id) == _live_before


def test_ambiguous_same_name_requires_choice_and_invalid_property_rolls_back(platform, workspace_id):
    draft = platform.ontologies.draft(workspace_id, "admin",
        type_patch={"object_type": "Vehicle", "properties": [
            {"name": "amount", "type": "number", "unit": "元", "description": "金额"}]})
    ref = draft["draft_ref"]
    out = platform.ontologies.suggest(workspace_id, "admin", ref,
        fields=[{"object_type": "TollStation", "name": "amount", "type": "string",
                 "unit": "USD", "description": "站台面积"}])
    suggestion = out["suggestions"][0]
    assert suggestion["requires_choice"] is True
    assert suggestion["conflicts"][0]["object_type"] == "Vehicle"
    with pytest.raises(ValidationError, match="different meaning"):
        platform.ontologies.accept_suggestion(workspace_id, "admin", ref, suggestion["id"])
    accepted = platform.ontologies.accept_suggestion(
        workspace_id, "admin", ref, suggestion["id"], choice="define_new")
    assert "amount" in accepted["objects"]["TollStation"]["properties"]

    duplicate = platform.ontologies.suggest(workspace_id, "admin", ref,
        fields=[{"object_type": "TollStation", "name": "amount", "type": "string"}])["suggestions"][0]
    assert duplicate["kind"] == "update_property"
    bad = platform.ontologies.suggest(workspace_id, "admin", ref,
        fields=[{"object_type": "Vehicle", "name": "broken", "type": "money"}])["suggestions"][0]
    with pytest.raises(ValidationError, match="unsupported type"):
        platform.ontologies.accept_suggestion(workspace_id, "admin", ref, bad["id"])
    after = platform.ontology_edit.get(workspace_id, "admin", ref)
    assert "broken" not in after["objects"]["Vehicle"]["properties"]
    with pytest.raises(ValidationError):
        platform.ontologies.suggest(workspace_id, "admin", ref, fields=[{"name": "x"}])


def test_incompatible_update_requires_confirmation(platform, workspace_id):
    draft = platform.ontologies.draft(workspace_id, "admin")
    ref = draft["draft_ref"]
    suggestion = platform.ontologies.suggest(workspace_id, "admin", ref,
        fields=[{"object_type": "Vehicle", "name": "balance", "type": "string"}])["suggestions"][0]
    assert suggestion["kind"] == "update_property"
    assert suggestion["compatibility"]["status"] == "requires_confirmation"
    with pytest.raises(ValidationError, match="confirm_breaking"):
        platform.ontologies.accept_suggestion(workspace_id, "admin", ref, suggestion["id"])
    changed = platform.ontologies.accept_suggestion(
        workspace_id, "admin", ref, suggestion["id"], edits={"confirm_breaking": True})
    assert changed["objects"]["Vehicle"]["properties"]["balance"]["type"] == "string"


def test_save_draft_does_not_touch_live_version(platform, workspace_id):
    before = _live(platform, workspace_id)
    draft = platform.ontologies.draft(workspace_id, "admin",
        type_patch={"object_type": "Vehicle", "properties": [
            {"name": "amount", "type": "number", "unit": "元"}]})
    ref = draft["draft_ref"]
    saved = platform.ontologies.save_draft(workspace_id, "admin", ref)
    assert saved["live_unchanged"] is True
    assert saved["saved_ref"].startswith("ontology_saved_")
    assert saved["saved"]["objects"]["Vehicle"]["properties"]["amount"]["unit"] == "元"
    assert saved["draft"]["status"] == "saved" and saved["draft"]["saved_ref"] == saved["saved_ref"]
    assert _live(platform, workspace_id) == before
    assert platform.ctx.repo.get("ontology_saved_draft", workspace_id, saved["saved_ref"]) is not None


def test_ontology_draft_http_roundtrip(platform, workspace_id, http_server):
    from conftest import http_get, http_post
    base, wid = http_server
    before = _live(platform, wid)
    status, created = http_post(base, f"/api/workspaces/{wid}/ontology/drafts?user=admin",
                                {"type_patch": {"object_type": "Vehicle", "properties": [
                                    {"name": "amount", "type": "number", "unit": "元"}]}})
    assert status == 200 and created["draft_ref"]
    ref = created["draft_ref"]
    status, detailed = http_get(base, f"/api/workspaces/{wid}/ontology/drafts/{ref}?user=admin")
    assert status == 200 and "amount" in detailed["objects"]["Vehicle"]["properties"]
    status, suggestions = http_post(
        base, f"/api/workspaces/{wid}/ontology/drafts/{ref}/suggest?user=admin",
        {"fields": [{"object_type": "Vehicle", "name": "new_field", "type": "string"}]})
    assert status == 200 and suggestions["suggestions"]
    sid = suggestions["suggestions"][0]["id"]
    status, accepted = http_post(
        base, f"/api/workspaces/{wid}/ontology/drafts/{ref}/suggestions/{sid}/accept?user=admin", {})
    assert status == 200 and "new_field" in accepted["objects"]["Vehicle"]["properties"]
    status, saved = http_post(
        base, f"/api/workspaces/{wid}/ontology/drafts/{ref}/save?user=admin", {})
    assert status == 200 and saved["saved_ref"]
    assert _live(platform, wid) == before
