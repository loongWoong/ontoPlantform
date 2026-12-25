"""Unified policy checks and effective authorization views (next-ai M09.1).

The PDP remains the decision point.  This facade resolves an explicit subject
reference only after checking the caller may inspect that subject, binds
tenant/workspace server-side, and returns a stable, read-only decision shape.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...domain.security.model import Resource
from ...errors import AccessDeniedError, ValidationError

POLICY_CHECK_SCHEMA = "onto.policy-check/1"


def policy_contract() -> dict:
    return {
        "schema": POLICY_CHECK_SCHEMA,
        "check": "policy.check(subject_ref, resource_ref, operation) -> decision, constraints, policy_version",
        "effective": "policy.effective(subject_ref) -> principal, roles, organization, workspace, actions, policy_version",
        "permission": "self, or security.read for another subject",
        "subject_ref": "user:<id>, service:<id>, agent:<id>@<caller>, or a bare user id",
        "resource_ref": "Type/Id or a mapping {type,id,attributes}; tenant/workspace are server-resolved",
        "fields": ["decision", "constraints", "policy_version", "policy_id"],
        "errors": ["validation (empty operation/resource or unknown subject kind)",
                   "access_denied (inspecting another subject without security.read)"],
        "default": "deny undeclared operations; policy unavailable also returns deny",
        "examples": [{"subject_ref": "user:bob", "resource_ref": "Vehicle/V001",
                      "operation": "object.read"}],
    }


def _parse_subject_ref(ref: Any) -> tuple[str, str]:
    if not isinstance(ref, str) or not ref.strip():
        raise ValidationError("subject_ref must be a non-empty string")
    text = ref.strip()
    if ":" in text:
        kind, value = text.split(":", 1)
    else:
        kind, value = "user", text
    kind = {"client": "service", "external": "service"}.get(kind, kind)
    if kind not in ("user", "service", "agent", "platform_admin"):
        raise ValidationError(f"unknown subject kind {kind!r}")
    if not value.strip():
        raise ValidationError("subject_ref identifier must not be empty")
    return kind, value.strip()


def _resource_ref(workspace_id: str, tenant_id: str, ref: Any,
                  attributes: dict | None = None) -> Resource:
    if isinstance(ref, Mapping):
        kind = str(ref.get("type") or ref.get("resource_type") or "").strip()
        ident = str(ref.get("id") or ref.get("resource_id") or "").strip()
        attrs = dict(ref.get("attributes") or {})
        attrs.update(attributes or {})
    elif isinstance(ref, str):
        text = ref.strip()
        if not text:
            raise ValidationError("resource_ref must not be empty")
        if text == "workspace":
            kind, ident = "workspace", workspace_id
        elif "/" in text:
            kind, ident = (piece.strip() for piece in text.split("/", 1))
        else:
            kind, ident = text, ""
        attrs = dict(attributes or {})
    else:
        raise ValidationError("resource_ref must be a string or mapping")
    if not kind:
        raise ValidationError("resource_ref must have a resource type")
    if kind == "workspace" and not ident:
        ident = workspace_id
    return Resource(type=kind, id=ident, tenant_id=tenant_id,
                    workspace_id=workspace_id, attributes=attrs)


def _subject_principal(service: Any, workspace_id: str, actor: str,
                       subject_ref: Any) -> tuple[Any, bool]:
    kind, value = _parse_subject_ref(subject_ref)
    if kind == "agent":
        agent_id, sep, caller = value.partition("@")
        caller = caller or actor
        principal = service.agent_principal(caller, workspace_id,
                                            agent_id=agent_id or "agent")
        self_subject = caller == actor
    elif kind == "service":
        principal = service.principal(value, workspace_id, kind="service")
        self_subject = value == actor
    elif kind == "platform_admin":
        principal = service.principal(value, workspace_id, kind="platform_admin")
        self_subject = value == actor
    else:
        principal = service.principal(value, workspace_id)
        self_subject = value == actor
    return principal, self_subject


def _constraints(decision: Any) -> dict:
    obligations = [item.to_dict() for item in (decision.obligations or ())]
    field_masks: list[dict] = []
    for item in obligations:
        if item.get("kind") == "field_mask":
            field_masks.extend(item.get("value", {}).get("fields") or [])
    return {
        "row_scope": dict(decision.scope) if decision.scope else None,
        "scope": dict(decision.scope) if decision.scope else None,
        "field_masks": field_masks,
        "obligations": obligations,
        "outbound": [item for item in obligations
                     if str(item.get("kind", "")).startswith(("outbound", "export", "send"))],
    }


class PolicyCheck:
    """Read-only view of the PDP for one explicit subject/resource/operation."""

    def __init__(self, ctx: Any, service: Any) -> None:
        self._ctx = ctx
        self._service = service

    def _authorize_subject_view(self, workspace_id: str, actor: str,
                                subject_ref: Any) -> tuple[Any, dict]:
        principal, self_subject = _subject_principal(
            self._service, workspace_id, actor, subject_ref)
        if not self_subject:
            # Evaluating somebody else's access is a security-console read.
            self._ctx.require_action(actor, workspace_id, "security.read")
        tenant = self._service.tenant_context(workspace_id)
        return principal, tenant.to_dict()

    def check(self, workspace_id: str, actor: str, subject_ref: str,
              resource_ref: Any, operation: str, *,
              attributes: dict | None = None) -> dict:
        if not isinstance(operation, str) or not operation.strip():
            raise ValidationError("operation is required")
        operation = operation.strip()
        principal, tenant_dict = self._authorize_subject_view(
            workspace_id, actor, subject_ref)
        tenant = self._service.tenant_context(workspace_id)
        resource = _resource_ref(workspace_id, tenant.tenant_id,
                                 resource_ref, attributes)
        try:
            policy = self._service.active_policy(workspace_id)
            decision = self._service.decision_for(
                principal, tenant, operation, resource, policy=policy,
                record=False, bind_context=False)
        except Exception as exc:  # policy engine missing or corrupt => DENY
            return {
                "schema": POLICY_CHECK_SCHEMA,
                "decision": {"allow": False, "effect": "deny",
                             "reason": "policy_unavailable"},
                "allow": False,
                "constraints": {"row_scope": None, "field_masks": [],
                                "obligations": [], "outbound": []},
                "policy_version": None, "policy_id": None,
                "subject": principal.to_dict(), "operation": operation,
                "error": f"policy_unavailable: {type(exc).__name__}",
            }
        constraints = _constraints(decision)
        return {
            "schema": POLICY_CHECK_SCHEMA,
            "decision": decision.to_dict(),
            "allow": bool(decision.allow),
            "constraints": constraints,
            "obligations": constraints["obligations"],
            "policy_version": decision.policy_version,
            "policy_id": decision.policy_id,
            "subject": principal.to_dict(),
            "resource": resource.to_dict(),
            "operation": operation,
            "policy_source": "published" if policy.id != "builtin" else "builtin",
        }

    def effective(self, workspace_id: str, actor: str, subject_ref: str) -> dict:
        principal, tenant = self._authorize_subject_view(
            workspace_id, actor, subject_ref)
        try:
            policy = self._service.active_policy(workspace_id)
        except Exception as exc:  # fail closed and expose no permissions
            return {
                "schema": POLICY_CHECK_SCHEMA, "subject": principal.to_dict(),
                "workspace": tenant, "roles": [], "actions": [],
                "organization": {}, "client": {"kind": principal.kind,
                                               "external": principal.kind in ("service", "agent")},
                "policy_version": None, "policy_id": None,
                "error": f"policy_unavailable: {type(exc).__name__}",
            }
        document = policy.document or {}
        direct_roles = set(principal.roles)
        graph: dict[str, tuple[str, ...]] = {}
        for role in document.get("roles") or []:
            if isinstance(role, Mapping) and isinstance(role.get("id"), str):
                graph[role["id"]] = tuple(role.get("inherits") or ())
        roles = set(direct_roles)
        pending = list(direct_roles)
        while pending:
            current = pending.pop()
            for inherited in graph.get(current, ()):
                if inherited not in roles:
                    roles.add(inherited)
                    pending.append(inherited)
        actions = []
        scopes_used: set[str] = set()
        for rule in document.get("actionPolicies") or []:
            if not isinstance(rule, Mapping):
                continue
            allow_roles = set(rule.get("allowRoles") or ())
            deny_roles = set(rule.get("denyRoles") or ())
            if not (allow_roles & roles) or (deny_roles & roles):
                continue
            scope_name = rule.get("scope")
            if scope_name:
                scopes_used.add(str(scope_name))
            conditional = bool(rule.get("conditions") or rule.get("obligations")
                               or rule.get("fieldMasks") or rule.get("relation"))
            actions.append({
                "action": rule.get("action"), "resource": rule.get("resource"),
                "decision": "conditional" if conditional else "allow",
                "scope": scope_name, "field_masks": rule.get("fieldMasks") or [],
                "conditions": rule.get("conditions"),
                "relation": rule.get("relation"),
                "description": rule.get("description", ""),
            })
        groups = []
        if principal.kind in ("user", "service"):
            try:
                groups = sorted(self._service._group_closure(
                    principal.id, workspace_id))
            except Exception:
                groups = []
        all_scopes = document.get("scopes") or {}
        return {
            "schema": POLICY_CHECK_SCHEMA,
            "subject": principal.to_dict(),
            "workspace": tenant,
            "roles": sorted(roles),
            "direct_roles": sorted(direct_roles),
            "groups": groups,
            "organization": {key: principal.attributes.get(key)
                             for key in ("org_unit", "org_path")
                             if principal.attributes.get(key) is not None},
            "client": {"kind": principal.kind,
                       "external": principal.kind in ("service", "agent"),
                       "on_behalf_of": principal.on_behalf_of},
            "actions": actions,
            "scopes": {name: all_scopes.get(name) for name in sorted(scopes_used)},
            "policy_version": policy.version, "policy_id": policy.id,
            "policy_source": "published" if policy.id != "builtin" else "builtin",
            "default": "deny",
        }


__all__ = ["PolicyCheck", "policy_contract", "POLICY_CHECK_SCHEMA"]
