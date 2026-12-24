"""G03: acceptance matrix must remain honest when no live env is connected."""
from __future__ import annotations

import json

from onto_platform.application.connector_acceptance import (
    CONNECTOR_KINDS, DIMENSIONS, acceptance_report,
)


def test_connector_acceptance_marks_unconnected_environment_pending(monkeypatch):
    monkeypatch.delenv("ONTO_QUERY_PROFILES", raising=False)
    monkeypatch.delenv("ONTO_G03_REST_BASE_URL", raising=False)
    report = acceptance_report()
    assert [row["kind"] for row in report["kinds"]] == list(CONNECTOR_KINDS)
    assert report["live_checks_run"] is False
    assert report["pending_count"] > 0
    for row in report["kinds"]:
        assert row["status"] == "pending_live_verification"
        assert row["live_environment"]["connected"] is False
        assert [check["id"] for check in row["checks"]] == [
            key for key, _ in DIMENSIONS]
        assert all(check["status"] != "verified" for check in row["checks"])


def test_connector_acceptance_never_exposes_connection_secrets(monkeypatch):
    secret = "do-not-leak-this-secret"
    monkeypatch.setenv("ONTO_QUERY_PROFILES", json.dumps({
        "fees": {"workspace_id": "wid", "kind": "mysql",
                 "connection": {"host": "db.internal", "password": secret}},
    }))
    report = acceptance_report()
    serialized = json.dumps(report)
    assert secret not in serialized
    assert "db.internal" not in serialized
    mysql = next(row for row in report["kinds"] if row["kind"] == "mysql")
    assert mysql["live_environment"] == {
        "connected": True, "matching_profiles": 1}
    assert mysql["status"] == "pending_live_verification"
    # Presence of a profile is not a live verification.
    assert all(check["status"] != "verified" for check in mysql["checks"])
