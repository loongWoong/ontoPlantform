"""M07.4 alert aggregation, closed-loop state machine, recurrence and escalation."""

from __future__ import annotations

import pytest

from onto_platform.application.alert_closure import alert_contract
from onto_platform.errors import ConcurrencyConflictError, ValidationError
from conftest import http_get, http_post, seed_workspace


def _report(platform, wid, **overrides):
    kwargs = {"source_type": "data", "source_ref": "dq:amount",
              "object_ref": "Vehicle/V001", "rule_ref": "rule-qty",
              "severity": "warning", "evidence_ref": "ev-1",
              "occurred_at": "2026-12-25T10:05:00+00:00",
              "window_seconds": 3600, "sla_seconds": 3600,
              "escalation_owner": "bob", "title": "异常", "message": "发现异常"}
    kwargs.update(overrides)
    return platform.alert.report(wid, "admin", **kwargs)


def _advance(platform, wid, alert, event, evidence_ref=None):
    result = platform.alert.transition(wid, "admin", alert["alert_ref"],
                                       alert["version"], event, evidence_ref)
    return result["alert"]


def _closed_alert(platform, wid):
    alert = _report(platform, wid)
    alert = _advance(platform, wid, alert, "claim")
    alert = _advance(platform, wid, alert, "start")
    alert = _advance(platform, wid, alert, {"type": "submit"})
    alert = _advance(platform, wid, alert, {"type": "verify", "passed": True,
                                            "evidence_ref": "verify-ok"})
    assert alert["state"] == "closed"
    return alert


def test_report_aggregates_same_window_hits_and_splits_by_object_rule_and_window(platform):
    assert alert_contract()["schema"] == "onto.alert-closure/1"
    wid = seed_workspace(platform)
    first = _report(platform, wid)
    assert first["state"] == "open" and first["owner"] is None
    assert first["hit_count"] == 1 and first["occurrence_count"] == 1
    assert first["evidence_refs"] == ["ev-1"]
    assert first["window"]["start"] == "2026-12-25T10:00:00+00:00"
    assert first["window"]["end"] == "2026-12-25T11:00:00+00:00"
    assert first["source_type"] == "data" and first["object_ref"] == "Vehicle/V001"
    assert first["rule_ref"] == "rule-qty" and first["severity"] == "warning"
    second = _report(platform, wid, evidence_ref="ev-2", severity="critical",
                     occurred_at="2026-12-25T10:45:00+00:00")
    assert second["alert_ref"] == first["alert_ref"]
    assert second["hit_count"] == 2 and second["occurrence_count"] == 2
    assert second["severity"] == "critical"
    assert second["evidence_refs"] == ["ev-1", "ev-2"]
    assert second["version"] == first["version"] + 1
    other_object = _report(platform, wid, object_ref="Vehicle/V002", evidence_ref="ev-3")
    assert other_object["alert_ref"] != first["alert_ref"]
    other_window = _report(platform, wid, evidence_ref="ev-4",
                           occurred_at="2026-12-25T11:05:00+00:00")
    assert other_window["alert_ref"] != first["alert_ref"]
    other_rule = _report(platform, wid, rule_ref="rule-other", evidence_ref="ev-5")
    assert other_rule["alert_ref"] != first["alert_ref"]
    ai_alert = _report(platform, wid, source_type="ai", source_ref="model:anomaly",
                       object_ref=None, rule_ref=None, severity="warning",
                       evidence_ref="ev-ai")
    assert ai_alert["source_type"] == "ai"
    all_alerts = platform.alert.list_alerts(wid, "admin", object_ref="Vehicle/V001")
    assert any(row["alert_ref"] == first["alert_ref"] and row["hit_count"] == 2
               for row in all_alerts)


def test_state_machine_assignment_verification_failure_returns_in_progress(platform):
    wid = seed_workspace(platform)
    alert = _report(platform, wid)
    with pytest.raises(ConcurrencyConflictError):
        platform.alert.transition(wid, "admin", alert["alert_ref"], 99, "claim")
    with pytest.raises(ValidationError):
        platform.alert.transition(wid, "admin", alert["alert_ref"], alert["version"], "start")
    claimed = platform.alert.transition(wid, "admin", alert["alert_ref"],
                                        alert["version"], "claim")
    alert = claimed["alert"]
    assert claimed["state"] == "acknowledged" and claimed["owner"] == "admin"
    assigned = platform.alert.transition(wid, "admin", alert["alert_ref"], alert["version"],
                                         {"type": "assign", "owner": "bob", "note": "转派"})
    alert = assigned["alert"]
    assert alert["state"] == "acknowledged" and alert["owner"] == "bob"
    alert = _advance(platform, wid, alert, "start")
    assert alert["state"] == "in_progress"
    alert = _advance(platform, wid, alert, {"type": "submit", "note": "待复验"})
    assert alert["state"] == "pending_verification"
    failed = platform.alert.transition(
        wid, "admin", alert["alert_ref"], alert["version"],
        {"type": "verify", "passed": False, "note": "复验失败"}, "verify-fail")
    alert = failed["alert"]
    assert failed["state"] == "in_progress" and failed["owner"] == "bob"
    assert alert["verification_failures"] == 1 and "closed_at" not in alert
    alert = _advance(platform, wid, alert, {"type": "submit"})
    assert alert["state"] == "pending_verification"
    done = platform.alert.transition(
        wid, "admin", alert["alert_ref"], alert["version"],
        {"type": "verify", "passed": True, "note": "复验通过"}, "verify-pass")
    alert = done["alert"]
    assert done["state"] == "closed" and done["owner"] == "bob"
    assert alert["closed_at"] and alert["resolution"]["verified_by"] == "admin"
    assert any(row["event"] == "verify" and row["passed"] is False
               for row in alert["history"])


def test_closed_alert_recurrence_creates_new_open_alert_linked_to_original(platform):
    wid = seed_workspace(platform)
    original = _closed_alert(platform, wid)
    assert original["hit_count"] == 1
    recurred = _report(platform, wid, evidence_ref="ev-recur",
                       occurred_at="2026-12-25T10:50:00+00:00", severity="error")
    assert recurred["alert_ref"] != original["alert_ref"]
    assert recurred["state"] == "open" and recurred["hit_count"] == 1
    assert recurred["previous_alert_ref"] == original["alert_ref"]
    assert recurred["recurrence_of"] == original["alert_ref"]
    assert recurred["root_alert_ref"] == original["root_alert_ref"]
    assert recurred["recurrence"] is True
    assert recurred["evidence_refs"] == ["ev-recur"]
    stored_original = platform.alert.get(wid, "admin", original["alert_ref"])
    assert stored_original["state"] == "closed"
    assert stored_original["recurred_alert_ref"] == recurred["alert_ref"]
    assert stored_original["hit_count"] == 1
    again = _report(platform, wid, evidence_ref="ev-recur-2",
                    occurred_at="2026-12-25T10:55:00+00:00")
    assert again["alert_ref"] == recurred["alert_ref"]
    assert again["hit_count"] == 2
    assert platform.alert.get(wid, "admin", original["alert_ref"])["hit_count"] == 1


def test_timeout_escalation_escalates_severity_owner_and_next_due(platform):
    wid = seed_workspace(platform)
    alert = _report(platform, wid, severity="warning",
                    occurred_at="2026-12-25T10:00:00+00:00",
                    sla_seconds=60, escalation_owner="bob")
    result = platform.alert.escalate_overdue(
        wid, "admin", now="2026-12-25T10:02:00+00:00")
    assert result["count"] == 1
    escalated = result["escalated"][0]
    assert escalated["alert_ref"] == alert["alert_ref"]
    assert escalated["severity"] == "error" and escalated["escalation_level"] == 1
    assert escalated["owner"] == "bob"
    assert escalated["next_escalation_at"] == "2026-12-25T10:03:00+00:00"
    early = platform.alert.escalate_overdue(
        wid, "admin", now="2026-12-25T10:02:30+00:00")
    assert early["count"] == 0
    second = platform.alert.escalate_overdue(
        wid, "admin", now="2026-12-25T10:04:00+00:00")
    assert second["count"] == 1
    assert second["escalated"][0]["severity"] == "critical"
    assert second["escalated"][0]["escalation_level"] == 2


def test_alert_http_report_transition_list_and_get(platform, http_server):
    wid = seed_workspace(platform)
    base, _ = http_server
    status, alert = http_post(base, f"/api/workspaces/{wid}/alert/report?user=admin", {
        "source_type": "business", "source_ref": "rule:qty",
        "object_ref": "Vehicle/V001", "rule_ref": "rule-qty",
        "severity": "error", "evidence_ref": "ev-http",
        "occurred_at": "2026-12-25T10:05:00+00:00"})
    assert status == 200, alert
    status, claimed = http_post(base, f"/api/workspaces/{wid}/alert/transition?user=admin", {
        "alert_ref": alert["alert_ref"], "expected_version": alert["version"],
        "event": "claim"})
    assert status == 200 and claimed["state"] == "acknowledged"
    status, got = http_get(base, f"/api/workspaces/{wid}/alert/{alert['alert_ref']}?user=admin")
    assert status == 200 and got["state"] == "acknowledged"
    status, listed = http_get(base, f"/api/workspaces/{wid}/alert?user=admin&state=acknowledged")
    assert status == 200 and any(row["alert_ref"] == alert["alert_ref"] for row in listed)
