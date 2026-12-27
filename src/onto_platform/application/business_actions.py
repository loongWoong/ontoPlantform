"""Guarded business action preview, approval, idempotent execution and reconciliation (M07.3)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math

from ..domain.capability.model import Capability, validate_invocation_inputs
from ..errors import AccessDeniedError, ConcurrencyConflictError, NotFoundError, ValidationError
from .capability_validation import capability_resource_version
from .execution_ledger import args_fingerprint, record_id_for
from .verifier import find_capability
from .common import ApplicationContext, published_ontology_row

ACTION_SCHEMA = "onto.business-action/1"
ACTION_KIND = "business_action"
PREVIEW_KIND = "action_preview"
APPROVAL_KIND = "action_approval"
INTENT_KIND = "action_intent"
EXECUTION_KIND = "action_execution"
TERMINAL = {"succeeded", "failed"}


def business_action_contract() -> dict:
    return {
        "schema": ACTION_SCHEMA,
        "register": "action.register(name,target_type,handler_key?,requires_approval,queryable,idempotent,compensation)",
        "preview": "action.preview(action_ref,target_ref,params) -> preview_ref, object/params/impact/compensable",
        "execute": "action.execute(action_ref, target_ref, preview_ref, approval_ref?) -> receipt_ref, verification",
        "intent": "intent persisted before downstream call; idempotency key stable per preview/action/target/params",
        "approval": "request_approval -> approval_ref bound to preview digest; another editor approves",
        "verification": "after write read actual gateway object state and report changed fields/readback",
        "unknown": "downstream timeout/response loss -> unknown; duplicate reconciles first; applied => no second call; unverifiable => manual_required no auto retry",
        "suggest": "rule evaluation evidence -> disposition suggestions from registered actions matching rule/object type",
        "permission": "editor preview/execute/approve-request; another editor approve; executor reads own receipts while fields remain visible",
        "errors": ["validation", "not_found", "access_denied", "conflict"],
    }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def receipt_id(workspace_id: str, key: str) -> str:
    return "action_receipt_" + _digest({"workspace_id": workspace_id, "idempotency_key": key})[:24]


def _parse_time(value: str) -> datetime:
    inside = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if inside.tzinfo is None:
        inside = inside.replace(tzinfo=timezone.utc)
    return inside.astimezone(timezone.utc)


def _type_ok(value, kind: str) -> bool:
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return type(value) is int
    if kind == "number":
        return type(value) is int or type(value) is float and math.isfinite(value)
    if kind == "boolean":
        return type(value) is bool
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    return True


class BusinessActionService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform
        self._handlers: dict[str, object] = {}

    def describe(self) -> dict:
        return business_action_contract()

    # ---- action definitions and handlers ---------------------------------
    def register_handler(self, key: str, handler) -> None:
        if not key or not callable(getattr(handler, "apply", None)) and not callable(handler):
            raise ValidationError("handler needs an apply callable")
        self._handlers[str(key)] = handler

    def _capability(self, action):
        wid = action["workspace_id"]
        row = (self._ctx.repo.get("capability", wid, action["capability_id"])
               if action.get("capability_id") else find_capability(self._ctx, wid, action.get("function")))
        if (not row or row["lifecycle"] != "published" or row["target_type"] != action["target_type"]
                or (action.get("function") and action["function"] != Capability.from_dict(row).function_name)):
            raise ValidationError("业务动作需要与目标匹配的已发布能力。")
        if action.get("capability_version") and action["capability_version"] != capability_resource_version(row):
            raise ConcurrencyConflictError("能力定义已变更，请重新绑定业务动作。")
        return row

    def register(self, workspace_id: str, actor: str, name: str, target_type: str, *,
                 handler_key: str = "", capability_id: str | None = None,
                 function: str | None = None, requires_approval: bool = True,
                 queryable: bool = False, idempotent: bool = True,
                 compensation: dict | None = None, affected_fields: list[str] | None = None,
                 rule_ids: list[str] | None = None,
                 params_schema: dict | None = None, description: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("action name is required")
        ontology = published_ontology_row(self._ctx, workspace_id)
        if ontology is None:
            raise ValidationError("workspace has no published ontology")
        if target_type not in (ontology.get("objects") or {}):
            raise ValidationError(f"target type {target_type!r} is not defined")
        properties = ((ontology.get("objects") or {}).get(target_type) or {}).get("properties") or {}
        if any(type(flag) is not bool for flag in (requires_approval, queryable, idempotent)):
            raise ValidationError("action flags must be booleans")
        if handler_key and (function or capability_id):
            raise ValidationError("请选择一种执行方式。")
        if params_schema is not None and not isinstance(params_schema, dict):
            raise ValidationError("params_schema must be an object")
        if affected_fields is not None and not isinstance(affected_fields, list):
            raise ValidationError("affected_fields must be a list")
        fields = list(affected_fields or [])
        for field in fields:
            if field not in properties:
                raise ValidationError(f"affected field {field!r} is not a property of {target_type}")
        action_ref = "action_" + self._ctx.id_factory()
        row = {"id": action_ref, "action_ref": action_ref, "workspace_id": workspace_id,
               "name": name.strip(), "description": str(description or ""),
               "target_type": target_type, "handler_key": str(handler_key or ""),
               "capability_id": capability_id, "function": function,
               "requires_approval": bool(requires_approval),
               "queryable": bool(queryable), "idempotent": bool(idempotent),
               "compensation": deepcopy(compensation) if compensation is not None
               else {"supported": False, "description": "无已知补偿范围"},
               "affected_fields": fields, "rule_ids": list(rule_ids or []),
               "params_schema": deepcopy(params_schema or {}),
               "created_at": self._ctx.clock(), "created_by": actor}
        if capability_id or function:
            cap = self._capability(row)
            schema = {f["name"]: {k: v for k, v in f.items() if k != "name"} for f in cap["inputs"]}
            row.update(capability_id=cap["id"], function=Capability.from_dict(cap).function_name,
                       capability_version=capability_resource_version(cap), queryable=True, params_schema=schema)
            if cap.get("risk") == "high":
                row["requires_approval"] = True
        row["action_digest"] = _digest({key: value for key, value in row.items()
                                        if key not in ("created_at", "created_by")})
        self._ctx.repo.put(ACTION_KIND, workspace_id, action_ref, row)
        return deepcopy(row)

    def get(self, workspace_id: str, actor: str, action_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(ACTION_KIND, workspace_id, action_ref)
        if row is None:
            raise NotFoundError(f"action not found: {action_ref!r}")
        return row

    def list(self, workspace_id: str, actor: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        return self._ctx.repo.list(ACTION_KIND, workspace_id)

    # ---- suggestion from rule hits ---------------------------------------
    def recommend(self, workspace_id: str, actor: str, evidence_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        evidence = self._platform.rule.get_evidence(workspace_id, actor, evidence_ref)
        if evidence is None:
            raise NotFoundError(f"rule evaluation evidence not found: {evidence_ref!r}")
        actions = self._ctx.repo.list(ACTION_KIND, workspace_id)
        suggestions = []
        for hit in evidence.get("hits") or []:
            for action in actions:
                if action.get("target_type") != hit.get("object_type"):
                    continue
                rule_ids = action.get("rule_ids") or []
                if rule_ids and hit.get("rule_id") not in rule_ids:
                    continue
                suggestions.append({
                    "action_ref": action.get("action_ref"), "name": action.get("name"),
                    "target_ref": hit.get("object_ref"),
                    "rule_id": hit.get("rule_id"), "rule_version": hit.get("rule_version"),
                    "reason": hit.get("explanation") or hit.get("message") or "",
                    "requires_approval": action.get("requires_approval"),
                    "compensation": deepcopy(action.get("compensation")),
                })
        return {"evidence_ref": evidence_ref, "suggestions": suggestions}

    # ---- preview ---------------------------------------------------------
    def _validate_params(self, action: dict, params: dict) -> dict:
        schema = action.get("params_schema") or {}
        if not isinstance(params, dict):
            raise ValidationError("params must be an object")
        if action.get("capability_id") or action.get("function"):
            cap = Capability.from_dict(self._capability(action))
            issues = validate_invocation_inputs(cap, params)
            if issues:
                raise ValidationError("、".join(issues))
        if not schema:
            return dict(params)
        for name, spec in schema.items():
            spec = spec if isinstance(spec, dict) else {"type": "any"}
            if name not in params:
                if spec.get("required"):
                    raise ValidationError(f"missing required action parameter {name!r}")
                continue
            if spec.get("type") and not _type_ok(params[name], str(spec["type"])):
                raise ValidationError(f"action parameter {name!r} has wrong type")
        unknown = set(params) - set(schema)
        if unknown:
            raise ValidationError(f"unknown action parameters: {sorted(unknown)}")
        return dict(params)

    def _target_visible(self, workspace_id: str, actor: str, target_ref: str) -> dict:
        obj = self._ctx.gateway_for(workspace_id).get_object(target_ref)
        if not isinstance(obj, dict):
            raise NotFoundError(f"target not found: {target_ref!r}")
        visible = self._ctx.security.filter_objects(
            workspace_id, actor, [obj], resource_type=str(obj.get("type") or "")) \
            if self._ctx.security is not None else [obj]
        if not visible:
            raise NotFoundError(f"target not visible: {target_ref!r}")
        return visible[0]

    def _require_visible_fields(self, workspace_id, actor, target_ref, fields):
        visible = self._target_visible(workspace_id, actor, target_ref)
        current = self._ctx.gateway_for(workspace_id).get_object(target_ref)
        raw = (current or {}).get("properties") or {}
        props = visible.get("properties") or {}
        if not current or any(k in raw and (k not in props or props[k] != raw[k]) for k in fields):
            raise AccessDeniedError("影响字段受当前权限限制。")
        # An absent or null field can still be masked by policy.
        security = self._ctx.security
        if security:
            from ..domain.security.model import Resource
            tenant = security.tenant_context(workspace_id)
            decision = security.decision_for(
                security.principal(actor, workspace_id), tenant, "object.read",
                Resource(type=visible["type"], id="", tenant_id=tenant.tenant_id, workspace_id=workspace_id),
                check_scope=False)
            masked = {m["field"] for obligation in decision.obligations if obligation.kind == "field_mask"
                      for m in obligation.value.get("fields", [])}
            if not decision.allow or set(fields) & masked:
                raise AccessDeniedError("影响字段受当前权限限制。")
        return visible

    def preview(self, workspace_id: str, actor: str, action_ref: str,
                target_ref: str, params: dict | None = None,
                *, idempotency_key: str | None = None) -> dict:
        return self._preview(workspace_id, actor, action_ref, target_ref, params,
                             idempotency_key=idempotency_key)

    def _preview(self, workspace_id, actor, action_ref, target_ref, params=None,
                 *, idempotency_key=None, workflow_id=None):
        self._ctx.require(actor, workspace_id, "editor")
        action = self.get(workspace_id, actor, action_ref)
        params = self._validate_params(action, params or {})
        target = self._target_visible(workspace_id, actor, target_ref)
        if target.get("type") != action.get("target_type"):
            raise ValidationError("target type does not match action target_type")
        before = deepcopy(target.get("properties") or {})
        affected = list(action.get("affected_fields") or [])
        if not affected:
            affected = sorted(before.keys())
        self._require_visible_fields(workspace_id, actor, target_ref, affected)
        impact = {"affected_fields": affected,
                  "before": {name: before.get(name) for name in affected},
                  "estimated_after": None,
                  "description": "执行后从网关读取实际状态并核对变更字段"}
        target_digest = _digest({"type": target.get("type"), "id": target.get("id"),
                                 "version": target.get("version"), "properties": before})
        action_digest = action.get("action_digest") or _digest(action)
        key = (str(idempotency_key).strip() if idempotency_key else
               "action:" + _digest({"workspace_id": workspace_id, "action_ref": action_ref,
                                    "target_ref": target_ref, "params": params})[:30])
        preview_ref = "action_preview_" + _digest({
            "workspace_id": workspace_id, "actor": actor, "action_ref": action_ref, "workflow_id": workflow_id,
            "target_ref": target_ref, "params": params, "idempotency_key": key,
            "action_digest": action_digest, "target_digest": target_digest})[:24]
        preview = {"id": preview_ref, "preview_ref": preview_ref,
                   "schema": ACTION_SCHEMA, "workspace_id": workspace_id,
                   "action_ref": action_ref, "action_name": action.get("name"),
                   "action_digest": action_digest, "target_ref": target_ref,
                   "target_type": target.get("type"), "params": deepcopy(params),
                   "target_before": before, "workflow_id": workflow_id,
                   "target_version": target.get("version"),
                   "target_state_digest": target_digest,
                   "impact": impact,
                   "compensation": deepcopy(action.get("compensation")),
                   "compensable": bool((action.get("compensation") or {}).get("supported")),
                   "requires_approval": bool(action.get("requires_approval")),
                   "queryable": bool(action.get("queryable")),
                   "idempotent": bool(action.get("idempotent")),
                   "idempotency_key": key,
                   "preview_digest": _digest({"action_ref": action_ref,
                                              "target_ref": target_ref,
                                              "params": params, "key": key,
                                              "action_digest": action_digest,
                                              "target_digest": target_digest}),
                   "created_at": self._ctx.clock(), "created_by": actor}
        self._ctx.repo.put(PREVIEW_KIND, workspace_id, preview_ref, preview)
        return {"preview_ref": preview_ref, "preview": deepcopy(preview),
                "action_ref": action_ref, "target_ref": target_ref,
                "params": deepcopy(params), "impact": deepcopy(impact),
                "compensation": deepcopy(preview["compensation"]),
                "compensable": preview["compensable"],
                "requires_approval": preview["requires_approval"],
                "idempotency_key": key, "preview_digest": preview["preview_digest"]}

    def get_preview(self, workspace_id: str, actor: str, preview_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(PREVIEW_KIND, workspace_id, preview_ref)
        if row is None:
            raise NotFoundError(f"action preview not found: {preview_ref!r}")
        if row["created_by"] != actor:
            raise AccessDeniedError("审批人请通过审批待办查看动作摘要。")
        self._ctx.require(actor, workspace_id, "editor")
        self._require_visible_fields(workspace_id, actor, row["target_ref"],
                                     set(row["impact"]["affected_fields"]) | set(row["target_before"]))
        return row

    # ---- approval --------------------------------------------------------
    def request_approval(self, workspace_id: str, actor: str, preview_ref: str,
                         ttl_seconds: int = 3600) -> dict:
        return self._request_approval(workspace_id, actor, preview_ref, ttl_seconds)

    def _request_approval(self, workspace_id: str, actor: str, preview_ref: str,
                          ttl_seconds: int = 3600, *, workflow_id: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        preview = self.get_preview(workspace_id, actor, preview_ref)
        if preview.get("workflow_id") != workflow_id:
            raise AccessDeniedError("标准任务的审批只能由当前步骤申请。")
        if type(ttl_seconds) is not int or ttl_seconds <= 0:
            raise ValidationError("ttl_seconds must be a positive integer")
        approval_ref = "action_approval_" + self._ctx.id_factory()
        now = self._ctx.clock()
        row = {"id": approval_ref, "approval_ref": approval_ref,
               "workspace_id": workspace_id, "preview_ref": preview_ref,
               "preview_digest": preview.get("preview_digest"),
               "action_ref": preview.get("action_ref"), "target_ref": preview.get("target_ref"),
               "requester": actor, "status": "pending", "comment": "", "workflow_id": workflow_id,
               "created_at": now,
               "expires_at": (_parse_time(now) + timedelta(seconds=ttl_seconds)).isoformat(
                   timespec="seconds")}
        self._ctx.repo.put(APPROVAL_KIND, workspace_id, approval_ref, row)
        return row

    def approve(self, workspace_id: str, actor: str, approval_ref: str,
                approved: bool = True, comment: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if type(approved) is not bool:
            raise ValidationError("approved must be explicit boolean")
        row, version = self._ctx.load_versioned(APPROVAL_KIND, workspace_id, approval_ref)
        if row.get("status") != "pending":
            raise ValidationError("action approval is not pending")
        if actor == row.get("requester"):
            raise ValidationError("action approval requires a different editor")
        if _parse_time(self._ctx.clock()) >= _parse_time(row["expires_at"]):
            raise ValidationError("action approval has expired")
        preview = self._ctx.must_get(PREVIEW_KIND, workspace_id, row["preview_ref"])
        if approved:
            target = self._require_visible_fields(workspace_id, actor, row["target_ref"],
                                                  preview["impact"]["affected_fields"])
            if any((target.get("properties") or {}).get(k) != preview["target_before"].get(k)
                   for k in preview["impact"]["affected_fields"]):
                raise ConcurrencyConflictError("审批期间目标已变化，请重新预览。")
        row = deepcopy(row)
        row.update({"status": "approved" if approved else "rejected",
                    "approver": actor, "approved_at": self._ctx.clock(),
                    "comment": str(comment or "")})
        with self._ctx.transaction():
            self._ctx.save_versioned(APPROVAL_KIND, row, version)
            self._ctx.audit_event(actor, workspace_id, "action.approval_decided", approval_ref,
                                  {"status": row["status"]})
        return row

    def _check_approval(self, workspace_id: str, actor: str, preview: dict,
                        approval_ref: str | None) -> dict | None:
        if not preview.get("requires_approval") and not approval_ref:
            return None
        if not approval_ref:
            raise ValidationError("action requires an approval_ref")
        approval = self._ctx.repo.get(APPROVAL_KIND, workspace_id, str(approval_ref))
        if approval is None:
            raise NotFoundError(f"action approval not found: {approval_ref!r}")
        if approval["requester"] != actor or approval.get("approver") == actor:
            raise ValidationError("approval must belong to executor and an independent approver")
        if approval.get("status") != "approved":
            raise ValidationError("action approval is not approved")
        if approval.get("preview_ref") != preview.get("preview_ref") or \
                approval.get("preview_digest") != preview.get("preview_digest") or \
                approval.get("action_ref") != preview.get("action_ref") or \
                approval.get("target_ref") != preview.get("target_ref"):
            raise ValidationError("action approval is bound to a different preview/action/target")
        if _parse_time(self._ctx.clock()) >= _parse_time(approval["expires_at"]):
            raise ValidationError("action approval has expired")
        try:
            self._ctx.require(approval["approver"], workspace_id, "editor")
            self._require_visible_fields(workspace_id, approval["approver"], preview["target_ref"],
                                         preview["impact"]["affected_fields"])
        finally:
            self._ctx.require(actor, workspace_id, "editor")
        return approval

    # ---- execution helpers ----------------------------------------------
    def _handler(self, action: dict):
        key = str(action.get("handler_key") or "")
        if key and key in self._handlers:
            return self._handlers[key]
        if key:
            # Workspace-persisted handler keys are process-local; missing
            # adapter is a deterministic configuration error, never retried.
            raise ValidationError(f"action handler not registered: {key!r}")
        if action.get("capability_id") or action.get("function"):
            return _CapabilityHandler(self._platform, action)
        raise ValidationError("action has no handler/capability configured")

    def _call_apply(self, handler, intent: dict) -> dict:
        apply = getattr(handler, "apply", None)
        if callable(apply):
            result = apply(deepcopy(intent))
        elif callable(handler):
            result = handler(deepcopy(intent))
        else:  # pragma: no cover - validated at registration
            raise ValidationError("handler is not callable")
        if not isinstance(result, dict):
            result = {"status": "succeeded", "output": result}
        return result

    def _call_query(self, handler, intent: dict):
        query = getattr(handler, "query", None)
        if not callable(query):
            return None
        try:
            result = query(deepcopy(intent))
        except Exception:
            return None
        return result if isinstance(result, dict) else None

    def _read_after(self, workspace_id: str, actor: str, target_ref: str) -> dict | None:
        try:
            return deepcopy(self._target_visible(workspace_id, actor, target_ref))
        except (AccessDeniedError, NotFoundError):
            return None

    def _verification(self, preview: dict, after: dict | None,
                      handler_verification=None) -> dict:
        before = dict(preview.get("target_before") or {})
        after_props = dict((after or {}).get("properties") or {})
        fields = sorted(set(before) | set(after_props)) if after is not None else []
        affected = set((preview.get("impact") or {}).get("affected_fields") or fields)
        changed = [{"field": field, "before": before.get(field),
                    "after": after_props.get(field)} for field in fields
                   if before.get(field) != after_props.get(field)]
        return {"status": "verified" if after is not None else "unverified",
                "readback_ok": after is not None, "source": "gateway_readback",
                "before": before, "after": after_props,
                "changed_fields": changed, "change_count": len(changed),
                "unexpected_fields": [c["field"] for c in changed if c["field"] not in affected],
                "affected_change_count": sum(c["field"] in affected for c in changed),
                "handler_verification": deepcopy(handler_verification),
                "observed_at": self._ctx.clock()}

    def _persist(self, execution: dict) -> dict:
        execution["updated_at"] = self._ctx.clock()
        with self._ctx.transaction():
            previous, version = self._ctx.load_versioned(
                EXECUTION_KIND, execution["workspace_id"], execution["receipt_ref"])
            if previous["status"] in TERMINAL:
                return previous
            self._ctx.save_versioned(EXECUTION_KIND, execution, version)
        return execution

    def _reconcile(self, workspace_id: str, actor: str, execution: dict,
                   handler=None, *, from_duplicate: bool = False) -> dict:
        action = self._ctx.repo.get(ACTION_KIND, workspace_id,
                                    execution.get("action_ref") or "")
        if action is None:
            raise NotFoundError("action definition no longer exists")
        preview = self._ctx.repo.get(PREVIEW_KIND, workspace_id,
                                     execution.get("preview_ref") or "") or {}
        query = None
        if action.get("queryable"):
            handler = handler or self._handler(action)
            query = self._call_query(handler, execution.get("intent") or {})
        if not query or type(query.get("applied")) is not bool:
            execution = deepcopy(execution)
            execution["status"] = "manual_required"
            execution["needs_reconciliation"] = True
            execution["verification"] = self._verification(preview,
                self._read_after(workspace_id, actor, execution.get("target_ref") or ""),
                (execution.get("verification") or {}).get("handler_verification"))
            return self._persist(execution)
        execution = deepcopy(execution)
        if query.get("applied") is True:
            execution["status"] = "succeeded"
            execution["needs_reconciliation"] = False
            execution["reconciled"] = True
            execution["downstream_ref"] = query.get("downstream_ref") or execution.get("downstream_ref")
            execution["verification"] = self._verification(preview,
                self._read_after(workspace_id, actor, execution.get("target_ref") or ""),
                query.get("verification") or (execution.get("verification") or {}).get("handler_verification"))
            execution["verification"]["downstream_verified"] = (query.get("verification") or {}).get("ok", True) is True
            execution.pop("error", None)
        else:
            execution["status"] = "failed"
            execution["needs_reconciliation"] = False
            execution["reconciled"] = True
            execution["error"] = "reconciliation confirmed downstream was not applied"
            execution["retry_allowed"] = bool(action.get("idempotent"))
            execution["verification"] = self._verification(preview,
                self._read_after(workspace_id, actor, execution.get("target_ref") or ""))
        return self._persist(execution)

    def execute(self, workspace_id: str, actor: str, action_ref: str,
                target_ref: str, preview_ref: str, approval_ref: str | None = None,
                *, idempotency_key: str | None = None, handler=None) -> dict:
        return self._execute(workspace_id, actor, action_ref, target_ref, preview_ref, approval_ref,
                             idempotency_key=idempotency_key, handler=handler)

    def _execute(self, workspace_id, actor, action_ref, target_ref, preview_ref, approval_ref=None,
                 *, idempotency_key=None, handler=None, workflow=None):
        self._ctx.require(actor, workspace_id, "editor")
        action = self.get(workspace_id, actor, action_ref)
        preview = self._ctx.repo.get(PREVIEW_KIND, workspace_id, preview_ref)
        if preview is None:
            raise NotFoundError(f"action preview not found: {preview_ref!r}")
        if preview.get("workflow_id") != (workflow or {}).get("task_id"):
            raise AccessDeniedError("标准任务的动作必须通过任务确认和执行。")
        if preview.get("action_ref") != action_ref or preview.get("target_ref") != target_ref:
            raise ValidationError("preview is bound to a different action or target")
        if (preview.get("action_digest") != action.get("action_digest")
                or action.get("action_digest") != _digest({k: v for k, v in action.items()
                      if k not in ("created_at", "created_by", "action_digest", "tenant_id")})):
            raise ConcurrencyConflictError("action definition changed after preview; re-preview")
        key = str(idempotency_key or preview.get("idempotency_key") or "").strip()
        if not key:
            raise ValidationError("idempotency_key is required")
        if key != preview["idempotency_key"] or preview["created_by"] != actor:
            raise ValidationError("execution identity or key differs from preview")
        receipt_ref = receipt_id(workspace_id, key)
        existing = self._ctx.repo.get(EXECUTION_KIND, workspace_id, receipt_ref)
        if existing is not None:
            if existing["preview_ref"] != preview_ref or existing["actor"] != actor:
                raise ConcurrencyConflictError("idempotency key already used for another preview")
            self.get_receipt(workspace_id, actor, receipt_ref)
            if existing.get("status") in TERMINAL:
                return {"receipt_ref": receipt_ref, "status": existing.get("status"),
                        "verification": existing.get("verification"),
                        "replayed": True, "idempotent_replay": True,
                        "receipt": existing}
            if existing.get("status") in ("unknown", "manual_required"):
                reconciled = self._reconcile(workspace_id, actor, existing,
                                             handler=handler, from_duplicate=True)
                return {"receipt_ref": receipt_ref, "status": reconciled.get("status"),
                        "verification": reconciled.get("verification"),
                        "replayed": True, "idempotent_replay": True,
                        "reconciled": True, "receipt": reconciled}
            return {"receipt_ref": receipt_ref, "status": existing.get("status"),
                    "verification": existing.get("verification"),
                    "replayed": True, "idempotent_replay": True, "receipt": existing}
        self._validate_params(action, preview["params"])
        adapter = handler or self._handler(action)
        current_target = self._require_visible_fields(
            workspace_id, actor, target_ref, preview["impact"]["affected_fields"])
        current_digest = _digest({"type": current_target.get("type"),
                                  "id": current_target.get("id"),
                                  "version": current_target.get("version"),
                                  "properties": current_target.get("properties") or {}})
        if current_digest != preview.get("target_state_digest"):
            raise ConcurrencyConflictError(
                "target changed after preview; refresh preview before executing")
        intent_ref = "action_intent_" + self._ctx.id_factory()
        intent = {"id": intent_ref, "intent_ref": intent_ref,
                  "workspace_id": workspace_id, "action_ref": action_ref,
                  "target_ref": target_ref, "preview_ref": preview_ref,
                  "approval_ref": approval_ref, "params": deepcopy(preview.get("params") or {}),
                  "idempotency_key": key, "actor": actor,
                  "status": "pending", "created_at": self._ctx.clock()}
        execution = {"id": receipt_ref, "receipt_ref": receipt_ref,
                     "schema": ACTION_SCHEMA, "workspace_id": workspace_id,
                     "action_ref": action_ref, "target_ref": target_ref,
                     "preview_ref": preview_ref, "approval_ref": approval_ref,
                     "intent_ref": intent_ref, "intent": deepcopy(intent),
                     "idempotency_key": key, "actor": actor, "attempts": 1, "workflow": workflow,
                     "status": "running", "created_at": self._ctx.clock(),
                     "updated_at": self._ctx.clock(),
                     "compensation": deepcopy(action.get("compensation")),
                     "action_digest": action.get("action_digest")}
        with self._ctx.transaction():
            if workflow:
                from .task_recovery import require_claim
                require_claim(self._ctx, workspace_id, actor, workflow)
            approval = self._check_approval(workspace_id, actor, preview, approval_ref)
            if approval is not None:
                approval, approval_version = self._ctx.load_versioned(APPROVAL_KIND, workspace_id, approval_ref)
                approval.update(status="consumed", consumed_at=self._ctx.clock(), receipt_ref=receipt_ref)
                self._ctx.save_versioned(APPROVAL_KIND, approval, approval_version)
            self._ctx.save_versioned(EXECUTION_KIND, execution, 0)
            self._ctx.repo.put(INTENT_KIND, workspace_id, intent_ref, intent)
        try:
            result = self._call_apply(adapter, intent)
        except Exception as exc:
            result = {"status": "unknown", "error": str(exc)}
        result_status = str(result.get("status") or "").lower()
        if not result_status:
            result_status = "succeeded" if result.get("ok") else "failed"
        execution = deepcopy(execution)
        execution["downstream"] = deepcopy(result.get("output", result.get("downstream")))
        execution["downstream_ref"] = result.get("downstream_ref") or result.get("execution_id")
        if result_status == "succeeded":
            execution["status"] = "succeeded"
            execution["needs_reconciliation"] = False
        elif result_status == "unknown":
            execution["status"] = "unknown"
            execution["needs_reconciliation"] = True
            if not action.get("queryable"):
                execution["status"] = "manual_required"
            execution["error"] = result.get("error") or "downstream response unknown"
        else:
            execution["status"] = "failed"
            execution["needs_reconciliation"] = False
            execution["error"] = result.get("error") or "downstream reported failure"
            execution["retry_allowed"] = bool(action.get("idempotent")
                                               and result.get("retryable", False))
        execution["verification"] = self._verification(
            preview, self._read_after(workspace_id, actor, target_ref),
            result.get("verification"))
        if execution["status"] == "succeeded":
            execution["verification"]["downstream_verified"] = (result.get("verification") or {}).get("ok", True) is True
        execution["updated_at"] = self._ctx.clock()
        execution = self._persist(execution)
        if execution["status"] == "unknown" and action.get("queryable"):
            # Response lost: reconcile immediately before any retry decision.
            execution = self._reconcile(workspace_id, actor, execution, handler=handler)
            execution["replayed"] = False
        self._ctx.audit_event(actor, workspace_id, "action.executed",
                              receipt_ref, {"action_ref": action_ref,
                                            "target_ref": target_ref,
                                            "status": execution.get("status")})
        return {"receipt_ref": receipt_ref, "status": execution.get("status"),
                "verification": execution.get("verification"),
                "replayed": False, "idempotent_replay": False,
                "receipt": execution}

    def reconcile(self, workspace_id: str, actor: str, receipt_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        execution = self.get_receipt(workspace_id, actor, receipt_ref)
        if execution.get("status") in TERMINAL:
            return {"receipt_ref": receipt_ref, "status": execution.get("status"),
                    "verification": execution.get("verification"), "receipt": execution}
        execution = self._reconcile(workspace_id, actor, execution)
        return {"receipt_ref": receipt_ref, "status": execution.get("status"),
                "verification": execution.get("verification"), "receipt": execution}

    def get_receipt(self, workspace_id: str, actor: str, receipt_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(EXECUTION_KIND, workspace_id, receipt_ref)
        if row is None:
            raise NotFoundError(f"action receipt not found: {receipt_ref!r}")
        if actor != row["actor"]:
            raise AccessDeniedError("只有执行人可查看动作回执。")
        self._ctx.require(actor, workspace_id, "editor")
        verified = row.get("verification") or {}
        self._require_visible_fields(workspace_id, actor, row["target_ref"],
                                     set(verified.get("before") or {}) | set(verified.get("after") or {}))
        return row


class _CapabilityHandler:
    def __init__(self, platform, action: dict) -> None:
        self.platform = platform
        self.action = action

    def apply(self, intent: dict) -> dict:
        cap = self.platform.action._capability(self.action)
        return self.platform.capabilities.invoke(
            intent["workspace_id"], intent["actor"], Capability.from_dict(cap).function_name,
            target=intent["target_ref"], args=intent.get("params") or {},
            idempotency_key=intent["idempotency_key"], expected_version=capability_resource_version(cap))

    def query(self, intent: dict) -> dict | None:
        # A downstream response can be lost after the kernel ledger committed.
        # Only observe the exact execution. Do not claim or invoke a new one.
        row = self.platform.ctx.repo.get("execution", intent["workspace_id"],
                                         record_id_for(intent["idempotency_key"]))
        if (not row or row["status"] not in TERMINAL or row.get("in_flight")
                or row["function"] != self.action["function"] or row["actor"] != intent["actor"]
                or row["target"] != intent["target_ref"]
                or row["args_fingerprint"] != args_fingerprint(intent.get("params"))):
            return None
        return {"applied": row["status"] == "succeeded", "downstream_ref": row["execution_id"],
                "verification": row.get("verification")}


__all__ = ["BusinessActionService", "business_action_contract", "ACTION_SCHEMA",
           "ACTION_KIND", "PREVIEW_KIND", "APPROVAL_KIND", "INTENT_KIND", "EXECUTION_KIND"]
