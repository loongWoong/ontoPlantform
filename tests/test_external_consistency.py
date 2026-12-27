"""G05: external reads expose their real consistency boundary and read window."""

from __future__ import annotations

from contextlib import closing
import sqlite3

import pytest

from examples.highway_settlement.zero_etl import PARAMS, bind_route, setup


@pytest.fixture
def route(platform, tmp_path):
    wid, aid, spec = setup(platform, tmp_path)
    bind_route(platform, wid, aid, spec)
    return platform, wid, aid, tmp_path


def _run(trace, **kwargs):
    platform, wid, aid, _tmp = trace
    return platform.applications.run_query(
        wid, aid, "admin", "route", PARAMS, **kwargs)


def test_multi_source_reads_declare_independent_reads_and_each_step_time(route):
    result = _run(route)
    meta = result["meta"]
    assert meta["consistency"] == "independent_reads"
    detail = meta["consistency_detail"]
    assert detail["mode"] == "independent_reads"
    assert detail["transactional_snapshot"] is False
    assert detail["source_count"] == 2
    assert {source["name"] for source in detail["sources"]} == {"passes", "路网"}
    assert detail["read_count"] == 3
    assert [read["asset"] for read in detail["reads"]] == [
        "passes", "gantries", "sections"]
    assert [read["path"] for read in detail["reads"]] == [
        [], ["enters"], ["enters", "has_gantry"]]
    assert all(read["read_at"] for read in detail["reads"])
    assert all(read["source_id"] for read in detail["reads"])
    assert detail["earliest_read_at"] and detail["latest_read_at"]
    assert detail["read_span_ms"] >= 0
    assert detail["complete"] is True
    assert "不是跨源事务快照" in detail["snapshot_guidance"]
    assert "/state/history" in detail["snapshot_guidance"]
    assert meta["result_digest"].startswith("sha256:")
    # The digest is content-based, not a per-request random trace id.
    assert meta["result_digest"] == _run(route)["meta"]["result_digest"]


def test_result_digest_changes_when_source_data_changes(route):
    platform, wid, aid, tmp = route
    first = _run(route)
    with closing(sqlite3.connect(tmp / "passes.db")) as db, db:
        db.execute("UPDATE passes SET fee=49 WHERE pid='P006'")
    second = _run(route)
    assert first["meta"]["result_digest"] != second["meta"]["result_digest"]
    # Repeating after the change is stable and still describes independent reads.
    assert second["meta"]["result_digest"] == _run(route)["meta"]["result_digest"]
    assert second["meta"]["consistency_detail"]["transactional_snapshot"] is False


def test_explain_is_not_an_executed_snapshot(route):
    result = _run(route, explain=True)
    detail = result["meta"]["consistency_detail"]
    assert detail["transactional_snapshot"] is False
    assert detail["read_count"] == 0
    assert detail["reads"] == []
    assert detail["earliest_read_at"] is None
    assert detail["latest_read_at"] is None
    assert detail["read_span_ms"] is None
    assert "不是跨源事务快照" in detail["snapshot_guidance"]
