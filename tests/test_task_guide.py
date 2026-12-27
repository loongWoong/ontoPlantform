"""Acceptance of the same guided contract used by UI, MCP and SDK clients."""
from copy import deepcopy

import pytest

from conftest import http_get, http_post
from onto_platform.application.task_contract import KINDS
from onto_platform.errors import AccessDeniedError, ConcurrencyConflictError, ValidationError


def scenario(p, w, template):
    """Create only genuine domain prerequisites. Return the workspace and user input."""
    if template == "create_ontology":
        w = p.workspaces.create("园区设备", actor="admin")["id"]
        return w, {"name": "设施", "objects": [
            {"name": name, "description": desc, "identity": ["code"],
             "properties": [{"name": "code", "type": "string", "required": True}]}
            for name, desc in [("Device", "设备"), ("Site", "园区")]],
            "relations": [{"name": "locatedAt", "source": "Device", "target": "Site",
                           "description": "位于", "cardinality": "many-to-one"}]}
    if template == "connect_data":
        return w, {"source": p.ctx.repo.list("datasource", w)[0]["id"], "dataset": "vehicles"}
    if template == "configure_mapping":
        from test_ontology_mapping import _snapshot, _draft, FIELDS
        return w, {"source": _snapshot(p, w)[0]["id"], "asset": "vehicles", "draft_ref": _draft(p, w),
                   "object_type": "Vehicle", "mappings": FIELDS, "key_fields": ["vehicle_id", "site_id"]}
    if template == "publish_ontology":
        return w, {"version": p.releases.cut(w, "admin")["id"]}
    if template == "query_objects":
        return w, {"object_type": "Vehicle", "filters": {"balance__gt": 10}, "limit": 20}
    if template == "build_dashboard":
        row = p.query.create(w, "admin", kind="object", type_ref="Vehicle")
        return w, {"title": "车辆清单", "query_refs": [row["query_ref"]]}
    if template in ("create_rule", "analyze_anomaly"):
        sample = {"object_type": "Vehicle", "object_refs": ["Vehicle/V001"]}
        cond = {"field": "balance", "op": "gt", "value": 10}
        if template == "create_rule":
            return w, {**sample, "name": "余额上限", "condition": cond}
        rule = p.rules.create(w, "admin", "余额上限", "Vehicle", cond, message="超出上限")
        rule = p.rules.publish(w, "admin", rule["id"])
        return w, {**sample, "rule_version": f"{rule['id']}@v{rule['version']}"}
    from test_business_actions import _world, DeductHandler
    w = _world(p)
    p.action.register_handler("adjust", DeductHandler(p, w))
    action = p.action.register(w, "admin", "调整", "Account", handler_key="adjust",
                               requires_approval=True, affected_fields=["balance"],
                               params_schema={"amount": {"type": "number", "required": True}})
    if template == "execute_action":
        return w, {"target": "Account/A1", "capability_id": action["action_ref"], "args": {"amount": 100}}
    assert template == "diagnose_repair"
    draft = p.rules.create(w, "admin", "超过上限", "Account",
                           {"field": "balance", "op": "gt", "value": 900}, message="超过上限")
    rule = p.rules.publish(w, "admin", draft["id"])
    return w, {"symptom": "余额超限", "object_ref": "Account/A1", "action_ref": action["action_ref"],
               "rule_version": f"{rule['id']}@v{rule['version']}", "args": {"amount": 100}}


def begin(p, w, template, inputs, task_id="guided"):
    guide = p.task_guide
    before = deepcopy(inputs)
    def snapshot():
        return [p.ctx.repo.list(k, w) for k in ("ontology", "task_run", "task_plan", "interaction_context",
                "saved_query", "rule", "action_preview", "action_receipt", "action_approval", "mapping_spec")]
    current = deepcopy(snapshot())
    report = guide.validate(w, "admin", template, inputs)
    assert report["valid"] and report["executed"] is False, report
    assert current == snapshot() and before == inputs
    with pytest.raises(ConcurrencyConflictError):
        guide.begin(w, "admin", template, inputs, "stale", task_id)
    state = guide.begin(w, "admin", template, inputs, report["preview_digest"], task_id)
    assert guide.begin(w, "admin", template, inputs, report["preview_digest"], task_id) == state
    assert guide.list_tasks(w, "admin", "open")["items"][0]["steps_done"] == 0
    return state


@pytest.mark.parametrize("template", KINDS)
def test_guided_workflow_verifies_each_template(platform, workspace_id, template):
    p = platform
    w, inputs = scenario(p, workspace_id, template)
    guide = p.task_guide
    state = begin(p, w, template, inputs)
    catalog = guide.get_catalog(w, "admin")["templates"]
    meta = next(r for r in catalog if r["id"] == template)
    assert meta["enabled"]
    for step in meta["steps"]:
        patch = {}
        if state["status"] == "waiting_approval":
            assert step["effect"] == "confirm"
            patch = {"approve_step": step["id"]}
            if template in ("execute_action", "diagnose_repair"):
                assert not guide.list_reviews(w, "admin")["items"]
                row, = guide.list_reviews(w, "reviewer")["items"]
                review = guide.get_review(w, "reviewer", row["approval_ref"])
                assert review["can_review"] and review["before"] == {"balance": 1000}
                p.action.approve(w, "reviewer", row["approval_ref"], True)
                assert not guide.list_reviews(w, "reviewer")["items"]
        state = p.task_workflow.resume(w, "admin", "guided", state["checkpoint_version"], patch)
        assert not state.get("error"), state.get("error")
    assert state["status"] == "succeeded"
    assert guide.list_tasks(w, "admin", "open")["total"] == 0
    if template == "create_ontology":
        draft = p.ontologies.get(w, "admin")
        assert draft["relations"]["locatedAt"]["cardinality"] == "many-to-one"
        assert draft["objects"]["Device"]["description"] == "设备"
    if template == "query_objects":
        out = guide.get_result(w, "admin", "guided")
        assert out["rows"] and all(r["properties"]["balance"] > 10 for r in out["rows"])
        p.state.update_object(w, "admin", "Vehicle/V001", {"balance": -10})
        with pytest.raises(ConcurrencyConflictError):
            guide.get_result(w, "admin", "guided")
    if template == "build_dashboard":
        preview = guide.get_result(w, "admin", "guided")
        assert preview["interactive"] and preview["query_refs"] == inputs["query_refs"]
    if template in ("execute_action", "diagnose_repair"):
        assert p.ctx.gateway_for(w).get_object("Account/A1")["properties"]["balance"] == 900


def test_catalog_scopes_validation_and_preview_binding(platform, workspace_id):
    p, w = platform, workspace_id
    guide = p.task_guide
    p.workspaces.add_member(w, "viewer", "viewer", "admin")
    p.workspaces.add_member(w, "other", "editor", "admin")
    catalog = guide.get_catalog(w, "viewer", "查询车辆")
    assert not any(t["enabled"] for t in catalog["templates"])
    assert not catalog["selection"]["candidates"]
    assert guide.get_catalog(w, "admin", "查询车辆")["selection"]["suggested_inputs"] == {"object_type": "Vehicle"}
    assert guide.get_catalog(w, "admin", "查询车辆和收费站")["selection"]["needs_choice"]
    assert not guide.get_catalog(w, "admin", "做点事情")["selection"]["candidates"]
    for name in KINDS:
        invalid = guide.validate(w, "admin", name, {"forged": True})
        assert {"unknown_field", "required"} <= {e["code"] for e in invalid["issues"]}
        assert not invalid["preview_digest"]
    args = {"object_type": "Vehicle"}
    with pytest.raises(AccessDeniedError):
        guide.validate(w, "viewer", "query_objects", args)
    for patch in ({"filters": {"unknown": 1}}, {"filters": {"balance": True}},
                  {"filters": {"balance__wrong": 3}}, {"limit": False}, {"limit": 501}):
        assert not guide.validate(w, "admin", "query_objects", {**args, **patch})["valid"]
    digest = guide.validate(w, "admin", "query_objects", args)["preview_digest"]
    with pytest.raises(ConcurrencyConflictError):
        guide.begin(w, "other", "query_objects", args, digest, "same")
    with pytest.raises(ConcurrencyConflictError):
        guide.begin(w, "admin", "query_objects", {**args, "limit": 3}, digest, "same")
    guide.begin(w, "admin", "query_objects", args, digest, "same")
    assert not guide.list_tasks(w, "other")["items"]
    with pytest.raises(ConcurrencyConflictError):
        guide.begin(w, "admin", "query_objects", {**args, "limit": 3}, digest, "same")
    opts = guide.get_options(w, "admin", "objects", limit=1)
    assert opts["total"] == 2 and opts["next_offset"] == 1
    assert all(set(r) == {"id", "label", "kind"} for r in guide.get_options(w, "admin", "sources")["items"])
    with pytest.raises(ValidationError):
        guide.get_options(w, "admin", "objects", offset=-1)


def test_http_task_guide_and_boolean_decisions(http_server):
    base, w = http_server
    url = f"/api/workspaces/{w}"
    get = lambda sub: http_get(base, url + "/task-guide/" + sub)
    status, data = get("catalog")
    assert status == 200 and len(data["templates"]) == 10
    assert get("options?resource=objects&limit=1")[1]["next_offset"] == 1
    args = {"inputs": {"object_type": "Vehicle"}, "template_id": "query_objects"}
    status, result = http_post(base, url + "/task-guide/validate", args)
    assert status == 200 and result["valid"], result
    status, task = http_post(base, url + "/task-guide/begin",
                             {**args, "task_id": "guided", "preview_digest": result["preview_digest"]})
    assert status == 200 and task["checkpoint_version"] > 0, task
    assert get("tasks")[1]["items"][0]["id"] == "guided"
    for route in ("action/approve", "release/approve", "app/approve-publish"):
        for extra in ({"approved": "false"}, {"approved": 1}, {}, {"approved": None}):
            status, error = http_post(base, url + "/" + route, {"approval_ref": "bad", **extra})
            assert status == 400 and "boolean" in str(error), error



def test_dashboard_system_column_does_not_hide_real_data():
    from onto_platform.application.task_guide import _table_rows
    rows = _table_rows([({"数值": "abc", "属性 · 数值": 0}, 31), ({"数值": "xyz"}, False)], "数值")
    assert rows == [{"数值": 31, "属性 · 属性 · 数值": "abc", "属性 · 数值": 0},
                    {"数值": False, "属性 · 属性 · 数值": "xyz"}]
