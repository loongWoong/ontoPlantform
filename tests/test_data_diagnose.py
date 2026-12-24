"""F02: datasource metadata, field drift, quality, connection and read-only diagnosis."""

from __future__ import annotations

import copy

import pytest

from onto_platform.errors import AccessDeniedError, ConnectorError
from tests.conftest import http_get, http_post


def _source(platform, wid):
    return next(s for s in platform.data.list_sources(wid, "admin")
                if s["name"] == "交易库")


def test_diagnose_classifies_configured_bound_executed_and_quality(platform, workspace_id):
    source = _source(platform, workspace_id)
    result = platform.data.diagnose_source(
        workspace_id, "admin", source["id"])
    assert result["connection"]["ok"] is True
    assert result["states"] == {
        "configured": True, "bound": True, "executed_success": True}
    assert result["previous_snapshot"] is False
    assets = {asset["name"]: asset for asset in result["assets"]}
    assert set(assets) == {"vehicles", "stations", "transactions"}
    assert assets["vehicles"]["row_count"] == 2
    assert assets["vehicles"]["column_types"] == {
        "vid": "string", "plate": "string", "balance": "integer"}
    assert assets["vehicles"]["column_details"][0] == {
        "name": "vid", "type": "string", "non_null": 2, "null_count": 0}
    assert assets["vehicles"]["samples"]["plate"] == ["鲁A12345", "鲁B67890"]
    assert assets["vehicles"]["sample_rows"][0]["vid"] == "V001"

    projections = [item for item in result["bindings"]
                   if item["kind"] == "projection"]
    assert len(projections) == 1
    assert projections[0]["name"] == "主数据投影"
    assert projections[0]["status"] == "succeeded"
    assert projections[0]["last_run"]["objects_upserted"] == 4
    assert projections[0]["issues"] == []
    assert projections[0]["quality"]["missing_ids"] == 0
    assert projections[0]["quality"]["duplicate_ids"] == 0
    assert result["field_changes"][0]["baseline"] is True
    assert result["field_changes"][0]["added"] == []
    assert result["issues"] == []
    assert result["read_only"]["ok"] is True
    assert result["read_only"]["runtime_unchanged"] is True
    assert result["read_only"]["before"] == result["read_only"]["after"]

    # Diagnosis writes only its own snapshot/audit entry, never runtime objects.
    gateway = platform.ctx.gateway_for(workspace_id)
    assert len(gateway.find_objects("Vehicle", report=True)["objects"]) == 2
    assert len(gateway.find_objects("TollStation", report=True)["objects"]) == 2


def test_second_diagnose_reports_added_removed_changed_and_duplicate_fields(
        platform, workspace_id):
    source = _source(platform, workspace_id)
    first = platform.data.diagnose_source(workspace_id, "admin", source["id"])
    assert first["previous_snapshot"] is False

    assets = copy.deepcopy(source["assets"])
    rows = assets["vehicles"]["config"]["rows"]
    for row in rows:
        row.pop("plate", None)
        row["score"] = "high"
    rows.append({"vid": "V001", "score": "high", "balance": "not-a-number"})
    updated = platform.data.update_source(
        workspace_id, "admin", source["id"],
        assets=[assets[name] for name in ("vehicles", "stations", "transactions")])
    assert updated["id"] == source["id"]

    second = platform.data.diagnose_source(workspace_id, "admin", source["id"])
    assert second["previous_snapshot"] is True
    changes = {item["asset"]: item for item in second["field_changes"]}
    assert changes["vehicles"]["baseline"] is False
    assert changes["vehicles"]["added"] == ["score"]
    assert changes["vehicles"]["removed"] == ["plate"]
    assert {"column": "balance", "before": "integer", "after": "string"} in (
        changes["vehicles"]["type_changes"])
    projection = next(item for item in second["bindings"]
                      if item["kind"] == "projection")
    messages = " ".join(item["message"] for item in projection["issues"])
    assert "plate" in messages and "不在数据表" in messages
    assert projection["quality"]["duplicate_ids"] == 1
    assert any(item["kind"] == "projection" and item["severity"] == "error"
               for item in second["issues"])


def test_unbound_source_has_no_fabricated_binding_or_run(tmp_path, platform, workspace_id):
    source = platform.data.connect_source(
        workspace_id, "admin", "孤立静态源", "static",
        assets=[{"name": "rows", "config": {"rows": [
            {"id": 1, "value": "A"}, {"id": 2, "value": "B"}]}}])
    result = platform.data.diagnose_source(
        workspace_id, "admin", source["id"])
    assert result["connection"]["ok"] is True
    assert result["states"] == {
        "configured": True, "bound": False, "executed_success": False}
    assert result["bindings"] == []
    assert result["field_changes"][0]["baseline"] is True
    assert result["assets"][0]["columns"] == ["id", "value"]
    assert result["read_only"]["runtime_unchanged"] is True


def test_failed_connection_is_reported_not_hidden(tmp_path, platform, workspace_id):
    source = platform.data.connect_source(
        workspace_id, "admin", "断开的 SQLite", "sqlite",
        config={"path": str(tmp_path / "missing-dir" / "data.db")},
        assets=[{"name": "rows", "config": {"query": "SELECT 1"}}],
        test_connection=False)
    result = platform.data.diagnose_source(
        workspace_id, "admin", source["id"])
    assert result["connection"]["ok"] is False
    assert result["connection"]["error"]
    assert result["states"]["configured"] is True
    assert result["assets"] == []
    assert result["issues"][0]["kind"] == "connection"
    assert result["read_only"] is None


def test_diagnose_is_editor_only_and_http_accessible(http_server, platform):
    base, wid = http_server
    source = _source(platform, wid)
    platform.workspaces.add_member(wid, "viewer1", "viewer", "admin")
    with pytest.raises(AccessDeniedError):
        platform.data.diagnose_source(wid, "viewer1", source["id"])
    status, result = http_post(
        base, f"/api/workspaces/{wid}/datasources/{source['id']}/diagnose",
        {"sample_limit": 1})
    assert status == 200
    assert result["connection"]["ok"] is True
    assert result["states"]["executed_success"] is True
    assert len(result["assets"][0]["sample_rows"]) == 1
