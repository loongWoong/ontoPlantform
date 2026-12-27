"""M03.3 durable workflow tasks: DAG, checkpoints, concurrency, cancellation and compensation."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import threading

import pytest

from onto_platform.application.task_workflow import TaskWorkflowService, workflow_contract
from onto_platform.bootstrap import PlatformConfig, build_platform
from onto_platform.errors import ConcurrencyConflictError, ValidationError
from tests.conftest import seed_workspace


def test_workflow_contract_and_dependency_cycle_rejection(platform, workspace_id):
    contract = workflow_contract()
    assert contract["schema"] == "onto.task-workflow/1"
    assert contract["resume"].startswith("task.resume")
    assert "compare-and-set" in contract["concurrency"]
    for steps in [
        [{"id": "a", "depends_on": ["a"]}],
        [{"id": "a", "depends_on": ["b"]}, {"id": "b", "depends_on": ["a"]}],
        [{"id": "a", "depends_on": ["missing"]}],
        [{"id": "a"}, {"id": "a"}],
    ]:
        with pytest.raises(ValidationError):
            platform.task_workflow.start(workspace_id, "admin", "bad-dag", steps)


def test_workflow_input_refs_and_retry_limit(platform, workspace_id):
    service = platform.task_workflow
    started = service.start(workspace_id, "admin", "retry-task", [
        {"id": "prepare", "kind": "noop"},
        {"id": "flaky", "depends_on": ["prepare"], "kind": "fail",
         "max_attempts": 2, "input_refs": {"seen": "inputs.amount"}},
    ], {"amount": 42})
    assert started["status"] == "active"
    assert [s["status"] for s in started["steps"]] == ["ready", "pending"]
    version = started["checkpoint_version"]
    result = service.resume(workspace_id, "admin", "retry-task", version)
    assert result["step_id"] == "prepare" and result["status"] == "active"
    prepared = service.get(workspace_id, "admin", "retry-task")
    assert prepared["steps"][0]["result"]["payload"] == {}
    # First attempt of the failing step is retried, second reaches the bound.
    result = service.resume(workspace_id, "admin", "retry-task",
                            result["checkpoint_version"])
    assert result["step_id"] == "flaky" and result["status"] == "active"
    flaky = service.get(workspace_id, "admin", "retry-task")["steps"][1]
    assert flaky["attempts"] == 1 and flaky["status"] == "ready"
    result = service.resume(workspace_id, "admin", "retry-task",
                            result["checkpoint_version"])
    final = service.get(workspace_id, "admin", "retry-task")
    assert final["status"] == "failed"
    assert final["steps"][1]["attempts"] == 2
    assert final["steps"][1]["status"] == "failed"
    assert final["results"]["prepare"]["ok"] is True

    bad = service.start(workspace_id, "admin", "missing-ref", [
        {"id": "x", "kind": "noop", "max_attempts": 1,
         "input_refs": {"seen": "inputs.nope"}}])
    result = service.resume(workspace_id, "admin", "missing-ref",
                            bad["checkpoint_version"])
    assert result["status"] == "failed"
    assert "missing" in service.get(workspace_id, "admin", "missing-ref")["steps"][0]["error"]


def test_two_clients_resume_one_claim_and_cancel_stops_dispatch(platform, workspace_id):
    service = platform.task_workflow
    started = service.start(workspace_id, "admin", "claim-task", [
        {"id": "first", "kind": "noop"},
        {"id": "second", "depends_on": ["first"], "kind": "noop"},
    ])
    version = started["checkpoint_version"]
    barrier = threading.Barrier(2)

    def client():
        barrier.wait()
        try:
            return ("ok", service.resume(workspace_id, "admin", "claim-task", version))
        except ConcurrencyConflictError as exc:
            return ("conflict", str(exc))

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: client(), range(2)))
    assert sum(kind == "ok" for kind, _ in outcomes) == 1
    assert sum(kind == "conflict" for kind, _ in outcomes) == 1
    task = service.get(workspace_id, "admin", "claim-task")
    assert sum(h["event"] == "step.completed" for h in task["history"]) == 1
    assert task["steps"][0]["status"] == "succeeded"
    assert task["steps"][1]["status"] == "ready"

    cancel = service.cancel(workspace_id, "admin", "claim-task",
                            task["checkpoint_version"])
    assert cancel["status"] == "cancelled"
    no_dispatch = service.resume(workspace_id, "admin", "claim-task",
                                 cancel["_version"])
    assert no_dispatch["status"] == "cancelled"
    after = service.get(workspace_id, "admin", "claim-task")
    assert [s["status"] for s in after["steps"]] == ["succeeded", "cancelled"]
    assert sum(h["event"] == "step.claimed" for h in after["history"]) == 1


def test_workflow_invoke_step_uses_unified_channel_and_idempotency(platform, workspace_id):
    gateway = platform.ctx.gateway_for(workspace_id)
    before = gateway.get_object("Vehicle/V001")["properties"]["balance"]
    started = platform.task_workflow.start(workspace_id, "admin", "invoke-task", [
        {"id": "charge", "kind": "invoke", "capability_id": "Vehicle.recharge",
         "payload": {"target": "Vehicle/V001", "args": {"amount": 3}}},
    ])
    result = platform.task_workflow.resume(
        workspace_id, "admin", "invoke-task", started["checkpoint_version"])
    task = platform.task_workflow.get(workspace_id, "admin", "invoke-task")
    assert result["status"] == "succeeded"
    assert gateway.get_object("Vehicle/V001")["properties"]["balance"] == before + 3
    assert task["steps"][0]["result"]["execution_id"]
    assert not task["steps"][0]["result"]["result"].get("idempotent_replay")


def test_compensation_failure_goes_manual_and_keeps_original_ledger(platform, workspace_id):
    service = platform.task_workflow
    started = service.start(workspace_id, "admin", "comp-task", [
        {"id": "refund", "kind": "noop",
         "compensation": {"kind": "fail", "error": "bank unavailable"}},
        {"id": "notify", "depends_on": ["refund"], "kind": "fail", "max_attempts": 1},
    ])
    result = service.resume(workspace_id, "admin", "comp-task",
                            started["checkpoint_version"])
    result = service.resume(workspace_id, "admin", "comp-task",
                            result["checkpoint_version"])
    task = service.get(workspace_id, "admin", "comp-task")
    assert result["status"] == "manual_required"
    assert task["status"] == "manual_required"
    refund = task["steps"][0]
    assert refund["status"] == "succeeded"
    assert refund["result"]["ok"] is True
    assert refund["compensation_status"] == "failed"
    assert "bank unavailable" in refund["compensation_error"]
    assert task["results"]["refund"]["ok"] is True
    assert task["steps"][1]["status"] == "failed"
    assert any(h["event"] == "compensation.failed" for h in task["history"])


def test_restart_waits_for_approval_then_two_clients_resume_once(tmp_path, request):
    db = str(tmp_path / "workflow.db")
    first = build_platform(PlatformConfig(store="sqlite", db_path=db))
    request.addfinalizer(first.close)
    wid = seed_workspace(first)
    started = first.task_workflow.start(wid, "admin", "restart-task", [
        {"id": "approval", "kind": "approval"},
        {"id": "after", "depends_on": ["approval"], "kind": "noop"},
    ], {"amount": 7})
    assert started["status"] == "waiting_approval"
    version = started["checkpoint_version"]

    restarted = build_platform(PlatformConfig(store="sqlite", db_path=db))
    request.addfinalizer(restarted.close)
    pending = restarted.task_workflow.get(wid, "admin", "restart-task")
    assert pending["status"] == "waiting_approval"
    assert pending["checkpoint_version"] == version
    barrier = threading.Barrier(2)

    def client():
        service = TaskWorkflowService(restarted.ctx, restarted)
        barrier.wait()
        try:
            return ("ok", service.resume(
                wid, "admin", "restart-task", version,
                {"approve_steps": ["approval"]}))
        except ConcurrencyConflictError:
            return ("conflict", None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: client(), range(2)))
    assert sum(kind == "ok" for kind, _ in outcomes) == 1
    assert sum(kind == "conflict" for kind, _ in outcomes) == 1
    after_claim = restarted.task_workflow.get(wid, "admin", "restart-task")
    assert sum(h["event"] == "step.completed" for h in after_claim["history"]) == 1
    result = restarted.task_workflow.resume(
        wid, "admin", "restart-task", after_claim["checkpoint_version"])
    assert result["step_id"] == "after" and result["status"] == "succeeded"
    final = restarted.task_workflow.get(wid, "admin", "restart-task")
    assert final["status"] == "succeeded"
    assert final["inputs"]["amount"] == 7
