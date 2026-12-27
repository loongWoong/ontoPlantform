"""M03.2 handoff grants, scoped/expiring delegation and SDK acceptance."""

from __future__ import annotations

import sys
import os
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from onto_platform.application.task_handoff import handoff_contract
from onto_platform.errors import AccessDeniedError, ConcurrencyConflictError, ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sdk/python"))
from onto_sdk import OntoAccessDeniedError, OntoClient, OntoNotFoundError  # noqa: E402


SCOPES = ["task.read", "evidence.read", "input.write", "task.resume"]


def _task(platform, wid, actor="admin", task_id="task-h1"):
    platform.context.resolve(wid, actor, task_id, ["TollStation/ST001"])
    return task_id


def test_handoff_contract_grants_scoped_bounded_reference(platform, workspace_id):
    contract = handoff_contract()
    assert contract["schema"] == "onto.task-handoff/1"
    assert contract["handoff"].startswith("task.handoff")
    assert "grant_ref is a reference" in contract["identity"]
    task_id = _task(platform, workspace_id)
    platform.workspaces.add_member(workspace_id, "bob", "editor", "admin")
    platform.workspaces.add_member(workspace_id, "carol", "viewer", "admin")
    grant_ref = platform.tasks.handoff(workspace_id, "admin", task_id,
        "user:bob", SCOPES, "2099-01-01T00:00:00+00:00")
    grant = platform.tasks.get_grant(workspace_id, "admin", grant_ref)
    assert grant["delegate_id"] == "bob" and grant["delegate_kind"] == "user"
    assert grant["status"] == "active" and set(grant["scope"]) == set(SCOPES)
    assert grant["task_id"] == task_id and grant["grant_ref"] == grant_ref

    progress = platform.tasks.get_progress(workspace_id, "bob", task_id, grant_ref)
    assert progress["state"] == "ready" and progress["version"] == 1
    assert progress["delegation"]["grant_ref"] == grant_ref
    evidence = platform.tasks.get_evidence(workspace_id, "bob", task_id, grant_ref)
    assert evidence["evidence"][0]["kind"] == "context_summary"
    with pytest.raises(AccessDeniedError):
        platform.tasks.get_progress(workspace_id, "bob", task_id)
    with pytest.raises(AccessDeniedError, match="different delegate"):
        platform.tasks.get_progress(workspace_id, "carol", task_id, grant_ref)


def test_handoff_revoke_expiry_scope_and_current_role_are_enforced(platform, workspace_id):
    task_id = _task(platform, workspace_id)
    platform.workspaces.add_member(workspace_id, "bob", "editor", "admin")
    platform.workspaces.add_member(workspace_id, "carol", "viewer", "admin")
    read_only = platform.tasks.handoff(workspace_id, "admin", task_id, "user:bob",
        ["task.read"], "2099-01-01T00:00:00+00:00")
    with pytest.raises(AccessDeniedError, match="does not include"):
        platform.tasks.submit_input(workspace_id, "bob", task_id, read_only, {"x": 1})
    viewer_resume = platform.tasks.handoff(workspace_id, "admin", task_id,
        "user:carol", ["task.resume"], "2099-01-01T00:00:00+00:00")
    with pytest.raises(AccessDeniedError):
        platform.tasks.resume(workspace_id, "carol", task_id, viewer_resume, 1, {})

    full = platform.tasks.handoff(workspace_id, "admin", task_id, "user:bob",
        SCOPES, "2099-01-01T00:00:00+00:00")
    progress = platform.tasks.submit_input(workspace_id, "bob", task_id, full,
        {"timezone": "Asia/Shanghai"})
    assert progress["inputs"]["timezone"] == "Asia/Shanghai"
    with pytest.raises(ConcurrencyConflictError):
        platform.tasks.resume(workspace_id, "bob", task_id, full, 0, {})
    resumed = platform.tasks.resume(workspace_id, "bob", task_id, full, 1,
        {"filters": {"level": "high"}})
    assert resumed["status"] == "ready" and resumed["version"] == 2
    assert platform.ctx.repo.get("interaction_context", workspace_id, task_id)["owner"] == "admin"
    platform.tasks.revoke(workspace_id, "admin", full)
    with pytest.raises(AccessDeniedError, match="revoked"):
        platform.tasks.get_progress(workspace_id, "bob", task_id, full)
    with pytest.raises(ValidationError, match="future"):
        platform.tasks.handoff(workspace_id, "admin", task_id, "user:bob",
            ["task.read"], "2000-01-01T00:00:00+00:00")
    with pytest.raises(ValidationError, match="scope"):
        platform.tasks.handoff(workspace_id, "admin", task_id, "user:bob",
            ["delete.universe"], "2099-01-01T00:00:00+00:00")

    expired = platform.tasks.handoff(workspace_id, "admin", task_id, "user:bob",
        ["task.read"], "2099-01-01T00:00:00+00:00")
    row = platform.ctx.repo.get("task_handoff", workspace_id, expired)
    row["expires_at"] = "2000-01-01T00:00:00+00:00"
    platform.ctx.repo.put("task_handoff", workspace_id, expired, row)
    with pytest.raises(AccessDeniedError, match="expired"):
        platform.tasks.get_progress(workspace_id, "bob", task_id, expired)


def test_python_sdk_cross_process_http_flow_and_grant_revocation(platform, workspace_id, http_server):
    platform.workspaces.add_member(workspace_id, "bob", "editor", "admin")
    base, wid = http_server
    owner = OntoClient(base, actor="admin")
    task = owner.start_task(wid, "sdk-task", focus_refs=["TollStation/ST001"])
    grant_ref = task.handoff("user:bob", SCOPES, "2099-01-01T00:00:00+00:00")
    delegate = OntoClient(base, actor="bob")
    same_task = delegate.task(wid, "sdk-task")
    progress = same_task.progress(grant_ref)
    assert progress["state"] == "ready" and progress["version"] == 1
    saved = same_task.submit_input({"timezone": "Asia/Shanghai"}, grant_ref)
    assert saved["inputs"]["timezone"] == "Asia/Shanghai"
    resumed = same_task.resume(progress["version"],
        {"filters": {"level": "high"}}, grant_ref)
    assert resumed["status"] == "ready" and resumed["version"] == 2
    evidence = same_task.evidence(grant_ref)
    assert evidence["task_id"] == "sdk-task"
    assert delegate.get_grant(wid, grant_ref)["delegate_id"] == "bob"
    pages = list(delegate.iter_context_evidence(wid, resumed["context_ref"], limit=1))
    assert isinstance(pages, list)

    owner.revoke_handoff(wid, grant_ref)
    with pytest.raises(OntoAccessDeniedError):
        list(delegate.iter_context_evidence(wid, resumed["context_ref"], limit=1))
    with pytest.raises(OntoAccessDeniedError):
        same_task.progress(grant_ref)
    with pytest.raises(OntoNotFoundError):
        delegate.task(wid, "missing-task").progress()
    no_grant = OntoClient(base, actor="bob")
    with pytest.raises(OntoAccessDeniedError):
        no_grant.task(wid, "sdk-task").progress()


def test_external_mcp_reads_the_same_handoff_progress(platform, workspace_id):
    pytest.importorskip("mcp.server.fastmcp")
    from onto_platform.interfaces.mcp import build_server
    from tests.test_mcp import _ok

    task_id = _task(platform, workspace_id, task_id="mcp-task")
    platform.workspaces.add_member(workspace_id, "bob", "editor", "admin")
    grant = platform.tasks.handoff(
        workspace_id, "admin", task_id, "user:bob", ["task.read"],
        "2099-01-01T00:00:00+00:00")
    server = build_server(platform=platform, workspace_id=workspace_id,
                          actor="bob", enable_write=False)
    result = _ok(server, "platform_read", {
        "domain": "tasks", "action": "get_progress",
        "payload": {"task_id": task_id, "grant_ref": grant}})
    assert result["data"]["task_id"] == task_id
    assert result["data"]["state"] == "ready"
    assert result["data"]["delegation"]["grant_ref"] == grant


def test_typescript_sdk_reads_the_same_progress(platform, workspace_id, http_server):
    node = shutil.which("node")
    dist = Path(__file__).resolve().parents[1] / "sdk/typescript/dist/index.js"
    if not node or not dist.exists():
        pytest.skip("compiled TypeScript SDK or node is not available")
    task_id = _task(platform, workspace_id, task_id="ts-task")
    platform.workspaces.add_member(workspace_id, "bob", "editor", "admin")
    grant = platform.tasks.handoff(
        workspace_id, "admin", task_id, "user:bob", SCOPES,
        "2099-01-01T00:00:00+00:00")
    platform.tasks.submit_input(workspace_id, "bob", task_id, grant,
                                {"timezone": "Asia/Shanghai"})
    platform.tasks.resume(workspace_id, "bob", task_id, grant, 1, {})
    base, wid = http_server
    script = (
        "const sdk = await import('file://' + process.cwd() + '/sdk/typescript/dist/index.js');"
        "const client = new sdk.OntoClient({baseUrl: process.env.ONTO_URL, actor: 'bob'});"
        "const task = client.task(process.env.ONTO_WORKSPACE, 'ts-task');"
        "const progress = await task.progress(process.env.ONTO_GRANT);"
        "const evidence = await task.evidence(process.env.ONTO_GRANT);"
        "console.log(JSON.stringify({progress, evidence}));"
    )
    completed = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "ONTO_URL": base, "ONTO_WORKSPACE": wid,
             "ONTO_GRANT": grant},
        capture_output=True, text=True, check=True,
    )
    payload = json.loads(completed.stdout.strip().splitlines()[-1])
    assert payload["progress"]["status"] == "active"
    assert payload["progress"]["state"] == "ready"
    assert payload["progress"]["version"] == 2
    assert payload["evidence"]["task_id"] == task_id
