"""Shared input and effect descriptions for standard tasks.

The catalog is static. Resource choices and permissions must be resolved for the
current actor on each request. No template examples are executable defaults.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from ..domain.ontology.model import TYPE_KINDS, CARDINALITIES
from ..domain.rule.model import SEVERITIES
from .ontology_mapping import TRANSFORMS, NULL_POLICIES
from .task_templates import TEMPLATES, AUTOMATION_INPUTS

TASK_GUIDE_SCHEMA = "onto.task-guide/1"


@dataclass(frozen=True)
class TaskKind:
    risk: str
    fields: tuple[str, ...]
    impact: str
    examples: tuple[str, ...]
    route: str
    # Delegation is step-specific and bounded by the underlying permission.
    review_steps: tuple[str, ...] = ()


KINDS = {
    "connect_data": TaskKind(
        "R2", ("source", "dataset"), "读取已配置的数据源。确认后保存表结构和脱敏样本，不创建业务对象。",
        ("接入数据", "连接数据库", "接入收费库", "发现资产", "检查连接", "查看表结构"), "data",
        ("inspect_source", "probe_schema", "suggest_mapping", "preview_sample")),
    "create_ontology": TaskKind(
        "R2", ("name", "description", "objects", "relations"),
        "在空工作空间创建对象、属性和关系，校验后保留草稿。",
        ("创建本体", "建本体", "建立本体", "本体建模", "设计对象", "定义对象"), "ontology",
        ("define_relations", "suggest_model")),
    "configure_mapping": TaskKind(
        "R2", ("source", "asset", "draft_ref", "object_type", "mappings", "key_fields"),
        "保存映射草稿，检查字段与主键。确认后复验唯一性，线上定义保持不变。",
        ("配置映射", "字段映射", "主键校验", "绑定字段", "校验映射", "映射字段"), "data",
        ("choose_source", "review_mapping")),
    "publish_ontology": TaskKind(
        "R3", ("version", "notes"), "确认后将选定的发布快照部署到当前环境，并复查生效版本。",
        ("发布本体", "部署版本", "上线本体", "部署本体", "切换版本"), "operations",
        ("validate_ontology", "review_diff", "explain_diff", "verify_health")),
    "query_objects": TaskKind(
        "R1", ("object_type", "paths", "filters", "limit"), "按当前权限查询一页对象，并再次读取以核对结果。",
        ("查询对象", "统计数量", "看看", "查找", "查询", "列出", "查看", "有多少", "有哪些", "查一下"), "state",
        ("resolve_scope", "interpret_intent", "build_query", "run_query", "verify_result")),
    "analyze_anomaly": TaskKind(
        "R1", ("object_type", "rule_version", "object_refs", "time_range"),
        "按选定规则检查对象，记录命中与缺失证据，不触发处置。",
        ("分析异常", "异常分析", "排查异常", "有什么异常", "规则命中", "检测异常", "查异常"), "operations",
        ("define_baseline", "calculate_anomaly", "inspect_drivers", "propose_actions")),
    "build_dashboard": TaskKind(
        "R2", ("title", "query_refs", "audience"), "用已保存的查询生成可预览的驾驶舱草稿，发布需另行确认。",
        ("生成驾驶舱", "生成看板", "做个看板", "生成图表", "驾驶舱", "仪表盘", "可视化", "智能视图"), "smartui",
        ("choose_data", "save_dashboard")),
    "create_rule": TaskKind(
        "R3", ("name", "object_type", "condition", "severity", "object_refs"),
        "新建规则草稿，在样本上试运行。只有确认后才启用规则。",
        ("创建规则", "新建规则", "配置规则", "设置阈值", "预警规则", "制定规则"), "operations",
        ("define_scope", "test_rule")),
    "execute_action": TaskKind(
        "R4", ("capability_id", "target", "args"),
        "预览影响并提交独立审批。批准后由发起人执行业务变更，平台读取回执并复验。",
        ("执行业务动作", "执行动作", "业务处置", "发起处置", "调用动作"), "capability",
        ("validate_input",)),
    "diagnose_repair": TaskKind(
        "R4", ("symptom", "object_ref", "rule_version", "action_ref", "args"),
        "先复现规则命中。修复需另一位编辑者审批，执行后重跑同一规则。",
        ("诊断修复", "排查故障", "诊断故障", "自动修复", "修复异常", "故障修复"), "operations",
        ("collect_evidence", "identify_cause")),
}

FIELD_NAMES = {
    "source": "数据源", "dataset": "数据表", "asset": "数据表", "name": "名称",
    "description": "业务说明", "objects": "对象与属性", "relations": "对象关系",
    "object_type": "对象类型", "draft_ref": "建模草稿", "mappings": "字段对应关系",
    "key_fields": "主键属性", "version": "发布快照", "notes": "发布说明",
    "paths": "读取路径", "filters": "筛选条件", "limit": "最多返回条数", "rule_version": "规则版本",
    "object_refs": "检查对象", "time_range": "历史对比时点", "title": "驾驶舱标题",
    "query_refs": "已保存的查询", "audience": "使用人群", "condition": "违规条件",
    "severity": "严重程度", "capability_id": "业务动作", "target": "目标对象",
    "args": "动作参数", "symptom": "故障现象", "object_ref": "故障对象", "action_ref": "修复动作",
}

FIELD_TYPES = {
    "source": "choice", "dataset": "choice", "asset": "choice", "objects": "objects",
    "relations": "relations", "object_type": "choice", "draft_ref": "choice",
    "mappings": "mapping", "key_fields": "multi", "version": "choice",
    "paths": "paths", "filters": "filters", "limit": "integer", "rule_version": "choice", "object_refs": "multi",
    "time_range": "window", "query_refs": "multi", "condition": "condition", "severity": "choice",
    "capability_id": "choice", "target": "choice", "args": "parameters", "object_ref": "choice",
    "action_ref": "choice",
}

EXTRA_REQUIRED = {**AUTOMATION_INPUTS, "diagnose_repair": ("object_ref", "rule_version", "action_ref")}
# Changes that must never run as a consequence of recommending a template.
WRITES = frozenset({
    "confirm_ingest", "define_objects", "validate_model", "save_mapping", "publish_release",
    "compose_layout", "preview_dashboard", "draft_condition", "activate_rule", "preview_impact",
    "explain_impact", "invoke_action", "propose_fix", "apply_fix",
})
APPROVAL_STEPS = {"execute_action": "explain_impact", "diagnose_repair": "propose_fix"}
ACTION_STEPS = {"execute_action": "invoke_action", "diagnose_repair": "apply_fix"}
CONFIRM_STEPS = {"confirm_ingest", "save_mapping", "approve_publish", "review_rule",
                 "approve_action", "approve_fix"}
DISPATCH_STEPS = {"publish_release", "activate_rule", *ACTION_STEPS.values()}


def step_effect(template_id: str, step_id: str) -> str:
    if step_id in DISPATCH_STEPS:
        return "execute"
    if step_id in CONFIRM_STEPS:
        return "confirm"
    if step_id in WRITES or (template_id == "configure_mapping" and step_id == "suggest_mapping"):
        return "draft"
    return "check"


def fields_for(template: dict) -> list[dict]:
    required = set(template["required"]) | set(EXTRA_REQUIRED.get(template["id"], ()))
    labels = {**template["optional"], **template["required"]}
    return [{"key": key, "label": FIELD_NAMES[key], "kind": FIELD_TYPES.get(key, "text"),
             "required": key in required, "description": labels.get(key, FIELD_NAMES[key])}
            for key in KINDS[template["id"]].fields]


def catalog() -> list[dict]:
    result = []
    for template in TEMPLATES:
        key = template["id"]
        spec = KINDS[key]
        result.append({
            "id": key, "title": template["title"], "category": template["category"],
            "risk": spec.risk, "impact": spec.impact, "route": spec.route,
            "fields": fields_for(template),
            "steps": [{"id": step["id"], "title": step["title"], "effect": step_effect(key, step["id"]),
                       "delegable": step["id"] in spec.review_steps} for step in template["steps"]],
        })
    return result


def contract() -> dict:
    return {"schema": TASK_GUIDE_SCHEMA, "templates": catalog(),
            "property_types": list(TYPE_KINDS), "cardinalities": list(CARDINALITIES),
            "severities": list(SEVERITIES), "transforms": sorted(TRANSFORMS - {""}),
            "null_policies": sorted(NULL_POLICIES),
            "instructions": ["先选择任务并读取候选资源。", "预检字段，遇到歧义只追问缺项。",
                             "确认后启动，每次按最新检查点继续一步。", "最终结果以业务复验为准。"]}


def _normalize(text: str) -> str:
    return re.sub(r"[\s，。、；,：！!？?]+", "", text.casefold())


# Verb / noun patterns cover paraphrases; a specific phrase owns its own span
# (e.g. 查看表结构 is data discovery, not also an object query).
_INTENTS = {
    "connect_data": r"(?:接入|接上|连接|连上|探查|读取|探测|导入).{0,8}(?:表|库|数据源|数据库|mysql|sqlite)|(?:表结构|数据源).{0,5}(?:预览|连接|探查)",
    "create_ontology": r"(?:设计|建|定义|创建|搭建|新增|梳理).{0,8}(?:本体|实体类型|对象类型|业务模型|对象关系|实体关系)",
    "configure_mapping": r"(?:字段|列名|数据列|主键).{0,9}(?:映射|对应|匹配|绑定|对齐|关联|唯一|重复)|(?:映射|对应).{0,5}(?:属性|字段)|校验主键",
    "publish_ontology": r"(?:部署|发布|上线|切换到|让).{0,6}(?:本体|快照|版本)(?:生效)?|(?:版本|快照|本体).{0,5}(?:部署|上线|生效|发布)",
    "query_objects": r"查查|找出|找一下|搜一下|筛选|筛出|哪几|多少(?:个|条|辆|座|台|家)|看一下|清单|明细|列一下",
    "analyze_anomaly": r"(?:找出|检查|看看|分析|排查|哪些|查看|定位|识别|筛出|查询).{0,8}(?:异常|违规|命中|预警|告警|不合规)|(?:异常|告警|违规).{0,6}(?:原因|分析|明细|清单|证据)",
    "build_dashboard": r"(?:清单|明细|结果).{0,3}(?:做成|制成|变成|画成|整理成|展示为).{0,6}(?:看板|大屏|报表|图表|仪表盘|驾驶舱)|(?:建|画|做|制作|搭|生成|设计|整理成).{0,9}(?:看板|大屏|报表|图表|仪表盘|驾驶舱)|(?:看板|大屏)草稿",
    "create_rule": r"(?:设置|配置|新增|制定|建立|加个|创建|设|建|写).{0,9}(?:规则|预警|报警|告警|阈值|提醒)|(?:低于|高于|超过|小于|大于|不足).{0,8}(?:预警|报警|通知|提醒|告警)",
    "execute_action": r"(?:执行|发起|提交|调用|触发|申请).{0,8}(?:动作|操作|能力|处置|充值|扣费|退款|调账)|(?:为|给|帮).{1,12}(?:充值|扣费|退款|调账)",
    "diagnose_repair": r"(?:排查|诊断|定位|分析)(?:并|后)?(?:修复|修好|修正).{0,10}(?:异常|故障|问题|错误)|(?:诊断|修复|修好|修正|处理|纠正).{0,9}(?:故障|修复|异常|问题|错误)|排查.{0,6}(?:故障|修复|问题|错误)|(?:故障|异常|错误).{0,8}(?:修复|修好|修正|排查|恢复|怎么办)",
}


def recommend(intent: str, ontology: dict | None) -> dict:
    """Read-only, non-generative routing. Multiple matches are never auto-run."""
    query = "\n".join(_normalize(part) for part in re.split(r"[，。,；;！!？?]|然后|或者|或是|并且|再帮", intent))
    spans = []
    for key, spec in KINDS.items():
        if key == query:
            spans = [(0, len(query), key)]
            break
        for pattern in (*spec.examples, _INTENTS[key]):
            spans.extend((*m.span(), key) for m in re.finditer(pattern, query))
    primary = [(a, b, k) for a, b, k in spans if not any(
        c <= a and b <= d and other != k and (
            k == "query_objects" and d - c > b - a
            or k == "analyze_anomaly" and other == "diagnose_repair"
        ) for c, d, other in spans)]
    candidates = list(dict.fromkeys(k for _, _, k in sorted(primary)))[:5]
    if not candidates and "异常" in query:
        candidates = ["analyze_anomaly"]
    matches = []
    for name, obj in (ontology or {}).get("objects", {}).items():
        terms = [name, obj.get("description", "")]
        for term in (ontology or {}).get("vocabulary", {}).values():
            if term.get("kind") == "object" and term.get("concept") == name:
                terms.extend([term.get("term"), *(term.get("aliases") or [])])
        if any(t and _normalize(str(t)) in query for t in terms):
            matches.append(name)
    prefill = (len(matches) == 1 and len(candidates) == 1 and "object_type" in KINDS[candidates[0]].fields)
    return {"candidates": candidates, "object_types": matches[:20],
            "suggested_inputs": {"object_type": matches[0]} if prefill else {},
            "needs_choice": len(candidates) != 1 or len(matches) > 1}

