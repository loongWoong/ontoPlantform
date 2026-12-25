"""V06: bundled/external engine switch, historical blueprint replay and tool contracts."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from onto_platform.interfaces.smart_ui import compile_smart_ui
from onto_platform.interfaces.smart_ui_studio import (
    generation_view,
    get_generation,
    replay_generation,
    start_generation,
)
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta


REPO_ROOT = Path(__file__).resolve().parents[1]


def _wait(platform, wid: str, gid: str, timeout: float = 8.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        row = get_generation(platform, wid, "admin", gid)
        if row["status"] in {"succeeded", "failed", "cancelled", "interrupted"}:
            return row
        time.sleep(0.02)
    raise AssertionError("generation did not finish in time")


def _assert_tool_contract(result: dict, allowed: set[str]):
    compiled = result["compiled"]
    bundle = result["bundle"]
    tools = compiled["tools"]
    queries = {tool["name"] for tool in tools if tool["kind"] == "query"}
    mutations = {tool["name"] for tool in tools if tool["kind"] == "mutation"}
    expected_queries = {f"view_{view['perspective']}" for view in compiled["viewMap"]}
    assert queries == expected_queries
    assert queries <= set(bundle["viewPayloads"])
    assert all("rows" in bundle["viewPayloads"][name] for name in queries)
    assert mutations == set(compiled["permissions"]["allowed"]) == allowed
    assert set(compiled["toolsInProgram"]) == queries | mutations
    # The browser "业务视图"/"动作审计" shortcuts open the tools inspector,
    # which calls tool.roles.join(...) for every row.  Every compiled tool
    # (query and mutation, both built and AI-recompiled) must carry labels.
    decisions = {item["actionId"]: item for item in
                 compiled["permissions"]["decisions"]}
    for tool in tools:
        assert isinstance(tool.get("roles"), list) and tool["roles"], tool
        if tool["kind"] == "mutation":
            assert tool["roles"] == decisions[tool["name"]]["roles"]
        else:
            assert tool["roles"] == compiled["permissions"]["callerRoles"]
    closure = compiled["artifacts"]["toolClosure"]
    assert closure["closed"] is True
    assert set(closure["programTools"]) == queries | mutations
    assert set(closure["compiledTools"]) == queries | mutations
    assert set(bundle["state"]["recommendations"]) <= set(compiled["permissions"]["allowed"])
    for name in mutations:
        assert f'Mutation("{name}"' in compiled["program"]


def test_program_tools_declared_tools_payloads_and_allowed_actions_match(
        platform, workspace_id):
    owner = compile_smart_ui(
        platform, workspace_id, "admin", "查看车辆情况", ["owner"])
    _assert_tool_contract(owner, {"recharge"})
    viewer = compile_smart_ui(
        platform, workspace_id, "admin", "查看车辆情况", ["viewer"])
    _assert_tool_contract(viewer, set())
    assert "Mutation(" not in viewer["compiled"]["program"]
    assert viewer["compiled"]["permissions"]["allowed"] == []

    # Query handles are not arbitrary tool names: every query the runtime may
    # call is a declared tool with a matching bundle payload.
    for result in (owner, viewer):
        for tool in result["compiled"]["tools"]:
            if tool["kind"] == "query":
                assert tool["name"].startswith("view_")
                assert tool["name"] in result["bundle"]["viewPayloads"]
            else:
                assert tool["name"] in result["compiled"]["permissions"]["allowed"]


def test_external_engine_checkout_can_replace_the_bundled_compiler(tmp_path):
    bundled_engine = REPO_ROOT / "src" / "onto_platform" / "application" / "smartui" / "engine"
    engine_root = tmp_path / "engine_src"
    external = engine_root / "onto_ui_engine"
    shutil.copytree(bundled_engine, external,
                    ignore=shutil.ignore_patterns("__pycache__"))
    init = external / "__init__.py"
    source = init.read_text(encoding="utf-8")
    init.write_text(source + '\n__version__ = "9.9.9-external"\n', encoding="utf-8")

    script = "\n".join([
        "from pathlib import Path",
        "from onto_platform.application.smartui import bridge",
        "from onto_platform.bootstrap import PlatformConfig, build_platform",
        "from onto_platform.interfaces.smart_ui import compile_smart_ui",
        "from tests.conftest import seed_workspace",
        "p = build_platform(PlatformConfig(store='memory'))",
        "wid = seed_workspace(p)",
        "result = compile_smart_ui(p, wid, 'admin', '车辆轨迹', ['viewer'])",
        "engine = bridge._engine()",
        "assert Path(str(engine['source'])) == Path(__import__('os').environ['EXPECTED_ENGINE'])",
        "assert engine['version'] == '9.9.9-external'",
        "assert result['compiled']['artifacts']['engineVersion'] == '9.9.9-external'",
        "assert result['compiled']['ok'] is True",
        "print('external engine OK', result['compiled']['artifacts']['engineVersion'])",
    ])
    env = os.environ.copy()
    env["ONTO_UI_ENGINE_SRC"] = str(engine_root)
    env["EXPECTED_ENGINE"] = str(engine_root)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(REPO_ROOT), str(REPO_ROOT / "src"), env.get("PYTHONPATH", "")])
    completed = subprocess.run(
        [sys.executable, "-c", script], cwd=str(REPO_ROOT), env=env,
        text=True, capture_output=True, timeout=60)
    assert completed.returncode == 0, completed.stderr[-2000:]
    assert "external engine OK 9.9.9-external" in completed.stdout


def test_historical_blueprint_recompiles_against_current_data(platform, workspace_id):
    started = start_generation(
        platform, workspace_id, "admin", "查看车辆情况", ["owner"],
        mode="deterministic")
    row = _wait(platform, workspace_id, started["id"])
    assert row["status"] == "succeeded", row.get("error")
    first = generation_view(platform, workspace_id, "admin", row["id"])
    first_hash = first["compiled"]["programHash"]
    assert all(tool.get("roles") for tool in first["compiled"]["tools"])
    assert first["bundle"]["identity"]["plate"] == "鲁A12345"
    assert "100" in [fact["value"] for fact in first["bundle"]["identity"]["facts"]]

    gateway = platform.ctx.gateway_for(workspace_id)
    old = gateway.get_object("Vehicle/V001")
    assert old["properties"]["balance"] == 100
    gateway.apply_delta(SemanticDelta(upserts=(
        ObjectUpsert(type="Vehicle", id="V001", properties={
            **old["properties"], "balance": 137}),
    )))

    replay = replay_generation(platform, workspace_id, "admin", row["id"])
    assert replay["replay"]["ok"] is True
    assert replay["compiled"]["programHash"] == first_hash
    assert replay["compiled"]["blueprint"] == first["compiled"]["blueprint"]
    facts = {fact["label"]: fact["value"] for fact in replay["bundle"]["identity"]["facts"]}
    assert facts["余额"] == "137"
    assert replay["bundle"]["identity"]["plate"] == "鲁A12345"
    assert replay["bundle"]["statistics"]["metrics"][1]["value"] == "137.00"
