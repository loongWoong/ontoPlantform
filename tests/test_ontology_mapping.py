"""M05.3 mapping validation, composite keys and scoped external handoff."""

from __future__ import annotations

import json

import pytest

from onto_platform.application.ontology_mapping import mapping_contract
from onto_platform.errors import ConcurrencyConflictError, ValidationError


ROWS = [
    {"vid": "V1", "site": "S1", "label_raw": "abc", "amount": "12.5"},
    {"vid": "V1", "site": "S2", "label_raw": "def", "amount": "13"},
    {"vid": " V3 ", "site": "S3", "label_raw": "ghi", "amount": None},
    {"vid": "V4", "site": "S4", "label_raw": None, "amount": "5"},
]

FIELDS = [
    {"source_field": "vid", "target_property": "vehicle_id", "transform": "trim",
     "null_policy": "error"},
    {"source_field": "site", "target_property": "site_id", "null_policy": "error"},
    {"source_field": "label_raw", "target_property": "label", "transform": "upper",
     "null_policy": "default", "default": "UNKNOWN"},
    {"source_field": "amount", "target_property": "amount", "transform": "float",
     "null_policy": "nullable"},
]


def _snapshot(platform, wid):
    source = platform.data.connect_source(
        wid, "admin", "车辆源", "static",
        assets=[{"name": "vehicles", "config": {"rows": ROWS}}])
    result = platform.data.discover(wid, "admin", source["id"], limit=20)
    return source, result["snapshot_ref"]


def _draft(platform, wid):
    result = platform.ontologies.draft(wid, "admin", type_patch=[
        {"object_type": "Vehicle", "properties": [
            {"name": "vehicle_id", "type": "string", "required": True},
            {"name": "site_id", "type": "string", "required": True},
            {"name": "label", "type": "string"},
            {"name": "amount", "type": "number"},
        ], "identity": ["vehicle_id"]}])
    return result["draft_ref"]


def test_mapping_contract_configures_field_level_mapping_and_shows_before_after(platform, workspace_id):
    assert mapping_contract()["schema"] == "onto.ontology-mapping/1"
    source, snapshot_ref = _snapshot(platform, workspace_id)
    ref = _draft(platform, workspace_id)
    spec = platform.mapping.configure(
        workspace_id, "admin", ref, snapshot_ref, FIELDS,
        key_fields=["vehicle_id"], asset="vehicles", target_type="Vehicle")
    assert spec["draft_ref"] == ref and spec["snapshot_ref"] == snapshot_ref
    assert spec["asset"] == "vehicles" and spec["target_type"] == "Vehicle"
    assert spec["version"] == 1
    by_target = {row["target_property"]: row for row in spec["fields"]}
    assert by_target["vehicle_id"]["source_field"] == "vid"
    assert by_target["vehicle_id"]["transform"] == "trim"
    assert by_target["vehicle_id"]["is_key"] is True
    assert by_target["label"]["null_policy"] == "default"
    assert by_target["label"]["default"] == "UNKNOWN"
    assert by_target["amount"]["transform"] == "float"
    report = platform.mapping.validate(workspace_id, "admin", ref, snapshot_ref,
                                       ["vehicle_id"])
    assert report["draft_ref"] == ref and report["snapshot_ref"] == snapshot_ref
    assert report["draft_digest"] and report["snapshot_digest"]
    assert any(blocker["code"] == "duplicate_key" for blocker in report["blockers"])
    fields = {row["target_property"]: row for row in report["fields"]}
    assert fields["label"]["samples"][0]["before"] == "abc"
    assert fields["label"]["samples"][0]["after"] == "ABC"
    assert fields["label"]["samples"][3]["after"] == "UNKNOWN"
    assert fields["vehicle_id"]["samples"][2]["before"] == " V3 "
    assert fields["vehicle_id"]["samples"][2]["after"] == "V3"
    assert fields["amount"]["samples"][2]["after"] is None
    stored = platform.ctx.repo.get("mapping_validation_report", workspace_id,
                                   report["report_ref"])
    assert stored["draft_digest"] == report["draft_digest"]
    assert source["id"] == platform.ctx.repo.get("source_snapshot", workspace_id, snapshot_ref)["connection_ref"]


def test_composite_key_requires_confirmation_then_validation_continues(platform, workspace_id):
    _source, snapshot_ref = _snapshot(platform, workspace_id)
    ref = _draft(platform, workspace_id)
    platform.mapping.configure(workspace_id, "admin", ref, snapshot_ref, FIELDS,
                               key_fields=["vehicle_id"], asset="vehicles",
                               target_type="Vehicle")
    pending = platform.mapping.validate(workspace_id, "admin", ref, snapshot_ref,
                                        ["vehicle_id", "site_id"])
    assert any(blocker["code"] == "composite_key_unconfirmed" for blocker in pending["blockers"])
    assert pending["valid"] is False
    # The explicit human confirmation is bound to exactly these composite fields.
    confirmed = platform.mapping.confirm_keys(workspace_id, "admin", ref,
                                              ["vehicle_id", "site_id"])
    assert confirmed["confirmed_key_fields"] == ["vehicle_id", "site_id"]
    assert confirmed["confirmed_by"] == "admin"
    report = platform.mapping.validate(workspace_id, "admin", ref, snapshot_ref,
                                       ["vehicle_id", "site_id"])
    assert report["valid"] is True and report["blockers"] == []
    assert report["key_fields"] == ["vehicle_id", "site_id"]
    assert report["confirmed_key_fields"] == ["vehicle_id", "site_id"]


def test_bad_mapping_fields_transforms_nulls_and_required_properties_are_blocked(platform, workspace_id):
    _source, snapshot_ref = _snapshot(platform, workspace_id)
    ref = _draft(platform, workspace_id)
    platform.mapping.configure(
        workspace_id, "admin", ref, snapshot_ref,
        [{"source_field": "missing", "target_property": "vehicle_id"},
         {"source_field": "amount", "target_property": "amount",
          "transform": "int", "null_policy": "error"},
         {"source_field": "label_raw", "target_property": "not_a_property",
          "transform": "upper"}],
        key_fields=["vehicle_id"], asset="vehicles", target_type="Vehicle")
    report = platform.mapping.validate(workspace_id, "admin", ref, snapshot_ref,
                                       ["vehicle_id"])
    codes = {blocker["code"] for blocker in report["blockers"]}
    assert {"source_field_missing", "target_property_missing", "null_value",
            "required_property_unmapped"} <= codes
    with pytest.raises(ValidationError):
        platform.mapping.configure(workspace_id, "admin", ref, snapshot_ref,
            [{"source_field": "vid", "target_property": "vehicle_id"},
             {"source_field": "site", "target_property": "vehicle_id"}],
            asset="vehicles", target_type="Vehicle")


def test_handoff_is_scoped_redacts_credentials_and_rejects_old_draft_version(platform, workspace_id):
    source, snapshot_ref = _snapshot(platform, workspace_id)
    ref = _draft(platform, workspace_id)
    platform.mapping.configure(workspace_id, "admin", ref, snapshot_ref, FIELDS,
                               key_fields=["vehicle_id"], asset="vehicles",
                               target_type="Vehicle")
    platform.mapping.confirm_keys(workspace_id, "admin", ref, ["vehicle_id", "site_id"])
    platform.workspaces.add_member(workspace_id, "bob", "editor", "admin")
    task_id = "mapping-handoff-1"
    handed = platform.mapping.handoff(workspace_id, "admin", task_id, ref,
                                      "user:bob", scopes=["task.read", "input.write"],
                                      expires_at="2099-01-01T00:00:00+00:00")
    grant_ref = handed["grant_ref"]
    view = platform.mapping.load_authorized(workspace_id, "bob", task_id, grant_ref)
    assert view["task_id"] == task_id and view["draft_ref"] == ref
    assert view["snapshot_ref"] == snapshot_ref
    assert view["draft_version"] == handed["draft_digest"]
    assert view["mapping"]["key_fields"] == ["vehicle_id", "site_id"]
    text = json.dumps(view, ensure_ascii=False)
    assert "credential_ref" not in text and "config" not in text
    assert "amount" in text  # mapping metadata is visible
    old_digest = view["draft_version"]
    old_report = handed["report_ref"]

    # A new draft suggestion changes the draft version; old submission is stale.
    sugg = platform.ontologies.suggest(workspace_id, "admin", ref, fields=[
        {"object_type": "Vehicle", "name": "note", "type": "string"}])["suggestions"][0]
    platform.ontologies.accept_suggestion(workspace_id, "admin", ref, sugg["id"])
    with pytest.raises(ConcurrencyConflictError):
        platform.mapping.submit(workspace_id, "bob", task_id, grant_ref, ref,
                                old_digest, report_ref=old_report)
    newer = platform.mapping.load_authorized(workspace_id, "bob", task_id, grant_ref)
    assert newer["draft_version"] != old_digest
    with pytest.raises(ConcurrencyConflictError):
        platform.mapping.submit(workspace_id, "bob", task_id, grant_ref, ref,
                                newer["draft_version"], report_ref=old_report)
    fresh_report = platform.mapping.validate(workspace_id, "admin", ref, snapshot_ref,
                                             ["vehicle_id", "site_id"])
    accepted = platform.mapping.submit(workspace_id, "bob", task_id, grant_ref, ref,
                                       newer["draft_version"],
                                       report_ref=fresh_report["report_ref"])
    assert accepted["valid"] is True and accepted["task_id"] == task_id


def test_mapping_http_roundtrip(platform, workspace_id, http_server):
    from conftest import http_post
    base, wid = http_server
    _source, snapshot_ref = _snapshot(platform, wid)
    ref = _draft(platform, wid)
    status, spec = http_post(base, f"/api/workspaces/{wid}/mapping/configure?user=admin",
        {"draft_ref": ref, "snapshot_ref": snapshot_ref, "fields": FIELDS,
         "key_fields": ["vehicle_id"], "asset": "vehicles", "target_type": "Vehicle"})
    assert status == 200 and spec["version"] == 1
    status, pending = http_post(base, f"/api/workspaces/{wid}/mapping/validate?user=admin",
        {"draft_ref": ref, "snapshot_ref": snapshot_ref,
         "key_fields": ["vehicle_id", "site_id"]})
    assert status == 200 and any(b["code"] == "composite_key_unconfirmed" for b in pending["blockers"])
    status, confirmed = http_post(base, f"/api/workspaces/{wid}/mapping/confirm-keys?user=admin",
        {"draft_ref": ref, "key_fields": ["vehicle_id", "site_id"]})
    assert status == 200 and confirmed["confirmed_key_fields"] == ["vehicle_id", "site_id"]
    status, report = http_post(base, f"/api/workspaces/{wid}/mapping/validate?user=admin",
        {"draft_ref": ref, "snapshot_ref": snapshot_ref,
         "key_fields": ["vehicle_id", "site_id"]})
    assert status == 200 and report["valid"] is True
