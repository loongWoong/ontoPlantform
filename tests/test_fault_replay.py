"""M10.3 isolated fault replay, idempotency and recovery accounting."""

from __future__ import annotations

from onto_platform.application.fault_replay import fault_contract
from conftest import http_get, http_post, seed_workspace


def _case(platform, wid, case_ref="fault-case-1", **kwargs):
    return platform.fault.prepare_case(wid, "admin", case_ref, **kwargs)


def test_write_disconnect_does_not_repeat_side_effect_and_snapshots_compare(platform):
    assert fault_contract()["schema"] == "onto.fault-replay/1"
    wid = seed_workspace(platform)
    _case(platform, wid)
    result = platform.fault.replay(wid, "admin", "fault-case-1", "write", 7)
    assert result["status"] == "passed", result
    assert result["outcome"] == "reconciled_after_timeout"
    assert result["checks"]["actual_side_effects"] == 1
    assert result["checks"]["expected_side_effects"] == 1
    assert result["checks"]["no_duplicate_side_effect"] is True
    assert result["checks"]["duplicate_not_executed"] is True
    assert result["expectations"]["duplicate_claim_kind"] == "unknown"
    assert result["recovery"] == {"attempted": True, "timed_out": True, "recovered": True}
    assert result["cleanup"]["destroyed"] is True
    before = platform.fault.get_snapshot(wid, "admin", result["before_ref"])
    after = platform.fault.get_snapshot(wid, "admin", result["after_ref"])
    assert before["state"]["properties"]["balance"] == 1000
    assert after["state"]["properties"]["balance"] == 900
    assert len(result["ledger_refs"]) == 1
    assert after["external_receipts"] and after["external_receipts"][0]["amount"] == 100
    ledger_snapshot = platform.ctx.repo.get("fault_ledger", wid, result["ledger_refs"][0])
    record = ledger_snapshot["record"]
    assert record["status"] == "unknown"
    assert record["resolution"]["outcome"] == "applied"
    assert record["result"]["resolution"]["outcome"] == "applied"
    assert platform.fault.get_replay(wid, "admin", result["replay_ref"])["status"] == "passed"


def test_duplicate_submit_replays_without_second_effect(platform):
    wid = seed_workspace(platform)
    _case(platform, wid)
    result = platform.fault.replay(wid, "admin", "fault-case-1", "duplicate_submit", 11)
    assert result["status"] == "passed"
    assert result["outcome"] == "succeeded"
    assert result["expectations"]["duplicate_claim_kind"] == "replay"
    assert result["checks"]["actual_side_effects"] == 1
    after = platform.fault.get_snapshot(wid, "admin", result["after_ref"])
    assert after["state"]["properties"]["balance"] == 900
    assert len(after["external_receipts"]) == 1
    assert result["recovery"]["recovered"] is True


def test_expired_approval_revocation_and_version_change_block_without_side_effect(platform):
    wid = seed_workspace(platform)
    _case(platform, wid)
    expired = platform.fault.replay(wid, "admin", "fault-case-1", "approval", 2)
    assert expired["status"] == "passed" and expired["outcome"] == "approval_blocked"
    assert expired["expectations"]["apply_count"] == 0
    assert expired["ledger_refs"] == []
    after_expired = platform.fault.get_snapshot(wid, "admin", expired["after_ref"])
    assert after_expired["state"]["properties"]["balance"] == 1000
    revoked = platform.fault.replay(wid, "admin", "fault-case-1", "write", 3,
                                    fault="revoke")
    assert revoked["outcome"] == "revoked"
    assert revoked["expectations"]["apply_count"] == 0
    assert platform.fault.get_snapshot(
        wid, "admin", revoked["after_ref"])["state"]["properties"]["balance"] == 1000
    version = platform.fault.replay(wid, "admin", "fault-case-1", "precheck", 4)
    assert version["outcome"] == "precheck_conflict"
    assert version["expectations"]["version_changed"] is True
    assert version["expectations"]["apply_count"] == 0
    before = platform.fault.get_snapshot(wid, "admin", version["before_ref"])
    after = platform.fault.get_snapshot(wid, "admin", version["after_ref"])
    assert after["state"]["version"] != before["state"]["version"]
    assert after["state"]["properties"]["balance"] == 1000


def test_verification_failure_has_no_success_copy_and_restart_recovery(platform):
    wid = seed_workspace(platform)
    _case(platform, wid)
    verify = platform.fault.replay(wid, "admin", "fault-case-1", "verify", 5)
    assert verify["status"] == "passed"
    assert verify["outcome"] == "verification_failed"
    assert verify["expectations"]["reported_success"] is False
    assert verify["expectations"]["success_text_present"] is False
    assert "成功" not in verify["message"]
    assert verify["checks"]["success_text_consistent"] is True
    assert verify["checks"]["actual_side_effects"] == 1
    assert verify["recovery"]["recovered"] is False
    after = platform.fault.get_snapshot(wid, "admin", verify["after_ref"])
    assert after["ledger"][0]["status"] == "failed"
    assert after["ledger"][0]["verification"]["ok"] is False
    restart = platform.fault.replay(wid, "admin", "fault-case-1", "write", 6,
                                    fault="restart")
    assert restart["status"] == "passed"
    assert restart["outcome"] == "recovered_after_restart"
    assert restart["expectations"]["recovered"] is True
    assert restart["checks"]["actual_side_effects"] == 1
    assert restart["expectations"]["duplicate_claim_kind"] == "unknown"
    assert restart["recovery"]["timed_out"] is True
    assert restart["recovery"]["recovered"] is True
    assert platform.fault.get_snapshot(
        wid, "admin", restart["after_ref"])["state"]["properties"]["balance"] == 900


def test_recovery_denominator_includes_timeouts(platform):
    wid = seed_workspace(platform)
    _case(platform, wid)
    normal = platform.fault.replay(wid, "admin", "fault-case-1", "duplicate_submit", 8)
    timed = platform.fault.replay(wid, "admin", "fault-case-1", "write", 9)
    assert normal["recovery"]["timed_out"] is False
    assert timed["recovery"]["timed_out"] is True
    stats = platform.fault.recovery_stats(wid, "admin", "fault-case-1")
    assert stats["total"] == 2 and stats["denominator"] == 2
    assert stats["timed_out"] == 1 and stats["recovered"] == 2
    assert stats["timeouts_in_denominator"] is True
    assert stats["recovery_success_rate"] == 1.0


def test_fault_http_prepare_replay_snapshot_and_stats(platform, http_server):
    wid = seed_workspace(platform)
    base, _ = http_server
    prefix = f"/api/workspaces/{wid}"
    status, described = http_get(base, prefix + "/fault/describe?user=admin")
    assert status == 200 and described["schema"] == "onto.fault-replay/1"
    status, case = http_post(base, prefix + "/fault/cases?user=admin", {
        "case_ref": "http-case", "initial_balance": 500, "amount": 50})
    assert status == 200, case
    status, result = http_post(base, prefix + "/fault/replay?user=admin", {
        "case_ref": "http-case", "boundary": "write", "seed": 4})
    assert status == 200, result
    assert result["status"] == "passed"
    assert result["expectations"]["apply_count"] == 1
    status, snap = http_get(base, prefix + f"/fault/snapshots/{result['after_ref']}?user=admin")
    assert status == 200 and snap["state"]["properties"]["balance"] == 450
    status, stats = http_get(base, prefix + "/fault/recovery-stats?user=admin&case_ref=http-case")
    assert status == 200 and stats["denominator"] == 1
