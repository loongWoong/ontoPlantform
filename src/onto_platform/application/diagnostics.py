"""G02 workspace fault-finding view.

One read-only endpoint combines existing audit/query/rule/execution/run
records: query latency, source requests, rule work, failed actions and data
freshness.  It never executes a query or changes a record.
"""

from __future__ import annotations

import math
from typing import Any

from .common import ApplicationContext


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _percentile(values: list[float], ratio: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(ratio * len(ordered)) - 1))
    return round(ordered[index], 2)


def _latency(values: list[float]) -> dict:
    return {
        "samples": len(values),
        "avg_ms": round(sum(values) / len(values), 2) if values else None,
        "max_ms": round(max(values), 2) if values else None,
        "p95_ms": _percentile(values, 0.95),
    }


def _error_text(record: dict) -> str:
    result = record.get("result") or {}
    return str(result.get("error") or record.get("error") or "")


class WorkspaceDiagnostics:
    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def __call__(self, workspace_id: str, actor: str,
                 window_seconds: int | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        return self.collect(workspace_id, window_seconds=window_seconds)

    def collect(self, workspace_id: str,
                window_seconds: int | None = None) -> dict:
        ctx = self._ctx
        from .slo import (DEFAULT_WINDOW_SECONDS, _now, _parse_ts,
                          _validate_window, _within)

        window = (DEFAULT_WINDOW_SECONDS if window_seconds is None
                  else _validate_window(window_seconds))
        now = _now(ctx)
        audits = ctx.audit.list(workspace_id)
        recent = [entry for entry in audits
                  if _within(entry.get("ts"), now, window)]
        applications = {row.get("id"): row.get("name") or row.get("id")
                        for row in ctx.repo.list("application", workspace_id)}
        datasources = {row.get("id"): row.get("name") or row.get("id")
                       for row in ctx.repo.list("datasource", workspace_id)}

        query_events = [entry for entry in recent
                        if entry.get("action") == "query.external"]
        query_failures: list[dict] = []
        source_requests: list[dict] = []
        query_latencies: list[float] = []
        timeouts: list[dict] = []
        for entry in query_events:
            detail = entry.get("detail") or {}
            steps = detail.get("steps") or []
            duration = _number(detail.get("duration_ms"))
            if duration is None:
                step_ms = [_number(step.get("elapsed_ms")) for step in steps]
                steps_total = sum(item for item in step_ms if item is not None)
                duration = steps_total if any(item is not None for item in step_ms) else None
            if duration is not None:
                query_latencies.append(duration)
            alias = detail.get("alias") or ""
            app_id = str(entry.get("target") or "")
            common_failure = {
                "ts": entry.get("ts"), "actor": entry.get("actor"),
                "application_id": app_id,
                "application_name": applications.get(app_id, app_id),
                "alias": alias, "error_code": detail.get("error_code"),
                "error_type": detail.get("error_type"),
                "retryable": detail.get("retryable"),
                "duration_ms": duration,
                "revision": detail.get("revision"),
                "trace_id": detail.get("trace_id"),
                "failure_step": detail.get("failure_step"),
            }
            if detail.get("status") != "ok":
                query_failures.append(common_failure)
                if detail.get("error_code") == "query_source_timeout":
                    timeouts.append({
                        **common_failure,
                        "diagnosis": (
                            "源端读取超时" if detail.get("failure_step")
                            else "查询在源端读取阶段超时"),
                    })
                continue
            for step in steps:
                source_requests.append({
                    "ts": entry.get("ts"), "trace_id": detail.get("trace_id"),
                    "application_id": app_id,
                    "application_name": applications.get(app_id, app_id),
                    "alias": alias,
                    "path": step.get("path") or [],
                    "object_type": step.get("object_type"),
                    "source_id": step.get("source_id"),
                    "source_name": step.get("source_name")
                        or datasources.get(step.get("source_id"), ""),
                    "kind": step.get("kind"),
                    "asset": step.get("asset"),
                    "operation": step.get("operation"),
                    "rows": step.get("rows"),
                    "elapsed_ms": step.get("elapsed_ms"),
                    "read_at": step.get("read_at"),
                    "cache_hit": bool(step.get("cache_hit")),
                    "truncated": bool(step.get("truncated")),
                })
        query_failures.sort(key=lambda item: str(item.get("ts") or ""), reverse=True)
        timeouts.sort(key=lambda item: str(item.get("ts") or ""), reverse=True)
        source_requests.sort(key=lambda item: str(item.get("ts") or ""), reverse=True)

        rule_events = [entry for entry in recent
                       if entry.get("action") == "rule.evaluate"]
        rule_latencies = [
            _number((entry.get("detail") or {}).get("duration_ms"))
            for entry in rule_events
        ]
        rule_values = [value for value in rule_latencies if value is not None]
        rules = {
            "total": len(rule_events),
            "evaluated_objects": sum(
                int((entry.get("detail") or {}).get("evaluated_objects") or 0)
                for entry in rule_events),
            "evaluated_rules": sum(
                int((entry.get("detail") or {}).get("evaluated_rules") or 0)
                for entry in rule_events),
            "violations": sum(
                int((entry.get("detail") or {}).get("violations") or 0)
                for entry in rule_events),
            "latency": _latency(rule_values),
            "latest": (
                {"ts": rule_events[-1].get("ts"),
                 "target": rule_events[-1].get("target"),
                 "detail": rule_events[-1].get("detail")}
                if rule_events else None),
        }

        executions = [
            row for row in ctx.repo.list("execution", workspace_id)
            if _within(row.get("finished_at") or row.get("updated_at")
                       or row.get("created_at"), now, window)
        ]
        execution_status = {"succeeded": 0, "failed": 0, "refused": 0,
                            "unknown": 0, "other": 0}
        action_latencies: list[float] = []
        action_failures: list[dict] = []
        for record in executions:
            status = str(record.get("status") or "")
            execution_status[status if status in execution_status else "other"] += 1
            started = _parse_ts(record.get("started_at"))
            finished = _parse_ts(record.get("finished_at"))
            duration = (round(max(0.0, (finished - started).total_seconds() * 1000), 2)
                        if started and finished else None)
            if duration is not None:
                action_latencies.append(duration)
            if status not in {"failed", "refused", "unknown"}:
                continue
            result = record.get("result") or {}
            action_failures.append({
                "execution_id": record.get("execution_id"),
                "record_id": record.get("id"),
                "function": record.get("function"),
                "target": record.get("target"),
                "actor": record.get("actor"),
                "status": status,
                "attempt": record.get("attempt"),
                "started_at": record.get("started_at"),
                "finished_at": record.get("finished_at"),
                "duration_ms": duration,
                "error": _error_text(record),
                "retryable": result.get("retryable"),
            })
        action_failures.sort(
            key=lambda item: str(item.get("finished_at") or item.get("started_at") or ""),
            reverse=True)
        actions = {
            "total": len(executions),
            "statuses": execution_status,
            "latency": _latency(action_latencies),
            "failures": action_failures[:20],
            "failure_count": len(action_failures),
        }

        projections = ctx.repo.list("projection", workspace_id)
        runs = ctx.repo.list("projection_run", workspace_id)
        freshness: list[dict] = []
        for projection in projections:
            own = [run for run in runs
                   if run.get("projection_id") == projection.get("id")]
            latest = max(own, key=lambda run: str(
                run.get("finished_at") or run.get("started_at") or ""),
                default=None)
            last_ok = max(
                [run for run in own if run.get("status") == "succeeded"],
                key=lambda run: str(run.get("finished_at") or run.get("started_at") or ""),
                default=None)
            finished = None
            if latest is not None:
                finished = _parse_ts(latest.get("finished_at")
                                     or latest.get("started_at"))
            age = round(max(0.0, (now - finished).total_seconds()), 1) if finished else None
            freshness.append({
                "projection_id": projection.get("id"),
                "projection_name": projection.get("name") or projection.get("id"),
                "datasource_id": projection.get("datasource_id"),
                "datasource_name": datasources.get(projection.get("datasource_id"),
                                                    projection.get("datasource_id")),
                "last_run_id": latest.get("id") if latest else None,
                "last_status": latest.get("status") if latest else "never_run",
                "last_finished_at": latest.get("finished_at") if latest else None,
                "last_success_at": last_ok.get("finished_at") if last_ok else None,
                "age_seconds": age,
                "stale": bool(age is not None and age > 3600),
                "reason": (
                    "从未运行" if latest is None
                    else "最近一次不是成功状态" if latest.get("status") != "succeeded"
                    else ""),
            })
        latest_external = None
        for entry in query_events:
            detail = entry.get("detail") or {}
            meta = detail.get("consistency_detail") or {}
            if meta.get("latest_read_at") and (
                    latest_external is None
                    or str(meta["latest_read_at"]) > str(latest_external)):
                latest_external = meta["latest_read_at"]
        freshness.sort(key=lambda item: (item["age_seconds"] is None,
                                         -(item["age_seconds"] or 0)))

        return {
            "workspace_id": workspace_id,
            "generated_at": ctx.clock(),
            "window_seconds": window,
            "query": {
                "total": len(query_events),
                "failed": len(query_failures),
                "latency": _latency(query_latencies),
                "source_requests": source_requests[:50],
                "source_request_count": len(source_requests),
                "recent_failures": query_failures[:20],
                "timeout_count": len(timeouts),
                "latest_timeout": timeouts[0] if timeouts else None,
            },
            "rules": rules,
            "actions": actions,
            "data_freshness": {
                "projections": freshness,
                "latest_external_read_at": latest_external,
                "latest_change_seq": _last_change_seq(ctx, workspace_id),
            },
            "drill": {
                "timeout": timeouts[0] if timeouts else None,
                "guidance": ("超时失败记录包含 error_code、失败步骤 source/asset/path "
                             "与 duration_ms；可据此定位到具体源端读取环节。"),
            },
        }


def _last_change_seq(ctx: ApplicationContext, workspace_id: str) -> int:
    try:
        changes = ctx.gateway_for(workspace_id).observe_changes(0)
    except Exception:
        return 0
    return int(changes[-1]["seq"]) if changes else 0
