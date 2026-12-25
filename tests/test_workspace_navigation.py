"""M02.1 workspace.open: route grouping, deep links and live tasks."""

from __future__ import annotations

import pytest

from onto_platform.application.workspace_navigation import navigation_contract
from onto_platform.errors import AccessDeniedError, ValidationError


def _add_todo(platform, wid, todo_id, **fields):
    row = {"id": todo_id, "workspace_id": wid, "status": "open",
           "detail": "存在阻塞", **fields}
    platform.ctx.repo.put("todo", wid, todo_id, row)


def test_workspace_open_returns_six_groups_allowed_routes_and_quick_actions(platform, workspace_id):
    contract = navigation_contract()
    assert contract["schema"] == "onto.workspace-navigation/1"
    assert contract["groups"] == {
        "workspace": "工作台", "data": "数据", "ontology": "本体",
        "explore": "探索", "application": "应用", "governance": "治理"}
    result = platform.workspaces.open(
        workspace_id, "admin", space_ref=f"workspace://{workspace_id}", route="workbench")
    assert [g["label"] for g in result["groups"]] == [
        "工作台", "数据", "本体", "探索", "应用", "治理"]
    assert result["route"]["id"] == "workbench"
    assert result["route"]["deep_link"] == f"#/w/{workspace_id}/workbench"
    assert result["workspace_id"] == workspace_id
    assert result["space_ref"] == f"workspace://{workspace_id}"
    ids = {row["id"] for row in result["allowed_routes"]}
    assert {"workbench", "data", "ontology", "state", "metrics", "capability",
            "application", "operations", "security", "settings"} <= ids
    assert [q["id"] for q in result["quick_actions"]] == [
        "connect_data", "create_ontology", "explore_data", "build_application"]
    assert all(q["enabled"] for q in result["quick_actions"])
    assert result["tasks"] == []
    assert platform.workspaces.open(workspace_id, "admin")["cache_epoch"] != \
        platform.workspaces.open(workspace_id, "admin")["cache_epoch"]


def test_workspace_open_deep_link_alias_and_return_position(platform, workspace_id):
    route = f"#/w/{workspace_id}/objects?tab=query&return_to=%23%2Fw%2F{workspace_id}%2Fdata"
    result = platform.workspace.open(workspace_id, "admin", route=route)
    assert result["route"]["id"] == "state"
    assert result["route"]["group_label"] == "探索"
    assert result["route"]["params"]["tab"] == "query"
    assert result["route"]["deep_link"].startswith(f"#/w/{workspace_id}/state?")
    assert result["return_to"] == f"#/w/{workspace_id}/data"

    with pytest.raises(ValidationError, match="unknown workspace route"):
        platform.workspaces.open(workspace_id, "admin", route="nowhere")
    with pytest.raises(AccessDeniedError, match="another workspace"):
        platform.workspaces.open(workspace_id, "admin",
                                 route=f"#/w/another-workspace/state")
    with pytest.raises(AccessDeniedError):
        platform.workspaces.open(workspace_id, "admin", space_ref="workspace://other")


def test_workspace_open_lists_real_task_status_blocker_and_next_action(platform, workspace_id):
    _add_todo(platform, workspace_id, "todo_a", title="目标偏离",
              detail="current=90 target=100", application_id="app1", metric="goal")
    _add_todo(platform, workspace_id, "todo_b", kind="controller_non_convergence",
              subject="控制器未收敛", detail="请检查投影差异")
    _add_todo(platform, workspace_id, "todo_closed", title="已完成", status="resolved")
    result = platform.workspaces.open(workspace_id, "admin", route="workbench")
    tasks = {row["id"]: row for row in result["tasks"]}
    assert set(tasks) == {"todo_a", "todo_b"}
    assert tasks["todo_a"]["status"] == "open"
    assert tasks["todo_a"]["blocker"] == "current=90 target=100"
    assert tasks["todo_a"]["next_action"] == {
        "label": "去处理", "route": "application",
        "params": {"app": "app1", "tab": "objective"}}
    assert tasks["todo_b"]["title"] == "控制器未收敛"
    assert tasks["todo_b"]["blocker"] == "请检查投影差异"
    assert tasks["todo_b"]["next_action"]["route"] == "operations"
    assert tasks["todo_b"]["status"] == "open"


def test_workspace_open_filters_route_that_actor_cannot_access(platform, workspace_id, monkeypatch):
    original = platform.ctx.security.check_action

    def deny_security(actor, wid, action, *args, **kwargs):
        if action == "security.read":
            raise AccessDeniedError("security route denied for this actor")
        return original(actor, wid, action, *args, **kwargs)

    monkeypatch.setattr(platform.ctx.security, "check_action", deny_security)
    result = platform.workspaces.open(workspace_id, "admin", route="workbench")
    assert "security" not in {row["id"] for row in result["allowed_routes"]}
    with pytest.raises(AccessDeniedError):
        platform.workspaces.open(workspace_id, "admin", route="security")
    with pytest.raises(AccessDeniedError):
        platform.workspaces.open(workspace_id, "intruder", route="workbench")


def test_workspace_open_http_route(platform, workspace_id, http_server):
    from conftest import http_post
    base, wid = http_server
    status, result = http_post(base, f"/api/workspaces/{wid}/open?user=admin",
                               {"space_ref": wid, "route": f"#/w/{wid}/state"})
    assert status == 200
    assert result["route"]["id"] == "state"
    assert any(row["id"] == "state" for row in result["allowed_routes"])
