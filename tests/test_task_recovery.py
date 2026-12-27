"""Exercise interrupted business steps, not just checkpoint labels."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import PlatformConfig, build_platform, seed_workspace
from test_business_actions import _world, LostButQueryHandler, UnverifiableHandler
from test_task_guide import scenario, begin
from onto_platform.errors import AccessDeniedError, ConcurrencyConflictError, ValidationError


class ProcessStopped(BaseException):
    """The worker has no chance to persist an ordinary error."""


def stop(*args, **kwargs):
    raise ProcessStopped()


def advance(p, w, state, confirm=None):
    patch = {"approve_step": confirm} if confirm else {}
    return p.task_workflow.resume(w, "admin", "guided", state["checkpoint_version"], patch)


def recover(p, w):
    task = p.task_workflow.get(w, "admin", "guided")
    return p.task_workflow.reconcile(w, "admin", "guided", task["checkpoint_version"])


def prepared(p, w, *, cap=None, handler=None):
    if cap is None:
        p.action.register_handler("handler", handler)
    action = p.action.register(w, "admin", "调整", "Vehicle" if cap else "Account",
                               handler_key="" if cap else "handler", capability_id=cap,
                               affected_fields=["balance"], queryable=True,
                               params_schema={"amount": {"type": "number", "required": True}})
    args = {"target": "Vehicle/V001" if cap else "Account/A1", "capability_id": action["id"], "args": {"amount": 10}}
    state = begin(p, w, "execute_action", args)
    for _ in range(3):
        state = advance(p, w, state)
        assert not state.get("error"), state
    request = p.task_guide.list_reviews(w, "reviewer")["items"][0]
    ref = request["approval_ref"]
    review = p.task_guide.get_review(w, "reviewer", ref)
    assert review["can_review"]
    with pytest.raises(AccessDeniedError):
        p.action.get_preview(w, "reviewer", review["preview_ref"])
    p.action.approve(w, "reviewer", ref, True)
    with pytest.raises(AccessDeniedError):
        p.action.execute(w, "admin", action["id"], args["target"], review["preview_ref"], ref)
    state = advance(p, w, state, "approve_action")
    assert state["status"] == "active"
    return state, ref


def test_local_write_and_checkpoint_rollback_together(tmp_path, monkeypatch):
    config = PlatformConfig(store="sqlite", db_path=str(tmp_path / "interrupted.db"))
    p = build_platform(config)
    w, args = scenario(p, seed_workspace(p), "create_rule")
    state = advance(p, w, begin(p, w, "create_rule", args))
    with monkeypatch.context() as m:
        m.setattr(p.task_workflow, "_complete", stop)
        with pytest.raises(ProcessStopped):
            advance(p, w, state)
    assert not p.ctx.repo.list("rule", w)
    p.close()
    p = build_platform(config)
    try:
        state = recover(p, w)
        assert state["reconciliation"] == "not_dispatched" and state["dispatched"] is False
        assert not p.ctx.repo.list("rule", w)
        assert advance(p, w, state)["step_id"] == "draft_condition"
        assert len(p.ctx.repo.list("rule", w)) == 1
    finally:
        p.close()


@pytest.mark.parametrize("interrupt", ["activation", "checkpoint"])
def test_deployment_journal_survives_restart(tmp_path, monkeypatch, interrupt):
    config = PlatformConfig(store="sqlite", db_path=str(tmp_path / "interrupted.db"))
    p = build_platform(config)
    w, args = scenario(p, seed_workspace(p), "publish_ontology")
    state = begin(p, w, "publish_ontology", args)
    for _ in range(3):
        state = advance(p, w, state)
    state = advance(p, w, state, "approve_publish")
    with monkeypatch.context() as m:
        if interrupt == "activation":
            m.setattr(type(p.ctx.gateway_for(w)), "publish_schema", stop)
        else:
            m.setattr(p.task_workflow, "_complete", stop)
        with pytest.raises(ProcessStopped):
            advance(p, w, state)
    p.close()
    p = build_platform(config)
    try:
        assert p.releases.list(w, "admin")["deployment"]["release_id"] == args["version"]
        state = recover(p, w)
        assert state["reconciliation"] == "confirmed" and not state["dispatched"]
        assert advance(p, w, state)["status"] == "succeeded"
        assert len(p.ctx.repo.list("deployment_task", w)) == 1
    finally:
        p.close()


@pytest.mark.parametrize("queryable", [True, False])
def test_lost_response_reconciliation_never_reissues(platform, queryable):
    p = platform
    w = _world(p)
    handler = (LostButQueryHandler if queryable else UnverifiableHandler)(p, w)
    state, ref = prepared(p, w, handler=handler)
    state = advance(p, w, state)
    assert state["status"] == "reconciliation_required"
    assert p.task_guide.get_review(w, "admin", ref)["status"] == "consumed"
    with pytest.raises(ConcurrencyConflictError):
        advance(p, w, state)
    with pytest.raises(ValidationError):
        p.task_workflow.cancel(w, "admin", "guided", state["checkpoint_version"])
    with pytest.raises(AccessDeniedError):
        p.task_workflow.reconcile(w, "reviewer", "guided", state["checkpoint_version"])
    out = recover(p, w)
    assert out["dispatched"] is False
    with pytest.raises(ConcurrencyConflictError):
        p.task_workflow.reconcile(w, "admin", "guided", state["checkpoint_version"])
    if queryable:
        assert out["reconciliation"] == "confirmed"
        assert advance(p, w, out)["status"] == "succeeded"
    else:
        assert out["reconciliation"] == "unknown"
        assert recover(p, w)["reconciliation"] == "unknown"
    assert p.ctx.gateway_for(w).get_object("Account/A1")["properties"]["balance"] == 990
    assert handler.calls == 1
    assert len(p.ctx.repo.list("action_execution", w)) == 1


@pytest.mark.parametrize("failure_point", ["kernel", "checkpoint", "before_dispatch"])
def test_published_capability_action_cross_checks_kernel_ledger(platform, workspace_id, monkeypatch, failure_point):
    p, w = platform, workspace_id
    cap = p.ctx.repo.list("capability", w)[0]["id"]
    p.workspaces.add_member(w, "reviewer", "editor", "admin")
    state, approval = prepared(p, w, cap=cap)
    with monkeypatch.context() as m:
        if failure_point == "kernel":
            m.setattr(p.action, "_persist", stop)
        elif failure_point == "checkpoint":
            m.setattr(p.task_workflow, "_complete", stop)
        else:
            m.setattr(p.action, "_execute", stop)
        with pytest.raises(ProcessStopped):
            advance(p, w, state)
    out = recover(p, w)
    if failure_point == "before_dispatch":
        assert out["reconciliation"] == "not_dispatched" and not p.ctx.repo.list("execution", w)
        out = advance(p, w, out)
    else:
        assert out["reconciliation"] == "confirmed"
    assert advance(p, w, out)["status"] == "succeeded"
    assert p.ctx.gateway_for(w).get_object("Vehicle/V001")["properties"]["balance"] == 110
    assert len(p.ctx.repo.list("execution", w)) == 1
    assert p.task_guide.get_review(w, "admin", approval)["status"] == "consumed"


@pytest.mark.parametrize("drift", ["capability", "approval", "removed", "target"])
def test_authorization_and_definition_rechecked_at_dispatch(platform, workspace_id, drift):
    p, w = platform, workspace_id
    cap = p.ctx.repo.list("capability", w)[0]
    p.workspaces.add_member(w, "reviewer", "editor", "admin")
    state, ref = prepared(p, w, cap=cap["id"])
    if drift == "capability":
        cap["description"] = "changed"
        p.ctx.repo.put("capability", w, cap["id"], cap)
    elif drift == "approval":
        approval = p.ctx.repo.get("action_approval", w, ref)
        approval["expires_at"] = "2000-01-01T00:00:00+00:00"
        p.ctx.repo.put("action_approval", w, ref, approval)
    elif drift == "removed":
        p.workspaces.remove_member(w, "reviewer", "admin")
    else:
        p.state.update_object(w, "admin", "Vehicle/V001", {"balance": 90})
    assert advance(p, w, state)["status"] == "failed"
    assert not p.ctx.repo.list("execution", w)
    assert not p.ctx.repo.list("action_intent", w)


def test_two_dispatchers_only_one_effect(platform, workspace_id):
    p, w = platform, workspace_id
    cap = p.ctx.repo.list("capability", w)[0]["id"]
    p.workspaces.add_member(w, "reviewer", "editor", "admin")
    state, ref = prepared(p, w, cap=cap)
    barrier = threading.Barrier(2)

    def worker(_):
        barrier.wait(timeout=5)
        try:
            return advance(p, w, state)["status"]
        except ConcurrencyConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(worker, range(2)))
    assert sorted(outcomes) == ["active", "conflict"]
    assert p.ctx.gateway_for(w).get_object("Vehicle/V001")["properties"]["balance"] == 110
    assert len(p.ctx.repo.list("action_execution", w)) == 1



def test_memory_version_cannot_be_bypassed_by_shared_mutable_steps():
    from onto_platform.infrastructure.persistence.memory_repo import InMemoryRepository
    repo = InMemoryRepository()
    original = {"steps": [{"status": "ready"}]}
    repo.put("task", "ws", "a", original)
    original["steps"][0]["status"] = "mutated"
    for candidate in (repo.get("task", "ws", "a"), repo.get_versioned("task", "ws", "a")[0],
                      repo.list("task", "ws")[0]):
        assert candidate["steps"][0]["status"] == "ready"
        candidate["steps"][0]["status"] = "abandoned"
    with pytest.raises(ProcessStopped):
        with repo.transaction():
            repo.put_if_version("task", "ws", "a", original, 1)
            stop()
    assert repo.get_versioned("task", "ws", "a") == ({"steps": [{"status": "ready"}]}, 1)



@pytest.mark.parametrize("template", ["execute_action", "diagnose_repair"])
@pytest.mark.parametrize("decision", ["pending", "approved"])
@pytest.mark.parametrize("event", ["cancel", "supersede"])
def test_close_checkpoint_invalidates_unspent_rights(platform, workspace_id, template, decision, event):
    p = platform
    w, inputs = scenario(p, workspace_id, template)
    p.workspaces.add_member(w, "client", "editor", "admin")
    state = begin(p, w, template, inputs)
    grant = p.tasks.handoff(w, "admin", "guided", "agent:client", ["task.read", "task.resume"])
    for _ in range(3):
        state = advance(p, w, state)
    request, = p.task_guide.list_reviews(w, "reviewer")["items"]
    ref = request["approval_ref"]
    if decision == "approved":
        p.action.approve(w, "reviewer", ref, True)
        state = advance(p, w, state, "approve_action" if template == "execute_action" else "approve_fix")
    before = p.task_workflow.get(w, "admin", "guided")
    if event == "cancel":
        with pytest.raises(ConcurrencyConflictError):
            p.task_workflow.cancel(w, "admin", "guided", state["checkpoint_version"] - 1)
        assert p.task_guide.get_review(w, "reviewer", ref)["status"] == decision
        p.task_workflow.cancel(w, "admin", "guided", state["checkpoint_version"])
    else:
        p.task_templates.plan(w, "admin", template, {**inputs, "args": {"amount": 200}}, before["context_ref"])
    assert not p.task_workflow.get(w, "admin", "guided")["approvals_valid"]
    review = p.task_guide.get_review(w, "reviewer", ref)
    assert review["status"] == "revoked" and not review["can_review"]
    assert p.task_guide.list_reviews(w, "reviewer")["total"] == 0
    assert p.task_guide.list_grants(w, "client")["total"] == 0
    with pytest.raises(AccessDeniedError):
        p.tasks.get_progress(w, "client", "guided", grant)
    with pytest.raises(ValidationError):
        p.action.approve(w, "reviewer", ref, True)
    with pytest.raises(AccessDeniedError):
        p.action.request_approval(w, "admin", review["preview_ref"])
    assert not p.ctx.repo.list("action_execution", w)


def test_plan_replacement_rolls_back_when_task_cannot_be_invalidated(platform, workspace_id, monkeypatch):
    p = platform
    w, inputs = scenario(p, workspace_id, "query_objects")
    old = begin(p, w, "query_objects", inputs)
    with pytest.raises(ValidationError):
        p.task_templates.plan(w, "admin", "query_objects", inputs, old["context_ref"], invalidate=False)
    monkeypatch.setattr(p.task_workflow, "_save", stop)
    with pytest.raises(ProcessStopped):
        p.task_templates.plan(w, "admin", "query_objects", {**inputs, "limit": 19}, old["context_ref"])
    plan, = p.ctx.repo.list("task_plan", w)
    assert plan["status"] == "ready" and plan["approvals_valid"]
    assert not p.task_workflow.get(w, "admin", "guided").get("plan_stale")

