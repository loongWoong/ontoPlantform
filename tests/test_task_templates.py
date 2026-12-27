"""M03.4 ten standard templates, planner and replay scenarios."""

from __future__ import annotations

import pytest

from onto_platform.application.task_templates import (
    SCENARIOS, TEMPLATES, TEMPLATE_BY_ID, TaskTemplateLibrary, templates_contract,
)
from onto_platform.errors import ValidationError


EXPECTED = {
    "connect_data", "create_ontology", "configure_mapping", "publish_ontology",
    "query_objects", "analyze_anomaly", "build_dashboard", "create_rule",
    "execute_action", "diagnose_repair",
}


def test_template_catalog_has_ten_complete_manual_templates(platform, workspace_id):
    assert set(TEMPLATE_BY_ID) == EXPECTED
    assert len(TEMPLATES) == 10
    assert templates_contract()["schema"] == "onto.task-template/1"
    rows = platform.task_templates.list_templates(workspace_id, "admin")
    assert len(rows) == 10
    for template in rows:
        assert template["required"]
        assert template["example"]
        assert set(template["required"]) <= set(template["example"]) | {
            key for key in template["example"] if key in template["required"]}
        assert len(template["steps"]) >= 3
        ids = {s["id"] for s in template["steps"]}
        for step in template["steps"]:
            assert step["manual_entry"]["route"]
            assert step["manual_entry"]["label"]
            assert step["checkpoint"] == f"after:{step['id']}"
            assert set(step["depends_on"]) <= ids
        plan = platform.task_templates.plan(
            workspace_id, "admin", template["id"], template["example"],
            persist=False, invalidate=False)
        assert plan["status"] == "ready", (template["id"], plan["missing"], plan["ambiguous"])
        assert all(step["manual_entry"].get("deep_link") for step in plan["steps"])


def test_plan_missing_ambiguous_and_instantiate_gate(platform, workspace_id):
    library = platform.task_templates
    missing = library.plan(workspace_id, "admin", "connect_data",
                           {"source": "mysql"}, persist=False, invalidate=False)
    assert missing["missing"] == ["dataset"]
    assert missing["status"] == "needs_input" and missing["ready"] is False
    ambiguous = library.plan(
        workspace_id, "admin", "connect_data",
        {"source": ["mysql", "postgres"], "dataset": "toll"},
        persist=False, invalidate=False)
    assert ambiguous["ambiguous"] == ["source"]
    assert ambiguous["status"] == "needs_disambiguation"

    saved = library.plan(workspace_id, "admin", "connect_data",
                         {"source": "mysql", "dataset": "toll"})
    assert saved["status"] == "ready"
    assert saved["plan_version"] and saved["plan_ref"].startswith("plan_")
    assert all(step["status"] == "planned" for step in saved["steps"])
    assert saved["steps"][0]["manual_entry"]["deep_link"].startswith(
        f"#/w/{workspace_id}/data")
    task = library.instantiate(workspace_id, "admin", saved["plan_ref"], "proto-task")
    assert task["template_id"] == "connect_data"
    assert task["plan_ref"] == saved["plan_ref"]
    assert task["status"] == "active"
    assert all(step["manual_entry"] for step in task["steps"])
    bad = library.plan(workspace_id, "admin", "connect_data", {}, persist=True)
    with pytest.raises(ValidationError, match="not ready"):
        library.instantiate(workspace_id, "admin", bad["plan_ref"], "bad-task")


def test_all_ten_templates_replay_normal_missing_ambiguous_offline_wrong_tool(platform, workspace_id):
    library = platform.task_templates
    for template in TEMPLATES:
        result = library.replay(workspace_id, "admin", template["id"],
                                template["example"], "normal")
        assert result["ok"] is True, (template["id"], result)
        assert result["first_failure_step"] is None
        assert result["manual_intervention"]["needed"] is False
        for scenario, reason in [
            ("missing", "needs_input"),
            ("ambiguous", "needs_disambiguation"),
            ("offline", "model_offline"),
            ("wrong_tool", "wrong_tool_selected"),
        ]:
            replay = library.replay(workspace_id, "admin", template["id"],
                                    template["example"], scenario)
            assert replay["ok"] is False, (template["id"], scenario)
            assert replay["first_failure_step"], (template["id"], scenario)
            assert replay["manual_intervention"]["needed"] is True
            assert replay["manual_intervention"]["reason"] == reason
            assert replay["manual_intervention"].get("manual_entry")
    assert set(SCENARIOS) == {"normal", "missing", "ambiguous", "offline", "wrong_tool"}


def test_changed_upstream_input_supersedes_plan_and_invalidates_approvals(platform, workspace_id):
    library = platform.task_templates
    context_ref = platform.context.resolve(
        workspace_id, "admin", "plan-task", ["TollStation/ST001"])["context_ref"]
    first = library.plan(workspace_id, "admin", "publish_ontology",
                         {"version": platform.releases.cut(workspace_id, "admin")["id"]}, context_ref)
    task = library.instantiate(workspace_id, "admin", first["plan_ref"], "plan-task")
    version = task["checkpoint_version"]
    # validate_ontology, review_diff, explain_diff
    for _ in range(3):
        result = platform.task_workflow.resume(
            workspace_id, "admin", "plan-task", version)
        version = result["checkpoint_version"]
    assert platform.task_workflow.get(
        workspace_id, "admin", "plan-task")["status"] == "waiting_approval"
    approved = platform.task_workflow.resume(
        workspace_id, "admin", "plan-task", version,
        {"approve_step": "approve_publish"})
    assert approved["status"] == "active"
    running = platform.task_workflow.get(workspace_id, "admin", "plan-task")
    approval_step = next(s for s in running["steps"] if s["id"] == "approve_publish")
    assert approval_step["approved"] is True

    second = library.plan(workspace_id, "admin", "publish_ontology",
                          {"version": "v2"}, context_ref)
    old = library.get_plan(workspace_id, "admin", first["plan_ref"])
    assert old["status"] == "superseded"
    assert old["approvals_valid"] is False
    assert first["plan_ref"] in second["supersedes"]
    stale = platform.task_workflow.get(workspace_id, "admin", "plan-task")
    assert stale["plan_stale"] is True
    assert stale["approvals_valid"] is False
    assert next(s for s in stale["steps"] if s["id"] == "approve_publish")["approved"] is False
    with pytest.raises(ValidationError, match="plan inputs changed"):
        platform.task_workflow.resume(
            workspace_id, "admin", "plan-task", stale["checkpoint_version"])


def test_template_http_plan_instantiate_and_replay(platform, workspace_id, http_server):
    from conftest import http_get, http_post
    base, wid = http_server
    status, templates = http_get(base, f"/api/workspaces/{wid}/task-templates?user=admin")
    assert status == 200 and len(templates) == 10
    status, plan = http_post(base, f"/api/workspaces/{wid}/task-plan?user=admin",
                             {"template_id": "query_objects", "inputs": {"object_type": "Vehicle"}})
    assert status == 200 and plan["status"] == "ready"
    status, task = http_post(base, f"/api/workspaces/{wid}/task-plan/instantiate?user=admin",
                             {"plan_ref": plan["plan_ref"], "task_id": "http-task"})
    assert status == 200 and task["template_id"] == "query_objects"
    status, replay = http_post(base, f"/api/workspaces/{wid}/task-plan/replay?user=admin",
                               {"template_id": "query_objects", "inputs": {"object_type": "Vehicle"},
                                "scenario": "offline"})
    assert status == 200 and replay["first_failure_step"]
