"""Run with python examples/highway_settlement/zero_etl.py [--dir NEW_DIRECTORY]."""
import argparse
from collections import defaultdict
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

if __package__:
    from . import demo
else:
    import demo

PARAMS = {"plate": "鲁A12345", "start": "2026-11-01", "end": "2026-11-05"}


def setup(platform, directory):
    wid = platform.workspaces.create("高速实时追溯", actor="admin")["id"]
    demo.publish_schema(platform, wid)
    passes, splits, _ = demo.build_data()
    mappings = {}
    for table, key, rows in [("passes", "pid", passes), ("splits", "id", splits)]:
        path = directory / (table + ".db")
        db = sqlite3.connect(path)
        try:
            columns = ",".join(f'"{name}"' for name in rows[0])
            db.execute(f'CREATE TABLE {table} ({columns}, PRIMARY KEY ({key}))')
            marks = ",".join("?" for _ in rows[0])
            db.executemany(f"INSERT INTO {table} VALUES ({marks})",
                           (tuple(row.values()) for row in rows))
            idx = "plate, ts, pid" if table == "passes" else "pass_id"
            db.execute(f"CREATE INDEX lookup ON {table} ({idx})")
            db.commit()
        finally:
            db.close()
        source = platform.data.connect_source(
            wid, "admin", table, "sqlite", config={"path": str(path.resolve())},
            assets=[{"name": table, "config": {"table": table}}])
        mapping = next(m for m in demo.OBJECT_MAPPINGS if m["asset"] == table)
        mappings[table] = dict(mapping, source_id=source["id"])
    apps = platform.applications
    aid = apps.create(wid, "admin", "实时清分核对")["id"]
    apps.add_query(wid, aid, "admin", "trace_pass", "PassRecord",
                   expand=[{"relation": "split_of", "direction": "in"}])
    spec = dict(root=mappings["passes"], readers=["admin"],
                params={"plate": "plate", "start": "ts__gte", "end": "ts__lt"},
                window={"start": "start", "end": "end", "days": 31},
                joins={"split_of": dict(local="$id", remote="pass_id", target=mappings["splits"])})
    apps.read_plans.configure(wid, aid, "admin", "trace_pass", spec)
    return wid, aid, spec


def bind_route(platform, wid, aid, spec):
    """Add a bounded PassRecord → Gantry → Section path to the demo."""
    source = platform.data.connect_source(
        wid, "admin", "路网", "static", config={},
        assets=[{"name": "gantries", "config": {"rows": demo.GANTRY}},
                {"name": "sections", "config": {"rows": demo.SECTIONS}}])

    def mapping(asset):
        return dict(next(m for m in demo.OBJECT_MAPPINGS if m["asset"] == asset),
                    source_id=source["id"])

    platform.applications.add_query(
        wid, aid, "admin", "route", "PassRecord",
        expand=[{"relation": "enters", "direction": "out"}])
    section = dict(direction="in", local="section_id", remote="$id", target=mapping("sections"))
    gate = dict(local="entry_gantry", remote="$id", target=mapping("gantries"),
                joins={"has_gantry": section})
    plan = dict(spec, joins={"enters": gate})
    configure = platform.applications.read_plans.configure
    configure(wid, aid, "admin", "route", plan)
    return plan


def reconcile(result, *, closed_batch=False):
    """Only for the sample's single currency and unique, effective split rows."""
    amounts = defaultdict(list)
    for edge in result["expand"][0]["objects"]:
        amounts[edge["from"]].append(Decimal(str(edge["object"]["properties"]["amount"])))
    for obj in result["objects"]:
        parts = amounts["PassRecord/" + obj["id"]]
        if not result["meta"]["complete"] or not closed_batch:
            yield obj["id"], "无法核对"
        elif not parts:
            yield obj["id"], "待清分"
        else:
            delta = Decimal(str(obj["properties"]["fee"])) - sum(parts)
            yield obj["id"], "一致" if not delta else f"差额 {delta:.2f}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        directory = args.dir or Path(tmp)
        if args.dir:
            directory.mkdir(parents=True, exist_ok=False)
        platform = demo.build_platform(demo.PlatformConfig(
            store="sqlite", db_path=str(directory / "platform.db")))
        wid, aid, spec = setup(platform, directory)
        bind_route(platform, wid, aid, spec)
        result = platform.applications.run_query(wid, aid, "admin", "trace_pass", PARAMS)
        print(wid, aid, json.dumps(result["meta"], ensure_ascii=False, indent=2))
        print(dict(reconcile(result, closed_batch=True)))


if __name__ == "__main__":
    main()
