"""Guarded business action preview, approval, idempotent execution and reconciliation (M07.3)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json

from ..errors import ConcurrencyConflictError, NotFoundError, ValidationError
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
        "permission": "editor preview/execute/approve-request; another editor approve; viewer read receipts",
        "errors": ["validation", "not_found", "access_denied", "conflict"],
    }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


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
        return type(value) in (int, float)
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
        evidence = self._ctx.repo.get("rule_evaluation_evidence", workspace_id, evidence_ref)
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

    def preview(self, workspace_id: str, actor: str, action_ref: str,
                target_ref: str, params: dict | None = None,
                *, idempotency_key: str | None = None) -> dict:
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
            "workspace_id": workspace_id, "action_ref": action_ref,
            "target_ref": target_ref, "params": params, "idempotency_key": key,
            "action_digest": action_digest, "target_digest": target_digest})[:24]
        preview = {"id": preview_ref, "preview_ref": preview_ref,
                   "schema": ACTION_SCHEMA, "workspace_id": workspace_id,
                   "action_ref": action_ref, "action_name": action.get("name"),
                   "action_digest": action_digest, "target_ref": target_ref,
                   "target_type": target.get("type"), "params": deepcopy(params),
                   "target_before": before,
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
        return row

    # ---- approval --------------------------------------------------------
    def request_approval(self, workspace_id: str, actor: str, preview_ref: str,
                         ttl_seconds: int = 3600) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        preview = self.get_preview(workspace_id, actor, preview_ref)
        if type(ttl_seconds) is not int or ttl_seconds <= 0:
            raise ValidationError("ttl_seconds must be a positive integer")
        approval_ref = "action_approval_" + self._ctx.id_factory()
        now = self._ctx.clock()
        row = {"id": approval_ref, "approval_ref": approval_ref,
               "workspace_id": workspace_id, "preview_ref": preview_ref,
               "preview_digest": preview.get("preview_digest"),
               "action_ref": preview.get("action_ref"), "target_ref": preview.get("target_ref"),
               "requester": actor, "status": "pending", "comment": "",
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
        row = self._ctx.repo.get(APPROVAL_KIND, workspace_id, approval_ref)
        if row is None:
            raise NotFoundError(f"action approval not found: {approval_ref!r}")
        if row.get("status") != "pending":
            raise ValidationError("action approval is not pending")
        if actor == row.get("requester"):
            raise ValidationError("action approval requires a different editor")
        if _parse_time(self._ctx.clock()) >= _parse_time(row["expires_at"]):
            raise ValidationError("action approval has expired")
        row = deepcopy(row)
        row.update({"status": "approved" if approved else "rejected",
                    "approver": actor, "approved_at": self._ctx.clock(),
                    "comment": str(comment or "")})
        self._ctx.repo.put(APPROVAL_KIND, workspace_id, approval_ref, row)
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
        if approval.get("status") != "approved":
            raise ValidationError("action approval is not approved")
        if approval.get("preview_ref") != preview.get("preview_ref") or \
                approval.get("preview_digest") != preview.get("preview_digest") or \
                approval.get("action_ref") != preview.get("action_ref") or \
                approval.get("target_ref") != preview.get("target_ref"):
            raise ValidationError("action approval is bound to a different preview/action/target")
        if _parse_time(self._ctx.clock()) >= _parse_time(approval["expires_at"]):
            raise ValidationError("action approval has expired")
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

    def _read_after(self, workspace_id: str, target_ref: str) -> dict | None:
        obj = self._ctx.gateway_for(workspace_id).get_object(target_ref)
        return deepcopy(obj) if isinstance(obj, dict) else None

    def _verification(self, preview: dict, after: dict | None,
                      handler_verification=None) -> dict:
        before = dict(preview.get("target_before") or {})
        after_props = dict((after or {}).get("properties") or {})
        fields = sorted(set(before) | set(after_props))
        changed = [{"field": field, "before": before.get(field),
                    "after": after_props.get(field)} for field in fields
                   if before.get(field) != after_props.get(field)]
        return {"status": "verified" if after is not None else "unverified",
                "readback_ok": after is not None, "source": "gateway_readback",
                "before": before, "after": after_props,
                "changed_fields": changed, "change_count": len(changed),
                "handler_verification": deepcopy(handler_verification),
                "observed_at": self._ctx.clock()}

    def _persist(self, execution: dict) -> dict:
        execution["updated_at"] = self._ctx.clock()
        self._ctx.repo.put(EXECUTION_KIND, execution["workspace_id"],
                           execution["receipt_ref"], execution)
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
        if query is None or query.get("applied") is None:
            execution = deepcopy(execution)
            execution["status"] = "manual_required"
            execution["needs_reconciliation"] = True
            execution["verification"] = self._verification(preview,
                self._read_after(workspace_id, execution.get("target_ref") or ""),
                execution.get("verification"))
            return self._persist(execution)
        execution = deepcopy(execution)
        if query.get("applied") is True:
            execution["status"] = "succeeded"
            execution["needs_reconciliation"] = False
            execution["reconciled"] = True
            execution["downstream_ref"] = query.get("downstream_ref") or execution.get("downstream_ref")
            execution["verification"] = self._verification(preview,
                self._read_after(workspace_id, execution.get("target_ref") or ""),
                query.get("verification") or execution.get("verification"))
        else:
            execution["status"] = "failed"
            execution["needs_reconciliation"] = False
            execution["reconciled"] = True
            execution["error"] = "reconciliation confirmed downstream was not applied"
            execution["retry_allowed"] = bool(action.get("idempotent"))
            execution["verification"] = self._verification(preview,
                self._read_after(workspace_id, execution.get("target_ref") or ""))
        return self._persist(execution)

    def execute(self, workspace_id: str, actor: str, action_ref: str,
                target_ref: str, preview_ref: str, approval_ref: str | None = None,
                *, idempotency_key: str | None = None, handler=None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        action = self.get(workspace_id, actor, action_ref)
        preview = self._ctx.repo.get(PREVIEW_KIND, workspace_id, preview_ref)
        if preview is None:
            raise NotFoundError(f"action preview not found: {preview_ref!r}")
        if preview.get("action_ref") != action_ref or preview.get("target_ref") != target_ref:
            raise ValidationError("preview is bound to a different action or target")
        if preview.get("action_digest") != action.get("action_digest"):
            raise ConcurrencyConflictError("action definition changed after preview; re-preview")
        key = str(idempotency_key or preview.get("idempotency_key") or "").strip()
        if not key:
            raise ValidationError("idempotency_key is required")
        receipt_ref = "action_receipt_" + _digest({
            "workspace_id": workspace_id, "idempotency_key": key})[:24]
        existing = self._ctx.repo.get(EXECUTION_KIND, workspace_id, receipt_ref)
        if existing is not None:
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
        approval = self._check_approval(workspace_id, actor, preview, approval_ref)
        current_target = self._target_visible(workspace_id, actor, target_ref)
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
        self._ctx.repo.put(INTENT_KIND, workspace_id, intent_ref, intent)
        execution = {"id": receipt_ref, "receipt_ref": receipt_ref,
                     "schema": ACTION_SCHEMA, "workspace_id": workspace_id,
                     "action_ref": action_ref, "target_ref": target_ref,
                     "preview_ref": preview_ref, "approval_ref": approval_ref,
                     "intent_ref": intent_ref, "intent": deepcopy(intent),
                     "idempotency_key": key, "actor": actor, "attempts": 1,
                     "status": "running", "created_at": self._ctx.clock(),
                     "updated_at": self._ctx.clock(),
                     "compensation": deepcopy(action.get("compensation")),
                     "action_digest": action.get("action_digest")}
        self._persist(execution)
        try:
            result = self._call_apply(handler or self._handler(action), intent)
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
            preview, self._read_after(workspace_id, target_ref),
            result.get("verification"))
        if execution["status"] == "succeeded":
            execution["verification"]["downstream_verified"] = bool(
                result.get("verification", {}).get("ok", True))
        execution["updated_at"] = self._ctx.clock()
        self._persist(execution)
        if approval is not None and execution["status"] in ("succeeded", "failed"):
            approval = deepcopy(approval)
            approval["status"] = "consumed"
            approval["consumed_at"] = self._ctx.clock()
            approval["receipt_ref"] = receipt_ref
            self._ctx.repo.put(APPROVAL_KIND, workspace_id, approval["approval_ref"], approval)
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
        execution = self._ctx.repo.get(EXECUTION_KIND, workspace_id, receipt_ref)
        if execution is None:
            raise NotFoundError(f"action receipt not found: {receipt_ref!r}")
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
        return row


class _CapabilityHandler:
    def __init__(self, platform, action: dict) -> None:
        self.platform = platform
        self.action = action

    def apply(self, intent: dict) -> dict:
        function = self.action.get("function")
        if not function and self.action.get("capability_id"):
            cap = self.platform.ctx.repo.get("capability", intent["workspace_id"],
                                             self.action["capability_id"])
            function = (cap or {}).get("function") or (cap or {}).get("function_name")
        if not function:
            raise ValidationError("capability action has no function")
        result = self.platform.capabilities.invoke(
            intent["workspace_id"], intent["actor"], function,
            target=intent["target_ref"], args=intent.get("params") or {},
            idempotency_key=intent["idempotency_key"])
        return result


__all__ = ["BusinessActionService", "business_action_contract", "ACTION_SCHEMA",
           "ACTION_KIND", "PREVIEW_KIND", "APPROVAL_KIND", "INTENT_KIND", "EXECUTION_KIND"]
