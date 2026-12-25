"""M08.2 page compilation, diagnostics, engine lifecycle and artifact safety."""

from __future__ import annotations

from copy import deepcopy

from onto_platform.application.page_compiler import view_compile_contract
from conftest import http_get, http_post, seed_workspace


def _query(platform, wid):
    ref = "query_compile_rank"
    platform.ctx.repo.put("saved_query", wid, ref, {
        "id": ref, "query_ref": ref, "workspace_id": wid, "version": 1,
        "kind": "metric", "metric_version": "fee@v1", "dimensions": ["unit"],
        "sort": "-value",
        "window": {"start": "2026-12-18T00:00:00+00:00",
                   "end": "2026-12-25T00:00:00+00:00"},
        "detail_filter": {"field": "region", "op": "eq", "value": "华东"},
        "post_filter": {"field": "value", "op": "gt", "value": 10000},
        "evidence_ref": "query_evidence_compile_rank",
        "result_ref": "metric_result_compile_rank",
        "result": {"unit": "元"},
    })
    return ref


def _draft(platform, wid):
    ref = _query(platform, wid)
    planned = platform.page_plan.plan(wid, "admin", {
        "question": "收费异常排行", "audience": "运营经理",
        "dimensions": ["unit"], "metrics": ["fee"]}, None, [ref])
    return planned["page_draft_ref"]


def test_compile_success_artifact_digest_preview_and_previous(platform):
    assert view_compile_contract()["schema"] == "onto.view-compile/1"
    wid = seed_workspace(platform)
    draft_ref = _draft(platform, wid)
    first = platform.view.compile(wid, "admin", draft_ref, "0.1.0")
    assert first["status"] == "compiled" and first["compiled"] is True
    assert first["diagnostics"] == [] and first["artifact_ref"]
    assert first["previous_artifact_ref"] is None
    artifact = platform.view.get_artifact(wid, "admin", first["artifact_ref"])
    draft = platform.page_plan.get_draft(wid, "admin", draft_ref)
    assert artifact["draft_digest"] == draft["page_draft_digest"]
    assert artifact["engine_version"] == "0.1.0"
    assert artifact["components"] == draft["components"]
    assert artifact["preview"]["interactive"] is True
    preview = platform.view.preview(wid, "admin", first["artifact_ref"])
    assert preview["interactive"] is True and preview["preview"]["mounted"] is True
    assert preview["query_refs"] == ["query_compile_rank"]
    again = platform.view.compile(wid, "admin", draft_ref, "0.1.0")
    assert again["status"] == "compiled"
    assert again["previous_artifact_ref"] == first["artifact_ref"]
    assert again["artifact_ref"] == first["artifact_ref"]


def test_uninstall_engine_hints_config_and_keeps_tool_panel_and_previous_artifact(platform):
    wid = seed_workspace(platform)
    draft_ref = _draft(platform, wid)
    first = platform.view.compile(wid, "admin", draft_ref, "0.1.0")
    old_ref = first["artifact_ref"]
    removed = platform.view.uninstall_engine(wid, "admin", "0.1.0")
    assert removed["installed"] is False
    assert removed["config_locations"] and removed["tool_panel"]["available"] is True
    failed = platform.view.compile(wid, "admin", draft_ref, "0.1.0")
    assert failed["status"] == "failed" and failed["compiled"] is False
    codes = {item["code"] for item in failed["diagnostics"]}
    assert "engine_uninstalled" in codes
    diag = next(item for item in failed["diagnostics"]
                if item["code"] == "engine_uninstalled")
    assert diag["config_locations"] == removed["config_locations"]
    assert diag["tool_panel_available"] is True and diag["tool_panel"]["available"] is True
    assert failed["artifact_ref"] == old_ref
    assert failed["previous_artifact_ref"] == old_ref and failed["new_artifact_ref"] is None
    assert platform.view.get_artifact(wid, "admin", old_ref)["status"] == "ready"
    restored = platform.view.restore_engine(wid, "admin", "0.1.0")
    assert restored["installed"] is True
    retried = platform.view.retry(wid, "admin", draft_ref, "0.1.0")
    assert retried["status"] == "compiled" and retried["diagnostics"] == []
    assert platform.view.preview(wid, "admin", retried["artifact_ref"])["interactive"] is True


def test_engine_dependency_and_source_diagnostics(platform):
    wid = seed_workspace(platform)
    draft_ref = _draft(platform, wid)
    platform.view.install_engine(
        wid, "admin", "0.2.0", source="external",
        dependencies=["query_runtime", "chart_runtime"],
        available_dependencies=["query_runtime"])
    missing = platform.view.compile(wid, "admin", draft_ref, "0.2.0")
    assert missing["status"] == "failed"
    dep = next(item for item in missing["diagnostics"]
               if item["code"] == "engine_dependency_missing")
    assert dep["missing"] == ["chart_runtime"]
    platform.view.install_engine(
        wid, "admin", "0.2.0", source="external",
        dependencies=["query_runtime"], available_dependencies=["query_runtime"])
    # Empty source is never silently invented by the registry.
    row = deepcopy(platform.ctx.repo.get("view_engine", wid, "engine:0.2.0"))
    row["source"] = ""
    platform.ctx.repo.put("view_engine", wid, "engine:0.2.0", row)
    no_source = platform.view.compile(wid, "admin", draft_ref, "0.2.0")
    assert any(item["code"] == "engine_source_missing" for item in no_source["diagnostics"])


def test_unresolved_and_invalid_components_fail_then_manual_edit_and_retry(platform):
    wid = seed_workspace(platform)
    unresolved_plan = platform.page_plan.plan(wid, "admin", "收费异常排行", None, [])
    unresolved = platform.view.compile(wid, "admin",
                                       unresolved_plan["page_draft_ref"], "0.1.0")
    assert unresolved["status"] == "failed"
    assert any(item["code"] == "unresolved_binding" for item in unresolved["diagnostics"])
    assert unresolved["artifact_ref"] is None

    draft_ref = _draft(platform, wid)
    valid = deepcopy(platform.page_plan.get_draft(wid, "admin", draft_ref)["components"])
    bad = deepcopy(valid)
    bad[0]["type"] = "evil_widget"
    bad[0]["layout"] = {"x": 0, "y": 0, "w": 20, "h": 4}
    bad.append(deepcopy(bad[0]))
    edited = platform.view.edit_draft(wid, "admin", draft_ref, {"components": bad})
    bad_ref = edited["page_draft_ref"]
    failed = platform.view.compile(wid, "admin", bad_ref, "0.1.0")
    assert failed["status"] == "failed"
    codes = {item["code"] for item in failed["diagnostics"]}
    assert {"component_not_allowed", "layout_invalid",
            "component_id_duplicate"} <= codes
    # Repair with a fresh manual draft; compile succeeds and preview is interactive.
    fixed = platform.view.edit_draft(wid, "admin", bad_ref, {"components": valid})
    compiled = platform.view.compile(wid, "admin", fixed["page_draft_ref"], "0.1.0")
    assert compiled["status"] == "compiled"
    assert compiled["previous_artifact_ref"] is None
    assert platform.view.preview(wid, "admin", compiled["artifact_ref"])["interactive"] is True


def test_view_http_compile_preview_artifact_and_engine_lifecycle(platform, http_server):
    wid = seed_workspace(platform)
    draft_ref = _draft(platform, wid)
    base, _ = http_server
    status, compiled = http_post(base, f"/api/workspaces/{wid}/view/compile?user=admin", {
        "draft_ref": draft_ref, "engine_version": "0.1.0"})
    assert status == 200, compiled
    assert compiled["status"] == "compiled"
    ref = compiled["artifact_ref"]
    status, artifact = http_get(base, f"/api/workspaces/{wid}/view/artifacts/{ref}?user=admin")
    assert status == 200 and artifact["artifact_ref"] == ref
    status, preview = http_post(base, f"/api/workspaces/{wid}/view/preview?user=admin", {
        "artifact_ref": ref})
    assert status == 200 and preview["interactive"] is True
    status, engines = http_get(base, f"/api/workspaces/{wid}/view/engines?user=admin")
    assert status == 200 and any(row.get("version") == "0.1.0" for row in engines)
