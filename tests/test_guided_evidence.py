"""Historical comparison and result reads must respect the current reader."""
from copy import deepcopy

import pytest

from test_task_guide import scenario, begin
from test_task_zero_etl import setup_path
from onto_platform.application.security.policy import default_policy_document
from onto_platform.errors import AccessDeniedError, ConcurrencyConflictError, ValidationError


def mask_field(p, w, field):
    policy = default_policy_document()
    for item in policy["actionPolicies"]:
        if item["action"] == "object.read":
            item["fieldMasks"] = [{"field": field, "mask": "plate"}]
    p.ctx.repo.put("membership", w, "approver", {"workspace_id": w, "user": "approver", "role": "owner"})
    saved = p.security.create_policy(w, "admin", document=policy)
    p.security.validate_policy(w, "admin", saved["id"])
    p.security.approve_policy(w, "approver", saved["id"])
    p.security.publish_policy(w, "approver", saved["id"])


def test_historical_endpoints_do_not_reuse_present_state(platform, workspace_id, monkeypatch):
    p = platform
    w, args = scenario(p, workspace_id, "analyze_anomaly")
    gateway = p.ctx.gateway_for(w)
    p.state.update_object(w, "admin", "Vehicle/V001", {"balance": 0})
    p.state.update_object(w, "admin", "Vehicle/V001", {"balance": 80})
    changes = deepcopy(gateway.observe_changes(0))
    assert len(changes) == 3
    for i, change in enumerate(changes):
        change["ts"] = f"2026-04-01T0{i}:00:00+00:00"
    monkeypatch.setattr(gateway, "observe_changes", lambda since: changes[since:])
    period = {"start": "2026-04-01T08:00:00+08:00", "end": "2026-04-01T09:30:00+08:00"}
    args["time_range"] = period
    guide = p.task_guide
    state = begin(p, w, "analyze_anomaly", args)
    done = p.tasks.run_checks(w, "admin", "guided", state["checkpoint_version"])
    assert done["status"] == "succeeded", done
    result = guide.get_result(w, "admin", "guided")
    assert result["tables"][0]["rows"] == [{"对象": "Vehicle/V001", "开始": "命中", "结束": "未命中"}]
    assert not result["tables"][1]["rows"]
    assert gateway.get_object("Vehicle/V001")["properties"]["balance"] == 80
    assert p.rule.evaluate(w, "admin", args["rule_version"], args["object_refs"])["hit_count"] == 1
    for invalid in ({"start": "2020-01-01T00:00:00Z", "end": period["end"]},
                    {"end": period["end"]}, {"start": period["end"], "end": period["start"]},
                    {**period, "end": "2099-05-01T00:00:00Z"}):
        check = guide.validate(w, "admin", "analyze_anomaly", {**args, "time_range": invalid})
        assert not check["valid"] and check["issues"][0]["field"] == "time_range"


def test_field_mask_changes_close_historical_rows_and_inference(platform, workspace_id):
    p, w = platform, workspace_id
    p.workspaces.add_member(w, "user", "editor", "admin")
    q = p.query.create(w, "user", kind="object", type_ref="Vehicle")
    assert p.query.get(w, "user", q["query_ref"])["result"]["rows"]
    mask_field(p, w, "plate")
    with pytest.raises(AccessDeniedError):
        p.query.get(w, "user", q["query_ref"])
    with pytest.raises(AccessDeniedError):
        p.task_guide.validate(w, "user", "query_objects", {"object_type": "Vehicle", "filters": {"plate": "A"}})
    result = p.query.recompute(w, "user", q["query_ref"])["result"]
    assert all("***" in r["object"]["properties"]["plate"] for r in result["rows"])
    with pytest.raises(ValidationError):
        p.query.create(w, "user", kind="object", type_ref="Vehicle", visibility_digest="bypass")


def test_task_and_saved_query_require_live_read_plan(platform):
    p = platform
    w, app, paths = setup_path(p)
    state = begin(p, w, "query_objects", {"object_type":"Vehicle", "paths":paths})
    done = p.tasks.run_checks(w, "admin", "guided", state["checkpoint_version"])
    saved = p.task_guide.save_query(w, "admin", "guided", done["version"])
    service = p.applications.read_plans
    spec = service.inspect(w, app, "admin", "vehicles_ext")["spec"]
    service.configure(w, app, "admin", "vehicles_ext", {**spec,"allow_agent":False})
    with pytest.raises(AccessDeniedError):
        p.task_guide.get_result(w, "admin", "guided")
    with pytest.raises(AccessDeniedError):
        p.query.get(w, "admin", saved["query_ref"])
    with pytest.raises(AccessDeniedError):
        p.query.recompute(w, "admin", saved["query_ref"])

