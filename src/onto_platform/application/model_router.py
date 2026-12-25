"""Model registry and deterministic routing/fallback (M02.4)."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from ..errors import AccessDeniedError, NotFoundError, ValidationError
from .common import ApplicationContext
from .task_templates import TEMPLATE_BY_ID

MODEL_SCHEMA = "onto.model-route/1"
MODEL_KIND = "model_registry"
ROUTE_KIND = "model_route_record"
_ALLOWED_BUDGET = {"max_cost", "estimated_cost", "max_tokens", "estimated_tokens",
                   "requires_tools", "fallback_template", "template_id", "currency"}
_RAW_SECRET_KEYS = {"api_key", "secret", "token", "password", "authorization"}
_CREDENTIAL_PREFIXES = ("env:", "vault:", "secret:", "ref:")


def model_contract() -> dict:
    return {
        "schema": MODEL_SCHEMA,
        "route": "model.route(task_id, policy_ref, budget) -> mode, reason",
        "modes": ["model", "template", "manual"],
        "registry": "model id/provider/model/version/availability/tool support/context window/budget; credential_ref only",
        "credential": "only env:/vault:/secret:/ref: references; raw keys are rejected",
        "budget": sorted(_ALLOWED_BUDGET),
        "fallback": "model unavailable/over budget/format error/policy denial -> template or manual; never auto-send to another provider",
        "audit": "mode/reason/model metadata/budget keys only; no key or unauthorized detail",
        "permission": "settings.manage registers/availability; viewer may route",
        "errors": ["validation", "access_denied", "not_found"],
    }


def _safe_model(row: dict) -> dict:
    return {
        "id": row.get("id"), "provider": row.get("provider"), "model": row.get("model"),
        "version": row.get("version"), "available": bool(row.get("available", True)),
        "tool_support": bool(row.get("tool_support", False)),
        "context_window": int(row.get("context_window") or 0),
        "max_output_tokens": int(row.get("max_output_tokens") or 0),
        "cost_per_1k": float(row.get("cost_per_1k") or 0.0),
        "priority": int(row.get("priority") or 0),
        "credential_ref": row.get("credential_ref"),
        "updated_at": row.get("updated_at"),
    }


class ModelRouter:
    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return model_contract()

    def _check_credential(self, credential_ref: Any) -> str:
        if not isinstance(credential_ref, str) or not credential_ref.strip():
            raise ValidationError("credential_ref is required")
        ref = credential_ref.strip()
        if any(ch.isspace() for ch in ref) or not ref.startswith(_CREDENTIAL_PREFIXES):
            raise ValidationError(
                "credential_ref must be an env:/vault:/secret:/ref: reference, not a raw key")
        return ref

    def register(self, workspace_id: str, actor: str, model_id: str, provider: str,
                 model: str, *, version: str = "1", credential_ref: str,
                 available: bool = True, tool_support: bool = True,
                 context_window: int = 8192, max_output_tokens: int = 2048,
                 cost_per_1k: float = 0.0, priority: int = 0,
                 **extra: Any) -> dict:
        self._ctx.require_action(actor, workspace_id, "settings.manage")
        if extra:
            keys = sorted(extra)
            if _RAW_SECRET_KEYS & set(extra):
                raise ValidationError(
                    "raw secret fields are not accepted; use credential_ref")
            raise ValidationError(f"unknown model fields: {keys}")
        if not isinstance(model_id, str) or not model_id.strip():
            raise ValidationError("model_id is required")
        if not isinstance(provider, str) or not provider.strip():
            raise ValidationError("provider is required")
        if not isinstance(model, str) or not model.strip():
            raise ValidationError("model is required")
        ref = self._check_credential(credential_ref)
        try:
            cw = int(context_window)
            mo = int(max_output_tokens)
            cp = float(cost_per_1k)
            pri = int(priority)
        except (TypeError, ValueError):
            raise ValidationError("model numeric fields must be numbers") from None
        if cw <= 0 or mo <= 0 or mo > cw:
            raise ValidationError("context_window and max_output_tokens are inconsistent")
        if cp < 0:
            raise ValidationError("cost_per_1k must not be negative")
        previous = self._ctx.repo.get(MODEL_KIND, workspace_id, model_id.strip()) or {}
        row = {
            "id": model_id.strip(), "workspace_id": workspace_id,
            "provider": provider.strip(), "model": model.strip(),
            "version": str(version or previous.get("version") or "1"),
            "credential_ref": ref, "available": bool(available),
            "tool_support": bool(tool_support), "context_window": cw,
            "max_output_tokens": mo, "cost_per_1k": cp, "priority": pri,
            "created_at": previous.get("created_at") or self._ctx.clock(),
            "updated_at": self._ctx.clock(), "updated_by": actor,
        }
        with self._ctx.transaction():
            self._ctx.repo.put(MODEL_KIND, workspace_id, row["id"], row)
            self._ctx.audit_event(actor, workspace_id, "model.registered", row["id"],
                                  {"provider": row["provider"], "model": row["model"],
                                   "version": row["version"], "available": row["available"],
                                   "tool_support": row["tool_support"]})
        return _safe_model(row)

    def list_models(self, workspace_id: str, actor: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = self._ctx.repo.list(MODEL_KIND, workspace_id)
        return [_safe_model(row) for row in sorted(
            rows, key=lambda r: (-int(r.get("priority") or 0), str(r.get("id") or "")))]

    def get_model(self, workspace_id: str, actor: str, model_id: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(MODEL_KIND, workspace_id, model_id)
        if row is None:
            raise NotFoundError(f"model not found: {model_id!r}")
        return _safe_model(row)

    def set_availability(self, workspace_id: str, actor: str, model_id: str,
                         available: bool) -> dict:
        self._ctx.require_action(actor, workspace_id, "settings.manage")
        row = self._ctx.repo.get(MODEL_KIND, workspace_id, model_id)
        if row is None:
            raise NotFoundError(f"model not found: {model_id!r}")
        row.update({"available": bool(available), "updated_at": self._ctx.clock(),
                    "updated_by": actor})
        with self._ctx.transaction():
            self._ctx.repo.put(MODEL_KIND, workspace_id, model_id, row)
            self._ctx.audit_event(actor, workspace_id, "model.availability",
                                  model_id, {"available": bool(available)})
        return _safe_model(row)

    def _budget(self, budget: Any) -> dict:
        if budget is None:
            return {}
        if isinstance(budget, (int, float)) and not isinstance(budget, bool):
            return {"max_cost": float(budget)}
        if not isinstance(budget, dict):
            raise ValidationError("budget must be a number or object")
        unknown = sorted(set(budget) - _ALLOWED_BUDGET)
        if unknown:
            raise ValidationError(f"unknown budget fields: {unknown}")
        return deepcopy(budget)

    def _policy(self, workspace_id: str, actor: str, model: dict,
                policy_ref: str | None) -> dict:
        return self._platform.policy.check(
            workspace_id, actor, actor,
            {"type": "agent", "id": model.get("id"),
             "attributes": {"model_id": model.get("id"),
                            "provider": model.get("provider"),
                            "policy_ref": policy_ref}},
            "agent.run")

    def _eligible(self, workspace_id: str, actor: str, model: dict,
                  budget: dict, policy_ref: str | None) -> tuple[bool, str, dict]:
        if not model.get("available", True):
            return False, "model_unavailable", {}
        try:
            decision = self._policy(workspace_id, actor, model, policy_ref)
        except Exception:
            decision = {"allow": False, "constraints": {}}
        if not decision.get("allow"):
            return False, "outbound_policy_denied", decision.get("constraints") or {}
        needed = budget.get("estimated_tokens", budget.get("max_tokens"))
        try:
            if needed is not None and int(needed) > int(model.get("context_window") or 0):
                return False, "context_window_too_small", decision.get("constraints") or {}
        except (TypeError, ValueError):
            raise ValidationError("budget token values must be numbers") from None
        if budget.get("requires_tools") and not model.get("tool_support"):
            return False, "tools_not_supported", decision.get("constraints") or {}
        max_cost = budget.get("max_cost")
        if max_cost is not None:
            try:
                max_cost = float(max_cost)
            except (TypeError, ValueError):
                raise ValidationError("budget.max_cost must be a number") from None
            estimated = budget.get("estimated_cost")
            if estimated is not None:
                try:
                    estimated = float(estimated)
                except (TypeError, ValueError):
                    raise ValidationError("budget.estimated_cost must be a number") from None
            elif needed is not None:
                estimated = (float(needed) / 1000.0) * float(model.get("cost_per_1k") or 0)
            else:
                estimated = 0.0
            if estimated > max_cost:
                return False, "over_budget", decision.get("constraints") or {}
        return True, "model_available", decision.get("constraints") or {}

    def route(self, workspace_id: str, actor: str, task_id: str,
              policy_ref: str | None = None, budget: Any = None, *,
              template_id: str | None = None, failure: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValidationError("task_id is required")
        task_id = task_id.strip()
        budget = self._budget(budget)
        fallback_id = template_id or budget.get("fallback_template") or budget.get("template_id")
        fallback_id = str(fallback_id) if fallback_id else None
        if fallback_id and fallback_id not in TEMPLATE_BY_ID:
            raise ValidationError(f"unknown fallback template: {fallback_id!r}")
        previous = self._ctx.repo.get(ROUTE_KIND, workspace_id, task_id) or {}
        route_version = int(previous.get("route_version") or 0) + 1
        models = [row for row in self._ctx.repo.list(MODEL_KIND, workspace_id)]
        models.sort(key=lambda row: (-int(row.get("priority") or 0), str(row.get("id") or "")))
        selected = None
        reasons: list[str] = []
        constraints: dict = {}
        if failure and failure in ("format_error", "timeout", "offline", "transport"):
            reasons.append(str(failure))
        else:
            for model in models:
                ok, reason, decided = self._eligible(
                    workspace_id, actor, model, budget, policy_ref)
                if ok:
                    selected = model
                    constraints = decided
                    break
                reasons.append(reason)
        mode = "model" if selected is not None else (
            "template" if fallback_id else "manual")
        if selected is not None:
            reason = "model_available"
        elif failure and failure in ("format_error", "timeout", "offline", "transport"):
            reason = str(failure)
        elif not models:
            reason = "no_model_registered"
        elif any(r == "outbound_policy_denied" for r in reasons):
            reason = "outbound_policy_denied"
        elif any(r == "model_unavailable" for r in reasons):
            reason = "model_unavailable"
        elif any(r == "over_budget" for r in reasons):
            reason = "over_budget"
        elif any(r == "context_window_too_small" for r in reasons):
            reason = "context_window_too_small"
        elif any(r == "tools_not_supported" for r in reasons):
            reason = "tools_not_supported"
        else:
            reason = reasons[0] if reasons else "no_eligible_model"
        safe_model = _safe_model(selected) if selected else None
        fallback = None
        if mode != "model":
            fallback = {"kind": mode, "template_id": fallback_id,
                        "manual_entry": {"label": "转为手动", "route": "workbench",
                                         "deep_link": f"#/w/{workspace_id}/workbench"}}
        resumed = bool(previous.get("mode") not in (None, "model")
                       and mode == "model")
        record = {
            "id": task_id, "workspace_id": workspace_id, "task_id": task_id,
            "schema": MODEL_SCHEMA, "mode": mode, "reason": reason,
            "model": safe_model, "policy_ref": policy_ref,
            "budget": budget, "fallback": fallback,
            "constraints": constraints, "route_version": route_version,
            "resumed_from_checkpoint": resumed,
            "previous_mode": previous.get("mode"),
            "created_at": previous.get("created_at") or self._ctx.clock(),
            "updated_at": self._ctx.clock(), "actor": actor,
        }
        with self._ctx.transaction():
            self._ctx.repo.put(ROUTE_KIND, workspace_id, task_id, record)
            # Deliberately no credential_ref, raw budget values, keys or
            # authorization rows: route logs stay safe to export.
            self._ctx.audit_event(actor, workspace_id, "model.routed", task_id, {
                "mode": mode, "reason": reason,
                "model_id": safe_model.get("id") if safe_model else None,
                "model_version": safe_model.get("version") if safe_model else None,
                "policy_ref": policy_ref,
                "budget_keys": sorted(budget),
            })
        return {**record, "route_ref": f"modelroute:{workspace_id}:{task_id}:{route_version}"}


__all__ = ["ModelRouter", "model_contract", "MODEL_SCHEMA", "MODEL_KIND", "ROUTE_KIND"]
