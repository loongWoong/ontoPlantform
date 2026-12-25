"""M10.1 frozen cross-industry evaluation fixtures."""

from __future__ import annotations

import json

import pytest

from onto_platform.application.industry_fixtures import FIXTURES, fixture_contract
from onto_platform.errors import ValidationError


INDUSTRIES = ["highway_toll", "finance_lease", "equipment_maintenance"]


def test_fixture_contract_and_three_independent_samples():
    contract = fixture_contract()
    assert len(contract["dataset_refs"]) == 3
    assert len(contract["oracle_refs"]) == 3
    assert "roles" in contract["fields"]
    assert "query" in contract["oracle_sections"]
    assert "expected_rejects" in contract["oracle_sections"]

    for fixture in FIXTURES.values():
        for field in ("roles", "as_of", "window", "ontology", "records",
                      "links", "rule", "action", "oracle", "cleanup"):
            assert field in fixture
        assert fixture["oracle"]["expected_rejects"]
        assert fixture["oracle"]["action"]["before"] != fixture["oracle"]["action"]["after"]

    # The last two fixtures must not smuggle in toll/vehicle fields.
    for key in ("finance_lease", "equipment_maintenance"):
        text = json.dumps(FIXTURES[f"industry.{key}"], ensure_ascii=False)
        for forbidden in ("车牌", "收费站", "通行", "Vehicle", "TollRecord"):
            assert forbidden not in text


def test_freeze_returns_content_addressed_manifest_and_keeps_old_revision(platform):
    first = platform.fixtures.freeze(
        "highway_toll", "oracle.highway_toll", "2026-06-08.1")
    same = platform.fixtures.freeze(
        "industry.highway_toll", "oracle.highway_toll", "2026-06-08.1")
    next_revision = platform.fixtures.freeze(
        "highway_toll", "oracle.highway_toll", "2026-06-09.1")

    assert first == same
    assert next_revision != first
    old = platform.fixtures.get(first)
    new = platform.fixtures.get(next_revision)
    assert old["revision"] == "2026-06-08.1"
    assert new["revision"] == "2026-06-09.1"
    assert old["digest"] != new["digest"]
    assert old["manifest"]["dataset"]["as_of"] == "2026-06-08T00:00:00+08:00"
    assert old["manifest"]["dataset"]["roles"] == {
        "reviewer": "editor", "auditor": "viewer"}
    assert old["input_digest"] and old["oracle_digest"]
    assert old["input_snapshot_counts"]["objects"] == 8
    assert old["input_snapshot_counts"]["links"] == 5

    with pytest.raises(ValidationError, match="does not belong"):
        platform.fixtures.freeze(
            "highway_toll", "oracle.finance_lease", "2026-06-08.1")
    with pytest.raises(ValidationError, match="revision is required"):
        platform.fixtures.freeze(
            "highway_toll", "oracle.highway_toll", "")
    with pytest.raises(ValidationError, match="unknown industry fixture"):
        platform.fixtures.freeze("unknown", "oracle.unknown", "1")


@pytest.mark.parametrize("key", INDUSTRIES)
def test_industry_fixture_runs_query_rule_action_and_cleans_up(platform, key):
    result = platform.fixtures.verify(key, cleanup=True)
    assert result["passed"] is True, result
    assert result["query"]["ok"] is True
    assert result["rule"]["ok"] is True
    assert result["action"]["ok"] is True
    assert all(row["rejected"] for row in result["rejects"])
    assert result["cleanup"]["reset"] is True
    assert result["cleanup"]["deleted"] is True
    assert result["action"]["before"] != result["action"]["after"]
    assert result["manifest_ref"].startswith("fixture://industry.")
    assert result["revision"]


def test_highway_window_oracle_is_independent_and_time_excludes_boundary(platform):
    result = platform.fixtures.verify("highway_toll", cleanup=True)
    assert result["query"]["expected_ids"] == [
        "S1-01", "S2-01", "S3-02", "S4-03"]
    assert result["query"]["actual_ids"] == result["query"]["expected_ids"]
    assert result["query"]["group_actual"] == {
        "甲": 1100000, "乙": 1000000, "丙": 1200000}
    assert result["query"]["group_ok"] is True
    # The fifth row (S3-04) is exactly at the right-open window edge and is
    # intentionally not part of either the query or its group sums.
    assert "S3-04" not in result["query"]["actual_ids"]
    assert result["rule"]["actual_hits"] == ["S3-02", "S4-03"]
