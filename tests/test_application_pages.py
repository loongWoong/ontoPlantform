"""F06: page orchestration, runtime params, preview, publish, rollback, identity."""
from __future__ import annotations

import pytest

from onto_platform.errors import AccessDeniedError, NotFoundError, ValidationError
from tests.conftest import http_get, http_post, seed_workspace
from tests.test_security import _viewer_document


PAGES = [
    {
        "id": "vehicles",
        "title": "车辆总览",
        "parameters": [
            {"name": "max_balance", "label": "余额上限",
             "type": "number", "default": 50},
            {"name": "station_status", "label": "收费站状态",
             "type": "string", "default": "congested"},
        ],
        "components": [{
            "id": "low_balance", "title": "低余额车辆",
            "view": "vehicles",
            "filters": {"balance__lt": {"$param": "max_balance"}},
        }],
        "links": [{
            "label": "查看拥堵收费站", "page": "stations",
            "params": {"status": "station_status"},
        }],
    },
    {
        "id": "stations",
        "title": "收费站",
        "parameters": [
            {"name": "status", "type": "string", "default": "free"},
        ],
        "components": [{
            "id": "station_table", "view": "stations",
            "filters": {"status__eq": {"$param": "status"}},
        }],
    },
]


def _app_with_pages(platform):
    wid = seed_workspace(platform)
    app = platform.applications.create(wid, "admin", "多页面车辆应用")
    aid = app["id"]
    platform.applications.add_view(
        wid, aid, "admin", "vehicles", title="车辆列表", kind="table",
        object_type="Vehicle", properties=["plate", "balance"])
    platform.applications.add_view(
        wid, aid, "admin", "stations", title="收费站列表", kind="table",
        object_type="TollStation", properties=["name", "status"])
    platform.applications.set_pages(wid, aid, "admin", PAGES)
    return wid, aid


def _preview(platform, wid, aid, actor, page="vehicles", params=None):
    return platform.applications.preview_page(
        wid, aid, actor, page, params or {})


def _publish_mask_plate_policy(platform, wid):
    platform.workspaces.add_member(wid, "approver", "owner", actor="admin")
    document = _viewer_document()
    for rule in document["actionPolicies"]:
        if rule.get("action") == "object.read" and rule.get("resource") == "*":
            rule["fieldMasks"] = [{"field": "plate", "mask": "plate"}]
    created = platform.security.create_policy(
        wid, "admin", document=document)
    platform.security.validate_policy(wid, "admin", created["id"])
    platform.security.approve_policy(wid, "approver", created["id"])
    platform.security.publish_policy(wid, "approver", created["id"])


def test_pages_bind_shared_parameters_and_carry_them_to_next_page(platform):
    wid, aid = _app_with_pages(platform)
    # Draft preview is editor-only; the editor can use defaults...
    first = _preview(platform, wid, aid, "admin")
    assert first["page"]["id"] == "vehicles"
    assert first["params"] == {"max_balance": 50.0, "station_status": "congested"}
    component = first["components"][0]
    assert component["object_type"] == "Vehicle"
    assert component["filters"] == {"balance__lt": 50.0}
    assert [obj["id"] for obj in component["objects"]] == ["V002"]
    assert component["total"] == 1 and component["truncated"] is False
    # ...and change shared runtime parameters.
    wider = _preview(platform, wid, aid, "admin",
                     params={"max_balance": "200"})
    assert wider["params"]["max_balance"] == 200.0
    assert {obj["id"] for obj in wider["components"][0]["objects"]} == {
        "V001", "V002"}
    # A link carries the source parameter to the target page param.
    assert wider["links"][0]["page"] == "stations"
    assert wider["links"][0]["params"] == {"status": "congested"}
    target = _preview(platform, wid, aid, "admin", "stations",
                      wider["links"][0]["params"])
    assert [obj["id"] for obj in target["components"][0]["objects"]] == ["ST001"]
    with pytest.raises(ValidationError, match="unknown page parameters"):
        _preview(platform, wid, aid, "admin", params={"nope": 1})
    with pytest.raises(ValidationError, match="required"):
        platform.applications.set_pages(wid, aid, "admin", [{
            **PAGES[0],
            "parameters": [{"name": "q", "required": True, "type": "string"}],
            "components": [{"id": "v", "view": "vehicles"}],
            "links": [],
        }])
        _preview(platform, wid, aid, "admin")


def test_pages_reject_bad_component_filters_and_missing_pages(platform):
    wid = seed_workspace(platform)
    app = platform.applications.create(wid, "admin", "错误页面")
    aid = app["id"]
    platform.applications.add_view(
        wid, aid, "admin", "vehicles", title="车辆", kind="table",
        object_type="Vehicle", properties=["plate", "balance"])
    with pytest.raises(ValidationError, match="missing view"):
        platform.applications.set_pages(wid, aid, "admin", [{
            "id": "x", "components": [{"id": "c", "view": "not_here"}]}])
    with pytest.raises(ValidationError, match="undefined parameters"):
        platform.applications.set_pages(wid, aid, "admin", [{
            "id": "x", "components": [{
                "id": "c", "view": "vehicles",
                "filters": {"balance__lt": {"$param": "missing"}}}]}])
    with pytest.raises(ValidationError, match="does not name a property"):
        platform.applications.set_pages(wid, aid, "admin", [{
            "id": "x", "components": [{
                "id": "c", "view": "vehicles",
                "filters": {"nope__eq": 1}}]}])
    with pytest.raises(ValidationError, match="unknown pages"):
        platform.applications.set_pages(wid, aid, "admin", [{
            "id": "x", "components": [{"id": "c", "view": "vehicles"}],
            "links": [{"label": "bad", "page": "nowhere"}]}])


def test_published_preview_rechecks_caller_identity(platform):
    wid, aid = _app_with_pages(platform)
    platform.applications.publish(wid, aid, "admin")
    platform.workspaces.add_member(wid, "bob", "viewer", actor="admin")
    # A viewer cannot preview a draft, but after publish can.
    draft_wid, draft_aid = _app_with_pages(platform)
    platform.workspaces.add_member(draft_wid, "bob", "viewer", actor="admin")
    with pytest.raises(AccessDeniedError):
        _preview(platform, draft_wid, draft_aid, "bob")
    assert _preview(platform, wid, aid, "bob")["published"] is True
    # Apply an actor-wide field mask through the real security policy, then
    # verify the published preview does not leak the masked value.
    _publish_mask_plate_policy(platform, wid)
    masked = _preview(platform, wid, aid, "bob")
    assert masked["as_actor"] == "bob"
    assert masked["components"][0]["objects"][0]["properties"]["plate"] != "鲁B67890"
    assert "***" in masked["components"][0]["objects"][0]["properties"]["plate"]
    with pytest.raises(AccessDeniedError):
        _preview(platform, wid, aid, "outsider")


def test_publish_and_rollback_keep_an_auditable_lineage(platform):
    wid, aid = _app_with_pages(platform)
    published = platform.applications.publish(wid, aid, "admin")
    assert published["lifecycle"] == "published"
    first_versions = platform.applications.versions(wid, aid, "admin")["versions"]
    assert [item["version"] for item in first_versions] == [1]
    assert first_versions[0]["page_count"] == 2

    # The existing clone workflow is the next version branch.
    second = platform.applications.clone(wid, aid, "admin", name="多页面车辆应用 v2")
    second_id = second["id"]
    assert second["lineage_id"] == published["lineage_id"]
    page_v2 = [dict(PAGES[0]), dict(PAGES[1])]
    page_v2[0] = {**page_v2[0], "parameters": [
        {**page_v2[0]["parameters"][0], "default": 200},
        page_v2[0]["parameters"][1],
    ]}
    platform.applications.set_pages(wid, second_id, "admin", page_v2)
    platform.applications.publish(wid, second_id, "admin")
    listed = platform.applications.versions(wid, second_id, "admin")["versions"]
    assert [item["version"] for item in listed] == [2, 1]
    v1 = next(item for item in listed if item["version"] == 1)

    restored = platform.applications.rollback_version(
        wid, second_id, "admin", v1["id"])
    draft = restored["application"]
    assert draft["lifecycle"] == "draft"
    assert draft["id"] != second_id
    assert draft["lineage_id"] == published["lineage_id"]
    assert "回滚草稿" in draft["name"]
    assert draft["pages"][0]["parameters"][0]["default"] == 50
    # The old published branch keeps serving its own content unchanged.
    served = platform.applications.get(wid, second_id, "admin")
    assert served["lifecycle"] == "published"
    assert served["pages"][0]["parameters"][0]["default"] == 200
    platform.applications.publish(wid, draft["id"], "admin")
    after = platform.applications.versions(wid, draft["id"], "admin")["versions"]
    assert [item["version"] for item in after] == [3, 2, 1]
    with pytest.raises(NotFoundError):
        platform.applications.rollback_version(wid, second_id, "admin", "missing")


def test_pages_http_routes(http_server, platform, workspace_id):
    base, wid = http_server
    app = platform.applications.create(wid, "admin", "HTTP 多页面")
    aid = app["id"]
    platform.applications.add_view(
        wid, aid, "admin", "vehicles", title="车辆", kind="table",
        object_type="Vehicle", properties=["plate", "balance"])
    page = [{"id": "vehicles", "title": "车辆",
             "parameters": [{"name": "limit", "type": "number", "default": 30}],
             "components": [{"id": "c", "view": "vehicles",
                             "filters": {"balance__lt": {"$param": "limit"}}}]}]
    status, body = http_post(
        base, f"/api/workspaces/{wid}/applications/{aid}/pages",
        {"user": "admin", "pages": page})
    assert status == 200 and body["pages"][0]["id"] == "vehicles"
    status, preview = http_post(
        base,
        f"/api/workspaces/{wid}/applications/{aid}/pages/vehicles/preview",
        {"user": "admin", "params": {"limit": 200}})
    assert status == 200
    assert {row["id"] for row in preview["components"][0]["objects"]} == {
        "V001", "V002"}
    status, _ = http_post(
        base, f"/api/workspaces/{wid}/applications/{aid}/publish",
        {"user": "admin"})
    assert status == 200
    status, versions = http_get(
        base, f"/api/workspaces/{wid}/applications/{aid}/versions?user=admin")
    assert status == 200 and len(versions["versions"]) == 1
