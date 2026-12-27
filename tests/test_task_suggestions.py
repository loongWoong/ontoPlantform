"""Literal-only guidance from the current ontology, with no implicit writes."""
import pytest

from onto_platform.errors import AccessDeniedError


def test_query_from_chinese_text_runs_with_exact_scope(platform, workspace_id):
    p, w, actor = platform, workspace_id, "admin"
    g = p.task_guide
    chosen = g.recommend(w, actor, "查询余额大于10且余额不超过100元的车辆，最多返回1条")
    assert chosen["next_action"] == "validate" and chosen["missing"] == []
    inputs = chosen["suggested_inputs"]
    assert inputs == {"object_type": "Vehicle","filters":{"balance__gt":10,"balance__lte":100},"limit":1}
    report = g.validate(w,actor,"query_objects",inputs)
    assert report["valid"] and not p.ctx.repo.list("task_run", w)
    task = g.begin(w,actor,"query_objects",inputs,report["preview_digest"],"single")
    p.tasks.run_checks(w,actor,"single",task["checkpoint_version"])
    assert len(g.get_result(w,actor,"single")["rows"]) == 1


@pytest.mark.parametrize("intent,expected", [
    ("查询余额不低于一百的车辆", {"balance__gte":100}),
    ("查询余额≥0的车辆", {"balance__gte":0}),
    ("查询车辆，balance <= -1.5", {"balance__lte":-1.5}),
    ("查询车辆车牌等于“鲁A12345”", {"plate":"鲁A12345"}),
    ("查询车辆车牌包含“或”", {"plate__contains":"或"}),
    ('查看收费站，拥堵等于"运行中"', {"status":"运行中"}),
])
def test_aliases_and_literals(platform, workspace_id, intent, expected):
    q = platform.task_guide.recommend(workspace_id,"admin",intent)
    assert q["suggested_inputs"]["filters"] == expected


@pytest.mark.parametrize("detail", [
    "余额大于20或余额小于0", "余额大于10且余额大于20", "余额大于30美元", "余额大于15 分",
    "余额大于10且未知属性小于10", "余额大于100万", "余额超过10,000", "余额超过1.5%", "车牌为鲁A",
    "余额低于0.12345678901234567890123", "余额大于0并且余额小于", "余额超过一百二",
    "余额大于10，最多501条", "余额超过10，最多3条，前2条", "余额大于10至30", "余额低于9999999999999999999",
])
def test_ambiguous_filters_never_fall_back_to_partial_scope(platform, workspace_id, detail):
    q = platform.task_guide.recommend(workspace_id,"admin","查询车辆，" + detail)
    assert q["next_action"] == "clarify", q
    assert q["question"] == q["clarifications"][0]["message"]
    assert q["suggested_inputs"] == {"object_type":"Vehicle"}


def test_rule_condition_does_not_create_or_activate_rule(platform, workspace_id):
    p, w = platform, workspace_id
    q = p.task_guide.recommend(w,"admin","为车辆创建规则，余额低于一百元就提醒")
    assert q["next_action"] == "complete_inputs"
    assert q["suggested_inputs"]["condition"] == {"field":"balance","op":"lt","value":100}
    assert q["missing"] == ["name","object_refs"]
    assert not p.ctx.repo.list("rule",w)


def test_masked_fields_excluded_in_choices_and_suggestions(platform, workspace_id, monkeypatch):
    p, w = platform, workspace_id
    monkeypatch.setattr(p.objects,"_masked_fields",lambda *args: {"balance"})
    choices = p.task_guide.get_options(w,"admin","objects")
    obj = next(x for x in choices["items"] if x["id"]=="Vehicle")
    assert [f["name"] for f in obj["properties"]] == ["plate"]
    answer = p.task_guide.recommend(w,"admin","查询余额大于10的车辆")
    assert answer["next_action"] == "clarify" and "balance" not in str(answer)
    with pytest.raises(AccessDeniedError):
        p.task_guide.validate(w,"admin","create_rule",{
            "object_type":"Vehicle","object_refs":["Vehicle/V001"],"name":"金额",
            "condition":{"all":[{"field":"balance","op":"gt","value":10}]}})

