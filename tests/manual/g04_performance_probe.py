"""G04: measured large-collection / multi-hop / concurrency / resource lab.

Run from the repository root with PYTHONPATH=.:src:../ontoRK/src.  It builds
throw-away in-memory worlds and a temporary SQLite zero-ETL sample, so numbers
are local-lab evidence (not a production capacity guarantee).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import resource
import sqlite3
import statistics
import tempfile
import time
import tracemalloc
from pathlib import Path

from examples.highway_settlement.zero_etl import PARAMS, bind_route, setup
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta
from tests.conftest import make_platform, seed_workspace


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 2)


def _lat(values: list[float]) -> dict:
    ordered = sorted(values)
    p95 = ordered[max(0, min(len(ordered) - 1,
                             int(len(ordered) * 0.95 + 0.999) - 1))]
    return {"n": len(values), "avg_ms": round(statistics.mean(values), 2),
            "p95_ms": round(p95, 2), "max_ms": round(max(values), 2)}


def _materialized_vs_virtual(platform) -> dict:
    wid = seed_workspace(platform)
    source = platform.ctx.repo.list("datasource", wid)[0]
    app = platform.applications.create(wid, "admin", "G04 materialization check")
    platform.applications.add_query(
        wid, app["id"], "admin", "vehicles_virtual", "Vehicle")
    platform.applications.read_plans.configure(
        wid, app["id"], "admin", "vehicles_virtual", {
            "root": {"object_type": "Vehicle", "source_id": source["id"],
                     "asset": "vehicles", "id_field": "vid",
                     "fields": [
                         {"property": "plate", "source_field": "plate"},
                         {"property": "balance", "source_field": "balance"},
                     ]},
            "readers": ["admin"], "params": {}, "joins": {},
        })
    external = platform.applications.run_query(
        wid, app["id"], "admin", "vehicles_virtual", params={})
    gateway = platform.ctx.gateway_for(wid)
    runtime = platform.ctx.security.filter_objects(
        wid, "admin", gateway.find_objects("Vehicle"), resource_type="Vehicle")

    def normalized(rows):
        return sorted((row["type"], row["id"], row["properties"])
                      for row in rows)

    return {
        "equal": normalized(external["objects"]) == normalized(runtime),
        "runtime_count": len(runtime),
        "virtual_count": len(external["objects"]),
        "external_digest": external["meta"].get("result_digest"),
        "sample_refs": [f"{row['type']}/{row['id']}" for row in runtime],
    }


def main():
    platform = make_platform()
    # 1. Large materialized collection (gateway page + policy filter path).
    wid = seed_workspace(platform)
    gateway = platform.ctx.gateway_for(wid)
    started = time.perf_counter()
    gateway.apply_delta(SemanticDelta(upserts=[
        ObjectUpsert(type="Vehicle", id=f"G04{i:05d}",
                     properties={"plate": f"鲁G{i:05d}", "balance": i})
        for i in range(5000)]))
    apply_ms = _ms(started)
    latencies = []
    for _ in range(5):
        started = time.perf_counter()
        rows = gateway.find_objects("Vehicle")
        rows = platform.ctx.security.filter_objects(
            wid, "admin", rows, resource_type="Vehicle")
        latencies.append(_ms(started))
    assert len(rows) == 5002
    large_runtime = {"objects": len(rows), "apply_5000_ms": apply_ms,
                     "read_latency": _lat(latencies)}

    # 2. Large SQLite multi-hop external query + cache + concurrency.
    with tempfile.TemporaryDirectory() as tmp:
        wid2, aid, spec = setup(platform, Path(tmp))
        with sqlite3.connect(Path(tmp) / "passes.db") as db:
            db.executemany(
                'INSERT INTO passes ("pid","plate","entry_gantry","exit_gantry",'
                '"fee","ts") VALUES (?,?,?,?,?,?)',
                [(f"G04P{i:05d}", PARAMS["plate"], "G-A1", "G-E2", 1.25,
                  "2026-11-02T08:00:00") for i in range(1000)])
        plan = bind_route(platform, wid2, aid, spec)
        plan.update({"limit": 100, "max_related": 500, "cache_seconds": 0})
        platform.applications.read_plans.configure(
            wid2, aid, "admin", "route", plan)
        cold = []
        for _ in range(3):
            started = time.perf_counter()
            result = platform.applications.run_query(
                wid2, aid, "admin", "route", PARAMS)
            cold.append(_ms(started))
        assert len(result["objects"]) == 100
        multi_step_count = len(result["meta"]["steps"])
        expanded = sum(len(edge["objects"]) for edge in result["expand"])

        plan["cache_seconds"] = 30
        platform.applications.read_plans.configure(
            wid2, aid, "admin", "route", plan)
        before = time.perf_counter()
        first = platform.applications.run_query(wid2, aid, "admin", "route", PARAMS)
        first_ms = _ms(before)
        before = time.perf_counter()
        second = platform.applications.run_query(wid2, aid, "admin", "route", PARAMS)
        second_ms = _ms(before)
        assert not any(step.get("cache_hit") for step in first["meta"]["steps"])
        assert any(step.get("cache_hit") for step in second["meta"]["steps"])

        plan["cache_seconds"] = 0
        platform.applications.read_plans.configure(
            wid2, aid, "admin", "route", plan)

        def query(_index):
            at = time.perf_counter()
            out = platform.applications.run_query(
                wid2, aid, "admin", "route", PARAMS)
            return _ms(at), len(out["objects"])

        with ThreadPoolExecutor(max_workers=8) as pool:
            concurrent = list(pool.map(query, range(16)))
        assert all(count == 100 for _, count in concurrent)

        tracemalloc.start()
        peak_before = tracemalloc.get_traced_memory()[1]
        platform.applications.run_query(wid2, aid, "admin", "route", PARAMS)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        tool_result = {
            "source_rows_inserted": 1000,
            "root_rows": 100,
            "expanded_links": expanded,
            "steps": multi_step_count,
            "cold_latency": _lat(cold),
            "cache_cold_ms": first_ms,
            "cache_warm_ms": second_ms,
            "cache_hit_steps_warm": sum(
                1 for step in second["meta"]["steps"]
                if step.get("cache_hit")),
            "concurrent_8_workers_16_calls": {
                "ok": len(concurrent),
                "latency": _lat([latency for latency, _ in concurrent]),
            },
            "tracemalloc_peak_bytes": peak,
            "peak_before_bytes": peak_before,
        }

    materialization = _materialized_vs_virtual(platform)
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "large_runtime": large_runtime,
        "multi_hop": tool_result,
        "materialized_vs_virtual": materialization,
        "rusage_maxrss": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "recommendations": {
            "path": "prefer materialized runtime for repeated wide scans / "
                    "multi-hop reads when stale data is acceptable; prefer the "
                    "external plan for narrow/fresh queries",
            "cache": "enable cache_seconds up to 30 for repeated identical "
                     "read-only scans, cap 300, watch source changes/revision",
            "auto_materialize": "schedule a projection refresh when the same "
                                "external multi-hop plan is requested repeatedly "
                                "and source freshness allows; compare runtime and "
                                "virtual key/property sets before cutting over",
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
