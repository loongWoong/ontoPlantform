"""Select views from the current ontology and a versioned rule pack."""
from types import SimpleNamespace

from onto_platform.application.smartui.catalog import (
    GOALS, MAX_VIEWS, PERSPECTIVES, SCHEMA_VERSION)
from .models import Intent, derive_capabilities
from .rules import RulePack, items, matches

PERSPECTIVE_VIEW = dict(zip(PERSPECTIVES, (
    "object_card", "relation_graph", "timeline", "map", "chart", "state_panel",
    "analysis_panel", "action_panel")))
GOAL_LABELS = dict(zip(GOALS, ("概览", "画像", "异常分析", "追溯", "对比", "趋势", "处置")))
KEYWORDS = {
    "anomaly_analysis": ["异常", "为什么", "原因", "告警", "根因"],
    "trace": ["追溯", "轨迹", "位置", "地图"],
    "trend": ["趋势", "走势"],
    "operation": ["处置", "执行"],
    "comparison": ["比较", "对比"],
    "profile": ["画像", "详情"],
}
GOAL_VIEWS = {
    "trace": ["identity", "relationship", "timeline", "location"],
    "trend": ["identity", "timeline", "statistics", "state"],
    "comparison": ["identity", "statistics", "relationship"],
    "operation": ["identity", "state", "rule", "action"],
    "profile": ["identity", "relationship", "state"],
}
DEFAULT_RULE_PACK = RulePack.from_dict({
    "id": "onto.rules.default", "name": "默认规则包", "version": "1.0.0",
    "budget": {"maxViews": MAX_VIEWS},
    "rules": [{"id": "intent." + goal, "priority": 100 - i,
               "when": {"question.containsAny": words}, "then": {"setGoal": goal}}
              for i, (goal, words) in enumerate(KEYWORDS.items())] +
             [{"id": "views." + goal, "when": {"goal.in": [goal]},
               "then": {"goalViews": views}} for goal, views in GOAL_VIEWS.items()] +
             [{"id": "views.default", "when": {"goal.notIn": list(GOAL_VIEWS)},
               "then": {"goalViews": list(PERSPECTIVES)}}],
})


def plan_application(ontology, question, roles, *, focus_object, focus_key, focus_value,
                     rule_pack=None):
    pack = RulePack.from_dict(rule_pack) if rule_pack else DEFAULT_RULE_PACK
    obj = ontology.object(focus_object)
    capabilities = derive_capabilities(ontology, focus_object)
    available = {cap.perspective: cap for cap in capabilities}
    goal = None
    candidates = {}
    removed = set()
    matched = []
    skipped = []
    clarify = []
    for rule in sorted(pack.rules, key=lambda r: -r.priority):
        if not rule.enabled or not matches(rule.when, question, goal or "overview", obj,
                                           set(available), roles):
            skipped.append(dict(ruleId=rule.id, priority=rule.priority, effects=[],
                                reason="条件未满足" if rule.enabled else "规则已停用"))
            continue
        matched.append(dict(ruleId=rule.id, priority=rule.priority,
                            effects=list(rule.then), reason=rule.then.get("reason", "")))
        effect = rule.then
        goal = goal or effect.get("setGoal")
        removed.update(items(effect.get("removeView", [])))
        clarify.extend(items(effect.get("clarify", [])))
        for op in ("goalViews", "addView", "boostView", "setViewOptions", "setTitle"):
            for item in items(effect.get(op, [])):
                spec = {"perspective": item} if isinstance(item, str) else item
                p = spec["perspective"]
                entry = candidates.setdefault(p, {"perspective": p, "weight": 0})
                entry["weight"] += float(spec.get("weight", 0))
                for key in ("title", "options"):
                    if key in spec:
                        entry.setdefault(key, spec[key])
    goal = goal or "overview"
    budget = min(MAX_VIEWS, max(1, int(pack.data.get("budget", {}).get("maxViews", MAX_VIEWS))))
    requested = sorted(candidates, key=lambda p: -candidates[p]["weight"])
    final = [p for p in requested if p in available and p not in removed][:budget]
    views = [{k: v for k, v in candidates[p].items() if k != "weight"} for p in final]
    intent = Intent(goal, focus_object, focus_key, focus_value, question, 1.0)
    meta = {"id": pack.data.get("id"), "version": pack.data.get("version"), "hash": pack.hash}
    blueprint = {
        "name": focus_object + "View", "displayName": obj.display_name + GOAL_LABELS[goal],
        "schemaVersion": SCHEMA_VERSION, "ontologyVersion": ontology.ontology_version,
        "context": {"object": focus_object, "goal": goal, "focus": intent.to_dict()["focus"]},
        "views": views, "layout": "auto",
        "actions": [a.action_id for a in ontology.actions if "action" in final and
                    a.enabled and set(roles).intersection(a.roles)],
        "meta": {"sourceQuestion": question, "generatedBy": "rule", "confidence": 1.0},
    }
    pruned = [dict(kind="view", key=p, reason="本体不支持" if p not in available else
                   "规则排除" if p in removed else "超过视角预算") for p in requested if p not in final]
    trace = dict(pack=meta, goal=goal, matched=matched, skipped=skipped, pruned=pruned,
                 candidates=list(candidates.values()), final=final)
    return SimpleNamespace(blueprint=blueprint, intent=intent, capabilities=capabilities,
                           requested=requested, final=final, pruned=[p for p in requested if p not in final],
                           permissions=None, diagnostics=(), rule_pack=meta, rule_trace=trace,
                           clarify=clarify)
