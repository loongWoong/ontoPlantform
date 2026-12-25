"""Task handoff grants and compact task references (next-ai M03.2).

A grant never grants membership or identity.  Every use requires the delegate's
current workspace permission *and* a live, scoped, unexpired grant; revoking a
grant or revoking membership both stop access immediately.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from typing import Any

from ..errors import AccessDeniedError, ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext

HANDOFF_SCHEMA = "onto.task-handoff/1"
GRANT_KIND = "task_handoff"
TASK_INPUT_KIND = "task_input"
SCOPE_LEVEL = {
    "task.read": "viewer", "evidence.read": "viewer",
    "input.write": "editor", "task.resume": "editor", "task.cancel": "editor",
}
SCOPE_ALIASES = {
    "read": "task.read", "progress": "task.read", "evidence": "evidence.read",
    "provide_input": "input.write", "submit_input": "input.write", "input": "input.write",
    "resume": "task.resume", "cancel": "task.cancel",
}


def handoff_contract() -> dict:
    return {
        "schema": HANDOFF_SCHEMA,
        "handoff": "task.handoff(task_id, delegate_ref, scope, expires_at) -> grant_ref",
        "scopes": sorted(SCOPE_LEVEL),
        "permission": "task owner/editor issues; delegate's current role is checked on every use",
        "identity": "grant_ref is a reference, never a bearer credential; actor remains required",
        "methods": ["get_grant", "get_progress", "get_evidence", "submit_input", "resume", "revoke"],
        "errors": ["access_denied", "validation (scope/expiry)", "conflict (checkpoint)",
                   "not_found"],
        "start": "start a task with context.resolve then hand off task_id",
    }


def _now(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _parse_subject(ref: Any) -> tuple[str, str]:
    if not isinstance(ref, str) or not ref.strip():
        raise ValidationError("delegate_ref must be a non-empty reference")
    text = ref.strip()
    kind, value = (text.split(":", 1) if ":" in text else ("user", text))
    kind = {"client": "service", "external": "service"}.get(kind, kind)
    if kind not in ("user", "service", "agent", "platform_admin"):
        raise ValidationError(f"unknown delegate kind {kind!r}")
    if not value.strip():
        raise ValidationError("delegate_ref identifier must not be empty")
    return kind, value.strip()


def _scopes(scope: Any) -> list[str]:
    if isinstance(scope, dict):
        values = scope.get("operations") or scope.get("scopes") or scope.get("allow") or []
    else:
        values = scope
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple)) or not values:
        raise ValidationError("scope must list at least one delegated operation")
    result: list[str] = []
    for value in values:
        name = SCOPE_ALIASES.get(str(value), str(value))
        if name not in SCOPE_LEVEL:
            raise ValidationError(
                f"unknown handoff scope {value!r}; expected one of {sorted(SCOPE_LEVEL)}")
        if name not in result:
            result.append(name)
    return result


class TaskHandoffService:
    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return handoff_contract()

    def _context(self, workspace_id: str, task_id: str) -> dict:
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValidationError("task_id must be a non-empty string")
        row = self._ctx.repo.get("interaction_context", workspace_id, task_id.strip())
        if row is None:
            raise NotFoundError(
                f"task context not found: {task_id!r}; resolve a context first")
        return row

    def _grant(self, workspace_id: str, grant_ref: str,
               actor: str | None = None) -> dict:
        if not isinstance(grant_ref, str) or not grant_ref.strip():
            raise ValidationError("grant_ref must be a non-empty reference")
        row = self._ctx.repo.get(GRANT_KIND, workspace_id, grant_ref.strip())
        if row is None:
            raise NotFoundError(f"handoff grant not found: {grant_ref!r}")
        if actor is not None and row.get("delegate_id") != actor:
            raise AccessDeniedError("handoff grant belongs to a different delegate")
        return row

    def handoff(self, workspace_id: str, actor: str, task_id: str,
                delegate_ref: str, scope: Any,
                expires_at: str | None = None) -> str:
        self._ctx.require(actor, workspace_id, "editor")
        task = self._context(workspace_id, task_id)
        if actor != task.get("owner"):
            self._ctx.require_action(actor, workspace_id, "security.manage")
        scopes = _scopes(scope)
        for name in scopes:
            # The delegator cannot hand out a scope beyond its own current
            # authority; this is half of the role/scope intersection.
            self._ctx.require(actor, workspace_id, SCOPE_LEVEL[name])
        delegate_kind, delegate_id = _parse_subject(delegate_ref)
        if expires_at is None:
            expires_at = (_now(self._ctx.clock()) + timedelta(seconds=3600)).isoformat(
                timespec="seconds")
        try:
            expiry = _now(expires_at)
        except (TypeError, ValueError):
            raise ValidationError("expires_at must be an ISO 8601 timestamp") from None
        if expiry <= _now(self._ctx.clock()):
            raise ValidationError("expires_at must be in the future")
        grant_ref = "handoff_" + self._ctx.id_factory()
        record = {
            "id": grant_ref, "schema": HANDOFF_SCHEMA,
            "grant_ref": grant_ref, "workspace_id": workspace_id,
            "task_id": task_id, "context_ref": task["context_ref"],
            "delegate_ref": f"{delegate_kind}:{delegate_id}",
            "delegate_kind": delegate_kind, "delegate_id": delegate_id,
            "delegator": actor, "scope": scopes,
            "constraints": deepcopy(scope) if isinstance(scope, dict) else {},
            "expires_at": expires_at, "created_at": self._ctx.clock(),
            "status": "active", "revoked_at": None, "revoked_by": None,
            "task_version": task.get("version"),
        }
        with self._ctx.transaction():
            self._ctx.repo.put(GRANT_KIND, workspace_id, grant_ref, record)
            self._ctx.audit_event(actor, workspace_id, "task.handoff", grant_ref,
                                  {"task_id": task_id, "delegate": f"{delegate_kind}:{delegate_id}",
                                   "scope": scopes, "expires_at": expires_at})
        return grant_ref

    def _authorize(self, workspace_id: str, actor: str, task_id: str,
                   grant_ref: str | None, scope: str) -> tuple[dict, dict | None]:
        task = self._context(workspace_id, task_id)
        # Current permission is always required.  A grant never transfers
        # identity, so a removed/demoted delegate fails here.
        self._ctx.require(actor, workspace_id, SCOPE_LEVEL[scope])
        if grant_ref is not None:
            grant = self._grant(workspace_id, grant_ref, actor)
            if grant.get("task_id") != task_id:
                raise ValidationError("grant_ref belongs to a different task")
            if grant.get("status") != "active":
                raise AccessDeniedError("handoff grant has been revoked")
            try:
                if _now(str(grant.get("expires_at") or "")) <= _now(self._ctx.clock()):
                    raise AccessDeniedError("handoff grant has expired")
            except ValueError:
                raise AccessDeniedError("handoff grant has an invalid expiry") from None
            if scope not in (grant.get("scope") or []):
                raise AccessDeniedError(f"handoff grant does not include {scope!r}")
            return task, grant
        if actor != task.get("owner"):
            raise AccessDeniedError(
                "a live handoff grant is required for a delegate to access this task")
        return task, None

    def get_grant(self, workspace_id: str, actor: str, grant_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        grant = self._grant(workspace_id, grant_ref)
        if actor not in (grant.get("delegator"), grant.get("delegate_id")):
            self._ctx.require_action(actor, workspace_id, "security.manage")
        return grant

    def revoke(self, workspace_id: str, actor: str, grant_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        grant, version = self._ctx.load_versioned(GRANT_KIND, workspace_id, grant_ref)
        if grant.get("status") == "revoked":
            return grant
        if actor != grant.get("delegator"):
            self._ctx.require_action(actor, workspace_id, "security.manage")
        grant.update({"status": "revoked", "revoked_at": self._ctx.clock(),
                      "revoked_by": actor})
        with self._ctx.transaction():
            self._ctx.save_versioned(GRANT_KIND, grant, version)
            self._ctx.audit_event(actor, workspace_id, "task.handoff_revoked",
                                  grant_ref, {"task_id": grant.get("task_id")})
        return grant

    def get_progress(self, workspace_id: str, actor: str, task_id: str,
                     grant_ref: str | None = None) -> dict:
        task, grant = self._authorize(workspace_id, actor, task_id, grant_ref, "task.read")
        pending = self._ctx.repo.get(TASK_INPUT_KIND, workspace_id, task_id) or {}
        return {
            "schema": HANDOFF_SCHEMA, "task_id": task_id,
            "workspace_id": workspace_id, "status": "active",
            "state": task.get("state"), "step": task.get("state"),
            "version": task.get("version"), "context_ref": task.get("context_ref"),
            "focus": deepcopy(task.get("focus") or []),
            "choices": deepcopy(task.get("choices") or []),
            "filters": deepcopy(task.get("filters") or {}),
            "timezone": task.get("timezone"),
            "updated_at": task.get("updated_at"),
            "pending_inputs": deepcopy(pending.get("inputs") or {}),
            "delegation": None if grant is None else {
                "grant_ref": grant.get("grant_ref"), "scope": grant.get("scope"),
                "expires_at": grant.get("expires_at")},
        }

    def get_evidence(self, workspace_id: str, actor: str, task_id: str,
                     grant_ref: str | None = None, cursor: int = 0,
                     limit: int = 20) -> dict:
        task, grant = self._authorize(workspace_id, actor, task_id, grant_ref, "evidence.read")
        return {
            "task_id": task_id, "context_ref": task.get("context_ref"),
            "state": task.get("state"), "version": task.get("version"),
            "focus": deepcopy(task.get("focus") or []),
            "evidence": [{"kind": "context_summary", "context_ref": task.get("context_ref"),
                          "focus_refs": task.get("focus_refs") or [],
                          "filters": deepcopy(task.get("filters") or {}),
                          "timezone": task.get("timezone")}],
            "cursor": cursor, "limit": limit, "next_cursor": None,
            "delegation": None if grant is None else {"grant_ref": grant.get("grant_ref")},
        }

    def submit_input(self, workspace_id: str, actor: str, task_id: str,
                     grant_ref: str | None, patch: dict) -> dict:
        task, grant = self._authorize(workspace_id, actor, task_id, grant_ref, "input.write")
        if not isinstance(patch, dict) or not patch:
            raise ValidationError("patch must be a non-empty object")
        row, version = self._ctx.load_versioned(TASK_INPUT_KIND, workspace_id, task_id) \
            if self._ctx.repo.get(TASK_INPUT_KIND, workspace_id, task_id) is not None \
            else ({"id": task_id, "workspace_id": workspace_id, "inputs": {}}, 0)
        merged = deepcopy(row.get("inputs") or {})
        merged.update(deepcopy(patch))
        row.update({"inputs": merged, "updated_at": self._ctx.clock(),
                    "updated_by": actor, "task_version": task.get("version")})
        with self._ctx.transaction():
            if version == 0:
                self._ctx.repo.put(TASK_INPUT_KIND, workspace_id, task_id, row)
            else:
                self._ctx.save_versioned(TASK_INPUT_KIND, row, version)
            self._ctx.audit_event(actor, workspace_id, "task.input", task_id,
                                  {"grant_ref": grant_ref, "fields": sorted(patch)})
        return {"task_id": task_id, "status": "input_saved", "inputs": merged,
                "updated_at": row["updated_at"]}

    def resume(self, workspace_id: str, actor: str, task_id: str,
               grant_ref: str | None, checkpoint_version: int,
               patch: dict | None = None) -> dict:
        task, grant = self._authorize(workspace_id, actor, task_id, grant_ref, "task.resume")
        if type(checkpoint_version) is not int:
            raise ValidationError("checkpoint_version must be an integer")
        current_version = int(task.get("version") or 0)
        if checkpoint_version != current_version:
            raise ConcurrencyConflictError(
                "checkpoint version conflict: read the latest task progress first")
        patch = patch or {}
        if not isinstance(patch, dict):
            raise ValidationError("patch must be an object")
        allowed = {"focus_refs", "selection", "filters", "timezone"}
        unknown = sorted(set(patch) - allowed)
        if unknown:
            raise ValidationError("resume patch has unknown fields: " + ", ".join(unknown))
        focus = patch.get("focus_refs", task.get("focus_refs") or [])
        selection = patch.get("selection")
        filters = deepcopy(task.get("filters") or {})
        if isinstance(patch.get("filters"), dict):
            filters.update(deepcopy(patch["filters"]))
        context = self._platform.context.resolve(
            workspace_id, actor, task_id, focus, filters,
            timezone=patch.get("timezone", task.get("timezone")), selection=selection,
            owner=task.get("owner"))
        return {"task_id": task_id, "step_id": context.get("context_ref"),
                "status": context.get("state"), "context_ref": context.get("context_ref"),
                "version": context.get("version"), "grant_ref": grant_ref,
                "patch_fields": sorted(patch)}


__all__ = ["TaskHandoffService", "handoff_contract", "SCOPE_LEVEL",
           "HANDOFF_SCHEMA", "GRANT_KIND"]
