"""A five-row preview must not define the coverage of an ontology mapping."""
import json
import sqlite3
from copy import deepcopy

import pytest

from test_ontology_mapping import _draft, FIELDS
from test_task_guide import begin
from onto_platform.errors import AccessDeniedError


def _prepare(p, w, rows, fields=FIELDS, limit=20):
    source = p.data.connect_source(w, "admin", "source", "static",
                                   assets=[{"name": "a", "config": {"rows": rows}}])
    snap = p.data.discover(w, "admin", source["id"], limit=limit)["snapshot_ref"]
    ref = _draft(p, w)
    p.mapping.configure(w, "admin", ref, snap, fields, key_fields=["vehicle_id"], asset="a", target_type="Vehicle")
    return source, ref, snap


def _rows(n=10):
    return [{"vid": f"V{i}", "site": "S", "amount": "1", "label_raw": "ok"} for i in range(n)]


def test_after_fifth_row_and_collisions_after_transform(platform, workspace_id):
    p, w = platform, workspace_id
    rows = _rows()
    rows[5]["vid"] = " V2 "
    rows[6]["amount"] = "NaN"
    rows[7]["amount"] = "bad"
    rows[8]["site"] = ""
    rows[9]["vid"] = "   "
    _, ref, snap = _prepare(p, w, rows)
    result = p.mapping.validate(w, "admin", ref, snap)
    assert result["coverage"]["checked_rows"] == 10
    assert result["coverage"]["full_scope"] and not result["valid"]
    errors = {e["code"] for e in result["blockers"]}
    assert {"null_value", "invalid_key", "type_mismatch", "transform_error", "duplicate_key"} <= errors
    amount = next(f for f in result["fields"] if f["target_property"] == "amount")
    assert len(amount["samples"]) == 5 and amount["errors"] == 2
    assert amount["first_error"]["index"] == 6
    json.dumps(result, allow_nan=False)


def test_sample_full_masked_and_snapshot_immutability(platform, workspace_id):
    p, w = platform, workspace_id
    rows = [{**r, "phone": "secret-%d" % i} for i, r in enumerate(_rows(120))]
    fields = deepcopy(FIELDS)
    fields[0]["source_field"] = "phone"
    source, ref, snap = _prepare(p, w, rows, fields)
    sample = p.mapping.validate(w, "admin", ref, snap)
    assert not sample["valid"] and sample["coverage"]["checked_rows"] == 20
    assert not sample["coverage"]["full_scope"] and "secret-" not in str(sample)
    p.workspaces.add_member(w, "reader", "viewer", "admin")
    with pytest.raises(AccessDeniedError):
        p.mapping.validate(w, "reader", ref, snap, full=True)
    result = p.mapping.validate(w, "admin", ref, snap, full=True)
    assert result["valid"] and result["coverage"]["checked_rows"] == 120
    assert result["coverage"]["full_scope"] and "secret-" not in str(result)
    original = p.ctx.repo.get("source_snapshot", w, snap)
    record = p.ctx.repo.get("datasource", w, source["id"])
    record["assets"]["a"]["config"]["rows"][1]["site"] = "Z"
    p.ctx.repo.put("datasource", w, source["id"], record)
    newer = p.data.discover(w, "admin", source["id"])
    assert newer["snapshot_ref"] != snap
    assert p.ctx.repo.get("source_snapshot", w, snap) == original


@pytest.mark.parametrize("invalid", ["empty", "unknown", "read_failed"])
def test_missing_coverage_cannot_validate(platform, workspace_id, invalid):
    p, w = platform, workspace_id
    _, ref, snap = _prepare(p, w, [] if invalid == "empty" else _rows(3))
    record = p.ctx.repo.get("source_snapshot", w, snap)
    if invalid == "unknown":
        record["assets"][0].pop("total_count")
    if invalid == "read_failed":
        record["assets"][0]["read_status"] = "read_failed"
    p.ctx.repo.put("source_snapshot", w, snap, record)
    out = p.mapping.validate(w, "admin", ref, snap)
    assert not out["valid"] and not out["coverage"]["full_scope"]


def test_sqlite_outside_sample_change_blocks_confirmation(platform, workspace_id, tmp_path):
    p, w = platform, workspace_id
    db = tmp_path / "vehicles.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE vehicles(vid text, site text, amount text, label_raw text)")
        conn.executemany("INSERT INTO vehicles VALUES (:vid, :site, :amount, :label_raw)", _rows(130))
    source = p.data.connect_source(w, "admin", "sq", "sqlite", config={"path": str(db)}, assets=[])
    assets = p.task_guide.get_options(w, "admin", "assets", source["id"])
    assert assets["items"][0]["columns"] == ["vid", "site", "amount", "label_raw"]
    state = begin(p, w, "connect_data", {"source": source["id"], "dataset": "vehicles"}, "connect")
    for step in state["steps"]:
        patch = {"approve_step": step["id"]} if step["requires_approval"] else {}
        state = p.task_workflow.resume(w, "admin", "connect", state["checkpoint_version"], patch)
        assert not state.get("error")
    assert state["status"] == "succeeded"
    ref = _draft(p, w)
    state = begin(p, w, "configure_mapping", {
        "source": source["id"], "asset": "vehicles", "draft_ref": ref, "object_type": "Vehicle",
        "mappings": FIELDS, "key_fields": ["vehicle_id", "site_id"]})
    for _ in range(3):
        state = p.task_workflow.resume(w, "admin", "guided", state["checkpoint_version"])
        assert not state.get("error")
    assert state["status"] == "waiting_approval"
    review = p.task_workflow.get(w, "admin", "guided")["results"]["review_mapping"]
    assert review["coverage"]["checked_rows"] == 130
    conn.execute("UPDATE vehicles SET amount='8' WHERE vid='V129'")
    conn.commit()
    conn.close()
    done = p.task_workflow.resume(w, "admin", "guided", state["checkpoint_version"], {"approve_step": "save_mapping"})
    assert done["status"] == "failed" and "变化" in done["error"]
    assert not p.mapping.get(w, "admin", ref)["confirmed_key_fields"]



@pytest.mark.parametrize("count", [2, 500])
def test_single_fetch_is_not_proof_of_complete_remote_table(platform, workspace_id, monkeypatch, count):
    from test_source_discovery import _make_rest_source
    p, w = platform, workspace_id
    source = _make_rest_source(p, w)
    seen = []

    class Paged:
        def test(self):
            return True

        def fetch(self, config):
            for index in range(count):
                seen.append(index)
                yield {"vid": f"V{index}", "site": "S", "amount": "1", "label_raw": "ok"}

    monkeypatch.setattr("onto_platform.application.data_usecases._source_connector", lambda *a, **k: Paged())
    found = p.data.discover(w, "admin", source["id"], scope=["ok"], limit=5)
    assert len(seen) == min(count, 6)
    asset, = found["assets"]
    assert not asset["total_verified"] and asset["total_count"] is None
    snap = found["snapshot_ref"]
    profile = p.profile.check(w, "admin", snap, ["vid"], "generic")
    coverage = profile["coverage"]
    assert not coverage["full_scope"] and coverage["percent"] is None and coverage["total_rows"] is None
    draft = _draft(p, w)
    p.mapping.configure(w, "admin", draft, snap, FIELDS, key_fields=["vehicle_id"], asset="ok", target_type="Vehicle")
    checked = p.mapping.validate(w, "admin", draft, snap, ["vehicle_id"], full=True)
    assert not checked["valid"] and not checked["coverage"]["full_scope"]
    assert checked["coverage"]["total_rows"] is None
    assert "incomplete_scope" in [b["code"] for b in checked["blockers"]]


def test_profile_reports_partial_rows_not_percent_of_assets(platform, workspace_id):
    _, _, snap = _prepare(platform, workspace_id, _rows(12), limit=3)
    coverage = platform.profile.check(workspace_id, "admin", snap, ["vid"], "generic")["coverage"]
    assert coverage["sample_rows"] == 3 and coverage["total_rows"] == 12
    assert coverage["percent"] == 25 and not coverage["full_scope"]

