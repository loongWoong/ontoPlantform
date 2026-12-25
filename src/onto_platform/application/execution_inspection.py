"""Read-only execution receipts and status inspection (next-ai M01.4).

The ledger is the source of truth.  This module never changes execution state
and never triggers a retry: it turns a ledger row into the common result
shape shared by Web, assistant, MCP, REST and SDK clients.
"""

from __future__ import annotations

from typing import Any

from ..errors import ValidationError
from .common import ApplicationContext
from .execution_ledger import ExecutionLedger, args_fingerprint, record_id_for

INSPECTION_SCHEMA = "onto.execution-inspection/1"


def receipt_ref(workspace_id: str, execution_id: str) -> str:
    return f"receipt://{workspace_id}/{execution_id}"


def _next_actions(record: dict | None, status: str, ok: bool,
                  verification: dict) -> list[dict]:
    if record is None:
        return [{
            "action": "inspect",
            "label": "尚未找到执行收据：按 execution_id 重查，不要据此自动重写",
        }]
    post = (verification or {}).get("post") or {}
    if status == "succeeded" and ok:
        return [{"action": "none", "label": "执行成功，无需进一步操作"}]
    if status == "running":
        return [{"action": "wait", "label": "执行仍在进行，稍后只读查询同一 execution_id"}]
    if status == "unknown":
        if record.get("in_flight"):
            return [{"action": "wait",
                     "label": "结果未知且仍在运行：等待或查证，禁止自动重放"}]
        if record.get("resolution"):
            resolution = record["resolution"].get("outcome")
            if resolution == "not_applied":
                return [{"action": "retry_with_new_key",
                         "label": "已查证未执行：修复后使用新的幂等键重新提交"}]
            if resolution == "applied":
                return [{"action": "verify",
                         "label": "已查证已生效：请做复验，不要重复执行"}]
        return [{"action": "reconcile",
                 "label": "按 execution_id 向下游对账并记录 applied/not_applied，禁止自动重写"}]
    if status == "failed":
        if post and post.get("ok") is False:
            return [{"action": "verify_failed",
                     "label": "复验未通过，不得视为成功；修复后重新预检"}]
        return [{"action": "repair",
                 "label": "按错误修复输入或环境后，重新预检并使用新的幂等键"}]
    return [{"action": "inspect", "label": "查看执行收据"}]


def present_execution(workspace_id: str, record: dict | None,
                      execution_id: str | None = None) -> dict:
    """Normalize one ledger row, or an explicit unknown when it is absent."""
    if record is None:
        return {
            "schema": INSPECTION_SCHEMA,
            "execution_id": execution_id or "",
            "found": False,
            "status": "unknown",
            "ok": False,
            "receipt_ref": None,
            "verification": {},
            "changes": [],
            "output": None,
            "error": None,
            "retryable": False,
            "next_actions": _next_actions(None, "unknown", False, {}),
            "warnings": ["execution receipt not found; do not infer success"],
        }
    result = dict(record.get("result") or {})
    status = str(record.get("status") or result.get("status") or "unknown")
    verification = result.get("verification")
    if verification is None:
        verification = record.get("verification") or {}
        if verification and not ({"pre", "post"} & set(verification)):
            # Older rows stored only the postcondition summary.  Preserve it
            # under the same shape the invocation result uses.
            verification = {"post": verification}
    verification = dict(verification or {})
    ex_id = str(record.get("execution_id") or execution_id or record.get("id") or "")
    ok = bool(status == "succeeded" and result.get("ok", True))
    present = {**result, "schema": INSPECTION_SCHEMA,
               "execution_id": ex_id,
               "found": True,
               "status": status,
               "ok": ok,
               "receipt_ref": receipt_ref(workspace_id, ex_id),
               "verification": verification,
               "changes": list(result.get("changes") or []),
               "next_actions": _next_actions(record, status, ok, verification),
               "record_id": record.get("id"),
               "function": record.get("function"),
               "target": record.get("target"),
               "actor": record.get("actor"),
               "idempotency_key": record.get("idempotency_key"),
               "args_fingerprint": record.get("args_fingerprint"),
               "in_flight": bool(record.get("in_flight")),
               "created_at": record.get("created_at"),
               "finished_at": record.get("finished_at"),
               "resolution": record.get("resolution")}
    return present


def decorate_invocation_result(workspace_id: str, payload: dict) -> dict:
    """Add receipt/next actions to an invocation result; keep old keys."""
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    ex_id = str(out.get("execution_id") or out.get("execution_record_id") or "")
    if ex_id:
        out.setdefault("receipt_ref", receipt_ref(workspace_id, ex_id))
    status = str(out.get("status") or "unknown")
    verification = out.get("verification") or {}
    out.setdefault("next_actions", _next_actions(
        {"in_flight": status == "running"}, status,
        bool(out.get("ok")), dict(verification or {})))
    return out


class ExecutionInspection:
    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def inspect(self, workspace_id: str, actor: str,
                execution_id: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        record = ExecutionLedger(self._ctx).find(workspace_id, execution_id)
        return present_execution(workspace_id, record, execution_id)

    def inspect_by_key(self, workspace_id: str, actor: str, function: str,
                       idempotency_key: str, args: dict | None = None) -> dict:
        """Look up a receipt by principal + workspace + action + idempotency key.

        A receipt belonging to another principal/action is deliberately
        reported as unknown rather than leaked; a different payload digest for
        the same binding is a hard conflict.
        """
        self._ctx.require(actor, workspace_id, "viewer")
        key = (idempotency_key or "").strip()
        if not key:
            raise ValidationError("idempotency_key is required")
        record = self._ctx.repo.get("execution", workspace_id, record_id_for(key))
        if record is None:
            return present_execution(workspace_id, None, "")
        if record.get("actor") != actor or record.get("function") != function:
            return present_execution(workspace_id, None, record.get("execution_id"))
        if args is not None and record.get("args_fingerprint") != args_fingerprint(args):
            raise ValidationError(
                "idempotency key is already bound to a different invocation payload")
        return present_execution(workspace_id, record)

    def describe(self) -> dict:
        return {
            "schema": INSPECTION_SCHEMA,
            "inspect": "execution.inspect(execution_id) -> status, receipt_ref, verification",
            "lookup": "also by actor + workspace + action + idempotency key; "
                      "different payload digest is a hard conflict",
            "statuses": ["running", "succeeded", "failed", "unknown"],
            "permission": "workspace.read (viewer)",
            "read_only": True,
            "not_found": "status=unknown, found=false, never inferred success",
            "next_actions": ["none", "wait", "reconcile", "verify_failed", "repair"],
            "fields": {
                "execution_id": "string", "receipt_ref": "string|null",
                "status": "running|succeeded|failed|unknown",
                "verification": "object", "changes": "array", "next_actions": "array",
            },
        }


def execution_contract() -> dict:
    return {
        "schema": INSPECTION_SCHEMA,
        "inspect": "execution.inspect(execution_id) -> status, receipt_ref, verification",
        "lookup": "actor + workspace + action + idempotency key; different payload digest conflicts",
        "permission": "workspace.read (viewer)",
        "read_only": True,
        "statuses": ["running", "succeeded", "failed", "unknown"],
        "not_found": "status=unknown, ok=false, receipt_ref=null",
        "fields": {"execution_id": "string", "receipt_ref": "string|null",
                   "status": "enum", "verification": "object", "changes": "array",
                   "next_actions": "array"},
        "errors": ["validation (empty idempotency key or payload digest conflict)"],
    }


__all__ = ["ExecutionInspection", "present_execution", "execution_contract",
           "decorate_invocation_result", "receipt_ref", "INSPECTION_SCHEMA"]
