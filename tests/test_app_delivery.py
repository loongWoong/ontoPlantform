"""M08.4 app bundle publishing, rollback, role preview and guarded exports."""

from __future__ import annotations

import json
from urllib.parse import quote

import pytest

from onto_platform.application.app_delivery import app_delivery_contract
from onto_platform.errors import AccessDeniedError, ValidationError
from conftest import http_get, http_post, seed_workspace


def _artifact(platform, wid):
    ref = "query_app_rank"
    platform.ctx.repo.put("saved_query", wid, ref, {
        "id": ref, "query_ref": ref, "workspace_id": wid, "version": 1,
        "kind": "metric", "metric_version": "fee@v1", "dimensions": ["unit"],
        "sort": "-value",
        "window": {"start": "2026-12-18T00:00:00+00:00",
                   "end": "2026-12-25T00:00:00+00:00"},
        "detail_filter": {"field": "region", "op": "eq", "value": "华东"},
        "post_filter": {"field": "value", "op": "gt", "value": 10000},
        "evidence_ref": "query_evidence_app_rank",
        "result_ref": "metric_result_app_rank",
        "result": {"unit": "元",
                   "columns": ["unit", "value", "secret_margin", "owner_phone"],
                   "rows": [
                       {"unit": "一队", "value": 16000.0, "secret_margin": 9.5,
                        "owner_phone": "13800000000"},
                       {"unit": "二队", "value": 12000.0, "secret_margin": 7.1,
                        "owner_phone": "13900000000"}]},
    })
    planned = platform.page_plan.plan(wid, "admin", {
        "question": "收费异常排行", "dimensions": ["unit"], "metrics": ["fee"]},
        None, [ref])
    compiled = platform.view.compile(wid, "admin", planned["page_draft_ref"], "0.1.0")
    assert compiled["status"] == "compiled", compiled
    return compiled["artifact_ref"]


def _roles():
    return [
        {"name": "owner", "hidden_columns": []},
        {"name": "editor", "hidden_columns": ["owner_phone"]},
        {"name": "viewer", "hidden_columns": ["secret_margin", "owner_phone"]},
    ]


def _bundle(platform, wid, artifact_ref, *, name="收费异常应用", navigation=None):
    return platform.app.bundle(
        wid, "admin", name, [artifact_ref],
        navigation=navigation or [{"id": "home", "title": "收费异常排行",
                                   "artifact_ref": artifact_ref}],
        roles=_roles(), description="收费异常处置应用")


def test_bundle_role_preview_approval_and_publish_pointer(platform):
    assert app_delivery_contract()["schema"] == "onto.app-delivery/1"
    wid = seed_workspace(platform)
    platform.workspaces.add_member(wid, "reviewer", "editor", "admin")
    artifact_ref = _artifact(platform, wid)
    bundle = _bundle(platform, wid, artifact_ref)
    assert bundle["status"] == "candidate"
    assert bundle["artifacts"][0]["artifact_ref"] == artifact_ref
    assert bundle["artifacts"][0]["artifact_digest"]
    assert bundle["query_refs"] == ["query_app_rank"]
    dep = bundle["query_dependencies"][0]
    assert dep["query_ref"] == "query_app_rank"
    assert set(dep["columns"]) == {"unit", "value", "secret_margin", "owner_phone"}
    assert bundle["bundle_digest"] and bundle["query_digest"] and bundle["artifact_digest"]
    preview = platform.app.role_preview(wid, "admin", bundle["bundle_ref"], "viewer")
    assert preview["allowed"] is True
    assert preview["queries"][0]["columns"] == ["unit", "value"]
    assert preview["queries"][0]["preview_rows"][0] == {"unit": "一队", "value": 16000.0}
    assert "secret_margin" not in preview["queries"][0]["preview_rows"][0]
    request = platform.app.request_publish_approval(
        wid, "admin", bundle["bundle_ref"])
    with pytest.raises(ValidationError, match="different editor"):
        platform.app.approve_publish(wid, "admin", request["approval_ref"], True)
    approved = platform.app.approve_publish(
        wid, "reviewer", request["approval_ref"], True, "同意发布")
    assert approved["status"] == "approved"
    with pytest.raises(ValidationError):
        platform.app.publish(wid, "admin", bundle["bundle_ref"], None)
    with pytest.raises(AccessDeniedError):
        platform.app.publish(wid, "reviewer", bundle["bundle_ref"],
                             request["approval_ref"])
    published = platform.app.publish(wid, "admin", bundle["bundle_ref"],
                                     request["approval_ref"])
    assert published["published_ref"] and published["previous_ref"] is None
    resolved = platform.app.resolve(wid, "admin", "收费异常应用")
    assert resolved["published_ref"] == published["published_ref"]
    assert resolved["bundle_digest"] == bundle["bundle_digest"]
    assert resolved["artifact_digest"] == bundle["artifact_digest"]
    assert resolved["query_dependencies"] == bundle["query_dependencies"]
    got = platform.app.get_published(wid, "viewer", published["published_ref"]) \
        if platform.ctx.repo.get("membership", wid, "viewer") else \
        platform.app.get_published(wid, "admin", published["published_ref"])
    assert got["published_ref"] == published["published_ref"]


def test_new_publish_keeps_old_version_accessible_failed_publish_keeps_pointer_and_rollback(platform):
    wid = seed_workspace(platform)
    platform.workspaces.add_member(wid, "reviewer", "editor", "admin")
    artifact_ref = _artifact(platform, wid)
    bundle_v1 = _bundle(platform, wid, artifact_ref,
                        navigation=[{"id": "home", "title": "V1"}])
    req1 = platform.app.request_publish_approval(wid, "admin", bundle_v1["bundle_ref"])
    platform.app.approve_publish(wid, "reviewer", req1["approval_ref"], True)
    v1 = platform.app.publish(wid, "admin", bundle_v1["bundle_ref"], req1["approval_ref"])
    v1_ref = v1["published_ref"]
    bundle_v2 = _bundle(platform, wid, artifact_ref,
                        navigation=[{"id": "home", "title": "V2"},
                                    {"id": "rank", "title": "排行"}])
    assert bundle_v2["bundle_digest"] != bundle_v1["bundle_digest"]
    with pytest.raises(ValidationError):
        platform.app.publish(wid, "admin", bundle_v2["bundle_ref"], None)
    assert platform.app.resolve(wid, "admin", "收费异常应用")["published_ref"] == v1_ref
    req2 = platform.app.request_publish_approval(wid, "admin", bundle_v2["bundle_ref"])
    platform.app.approve_publish(wid, "reviewer", req2["approval_ref"], True)
    v2 = platform.app.publish(wid, "admin", bundle_v2["bundle_ref"], req2["approval_ref"])
    assert v2["previous_ref"] == v1_ref
    assert platform.app.resolve(wid, "admin", "收费异常应用")["published_ref"] == v2["published_ref"]
    old = platform.app.get_published(wid, "admin", v1_ref)
    assert old["status"] == "superseded"
    assert old["published_ref"] == v1_ref and old["navigation"][0]["title"] == "V1"
    assert old["bundle_digest"] == bundle_v1["bundle_digest"]
    rolled = platform.app.rollback(wid, "admin", "收费异常应用")
    assert rolled["published_ref"] == v1_ref and rolled["previous_ref"] == v2["published_ref"]
    assert platform.app.resolve(wid, "admin", "收费异常应用")["published_ref"] == v1_ref
    assert platform.app.get_published(wid, "admin", v2["published_ref"])["status"] == "superseded"


def test_export_hidden_columns_current_role_mask_revocation_and_expiry(platform):
    wid = seed_workspace(platform)
    platform.workspaces.add_member(wid, "viewer_user", "viewer", "admin")
    platform.workspaces.add_member(wid, "editor_user", "editor", "admin")
    artifact_ref = _artifact(platform, wid)
    bundle = _bundle(platform, wid, artifact_ref)
    bundle_ref = bundle["bundle_ref"]
    exported = platform.app.export(wid, "admin", bundle_ref, "viewer", ttl_seconds=600)
    export_ref = exported["export_ref"]
    token = exported["token"]
    assert exported["expires_at"] and export_ref in exported["share_link"]
    assert token in exported["share_link"]
    section = exported["sections"][0]
    assert section["columns"] == ["unit", "value"]
    assert all("secret_margin" not in row and "owner_phone" not in row
               for row in section["rows"])
    with pytest.raises(AccessDeniedError):
        platform.app.download(wid, "viewer_user", export_ref, "invalid-token")
    downloaded = platform.app.download(wid, "viewer_user", export_ref, token)
    assert downloaded["columns_by_query"]["query_app_rank"] == ["unit", "value"]
    assert downloaded["sections"][0]["rows"][0] == {"unit": "一队", "value": 16000.0}
    assert "secret_margin" not in json.dumps(downloaded["sections"], ensure_ascii=False)
    assert "owner_phone" not in json.dumps(downloaded["sections"], ensure_ascii=False)
    # An editor export may include secret_margin, but downgrading the actor
    # before download must re-apply the current viewer mask.
    editor_export = platform.app.export(wid, "admin", bundle_ref, "editor", ttl_seconds=600)
    ed_download = platform.app.download(wid, "editor_user", editor_export["export_ref"],
                                        editor_export["token"])
    assert "secret_margin" in ed_download["columns_by_query"]["query_app_rank"]
    platform.workspaces.add_member(wid, "editor_user", "viewer", "admin")
    downgraded = platform.app.download(wid, "editor_user", editor_export["export_ref"],
                                       editor_export["token"])
    assert "secret_margin" not in downgraded["columns_by_query"]["query_app_rank"]
    assert "secret_margin" not in json.dumps(downgraded["sections"], ensure_ascii=False)
    # Expiry is checked at download.
    exp2 = platform.app.export(wid, "admin", bundle_ref, "viewer", ttl_seconds=600)
    row = platform.ctx.repo.get("app_export", wid, exp2["export_ref"])
    row["expires_at"] = "2000-01-01T00:00:00+00:00"
    platform.ctx.repo.put("app_export", wid, exp2["export_ref"], row)
    with pytest.raises(AccessDeniedError, match="expired"):
        platform.app.download(wid, "admin", exp2["export_ref"], exp2["token"])
    # Removing membership revokes even a valid, unexpired share link.
    platform.workspaces.remove_member(wid, "viewer_user", "admin")
    with pytest.raises(AccessDeniedError):
        platform.app.download(wid, "viewer_user", export_ref, token)
    # Manual export revocation also blocks an otherwise authorized member.
    platform.app.revoke_export(wid, "admin", export_ref)
    with pytest.raises(AccessDeniedError, match="revoked"):
        platform.app.download(wid, "admin", export_ref, token)


def test_app_delivery_http_bundle_preview_publish_export_download(platform, http_server):
    wid = seed_workspace(platform)
    platform.workspaces.add_member(wid, "reviewer", "editor", "admin")
    platform.workspaces.add_member(wid, "viewer_user", "viewer", "admin")
    artifact_ref = _artifact(platform, wid)
    base, _ = http_server
    prefix = f"/api/workspaces/{wid}"
    status, bundle = http_post(base, prefix + "/app/bundle?user=admin", {
        "name": "HTTP收费异常应用", "artifact_refs": [artifact_ref],
        "navigation": [{"id": "home", "title": "收费异常排行"}], "roles": _roles()})
    assert status == 200, bundle
    status, preview = http_post(base, prefix + "/app/role-preview", {
        "user": "viewer_user", "bundle_ref": bundle["bundle_ref"], "role": "viewer"})
    assert status == 200 and preview["queries"][0]["columns"] == ["unit", "value"]
    status, request = http_post(base, prefix + "/app/request-publish-approval?user=admin", {
        "bundle_ref": bundle["bundle_ref"]})
    assert status == 200, request
    status, approved = http_post(base, prefix + "/app/approve-publish", {
        "user": "reviewer", "approval_ref": request["approval_ref"], "approved": True})
    assert status == 200 and approved["status"] == "approved", approved
    status, published = http_post(base, prefix + "/app/publish?user=admin", {
        "bundle_ref": bundle["bundle_ref"], "approval_ref": request["approval_ref"]})
    assert status == 200, published
    status, resolved = http_get(base, prefix + "/app/resolve?user=viewer_user&name="
                               + quote("HTTP收费异常应用"))
    assert status == 200 and resolved["published_ref"] == published["published_ref"]
    status, exported = http_post(base, prefix + "/app/export?user=admin", {
        "bundle_ref": bundle["bundle_ref"], "role": "viewer", "ttl_seconds": 600})
    assert status == 200, exported
    status, downloaded = http_post(base, prefix + "/app/exports/download", {
        "user": "viewer_user", "export_ref": exported["export_ref"], "token": exported["token"]})
    assert status == 200, downloaded
    assert downloaded["sections"][0]["columns"] == ["unit", "value"]
    status, got = http_get(base, prefix + f"/app/published/{published['published_ref']}?user=viewer_user")
    assert status == 200 and got["app_name"] == "HTTP收费异常应用"

def test_legacy_metric_rows_are_only_available_to_owner(platform):
    wid = seed_workspace(platform)
    _artifact(platform, wid)
    ref = "query_app_rank"
    for role in ("editor", "viewer"):
        platform.workspaces.add_member(wid, role, role, "admin")
        with pytest.raises(AccessDeniedError):
            platform.query.get(wid, role, ref)
    row = platform.query.get(wid, "admin", ref)
    for change in ({"kind": "object"}, {"created_by": None}, {"schema": "new"}):
        platform.ctx.repo.put("saved_query", wid, ref, {**row, **change})
        with pytest.raises(AccessDeniedError):
            platform.query.get(wid, "admin", ref)

