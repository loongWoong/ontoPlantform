"""V01: deterministic question interpretation and clarification."""

from onto_platform.interfaces.smart_ui import compile_smart_ui


def _compile(platform, wid, question, roles=("viewer",)):
    return compile_smart_ui(platform, wid, "admin", question, list(roles))


def test_question_picks_target_instance_and_metric_from_real_records(platform, workspace_id):
    result = _compile(platform, workspace_id, "鲁B67890 的余额趋势")
    interpretation = result["interpretation"]
    assert interpretation["target"]["object"] == "Vehicle"
    assert interpretation["target"]["instance"]["key"] == "plate"
    assert interpretation["target"]["instance"]["value"] == "鲁B67890"
    assert interpretation["metric"]["field"] == "balance"
    assert interpretation["metric"]["aggregation"] == "sum"
    assert interpretation["metric"]["source"] == "numeric_property"
    assert interpretation["clarifications"] == []

    compiled = result["compiled"]
    assert compiled["artifacts"]["intent"]["object"] == "Vehicle"
    assert compiled["artifacts"]["questionInterpretation"] == interpretation
    assert compiled["blueprint"]["context"]["focus"]["value"] == "鲁B67890"
    assert result["bundle"]["identity"]["plate"] == "鲁B67890"


def test_question_can_select_another_object_type_and_refocus(platform, workspace_id):
    result = _compile(platform, workspace_id, "查看收费站")
    interpretation = result["interpretation"]
    assert interpretation["target"]["object"] == "TollStation"
    assert interpretation["target"]["instance"] is None
    assert interpretation["target"]["source"] == "object"
    assert result["compiled"]["artifacts"]["intent"]["object"] == "TollStation"
    assert result["bundle"]["identity"]["objectType"] == "TollStation"


def test_time_filter_and_metric_phrases_are_parsed(platform, workspace_id):
    filtered = _compile(platform, workspace_id, "近七天余额低于 50 的车辆")
    interpretation = filtered["interpretation"]
    assert interpretation["target"]["object"] == "Vehicle"
    assert interpretation["time"]["kind"] == "rolling"
    assert interpretation["time"]["amount"] == 7
    assert interpretation["time"]["seconds"] == 7 * 86400
    assert interpretation["time"]["unapplied"] == "目标对象没有时间属性"
    assert interpretation["filters"] == [{
        "object": "Vehicle", "field": "balance", "op": "lt",
        "value": 50, "text": "余额低于 50",
    }]
    # The field is used as a filter, not silently turned into a sum metric.
    assert interpretation["metric"] is None

    ranged = _compile(platform, workspace_id, "2026-01-01 至 2026-01-07 查看车辆")
    assert ranged["interpretation"]["time"] == {
        "kind": "range", "start": "2026-01-01", "end": "2026-01-07",
        "text": "2026-01-01 至 2026-01-07",
        "unapplied": "目标对象没有时间属性",
    }


def test_comparison_and_relation_phrases_are_structured(platform, workspace_id):
    compared = _compile(platform, workspace_id, "按车牌对比车辆余额")
    comparison = compared["interpretation"]["comparison"]
    assert comparison == {"kind": "group", "dimension": "plate"}
    assert compared["interpretation"]["metric"]["field"] == "balance"

    path = _compile(platform, workspace_id, "从车辆到收费站")
    interpretation = path["interpretation"]
    assert interpretation["target"]["object"] == "Vehicle"
    assert interpretation["target"]["source"] == "relation_path"
    assert [item["name"] for item in interpretation["relations"]] == ["passes"]
    assert interpretation["clarifications"] == []

    two = _compile(platform, workspace_id, "对比两辆车")
    assert two["interpretation"]["comparison"] == {
        "kind": "records", "refs": ["Vehicle/V001", "Vehicle/V002"],
    }


def test_multiple_object_candidates_request_clarification(platform, workspace_id):
    result = _compile(platform, workspace_id, "查看车辆和收费站")
    assert result["compiled"] is None
    assert result["bundle"] is None
    assert "多个对象类型" in result["error"]
    clarification = result["interpretation"]["clarifications"][0]
    assert clarification["kind"] == "object"
    assert {item["id"] for item in clarification["options"]} == {
        "Vehicle", "TollStation",
    }


def test_metric_definition_is_preferred_and_default_focus_is_explicit(platform, workspace_id):
    platform.business_metrics.create(
        workspace_id, "admin", "vehicle_balance", "车辆余额", "Vehicle", "sum",
        field="balance", unit="元", precision=2)
    result = _compile(platform, workspace_id, "车辆余额趋势")
    metric = result["interpretation"]["metric"]
    assert metric["key"] == "vehicle_balance"
    assert metric["name"] == "车辆余额"
    assert metric["unit"] == "元"
    assert metric["source"] == "metric_definition"

    defaulted = _compile(platform, workspace_id, "为什么异常")
    target = defaulted["interpretation"]["target"]
    assert target["object"] == defaulted["compiled"]["artifacts"]["intent"]["object"]
    assert target["source"] == "default_focus"
    assert defaulted["compiled"]["ok"] is True


def test_question_interpretation_does_not_claim_unsupported_metric(platform, workspace_id):
    result = _compile(platform, workspace_id, "车辆收入趋势")
    assert result["compiled"] is None
    assert result["interpretation"]["metric"] is None
    clarification = result["interpretation"]["clarifications"][0]
    assert clarification["kind"] == "metric"
    assert "「收入」" in clarification["question"]
    assert result["error"].startswith("需要补充条件：")


def test_selection_and_pruning_evidence_is_explicit(platform, workspace_id):
    result = _compile(platform, workspace_id, "车辆轨迹")
    artifacts = result["compiled"]["artifacts"]
    intent = artifacts["intent"]
    assert intent["resolution"]
    text = "\n".join(intent["resolution"])
    assert "问题解析：对象 Vehicle" in text
    assert "业务目标：trace" in text
    assert "最终视角：identity, relationship" in text
    assert "裁剪：timeline · 本体不支持" in text
    assert "角色权限（viewer）" in text
    capabilities = {item["perspective"]: item for item in artifacts["capabilities"]}
    assert capabilities["identity"]["component"] == "ObjectCard"
    assert capabilities["identity"]["selected"] is True
    assert capabilities["statistics"]["component"] == "StatisticChart"
    assert capabilities["statistics"]["selected"] is False
    assert "relationship" in artifacts["finalPerspectives"]
    assert "statistics" not in artifacts["finalPerspectives"]


def test_different_question_goals_produce_different_plans(platform, workspace_id):
    trace = _compile(platform, workspace_id, "车辆轨迹")["compiled"]
    trend = _compile(platform, workspace_id, "查看余额趋势")["compiled"]
    assert trace["artifacts"]["intent"]["goal"] != trend["artifacts"]["intent"]["goal"]
    assert set(trace["artifacts"]["finalPerspectives"]) != set(
        trend["artifacts"]["finalPerspectives"])
    assert trace["programHash"] != trend["programHash"]
    assert "view_relationship" in trace["program"]
    assert "view_statistics" in trend["program"]
