"""Verify persisted business results independently from workflow state."""
import pytest

from onto_platform.errors import AccessDeniedError, ValidationError


def start(p, wid, template, inputs):
    context = p.context.resolve(wid, "admin", "review", ["Vehicle/V001"])
    plan = p.task_templates.plan(wid, "admin", template, inputs, context["context_ref"])
    return p.task_templates.instantiate(wid, "admin", plan["plan_ref"], "review")


def advance(p, wid, state, patch=None):
    return p.task_workflow.resume(wid, "admin", "review", state["checkpoint_version"], patch)


def test_missing_release_fails_without_deploy(platform, workspace_id):
    p, w = platform, workspace_id
    before = p.releases.list(w, "admin")["deployment"]
    state = start(p, w, "publish_ontology", {"version": "nonexistent-v999"})
    result = advance(p, w, state)
    assert result["status"] == "failed" and "release not found" in result["error"]
    assert p.releases.list(w, "admin")["deployment"] == before


@pytest.mark.parametrize("change", [False, True])
def test_release_requires_stable_preview(platform, workspace_id, change):
    p, w = platform, workspace_id
    target = p.releases.cut(w, "admin")["id"]
    state = start(p, w, "publish_ontology", {"version": target})
    for _ in range(3):
        state = advance(p, w, state)
    assert state["status"] == "waiting_approval"
    with pytest.raises(ValidationError):
        advance(p, w, state, {"inputs": {"version": "other"}, "approve_step": "approve_publish"})
    state = advance(p, w, state, {"approve_step": "approve_publish"})
    if change:
        other = p.releases.cut(w, "admin")["id"]
        p.releases.deploy(w, "admin", other)
        assert advance(p, w, state)["status"] == "failed"
        assert p.releases.list(w, "admin")["deployment"]["release_id"] == other
    else:
        state = advance(p, w, state)
        assert p.releases.list(w, "admin")["deployment"]["release_id"] == target
        assert advance(p, w, state)["status"] == "succeeded"


def test_delegate_advances_real_query_and_revocation_stops_it(platform, workspace_id):
    p, w = platform, workspace_id
    state = start(p, w, "query_objects", {"object_type": "Vehicle"})
    p.workspaces.add_member(w, "bob", "editor", "admin")
    grant = p.tasks.handoff(w, "admin", "review", "user:bob",
                            ["task.read", "task.resume"], "2099-01-01T00:00:00+00:00")
    for _ in range(4):
        progress = p.tasks.get_progress(w, "bob", "review", grant)
        assert progress["version"] == state["checkpoint_version"]
        state = p.tasks.resume(w, "bob", "review", grant, progress["version"])
    assert state["step_id"] == "run_query"
    assert p.task_workflow.get(w, "admin", "review")["results"]["run_query"]["count"] > 0
    p.tasks.revoke(w, "admin", grant)
    with pytest.raises(AccessDeniedError):
        p.tasks.resume(w, "bob", "review", grant, state["version"])
    with pytest.raises(AccessDeniedError):
        p.task_workflow.resume(w, "bob", "review", state["version"])
    assert advance(p, w, state)["status"] == "succeeded"


def test_unwired_template_never_succeeds(platform, workspace_id):
    p, w = platform, workspace_id
    state = start(p, w, "configure_mapping", {"source": "source", "object_type": "Vehicle",
                                                "mappings": {"vid": "id"}})
    result = advance(p, w, state)
    assert result["status"] == "manual_required"
    assert result["manual_entry"]["route"] == "data"



def test_action_requires_independent_approval_and_readback(platform):
    from test_business_actions import _world, DeductHandler
    p = platform
    w = _world(p)
    handler = DeductHandler(p, w)
    p.action.register_handler("deduct", handler)
    action = p.action.register(w, "admin", "扣款", "Account", handler_key="deduct",
                               requires_approval=True, affected_fields=["balance"],
                               params_schema={"amount": {"type": "number", "required": True}})
    state = start(p, w, "execute_action", {"capability_id": action["action_ref"],
                                          "target": "Account/A1", "args": {"amount": 100}})
    for _ in range(3):
        state = advance(p, w, state)
    assert state["status"] == "waiting_approval"
    patch = {"approve_step": "approve_action"}
    with pytest.raises(ValidationError):
        advance(p, w, state, patch)
    assert handler.calls == 0
    request = p.task_workflow.get(w, "admin", "review")["results"]["explain_impact"]
    p.action.approve(w, "reviewer", request["approval_ref"])
    state = advance(p, w, state, patch)
    state = advance(p, w, state)
    assert advance(p, w, state)["status"] == "succeeded"
    assert handler.calls == 1
    assert p.ctx.gateway_for(w).get_object("Account/A1")["properties"]["balance"] == 900


def test_task_id_does_not_grant_access(platform, workspace_id):
    p, w = platform, workspace_id
    state = start(p, w, "query_objects", {"object_type": "Vehicle"})
    p.workspaces.add_member(w, "bob", "editor", "admin")
    with pytest.raises(AccessDeniedError):
        p.context.resolve(w, "bob", "review", [])
    with pytest.raises(AccessDeniedError):
        p.task_workflow.get(w, "bob", "review")
    with pytest.raises(AccessDeniedError):
        p.task_workflow.cancel(w, "bob", "review", state["checkpoint_version"])


def finish(p, w, template, args, approval=None):
    plan = p.task_templates.plan(w, "admin", template, args)
    state = p.task_templates.instantiate(w, "admin", plan["plan_ref"], template)
    for _ in plan["steps"]:
        patch = {"approve_step": approval} if state["status"] == "waiting_approval" else {}
        state = p.task_workflow.resume(w, "admin", template, state["checkpoint_version"], patch)
        assert not state.get("error"), state
    assert state["status"] == "succeeded", state
    return p.task_workflow.get(w, "admin", template)["results"]


def test_create_validated_unpublished_ontology(platform, empty_workspace):
    result = finish(platform, empty_workspace, "create_ontology", {
        "name": "设备", "objects": [{"name": "Device", "properties": [{"name": "code", "type": "string"}]}]})
    assert result["save_draft"]["lifecycle"] == "validated"


def test_rule_trial_publish_and_anomaly(platform, workspace_id):
    sample = {"object_type": "Vehicle", "object_refs": ["Vehicle/V001"]}
    result = finish(platform, workspace_id, "create_rule", {
        **sample, "name": "余额", "condition": {"field": "balance", "op": "gt", "value": 10}},
        "review_rule")
    rule = result["activate_rule"]
    evidence = finish(platform, workspace_id, "analyze_anomaly", {
        **sample, "rule_version": f"{rule['rule_id']}@v{rule['version']}"})
    assert evidence["inspect_drivers"]["hit_count"] == 1


def test_discover_existing_source(platform, workspace_id):
    source = platform.ctx.repo.list("datasource", workspace_id)[0]["id"]
    result = finish(platform, workspace_id, "connect_data",
                    {"source": source, "dataset": "vehicles"}, "confirm_ingest")
    assert result["confirm_ingest"]["snapshot_ref"]


def test_dashboard_bound_to_saved_query(platform, workspace_id):
    from test_page_compiler import _query
    ref = _query(platform, workspace_id)
    result = finish(platform, workspace_id, "build_dashboard",
                    {"title": "收费异常排行", "query_refs": [ref], "metrics": ["fee"], "dimensions": ["unit"]})
    assert result["save_dashboard"]["artifact_ref"]


def test_confirmed_composite_mapping(platform, workspace_id):
    from test_ontology_mapping import _snapshot, _draft, FIELDS
    source, _ = _snapshot(platform, workspace_id)
    result = finish(platform, workspace_id, "configure_mapping", {
        "source": source["id"], "asset": "vehicles", "draft_ref": _draft(platform, workspace_id),
        "object_type": "Vehicle", "mappings": FIELDS, "key_fields": ["vehicle_id", "site_id"]},
        "save_mapping")
    assert result["save_mapping"]["report_ref"]


def test_repair_requires_rule_hit_and_rechecks_after_action(platform):
    from test_business_actions import _world, DeductHandler
    p = platform
    w = _world(p)
    handler = DeductHandler(p, w)
    p.action.register_handler("adjust", handler)
    action = p.action.register(w, "admin", "调整", "Account", handler_key="adjust",
                               requires_approval=True, affected_fields=["balance"],
                               params_schema={"amount": {"type": "number", "required": True}})
    draft = p.rules.create(w, "admin", "超过上限", "Account",
                           {"field": "balance", "op": "gt", "value": 900}, message="超过上限")
    rule = p.rules.publish(w, "admin", draft["id"])
    state = start(p, w, "diagnose_repair", {"action_ref": action["action_ref"], "symptom": "超过上限",
                                            "rule_version": f"{rule['id']}@v{rule['version']}",
                                            "object_ref": "Account/A1", "args": {"amount": 100}})
    for _ in range(3):
        state = advance(p, w, state)
    assert state["status"] == "waiting_approval"
    request = p.task_workflow.get(w, "admin", "review")["results"]["propose_fix"]
    p.action.approve(w, "reviewer", request["approval_ref"])
    state = advance(p, w, state, {"approve_step": "approve_fix"})
    state = advance(p, w, state)
    assert advance(p, w, state)["status"] == "succeeded"
    results = p.task_workflow.get(w, "admin", "review")["results"]
    assert results["identify_cause"]["hits"] == 1
    assert results["verify_fix"]["hits"] == 0
    assert handler.calls == 1
