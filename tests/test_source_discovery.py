"""M04.1 connection discovery snapshots, paging, limits and safe failures."""

from __future__ import annotations

import json
import sqlite3

import pytest

from onto_platform.application.source_discovery import SourceDiscovery, discovery_contract
from onto_platform.errors import ConnectorError, ValidationError


def _datasource(platform, wid):
    return platform.ctx.repo.list("datasource", wid)[0]


def test_static_discovery_paginates_same_snapshot_masks_samples_and_dedupes(platform, workspace_id):
    assert discovery_contract()["schema"] == "onto.source-discovery/1"
    source = _datasource(platform, workspace_id)
    first = platform.data.discover(workspace_id, "admin", source["id"], limit=1)
    assert first["status"] == "ok" and first["total_assets"] == 3
    assert len(first["assets"]) == 1 and first["next_cursor"]
    ref = first["snapshot_ref"]
    assert first["denied_count"] == 0
    page1 = first["assets"][0]
    assert page1["sample_limit"] == 1 and len(page1["sample"]) == 1
    assert page1["columns"] and page1["asset_id"].startswith("asset_")
    if page1["name"] == "vehicles":
        assert page1["sample"][0]["plate"] == "***"
        assert page1["sample"][0]["balance"] == 100
    names = [page1["name"]]
    cursor = first["next_cursor"]
    while cursor:
        page = platform.data.discover(workspace_id, "admin", source["id"], cursor=cursor)
        assert page["snapshot_ref"] == ref
        names.extend(row["name"] for row in page["assets"])
        cursor = page["next_cursor"]
    assert names == ["vehicles", "stations", "transactions"]
    again = platform.data.discover(workspace_id, "admin", source["id"], limit=1)
    assert again["snapshot_ref"] == ref
    assert again["assets"][0]["asset_id"] == page1["asset_id"]
    with pytest.raises(ValidationError, match="read-only"):
        platform.data.discover(workspace_id, "admin", source["id"],
                               {"read_only": False})


def test_sqlite_discovery_reads_tables_columns_keys_timestamps_and_limited_masked_samples(
        platform, workspace_id, tmp_path):
    db = tmp_path / "source.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE vehicles (id INTEGER PRIMARY KEY, plate TEXT, updated_at TEXT)")
    conn.execute("INSERT INTO vehicles VALUES (1, '鲁A12345', '2026-12-20T10:00:00Z')")
    conn.execute("INSERT INTO vehicles VALUES (2, '鲁B67890', '2026-12-21T10:00:00Z')")
    conn.execute("CREATE TABLE api_tokens (id INTEGER PRIMARY KEY, token TEXT)")
    conn.execute("INSERT INTO api_tokens VALUES (1, 'secret-token-value')")
    conn.commit()
    conn.close()
    source = platform.data.connect_source(
        workspace_id, "admin", "本地库", "sqlite", config={"path": str(db), "credential_ref": "env:DB_KEY"},
        assets=[], test_connection=True)
    result = platform.data.discover(workspace_id, "admin", source["id"],
                                    {"include": ["*"], "max_assets": 10}, limit=10)
    by_name = {row["name"]: row for row in result["assets"]}
    assert set(by_name) >= {"vehicles", "api_tokens"}
    vehicles = by_name["vehicles"]
    assert vehicles["asset_kind"] == "table"
    assert {c["name"] for c in vehicles["columns"]} == {"id", "plate", "updated_at"}
    assert vehicles["keys"] == ["id"]
    assert vehicles["sample_count"] == 2 and len(vehicles["sample"]) == 2
    assert vehicles["sample"][0]["plate"] == "***"
    assert vehicles["truncated"] is False
    assert vehicles["updated_at_field"] == "updated_at"
    assert vehicles["updated_at"] == "2026-12-21T10:00:00Z"
    assert by_name["api_tokens"]["sample"][0]["token"] == "***"
    limited = platform.data.discover(workspace_id, "admin", source["id"],
                                    {"include": ["vehicles"]}, limit=1)
    assert limited["total_assets"] == 1
    assert limited["assets"][0]["sample_count"] == 1
    assert limited["assets"][0]["truncated"] is True
    bad = platform.data.connect_source(
        workspace_id, "admin", "bad", "sqlite",
        config={"path": str(db), "password": "raw"}, assets=[], test_connection=False)
    with pytest.raises(ValidationError, match="raw secret"):
        platform.data.discover(workspace_id, "admin", bad["id"])


def _make_rest_source(platform, wid):
    return platform.data.connect_source(
        wid, "admin", "REST 数据", "rest", config={"base_url": "http://127.0.0.1:9"},
        assets=[{"name": "ok", "config": {"path": "/ok"}},
                {"name": "denied", "config": {"path": "/denied"}},
                {"name": "slow", "config": {"path": "/slow"}}],
        test_connection=False)


class _FakeConnector:
    def __init__(self, mode="deny"):
        self.mode = mode

    def test(self):
        if self.mode == "expired":
            raise ConnectorError("credential expired")
        return True

    def fetch(self, asset):
        if asset.get("path") == "/denied":
            raise PermissionError("permission denied")
        if asset.get("path") == "/slow":
            raise TimeoutError("timed out")
        return [{"id": 1, "password": "secret-value"}, {"id": 2, "password": "secret-2"}]


def test_partial_denial_timeout_keeps_other_assets_and_cursor(platform, workspace_id, monkeypatch):
    source = _make_rest_source(platform, workspace_id)
    monkeypatch.setattr("onto_platform.application.data_usecases._source_connector",
                        lambda *a, **k: _FakeConnector("deny"))
    result = platform.data.discover(workspace_id, "admin", source["id"], limit=1)
    assert result["status"] == "partial" and result["timeout_count"] == 1
    names = [row["name"] for row in result["assets"]]
    assert "denied" not in names and "denied_count" not in json.dumps(result["assets"])
    assert result["denied_count"] == 1
    assert result["next_cursor"]
    ref = result["snapshot_ref"]
    cursor = result["next_cursor"]
    seen = names
    while cursor:
        page = platform.data.discover(workspace_id, "admin", source["id"], cursor=cursor)
        assert page["snapshot_ref"] == ref
        seen.extend(row["name"] for row in page["assets"])
        cursor = page["next_cursor"]
    assert "ok" in seen and "slow" in seen and "denied" not in seen
    assert any(row["name"] == "slow" and row["read_status"] == "timeout"
               for row in platform.data.discover(workspace_id, "admin", source["id"], limit=10)["assets"])
    # Repeating the initial scan does not add another asset row.
    repeat = platform.data.discover(workspace_id, "admin", source["id"], limit=1)
    assert repeat["snapshot_ref"] == ref
    assert repeat["total_assets"] == 2 and len(repeat["assets"]) == 1


def test_expired_credential_returns_only_update_reference_action(platform, workspace_id, monkeypatch):
    source = _make_rest_source(platform, workspace_id)
    monkeypatch.setattr("onto_platform.application.data_usecases._source_connector",
                        lambda *a, **k: _FakeConnector("expired"))
    result = platform.data.discover(workspace_id, "admin", source["id"])
    assert result["snapshot_ref"] is None and result["assets"] == []
    assert result["status"] == "credential_expired"
    assert result["next_action"]["action"] == "update_credential_ref"
    assert "credential" in result["next_action"]["message"]
    assert "password" not in json.dumps(result, ensure_ascii=False)


def test_source_discovery_http_and_cursor_validation(platform, workspace_id, http_server):
    from conftest import http_get, http_post
    base, wid = http_server
    source = _datasource(platform, wid)
    status, desc = http_get(base, f"/api/workspaces/{wid}/sources/describe?user=admin")
    assert status == 200 and desc["schema"] == "onto.source-discovery/1"
    status, first = http_post(base, f"/api/workspaces/{wid}/sources/discover?user=admin",
                              {"connection_ref": source["id"], "limit": 1})
    assert status == 200 and first["next_cursor"] and first["snapshot_ref"]
    status, second = http_post(base, f"/api/workspaces/{wid}/source/discover?user=admin",
                               {"connection_ref": source["id"], "cursor": first["next_cursor"]})
    assert status == 200 and second["snapshot_ref"] == first["snapshot_ref"]
    with pytest.raises(ValidationError):
        platform.data.discover(workspace_id, "admin", source["id"], cursor="bad-cursor")
    with pytest.raises(ValidationError, match="another connection"):
        other = _datasource(platform, workspace_id)
        platform.data.discover(workspace_id, "admin", other["id"] + "x",
                               cursor=second["next_cursor"] or first["next_cursor"])
