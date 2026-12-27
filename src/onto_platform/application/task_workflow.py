"""Durable workflow task plans, checkpoints and compensation (M03.3)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any

from ..errors import (
    AccessDeniedError, ConcurrencyConflictError, NotFoundError, ValidationError,
)
from . import template_execution, task_delegation, task_recovery
from .template_domains import BlockedCheck
from .common import ApplicationContext

TASK_RUN_KIND = "task_run"
WORKFLOW_SCHEMA = "onto.task-workflow/1"
STEP_KINDS = {"manual", "business", "noop", "invoke", "approval", "fail"}
STEP_STATUSES = {"pending", "ready", "manual_required", "waiting_approval", "running", "succeeded",
                 "failed", "cancelled", "compensated", "reconciliation_required"}


def workflow_contract() -> dict:
    return {
        "schema": WORKFLOW_SCHEMA,
        "start": "task_workflow.start(workspace_id, actor, task_id, steps, inputs)",
        "resume": "task.resume(task_id, checkpoint_version, patch) -> step_id, status",
        "step": {
            "id": "string", "depends_on": "list[string]",
            "kind": "manual|business|noop|invoke|approval|fail",
            "capability_id / function": "for invoke through channel.invoke(write=True)",
            "payload": "object or $refs to inputs/results",
            "input_refs": {"dest": "inputs.name | results.step_id.field"},
            "max_attempts": "1..10", "requires_approval": "boolean",
            "compensation": "optional {kind, capability_id, payload, max_attempts?}",
        },
        "status": "active|waiting_approval|running|reconciliation_required|succeeded|failed|compensating|manual_required|cancelled",
        "reconcile": "owner checks an interrupted template step without dispatching any business operation",
        "patch": {"inputs": "object", "approve_steps": "list[str]",
                  "approve_step": "string", "retry_step": "string"},
        "permission": "editor for writes/resume/cancel; viewer for reads",
        "concurrency": "checkpoint_version compare-and-set; stale clients conflict",
        "compensation": "failed step triggers reverse compensation; failed compensation goes manual_required and keeps original ledger",
        "errors": ["conflict", "validation (cycle/dependency/status)", "not_found", "access_denied"],
    }


def _now(ctx: ApplicationContext) -> str:
    return ctx.clock()


def _check_kind(kind: str, spec: dict) -> str:
    if kind not in STEP_KINDS:
        raise ValidationError(f"unknown step kind {kind!r}")
    if kind == "invoke" and not (spec.get("capability_id") or spec.get("function")):
        raise ValidationError("invoke step needs capability_id or function")
    return kind


def _normalize_step(raw: Any, index: int) -> dict:
    if not isinstance(raw, dict):
        raise ValidationError("each step must be an object")
    sid = str(raw.get("id") or "").strip()
    if not sid:
        raise ValidationError("every step needs a non-empty id")
    if raw.get("capability_id") or raw.get("function"):
        kind = "invoke"
    elif raw.get("kind") == "business":
        kind = "business"
    elif raw.get("requires_approval") or raw.get("kind") == "approval":
        kind = "approval"
    else:
        kind = str(raw.get("kind") or "noop")
    _check_kind(kind, raw)
    deps = raw.get("depends_on") or []
    if isinstance(deps, str):
        deps = [deps]
    if not isinstance(deps, list) or any(not isinstance(d, str) for d in deps):
        raise ValidationError(f"step {sid!r} depends_on must be a list of ids")
    max_attempts = raw.get("max_attempts", 3)
    try:
        max_attempts = int(max_attempts)
    except (TypeError, ValueError):
        raise ValidationError(f"step {sid!r} max_attempts must be an integer") from None
    if not 1 <= max_attempts <= 10:
        raise ValidationError(f"step {sid!r} max_attempts must be between 1 and 10")
    input_refs = raw.get("input_refs") or {}
    if not isinstance(input_refs, dict):
        raise ValidationError(f"step {sid!r} input_refs must be an object")
    step = {
        "id": sid, "index": index, "kind": kind, "depends_on": deps,
        "capability_id": raw.get("capability_id") or raw.get("function"),
        "payload": deepcopy(raw.get("payload") or {}), "input_refs": input_refs,
        "max_attempts": max_attempts, "attempts": 0,
        "requires_approval": bool(raw.get("requires_approval") or kind == "approval"),
        "approved": False, "status": "pending", "result": None, "error": None,
        "title": raw.get("title") or sid, "manual_entry": deepcopy(raw.get("manual_entry")),
        "checkpoint": raw.get("checkpoint"), "requires_model": bool(raw.get("requires_model")),
        "input_keys": list(raw.get("input_keys") or []),
        "compensation": deepcopy(raw.get("compensation")), "compensation_status": None,
        "started_at": None, "finished_at": None,
    }
    return step


def _validate_dag(steps: list[dict]) -> None:
    ids = [s["id"] for s in steps]
    if len(set(ids)) != len(ids):
        raise ValidationError("step ids must be unique")
    graph = {s["id"]: list(s["depends_on"]) for s in steps}
    for step in steps:
        for dep in step["depends_on"]:
            if dep == step["id"]:
                raise ValidationError(f"dependency cycle: {step['id']!r} depends on itself")
            if dep not in graph:
                raise ValidationError(f"step {step['id']!r} depends on unknown step {dep!r}")
    # Kahn's algorithm; an unresolved node is a cycle.
    indegree = {sid: len(deps) for sid, deps in graph.items()}
    edges: dict[str, list[str]] = {sid: [] for sid in graph}
    for sid, deps in graph.items():
        for dep in deps:
            edges[dep].append(sid)
    queue = [sid for sid, degree in indegree.items() if degree == 0]
    visited = 0
    while queue:
        sid = queue.pop()
        visited += 1
        for child in edges[sid]:
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    if visited != len(graph):
        remaining = ", ".join(sorted(sid for sid, degree in indegree.items() if degree > 0))
        raise ValidationError(f"dependency cycle among: {remaining}")


class TaskWorkflowService:
    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return workflow_contract()

    def _load(self, workspace_id: str, task_id: str) -> tuple[dict, int]:
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValidationError("task_id must be a non-empty string")
        row = self._ctx.repo.get_versioned(TASK_RUN_KIND, workspace_id, task_id)
        if row is None:
            raise NotFoundError(f"workflow task not found: {task_id!r}")
        return row

    def start(self, workspace_id: str, actor: str, task_id: str,
              steps: list[dict], inputs: dict | None = None,
              metadata: dict | None = None) -> dict:
        if metadata is not None:
            raise ValidationError("use task_templates.instantiate for standard tasks")
        return self._start(workspace_id, actor, task_id, steps, inputs)

    def _start(self, workspace_id: str, actor: str, task_id: str, steps: list[dict],
               inputs: dict | None = None, metadata: dict | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValidationError("task_id must be a non-empty string")
        if self._ctx.repo.get(TASK_RUN_KIND, workspace_id, task_id.strip()) is not None:
            raise ValidationError(f"workflow task already exists: {task_id!r}")
        if not isinstance(steps, list) or not steps:
            raise ValidationError("steps must be a non-empty list")
        normalized = [_normalize_step(raw, i) for i, raw in enumerate(steps)]
        _validate_dag(normalized)
        if metadata and not isinstance(metadata, dict):
            raise ValidationError("metadata must be an object")
        if any(s["kind"] == "business" for s in normalized) or (metadata or {}).get("template_id"):
            from .task_templates import TEMPLATE_BY_ID
            meta = metadata or {}
            plan = self._ctx.repo.get("task_plan", workspace_id, meta.get("plan_ref") or "")
            if (not plan or plan.get("actor") != actor or plan.get("template_version") != 2
                    or plan["template_id"] != meta.get("template_id")
                    or plan["steps"] != steps or plan["inputs"] != inputs
                    or plan.get("context_ref") != meta.get("context_ref")
                    or plan["input_digest"] != meta.get("input_digest")
                    or plan.get("superseded_by") or plan["status"] != "ready"
                    or plan["template_id"] not in TEMPLATE_BY_ID):
                raise ValidationError("business steps require an exact ready plan")
        if inputs is not None and not isinstance(inputs, dict):
            raise ValidationError("inputs must be an object")
        now = _now(self._ctx)
        record = {
            "id": task_id.strip(), "schema": WORKFLOW_SCHEMA,
            "workspace_id": workspace_id, "owner": actor,
            "status": "active", "steps": normalized,
            "inputs": deepcopy(inputs or {}), "results": {},
            "history": [{"at": now, "actor": actor, "event": "task.started"}],
            "created_at": now, "updated_at": now,
        }
        reserved = {"id", "schema", "workspace_id", "owner", "status", "steps",
                    "inputs", "results", "history", "created_at", "updated_at"}
        for key, value in (metadata or {}).items():
            if key not in reserved:
                record[key] = deepcopy(value)
        record["approvals_valid"] = True
        self._refresh(record)
        with self._ctx.transaction():
            self._ctx.save_versioned(TASK_RUN_KIND, record, 0)
            self._ctx.audit_event(actor, workspace_id, "task.started",
                                  record["id"], {"steps": len(normalized)})
        saved, version = self._load(workspace_id, record["id"])
        return self._view(saved, version)

    def get(self, workspace_id: str, actor: str, task_id: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row, version = self._load(workspace_id, task_id)
        if row.get("template_id") and row["owner"] != actor:
            raise AccessDeniedError("delegates must use scoped task progress")
        if row.get("template_id"):
            # Full details include original inputs and historic previews.
            self._ctx.require(actor, workspace_id, "editor")
        view = self._view(row, version)
        if row.get("template_id"):
            view["revision_mode"] = self._revision_mode(row)
            if row["template_id"] == "query_objects":
                from .task_practice import attach
                attach(self._ctx, view)
        return view

    def _revision_mode(self, row):
        """A new plan may supersede a negative check, never a dispatched operation."""
        from .task_contract import ACTION_STEPS, APPROVAL_STEPS, step_effect
        if row.get("plan_stale") or row["status"] not in ("active", "manual_required", "waiting_approval", "failed"):
            return None
        template = row["template_id"]
        writes = {s["id"] for s in row["steps"] if s["attempts"] and step_effect(template, s["id"]) != "check"}
        if not writes:
            return "revise"
        if (template == "configure_mapping" and row["status"] == "failed" and writes == {"suggest_mapping"}
                and any(s["id"] == "review_mapping" and s["status"] == "failed" and
                        (s.get("result") or {}).get("code") == "mapping_blocked" for s in row["steps"])):
            return "repair_mapping"
        if (template in ACTION_STEPS and row["status"] == "waiting_approval"
                and writes <= {"preview_impact", APPROVAL_STEPS[template]}):
            ref = row["results"].get(APPROVAL_STEPS[template], {}).get("approval_ref")
            if not ref:
                return None
            try:
                review = self._platform.task_guide.get_review(row["workspace_id"], row["owner"], ref)
            except (AccessDeniedError, NotFoundError, ValidationError):
                self._ctx.require(row["owner"], row["workspace_id"], "editor")
                return None
            if not review["restricted"] and (review["status"] in ("rejected", "expired") or review["stale"]):
                return "request_again"
        return None

    def _view(self, record: dict, version: int | None = None) -> dict:
        view = deepcopy(record)
        if version is not None:
            view["_version"] = version
            view["checkpoint_version"] = version
        return view

    def _refresh(self, record: dict) -> None:
        steps = record["steps"]
        by_id = {s["id"]: s for s in steps}
        for step in steps:
            if step["status"] in ("succeeded", "failed", "cancelled", "compensated", "running"):
                continue
            deps_done = all(by_id[d].get("status") == "succeeded" for d in step["depends_on"])
            if not deps_done:
                step["status"] = "pending" if step["status"] not in ("waiting_approval",) else step["status"]
                continue
            if step["kind"] == "manual" or (record.get("template_id") and step["kind"] == "noop"):
                step["status"] = "manual_required"
            elif step.get("requires_approval") and not step.get("approved"):
                step["status"] = "waiting_approval"
            else:
                step["status"] = "ready"
        record["status"] = self._status(record)

    def _status(self, record: dict) -> str:
        if record.get("status") == "cancelled":
            return "cancelled"
        steps = record["steps"]
        statuses = [s.get("status") for s in steps]
        if all(s == "succeeded" for s in statuses):
            return "succeeded"
        if any(s.get("compensation_status") == "failed" for s in steps):
            return "manual_required"
        if any(s == "failed" for s in statuses):
            return "failed"
        if any(s == "running" for s in statuses):
            return "running"
        if "manual_required" in statuses:
            return "manual_required"
        if any(s == "waiting_approval" for s in statuses):
            return "waiting_approval"
        if any(s.get("compensation_status") == "running" for s in steps):
            return "compensating"
        return "active"

    def progress(self, workspace_id: str, actor: str, task_id: str) -> dict:
        task = self.get(workspace_id, actor, task_id)
        return {
            "task_id": task_id, "status": task["status"],
            "version": task.get("checkpoint_version", task.get("_version")),
            "step_id": next((s["id"] for s in task["steps"] if s["status"] == "running"), None),
            "steps": [{"id": s["id"], "status": s["status"], "attempts": s.get("attempts", 0),
                       "depends_on": s.get("depends_on", [])} for s in task["steps"]],
        }

    def _resolved_payload(self, record: dict, step: dict) -> dict:
        payload = deepcopy(step.get("payload") or {})
        for dest, ref in (step.get("input_refs") or {}).items():
            value = self._resolve_ref(record, str(ref))
            if value is self._MISSING:
                raise ValidationError(f"step {step['id']!r} input reference {ref!r} is missing")
            payload[str(dest)] = value
        return payload

    def _resolve_ref(self, record: dict, ref: str) -> Any:
        parts = ref.split(".")
        if parts[0] not in ("inputs", "results"):
            return self._MISSING
        current: Any = record.get(parts[0])
        for part in parts[1:]:
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                return self._MISSING
        return deepcopy(current)

    def _invoke_step(self, workspace_id: str, actor: str, record: dict,
                     step: dict) -> dict:
        payload = self._resolved_payload(record, step)
        payload.setdefault("idempotency_key",
                           f"workflow:{record['id']}:{step['id']}")
        return self._platform.channel.invoke(
            workspace_id, actor, str(step.get("capability_id") or ""), payload,
            write=True, channel="workflow")

    def _execute_step(self, workspace_id: str, actor: str, record: dict,
                      step: dict) -> Any:
        resolved = self._resolved_payload(record, step)
        kind = step["kind"]
        if kind == "business":
            return template_execution.execute(self._platform, self._ctx, actor, record, step)
        if kind == "noop" or kind == "approval":
            return {"ok": True, "kind": kind, "payload": resolved}
        if kind == "fail":
            raise RuntimeError(str(step.get("error") or "simulated step failure"))
        if kind == "invoke":
            result = self._invoke_step(workspace_id, actor, record, step)
            if not result.get("ok"):
                raise RuntimeError(
                    f"capability invocation failed: {result.get('status')!r}")
            return result
        raise ValidationError(f"unsupported step kind {kind!r}")

    def _save(self, record: dict, version: int) -> int:
        return self._ctx.save_versioned(TASK_RUN_KIND, record, version)

    def reconcile(self, workspace_id: str, actor: str, task_id: str, checkpoint_version: int) -> dict:
        return task_recovery.recover(self, workspace_id, actor, task_id, checkpoint_version)

    def _complete(self, record, step, actor, result, version):
        wid = record["workspace_id"]
        if isinstance(result, BlockedCheck):
            # Persist the report and the failed verdict atomically. A blocked
            # check is never a successful dependency and must not be retried.
            from .task_contract import step_effect
            if not record.get("template_id") or step_effect(record["template_id"], step["id"]) != "check":
                raise ValidationError("写入步骤不能作为检查报告提交。")
            now = _now(self._ctx)
            step.update(status="failed", result=result.evidence, error=result.message, finished_at=now)
            record.update(status="failed", updated_at=now)
            self._record(record, actor, "step.failed", step["id"],
                         {"attempt": step["attempts"], "error": result.message})
            end = self._save(record, version)
            self._audit(actor, wid, "task.resumed", record["id"], {"step_id": step["id"], "status": "failed"})
            return {"task_id": record["id"], "step_id": step["id"], "status": "failed",
                    "checkpoint_version": end, "error": result.message if actor == record["owner"]
                    else "检查未通过，请交还发起人核对报告。"}
        step.update(status="succeeded", result=result, error=None, finished_at=_now(self._ctx))
        record["results"][step["id"]] = result
        record["updated_at"] = _now(self._ctx)
        self._record(record, actor, "step.completed", step["id"], {"ok": True})
        self._refresh(record)
        end = self._save(record, version)
        self._audit(actor, wid, "task.resumed", record["id"], {"step_id": step["id"], "status": "succeeded"})
        return {"task_id": record["id"], "step_id": step["id"], "status": record["status"],
                "checkpoint_version": end}

    def resume(self, workspace_id: str, actor: str, task_id: str,
               checkpoint_version: int, patch: dict | None = None, *,
               grant_ref: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        record, version = self._load(workspace_id, task_id)
        if record.get("template_id") and actor != record["owner"] and not grant_ref:
            raise AccessDeniedError("a live grant is required to continue this task")
        if record.get("status") == "cancelled":
            return {"task_id": task_id, "step_id": None, "status": "cancelled",
                    "checkpoint_version": version}
        if type(checkpoint_version) is not int:
            raise ValidationError("checkpoint_version must be an integer")
        if checkpoint_version != version:
            raise ConcurrencyConflictError(
                "checkpoint version conflict: read the latest task progress first")
        if patch is not None and not isinstance(patch, dict):
            raise ValidationError("patch must be an object")
        if record.get("template_id") and record["status"] in ("running", task_recovery.UNCERTAIN):
            raise ConcurrencyConflictError("workflow step already running or needs reconciliation")
        if record.get("template_id") and record.get("context_ref") and actor == record["owner"]:
            self._platform.context.get(workspace_id, actor, record["context_ref"])
        if record.get("template_id") and actor != record["owner"]:
            context, grant = self._platform.tasks._authorize(
                workspace_id, actor, task_id, grant_ref, "task.resume")
            if (context["owner"] != record["owner"] or not record.get("context_ref")
                    or context["context_ref"] != record["context_ref"] or patch):
                raise AccessDeniedError("delegation allows only bound workflow continuation")
        if record.get("template_id") and patch and "inputs" in patch:
            raise ValidationError("template inputs are frozen; replan to change inputs")
        if record.get("template_id") and any(s["kind"] == "noop" for s in record["steps"]):
            raise ValidationError("legacy placeholder plan; replan before resuming")
        if record.get("template_id") and patch and "retry_step" in patch:
            raise ValidationError("reconcile failed template and replan before retrying")
        if record.get("plan_stale"):
            raise ValidationError(
                "plan inputs changed; replan before resuming this task")
        patch = patch or {}
        if not isinstance(patch, dict):
            raise ValidationError("patch must be an object")
        allowed = {"inputs", "approve_steps", "approve_step", "retry_step"}
        unknown = sorted(set(patch) - allowed)
        if unknown:
            raise ValidationError("resume patch has unknown fields: " + ", ".join(unknown))
        changed = False
        if "inputs" in patch:
            if not isinstance(patch["inputs"], dict):
                raise ValidationError("patch.inputs must be an object")
            record["inputs"].update(deepcopy(patch["inputs"]))
            changed = True
        by_id = {s["id"]: s for s in record["steps"]}
        if "approve_steps" in patch and not isinstance(patch["approve_steps"], list):
            raise ValidationError("approve_steps must be a list")
        approvals = list(patch.get("approve_steps") or [])
        if patch.get("approve_step"):
            approvals.append(patch["approve_step"])
        for sid in approvals:
            step = by_id.get(str(sid))
            if step is None:
                raise ValidationError(f"unknown approval step {sid!r}")
            if step["kind"] != "approval" and not step.get("requires_approval"):
                raise ValidationError(f"step {sid!r} does not require approval")
            if record.get("template_id") and (len(approvals) != 1 or step.get("status") != "waiting_approval"):
                raise ValidationError("只能确认当前等待批准的步骤。")
            if step.get("status") == "waiting_approval":
                if record.get("template_id") in ("execute_action", "diagnose_repair"):
                    request = record["results"]["explain_impact" if sid == "approve_action" else "propose_fix"]
                    preview = self._platform.action.get_preview(
                        workspace_id, actor, request["preview_ref"])
                    self._platform.action._check_approval(
                        workspace_id, actor, preview, request["approval_ref"])
                step["approved"] = True
                changed = True
        retry_id = patch.get("retry_step")
        if retry_id:
            step = by_id.get(str(retry_id))
            if step is None:
                raise ValidationError(f"unknown retry step {retry_id!r}")
            if step.get("status") not in ("failed",):
                raise ValidationError("only a failed step can be retried")
            step.update({"status": "pending", "error": None, "attempts": 0,
                         "finished_at": None})
            record["status"] = "active"
            changed = True
        self._refresh(record)
        ready = next((s for s in record["steps"] if s["status"] == "ready"), None)
        if record.get("template_id") and actor != record["owner"]:
            if not task_delegation.delegable(record, ready, grant):
                raise AccessDeniedError("当前步骤超出授权范围，请交还发起人。")
        if ready is None and record["status"] == "manual_required":
            manual = next((s for s in record["steps"] if s["status"] == "manual_required"), None)
            if manual:
                return {"task_id": task_id, "status": "manual_required", "step_id": manual["id"],
                        "manual_entry": manual["manual_entry"], "checkpoint_version": version}
        if ready is None:
            if changed:
                self._record(record, actor, "task.resumed", None,
                             {"fields": sorted(patch)})
                new_version = self._save(record, version)
                self._audit(actor, workspace_id, "task.resumed", task_id,
                            {"checkpoint_version": new_version})
                return {"task_id": task_id, "step_id": next(
                    (s["id"] for s in record["steps"] if s["status"] == "waiting_approval"),
                    None), "status": record["status"], "checkpoint_version": new_version}
            return {"task_id": task_id, "step_id": next(
                (s["id"] for s in record["steps"] if s["status"] == "running"), None),
                "status": record["status"], "checkpoint_version": version}
        # Claim exactly one step by a compare-and-set on the task aggregate.
        ready["status"] = "running"
        ready["attempts"] = int(ready.get("attempts") or 0) + 1
        ready["started_at"] = _now(self._ctx)
        ready["claim_id"] = self._ctx.id_factory()
        record["status"] = "running"
        record["updated_at"] = _now(self._ctx)
        self._record(record, actor, "step.claimed", ready["id"],
                     {"attempt": ready["attempts"]})
        with self._ctx.transaction():
            if record.get("template_id") and actor != record["owner"]:
                self._platform.tasks._authorize(workspace_id, actor, task_id, grant_ref, "task.resume")
            claimed_version = self._save(record, version)
        standard = bool(record.get("template_id"))
        external = standard and ready["id"] in task_recovery.EXTERNAL
        try:
            if standard and not external:
                # Local domain documents and the checkpoint commit together. If the
                # process stops, recovery can safely reopen a claim with no commit.
                with self._ctx.transaction():
                    current, current_version = self._load(workspace_id, task_id)
                    if current_version != claimed_version:
                        raise ConcurrencyConflictError("执行检查点已变更。")
                    if actor != record["owner"]:
                        self._platform.tasks._authorize(workspace_id, actor, task_id, grant_ref, "task.resume")
                    task_recovery.guard_preview(self._platform, current, ready)
                    result = self._execute_step(workspace_id, actor, current, ready)
                    step = next(s for s in current["steps"] if s["id"] == ready["id"])
                    return self._complete(current, step, actor, result, claimed_version)
            result = self._execute_step(workspace_id, actor, record, ready)
            failure: Exception | None = None
        except Exception as exc:  # business failures are persisted, not lost
            result = None
            failure = exc
        if external:
            observed = task_recovery.observe(self._platform, record, ready)
            if observed:
                result = observed
                failure = (ValidationError("下游报告失败，请查看业务执行记录。")
                           if observed["status"] == "failed" else None)
            elif not failure:
                failure = ValidationError("找不到本次操作的业务凭据。")
        latest, latest_version = self._load(workspace_id, task_id)
        if latest.get("status") == "cancelled":
            # A cancellation won while the step was in flight.  Keep the
            # cancellation and do not overwrite it with the late result.
            return {"task_id": task_id, "step_id": ready["id"], "status": "cancelled",
                    "checkpoint_version": latest_version}
        step = next(s for s in latest["steps"] if s["id"] == ready["id"])
        if latest_version != claimed_version:
            raise ConcurrencyConflictError("task changed while the step was running")
        if external and result and result["status"] not in ("succeeded", "failed"):
            step.update(status=task_recovery.UNCERTAIN, result=result, error="结果未知，请先对账。")
            latest["status"] = task_recovery.UNCERTAIN
            latest["updated_at"] = _now(self._ctx)
            self._record(latest, actor, "step.uncertain", step["id"], {})
            return {"task_id": task_id, "step_id": step["id"], "status": latest["status"],
                    "checkpoint_version": self._save(latest, latest_version)}
        if failure is None:
            return self._complete(latest, step, actor, result, latest_version)
        if external and result:
            step["result"] = result
        step["error"] = ("本次协作检查失败，请交还发起人核对权限和资源。"
                         if record.get("template_id") and actor != record["owner"] else str(failure))
        if step["attempts"] < step["max_attempts"]:
            step["status"] = "pending"
            latest["status"] = "active"
            self._record(latest, actor, "step.retry", step["id"],
                         {"attempt": step["attempts"], "error": step["error"]})
            self._refresh(latest)
            ending_version = self._save(latest, latest_version)
            return {"task_id": task_id, "step_id": step["id"], "status": latest["status"],
                    "checkpoint_version": ending_version, "error": step["error"]}
        step["status"] = "failed"
        step["finished_at"] = _now(self._ctx)
        latest["status"] = "failed"
        self._record(latest, actor, "step.failed", step["id"],
                     {"attempt": step["attempts"], "error": step["error"]})
        # Compensate completed steps in reverse topological order.  The
        # original results and failure evidence remain in the ledger.
        succeeded = [s for s in reversed(latest["steps"])
                     if s["status"] == "succeeded" and s.get("compensation")]
        compensation_failed = False
        for done in succeeded:
            comp = done.get("compensation") or {}
            done["compensation_status"] = "running"
            try:
                self._execute_compensation(workspace_id, actor, latest, done, comp)
                done["compensation_status"] = "succeeded"
                self._record(latest, actor, "compensation.completed", done["id"], {})
            except Exception as comp_exc:
                done["compensation_status"] = "failed"
                done["compensation_error"] = str(comp_exc)
                compensation_failed = True
                self._record(latest, actor, "compensation.failed", done["id"],
                             {"error": str(comp_exc)})
                break
        latest["status"] = "manual_required" if compensation_failed else "failed"
        latest["updated_at"] = _now(self._ctx)
        ending_version = self._save(latest, latest_version)
        self._audit(actor, workspace_id, "task.resumed", task_id,
                    {"step_id": step["id"], "status": latest["status"]})
        return {"task_id": task_id, "step_id": step["id"], "status": latest["status"],
                "checkpoint_version": ending_version, "error": step["error"]}

    _MISSING = object()

    def _execute_compensation(self, workspace_id: str, actor: str,
                              record: dict, original: dict, comp: dict) -> Any:
        kind = str(comp.get("kind") or ("noop" if not (comp.get("capability_id") or
                                                       comp.get("function")) else "invoke"))
        if kind == "noop":
            return {"ok": True, "kind": "compensation"}
        if kind == "fail":
            raise RuntimeError(str(comp.get("error") or "simulated compensation failure"))
        if kind == "invoke":
            synthetic = dict(original)
            synthetic.update({"kind": "invoke", "capability_id": comp.get("capability_id"),
                              "payload": comp.get("payload") or {},
                              "input_refs": comp.get("input_refs") or {},
                              "attempts": 1, "id": f"comp:{original['id']}"})
            result = self._invoke_step(workspace_id, actor, record, synthetic)
            if not result.get("ok"):
                raise RuntimeError("compensation capability failed")
            return result
        raise ValidationError(f"unsupported compensation kind {kind!r}")


    def invalidate_plan(self, workspace_id: str, actor: str, plan_ref: str,
                        reason: str, superseded_by: str | None = None) -> list[str]:
        """Mark tasks instantiated from a superseded plan stale and void approvals."""
        self._ctx.require(actor, workspace_id, "editor")
        with self._ctx.transaction():
            return self._invalidate_plan(workspace_id, actor, plan_ref, reason, superseded_by)

    def _invalidate_plan(self, workspace_id, actor, plan_ref, reason, superseded_by):
        changed: list[str] = []
        for row in list(self._ctx.repo.list(TASK_RUN_KIND, workspace_id)):
            if row.get("plan_ref") != plan_ref:
                continue
            loaded = self._ctx.repo.get_versioned(TASK_RUN_KIND, workspace_id,
                                                   str(row.get("id")))
            if loaded is None:
                continue
            record, version = loaded
            if actor != record["owner"]:
                raise AccessDeniedError("only the plan owner can invalidate a task")
            if record["status"] in ("running", "reconciliation_required"):
                raise ConcurrencyConflictError("resolve the in-flight step before replanning")
            record["plan_stale"] = True
            record["plan_stale_reason"] = reason
            record["plan_superseded_by"] = superseded_by
            self._close_permissions(record, actor, "plan.invalidated")
            for step in record.get("steps") or []:
                step["approval_valid"] = False
                if step.get("requires_approval"):
                    step["approved"] = False
            record["updated_at"] = _now(self._ctx)
            self._record(record, actor, "plan.invalidated", None,
                         {"reason": reason, "superseded_by": superseded_by})
            self._save(record, version)
            self._audit(actor, workspace_id, "task.plan_invalidated", plan_ref,
                        {"task_id": record.get("id"), "reason": reason})
            changed.append(str(record.get("id")))
        return changed

    def cancel(self, workspace_id: str, actor: str, task_id: str,
               checkpoint_version: int | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        with self._ctx.transaction():
            return self._cancel(workspace_id, actor, task_id, checkpoint_version)

    def _cancel(self, workspace_id, actor, task_id, checkpoint_version):
        record, version = self._load(workspace_id, task_id)
        if record.get("template_id") and actor != record["owner"]:
            raise AccessDeniedError("only the template owner may cancel")
        if record.get("template_id") and record["status"] in ("running", "succeeded", "failed", task_recovery.UNCERTAIN):
            raise ValidationError("cannot cancel an in-flight or completed operation")
        if checkpoint_version is not None and (type(checkpoint_version) is not int or checkpoint_version != version):
            raise ConcurrencyConflictError("checkpoint version conflict")
        if record.get("status") == "cancelled":
            return self._view(record, version)
        self._close_permissions(record, actor, "task.cancelled")
        record["status"] = "cancelled"
        for step in record["steps"]:
            step.update(approved=False, approval_valid=False)
            if step.get("status") in ("pending", "ready", "manual_required", "waiting_approval"):
                step["status"] = "cancelled"
        record["updated_at"] = _now(self._ctx)
        self._record(record, actor, "task.cancelled", None, {})
        new_version = self._save(record, version)
        self._audit(actor, workspace_id, "task.cancelled", task_id, {})
        return self._view(record, new_version)

    def _close_permissions(self, record, actor, reason):
        """Close outstanding approvals and grants in the checkpoint transaction."""
        from .business_actions import APPROVAL_KIND, PREVIEW_KIND
        from .task_handoff import GRANT_KIND
        record["approvals_valid"] = False
        if not record.get("template_id"):
            return
        wid, tid = record["workspace_id"], record["id"]
        # Legacy approvals only record their preview. Always check the binding
        # on the trusted preview, never a ref supplied by a workflow input.
        refs = {r.get("approval_ref") for r in record.get("results", {}).values()
                if isinstance(r, dict) and isinstance(r.get("approval_ref"), str)}
        for ref in refs:
            row, version = self._ctx.load_versioned(APPROVAL_KIND, wid, ref)
            preview = self._ctx.must_get(PREVIEW_KIND, wid, row["preview_ref"])
            if preview.get("workflow_id") == tid and row["status"] in ("pending", "approved"):
                row.update(status="revoked", revoked_at=self._ctx.clock(), revoked_by=actor, reason=reason)
                self._ctx.save_versioned(APPROVAL_KIND, row, version)
                self._ctx.audit_event(actor, wid, "action.approval_revoked", ref, {"task_id": tid, "reason": reason})
        for grant in self._ctx.repo.list(GRANT_KIND, wid):
            if grant["task_id"] == tid and grant["status"] == "active" and grant["delegator"] == record["owner"]:
                self._platform.tasks.revoke(wid, actor, grant["grant_ref"])

    def _record(self, record: dict, actor: str, event: str,
                step_id: str | None, payload: dict) -> None:
        record.setdefault("history", []).append({
            "at": _now(self._ctx), "actor": actor, "event": event,
            "step_id": step_id, **payload})

    def _audit(self, actor: str, workspace_id: str, action: str,
               task_id: str, payload: dict) -> None:
        try:
            self._ctx.audit_event(actor, workspace_id, action, task_id, payload)
        except Exception:
            pass


__all__ = ["TaskWorkflowService", "workflow_contract", "TASK_RUN_KIND",
           "WORKFLOW_SCHEMA", "STEP_KINDS", "STEP_STATUSES"]
