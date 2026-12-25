"""M07.2 inbound event accept, dedupe, quarantine, subscriptions and replay."""

from __future__ import annotations

import json

import pytest

from onto_platform.application.event_transport import event_transport_contract
from onto_platform.errors import AccessDeniedError, ValidationError
from conftest import http_post, seed_workspace


EVENT_TYPE = "traffic.vehicle_entered"


class RecordingTransport:
    def __init__(self, fail_urls=()):
        self.fail_urls = set(fail_urls)
        self.calls = []

    def __call__(self, url, body, headers, timeout):
        self.calls.append({"url": url, "body": json.loads(body.decode()),
                           "headers": dict(headers)})
        return 500 if url in self.fail_urls else 200


def _schema(platform, wid, version=1):
    return platform.event_schemas.register(
        wid, "admin", EVENT_TYPE, version,
        {"plate": {"type": "string", "required": True},
         "speed": {"type": "number"}},
        compatibility="backward")


def _body(plate="鲁A12345", speed=80):
    return {"event_type": EVENT_TYPE, "object_key": "Vehicle/V001",
            "occurred_at": "2026-12-25T10:00:00+08:00", "payload": {
                "plate": plate, "speed": speed}}


def test_accept_union_dedupe_duplicate_payload_conflict_and_metadata(platform):
    assert event_transport_contract()["schema"] == "onto.event-transport/1"
    wid = seed_workspace(platform)
    _schema(platform, wid)
    transport = RecordingTransport()
    platform.webhooks.transport = transport
    sub = platform.event.subscribe(
        wid, "admin", "event sink", [EVENT_TYPE], "https://hooks.example.test/events",
        "s3cret", max_attempts=2)
    first = platform.event.accept(wid, "admin", "sensor:gate-1", "evt-1", 1, _body())
    assert first["duplicate"] is False and first["quarantined"] is False
    assert first["delivery_status"] == "delivered"
    assert len(transport.calls) == 1
    assert transport.calls[0]["headers"]["X-Onto-Event-Id"] == "evt-1"
    receipt = platform.event.get_receipt(wid, "admin", first["receipt_ref"])
    assert receipt["source_ref"] == "sensor:gate-1" and receipt["event_id"] == "evt-1"
    assert receipt["event_type"] == EVENT_TYPE and receipt["schema_version"] == 1
    assert receipt["object_key"] == "Vehicle/V001"
    assert receipt["occurred_at"].startswith("2026-12-25T02:00:00")
    assert receipt["dedupe_key"] == f"{wid}:sensor:gate-1:evt-1"
    assert receipt["event_digest"]
    deliveries = platform.event.deliveries(wid, "admin", first["receipt_ref"])
    assert len(deliveries) == 1 and deliveries[0]["status"] == "delivered"
    assert deliveries[0]["subscription_ref"] == sub["subscription_ref"]

    duplicate = platform.event.accept(wid, "admin", "sensor:gate-1", "evt-1", 1, _body())
    assert duplicate["duplicate"] is True and duplicate["receipt_ref"] == first["receipt_ref"]
    assert len(transport.calls) == 1
    assert len(platform.event.deliveries(wid, "admin", first["receipt_ref"])) == 1

    conflict = platform.event.accept(
        wid, "admin", "sensor:gate-1", "evt-1", 1, _body(plate="鲁B99999", speed=99))
    assert conflict["quarantined"] is True and conflict["delivery_status"] == "quarantined"
    assert conflict["reason"] == "dedupe_conflict" and conflict["quarantine_ref"]
    quarantine = platform.event.list_quarantine(wid, "admin")
    assert any(row["quarantine_ref"] == conflict["quarantine_ref"]
               and row["reason"] == "dedupe_conflict" for row in quarantine)
    assert len(transport.calls) == 1
    with pytest.raises(ValidationError):
        platform.event.accept(wid, "admin", "sensor:gate-1", "evt-invalid", 1,
                              {"event_type": EVENT_TYPE, "payload": {"speed": 1}})


def test_unknown_schema_version_is_quarantined_without_delivery(platform):
    wid = seed_workspace(platform)
    _schema(platform, wid, 1)
    transport = RecordingTransport()
    platform.webhooks.transport = transport
    platform.event.subscribe(wid, "admin", "sink", [EVENT_TYPE],
                             "https://hooks.example.test/events")
    result = platform.event.accept(wid, "admin", "sensor:gate-1", "evt-unknown",
                                   99, _body())
    assert result["delivery_status"] == "quarantined" and result["quarantined"] is True
    assert result["reason"] == "unknown_schema_version"
    receipt = platform.event.get_receipt(wid, "admin", result["receipt_ref"])
    assert receipt["quarantined"] is True and receipt["delivery_refs"] == []
    assert transport.calls == []
    quarantines = platform.event.list_quarantine(wid, "admin")
    assert any(row["reason"] == "unknown_schema_version"
               and row["event_id"] == "evt-unknown" for row in quarantines)


def test_failure_isolated_bounded_retry_dead_letter_manual_replay_keeps_event_id(platform):
    wid = seed_workspace(platform)
    _schema(platform, wid)
    bad_url = "https://hooks.example.test/fail"
    transport = RecordingTransport(fail_urls={bad_url})
    platform.webhooks.transport = transport
    good = platform.event.subscribe(wid, "admin", "good", [EVENT_TYPE],
        "https://hooks.example.test/good", max_attempts=2)
    bad = platform.event.subscribe(wid, "admin", "bad", [EVENT_TYPE], bad_url,
                                   max_attempts=2)
    first = platform.event.accept(wid, "admin", "sensor:gate-2", "evt-2", 1, _body())
    assert first["delivery_status"] == "failed"
    deliveries = platform.event.deliveries(wid, "admin", first["receipt_ref"])
    by_sub = {row["subscription_ref"]: row for row in deliveries}
    assert by_sub[good["subscription_ref"]]["status"] == "delivered"
    assert by_sub[bad["subscription_ref"]]["status"] == "failed"
    assert by_sub[bad["subscription_ref"]]["attempts"] == 1
    second = platform.event.dispatch(wid, "admin", receipt_ref=first["receipt_ref"])
    assert second["delivered"] == 0 and second["dead"] == 1
    dead_row = platform.event.deliveries(wid, "admin", first["receipt_ref"])
    assert {row["subscription_ref"]: row["status"] for row in dead_row}[bad["subscription_ref"]] == "dead"
    assert len(transport.calls) == 3

    # Manual replay preserves the original event ID and can retry only the dead subscription.
    platform.webhooks.transport = RecordingTransport()
    replay = platform.event.replay(wid, "admin", first["receipt_ref"],
                                   subscription_ref=bad["subscription_ref"])
    assert replay["event_id"] == "evt-2" and replay["original_event_id_preserved"] is True
    replayed = platform.event.dispatch(wid, "admin", receipt_ref=first["receipt_ref"])
    assert replayed["delivered"] == 1
    assert platform.webhooks.transport.calls[-1]["headers"]["X-Onto-Event-Id"] == "evt-2"
    assert platform.webhooks.transport.calls[-1]["body"]["id"] == "evt-2"


def test_revoked_subscription_never_sends_pending_delivery_and_permission_is_checked(platform):
    wid = seed_workspace(platform)
    _schema(platform, wid)
    transport = RecordingTransport()
    platform.webhooks.transport = transport
    platform.workspaces.add_member(wid, "viewer", "viewer", "admin")
    with pytest.raises(AccessDeniedError):
        platform.event.subscribe(wid, "viewer", "bad", [EVENT_TYPE],
                                 "https://hooks.example.test/no")
    sub = platform.event.subscribe(wid, "admin", "revokable", [EVENT_TYPE],
                                   "https://hooks.example.test/revoke")
    accepted = platform.event.accept(wid, "admin", "sensor:gate-3", "evt-3", 1,
                                     _body(), auto_dispatch=False)
    assert accepted["delivery_status"] == "queued" and transport.calls == []
    revoked = platform.event.revoke_subscription(wid, "admin", sub["subscription_ref"])
    assert revoked["active"] is False and revoked["revoked_at"]
    result = platform.event.dispatch(wid, "admin", receipt_ref=accepted["receipt_ref"])
    assert result["revoked"] == 1 and transport.calls == []
    rows = platform.event.deliveries(wid, "admin", accepted["receipt_ref"])
    assert rows and rows[0]["status"] == "revoked"
    other = platform.event.accept(wid, "admin", "sensor:gate-3", "evt-4", 1, _body())
    assert other["delivery_status"] == "accepted_no_subscription"
    assert transport.calls == []


def test_event_transport_http_roundtrip(platform, http_server):
    wid = seed_workspace(platform)
    _schema(platform, wid)
    transport = RecordingTransport()
    platform.webhooks.transport = transport
    platform.event.subscribe(wid, "admin", "http sink", [EVENT_TYPE],
                             "https://hooks.example.test/http")
    base, _ = http_server
    status, result = http_post(base, f"/api/workspaces/{wid}/event/accept?user=admin", {
        "source_ref": "sensor:http", "event_id": "evt-http", "schema_version": 1,
        "body": _body()})
    assert status == 200, result
    assert result["delivery_status"] == "delivered"
    status, receipt = http_post(base, f"/api/workspaces/{wid}/event/accept?user=admin", {
        "source_ref": "sensor:http", "event_id": "evt-http", "schema_version": 1,
        "body": _body()})
    assert status == 200 and receipt["duplicate"] is True
    assert len(transport.calls) == 1
