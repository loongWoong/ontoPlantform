"""Pinned, reader-authorized Zero-ETL to a re-readable dashboard query."""
import pytest

from test_task_guide import begin
from test_unified_objects import _world
from onto_platform.errors import AccessDeniedError, ConcurrencyConflictError


def setup_path(p, **overrides):
    w, aid, paths = _world(p, external_balance=80)
    read = p.applications.read_plans
    spec = read.inspect(w, aid, "admin", "vehicles_ext")["spec"]
    assert not p.task_guide.get_options(w, "admin", "paths", "Vehicle")["items"]
    read.configure(w, aid, "admin", "vehicles_ext", {**spec, "allow_agent": True, "limit": 1, **overrides})
    plan, = p.task_guide.get_options(w, "admin", "paths", "Vehicle")["items"]
    paths[1]["revision"] = plan["revision"]
    return w, aid, paths


@pytest.mark.parametrize("path_order,expected", [([0, 1], 100), ([1, 0], 80), ([1], 80)])
def test_zero_etl_to_saved_query_is_ordered_complete_and_idempotent(platform, path_order, expected):
    p = platform
    w, _, paths = setup_path(p)
    g = p.task_guide
    args = {"object_type": "Vehicle", "paths": [paths[i] for i in path_order], "filters": {"balance__gt": 30}}
    task = begin(p, w, "query_objects", args)
    state = p.tasks.run_checks(w, "admin", "guided", task["checkpoint_version"])
    assert state["status"] == "succeeded", state.get("error")
    result = g.get_result(w, "admin", "guided")
    assert result["sources"][path_order.index(1)]["pages"] == 2
    assert result["rows"][0]["properties"]["balance"] == expected
    assert result["total"] == 1 and result["lineage"][0]["source"] == paths[path_order[0]]["kind"]
    assert result["merged_duplicates"] == result["conflict_count"] == len(path_order) - 1
    with pytest.raises(ConcurrencyConflictError):
        g.save_query(w, "admin", "guided", state["version"]-1)
    saved = g.save_query(w, "admin", "guided", state["version"])
    assert saved == g.save_query(w, "admin", "guided", state["version"])
    assert len(p.ctx.repo.list("saved_query", w)) == 1
    original = p.query.get(w, "admin", saved["query_ref"])
    assert original["predicate"] == args["filters"] and original["paths"] == args["paths"]
    assert original["result"]["total"] == 1
    assert original["result"]["rows"][0]["object"]["properties"]["balance"] == expected
    board = begin(p, w, "build_dashboard", {"title": "车辆余额", "query_refs": [saved["query_ref"]]}, "board")
    for step in board["steps"]:
        board = p.tasks.resume(w, "admin", "board", None, board["checkpoint_version"])
        assert not board.get("error")
    table, = g.get_result(w, "admin", "board")["tables"]
    assert table["rows"][0]["balance"] == expected and len(table["rows"]) == 1


def test_zero_etl_checks_plan_revision_params_and_actor(platform):
    p = platform
    w, aid, paths = setup_path(p, params={"minimum": "balance__gte"})
    g = p.task_guide
    args = {"object_type": "Vehicle", "paths": paths}
    for params in ({}, {"bad": 5}, {"minimum": True}):
        paths[1]["params"] = params
        assert not g.validate(w, "admin", "query_objects", args)["valid"]
    paths[1]["params"] = {"minimum": 50}
    task = begin(p, w, "query_objects", args)
    p.workspaces.add_member(w, "other", "editor", "admin")
    assert not g.get_options(w, "other", "paths", "Vehicle")["items"]
    with pytest.raises(AccessDeniedError):
        g.validate(w, "other", "query_objects", args)
    read = p.applications.read_plans
    spec = read.inspect(w, aid, "admin", "vehicles_ext")["spec"]
    read.configure(w, aid, "admin", "vehicles_ext", {**spec, "limit": 3})
    assert not g.validate(w, "admin", "query_objects", args)["valid"]
    state = p.tasks.run_checks(w, "admin", "guided", task["checkpoint_version"])
    assert state["error"] and not state["checks_completed"]
    assert not p.ctx.repo.list("saved_query", w)

