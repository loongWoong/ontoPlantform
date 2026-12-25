"""M04.2 data profiles, key candidates, standards and report history."""

from __future__ import annotations

import pytest

from onto_platform.application.data_profile import profile_contract
from onto_platform.errors import ValidationError


ROWS = [
    {"serial": "S1", "site": "A", "amount": 10, "status": "paid",
     "updated_at": "2026-12-01T10:00:00Z", "phone": "13800000001"},
    {"serial": "S1", "site": "B", "amount": 20, "status": "paid",
     "updated_at": "2026-12-02T10:00:00Z", "phone": "13800000002"},
    {"serial": "S2", "site": "A", "amount": None, "status": "unknown",
     "updated_at": "not-a-date", "phone": "13800000003"},
]


def _snapshot(platform, wid, rows, *, limit=20):
    source = platform.data.connect_source(
        wid, "admin", "画像数据", "static", assets=[{"name": "txns", "config": {"rows": rows}}])
    return platform.data.discover(wid, "admin", source["id"], limit=limit)["snapshot_ref"]


def test_duplicate_single_key_blocks_and_joint_key_recheck_keeps_both_reports(platform, workspace_id):
    assert profile_contract()["schema"] == "onto.data-profile/1"
    snapshot_ref = _snapshot(platform, workspace_id, ROWS)
    before = platform.profile.check(workspace_id, "admin", snapshot_ref,
                                    ["serial"], "generic")
    assert before["coverage"]["full_scope"] is True
    assert before["coverage"]["sample_rows"] == 3 and before["coverage"]["total_rows"] == 3
    check = before["profiles"]["txns"]["key_check"]
    assert check["status"] == "blocked" and check["duplicate_count"] == 1
    assert check["requires_full_check"] is False
    duplicate = next(v for v in before["violations"] if v["code"] == "duplicate_key")
    assert duplicate["fields"] == ["serial"] and duplicate["key"] == {"serial": "S1"}
    assert duplicate["fix"]["action"] == "add_key_field"
    assert duplicate["fix"]["suggested_key_fields"] == ["serial", "site"]

    after = platform.profile.check(workspace_id, "admin", snapshot_ref,
                                   ["serial", "site"], "generic")
    joint = after["profiles"]["txns"]["key_check"]
    assert joint["status"] == "confirmed" and joint["duplicate_count"] == 0
    assert after["previous_report_ref"] == before["report_ref"]
    assert before["report_ref"] != after["report_ref"]
    history = platform.profile.reports(workspace_id, "admin", snapshot_ref)
    assert {row["report_ref"] for row in history} == {before["report_ref"], after["report_ref"]}
    assert all("key_check" in row["profiles"]["txns"] for row in history)


def test_profile_stats_include_nulls_enums_units_time_and_field_fixes(platform, workspace_id):
    snapshot_ref = _snapshot(platform, workspace_id, ROWS)
    report = platform.profile.check(workspace_id, "admin", snapshot_ref, [], "generic")
    metrics = report["profiles"]["txns"]
    assert metrics["null_counts"]["amount"] == 1
    assert metrics["distinct_counts"]["serial"] == 2
    assert metrics["enums"]["status"] == ["paid", "unknown"]
    assert metrics["time_distribution"]["updated_at"]["parsed"] == 2
    assert metrics["time_distribution"]["updated_at"]["invalid"] == 1
    assert metrics["time_distribution"]["updated_at"]["min"].startswith("2026-12-01")
    invalid_time = next(v for v in report["violations"] if v["code"] == "invalid_time")
    assert invalid_time["field"] == "updated_at"
    assert invalid_time["fix"]["action"] == "normalize_time"
    candidates = metrics["key_candidates"]
    assert any(c["fields"] == ["serial"] and c["status"] == "needs_full_check"
               for c in candidates) is False  # serial duplicates are not a candidate
    assert any(c["fields"] == ["updated_at"] and c["status"] == "confirmed"
               for c in candidates)

    standard = platform.profile.register_standard(
        workspace_id, "admin", "txn_std", {
            "name": "交易标准", "not_null": ["serial", "amount"],
            "unique": [["serial", "site"]],
            "enums": {"status": ["paid", "open"]},
            "units": {"amount": "CNY"}, "time_fields": ["updated_at"],
        })
    assert standard["id"] == "txn_std"
    second = platform.profile.check(workspace_id, "admin", snapshot_ref, [], "txn_std")
    codes = {v["code"] for v in second["violations"]}
    assert {"not_null", "enum_invalid", "unit_unverified"} <= codes
    not_null = next(v for v in second["violations"] if v["code"] == "not_null")
    assert not_null["field"] == "amount" and not_null["fix"]["field"] == "amount"
    enum = next(v for v in second["violations"] if v["code"] == "enum_invalid")
    assert enum["field"] == "status" and "unknown" in enum["values"]
    assert enum["fix"]["allowed_values"] == ["paid", "open"]
    unit = next(v for v in second["violations"] if v["code"] == "unit_unverified")
    assert unit["field"] == "amount" and unit["expected"] == "CNY"
    assert isinstance(second["coverage"]["columns_checked"], int)
    assert any(row["id"] == "generic" for row in platform.profile.list_standards(workspace_id, "admin"))
    assert any(row["id"] == "txn_std" for row in platform.profile.list_standards(workspace_id, "admin"))


def test_sample_only_result_is_pending_full_check_not_a_key_confirmation(platform, workspace_id):
    source = platform.data.connect_source(
        workspace_id, "admin", "抽样数据", "static",
        assets=[{"name": "txns", "config": {"rows": ROWS}}])
    snapshot = platform.data.discover(workspace_id, "admin", source["id"], limit=1)
    assert snapshot["assets"][0]["truncated"] is True
    report = platform.profile.check(workspace_id, "admin", snapshot["snapshot_ref"],
                                    ["serial"], "generic")
    check = report["profiles"]["txns"]["key_check"]
    assert check["status"] == "needs_full_check" and check["requires_full_check"] is True
    assert report["coverage"]["full_scope"] is False
    assert report["coverage"]["confirmation"] == "pending_full_check"
    assert report["coverage"]["sample_rows"] == 1 and report["coverage"]["total_rows"] == 3
    assert any(v["code"] == "sample_only" and v["severity"] == "warning"
               for v in report["violations"])
    with pytest.raises(ValidationError):
        platform.profile.check(workspace_id, "admin", snapshot["snapshot_ref"],
                               [1], "generic")


def test_profile_http_standards_check_and_reports(platform, workspace_id, http_server):
    from conftest import http_get, http_post
    base, wid = http_server
    snapshot_ref = _snapshot(platform, wid, ROWS)
    status, desc = http_get(base, f"/api/workspaces/{wid}/profile/describe?user=admin")
    assert status == 200 and desc["schema"] == "onto.data-profile/1"
    status, standards = http_get(base, f"/api/workspaces/{wid}/profile/standards?user=admin")
    assert status == 200 and standards
    status, report = http_post(base, f"/api/workspaces/{wid}/profile/check?user=admin",
                               {"snapshot_ref": snapshot_ref, "key_fields": ["serial"],
                                "standard_ref": "generic"})
    assert status == 200 and report["profiles"]["txns"]["key_check"]["status"] == "blocked"
    status, registered = http_post(base, f"/api/workspaces/{wid}/profile/standards?user=admin",
                                   {"standard_id": "http_std",
                                    "rules": {"not_null": ["serial"], "enums": {}}})
    assert status == 200 and registered["id"] == "http_std"
    status, reports = http_get(base,
                               f"/api/workspaces/{wid}/profile/reports?snapshot_ref={snapshot_ref}&user=admin")
    assert status == 200 and any(row["report_ref"] == report["report_ref"] for row in reports)
