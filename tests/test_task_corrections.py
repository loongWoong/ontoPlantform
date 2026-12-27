"""Negative validation, corrected submissions and approval lifetime."""

from copy import deepcopy

import pytest

from onto_platform.errors import AccessDeniedError, ConcurrencyConflictError, ValidationError
from test_task_guide import begin, scenario
from test_mapping_coverage import FIELDS, _prepare, _rows


def _run_to_pause(p, w, run):
    for _ in range(10):
        if run["status"] != "active":
            return run
        p.task_workflow.resume(w, "admin", run["id"], run["checkpoint_version"])
        run = p.task_workflow.get(w, "admin", run["id"])
    raise AssertionError("task did not stop")


def test_blocked_mapping_keeps_report_and_can_be_corrected(platform, workspace_id):
    p, w = platform, workspace_id
    rows = _rows(23)
    rows[-1].update(vid="V1", site="S2", label_raw="not-for-task-history")
    source, ref, _ = _prepare(p, w, rows)
    args = {"source": source["id"], "asset": "a", "draft_ref": ref, "object_type": "Vehicle",
            "mappings": FIELDS, "key_fields": ["vehicle_id"]}
    first = begin(p, w, "configure_mapping", args)
    p.workspaces.add_member(w, "helper", "editor", "admin")
    grant = p.tasks.handoff(w, "admin", "guided", "user:helper", ["task.read", "task.resume"])
    for _ in range(2):
        first = p.task_workflow.resume(w, "admin", "guided", first["checkpoint_version"])
    blocked = p.tasks.run_checks(w, "helper", "guided", first["checkpoint_version"], grant)
    assert blocked["status"] == "failed" and blocked["checks_completed"] == []
    assert "mapping_report" not in str(blocked)
    old = p.task_workflow.get(w, "admin", "guided")
    step = next(s for s in old["steps"] if s["id"] == "review_mapping")
    report = step["result"]
    assert step["status"] == "failed" and "review_mapping" not in old["results"]
    assert report["code"] == "mapping_blocked" and report["issue_count"] == 1
    assert report["coverage"]["checked_rows"] == len(rows)
    assert len(report["field_checks"]) == len(FIELDS)
    assert "samples" not in str(report) and "not-for-task-history" not in str(old)
    stored = p.ctx.repo.get("mapping_validation_report", w, report["report_ref"])
    assert stored["valid"] is False and stored["coverage"] == report["coverage"]
    assert old["revision_mode"] == "repair_mapping"
    assert not p.mapping.get(w, "admin", ref)["confirmed_key_fields"]
    corrected = {**args, "key_fields": ["vehicle_id", "site_id"]}
    digest = p.task_guide.validate(w, "admin", "configure_mapping", corrected)["preview_digest"]
    version = old["checkpoint_version"]
    with pytest.raises(ConcurrencyConflictError):
        p.task_guide.revise(w, "admin", "guided", version, corrected, "wrong", "fixed")
    assert p.task_workflow.get(w, "admin", "guided") == old
    new = p.task_guide.revise(w, "admin", "guided", version, corrected, digest, "fixed")
    assert new["replaces"] == "guided" and not new["results"]
    assert p.task_guide.revise(w, "admin", "guided", version, corrected, digest, "fixed") == new
    with pytest.raises(AccessDeniedError):
        p.tasks.get_progress(w, "helper", "guided", grant)
    original = p.task_workflow.get(w, "admin", "guided")
    assert original["status"] == "failed" and original["replaced_by"] == new["id"]
    assert not original["revision_mode"] and step in original["steps"]
    waiting = _run_to_pause(p, w, new)
    assert waiting["status"] == "waiting_approval", waiting
    done = p.task_workflow.resume(w, "admin", "fixed", waiting["checkpoint_version"], {"approve_step": "save_mapping"})
    assert done["status"] == "succeeded"
    assert p.mapping.get(w, "admin", ref)["confirmed_key_fields"] == corrected["key_fields"]
    assert p.ctx.repo.get("mapping_validation_report", w, report["report_ref"]) == stored


@pytest.mark.parametrize("template", ["execute_action", "diagnose_repair"])
@pytest.mark.parametrize("decision", ["reject", "expire"])
def test_new_application_never_inherits_old_approval(platform, workspace_id, template, decision):
    p = platform
    w, args = scenario(p, workspace_id, template)
    run = _run_to_pause(p, w, begin(p, w, template, args))
    version = run["checkpoint_version"]
    assert run["status"] == "waiting_approval" and not run["revision_mode"]
    values = deepcopy(args)
    values["args"]["amount"] = 99
    digest = p.task_guide.validate(w, "admin", template, values)["preview_digest"]
    with pytest.raises(ValidationError):
        p.task_guide.revise(w, "admin", "guided", version, values, digest, "fixed")
    review, = p.task_guide.list_reviews(w, "reviewer")["items"]
    ref = review["approval_ref"]
    p.action.approve(w, "reviewer", ref, decision == "expire", "请重新核对")
    if decision == "expire":
        from onto_platform.application.business_actions import APPROVAL_KIND
        approval, rev = p.ctx.load_versioned(APPROVAL_KIND, w, ref)
        approval["expires_at"] = "2000-01-01T00:00:00+00:00"
        p.ctx.save_versioned(APPROVAL_KIND, approval, rev)
    assert p.task_workflow.get(w, "admin", "guided")["revision_mode"] == "request_again"
    new = p.task_guide.revise(w, "admin", "guided", version, values, digest, "fixed")
    assert new["results"] == {} and ref not in str(new)
    assert p.task_workflow.get(w, "admin", "guided")["status"] == "cancelled"
    assert p.task_guide.get_review(w, "admin", ref)["status"] in ("rejected", "revoked")
    waiting = _run_to_pause(p, w, new)
    assert waiting["status"] == "waiting_approval"
    pending, = p.task_guide.list_reviews(w, "reviewer")["items"]
    assert pending["approval_ref"] != ref
    assert not p.ctx.repo.list("action_execution", w)

