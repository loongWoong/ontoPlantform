"""A workflow delegation binds one plan, identity, and set of safe steps."""
import pytest

from onto_platform.application.task_contract import KINDS, step_effect
from onto_platform.errors import AccessDeniedError, ConcurrencyConflictError, ValidationError
from test_task_guide import scenario, begin


@pytest.mark.parametrize("template", KINDS)
def test_delegate_steps_stop_at_each_write(platform, workspace_id, template):
    p = platform
    w, inputs = scenario(p, workspace_id, template)
    p.workspaces.add_member(w, "client", "editor", "admin")
    state = begin(p, w, template, inputs)
    grant = p.tasks.handoff(w, "admin", "guided", "agent:client", ["task.read", "task.resume", "evidence.read"])
    task = p.task_guide.list_grants(w, "client")["items"][0]
    assert task["task"]["template_id"] == template
    assert set(task["constraints"]["steps"]) == set(KINDS[template].review_steps)
    for step in state["steps"]:
        progress = p.tasks.get_progress(w, "client", "guided", grant)
        assert progress["step"] == step["id"]
        assert "inputs" not in progress and "results" not in progress
        version = progress["version"]
        if step["id"] in KINDS[template].review_steps:
            assert step_effect(template, step["id"]) == "check"
            assert progress["can_resume"] and progress["next_action"] == "resume"
            result = p.tasks.resume(w, "client", "guided", grant, version)
            assert not result.get("error"), result
        else:
            assert not progress["can_resume"] and progress["next_action"] == "return_to_owner"
            with pytest.raises(AccessDeniedError):
                p.tasks.resume(w, "client", "guided", grant, version)
            with pytest.raises(AccessDeniedError):
                p.tasks.resume(w, "client", "guided", grant, version, {"approve_step": step["id"]})
            patch = {}
            if step["requires_approval"]:
                if template in ("execute_action", "diagnose_repair"):
                    review, = p.task_guide.list_reviews(w, "reviewer")["items"]
                    p.action.approve(w, "reviewer", review["approval_ref"], True)
                patch = {"approve_step": step["id"]}
            result = p.task_workflow.resume(w, "admin", "guided", version, patch)
            assert not result.get("error")
    progress = p.tasks.get_progress(w, "client", "guided", grant)
    assert progress["status"] == "succeeded" and progress["next_action"] == "stop"
    out = p.tasks.get_evidence(w, "client", "guided", grant, limit=1)
    assert out["next_cursor"] == 1
    data = p.tasks.get_evidence(w, "client", "guided", grant, cursor=1)
    assert len(data["evidence"]) + 1 == len(state["steps"])
    assert "Account/A1" not in str(data) and "approval_ref" not in str(data)
    with pytest.raises(AccessDeniedError):
        p.task_guide.get_result(w, "client", "guided")


def test_single_step_scope_and_owner_replan(platform, workspace_id):
    p, w = platform, workspace_id
    args = {"object_type": "Vehicle"}
    p.workspaces.add_member(w, "client", "editor", "admin")
    p.workspaces.add_member(w, "other", "editor", "admin")
    run = begin(p, w, "query_objects", args)
    operations = ["task.read", "task.resume", "input.write"]
    with pytest.raises(ValidationError):
        p.tasks.handoff(w, "admin", "guided", "user:client", {"operations": operations, "steps": ["invoke_action"]})
    grant = p.tasks.handoff(w, "admin", "guided", "user:client",
                            {"operations": operations, "steps": ["resolve_scope"]})
    out = p.tasks.resume(w, "client", "guided", grant, run["checkpoint_version"])
    assert not p.tasks.get_progress(w, "client", "guided", grant)["can_resume"]
    with pytest.raises(AccessDeniedError):
        p.tasks.resume(w, "client", "guided", grant, out["version"])
    with pytest.raises(AccessDeniedError):
        p.tasks.get_evidence(w, "client", "guided", grant)
    with pytest.raises(ValidationError):
        p.tasks.submit_input(w, "client", "guided", grant, {"approve_step": "all"})
    p.tasks.submit_input(w, "client", "guided", grant, {"limit": 1})
    assert p.tasks.get_progress(w, "admin", "guided")["pending_inputs"] == {"limit": 1}
    assert p.tasks.get_progress(w, "client", "guided", grant)["pending_inputs"] == {}
    assert p.task_workflow.get(w, "admin", "guided")["inputs"] == args
    new = {**args, "limit": 1}
    digest = p.task_guide.validate(w, "admin", "query_objects", new)["preview_digest"]
    with pytest.raises(ConcurrencyConflictError):
        p.task_guide.revise(w, "admin", "guided", run["checkpoint_version"], new, digest, "next")
    with pytest.raises(AccessDeniedError):
        p.task_guide.revise(w, "client", "guided", out["version"], new, digest, "next")
    new_run = p.task_guide.revise(w, "admin", "guided", out["version"], new, digest, "next")
    assert new_run["replaces"] == "guided" and new_run["results"] == {}
    assert p.task_guide.revise(w, "admin", "guided", out["version"], new, digest, "next") == new_run
    assert p.task_workflow.get(w, "admin", "guided")["replaced_by"] == "next"
    assert not p.task_guide.list_grants(w, "client")["items"]
    with pytest.raises(AccessDeniedError):
        p.tasks.get_progress(w, "client", "guided", grant)


def test_context_grant_cannot_be_reused_for_later_bound_plan(platform, workspace_id):
    p, w = platform, workspace_id
    p.workspaces.add_member(w, "client", "editor", "admin")
    context = p.context.resolve(w, "admin", "old", [])
    grant = p.tasks.handoff(w, "admin", "old", "user:client", ["task.read", "task.resume"])
    plan = p.task_templates.plan(w, "admin", "query_objects", {"object_type": "Vehicle"}, context["context_ref"])
    run = p.task_templates.instantiate(w, "admin", plan["plan_ref"], "old")
    with pytest.raises(AccessDeniedError):
        p.tasks.resume(w, "client", "old", grant, run["checkpoint_version"])



def test_progress_only_offers_operations_allowed_by_current_role(platform, workspace_id):
    p = platform
    w, inputs = scenario(p, workspace_id, "query_objects")
    for user in ("helper", "owner2"):
        p.workspaces.add_member(w, user, "editor", "admin")
    digest = p.task_guide.validate(w, "owner2", "query_objects", inputs)["preview_digest"]
    run = p.task_guide.begin(w, "owner2", "query_objects", inputs, digest, "limited")
    version = run["checkpoint_version"]
    grant = p.tasks.handoff(w, "owner2", "limited", "user:helper",
                            ["task.read", "task.resume", "input.write", "evidence.read"])
    p.tasks.submit_input(w, "helper", "limited", grant, {"limit": 2})
    p.workspaces.add_member(w, "helper", "viewer", "admin")
    state = p.tasks.get_progress(w, "helper", "limited", grant)
    assert not state["can_resume"] and not state["can_run_checks"]
    assert state["read_only"] and state["next_action"] == "return_to_owner"
    rights, = p.task_guide.list_grants(w, "helper")["items"]
    assert set(rights["scope"]) == set(state["delegation"]["scope"]) == {"task.read", "evidence.read"}
    assert rights["constraints"]["steps"] == []
    with pytest.raises(AccessDeniedError):
        p.tasks.resume(w, "helper", "limited", grant, version)
    p.workspaces.add_member(w, "owner2", "viewer", "admin")
    owner = p.tasks.get_progress(w, "owner2", "limited")
    assert owner["read_only"] and not owner["pending_inputs"] and not owner["can_resume"]
    assert p.task_guide.list_tasks(w, "owner2")["items"][0]["subject"] == ""
    with pytest.raises(AccessDeniedError):
        p.task_workflow.get(w, "owner2", "limited")
    with pytest.raises(AccessDeniedError):
        p.tasks.get_progress(w, "helper", "limited", grant)
    p.workspaces.add_member(w, "owner2", "editor", "admin")
    assert p.tasks.get_progress(w, "owner2", "limited")["pending_inputs"] == {"limit": 2}
    assert p.task_workflow.get(w, "owner2", "limited")["checkpoint_version"] == version



def test_filter_handoffs_before_pagination(platform, workspace_id):
    p, w = platform, workspace_id
    p.workspaces.add_member(w, "client", "editor", "admin")
    g = p.task_guide
    args = {"object_type": "Vehicle"}
    for owner, recipient, task in (("admin", "client", "send"), ("client", "admin", "receive"),
                                   ("client", "admin", "receive2")):
        check = g.validate(w, owner, "query_objects", args)
        g.begin(w, owner, "query_objects", args, check["preview_digest"], task)
        p.tasks.handoff(w, owner, task, "user:" + recipient, ["task.read"])
    assert g.list_grants(w, "admin", limit=1)["total"] == 3
    first = g.list_grants(w, "admin", limit=1, direction="incoming")
    assert first["total"] == 2 and first["next_offset"] == 1
    second = g.list_grants(w, "admin", offset=1, limit=1, direction="incoming")
    assert {page["items"][0]["task_id"] for page in (first, second)} == {"receive", "receive2"}
    assert g.list_grants(w, "admin", direction="issued")["items"][0]["task_id"] == "send"
    assert g.list_grants(w, "admin", "send", direction="incoming")["total"] == 0
    with pytest.raises(ValidationError):
        g.list_grants(w, "admin", direction="unknown")
