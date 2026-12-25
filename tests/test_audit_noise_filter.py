"""Audit/outbox noise filters keep real history reachable without deleting it."""
from __future__ import annotations

from conftest import http_get, seed_workspace


def test_audit_exclude_actions_filters_at_source_and_keeps_history(platform,
                                                                   http_server):
    base, wid = http_server
    for _ in range(3):
        platform.ctx.audit_event("system", wid, "controller.cycle", wid,
                                 {"proposed": 0, "converged": True})
    platform.ctx.audit_event("admin", wid, "rule.published", "rule/r1", {})

    status, rows = http_get(
        base, f"/api/workspaces/{wid}/audit?limit=5"
              "&exclude_actions=controller.cycle")
    assert status == 200
    assert any(row["action"] == "rule.published" for row in rows)
    assert all(row["action"] != "controller.cycle" for row in rows)

    status, rows = http_get(base, f"/api/workspaces/{wid}/audit?limit=20")
    assert status == 200
    assert any(row["action"] == "controller.cycle" for row in rows)


def test_events_exclude_types_filters_at_source_and_keeps_history(platform,
                                                                   http_server):
    base, wid = http_server
    for _ in range(3):
        platform.events.emit("controller.converged", wid, "system",
                             "controller", wid, payload={"converged": True})
    platform.events.emit("ontology.published", wid, "admin", "ontology",
                         "v1", payload={})

    status, rows = http_get(
        base, f"/api/workspaces/{wid}/events?limit=10"
              "&exclude_types=controller.converged")
    assert status == 200
    assert any(row["type"] == "ontology.published" for row in rows)
    assert all(row["type"] != "controller.converged" for row in rows)

    status, rows = http_get(
        base, f"/api/workspaces/{wid}/events?limit=20")
    assert status == 200
    assert any(row["type"] == "controller.converged" for row in rows)


def test_sqlite_audit_log_excludes_actions(sqlite_platform):
    ws = sqlite_platform.workspaces.create("审计过滤", actor="admin")
    wid = ws["id"]
    for _ in range(3):
        sqlite_platform.ctx.audit_event("system", wid, "controller.cycle", wid)
    sqlite_platform.ctx.audit_event("admin", wid, "rule.published", "rule/1")

    rows = sqlite_platform.ctx.audit.list(
        wid, limit=2, exclude_actions=["controller.cycle"])
    assert rows[0]["action"] == "rule.published"
    assert all(row["action"] != "controller.cycle" for row in rows)


def test_metrics_unrouted_excludes_routine_controller_heartbeat(platform):
    wid = seed_workspace(platform)
    platform.events.emit("controller.converged", wid, "system", "controller",
                         wid, payload={"converged": True})
    platform.dispatcher.dispatch(worker_id="noise-test")
    rows = [row for row in platform.ctx.repo.list("event", wid)
            if row.get("delivery") == "no_subscribers"]
    expected = sum(1 for row in rows
                   if row.get("type") != "controller.converged")
    metrics = platform.metrics(wid, "admin")["indicators"]
    assert metrics["events_unrouted"] == expected
