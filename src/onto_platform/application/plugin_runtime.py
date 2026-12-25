"""Governed plugin execution: allowlists, scoped payload, budgets, quota and redacted audit (M09.3)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from copy import deepcopy
from datetime import datetime, timezone
import fnmatch
import hashlib
import json
import time
from urllib.parse import urlsplit, urlunsplit

from ..errors import AccessDeniedError, NotFoundError, ValidationError
from .common import ApplicationContext

PLUGIN_SCHEMA = "onto.plugin-runtime/1"
PLUGIN_KIND = "governance_plugin"
QUOTA_KIND = "plugin_quota"
RUN_KIND = "plugin_run"

BUDGET_DEFAULTS = {
    "max_tool_calls": 5, "max_rows": 100, "max_output_bytes": 100_000,
    "timeout_ms": 1000, "max_network_calls": 0, "max_network_bytes": 0,
    "max_tokens": 0, "max_cost": 0.0,
}
USAGE_TO_BUDGET = {
    "tool_calls": "max_tool_calls", "rows": "max_rows",
    "output_bytes": "max_output_bytes", "network_calls": "max_network_calls",
    "network_bytes": "max_network_bytes", "tokens": "max_tokens",
    "cost": "max_cost",
}


def plugin_runtime_contract() -> dict:
    return {
        "schema": PLUGIN_SCHEMA,
        "register": "plugin.register(plugin_version, allowed_tools, allowed_data_categories, allowed_columns, allowed_network_targets, limits, quota_limit, exit_policy, output_schema, isolation, handler_key)",
        "run": "plugin.run(plugin_version, scoped_input, budget) -> output_ref, usage",
        "scoped_input": "columns/rows/tools/network_targets/data_categories/params; rows are cropped to allowed_columns and max_rows before handler",
        "denial": "declared or runtime requests outside tool/data-category/column/network allowlists raise AccessDeniedError with audit record",
        "budgets": ["max_tool_calls", "max_rows", "max_output_bytes", "timeout_ms", "max_network_calls", "max_network_bytes", "max_tokens", "max_cost"],
        "limits": "caller budget is clamped to plugin limits; quota reservation released in finally for success/timeout/budget/denial",
        "output": "JSON + output_schema type checks and outbound target/category checks; invalid output rejected",
        "audit": "only input digest/counts/usage/refs, no raw rows, secrets or credentials",
        "isolation": "enforced allowlist + scoped adapter; enforced=false forbids execution",
        "permission": "editor register/run; viewer list/get/quota",
    }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def _safe_target(target: str) -> str:
    try:
        parts = urlsplit(str(target))
        if parts.scheme and parts.netloc:
            host = parts.hostname or parts.netloc
            return urlunsplit((parts.scheme, host, parts.path, "", ""))
    except Exception:
        pass
    return "<target>"


class _PluginDenied(Exception):
    def __init__(self, kind: str, target: str = "") -> None:
        super().__init__(kind)
        self.kind = kind
        self.target = str(target or "")


class _BudgetExceeded(Exception):
    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


class _PluginTimeout(Exception):
    pass


class PluginContext:
    def __init__(self, allowed: dict, budget: dict, usage: dict, deadline: float) -> None:
        self._allowed = allowed
        self._budget = budget
        self._usage = usage
        self._deadline = deadline

    @property
    def usage(self) -> dict:
        return deepcopy(self._usage)

    def remaining_ms(self) -> int:
        return max(0, int((self._deadline - time.monotonic()) * 1000))

    def check_deadline(self) -> None:
        if time.monotonic() > self._deadline:
            raise _PluginTimeout

    def consume(self, key: str, amount=1) -> None:
        if key not in USAGE_TO_BUDGET:
            raise ValidationError(f"unknown usage key {key!r}")
        if key == "rows":
            raise ValidationError("rows usage is controlled by scoped input")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount < 0:
            raise ValidationError("usage amount must be a non-negative number")
        limit = self._budget.get(USAGE_TO_BUDGET[key])
        new = float(self._usage.get(key) or 0) + float(amount)
        if new > float(limit or 0):
            raise _BudgetExceeded(key)
        self._usage[key] = int(new) if key != "cost" else new

    def request_tool(self, name: str) -> None:
        if name not in self._allowed["tools"]:
            raise _PluginDenied("tool", name)
        self.consume("tool_calls", 1)

    def request_network(self, target: str, byte_count=0) -> None:
        if not any(fnmatch.fnmatch(str(target), pattern)
                   for pattern in self._allowed["network_targets"]):
            raise _PluginDenied("network_target", target)
        if isinstance(byte_count, bool) or not isinstance(byte_count, (int, float)) or byte_count < 0:
            raise ValidationError("network byte_count must be non-negative")
        self.consume("network_calls", 1)
        if byte_count:
            self.consume("network_bytes", byte_count)

    def request_columns(self, names) -> None:
        for name in names or []:
            if name not in self._allowed["columns"]:
                raise _PluginDenied("column", name)


def _normalize_list(value, name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise ValidationError(f"{name} must be a list of non-empty strings")
    return list(dict.fromkeys(value))


def _normalize_number(value, name: str, *, integer=False, allow_zero=True):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise ValidationError(f"{name} must be a non-negative number")
    if integer and int(value) != value:
        raise ValidationError(f"{name} must be an integer")
    if not allow_zero and value == 0:
        raise ValidationError(f"{name} must be positive")
    return int(value) if integer else float(value) if isinstance(value, float) else int(value)


class PluginRuntimeService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform
        self._handlers: dict[str, object] = {}

    def describe(self) -> dict:
        return plugin_runtime_contract()

    def register_handler(self, key: str, handler) -> None:
        if not key or not callable(getattr(handler, "run", None)) and not callable(handler):
            raise ValidationError("plugin handler must be callable or expose run(context,payload)")
        self._handlers[str(key)] = handler

    def register(self, workspace_id: str, actor: str, plugin_version: str, *,
                 name: str = "", description: str = "", handler_key: str = "",
                 allowed_tools=None, allowed_data_categories=None,
                 allowed_columns=None, allowed_network_targets=None,
                 limits: dict | None = None, quota_limit: int = 1,
                 exit_policy: str = "terminate", output_schema: dict | None = None,
                 isolation: dict | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(plugin_version, str) or not plugin_version.strip():
            raise ValidationError("plugin_version is required")
        plugin_version = plugin_version.strip()
        if self._ctx.repo.get(PLUGIN_KIND, workspace_id, plugin_version) is not None:
            raise ValidationError(f"plugin version already registered: {plugin_version!r}")
        normalized_limits = dict(BUDGET_DEFAULTS)
        for key, value in (limits or {}).items():
            if key not in BUDGET_DEFAULTS:
                raise ValidationError(f"unknown plugin limit {key!r}")
            integer = key not in ("max_cost",)
            normalized_limits[key] = _normalize_number(value, f"limits.{key}", integer=integer)
        if type(quota_limit) is not int or quota_limit <= 0:
            raise ValidationError("quota_limit must be a positive integer")
        if exit_policy not in ("terminate", "kill", "stop"):
            raise ValidationError("exit_policy must be terminate/kill/stop")
        isolation = deepcopy(isolation or {"mode": "scoped_handler", "enforced": True})
        row = {"id": plugin_version, "plugin_version": plugin_version,
               "plugin_ref": plugin_version, "workspace_id": workspace_id,
               "schema": PLUGIN_SCHEMA, "name": name or plugin_version,
               "description": str(description or ""), "handler_key": str(handler_key or ""),
               "allowed_tools": _normalize_list(allowed_tools, "allowed_tools"),
               "allowed_data_categories": _normalize_list(
                   allowed_data_categories, "allowed_data_categories"),
               "allowed_columns": _normalize_list(allowed_columns, "allowed_columns"),
               "allowed_network_targets": _normalize_list(
                   allowed_network_targets, "allowed_network_targets"),
               "limits": normalized_limits, "quota_limit": int(quota_limit),
               "exit_policy": exit_policy,
               "output_schema": deepcopy(output_schema or {}),
               "isolation": isolation,
               "created_at": self._ctx.clock(), "created_by": actor}
        row["plugin_digest"] = _digest({k: row.get(k) for k in
            ("plugin_version", "allowed_tools", "allowed_data_categories",
             "allowed_columns", "allowed_network_targets", "limits",
             "quota_limit", "output_schema", "isolation")})
        self._ctx.repo.put(PLUGIN_KIND, workspace_id, plugin_version, row)
        return row

    def get(self, workspace_id: str, actor: str, plugin_version: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(PLUGIN_KIND, workspace_id, plugin_version)
        if row is None:
            raise NotFoundError(f"plugin not found: {plugin_version!r}")
        return row

    def list(self, workspace_id: str, actor: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        return self._ctx.repo.list(PLUGIN_KIND, workspace_id)

    def _quota(self, workspace_id: str, plugin_version: str) -> dict:
        row = self._ctx.repo.get(QUOTA_KIND, workspace_id, plugin_version)
        return row or {"id": plugin_version, "plugin_version": plugin_version,
                       "workspace_id": workspace_id, "in_use": 0,
                       "total_runs": 0, "released": 0, "timed_out": 0}

    def get_quota(self, workspace_id: str, actor: str, plugin_version: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        plugin = self.get(workspace_id, actor, plugin_version)
        row = deepcopy(self._quota(workspace_id, plugin_version))
        row["quota_limit"] = plugin["quota_limit"]
        row["available"] = max(0, plugin["quota_limit"] - int(row.get("in_use") or 0))
        return row

    def _reserve(self, workspace_id: str, plugin: dict) -> tuple[bool, dict]:
        quota = deepcopy(self._quota(workspace_id, plugin["plugin_version"]))
        if int(quota.get("in_use") or 0) >= int(plugin.get("quota_limit") or 1):
            return False, quota
        quota["in_use"] = int(quota.get("in_use") or 0) + 1
        quota["total_runs"] = int(quota.get("total_runs") or 0) + 1
        quota["reserved_at"] = self._ctx.clock()
        self._ctx.repo.put(QUOTA_KIND, workspace_id, plugin["plugin_version"], quota)
        return True, quota

    def _release(self, workspace_id: str, plugin_version: str, reason: str) -> dict:
        quota = deepcopy(self._quota(workspace_id, plugin_version))
        quota["in_use"] = max(0, int(quota.get("in_use") or 0) - 1)
        quota["released"] = int(quota.get("released") or 0) + 1
        quota["last_release_reason"] = reason
        quota["released_at"] = self._ctx.clock()
        if reason == "timeout":
            quota["timed_out"] = int(quota.get("timed_out") or 0) + 1
        self._ctx.repo.put(QUOTA_KIND, workspace_id, plugin_version, quota)
        return quota

    def _budget(self, plugin: dict, requested) -> dict:
        requested = requested or {}
        if not isinstance(requested, dict):
            raise ValidationError("budget must be an object")
        unknown = set(requested) - set(BUDGET_DEFAULTS)
        if unknown:
            raise ValidationError(f"unknown budget fields: {sorted(unknown)}")
        budget = {}
        for key, default in plugin.get("limits", BUDGET_DEFAULTS).items():
            value = requested.get(key, default)
            integer = key != "max_cost"
            value = _normalize_number(value, f"budget.{key}", integer=integer)
            limit = float(default or 0)
            if value > limit:
                value = default
            budget[key] = value
        return budget

    def _handler(self, plugin: dict):
        key = str(plugin.get("handler_key") or plugin.get("plugin_version"))
        handler = self._handlers.get(key)
        if handler is None:
            raise ValidationError(f"plugin handler not registered: {key!r}")
        return handler

    @staticmethod
    def _call_handler(handler, context, payload):
        method = getattr(handler, "run", None)
        if callable(method):
            return method(context, payload)
        return handler(context, payload)

    def _run_record(self, workspace_id: str, output_ref: str, plugin_version: str,
                    actor: str, status: str, usage: dict, *, output=None,
                    error: str = "", input_digest: str = "", summary: dict | None = None) -> dict:
        row = {"id": output_ref, "output_ref": output_ref,
               "schema": PLUGIN_SCHEMA, "workspace_id": workspace_id,
               "plugin_version": plugin_version, "actor": actor,
               "status": status, "output": deepcopy(output),
               "error": error, "usage": deepcopy(usage),
               "input_digest": input_digest,
               "safe_summary": deepcopy(summary or {}),
               "created_at": self._ctx.clock()}
        self._ctx.repo.put(RUN_KIND, workspace_id, output_ref, row)
        return row

    def _validate_output(self, plugin: dict, output, context: PluginContext) -> dict:
        schema = plugin.get("output_schema") or {}
        if schema and not isinstance(output, dict):
            return {"ok": False, "code": "output_schema_mismatch",
                    "message": "plugin output must be an object for output_schema"}
        for key, spec in schema.items():
            spec = spec if isinstance(spec, dict) else {"type": str(spec)}
            if spec.get("required", True) and key not in (output or {}):
                return {"ok": False, "code": "output_field_missing",
                        "message": f"output field {key!r} is required"}
            if key in (output or {}):
                kind = spec.get("type")
                value = output[key]
                checks = {"string": isinstance(value, str),
                          "integer": type(value) is int,
                          "number": type(value) in (int, float),
                          "boolean": type(value) is bool,
                          "object": isinstance(value, dict),
                          "array": isinstance(value, list)}
                if kind in checks and not checks[kind]:
                    return {"ok": False, "code": "output_type_mismatch",
                            "message": f"output field {key!r} has wrong type"}
        try:
            encoded = json.dumps(output, ensure_ascii=False, default=str)
        except Exception:
            return {"ok": False, "code": "output_not_json",
                    "message": "plugin output is not JSON serializable"}
        output_bytes = len(encoded.encode("utf-8"))
        if output_bytes > int(context._budget.get("max_output_bytes") or 0):
            return {"ok": False, "code": "output_too_large",
                    "message": "plugin output exceeds max_output_bytes"}
        if isinstance(output, dict):
            targets = output.get("network_targets") or output.get("outbound_targets") or []
            for target in targets:
                if not any(fnmatch.fnmatch(str(target), pattern)
                           for pattern in plugin.get("allowed_network_targets") or []):
                    return {"ok": False, "code": "outbound_target_denied",
                            "message": "plugin output targets an unauthorized network destination"}
            cats = output.get("data_categories") or []
            for cat in cats:
                if cat not in (plugin.get("allowed_data_categories") or []):
                    return {"ok": False, "code": "outbound_category_denied",
                            "message": "plugin output includes an unauthorized data category"}
        context._usage["output_bytes"] = int(context._usage.get("output_bytes") or 0) + output_bytes
        return {"ok": True, "output_bytes": output_bytes}

    def run(self, workspace_id: str, actor: str, plugin_version: str,
            scoped_input: dict, budget: dict | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        plugin = self.get(workspace_id, actor, plugin_version)
        isolation = plugin.get("isolation") or {}
        if not isolation.get("enforced"):
            raise ValidationError("plugin isolation is not enforceable; run denied")
        if not isinstance(scoped_input, dict):
            raise ValidationError("scoped_input must be an object")
        normalized_budget = self._budget(plugin, budget)
        output_ref = "plugin_output_" + self._ctx.id_factory()
        started = time.monotonic()
        deadline = started + float(normalized_budget["timeout_ms"]) / 1000.0
        input_digest = _digest(scoped_input)
        allowed = {"tools": set(plugin.get("allowed_tools") or []),
                   "data_categories": set(plugin.get("allowed_data_categories") or []),
                   "columns": set(plugin.get("allowed_columns") or []),
                   "network_targets": list(plugin.get("allowed_network_targets") or [])}
        usage = {"tool_calls": 0, "network_calls": 0, "network_bytes": 0,
                 "tokens": 0, "cost": 0.0, "rows": 0, "output_bytes": 0,
                 "cropped_columns": 0}
        summary = {"requested_tools": 0, "requested_network_targets": 0,
                   "rows_in": 0, "rows_out": 0, "cropped_columns": 0,
                   "input_digest": input_digest,
                   "plugin_digest": plugin.get("plugin_digest")}
        reserved, quota = self._reserve(workspace_id, plugin)
        if not reserved:
            return {"output_ref": output_ref, "status": "quota_exhausted",
                    "output": None, "usage": {"budget": normalized_budget,
                    "elapsed_ms": 0, "quota_available": 0, "quota_released": False},
                    "error": "plugin quota exhausted", "quota": quota}
        status = "failed"
        output = None
        error = ""
        denial = None
        quota_after = quota
        try:
            try:
                requested_columns = scoped_input.get("columns") or scoped_input.get("requested_columns") or []
                requested_tools = scoped_input.get("tools") or []
                requested_targets = scoped_input.get("network_targets") or []
                requested_categories = scoped_input.get("data_categories") or []
                for kind, values, allowed_values in (
                        ("column", requested_columns, allowed["columns"]),
                        ("tool", requested_tools, allowed["tools"]),
                        ("data_category", requested_categories, allowed["data_categories"])):
                    for value in values or []:
                        if value not in allowed_values:
                            raise _PluginDenied(kind, value)
                for target in requested_targets or []:
                    if not any(fnmatch.fnmatch(str(target), pattern)
                               for pattern in allowed["network_targets"]):
                        raise _PluginDenied("network_target", target)
                summary["requested_tools"] = len(requested_tools or [])
                summary["requested_network_targets"] = len(requested_targets or [])
                rows_raw = scoped_input.get("rows") or []
                if not isinstance(rows_raw, list) or any(not isinstance(row, dict) for row in rows_raw):
                    raise ValidationError("scoped_input.rows must be a list of objects")
                summary["rows_in"] = len(rows_raw)
                max_rows = int(normalized_budget["max_rows"])
                cropped_columns = set()
                rows = []
                for row in rows_raw[:max_rows]:
                    kept = {}
                    for key, value in row.items():
                        if key in allowed["columns"]:
                            kept[key] = deepcopy(value)
                        else:
                            cropped_columns.add(str(key))
                    rows.append(kept)
                summary["rows_out"] = len(rows)
                summary["rows_truncated"] = max(0, len(rows_raw) - max_rows)
                summary["cropped_columns"] = len(cropped_columns)
                usage["rows"] = len(rows)
                usage["cropped_columns"] = len(cropped_columns)
                if usage["rows"] > int(normalized_budget["max_rows"]):
                    raise _BudgetExceeded("rows")
                payload = {"rows": rows,
                           "columns": [c for c in requested_columns or [] if c in allowed["columns"]],
                           "tools": [t for t in requested_tools or [] if t in allowed["tools"]],
                           "network_targets": list(requested_targets or []),
                           "data_categories": list(requested_categories or []),
                           "params": deepcopy(scoped_input.get("params") or {})}
                context = PluginContext(allowed, normalized_budget, usage, deadline)
                handler = self._handler(plugin)
                pool = ThreadPoolExecutor(max_workers=1)
                try:
                    future = pool.submit(self._call_handler, handler, context, deepcopy(payload))
                    try:
                        result = future.result(timeout=float(normalized_budget["timeout_ms"]) / 1000.0)
                    except FutureTimeout:
                        future.cancel()
                        raise _PluginTimeout from None
                finally:
                    pool.shutdown(wait=False, cancel_futures=True)
                if isinstance(result, dict) and ("output" in result or "usage" in result):
                    output = deepcopy(result.get("output"))
                    extra_usage = result.get("usage") or {}
                    if not isinstance(extra_usage, dict):
                        raise ValidationError("handler usage must be an object")
                    for key, amount in extra_usage.items():
                        if key == "rows":
                            continue
                        context.consume(key, amount)
                else:
                    output = deepcopy(result)
                usage.update(context.usage)
                checked = self._validate_output(plugin, output, context)
                usage.update(context.usage)
                if not checked["ok"]:
                    status = "output_rejected"
                    error = f"{checked['code']}: {checked['message']}"
                    output = None
                else:
                    status = "succeeded"
            except _PluginTimeout:
                status = "timeout"
                error = "plugin execution timed out"
                output = None
            except _BudgetExceeded as exc:
                status = "budget_exceeded"
                error = f"budget exceeded: {exc.key}"
                output = None
            except _PluginDenied as exc:
                status = "denied"
                denial = exc
                error = f"unauthorized plugin request: {exc.kind}"
                output = None
            except ValidationError:
                raise
            except Exception as exc:
                status = "failed"
                error = f"plugin execution failed: {type(exc).__name__}"
                output = None
        finally:
            quota_after = self._release(workspace_id, plugin["plugin_version"], status)
        result_payload = self._return_run(
            workspace_id, output_ref, plugin_version, actor, status, usage,
            normalized_budget, started, summary, output=output, error=error,
            input_digest=input_digest, quota_after=quota_after)
        if denial is not None:
            self._ctx.audit_event(actor, workspace_id, "plugin.denied", output_ref,
                                  {"plugin_version": plugin_version, "kind": denial.kind,
                                   "input_digest": input_digest,
                                   "target_digest": _digest(denial.target)})
            raise AccessDeniedError(
                f"plugin request denied for {denial.kind!r}; run {output_ref}") from None
        return result_payload

    def _return_run(self, workspace_id: str, output_ref: str, plugin_version: str,
                    actor: str, status: str, usage: dict, budget: dict,
                    started: float, summary: dict, *, output=None, error: str = "",
                    input_digest: str = "", quota_after: dict | None = None) -> dict:
        elapsed = round((time.monotonic() - started) * 1000, 2)
        normalized_usage = deepcopy(usage)
        normalized_usage.update({
            "budget": deepcopy(budget), "elapsed_ms": elapsed,
            "timed_out": status == "timeout", "quota_released": True,
            "remaining": {
                "tool_calls": max(0, int(budget["max_tool_calls"]) - int(usage.get("tool_calls") or 0)),
                "network_calls": max(0, int(budget["max_network_calls"]) - int(usage.get("network_calls") or 0)),
                "tokens": max(0, int(budget.get("max_tokens") or 0) - int(usage.get("tokens") or 0)),
                "cost": max(0.0, float(budget.get("max_cost") or 0) - float(usage.get("cost") or 0)),
            },
        })
        self._run_record(workspace_id, output_ref, plugin_version, actor, status,
                         normalized_usage, output=output, error=error,
                         input_digest=input_digest, summary=summary)
        result_payload = {"output_ref": output_ref, "status": status,
                          "output": deepcopy(output), "usage": normalized_usage,
                          "error": error, "plugin_version": plugin_version,
                          "safe_summary": deepcopy(summary),
                          "quota_released": True, "quota": deepcopy(quota_after or {})}
        self._ctx.audit_event(actor, workspace_id, "plugin.run", output_ref,
                              {"plugin_version": plugin_version, "status": status,
                               "input_digest": input_digest,
                               "counts": {k: normalized_usage.get(k) for k in
                                          ("tool_calls", "network_calls", "rows", "tokens")},
                               "cropped_columns": int(normalized_usage.get("cropped_columns") or 0),
                               "output_bytes": int(normalized_usage.get("output_bytes") or 0)})
        return result_payload

    def get_output(self, workspace_id: str, actor: str, output_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(RUN_KIND, workspace_id, output_ref)
        if row is None:
            raise NotFoundError(f"plugin output not found: {output_ref!r}")
        return row

    def list_runs(self, workspace_id: str, actor: str,
                  plugin_version: str | None = None) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = self._ctx.repo.list(RUN_KIND, workspace_id)
        if plugin_version is not None:
            rows = [row for row in rows if row.get("plugin_version") == plugin_version]
        return rows


__all__ = ["PluginRuntimeService", "PluginContext", "plugin_runtime_contract",
           "PLUGIN_SCHEMA", "PLUGIN_KIND", "QUOTA_KIND", "RUN_KIND", "BUDGET_DEFAULTS"]
