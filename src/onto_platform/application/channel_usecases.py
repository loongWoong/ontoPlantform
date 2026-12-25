"""Unified semantic channel entry over existing tools/use cases (M03.1).

Protocol adapters (Web, REST, MCP, assistant and SDKs) translate to this one
facade.  It resolves a semantic capability id to a read-only platform use case
or to a published capability; identity and workspace always come from the
caller, and writes stay gated by ``write=True`` and a non-empty idempotency key.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from ..errors import AccessDeniedError, NotFoundError, ValidationError
from .common import ApplicationContext

CHANNEL_SCHEMA = "onto.channel-invoke/1"

READ_ROUTES = {
    "objects.query": "objects_query",
    "object.get": "object_get",
    "ontology.describe": "ontology_describe",
    "object.type.describe": "object_type_describe",
    "capability.list": "capability_list",
    "capability.describe": "capability_describe",
    "capability.search": "capability_search",
    "rules.evaluate": "rules_evaluate",
    "capability.validate": "capability_validate",
    "execution.inspect": "execution_inspect",
    "execution.inspect_by_key": "execution_inspect_by_key",
    "policy.check": "policy_check",
    "context.resolve": "context_resolve",
    "workspace.open": "workspace_open",
    "gate.check": "gate_check",
}
ALIASES = {
    "objects_query": "objects.query",
    "workspace_find": "objects.query",
    "object.query": "objects.query",
    "object_get": "object.get",
    "workspace_get": "object.get",
    "ontology_describe": "ontology.describe",
    "workspace_describe": "ontology.describe",
    "object_type_describe": "object.type.describe",
    "capability_list": "capability.list",
    "capability_describe": "capability.describe",
    "rules_evaluate": "rules.evaluate",
    "workspace_ask": "ontology.describe",
}
_RESPONSE_IDENTITY_FIELDS = {"actor", "user", "subject", "workspace_id", "wid",
                             "client", "tenant_id"}


def channel_contract() -> dict:
    return {
        "schema": CHANNEL_SCHEMA,
        "invoke": "channel.invoke(capability_id, payload, preview_ref?) -> execution_id, result",
        "read_routes": sorted(READ_ROUTES),
        "aliases": "old MCP tool names map to semantic ids; published capability "
                    "ids/function names/key names also resolve",
        "write": "default read-only; write=True requires editor, non-empty idempotency_key "
                 "and goes through InvokeCapability (validation, ledger, verification)",
        "identity": "actor/workspace/client are server-resolved; payload identity keys rejected",
        "permission": "workspace.read for reads; editor for enabled writes",
        "errors": ["access_denied", "validation", "not_found"],
        "fields": {"execution_id": "string|null", "result": "object",
                   "status": "succeeded|failed|unknown|denied", "ok": "boolean"},
    }


class ChannelInvocation:
    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return channel_contract()

    def _resolve(self, capability_id: str, workspace_id: str,
                 actor: str) -> tuple[str, dict | None]:
        key = capability_id.strip()
        key = ALIASES.get(key, key)
        if key in READ_ROUTES:
            return "read", {"route": key, "handler": READ_ROUTES[key]}
        # A published capability can be addressed by its id, its full kernel
        # function name, or its business key when unambiguous.
        rows = self._platform.capabilities.list(workspace_id, actor)
        candidates = [row for row in rows
                      if key in (row.get("id"), f"{row.get('target_type')}.{row.get('key')}")]
        if not candidates:
            candidates = [row for row in rows if key == row.get("key")]
        if len(candidates) > 1:
            raise ValidationError(f"capability id {capability_id!r} is ambiguous")
        if candidates:
            row = candidates[0]
            return "capability", {"object": row,
                                  "function": f"{row.get('target_type')}.{row.get('key')}"}
        # Catalog entries may carry the adapter mapping in metadata.  This
        # keeps the semantic id independent from the current kernel name.
        try:
            entry = self._platform.capability_catalog.describe(
                workspace_id, actor, key)
        except Exception:
            entry = None
        if isinstance(entry, dict):
            metadata = entry.get("metadata") or {}
            target = metadata.get("capability_id") or metadata.get("id")
            function = metadata.get("function") or metadata.get("capability_function")
            if target:
                candidates = [row for row in rows if row.get("id") == target]
            elif function:
                candidates = [row for row in rows
                              if f"{row.get('target_type')}.{row.get('key')}" == function]
            else:
                candidates = []
            if len(candidates) == 1:
                row = candidates[0]
                return "capability", {"object": row,
                                      "function": f"{row.get('target_type')}.{row.get('key')}"}
        raise NotFoundError(f"unknown channel capability id: {capability_id!r}")

    def _check_identity(self, payload: dict) -> None:
        forbidden = sorted(_RESPONSE_IDENTITY_FIELDS & set(payload))
        if forbidden:
            raise ValidationError(
                "client may not override identity/workspace fields: "
                + ", ".join(forbidden))

    def _call_read(self, handler: str, payload: dict, workspace_id: str,
                   actor: str) -> Any:
        p = self._platform
        wid = workspace_id
        if handler == "objects_query":
            return p.unified_objects(
                wid, actor, payload.get("object_type") or payload.get("type"),
                filters=payload.get("filters"), paths=payload.get("paths"),
                limit=payload.get("limit", 50), offset=payload.get("offset", 0))
        if handler == "object_get":
            ref = str(payload.get("ref") or payload.get("object_ref") or "")
            if "/" not in ref:
                raise ValidationError("object.get payload needs ref='Type/Id'")
            object_type, object_id = ref.split("/", 1)
            result = p.unified_objects(
                wid, actor, object_type, filters={"$id": object_id},
                paths=payload.get("paths"), limit=1, offset=0)
            records = result.get("records") or []
            return {"object": records[0].get("object") if records else None,
                    "missing_reason": None if records else "not_found_or_not_visible"}
        if handler == "ontology_describe":
            return p.ontologies.get(wid, actor)
        if handler == "object_type_describe":
            ontology = p.ontologies.get(wid, actor)
            name = str(payload.get("name") or payload.get("object_type") or "")
            obj = (ontology.get("objects") or {}).get(name)
            return {"object_type": name, "spec": obj,
                    "missing_reason": None if obj else "not_found"}
        if handler == "capability_list":
            return p.capabilities.list(wid, actor)
        if handler == "capability_search":
            return p.capabilities.search(
                wid, actor, str(payload.get("intent") or ""),
                payload.get("context_ref"), payload.get("cursor"),
                payload.get("limit", 8))
        if handler == "capability_describe":
            cid = str(payload.get("capability_id") or payload.get("id") or "")
            for row in p.capabilities.list(wid, actor):
                if cid in (row.get("id"), f"{row.get('target_type')}.{row.get('key')}"):
                    return row
            return p.capability_catalog.describe(wid, actor, cid)
        if handler == "rules_evaluate":
            return p.rules.evaluate(wid, actor, **payload)
        if handler == "capability_validate":
            return p.capabilities.validate(
                wid, actor, str(payload.get("capability_id") or payload.get("id") or ""),
                payload.get("input"), resource_version=payload.get("resource_version"),
                target=payload.get("target"))
        if handler == "execution_inspect":
            return p.executions.inspect(
                wid, actor, str(payload.get("execution_id") or ""))
        if handler == "execution_inspect_by_key":
            return p.executions.inspect_by_key(
                wid, actor, str(payload.get("function") or payload.get("action") or ""),
                str(payload.get("idempotency_key") or ""), args=payload.get("args"))
        if handler == "policy_check":
            return p.policy.check(
                wid, actor, str(payload.get("subject_ref") or actor),
                payload.get("resource_ref", payload.get("resource", "workspace")),
                str(payload.get("operation") or ""),
                attributes=payload.get("attributes") or None)
        if handler == "context_resolve":
            return p.context.resolve(
                wid, actor, str(payload.get("task_id") or ""),
                payload.get("focus_refs"), payload.get("filters"),
                timezone=payload.get("timezone"), selection=payload.get("selection"))
        if handler == "workspace_open":
            return p.workspaces.open(
                wid, actor, payload.get("space_ref"), payload.get("route"))
        if handler == "gate_check":
            return p.gate.check(
                wid, actor, str(payload.get("manifest_ref") or ""),
                payload.get("reports", []), payload.get("thresholds"))
        raise ValidationError(f"unsupported read handler {handler!r}")

    def invoke(self, workspace_id: str, actor: str, capability_id: str,
               payload: dict | None = None, preview_ref: str | None = None, *,
               write: bool = False, channel: str = "python") -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if not isinstance(capability_id, str) or not capability_id.strip():
            raise ValidationError("capability_id must be a non-empty string")
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise ValidationError("payload must be an object")
        self._check_identity(payload)
        kind, resolved = self._resolve(capability_id, workspace_id, actor)

        if kind == "read":
            if write:
                # An explicit write request for a read route still remains a
                # read; no code path bypasses the authorization of the read.
                pass
            result = self._call_read(resolved["handler"], payload, workspace_id, actor)
            return {
                "schema": CHANNEL_SCHEMA, "capability_id": capability_id,
                "resolved": resolved, "channel": channel, "read_only": True,
                "execution_id": None, "status": "succeeded", "ok": True,
                "result": result,
            }

        row = resolved["object"]
        if not write:
            raise AccessDeniedError(
                "write is disabled on this channel; pass write=True to enable "
                "a capability invocation")
        idem = str(payload.get("idempotency_key") or "").strip()
        if not idem:
            raise ValidationError("write=True requires a non-empty idempotency_key")
        if preview_ref is not None:
            preview = self._ctx.repo.get("capability_preview", workspace_id,
                                         str(preview_ref))
            if preview is None:
                raise ValidationError("preview_ref does not exist")
            if preview.get("issues"):
                raise ValidationError("preview_ref has unresolved validation issues")
            if preview.get("function") != resolved["function"]:
                raise ValidationError("preview_ref belongs to a different capability")
            args = payload.get("args") or payload.get("input") or {}
            if preview.get("raw_input") not in (None, args):
                raise ValidationError("preview_ref was produced for different input")
        result = self._platform.capabilities.invoke(
            workspace_id, actor, resolved["function"],
            target=payload.get("target"), args=payload.get("args") or payload.get("input") or {},
            idempotency_key=idem, timeout_seconds=payload.get("timeout"),
            expected_version=payload.get("expected_version") or payload.get("resource_version"))
        return {
            "schema": CHANNEL_SCHEMA, "capability_id": capability_id,
            "resolved": {"function": resolved["function"], "capability_id": row.get("id")},
            "channel": channel, "read_only": False,
            "execution_id": result.get("execution_id"), "status": result.get("status"),
            "ok": bool(result.get("ok")), "receipt_ref": result.get("receipt_ref"),
            "result": result,
        }


__all__ = ["ChannelInvocation", "channel_contract", "READ_ROUTES", "ALIASES",
           "CHANNEL_SCHEMA"]
