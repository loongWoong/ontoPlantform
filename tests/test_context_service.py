"""M02.2 task context resolution, ambiguity and authorization re-checks."""

from __future__ import annotations

from datetime import timedelta

import pytest

from onto_platform.application.context_service import context_contract
from onto_platform.errors import AccessDeniedError, ConcurrencyConflictError, ValidationError
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta


def add_duplicate_station(platform, wid):
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=(ObjectUpsert(
        type="TollStation", id="ST003",
        properties={"name": "济南西收费站", "status": "free"}),)))


def test_resolve_ambiguous_same_name_pauses_and_never_queries(platform, workspace_id):
    contract = context_contract()
    assert contract["schema"] == "onto.interaction-context/1"
    assert contract["time"].startswith("left-closed/right-open")
    add_duplicate_station(platform, workspace_id)
    result = platform.context.resolve(
        workspace_id, "admin", "task-ambiguous", ["济南西收费站"],
        {"time_window": {"from": "2026-11-25T00:00:00+08:00",
                         "to": "2026-12-25T00:00:00+08:00"}},
        timezone="Asia/Shanghai")
    assert result["state"] == "needs_disambiguation"
    assert result["query_submitted"] is False
    assert result["focus"] == []
    assert {choice["ref"] for choice in result["choices"]} == {
        "TollStation/ST001", "TollStation/ST003"}
    assert {choice["id"] for choice in result["choices"]} == {"ST001", "ST003"}
    assert result["version"] == 1
    assert result["workspace_ref"].endswith(workspace_id)
    with pytest.raises(ValidationError, match="resolve or select"):
        platform.context.read(workspace_id, "admin", result["context_ref"])


def test_select_then_followup_last_month_keeps_object_and_time_boundary(platform, workspace_id, monkeypatch):
    monkeypatch.setattr(platform.ctx, "clock",
                        lambda: "2026-12-25T00:00:00+00:00")
    add_duplicate_station(platform, workspace_id)
    first = platform.context.resolve(
        workspace_id, "admin", "task-follow", ["济南西收费站"])
    assert first["state"] == "needs_disambiguation"
    chosen = platform.context.resolve(
        workspace_id, "admin", "task-follow",
        selection=["TollStation/ST001"],
        filters={"time_window": {"relative": "last_month"}},
        timezone="Asia/Shanghai")
    assert chosen["state"] == "ready" and chosen["version"] == first["version"] + 1
    assert chosen["focus_refs"] == ["TollStation/ST001"]
    assert chosen["focus"][0]["id"] == "ST001"
    assert chosen["focus"][0]["label"] == "济南西收费站"
    window = chosen["filters"]["time_window"]
    assert window["from"] == "2026-11-25T08:00:00+08:00"
    assert window["to"] == "2026-12-25T08:00:00+08:00"
    assert window["boundary"] == "left_closed_right_open"
    # Right-open window: exactly 30 days, ending at the supplied clock.
    from datetime import datetime
    start = datetime.fromisoformat(window["from"])
    end = datetime.fromisoformat(window["to"])
    assert end - start == timedelta(days=30)
    assert chosen["query_submitted"] is False
    assert chosen["filters"]["time_window"] == window

    # An old page must not be applied after a newer resolution.
    with pytest.raises(ConcurrencyConflictError, match="stale context"):
        platform.context.read(workspace_id, "admin", first["context_ref"])
    page = platform.context.read(workspace_id, "admin", chosen["context_ref"],
                                 cursor=0, limit=1)
    assert page["total"] == 1 and page["next_cursor"] is None
    assert page["items"][0]["ref"] == "TollStation/ST001"
    assert page["items"][0]["id"] == "ST001"
    assert page["evidence_summary"]["returned"] == 1
    semantics = platform.context.semantics(
        workspace_id, "admin", chosen["context_ref"])["semantics"]
    assert "TollStation" in semantics
    assert "name" in semantics["TollStation"]["properties"]
    assert platform.context.get(
        workspace_id, "admin", chosen["context_ref"])["context_ref"] == chosen["context_ref"]


def test_revoked_actor_cannot_resolve_old_context(platform, workspace_id):
    platform.workspaces.add_member(workspace_id, "bob", "viewer", "admin")
    context = platform.context.resolve(
        workspace_id, "bob", "task-revoke", ["TollStation/ST001"])
    assert context["state"] == "ready"
    assert platform.context.read(
        workspace_id, "bob", context["context_ref"])["total"] == 1
    platform.workspaces.remove_member(workspace_id, "bob", "admin")
    with pytest.raises(AccessDeniedError):
        platform.context.get(workspace_id, "bob", context["context_ref"])
    with pytest.raises(AccessDeniedError):
        platform.context.read(workspace_id, "bob", context["context_ref"])


def test_context_http_routes(platform, workspace_id, http_server):
    from conftest import http_post
    base, wid = http_server
    status, resolved = http_post(
        base, f"/api/workspaces/{wid}/context/resolve?user=admin",
        {"task_id": "task-http", "focus_refs": ["TollStation/ST001"]})
    assert status == 200 and resolved["state"] == "ready"
    status, page = http_post(
        base, f"/api/workspaces/{wid}/context/read?user=admin",
        {"context_ref": resolved["context_ref"]})
    assert status == 200 and page["items"][0]["id"] == "ST001"
    status, got = http_post(
        base, f"/api/workspaces/{wid}/contexts/get?user=admin",
        {"context_ref": resolved["context_ref"], "include_semantics": True})
    assert status == 200 and "TollStation" in got["semantics"]
