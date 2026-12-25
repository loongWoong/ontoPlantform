"""Unified alert aggregation and closed-loop lifecycle (M07.4)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json

from ..errors import ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext

ALERT_SCHEMA = "onto.alert-closure/1"
ALERT_KIND = "alert"
_SEVERITY_ORDER = ("info", "warning", "error", "critical")
_SEVERITY_ALIAS = {"low": "info", "medium": "warning", "high": "error",
                   "major": "error", "severe": "critical", "fatal": "critical"}
STATES = ("open", "acknowledged", "in_progress", "pending_verification", "closed")


def alert_contract() -> dict:
    return {
        "schema": ALERT_SCHEMA,
        "report": "alert.report(source_type, source_ref, object_ref, rule_ref?, severity, evidence_ref?, occurred_at?, window_seconds?) -> aggregated alert",
        "transition": "alert.transition(alert_ref, expected_version, event, evidence_ref?) -> state, owner",
        "aggregation": "workspace + object + rule/source + time-window bucket; same-window hits accumulate count/evidence/severity",
        "states": "open -> acknowledged -> in_progress -> pending_verification -> closed; verify fail -> in_progress; closed recurrence -> new open alert linked to original",
        "actions": "claim, assign/transfer, start, submit, verify pass/fail, escalate, reopen",
        "owner": "claim assigns actor; assign/transfer sets owner; escalation can set escalation_owner",
        "sla": "sla_seconds sets due/next escalation; escalate_overdue upgrades severity and history",
        "source_kinds": ["data", "ontology", "business", "system", "ai"],
        "permission": "viewer read; editor report/transition/escalate",
        "errors": ["validation", "not_found", "conflict", "access_denied"],
    }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def _dt(value: str | None) -> datetime:
    if value in (None, ""):
        return datetime.now(timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValidationError(f"invalid RFC3339 timestamp {value!r}") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _severity(value: str) -> str:
    text = str(value or "").lower()
    text = _SEVERITY_ALIAS.get(text, text)
    if text not in _SEVERITY_ORDER:
        raise ValidationError(f"severity must be one of {list(_SEVERITY_ORDER)}")
    return text


def _next_severity(value: str) -> str:
    index = _SEVERITY_ORDER.index(value)
    return _SEVERITY_ORDER[min(len(_SEVERITY_ORDER) - 1, index + 1)]


class AlertClosureService:
    def __init__(self, ctx: ApplicationContext, platform=None) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return alert_contract()

    def _get(self, workspace_id: str, alert_ref: str) -> dict:
        row = self._ctx.repo.get(ALERT_KIND, workspace_id, alert_ref)
        if row is None:
            raise NotFoundError(f"alert not found: {alert_ref!r}")
        return row

    def _save(self, alert: dict) -> dict:
        alert["updated_at"] = self._ctx.clock()
        self._ctx.repo.put(ALERT_KIND, alert["workspace_id"], alert["alert_ref"], alert)
        return alert

    def report(self, workspace_id: str, actor: str, source_type: str,
               source_ref: str, object_ref: str | None, severity: str,
               *, rule_ref: str | None = None, evidence_ref: str | None = None,
               occurred_at: str | None = None, window_seconds: int = 3600,
               owner: str | None = None, title: str = "", message: str = "",
               sla_seconds: int = 3600, escalation_owner: str | None = None,
               max_escalations: int = 3, category: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(source_type, str) or not source_type.strip():
            raise ValidationError("source_type is required")
        if not isinstance(source_ref, str) or not source_ref.strip():
            raise ValidationError("source_ref is required")
        severity = _severity(severity)
        if type(window_seconds) is not int or window_seconds <= 0:
            raise ValidationError("window_seconds must be a positive integer")
        if type(sla_seconds) is not int or sla_seconds <= 0:
            raise ValidationError("sla_seconds must be a positive integer")
        if type(max_escalations) is not int or max_escalations < 0:
            raise ValidationError("max_escalations must be a non-negative integer")
        occurred = _dt(occurred_at or self._ctx.clock())
        bucket_start = int(occurred.timestamp()) // int(window_seconds) * int(window_seconds)
        start = datetime.fromtimestamp(bucket_start, tz=timezone.utc)
        end = start + timedelta(seconds=int(window_seconds))
        aggregate_part = rule_ref or source_ref
        aggregation_key = _digest({"workspace_id": workspace_id,
                                   "object_ref": object_ref or "",
                                   "rule_or_source": aggregate_part,
                                   "window_start": _iso(start),
                                   "window_seconds": int(window_seconds)})
        all_rows = [row for row in self._ctx.repo.list(ALERT_KIND, workspace_id)
                    if row.get("aggregation_key") == aggregation_key]
        active = sorted([row for row in all_rows if row.get("state") != "closed"],
                        key=lambda row: str(row.get("created_at") or ""))
        latest_closed = sorted([row for row in all_rows if row.get("state") == "closed"],
                               key=lambda row: int(row.get("version") or 0))
        evidence = [evidence_ref] if evidence_ref else []
        now_text = self._ctx.clock()
        if active:
            alert = deepcopy(active[-1])
            alert["hit_count"] = int(alert.get("hit_count") or 0) + 1
            alert["occurrence_count"] = int(alert.get("occurrence_count") or 0) + 1
            alert["last_seen_at"] = _iso(occurred)
            if severity and _SEVERITY_ORDER.index(severity) > _SEVERITY_ORDER.index(
                    alert.get("severity") or "info"):
                alert["severity"] = severity
            for item in evidence:
                if item not in (alert.get("evidence_refs") or []):
                    alert.setdefault("evidence_refs", []).append(item)
            if rule_ref:
                alert["rule_ref"] = rule_ref
            alert["version"] = int(alert.get("version") or 0) + 1
            alert.setdefault("history", []).append({
                "at": now_text, "actor": actor, "event": "hit",
                "state": alert.get("state"), "count": alert["hit_count"],
                "evidence_ref": evidence_ref,
            })
        else:
            alert_ref = "alert_" + self._ctx.id_factory()
            previous = latest_closed[-1] if latest_closed else None
            alert = {"id": alert_ref, "alert_ref": alert_ref,
                     "schema": ALERT_SCHEMA, "workspace_id": workspace_id,
                     "source_type": source_type.strip(),
                     "source_ref": source_ref.strip(), "category": category or source_type,
                     "object_ref": object_ref, "rule_ref": rule_ref,
                     "severity": severity, "state": "open", "owner": owner,
                     "title": title or (f"{source_type} 异常: {source_ref}"),
                     "message": message or source_ref,
                     "evidence_refs": evidence, "hit_count": 1,
                     "occurrence_count": 1, "aggregation_key": aggregation_key,
                     "window_seconds": int(window_seconds),
                     "window": {"start": _iso(start), "end": _iso(end)},
                     "first_seen_at": _iso(occurred), "last_seen_at": _iso(occurred),
                     "opened_at": now_text, "created_at": now_text,
                     "updated_at": now_text, "version": 1,
                     "sla_seconds": int(sla_seconds),
                     "sla_due_at": _iso(occurred + timedelta(seconds=int(sla_seconds))),
                     "next_escalation_at": _iso(occurred + timedelta(seconds=int(sla_seconds))),
                     "escalation_level": 0, "max_escalations": int(max_escalations),
                     "escalation_owner": escalation_owner,
                     "history": [{"at": now_text, "actor": actor, "event": "opened",
                                  "state": "open", "evidence_ref": evidence_ref}],
                     "previous_alert_ref": None, "recurrence_of": None,
                     "root_alert_ref": alert_ref}
            if previous is not None:
                alert["previous_alert_ref"] = previous.get("alert_ref")
                alert["recurrence_of"] = previous.get("alert_ref")
                alert["root_alert_ref"] = previous.get("root_alert_ref") or previous.get("alert_ref")
                alert["recurrence"] = True
                alert["history"].append({"at": now_text, "actor": actor,
                                         "event": "recurrence", "state": "open",
                                         "previous_alert_ref": previous.get("alert_ref")})
                # Link the original record back without touching its count/state.
                original = deepcopy(previous)
                original["recurred_alert_ref"] = alert_ref
                original["recurred_at"] = now_text
                original["version"] = int(original.get("version") or 0) + 1
                self._save(original)
        alert = self._save(alert)
        self._ctx.audit_event(actor, workspace_id, "alert.report", alert["alert_ref"],
                              {"source_type": source_type, "object_ref": object_ref,
                               "rule_ref": rule_ref, "hit_count": alert["hit_count"],
                               "state": alert["state"]})
        return alert

    def transition(self, workspace_id: str, actor: str, alert_ref: str,
                   expected_version: int, event, evidence_ref: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if type(expected_version) is not int:
            raise ValidationError("expected_version must be an integer")
        alert = deepcopy(self._get(workspace_id, alert_ref))
        if int(alert.get("version") or 0) != expected_version:
            raise ConcurrencyConflictError(
                f"alert version conflict: expected {expected_version}, current {alert.get('version')}")
        if isinstance(event, str):
            ev = {"type": event}
        elif isinstance(event, dict):
            ev = deepcopy(event)
        else:
            raise ValidationError("event must be a string or object")
        etype = str(ev.get("type") or ev.get("event") or ev.get("action") or "").lower()
        note = str(ev.get("note") or ev.get("comment") or "")
        now = self._ctx.clock()
        state = alert.get("state")
        passed = ev.get("passed")
        if etype in ("verify_pass", "pass", "close"):
            etype = "verify"; passed = True
        elif etype in ("verify_fail", "fail"):
            etype = "verify"; passed = False
        target = None
        if etype in ("claim", "ack", "acknowledge"):
            if state != "open":
                raise ValidationError(f"cannot claim alert in state {state!r}")
            target = "acknowledged"
            alert["owner"] = ev.get("owner") or actor
            alert["acknowledged_at"] = now
        elif etype in ("assign", "transfer"):
            if state == "closed":
                raise ValidationError("cannot assign a closed alert")
            new_owner = ev.get("owner") or ev.get("assignee") or ev.get("to")
            if not isinstance(new_owner, str) or not new_owner.strip():
                raise ValidationError("assign event requires owner")
            alert.setdefault("assignment_history", []).append({
                "at": now, "from": alert.get("owner"), "to": new_owner.strip(),
                "actor": actor, "note": note})
            alert["owner"] = new_owner.strip()
        elif etype in ("start", "begin", "in_progress", "process"):
            if state != "acknowledged":
                raise ValidationError(f"cannot start alert in state {state!r}")
            target = "in_progress"
            alert["started_at"] = now
        elif etype in ("submit", "submit_verification", "await_verification",
                       "pending_verification"):
            if state != "in_progress":
                raise ValidationError(f"cannot submit for verification in state {state!r}")
            target = "pending_verification"
            alert["submitted_at"] = now
            if ev.get("evidence_ref"):
                evidence_ref = ev.get("evidence_ref")
        elif etype in ("verify", "verification"):
            if state != "pending_verification":
                raise ValidationError(f"cannot verify alert in state {state!r}")
            if type(passed) is not bool:
                raise ValidationError("verify event requires explicit passed boolean")
            alert["last_verification"] = {"passed": passed, "at": now, "actor": actor,
                                          "evidence_ref": ev.get("evidence_ref") or evidence_ref,
                                          "note": note}
            if passed:
                target = "closed"
                alert["closed_at"] = now
                alert["resolution"] = {"verified_by": actor, "note": note,
                                       "evidence_ref": ev.get("evidence_ref") or evidence_ref}
            else:
                target = "in_progress"
                alert["verification_failures"] = int(alert.get("verification_failures") or 0) + 1
                alert["last_failure_at"] = now
        elif etype == "escalate":
            if state == "closed":
                raise ValidationError("cannot escalate a closed alert")
            alert["escalation_level"] = int(alert.get("escalation_level") or 0) + 1
            alert["severity"] = _next_severity(alert.get("severity") or "info")
            if ev.get("owner"):
                alert["owner"] = str(ev["owner"])
            alert["escalated_at"] = now
        elif etype == "reopen":
            if state != "closed":
                raise ValidationError(f"cannot reopen alert in state {state!r}")
            target = "open"
            alert["reopened_at"] = now
            alert["reopen_count"] = int(alert.get("reopen_count") or 0) + 1
            if ev.get("owner"):
                alert["owner"] = str(ev["owner"])
        else:
            raise ValidationError(f"unknown alert event type {etype!r}")
        if target is not None:
            alert["state"] = target
        evidence = ev.get("evidence_ref") or evidence_ref
        if evidence:
            if evidence not in (alert.get("evidence_refs") or []):
                alert.setdefault("evidence_refs", []).append(evidence)
        alert["version"] = int(alert.get("version") or 0) + 1
        alert.setdefault("history", []).append({
            "at": now, "actor": actor, "event": etype,
            "state": alert.get("state"), "owner": alert.get("owner"),
            "evidence_ref": evidence, "note": note,
            "passed": passed if etype == "verify" else None,
        })
        alert["updated_at"] = now
        self._save(alert)
        self._ctx.audit_event(actor, workspace_id, "alert.transition", alert_ref,
                              {"event": etype, "state": alert.get("state"),
                               "owner": alert.get("owner"), "version": alert["version"]})
        return {"alert_ref": alert_ref, "state": alert.get("state"),
                "owner": alert.get("owner"), "version": alert["version"],
                "alert": deepcopy(alert)}

    def get(self, workspace_id: str, actor: str, alert_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        return self._get(workspace_id, alert_ref)

    def list_alerts(self, workspace_id: str, actor: str, *,
                    state: str | None = None, owner: str | None = None,
                    object_ref: str | None = None,
                    source_type: str | None = None) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = self._ctx.repo.list(ALERT_KIND, workspace_id)
        if state is not None:
            rows = [row for row in rows if row.get("state") == state]
        if owner is not None:
            rows = [row for row in rows if row.get("owner") == owner]
        if object_ref is not None:
            rows = [row for row in rows if row.get("object_ref") == object_ref]
        if source_type is not None:
            rows = [row for row in rows if row.get("source_type") == source_type]
        return sorted(rows, key=lambda row: (str(row.get("created_at") or ""),
                                             str(row.get("alert_ref") or "")))

    def escalate_overdue(self, workspace_id: str, actor: str,
                         now: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        current = _dt(now or self._ctx.clock())
        escalated = []
        for original in self._ctx.repo.list(ALERT_KIND, workspace_id):
            if original.get("state") == "closed":
                continue
            if int(original.get("escalation_level") or 0) >= int(
                    original.get("max_escalations") or 3):
                continue
            due_raw = original.get("next_escalation_at") or original.get("sla_due_at")
            if not due_raw or _dt(due_raw) > current:
                continue
            alert = deepcopy(original)
            alert["escalation_level"] = int(alert.get("escalation_level") or 0) + 1
            alert["severity"] = _next_severity(alert.get("severity") or "info")
            if alert.get("escalation_owner"):
                alert["owner"] = alert["escalation_owner"]
            alert["escalated_at"] = _iso(current)
            alert["last_escalated_at"] = _iso(current)
            interval = int(alert.get("sla_seconds") or 3600)
            alert["next_escalation_at"] = _iso(current + timedelta(seconds=interval))
            alert["version"] = int(alert.get("version") or 0) + 1
            alert.setdefault("history", []).append({
                "at": _iso(current), "actor": actor, "event": "escalate",
                "state": alert.get("state"), "owner": alert.get("owner"),
                "reason": "timeout", "escalation_level": alert["escalation_level"]})
            alert["updated_at"] = self._ctx.clock()
            self._ctx.repo.put(ALERT_KIND, workspace_id, alert["alert_ref"], alert)
            escalated.append(alert)
        return {"checked_at": _iso(current), "escalated": escalated,
                "count": len(escalated)}


__all__ = ["AlertClosureService", "alert_contract", "ALERT_SCHEMA", "ALERT_KIND", "STATES"]
