"""Task-centric redacted trace inspection and operations monitoring (M09.4)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re

from ..errors import NotFoundError, ValidationError
from .common import ApplicationContext

TRACE_SCHEMA = "onto.trace-ops/1"
PROBE_KIND = "ops_probe"


def trace_ops_contract() -> dict:
    return {
        "schema": TRACE_SCHEMA,
        "inspect": "trace.inspect(task_id, cursor) -> spans[], alert_refs[], next_cursor",
        "spans": "task history/step spans, linked audit events, plugin/model/call/approval/change/retry/recheck/probe spans, sorted timeline",
        "redaction": "never includes raw payload/result/secrets; text redacts credentials and long sensitive values; safe detail allowlists only",
        "pagination": "cursor is an opaque numeric offset; limit is capped; optional query searches redacted span text",
        "monitoring": "ops.health/ops.monitor measure query latency, queue backlog, model anomalies, engine health",
        "alert_routing": "ops.report_probe failure -> alert.report system alert linked to task/execution; passing probe advances alert through lifecycle to closed",
        "probe": "ops.report_probe(component, ok, task_id, execution_id, evidence_ref) -> probe_ref/alert_ref",
        "permission": "viewer inspect/health; editor probe/monitor",
        "errors": ["validation", "not_found", "access_denied", "conflict"],
    }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def _parse(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _redact(text) -> str:
    value = str(text or "")
    value = re.sub(r"sk-[A-Za-z0-9_-]{4,}", "sk-***", value)
    value = re.sub(r"(?i)(bearer)\s+[A-Za-z0-9._~+/-]+=*", r"\1 ***", value)
    value = re.sub(r"(?i)(token|secret|password|passwd|api[_-]?key|authorization)\s*[:=]\s*[^\s,;]+",
                   r"\1=***", value)
    value = re.sub(r"([a-z][a-z0-9+.-]*://)[^/@\s]+@", r"\1***@", value)
    value = re.sub(r"\b\d{11,}\b", "<long-id>", value)
    return value[:300]


def _safe_scalar(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    return _redact(value)


def _safe_detail(value: dict | None) -> dict:
    out = {}
    for key, item in (value or {}).items():
        if any(word in str(key).lower() for word in
               ("secret", "token", "password", "api_key", "authorization", "credential")):
            continue
        if isinstance(item, (bool, int, float)) or item is None:
            out[str(key)] = item
        elif isinstance(item, str):
            out[str(key)] = _redact(item)
        elif isinstance(item, dict):
            out[str(key)] = _safe_detail(item)
        elif isinstance(item, list):
            out[str(key)] = [_safe_scalar(x) for x in item[:20]]
    return out


class TraceOpsService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return trace_ops_contract()

    # ---- trace helpers ---------------------------------------------------
    @staticmethod
    def _step_kind(step: dict | None) -> str:
        if not step:
            return "call"
        if step.get("requires_approval") or step.get("kind") == "approval":
            return "approval"
        if step.get("requires_model"):
            return "model"
        sid = str(step.get("id") or step.get("title") or "").lower()
        if any(word in sid for word in ("verify", "recheck", "recheck", "复验", "复核", "probe")):
            return "recheck"
        if any(word in sid for word in ("change", "update", "write", "mutate", "apply", "publish")):
            return "change"
        return "call"

    def _event_kind(self, event: str, step: dict | None) -> str:
        text = str(event or "").lower()
        if "retry" in text:
            return "retry"
        if "approv" in text:
            return "approval"
        if "compens" in text:
            return "change"
        if step is not None:
            return self._step_kind(step)
        return "operator"

    def _result_refs(self, step: dict | None) -> list[str]:
        refs = []
        result = (step or {}).get("result")
        if isinstance(result, dict):
            for key in ("execution_id", "receipt_ref", "evidence_ref", "artifact_ref",
                        "output_ref", "event_ref", "decision_ref", "ref", "id"):
                if result.get(key):
                    refs.append(str(result[key]))
        return list(dict.fromkeys(refs))

    def _task_spans(self, workspace_id: str, actor: str, task_id: str,
                    task: dict | None) -> tuple[list[dict], set[str]]:
        spans: list[dict] = []
        execution_ids: set[str] = set()
        if task:
            steps = {str(step.get("id")): step for step in task.get("steps") or []}
            for history in task.get("history") or []:
                event = str(history.get("event") or "")
                step_id = history.get("step_id")
                step = steps.get(str(step_id)) if step_id is not None else None
                kind = self._event_kind(event, step)
                at = history.get("at") or task.get("updated_at")
                status = "failed" if ("failed" in event or "cancelled" in event) else (
                    "retry" if "retry" in event else "recorded")
                if "completed" in event or "claimed" in event:
                    status = "running" if "claimed" in event else "succeeded"
                safe = {"event": event, "step_id": step_id,
                        "attempt": history.get("attempt"),
                        "error": _redact(history.get("error")) if history.get("error") else None}
                for key in ("execution_id", "output_ref", "receipt_ref", "evidence_ref",
                            "artifact_ref", "decision_ref"):
                    if history.get(key):
                        execution_ids.add(str(history[key]))
                refs = self._result_refs(step)
                span_id = "span_" + _digest({"task_id": task_id, "kind": "history",
                                             "at": at, "event": event,
                                             "step_id": step_id, "actor": history.get("actor")})[:20]
                spans.append({"span_id": span_id, "task_id": task_id, "kind": kind,
                              "name": event, "actor": history.get("actor"),
                              "status": status, "started_at": at, "finished_at": at,
                              "duration_ms": 0, "step_id": step_id,
                              "evidence_refs": refs, "summary": event,
                              "safe_detail": safe, "redacted": True})
            for step_id, step in steps.items():
                refs = self._result_refs(step)
                for ref in refs:
                    if ref and ("execution" in ref.lower() or ref.startswith("exec_")):
                        execution_ids.add(ref)
                kind = self._step_kind(step)
                started = step.get("started_at")
                finished = step.get("finished_at")
                duration = None
                if _parse(started) and _parse(finished):
                    duration = round(max(0.0, (_parse(finished) - _parse(started)).total_seconds() * 1000), 2)
                span_id = "span_" + _digest({"task_id": task_id, "kind": "step",
                                             "step_id": step_id})[:20]
                spans.append({"span_id": span_id, "task_id": task_id, "kind": kind,
                              "name": step.get("title") or step_id,
                              "actor": task.get("owner"), "status": step.get("status"),
                              "started_at": started, "finished_at": finished,
                              "duration_ms": duration, "step_id": step_id,
                              "attempts": step.get("attempts"),
                              "requires_approval": bool(step.get("requires_approval")),
                              "approved": bool(step.get("approved")),
                              "requires_model": bool(step.get("requires_model")),
                              "evidence_refs": refs,
                              "summary": f"{step.get('title') or step_id} ({step.get('status')})",
                              "safe_detail": {"step_id": step_id, "kind": step.get("kind"),
                                              "status": step.get("status"),
                                              "attempts": step.get("attempts"),
                                              "approved": bool(step.get("approved"))},
                              "redacted": True})
            # Task-level metadata can carry explicit execution/approval refs, but
            # never copy payload/result contents into a span.
            for key in ("execution_ids", "execution_id", "approval_refs", "model_refs"):
                raw = task.get(key)
                if isinstance(raw, list):
                    for item in raw:
                        if isinstance(item, str):
                            execution_ids.add(item)
                elif isinstance(raw, str) and raw:
                    execution_ids.add(raw)
        return spans, execution_ids

    def _audit_spans(self, workspace_id: str, task_id: str,
                     execution_ids: set[str]) -> list[dict]:
        spans = []
        for index, entry in enumerate(self._ctx.audit.list(workspace_id)):
            action = str(entry.get("action") or "")
            if action.startswith("task."):
                continue
            detail = entry.get("detail") or {}
            target = entry.get("target")
            if not (str(target) == task_id or detail.get("task_id") == task_id or
                    (execution_ids and str(target) in execution_ids)):
                continue
            lower = action.lower()
            if lower.startswith("model."):
                kind = "model"
            elif "approv" in lower:
                kind = "approval"
            elif lower.startswith(("view.", "page.", "app.", "ontology.", "release.")):
                kind = "change"
            elif lower.startswith(("query.", "plugin.", "execution.")):
                kind = "call"
            else:
                kind = "operator"
            status = str(detail.get("status") or ("ok" if detail.get("ok") is True else
                          "failed" if detail.get("ok") is False else "recorded"))
            ts = entry.get("ts")
            refs = []
            for key in ("decision_id", "evidence_ref", "output_ref", "artifact_ref",
                        "execution_id", "receipt_ref", "event_ref"):
                if detail.get(key):
                    refs.append(str(detail[key]))
            if target and str(target) != task_id:
                refs.append(str(target))
            span_id = "span_" + _digest({"task_id": task_id, "audit_index": index,
                                         "action": action, "ts": ts})[:20]
            safe = _safe_detail({k: detail.get(k) for k in
                ("status", "error_code", "error_type", "mode", "reason", "duration_ms",
                 "tool_calls", "network_calls", "rows", "tokens", "ok", "step_id")
                if k in detail})
            safe["action"] = action
            spans.append({"span_id": span_id, "task_id": task_id, "kind": kind,
                          "name": action, "actor": entry.get("actor"),
                          "status": status, "started_at": ts, "finished_at": ts,
                          "duration_ms": detail.get("duration_ms"),
                          "evidence_refs": list(dict.fromkeys(refs)),
                          "summary": _redact(f"{action} {status}"),
                          "safe_detail": safe, "redacted": True})
        return spans

    def _probe_spans(self, workspace_id: str, task_id: str) -> list[dict]:
        spans = []
        for row in self._ctx.repo.list(PROBE_KIND, workspace_id):
            if row.get("task_id") != task_id:
                continue
            at = row.get("at")
            spans.append({"span_id": "span_" + _digest({"probe": row.get("probe_ref")})[:20],
                          "task_id": task_id,
                          "kind": "recheck" if row.get("ok") else "probe",
                          "name": f"probe:{row.get('component')}",
                          "actor": row.get("actor"), "status": "ok" if row.get("ok") else "failed",
                          "started_at": at, "finished_at": at, "duration_ms": 0,
                          "evidence_refs": [ref for ref in
                              (row.get("evidence_ref"), row.get("alert_ref"), row.get("execution_id"))
                              if ref],
                          "summary": _redact(f"probe {row.get('component')} {'ok' if row.get('ok') else 'failed'}"),
                          "safe_detail": _safe_detail(row.get("detail") or {}),
                          "redacted": True})
        return spans

    def _alert_refs(self, workspace_id: str, actor: str, task_id: str,
                    execution_ids: set[str]) -> list[str]:
        refs = []
        for alert in self._platform.alert.list_alerts(workspace_id, actor):
            linked = (alert.get("linked_task_id") == task_id or
                      alert.get("object_ref") == task_id or
                      task_id in (alert.get("evidence_refs") or []) or
                      (alert.get("linked_execution_id") and
                       alert.get("linked_execution_id") in execution_ids) or
                      any(eid in (alert.get("evidence_refs") or []) for eid in execution_ids))
            if linked:
                refs.append(alert.get("alert_ref"))
        return list(dict.fromkeys(ref for ref in refs if ref))

    # ---- trace.inspect ---------------------------------------------------
    def inspect(self, workspace_id: str, actor: str, task_id: str,
                cursor=None, *, limit: int = 50, query: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValidationError("task_id must be a non-empty string")
        task_id = task_id.strip()
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValidationError("limit must be an integer between 1 and 200")
        offset = 0
        if cursor not in (None, "", 0, "0"):
            try:
                offset = int(cursor)
                if offset < 0:
                    raise ValueError
            except (TypeError, ValueError):
                raise ValidationError("cursor must be a non-negative integer offset") from None
        task = self._ctx.repo.get("task_run", workspace_id, task_id)
        spans, execution_ids = self._task_spans(workspace_id, actor, task_id, task)
        spans.extend(self._audit_spans(workspace_id, task_id, execution_ids))
        spans.extend(self._probe_spans(workspace_id, task_id))
        alert_refs = self._alert_refs(workspace_id, actor, task_id, execution_ids)
        if task is None and not spans and not alert_refs:
            raise NotFoundError(f"trace not found for task: {task_id!r}")
        spans.sort(key=lambda span: (str(span.get("started_at") or ""),
                                     str(span.get("span_id") or "")))
        if query:
            needle = str(query).lower()
            spans = [span for span in spans if needle in
                     json.dumps(span, ensure_ascii=False, sort_keys=True).lower()]
        total = len(spans)
        page = spans[offset:offset + limit]
        next_cursor = str(offset + limit) if offset + limit < total else None
        return {"schema": TRACE_SCHEMA, "task_id": task_id,
                "task_status": (task or {}).get("status"),
                "spans": deepcopy(page), "alert_refs": alert_refs,
                "cursor": cursor, "next_cursor": next_cursor,
                "total": total, "returned": len(page), "query": query,
                "redacted": True, "generated_at": self._ctx.clock()}

    # ---- operations health ----------------------------------------------
    @staticmethod
    def _latency(values: list[float]) -> dict | None:
        if not values:
            return None
        ordered = sorted(values)
        p95 = ordered[max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))]
        return {"samples": len(values), "avg_ms": round(sum(values) / len(values), 2),
                "max_ms": round(max(values), 2), "p95_ms": round(p95, 2)}

    def _health(self, workspace_id: str, actor: str, window_seconds: int,
                thresholds: dict | None = None) -> dict:
        thresholds = thresholds or {}
        now = _parse(self._ctx.clock()) or datetime.now(timezone.utc)
        since = now - timedelta(seconds=window_seconds)
        audits = self._ctx.audit.list(workspace_id)
        recent = []
        for entry in audits:
            ts = _parse(entry.get("ts"))
            if ts is not None and ts >= since:
                recent.append(entry)
        query_durations = []
        for entry in recent:
            if entry.get("action") != "query.external":
                continue
            detail = entry.get("detail") or {}
            duration = detail.get("duration_ms")
            if isinstance(duration, bool) or not isinstance(duration, (int, float)):
                steps = detail.get("steps") or []
                values = [s.get("elapsed_ms") for s in steps
                          if isinstance(s, dict) and isinstance(s.get("elapsed_ms"), (int, float))]
                duration = sum(values) if values else None
            if isinstance(duration, (int, float)):
                query_durations.append(float(duration))
        latency = self._latency(query_durations)
        latency_threshold = float(thresholds.get("latency_ms") or 2000)
        latency_ok = latency is None or latency["p95_ms"] <= latency_threshold

        tasks = self._ctx.repo.list("task_run", workspace_id)
        open_tasks = [row for row in tasks
                      if row.get("status") in ("active", "running", "waiting_approval",
                                               "compensating", "manual_required")]
        queued_steps = sum(1 for row in open_tasks for step in row.get("steps") or []
                           if step.get("status") in ("pending", "ready", "waiting_approval", "running"))
        max_backlog = int(thresholds.get("max_backlog") or 10)
        queue_ok = len(open_tasks) <= max_backlog

        models = self._ctx.repo.list("model", workspace_id)
        unavailable = []
        for model in models:
            if not model.get("available", True):
                unavailable.append(model.get("id") or model.get("model_id"))
        for entry in recent:
            if entry.get("action") == "model.availability" and \
                    (entry.get("detail") or {}).get("available") is False:
                mid = entry.get("target")
                if mid and mid not in unavailable:
                    unavailable.append(mid)
        model_ok = not unavailable

        try:
            engines = self._platform.view.list_engines(workspace_id, actor)
        except Exception:
            engines = self._ctx.repo.list("view_engine", workspace_id)
        bad_engines = []
        for engine in engines:
            deps = engine.get("dependencies") or []
            available = engine.get("available_dependencies")
            if available is None:
                available = deps
            missing = [dep for dep in deps if dep not in available]
            if not engine.get("installed", True) or missing:
                bad_engines.append(engine.get("version"))
        compile_failures = [entry for entry in recent
                            if entry.get("action") == "view.compile.failed"]
        engine_ok = not bad_engines and not compile_failures

        components = [
            {"component": "query_latency", "ok": latency_ok,
             "threshold_ms": latency_threshold, "metrics": latency or {"samples": 0},
             "message": "无查询延迟样本" if latency is None else
                        ("查询 p95 延迟正常" if latency_ok else "查询 p95 延迟超过阈值")},
            {"component": "queue_backlog", "ok": queue_ok,
             "threshold": max_backlog,
             "metrics": {"open_tasks": len(open_tasks), "queued_steps": queued_steps},
             "message": "队列积压正常" if queue_ok else "队列积压超过阈值"},
            {"component": "model_anomaly", "ok": model_ok,
             "metrics": {"models": len(models), "unavailable": unavailable},
             "message": "模型可用" if model_ok else "存在不可用模型"},
            {"component": "engine_health", "ok": engine_ok,
             "metrics": {"engines": len(engines), "bad_engines": bad_engines,
                         "recent_compile_failures": len(compile_failures)},
             "message": "引擎健康" if engine_ok else "引擎或编译健康异常"},
        ]
        return {"schema": TRACE_SCHEMA, "workspace_id": workspace_id,
                "window_seconds": window_seconds, "checked_at": self._ctx.clock(),
                "overall_ok": all(component["ok"] for component in components),
                "components": components}

    def health(self, workspace_id: str, actor: str, window_seconds: int = 300,
               thresholds: dict | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if type(window_seconds) is not int or window_seconds <= 0:
            raise ValidationError("window_seconds must be a positive integer")
        return self._health(workspace_id, actor, window_seconds, thresholds)

    # ---- probes and alert routing ---------------------------------------
    def _active_component_alerts(self, workspace_id: str, actor: str, component: str) -> list[dict]:
        out = []
        for alert in self._platform.alert.list_alerts(workspace_id, actor):
            if alert.get("state") == "closed":
                continue
            if (alert.get("component") == component or
                    alert.get("source_ref") == f"ops:{component}" or
                    alert.get("rule_ref") == f"ops:{component}"):
                out.append(alert)
        return out

    def _close_alert(self, workspace_id: str, actor: str, alert: dict,
                     evidence_ref: str) -> dict:
        ref = alert["alert_ref"]
        version = int(alert.get("version") or 0)
        state = alert.get("state")
        while state != "closed":
            if state == "open":
                event = {"type": "claim", "owner": alert.get("owner") or actor}
            elif state == "acknowledged":
                event = {"type": "start"}
            elif state == "in_progress":
                event = {"type": "submit", "note": "运维探针恢复验证"}
            elif state == "pending_verification":
                event = {"type": "verify", "passed": True,
                         "note": "运维探针通过，复验关闭", "evidence_ref": evidence_ref}
            else:
                break
            result = self._platform.alert.transition(
                workspace_id, actor, ref, version, event, evidence_ref)
            state = result["state"]
            version = result["version"]
        closed = self._platform.alert.get(workspace_id, actor, ref)
        closed = deepcopy(closed)
        closed["recovered_by_probe_ref"] = evidence_ref
        closed["recovered_at"] = self._ctx.clock()
        self._ctx.repo.put("alert", workspace_id, ref, closed)
        return closed

    def report_probe(self, workspace_id: str, actor: str, component: str, ok: bool,
                     *, task_id: str | None = None, execution_id: str | None = None,
                     evidence_ref: str | None = None, detail: dict | None = None,
                     severity: str = "critical", message: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(component, str) or not component.strip():
            raise ValidationError("component is required")
        if type(ok) is not bool:
            raise ValidationError("ok must be an explicit boolean")
        component = component.strip()
        now = self._ctx.clock()
        probe_ref = "ops_probe_" + self._ctx.id_factory()
        safe_detail = _safe_detail(detail or {})
        probe = {"id": probe_ref, "probe_ref": probe_ref,
                 "schema": TRACE_SCHEMA, "workspace_id": workspace_id,
                 "component": component, "ok": ok, "task_id": task_id,
                 "execution_id": execution_id, "evidence_ref": evidence_ref,
                 "detail": safe_detail, "actor": actor, "at": now,
                 "message": _redact(message)}
        alert = None
        closed_alerts = []
        if ok:
            for existing in self._active_component_alerts(workspace_id, actor, component):
                closed_alerts.append(self._close_alert(
                    workspace_id, actor, existing, evidence_ref or probe_ref))
            probe["recovered_alert_refs"] = [a["alert_ref"] for a in closed_alerts]
        else:
            # A failed probe during pending verification sends the alert back
            # to in_progress before accumulating the new hit.
            for existing in self._active_component_alerts(workspace_id, actor, component):
                if existing.get("state") == "pending_verification":
                    try:
                        self._platform.alert.transition(
                            workspace_id, actor, existing["alert_ref"],
                            int(existing.get("version") or 0),
                            {"type": "verify", "passed": False,
                             "note": "运维探针失败，回到处理中"}, evidence_ref or probe_ref)
                    except Exception:
                        pass
            alert = self._platform.alert.report(
                workspace_id, actor, "system", f"ops:{component}",
                task_id or f"ops:{component}", severity, rule_ref=f"ops:{component}",
                evidence_ref=evidence_ref or probe_ref, occurred_at=now,
                window_seconds=300, title=f"运维探针失败: {component}",
                message=_redact(message or f"组件 {component} 的运维探针失败"),
                sla_seconds=3600, max_escalations=3)
            current = self._ctx.repo.get("alert", workspace_id, alert["alert_ref"])
            current = deepcopy(current or alert)
            current.update({"linked_task_id": task_id,
                            "linked_execution_id": execution_id,
                            "component": component, "alert_type": "ops",
                            "last_probe_ref": probe_ref,
                            "ops_metrics": deepcopy(safe_detail)})
            self._ctx.repo.put("alert", workspace_id, alert["alert_ref"], current)
            probe["alert_ref"] = alert["alert_ref"]
        self._ctx.repo.put(PROBE_KIND, workspace_id, probe_ref, probe)
        self._ctx.audit_event(actor, workspace_id, "ops.probe", probe_ref,
                              {"component": component, "ok": ok,
                               "task_id": task_id, "execution_id": execution_id,
                               "evidence_ref": evidence_ref,
                               "alert_ref": alert.get("alert_ref") if alert else None,
                               "closed_alert_refs": [a["alert_ref"] for a in closed_alerts]})
        return {"probe_ref": probe_ref, "component": component, "ok": ok,
                "task_id": task_id, "execution_id": execution_id,
                "alert_ref": alert.get("alert_ref") if alert else None,
                "closed_alert_refs": [a["alert_ref"] for a in closed_alerts],
                "closed_alerts": closed_alerts, "probe": probe}

    # convenience alias consistent with operations vocabulary
    def probe(self, *args, **kwargs):
        return self.report_probe(*args, **kwargs)

    def monitor(self, workspace_id: str, actor: str, window_seconds: int = 300,
                thresholds: dict | None = None, emit_alerts: bool = True) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if type(window_seconds) is not int or window_seconds <= 0:
            raise ValidationError("window_seconds must be a positive integer")
        health = self._health(workspace_id, actor, window_seconds, thresholds)
        probes = []
        if emit_alerts:
            for component in health["components"]:
                result = self.report_probe(
                    workspace_id, actor, component["component"],
                    bool(component["ok"]), evidence_ref=f"ops:{component['component']}:{health['checked_at']}",
                    detail={"metrics": component.get("metrics"),
                            "message": component.get("message")},
                    message=component.get("message") or "")
                probes.append({"component": component["component"], "ok": component["ok"],
                               "probe_ref": result["probe_ref"],
                               "alert_ref": result.get("alert_ref"),
                               "closed_alert_refs": result.get("closed_alert_refs")})
        return {**health, "probes": probes}


__all__ = ["TraceOpsService", "trace_ops_contract", "TRACE_SCHEMA", "PROBE_KIND"]
