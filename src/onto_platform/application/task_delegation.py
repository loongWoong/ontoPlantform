"""Bound workflow handoff. Responses are summaries, never internal task rows."""
from __future__ import annotations

from ..errors import AccessDeniedError, ValidationError
from .task_contract import KINDS, step_effect
from .task_templates import TEMPLATE_BY_ID


def can_edit(ctx, workspace_id, actor):
    try:
        ctx.require(actor, workspace_id, "editor")
        return True
    except AccessDeniedError:
        ctx.require(actor, workspace_id, "viewer")
        return False


def issue_constraints(record, scope, scopes):
    if not record:
        return scope if isinstance(scope, dict) else {}
    run, _ = record
    if "task.cancel" in scopes or "task.read" not in scopes:
        raise ValidationError("标准任务需要进度读取权限，取消操作由发起人完成。")
    if run.get("plan_stale") or run["status"] in ("failed", "cancelled", "succeeded"):
        raise ValidationError("任务已结束或计划已变更。")
    custom = scope if isinstance(scope, dict) else {}
    if set(custom) - {"operations", "allow", "scopes", "steps"}:
        raise ValidationError("未知授权限制，仅可指定操作与检查步骤。")
    spec = KINDS[run["template_id"]]
    permitted = [s["id"] for s in run["steps"] if s["id"] in spec.review_steps
                 and s["kind"] == "business" and not s.get("requires_approval")
                 and step_effect(run["template_id"], s["id"]) == "check"]
    steps = custom.get("steps", permitted if "task.resume" in scopes else [])
    if (not isinstance(steps, list) or any(s not in permitted for s in steps)
            or bool(steps) != ("task.resume" in scopes)):
        raise ValidationError("仅允许委托目录标为可接力的检查步骤。")
    return {"plan_ref": run["plan_ref"], "input_digest": run["input_digest"],
            "template_id": run["template_id"], "steps": list(dict.fromkeys(steps))}


def require_binding(grant, task, workflow):
    limits = grant.get("constraints") or {}
    if not workflow:
        if limits.get("plan_ref"):
            raise AccessDeniedError("原任务已不可用。")
        return
    run = workflow[0]
    if (grant["delegator"] != run["owner"] or run.get("plan_stale") or run.get("status") == "cancelled"
            or grant["context_ref"] != task["context_ref"]
            or grant["task_version"] != task["version"]
            or not limits.get("plan_ref")
            or any(limits.get(k) != run.get(k) for k in ("template_id", "plan_ref", "input_digest"))):
        raise AccessDeniedError("授权与当前任务版本不一致，请由发起人重新授权。")


def delegable(run, step, grant):
    return bool(grant and "task.resume" in grant["scope"] and step and step["status"] == "ready"
                and step["kind"] == "business" and not step["requires_approval"]
                and step["id"] in (grant.get("constraints") or {}).get("steps", [])
                and step["id"] in KINDS[run["template_id"]].review_steps
                and step_effect(run["template_id"], step["id"]) == "check")


def progress(run, version, grant, *, editable=True):
    template = run["template_id"]
    steps = [{"id": s["id"], "title": s["title"], "status": s["status"],
              "effect": step_effect(template, s["id"])} for s in run["steps"]]
    step = next((s for s in run["steps"] if s["status"] not in ("succeeded", "cancelled")), None)
    status = run["status"]
    can_resume = (editable and status == "active" and not run.get("plan_stale") and step is not None
                  and (delegable(run, step, grant) if grant else step["status"] == "ready"))
    effect = step_effect(template, step["id"]) if step else None
    if run.get("plan_stale"):
        next_action = "replan"
    elif status in ("succeeded", "cancelled", "failed"):
        next_action = "stop"
    elif not editable:
        next_action = "return_to_owner" if grant else "inspect"
    elif status == "running":
        next_action = "refresh"
    elif can_resume and effect == "check":
        next_action = "resume"
    elif can_resume:
        next_action = "confirm"
    elif status == "manual_required" and grant and "input.write" in grant["scope"]:
        next_action = "propose_input"
    elif grant:
        next_action = "return_to_owner"
    elif status == "reconciliation_required":
        next_action = "reconcile"
    elif status == "waiting_approval":
        next_action = "review"
    else:
        next_action = "inspect"
    return {"template_id": template, "title": TEMPLATE_BY_ID[template]["title"],
            "risk": KINDS[template].risk, "status": status, "state": status,
            "step": step["id"] if step else None, "step_title": step["title"] if step else None,
            "read_only": not editable, "next_action": next_action, "can_resume": can_resume, "effect": effect,
            "can_run_checks": next_action == "resume",
            "version": version, "checkpoint_version": version, "updated_at": run["updated_at"],
            "missing": (step.get("manual_entry") or {}).get("required_inputs", []) if step else [],
            "steps": steps, "steps_done": sum(s["status"] == "succeeded" for s in steps)}


def evidence(run, version, cursor, limit):
    if type(cursor) is not int or cursor < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValidationError("请使用有效的游标和分页大小。")
    rows = []
    for step in run["steps"]:
        if step["status"] != "succeeded":
            continue
        result = run["results"].get(step["id"]) or {}
        # Do not expose object identifiers, rule hits, samples, action inputs,
        # approval references, raw handler output, secrets or historic object counts.
        summary = {k: result[k] for k in ("verified", "validated", "mode", "lifecycle", "schema_changed",
                                         "published", "object_count", "relation_count", "property_count")
                   if k in result}
        if "coverage" in result:
            summary["full_scope"] = result["coverage"].get("full_scope")
        rows.append({"kind": "workflow_step", "step": step["id"], "title": step["title"],
                     "status": step["status"], "finished_at": step["finished_at"], "summary": summary})
    end = cursor + limit
    return {"task_id": run["id"], "state": run["status"], "version": version,
            "evidence": rows[cursor:end], "cursor": cursor, "limit": limit,
            "next_cursor": end if end < len(rows) else None}

