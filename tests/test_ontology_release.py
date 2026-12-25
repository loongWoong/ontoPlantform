"""M05.4 frozen ontology release candidates, approvals, apply and rollback."""

from __future__ import annotations

import copy

import pytest

from onto_platform.application.ontology_release import release_contract
from onto_platform.errors import ConcurrencyConflictError, ValidationError


def _draft(platform, wid, name="note", object_type="Vehicle"):
    result = platform.ontologies.draft(wid, "admin", type_patch=[
        {"object_type": object_type, "properties": [
            {"name": name, "type": "string", "description": "发布测试字段"}]}])
    return result["draft_ref"]


def _reviewer(platform, wid):
    platform.workspaces.add_member(wid, "reviewer", "editor", "admin")


def _approve(platform, wid, candidate_ref):
    request = platform.release.request_approval(wid, "admin", candidate_ref)
    return platform.release.approve(wid, "reviewer", request["approval_ref"], True, "ok")


def test_release_contract_preview_impact_approval_and_apply(platform, workspace_id):
    assert release_contract()["schema"] == "onto.ontology-release/1"
    before = copy.deepcopy(platform.ontologies.get(workspace_id, "admin"))
    platform.ctx.repo.put("rule", workspace_id, "rule_note", {
        "id": "rule_note", "workspace_id": workspace_id, "name": "备注规则",
        "object_type": "Vehicle", "condition": {"field": "note", "op": "exists"},
        "when": {}})
    platform.ctx.repo.put("application", workspace_id, "page_note", {
        "id": "page_note", "workspace_id": workspace_id, "name": "车辆备注页",
        "views": [{"id": "v", "fields": ["note"]}], "queries": {}})
    platform.ctx.repo.put("workflow_round", workspace_id, "round_note", {
        "id": "round_note", "workspace_id": workspace_id, "name": "备注评审",
        "scope": {"object_types": ["Vehicle"], "fields": ["note"]}})
    draft_ref = _draft(platform, workspace_id)
    preview = platform.release.preview(workspace_id, "admin", draft_ref)
    assert preview["candidate_ref"].startswith("onto_candidate_")
    assert preview["base_version"] == before["version"]
    assert "Vehicle.note" in preview["diff"]["properties_added"]
    assert preview["compatibility"]["compatible"] is True
    assert preview["validation_errors"] == []
    assert preview["runtime_impact"]["violation_count"] == 0
    assert any(row["id"] == "rule_note" for row in preview["affected"]["rules"])
    assert any(row["id"] == "page_note" for row in preview["affected"]["pages"])
    assert any(row["id"] == "round_note" for row in preview["affected"]["workflows"])
    assert preview["migration_plan"] == []
    assert preview["rollback_plan"]

    _reviewer(platform, workspace_id)
    approval = _approve(platform, workspace_id, preview["candidate_ref"])
    assert approval["status"] == "approved" and approval["approver"] == "reviewer"
    applied = platform.release.apply(workspace_id, "admin", preview["candidate_ref"],
                                     approval["approval_ref"])
    assert applied["status"] == "released" and applied["rolled_back"] is False
    names = {row["name"] for row in applied["checks"]}
    assert {"candidate_frozen", "approval_bound", "baseline_current",
            "draft_matches_candidate", "schema_validation", "query_replay"} <= names
    assert applied["query_replay"]["total"] == 0
    after = platform.ontologies.get(workspace_id, "admin")
    assert after["version"] == before["version"] + 1
    assert "note" in after["objects"]["Vehicle"]["properties"]
    assert applied["release_ref"] in [row["id"] for row in
        platform.ctx.repo.list("ontology_release", workspace_id)]
    record = platform.release.get_release(workspace_id, "admin", applied["release_ref"])
    assert record["status"] == "released"
    assert record["previous_definition"]["version"] == before["version"]
    assert record["new_version"] == after["version"]


def test_approval_after_draft_field_change_requires_new_preview_and_approval(platform, workspace_id):
    _reviewer(platform, workspace_id)
    ref = _draft(platform, workspace_id)
    first = platform.release.preview(workspace_id, "admin", ref)
    request = platform.release.request_approval(workspace_id, "admin", first["candidate_ref"])
    platform.release.approve(workspace_id, "reviewer", request["approval_ref"], True)
    # Edit the draft after approval: old candidate must no longer apply.
    sug = platform.ontologies.suggest(workspace_id, "admin", ref, fields=[
        {"object_type": "Vehicle", "name": "late_field", "type": "string"}])["suggestions"][0]
    platform.ontologies.accept_suggestion(workspace_id, "admin", ref, sug["id"])
    with pytest.raises(ConcurrencyConflictError, match="draft changed"):
        platform.release.apply(workspace_id, "admin", first["candidate_ref"],
                               request["approval_ref"])
    second = platform.release.preview(workspace_id, "admin", ref)
    assert second["candidate_ref"] != first["candidate_ref"]
    with pytest.raises(ValidationError, match="different candidate"):
        platform.release.apply(workspace_id, "admin", second["candidate_ref"],
                               request["approval_ref"])
    request2 = platform.release.request_approval(workspace_id, "admin", second["candidate_ref"])
    platform.release.approve(workspace_id, "reviewer", request2["approval_ref"], True)
    applied = platform.release.apply(workspace_id, "admin", second["candidate_ref"],
                                     request2["approval_ref"])
    assert applied["status"] == "released"
    assert "late_field" in platform.ontologies.get(workspace_id, "admin")["objects"]["Vehicle"]["properties"]


def test_apply_rejects_candidate_when_current_baseline_moved(platform, workspace_id):
    _reviewer(platform, workspace_id)
    ref1 = _draft(platform, workspace_id, "first_note")
    first = platform.release.preview(workspace_id, "admin", ref1)
    approval1 = _approve(platform, workspace_id, first["candidate_ref"])
    ref2 = _draft(platform, workspace_id, "second_note")
    second = platform.release.preview(workspace_id, "admin", ref2)
    approval2 = _approve(platform, workspace_id, second["candidate_ref"])
    applied = platform.release.apply(workspace_id, "admin", first["candidate_ref"],
                                     approval1["approval_ref"])
    assert applied["status"] == "released"
    with pytest.raises(ConcurrencyConflictError, match="preview baseline"):
        platform.release.apply(workspace_id, "admin", second["candidate_ref"],
                               approval2["approval_ref"])


def test_simulated_failure_restores_previous_definition_and_manual_rollback_records_event(platform, workspace_id):
    _reviewer(platform, workspace_id)
    before = copy.deepcopy(platform.ontologies.get(workspace_id, "admin"))
    ref = _draft(platform, workspace_id)
    preview = platform.release.preview(workspace_id, "admin", ref)
    approval = _approve(platform, workspace_id, preview["candidate_ref"])
    failed = platform.release.apply(workspace_id, "admin", preview["candidate_ref"],
                                    approval["approval_ref"], simulate_failure=True)
    assert failed["status"] == "rolled_back" and failed["rolled_back"] is True
    assert any(check["name"] == "query_replay" for check in failed["checks"])
    restored = platform.ontologies.get(workspace_id, "admin")
    assert restored["version"] == before["version"]
    assert "note" not in restored["objects"]["Vehicle"]["properties"]
    events = platform.ctx.repo.list("ontology_release_event", workspace_id)
    assert events and events[-1]["event"] == "rollback"
    assert events[-1]["definition_restored"] is True
    assert events[-1]["business_data_rewritten"] is False

    # The same still-approved candidate can be applied after the transient
    # failure is gone; a manual rollback then records a new separate event.
    applied = platform.release.apply(workspace_id, "admin", preview["candidate_ref"],
                                     approval["approval_ref"])
    assert applied["status"] == "released"
    rolled = platform.release.rollback(workspace_id, "admin", applied["release_ref"], "手动核对")
    assert rolled["event"] == "rollback" and rolled["definition_restored"] is True
    assert rolled["business_data_rewritten"] is False
    assert "definition/runtime only" in rolled["data_policy"]
    final = platform.ontologies.get(workspace_id, "admin")
    assert final["version"] == before["version"]
    assert "note" not in final["objects"]["Vehicle"]["properties"]
    assert platform.release.get_release(workspace_id, "admin", applied["release_ref"])["status"] == "rolled_back"


def test_release_http_preview_request_approve_apply(platform, workspace_id, http_server):
    from conftest import http_post
    base, wid = http_server
    _reviewer(platform, wid)
    ref = _draft(platform, wid, "http_note")
    status, preview = http_post(base, f"/api/workspaces/{wid}/release/preview?user=admin",
                                {"draft_ref": ref})
    assert status == 200 and preview["candidate_ref"]
    status, request = http_post(base, f"/api/workspaces/{wid}/release/request-approval?user=admin",
                                {"candidate_ref": preview["candidate_ref"]})
    assert status == 200 and request["approval_ref"]
    status, approved = http_post(base, f"/api/workspaces/{wid}/release/approve",
                                 {"user": "reviewer",
                                  "approval_ref": request["approval_ref"], "approved": True})
    assert status == 200 and approved["status"] == "approved", approved
    status, applied = http_post(base, f"/api/workspaces/{wid}/release/apply?user=admin",
                                {"candidate_ref": preview["candidate_ref"],
                                 "approval_ref": request["approval_ref"]})
    assert status == 200 and applied["status"] == "released"
    assert "http_note" in platform.ontologies.get(wid, "admin")["objects"]["Vehicle"]["properties"]
