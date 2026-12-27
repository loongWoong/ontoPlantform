"""O03: cross-source direction, missing targets and stable expansion results."""

from __future__ import annotations

from contextlib import closing
import sqlite3

import pytest

from examples.highway_settlement import demo
from examples.highway_settlement.zero_etl import PARAMS, bind_route, setup


def _route(platform, tmp_path):
    wid, aid, spec = setup(platform, tmp_path)
    plan = bind_route(platform, wid, aid, spec)
    return wid, aid, spec, plan


def test_cross_source_route_expands_and_reports_no_unresolved(platform, tmp_path):
    wid, aid, _spec, _plan = _route(platform, tmp_path)
    result = platform.applications.run_query(wid, aid, "admin", "route", PARAMS)
    assert [step["asset"] for step in result["meta"]["steps"]] == [
        "passes", "gantries", "sections"]
    assert [step["kind"] for step in result["meta"]["steps"]] == [
        "sqlite", "static", "static"]
    assert [len(edge["objects"]) for edge in result["expand"]] == [2, 1]
    assert result["expand"][1]["path"] == ["enters", "has_gantry"]
    assert result["expand"][0]["unresolved"] == []
    assert result["expand"][1]["unresolved"] == []
    assert result["meta"]["complete"] is True


def test_missing_join_target_is_reported_without_dropping_root_objects(platform, tmp_path):
    wid, aid, _spec, _plan = _route(platform, tmp_path)
    with closing(sqlite3.connect(tmp_path / "passes.db")) as db, db:
        db.execute("UPDATE passes SET entry_gantry='G-MISSING' WHERE pid='P001'")
    result = platform.applications.run_query(wid, aid, "admin", "route", PARAMS)
    assert [obj["id"] for obj in result["objects"]] == ["P001", "P006"]
    assert result["expand"][0]["unresolved"] == ["PassRecord/P001"]
    assert [item["from"] for item in result["expand"][0]["objects"]] == ["PassRecord/P006"]
    assert result["expand"][1]["objects"]
    # A missing target is a data fact, not a crash and not a fabricated object.
    assert "G-MISSING" not in str(result["expand"])


def test_reverse_direction_reads_passes_from_gantries_across_sources(platform, tmp_path):
    wid, aid, spec, _plan = _route(platform, tmp_path)
    sources = platform.data.list_sources(wid, "admin")
    network = next(s for s in sources if s["name"] == "路网")
    gantry = dict(next(m for m in demo.OBJECT_MAPPINGS if m["asset"] == "gantries"),
                  source_id=network["id"])
    pass_source = spec["root"]["source_id"]
    passes = dict(next(m for m in demo.OBJECT_MAPPINGS if m["asset"] == "passes"),
                  source_id=pass_source)
    platform.applications.add_query(
        wid, aid, "admin", "gantry_passes", "Gantry",
        expand=[{"relation": "enters", "direction": "in"}])
    platform.applications.read_plans.configure(
        wid, aid, "admin", "gantry_passes",
        {
            "root": gantry,
            "readers": ["admin"],
            "params": {"gid": "$id__eq"},
            "joins": {"enters": {
                "local": "$id", "remote": "entry_gantry", "target": passes,
            }},
            "limit": 20,
            "max_related": 20,
            "timeout_ms": 3000,
        })
    result = platform.applications.run_query(
        wid, aid, "admin", "gantry_passes", {"gid": "G-A1"})
    assert result["objects"][0]["id"] == "G-A1"
    assert [step["operation"] for step in result["meta"]["steps"]] == [
        "scan", "batch_lookup"]
    incoming = result["expand"][0]["objects"]
    assert incoming
    assert all(link["object"]["type"] == "PassRecord" for link in incoming)
    assert {link["from"] for link in incoming} == {"Gantry/G-A1"}
    assert {link["object"]["id"] for link in incoming} == {"P001", "P003", "P006"}


def test_neighbour_edges_are_deduplicated_when_sources_repeat(platform, tmp_path,
                                                               monkeypatch):
    wid, aid, _spec, _plan = _route(platform, tmp_path)
    from onto_platform.application import semantic_query
    original_scan = semantic_query.Binding.scan

    def repeated_scan(self, predicates, limit, deadline):
        rows = original_scan(self, predicates, limit, deadline)
        return [*rows, *rows] if self.mapping.object_type == "Gantry" else rows

    monkeypatch.setattr(semantic_query.Binding, "scan", repeated_scan)
    result = platform.applications.run_query(wid, aid, "admin", "route", PARAMS)
    # Duplicate child rows must not create duplicate edges or exceed the edge budget.
    assert len(result["expand"][0]["objects"]) == 2
    keys = [(edge["from"], edge["object"]["type"], edge["object"]["id"])
            for edge in result["expand"][0]["objects"]]
    assert len(keys) == len(set(keys))
