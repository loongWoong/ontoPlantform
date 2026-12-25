"""M06.2 point-in-time twin replay, event ordering and simulation isolation."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

import pytest

from onto_platform.application.execution_ledger import ExecutionLedger
from onto_platform.application.twin_replay import twin_replay_contract
from onto_platform.errors import ValidationError
from conftest import http_get, http_post, seed_workspace


def _now(platform):
    return datetime.fromisoformat(platform.ctx.clock().replace("Z", "+00:00")).astimezone(timezone.utc)


def _at(base, seconds):
    return (base + timedelta(seconds=seconds)).isoformat(timespec="seconds")


def test_replay_shows_current_state_source_timestamps_as_of_and_state_diff(platform):
    assert twin_replay_contract()["schema"] == "onto.twin-replay/1"
    wid = seed_workspace(platform)
    ref = "Vehicle/V001"
    current = platform.ctx.gateway_for(wid).get_object(ref)
    assert current["properties"]["balance"] == 100
    now = _now(platform)
    first = platform.twin.record_event(
        wid, "admin", ref, _at(now, 1), {"balance": 60},
        source="sensor:a", captured_at=_at(now, 0))
    second = platform.twin.record_event(
        wid, "admin", ref, _at(now, 2), {"balance": 80},
        source="sensor:b", captured_at=_at(now, 0))
    mid = platform.twin.replay(wid, "admin", ref, _at(now, 1.5))
    assert mid["state"]["properties"]["balance"] == 60
    assert mid["current_state"]["properties"]["balance"] == 100
    assert any(row["field"] == "balance" and row["before"] == 100
               and row["after"] == 60 for row in mid["state_diff"]["fields"])
    assert mid["state_diff"]["changed_count"] >= 1
    assert any(event["source"] == "sensor:a" for event in mid["events"])
    assert all(event["effective_at"] and event["captured_at"]
               for event in mid["events"])
    assert first["event_ref"] in mid["event_refs"]
    assert second["event_ref"] not in mid["event_refs"]
    later = platform.twin.replay(wid, "admin", ref, _at(now, 2.5))
    assert later["state"]["properties"]["balance"] == 80
    diff = platform.twin.diff(wid, "admin", ref, _at(now, 1.5), _at(now, 2.5))
    assert diff["changed_count"] == 1 and diff["fields"][0]["field"] == "balance"
    assert diff["fields"][0]["before"] == 60 and diff["fields"][0]["after"] == 80
    assert platform.twin.replay(wid, "admin", ref)["state"]["properties"]["balance"] == 100
    with pytest.raises(ValidationError):
        platform.twin.record_event(wid, "admin", ref, _at(now, 1), {"not_a_prop": 1})
    # The replay never changed the live object.
    assert platform.ctx.gateway_for(wid).get_object(ref)["properties"]["balance"] == 100


def test_late_old_event_does_not_override_newer_and_same_time_conflict_is_uncertain(platform):
    wid = seed_workspace(platform)
    ref = "Vehicle/V001"
    now = _now(platform)
    # Newer event arrives first; the older event arrives late.
    newer = platform.twin.record_event(
        wid, "admin", ref, _at(now, -1), {"balance": 70}, source="sensor:new")
    older = platform.twin.record_event(
        wid, "admin", ref, _at(now, -2), {"balance": 40}, source="sensor:old")
    replayed = platform.twin.replay(wid, "admin", ref)
    assert replayed["state"]["properties"]["balance"] == 70
    assert older["captured_at"] >= newer["captured_at"]
    ordering = [event["effective_at"] for event in replayed["events"]
                if event.get("kind") == "twin_event"]
    assert ordering == sorted(ordering)

    same_time = _at(now, 5)
    a = platform.twin.record_event(wid, "admin", ref, same_time, {"balance": 10},
                                   source="sensor:x", event_seq=77)
    b = platform.twin.record_event(wid, "admin", ref, same_time, {"balance": 20},
                                   source="sensor:y", event_seq=77)
    conflicted = platform.twin.replay(wid, "admin", ref, _at(now, 6))
    assert conflicted["uncertain"] is True
    assert conflicted["uncertainty"]
    assert any(row["field"] == "balance" and set(row["values"]) == {10, 20}
               for row in conflicted["conflicts"])
    assert {a["event_ref"], b["event_ref"]} <= set(conflicted["event_refs"])


def test_scenario_simulation_is_isolated_and_leaves_live_state_and_execution_ledger_unchanged(platform):
    wid = seed_workspace(platform)
    ref = "TollStation/ST001"
    gateway = platform.ctx.gateway_for(wid)
    before = copy.deepcopy(gateway.get_object(ref))
    executions_before = len(ExecutionLedger(platform.ctx).list(wid, "admin"))
    result = platform.twin.replay(wid, "admin", ref, scenario={
        "name": "模拟停站", "changes": {"status": "closed"}})
    assert result["state"]["properties"]["status"] == before["properties"]["status"]
    assert result["simulation_ref"].startswith("twin_simulation_")
    assert result["simulation"]["noSideEffects"] is True
    assert result["simulated_state"]["properties"]["status"] == "closed"
    assert gateway.get_object(ref) == before
    assert len(ExecutionLedger(platform.ctx).list(wid, "admin")) == executions_before
    stored = platform.twin.get_simulation(wid, "admin", result["simulation_ref"])
    assert stored["isolated"] is True and stored["no_side_effects"] is True
    assert stored["state"]["properties"]["status"] == "closed"
    # A second replay without scenario still sees the production state.
    assert platform.twin.replay(wid, "admin", ref)["state"]["properties"]["status"] == before["properties"]["status"]


def test_twin_replay_http_roundtrip(platform, http_server):
    base, wid = http_server
    ref = "Vehicle/V001"
    now = _now(platform)
    status, event = http_post(base, f"/api/workspaces/{wid}/twin/events?user=admin", {
        "object_ref": ref, "effective_at": _at(now, 1),
        "properties": {"balance": 44}, "source": "http:sensor"})
    assert status == 200 and event["event_ref"]
    status, replayed = http_post(base, f"/api/workspaces/{wid}/twin/replay?user=admin", {
        "object_ref": ref, "as_of": _at(now, 2)})
    assert status == 200 and replayed["state"]["properties"]["balance"] == 44
    status, events = http_get(base, f"/api/workspaces/{wid}/twin/events?object_ref={ref}&user=admin")
    assert status == 200 and any(row.get("event_ref") == event["event_ref"] for row in events)
    status, simulation = http_post(base, f"/api/workspaces/{wid}/twin/replay?user=admin", {
        "object_ref": ref, "scenario": {"name": "dry", "changes": {"balance": 1}}})
    assert status == 200 and simulation["simulation_ref"]
    status, got = http_get(
        base, f"/api/workspaces/{wid}/twin/simulations/{simulation['simulation_ref']}?user=admin")
    assert status == 200 and got["isolated"] is True
