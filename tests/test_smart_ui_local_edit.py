"""V04: one-component local edits keep everything else, preview, version and undo."""

from __future__ import annotations

import copy
import time

import pytest

from onto_platform.application.smartui.studio import (
    GENERATION_KIND,
    get_generation,
    local_edit_generation,
    start_generation,
    undo_generation,
)
from onto_platform.errors import ValidationError
from tests.conftest import http_get, http_post


def _wait(platform, wid, gid, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        row = get_generation(platform, wid, "admin", gid)
        if row["status"] in {"succeeded", "failed", "cancelled", "interrupted"}:
            return row
        time.sleep(0.02)
    raise AssertionError("generation did not finish in time")


def _generated(platform, wid):
    started = start_generation(
        platform, wid, "admin", "查看车辆情况", ["owner"], mode="deterministic")
    row = _wait(platform, wid, started["id"])
    assert row["status"] == "succeeded"
    return row


def _patch(perspective="statistics", title="余额表", options=None):
    return {"perspective": perspective, "title": title,
            "options": options if options is not None else {
                "chartType": "table", "display": "table",
                "columns": ["plate", "balance"], "limit": 5,
            }}


def test_dry_run_previews_without_creating_a_version(platform, workspace_id):
    parent = _generated(platform, workspace_id)
    before = platform.ctx.repo.list(GENERATION_KIND, workspace_id)
    preview = local_edit_generation(
        platform, workspace_id, "admin", parent["id"], _patch(), dry_run=True)
    assert preview["dry_run"] is True
    assert preview["diff"]["changed"] is True
    kinds = {change["kind"] for change in preview["diff"]["changes"]}
    assert {"view", "option"} <= kinds
    assert len(platform.ctx.repo.list(GENERATION_KIND, workspace_id)) == len(before)


def test_local_edit_changes_only_the_selected_view_and_adds_lineage(platform, workspace_id):
    parent = _generated(platform, workspace_id)
    changed = local_edit_generation(
        platform, workspace_id, "admin", parent["id"], _patch())
    assert changed["id"] != parent["id"]
    assert changed["parent_id"] == parent["id"]
    assert changed["version"] == parent["version"] + 1
    assert changed["mode"] == "local"
    assert [item["id"] for item in changed["lineage"]] == [
        changed["id"], parent["id"]]
    assert changed["diff"]["changed"] is True
    assert changed["trace"]["programHash"]
    stored_child = platform.ctx.repo.get(
        GENERATION_KIND, workspace_id, changed["id"])
    assert "DataTable" in stored_child["program"]

    old_views = parent["blueprint"]["views"]
    new_views = changed["blueprint"]["views"]
    assert len(old_views) == len(new_views)
    for old, new in zip(old_views, new_views):
        if old["perspective"] != "statistics":
            assert new == old
        else:
            assert new["title"] == "余额表"
            assert new["options"] == {
                "chartType": "table", "display": "table",
                "columns": ["plate", "balance"], "limit": 5,
            }
    assert changed["blueprint"]["context"] == parent["blueprint"]["context"]
    assert changed["blueprint"]["actions"] == parent["blueprint"]["actions"]
    assert changed["blueprint"]["displayName"] == parent["blueprint"]["displayName"]
    # The parent remains immutable.
    stored_parent = get_generation(platform, workspace_id, "admin", parent["id"])
    assert stored_parent["blueprint"] == parent["blueprint"]


def test_multiple_local_edits_chain_and_undo_restores_the_previous_blueprint(
        platform, workspace_id):
    parent = _generated(platform, workspace_id)
    first = local_edit_generation(
        platform, workspace_id, "admin", parent["id"], _patch())
    second = local_edit_generation(
        platform, workspace_id, "admin", first["id"],
        {"perspective": "identity", "title": "值班车辆"})
    assert second["parent_id"] == first["id"]
    assert [item["id"] for item in second["lineage"]] == [
        second["id"], first["id"], parent["id"]]
    assert second["blueprint"]["views"] == [
        ({**view, "title": "值班车辆"} if view["perspective"] == "identity"
         else view) for view in first["blueprint"]["views"]]
    assert second["blueprint"]["context"] == parent["blueprint"]["context"]
    assert second["blueprint"]["actions"] == parent["blueprint"]["actions"]

    undone = undo_generation(platform, workspace_id, "admin", second["id"])
    assert undone["parent_id"] == second["id"]
    assert undone["blueprint"] == first["blueprint"]
    assert undone["diff"]["changed"] is True
    # Undo is itself a new immutable version, not a deletion.
    assert get_generation(platform, workspace_id, "admin", second["id"])["blueprint"] == second["blueprint"]


def test_invalid_or_global_local_patch_is_rejected_without_a_version(platform, workspace_id):
    parent = _generated(platform, workspace_id)
    before = len(platform.ctx.repo.list(GENERATION_KIND, workspace_id))
    with pytest.raises(ValidationError, match="组件配置无效"):
        local_edit_generation(
            platform, workspace_id, "admin", parent["id"],
            {"perspective": "statistics", "options": {"limit": 999}})
    with pytest.raises(ValidationError, match="can only change"):
        local_edit_generation(
            platform, workspace_id, "admin", parent["id"],
            {"perspective": "statistics", "actions": ["recharge"]})
    with pytest.raises(ValidationError, match="没有变化"):
        local_edit_generation(
            platform, workspace_id, "admin", parent["id"],
            {"perspective": "identity", "title": ""})
    assert len(platform.ctx.repo.list(GENERATION_KIND, workspace_id)) == before


def test_local_edit_http_preview_apply_and_undo(http_server):
    base, wid = http_server
    status, created = http_post(
        base, f"/api/workspaces/{wid}/smart-ui/generations",
        {"question": "查看车辆情况", "roles": ["owner"], "mode": "deterministic"})
    assert status == 202
    gid = created["id"]
    for _ in range(200):
        status, row = http_get(
            base, f"/api/workspaces/{wid}/smart-ui/generations/{gid}")
        if row["status"] == "succeeded":
            break
        time.sleep(0.02)
    assert row["status"] == "succeeded"
    parent_blueprint = copy.deepcopy(row["blueprint"])
    status, preview = http_post(
        base, f"/api/workspaces/{wid}/smart-ui/generations/{gid}/local-edit",
        {"patch": _patch(), "dry_run": True})
    assert status == 200 and preview["dry_run"] is True
    assert preview["diff"]["changed"] is True
    status, changed = http_post(
        base, f"/api/workspaces/{wid}/smart-ui/generations/{gid}/local-edit",
        {"patch": _patch()})
    assert status == 200
    assert changed["parent_id"] == gid and changed["mode"] == "local"
    status, restored = http_post(
        base, f"/api/workspaces/{wid}/smart-ui/generations/{changed['id']}/undo",
        {})
    assert status == 200
    assert restored["blueprint"] == parent_blueprint
