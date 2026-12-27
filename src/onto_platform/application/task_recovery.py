"""Reconciliation observes committed business operations. It never dispatches a write."""
from __future__ import annotations

from ..errors import AccessDeniedError, ConcurrencyConflictError, ValidationError
from .business_actions import EXECUTION_KIND, receipt_id
from .task_contract import ACTION_STEPS, step_effect

UNCERTAIN = "reconciliation_required"
EXTERNAL = {"publish_release", *ACTION_STEPS.values()}


def require_claim(ctx, wid, actor, binding):
    if not binding:
        return
    task = ctx.must_get("task_run", wid, binding["task_id"])
    if (task["owner"] != actor or task["status"] != "running" or task.get("plan_stale")
            or not any(s.get("claim_id") == binding["claim_id"] and s["id"] == binding["step_id"]
                       and s["status"] == "running" for s in task["steps"])):
        raise ConcurrencyConflictError("执行检查点已失效，未提交变更。")


def binding(task, step):
    return {"task_id": task["id"], "step_id": step["id"], "claim_id": step["claim_id"]}


def guard_preview(platform, task, step):
    """Check the same resources as the owner's preview before the first mutation."""
    template = task["template_id"]
    if not task.get("preview_digest") or step_effect(template, step["id"]) == "check":
        return
    if any(s["status"] == "succeeded" and step_effect(template, s["id"]) != "check" for s in task["steps"]):
        return
    report = platform.task_guide.validate(task["workspace_id"], task["owner"], template, task["inputs"])
    if report["preview_digest"] != task["preview_digest"]:
        raise ConcurrencyConflictError("预检后输入、权限或资源已变化，请刷新并重新检查计划。")


def _result(ref, status):
    return {"receipt_ref": ref, "status": status}


def observe(platform, task, step, *, reconcile=False):
    """Return None only if this exact claim has never acquired an external intent."""
    wid, actor = task["workspace_id"], task["owner"]
    ctx, sid = platform.ctx, step["id"]
    expected = binding(task, step)
    if sid == "publish_release":
        ctx.require_action(actor, wid, "release.deploy")
        row = ctx.repo.get("deployment_task", wid, expected["claim_id"])
        if not row:
            return None
        if (row.get("workflow") != expected or row["actor"] != actor
                or row["release_id"] != task["inputs"]["version"]
                or row["fingerprint"] != task["results"]["validate_ontology"]["fingerprint"]):
            raise ConcurrencyConflictError("发布记录与任务不符，请由管理员核对。")
        if row["status"] == "active":
            return {"release_id": row["release_id"], "status": "succeeded"}
        return {"release_id": row["release_id"], "status": row["status"]}
    if sid not in ACTION_STEPS.values():
        return None
    repair = sid == "apply_fix"
    key = ("repair:" if repair else "workflow:") + task["id"]
    ref = receipt_id(wid, key)
    receipt = ctx.repo.get(EXECUTION_KIND, wid, ref)
    if not receipt:
        return None
    preview = task["results"]["approve_fix" if repair else "approve_action"]
    if (receipt.get("workflow") != expected or receipt["actor"] != actor
            or receipt["preview_ref"] != preview["preview_ref"] or receipt["approval_ref"] != preview["approval_ref"]
            or receipt["action_ref"] != task["inputs"]["action_ref" if repair else "capability_id"]
            or receipt["target_ref"] != task["inputs"]["object_ref" if repair else "target"]):
        raise ConcurrencyConflictError("业务回执与任务不符，拒绝重试。")
    if reconcile:
        receipt = platform.action.reconcile(wid, actor, ref)["receipt"]
    return _result(ref, receipt["status"])


def recover(service, wid, actor, task_id, checkpoint_version):
    ctx = service._ctx
    ctx.require(actor, wid, "editor")
    row, version = service._load(wid, task_id)
    if actor != row["owner"]:
        raise AccessDeniedError("只有发起人可以对账。")
    if type(checkpoint_version) is not int or version != checkpoint_version:
        raise ConcurrencyConflictError("检查点已变更，请刷新任务。")
    if not row.get("template_id") or row["status"] not in ("running", UNCERTAIN):
        raise ValidationError("仅可核对执行中或结果未知的标准任务。")
    step = next((s for s in row["steps"] if s["status"] in ("running", UNCERTAIN)), None)
    if not step or not step.get("claim_id"):
        raise ValidationError("旧任务缺少执行凭据，请人工核对业务记录。")
    # Never hold the repository lock while asking a downstream handler for a receipt.
    observed = observe(service._platform, row, step, reconcile=True)
    with ctx.transaction():
        fresh, current = service._load(wid, task_id)
        if current != version:
            raise ConcurrencyConflictError("对账时检查点已变化，请刷新任务。")
        # Serialize a missing-intent reset against the original worker's claim guard.
        observed = observe(service._platform, fresh, step) or observed
        if not observed:
            if row["status"] == UNCERTAIN:
                raise ConcurrencyConflictError("丢失原有业务凭据，请人工核对。")
            step.update(status="pending", claim_id=None, started_at=None, error=None, approved=False)
            row["status"] = "active"
            service._refresh(row)
            outcome = "not_dispatched"
        elif observed["status"] == "succeeded":
            step.update(status="succeeded", result=observed, error=None, finished_at=ctx.clock())
            row["results"][step["id"]] = observed
            service._refresh(row)
            outcome = "confirmed"
        elif observed["status"] == "failed":
            step.update(status="failed", result=observed, error="下游报告失败，请检查业务回执。", finished_at=ctx.clock())
            row["status"] = "failed"
            outcome = "failed"
        else:
            step.update(status=UNCERTAIN, result=observed, error="暂未查到确定结果。请稍后再次对账，勿重复提交。")
            row["status"] = UNCERTAIN
            outcome = "unknown"
        row["updated_at"] = ctx.clock()
        service._record(row, actor, "step.reconciled", step["id"], {"outcome": outcome})
        new_version = service._save(row, version)
        service._audit(actor, wid, "task.reconciled", task_id, {"step_id": step["id"], "outcome": outcome})
    return {"task_id": task_id, "step_id": step["id"], "checkpoint_version": new_version,
            "status": row["status"], "reconciliation": outcome, "dispatched": False}

