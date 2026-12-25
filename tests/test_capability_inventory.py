"""Contract tests for next-ai M01.1 source inventory and coverage diff."""

from __future__ import annotations

from copy import deepcopy

from onto_platform.application.capability_inventory import (
    INVENTORY_SCHEMA,
    diff_inventory,
    inventory_contract,
    scan_capability_inventory,
)


def by_id(snapshot: dict) -> dict[str, dict]:
    return {entry["business_id"]: entry for entry in snapshot["entries"]}


def test_scan_inventory_merges_legacy_aliases_and_links_reference_surfaces(platform, workspace_id):
    snapshot = platform.capability_inventory.scan(workspace_id, "admin")
    assert snapshot["schema"] == INVENTORY_SCHEMA
    entries = by_id(snapshot)
    assert snapshot["counts"]["entries"] == len(snapshot["entries"])
    assert snapshot["counts"]["surfaces"] == sum(
        len(entry["surfaces"]) for entry in snapshot["entries"])

    # The legacy workspace_* alias is a surface of the same business entry,
    # never a second capability with its own count.
    assert "workspace_find" not in entries
    query = entries["objects_query"]
    assert "workspace_find" in query["aliases"]
    assert "find" in query["aliases"]
    assert any(s["channel"] == "assistant_tool" and s["identifier"] == "workspace_find"
               for s in query["surfaces"])
    assert any(s["channel"] == "assistant_tool" and s["identifier"] == "objects_query"
               for s in query["surfaces"])
    assert any(s["channel"] == "assistant_tool" and s["identifier"] == "find"
               for s in query["surfaces"])
    routes = {s["identifier"] for s in query["surfaces"] if s["channel"] == "route"}
    assert "POST /api/workspaces/{wid}/objects/query" in routes
    ui = [s for s in query["surfaces"] if s["channel"] == "ui_button"]
    assert ui and ui[0]["identifier"] == "查询" and ui[0]["source"] == "frontend/src/views/StateBrowser.tsx"
    assert ui[0]["read_only"] is True

    created = entries["ontologies.upsert_object"]
    assert created["kind"] == "write"
    assert created["controlled_alternative"]
    assert any(s["channel"] == "usecase" and s["source"].endswith("ontology_usecases.py")
               for s in created["surfaces"])
    assert any(s["channel"] == "route" and s["identifier"].endswith("/ontology/objects")
               for s in created["surfaces"])
    assert any(s["channel"] == "ui_button" and s["identifier"] == "保存对象"
               for s in created["surfaces"])


def test_inventory_reports_unmapped_buttons_but_keeps_their_original_source(platform, workspace_id, tmp_path):
    view = tmp_path / "frontend/src/views"
    view.mkdir(parents=True)
    (view / "NewFeature.tsx").write_text(
        "export function NewFeature() { return <button>新增危险操作</button>; }\n",
        encoding="utf-8",
    )
    snapshot = scan_capability_inventory(platform, root=tmp_path)
    gap = next(g for g in snapshot["gaps"] if g["kind"] == "unmapped_ui_button")
    assert gap["identifier"] == "新增危险操作"
    assert gap["source"] == "frontend/src/views/NewFeature.tsx"
    assert gap["line"] == 1


def test_inventory_diff_locates_removed_tool_surface_and_added_gap(platform, workspace_id):
    base = platform.capability_inventory.scan(workspace_id, "admin")
    assert platform.capability_inventory.scan(workspace_id, "admin")["revision"] == base["revision"]
    changed = deepcopy(base)
    entry = next(row for row in changed["entries"] if row["business_id"] == "objects_query")
    removed = next(s for s in entry["surfaces"]
                   if s["channel"] == "assistant_tool" and s["identifier"] == "objects_query")
    entry["surfaces"] = [s for s in entry["surfaces"] if s != removed]
    changed["gaps"].append({
        "kind": "unmapped_ui_button", "channel": "ui_button",
        "identifier": "新增危险操作", "source": "frontend/src/views/New.tsx",
        "line": 4, "tag": "button",
    })
    diff = diff_inventory(base, changed)
    change = next(row for row in diff["entries"] if row["business_id"] == "objects_query")
    assert change["change"] == "changed"
    assert "assistant_tool" in [s["channel"] for s in change["before"]["surfaces"]]
    assert removed["source"] == "src/onto_platform/interfaces/mcp.py"
    gap = next(row for row in diff["gaps"] if row.get("identifier") == "新增危险操作")
    assert gap["change"] == "added"
    assert gap["source"] == "frontend/src/views/New.tsx"
    assert diff["counts"]["gaps_added"] == 1
    assert diff_inventory(base, base)["counts"] == {
        "entries_added": 0, "entries_removed": 0, "entries_changed": 0,
        "gaps_added": 0, "gaps_resolved": 0,
    }


def test_inventory_contract_and_http_routes(http_server, platform, workspace_id):
    contract = inventory_contract()
    assert contract["schema"] == INVENTORY_SCHEMA
    assert "discoverable" in contract["status_fields"]
    assert "ui_button" in contract["channels"]
    assert "workspace.read" in contract["permission"]
    assert contract["errors"][0]["code"] == "validation"
    assert contract["response"]["entries"].startswith("array")

    from tests.conftest import http_get, http_post
    base, wid = http_server
    status, snapshot = http_get(base, f"/api/workspaces/{wid}/capability-inventory?user=admin")
    assert status == 200 and snapshot["schema"] == INVENTORY_SCHEMA
    assert snapshot["revision"] == platform.capability_inventory.scan(wid, "admin")["revision"]
    status, text = http_get(base, f"/api/workspaces/{wid}/capability-inventory/contract?user=admin")
    assert status == 200 and text["schema"] == INVENTORY_SCHEMA
    status, diff = http_post(base, f"/api/workspaces/{wid}/capability-inventory/diff?user=admin",
                            {"base": snapshot, "revision": snapshot})
    assert status == 200
    assert diff["entries"] == [] and diff["gaps"] == []
