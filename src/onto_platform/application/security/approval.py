"""Approval requests, independent decisions and one-shot consumption (M09.2).

Approvals bind the requester, preview, capability version, target, normalized
payload and expiry.  Consuming verifies the execution ledger row and atomically
marks the approval used; a different execution can never reuse the same
approval, while re-reading the same execution's decision is idempotent.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Any

from ...errors import ConcurrencyConflictError, NotFoundError, ValidationError
from ..common import ApplicationContext
from ..execution_ledger import ExecutionLedger, args_fingerprint


RISK_TIER_ORDER = ("R0", "R1", "R2", "R3", "R4", "R5")
RISK_POLICIES = {
    "R0": {"label": "定义、说明、帮助", "requires_authorization": True,
           "requires_preview": False, "requires_confirmation": False,
           "requires_independent_approval": False, "requires_idempotency": False,
           "requires_verification": False, "ai_can_execute": True},
    "R1": {"label": "数据查询、统计分析", "requires_authorization": True,
           "requires_preview": False, "requires_confirmation": False,
           "requires_independent_approval": False, "requires_idempotency": False,
           "requires_verification": False, "ai_can_execute": True,
           "requires_row_field_policy": True, "requires_budget": True},
    "R2": {"label": "创建草稿、生成视图", "requires_authorization": True,
           "requires_preview": False, "requires_confirmation": False,
           "requires_independent_approval": False, "requires_idempotency": False,
           "requires_verification": False, "ai_can_execute": True,
           "requires_scope_and_audit": True},
    "R3": {"label": "发布本体、修改规则", "requires_authorization": True,
           "requires_preview": True, "requires_confirmation": True,
           "requires_independent_approval": False, "requires_idempotency": True,
           "requires_verification": False, "ai_can_execute": True},
    "R4": {"label": "删除数据、资金操作", "requires_authorization": True,
           "requires_preview": True, "requires_confirmation": True,
           "requires_independent_approval": True, "requires_idempotency": True,
           "requires_verification": True, "ai_can_execute": True,
           "requires_strong_confirmation": True},
    "R5": {"label": "权限提升、凭据管理", "requires_authorization": True,
           "requires_preview": True, "requires_confirmation": True,
           "requires_independent_approval": True, "requires_idempotency": True,
           "requires_verification": True, "ai_can_execute": False,
           "requires_controlled_management": True},
}
APPROVAL_KIND = "approval"
DECISION_KIND = "approval_decision"
DEFAULT_TTL_SECONDS = 900


def approval_contract() -> dict:
    return {
        "schema": "onto.approval/1",
        "consume": "approval.consume(preview_ref, approval_ref, execution_id) -> decision_ref",
        "risk_tiers": {tier: dict(policy) for tier, policy in RISK_POLICIES.items()},
        "request": "approval.request(preview_ref, risk_tier?, ttl_seconds?) -> approval_ref",
        "confirm": "R3: requester confirms the preview-bound request",
        "decide": "R4: an editor other than the requester approves/rejects",
        "binding": ["requester", "preview_ref", "resource_version", "target",
                    "input_digest", "args_fingerprint", "expires_at"],
        "permission": "request/confirm/approve requires editor; consume trusts the "
                      "execution ledger actor and requires that actor to own the request",
        "errors": ["validation (bad reference/expired/self approval)",
                   "concurrency_conflict (stale preview/version)",
                   "not_found (preview/approval/execution)"],
        "constraints": "verify and consume in one transaction; same execution "
                       "may re-read its decision; a new execution cannot reuse it",
    }


def _sha(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _default_risk(preview: dict, capability: dict | None) -> str:
    explicit = str(preview.get("risk_tier") or "").strip().upper()
    if explicit in RISK_POLICIES:
        return explicit
    capability = capability or {}
    explicit = str(capability.get("risk_tier") or "").strip().upper()
    if explicit in RISK_POLICIES:
        return explicit
    return "R4" if capability.get("risk") == "high" else "R2"


class ApprovalService:
    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def describe(self) -> dict:
        return approval_contract()

    def _approval(self, workspace_id: str, approval_ref: str) -> dict:
        if not isinstance(approval_ref, str) or not approval_ref.strip():
            raise ValidationError("approval_ref must be a non-empty record reference")
        row = self._ctx.repo.get(APPROVAL_KIND, workspace_id, approval_ref)
        if row is None:
            raise NotFoundError(f"approval not found: {approval_ref!r}")
        return row

    def _preview(self, workspace_id: str, preview_ref: str) -> dict:
        if not isinstance(preview_ref, str) or not preview_ref.strip():
            raise ValidationError("preview_ref must be a non-empty record reference")
        row = self._ctx.repo.get("capability_preview", workspace_id, preview_ref)
        if row is None:
            raise NotFoundError(f"capability preview not found: {preview_ref!r}")
        return row

    def request(self, workspace_id: str, actor: str, preview_ref: str, *,
                risk_tier: str | None = None, ttl_seconds: int | None = None,
                note: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        preview = self._preview(workspace_id, preview_ref)
        if preview.get("issues"):
            raise ValidationError("preview has unresolved validation issues")
        capability = self._ctx.must_get("capability", workspace_id,
                                        str(preview.get("capability_id") or ""))
        from ..capability_validation import capability_resource_version
        current = capability_resource_version(capability)
        if preview.get("resource_version") != current:
            raise ConcurrencyConflictError(
                "preview is stale: capability definition changed; validate again")
        derived = _default_risk(preview, capability)
        tier = derived
        if risk_tier is not None:
            tier = str(risk_tier).strip().upper()
            if tier not in RISK_POLICIES:
                raise ValidationError(
                    f"risk_tier must be one of {list(RISK_TIER_ORDER)}")
            if tier != derived:
                # Re-classifying into a more controlled tier is a security
                # policy decision, never an untrusted payload default.
                self._ctx.require_action(actor, workspace_id, "security.manage")
            if RISK_TIER_ORDER.index(tier) < RISK_TIER_ORDER.index(derived):
                raise ValidationError(
                    f"risk tier cannot be downgraded from {derived} to {tier}")
        policy = RISK_POLICIES[tier]
        if ttl_seconds is None:
            ttl_seconds = DEFAULT_TTL_SECONDS
        if type(ttl_seconds) is not int:
            raise ValidationError("ttl_seconds must be an integer")
        now = self._ctx.clock()
        expires_at = (_now(now) + timedelta(seconds=ttl_seconds)).isoformat(
            timespec="seconds")
        if tier in ("R0", "R1", "R2"):
            return {"required": False, "approval_ref": None, "risk_tier": tier,
                    "policy": dict(policy), "preview_ref": preview_ref,
                    "reason": "this tier is authorized without an independent approval"}
        status = {"R3": "pending_confirmation", "R4": "pending_approval",
                  "R5": "pending_controlled_management"}[tier]
        approval_ref = "approval_" + self._ctx.id_factory()
        record = {
            "id": approval_ref, "approval_ref": approval_ref,
            "workspace_id": workspace_id, "preview_ref": preview_ref,
            "capability_id": preview.get("capability_id"),
            "function": preview.get("function"),
            "target": preview.get("target"),
            "resource_version": preview.get("resource_version"),
            "input_digest": preview.get("input_digest"),
            "args_fingerprint": args_fingerprint(preview.get("raw_input") or {}),
            "target_state_digest": preview.get("target_state_digest"),
            "risk_tier": tier, "policy": dict(policy),
            "requester": actor, "status": status, "note": str(note or ""),
            "created_at": now, "expires_at": expires_at,
            "approver": None, "approved_at": None, "comment": "",
            "consumed_execution_id": None, "decision_ref": None,
            "consumed_at": None,
        }
        with self._ctx.transaction():
            self._ctx.repo.put(APPROVAL_KIND, workspace_id, approval_ref, record)
            self._ctx.audit_event(actor, workspace_id, "approval.requested",
                                  approval_ref,
                                  {"preview_ref": preview_ref, "risk_tier": tier,
                                   "expires_at": expires_at})
        return {"required": True, "approval_ref": approval_ref,
                "approval": record, "risk_tier": tier, "policy": dict(policy),
                "status": status, "preview_ref": preview_ref,
                "expires_at": expires_at}

    def confirm(self, workspace_id: str, actor: str, approval_ref: str,
                comment: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        record, version = self._ctx.load_versioned(APPROVAL_KIND, workspace_id,
                                                   approval_ref)
        if record.get("risk_tier") != "R3":
            raise ValidationError("confirm is only for R3 preview confirmation")
        if record.get("status") != "pending_confirmation":
            raise ValidationError(
                f"approval is {record.get('status')!r}, not pending confirmation")
        if actor != record.get("requester"):
            raise ValidationError("only the requester may confirm an R3 preview")
        if self._expired(record):
            raise ValidationError("approval has expired")
        record.update({"status": "confirmed", "confirmed_by": actor,
                       "confirmed_at": self._ctx.clock(), "comment": str(comment or "")})
        with self._ctx.transaction():
            self._ctx.save_versioned(APPROVAL_KIND, record, version)
            self._ctx.audit_event(actor, workspace_id, "approval.confirmed",
                                  approval_ref, {"comment": record["comment"]})
        return record

    def decide(self, workspace_id: str, actor: str, approval_ref: str,
               approved: bool, comment: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if type(approved) is not bool:
            raise ValidationError("approved must be an explicit boolean")
        record, version = self._ctx.load_versioned(APPROVAL_KIND, workspace_id,
                                                   approval_ref)
        if record.get("risk_tier") == "R5":
            raise ValidationError(
                "R5 requires the controlled management workflow; approval cannot "
                "authorize direct execution")
        if record.get("risk_tier") != "R4":
            raise ValidationError("decide is only for R4 independent approval")
        if record.get("status") != "pending_approval":
            raise ValidationError(
                f"approval is {record.get('status')!r}, not pending approval")
        if actor == record.get("requester"):
            raise ValidationError(
                "self-approval is not allowed for a high-risk R4 operation")
        if self._expired(record):
            raise ValidationError("approval has expired")
        record.update({
            "status": "approved" if approved else "rejected",
            "approver": actor, "approved_at": self._ctx.clock(),
            "comment": str(comment or ""),
        })
        with self._ctx.transaction():
            self._ctx.save_versioned(APPROVAL_KIND, record, version)
            self._ctx.audit_event(actor, workspace_id, "approval.decided",
                                  approval_ref,
                                  {"approved": approved, "risk_tier": "R4"})
        return record

    def _expired(self, record: dict) -> bool:
        expires = record.get("expires_at")
        if not expires:
            return False
        try:
            return _now(self._ctx.clock()) >= _now(str(expires))
        except ValueError:
            return True

    def consume(self, workspace_id: str, preview_ref: str, approval_ref: Any,
                execution_id: str) -> dict:
        if not isinstance(approval_ref, str) or not approval_ref.strip():
            raise ValidationError("approval_ref must be a server-issued reference, "
                                  "not a confirmation boolean")
        if not isinstance(execution_id, str) or not execution_id.strip():
            raise ValidationError("execution_id must be a non-empty string")
        approval, version = self._ctx.load_versioned(
            APPROVAL_KIND, workspace_id, approval_ref)
        preview = self._preview(workspace_id, preview_ref)
        ledger = ExecutionLedger(self._ctx)
        execution = ledger.find(workspace_id, execution_id)
        if execution is None:
            raise NotFoundError(f"execution not found: {execution_id!r}")
        self._ctx.require(str(execution.get("actor") or ""), workspace_id, "editor")

        # A retry of the exact same execution returns the original decision; it
        # does not create another reservation or permit a fresh execution.
        if approval.get("status") == "consumed":
            if approval.get("consumed_execution_id") == execution_id \
                    and approval.get("decision_ref"):
                decision = self._ctx.repo.get(DECISION_KIND, workspace_id,
                                              approval["decision_ref"])
                return {**deepcopy(decision or {}), "replayed": True,
                        "decision_ref": approval["decision_ref"]}
            raise ValidationError(
                "approval has already been consumed by a different execution")
        if approval.get("risk_tier") == "R5":
            raise ValidationError(
                "R5 requires the controlled management workflow; approval cannot "
                "authorize direct execution")
        tier = approval.get("risk_tier")
        required_status = "confirmed" if tier == "R3" else (
            "approved" if tier == "R4" else None)
        if required_status is None:
            raise ValidationError("approval is not required for this risk tier")
        if approval.get("status") != required_status:
            raise ValidationError(
                f"approval is {approval.get('status')!r}; {required_status!r} is required")
        if self._expired(approval):
            raise ValidationError("approval has expired")

        # Re-read the live capability version and execution identity.  Comparing
        # the preview's stored payload digest to the ledger prevents args swaps.
        capability = self._ctx.must_get("capability", workspace_id,
                                        str(preview.get("capability_id") or ""))
        from ..capability_validation import capability_resource_version
        current_version = capability_resource_version(capability)
        if preview.get("resource_version") != current_version:
            raise ConcurrencyConflictError(
                "preview is stale: capability definition changed; re-validate")
        if (approval.get("preview_ref") != preview_ref
                or approval.get("capability_id") != preview.get("capability_id")
                or approval.get("function") != preview.get("function")
                or approval.get("target") != preview.get("target")
                or approval.get("resource_version") != preview.get("resource_version")
                or approval.get("input_digest") != preview.get("input_digest")):
            raise ValidationError("approval is bound to a different preview or parameter digest")
        if execution.get("actor") != approval.get("requester"):
            raise ValidationError("execution actor does not match the approval requester")
        if (execution.get("function") != preview.get("function")
                or execution.get("target") != preview.get("target")):
            raise ValidationError("execution action/target does not match the approved preview")
        if execution.get("args_fingerprint") != approval.get("args_fingerprint"):
            raise ValidationError("execution payload digest differs from the approved preview")
        decision_ref = "approval_decision_" + _sha({
            "workspace_id": workspace_id, "approval_ref": approval_ref,
            "preview_ref": preview_ref, "execution_id": execution_id}).replace(
                "-", "")[:28]
        decision = {
            "id": decision_ref, "decision_ref": decision_ref,
            "workspace_id": workspace_id, "approval_ref": approval_ref,
            "preview_ref": preview_ref, "execution_id": execution_id,
            "risk_tier": tier, "decision": "allow", "allow": True,
            "requester": approval.get("requester"),
            "approver": approval.get("approver") or approval.get("confirmed_by"),
            "resource_version": approval.get("resource_version"),
            "input_digest": approval.get("input_digest"),
            "args_fingerprint": approval.get("args_fingerprint"),
            "target": approval.get("target"),
            "created_at": self._ctx.clock(),
        }
        approval.update({"status": "consumed",
                         "consumed_execution_id": execution_id,
                         "consumed_at": self._ctx.clock(),
                         "decision_ref": decision_ref})
        if approval.get("approver") is None:
            approval["approver"] = approval.get("confirmed_by")
        with self._ctx.transaction():
            self._ctx.save_versioned(APPROVAL_KIND, approval, version)
            self._ctx.repo.put(DECISION_KIND, workspace_id, decision_ref, decision)
            self._ctx.audit_event(str(execution.get("actor") or ""), workspace_id,
                                  "approval.consumed", approval_ref,
                                  {"decision_ref": decision_ref,
                                   "execution_id": execution_id, "risk_tier": tier})
        return {**decision, "replayed": False}

    def get_decision(self, workspace_id: str, actor: str,
                     decision_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(DECISION_KIND, workspace_id, decision_ref)
        if row is None:
            raise NotFoundError(f"approval decision not found: {decision_ref!r}")
        return row


__all__ = ["ApprovalService", "approval_contract", "RISK_POLICIES",
           "APPROVAL_KIND", "DECISION_KIND"]
