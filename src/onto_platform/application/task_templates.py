"""Ten standard task templates, versioned plans and replay helpers (M03.4)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any

from ..errors import AccessDeniedError, NotFoundError, ValidationError
from .common import ApplicationContext

TEMPLATE_SCHEMA = "onto.task-template/1"
TASK_PLAN_KIND = "task_plan"
SCENARIOS = ("normal", "missing", "ambiguous", "offline", "wrong_tool")


def _st(sid: str, title: str, deps: list[str], route: str, label: str,
        keys: tuple[str, ...] = (), model: bool = False,
        approval: bool = False) -> dict:
    return {
        "id": sid, "title": title, "depends_on": deps, "manual_entry": {
            "label": label, "route": route}, "input_keys": list(keys),
        "requires_model": model, "requires_approval": approval,
        "kind": "business",
        "checkpoint": f"after:{sid}",
    }


TEMPLATES: list[dict] = [
    {
        "id": "connect_data", "title": "接入数据", "category": "data",
        "description": "从数据源接入数据集，先探查结构与样例再确认写入。",
        "required": {"source": "已配置的数据源 ID",
                     "dataset": "要接入的数据集或表名"},
        "optional": {"connection": "现有连接引用", "mode": "同步方式"},
        "example": {"source": "mysql", "dataset": "toll_records"},
        "steps": [
            _st("inspect_source", "检查数据源与连接", [], "data", "查看数据源", ("source",)),
            _st("probe_schema", "探查字段结构", ["inspect_source"], "data", "查看字段", ("dataset",)),
            _st("suggest_mapping", "生成接入建议", ["probe_schema"], "data", "确认映射", ("dataset",), True),
            _st("preview_sample", "预览数据样例", ["suggest_mapping"], "data", "查看样例"),
            _st("confirm_ingest", "确认接入元数据", ["preview_sample"], "data", "确认写入", approval=True),
        ],
    },
    {
        "id": "create_ontology", "title": "创建本体", "category": "ontology",
        "description": "创建对象类型、关系和术语，先形成可校验的本体草稿。",
        "required": {"name": "本体名称"},
        "optional": {"description": "业务说明", "objects": "对象定义列表", "relations": "关系列表"},
        "example": {"name": "高速运营", "description": "高速收费站与车辆"},
        "steps": [
            _st("define_objects", "定义对象类型", [], "ontology", "编辑对象", ("name",)),
            _st("define_relations", "定义关系", ["define_objects"], "ontology", "编辑关系"),
            _st("suggest_model", "补全模型建议", ["define_relations"], "ontology", "确认建议", ("name",), True),
            _st("validate_model", "校验本体模型", ["suggest_model"], "ontology", "运行校验"),
            _st("save_draft", "保存本体草稿", ["validate_model"], "ontology", "保存草稿"),
        ],
    },
    {
        "id": "configure_mapping", "title": "配置映射", "category": "data",
        "description": "将数据源字段映射到对象类型属性，并验证映射结果。",
        "required": {"source": "数据源标识", "object_type": "目标对象类型",
                     "mappings": "源字段到目标属性的映射"},
        "optional": {"asset": "资产名称", "draft_ref": "目标草稿", "key_fields": "主键属性列表"},
        "example": {"source": "mysql", "object_type": "Vehicle", "mappings": {"plate": "plate"}},
        "steps": [
            _st("choose_source", "选择数据源", [], "data", "查看数据源", ("source",)),
            _st("suggest_mapping", "生成字段映射", ["choose_source"], "data", "确认映射", ("object_type", "mappings"), True),
            _st("review_mapping", "预览映射", ["suggest_mapping"], "data", "查看预览"),
            _st("save_mapping", "保存映射", ["review_mapping"], "data", "保存配置"),
        ],
    },
    {
        "id": "publish_ontology", "title": "发布本体", "category": "ontology",
        "description": "校验本体版本、审阅变化并发布，发布前需要明确批准。",
        "required": {"version": "待部署的不可变发布 ID（rel_…）"},
        "optional": {"notes": "发布说明"},
        "example": {"version": "v1.0", "notes": "增加收费站对象"},
        "steps": [
            _st("validate_ontology", "校验本体", [], "ontology", "查看校验", ("version",)),
            _st("review_diff", "审阅版本差异", ["validate_ontology"], "ontology", "查看差异"),
            _st("explain_diff", "解释差异影响", ["review_diff"], "ontology", "查看解释", model=True),
            _st("approve_publish", "批准发布", ["explain_diff"], "ontology", "确认发布", approval=True),
            _st("publish_release", "发布版本", ["approve_publish"], "ontology", "发布"),
            _st("verify_health", "验证发布健康", ["publish_release"], "operations", "查看运行"),
        ],
    },
    {
        "id": "query_objects", "title": "查询对象", "category": "explore",
        "description": "解析问题、构造过滤条件并查询对象，返回可验证结果。",
        "required": {"object_type": "查询对象类型"},
        "optional": {"paths": "运行时或已授权的虚拟查询，按路径先后决定冲突时的取值", "filters": "过滤条件", "limit": "返回数量"},
        "example": {"object_type": "Vehicle", "filters": {"status": "active"}},
        "steps": [
            _st("resolve_scope", "明确查询范围", [], "explore", "查看对象", ("object_type",)),
            _st("interpret_intent", "理解查询意图", ["resolve_scope"], "explore", "补充条件", ("object_type",), True),
            _st("build_query", "构造查询", ["interpret_intent"], "explore", "查看查询"),
            _st("run_query", "执行查询", ["build_query"], "explore", "查看结果"),
            _st("verify_result", "核对结果", ["run_query"], "explore", "确认结果"),
        ],
    },
    {
        "id": "analyze_anomaly", "title": "分析异常", "category": "explore",
        "description": "建立基线、定位异常并给出可人工核查的解释。",
        "required": {"object_type": "需要分析的对象类型"},
        "optional": {"rule_version": "规则版本", "object_refs": "样本对象列表", "time_range": "时间范围"},
        "example": {"object_type": "TollStation", "metric": "traffic"},
        "steps": [
            _st("define_baseline", "定义基线与窗口", [], "explore", "查看基线", ("object_type", "time_range")),
            _st("calculate_anomaly", "计算异常", ["define_baseline"], "explore", "查看异常", ("metric",), True),
            _st("inspect_drivers", "检查异常驱动因素", ["calculate_anomaly"], "explore", "查看驱动"),
            _st("propose_actions", "提出处置建议", ["inspect_drivers"], "explore", "确认建议"),
        ],
    },
    {
        "id": "build_dashboard", "title": "生成驾驶舱", "category": "application",
        "description": "从分析目标生成驾驶舱页面，先预览再保存。",
        "required": {"title": "驾驶舱标题"},
        "optional": {"query_refs": "已保存的查询列表", "audience": "目标角色"},
        "example": {"title": "高速运营驾驶舱", "dataset": "toll_records"},
        "steps": [
            _st("choose_data", "选择数据", [], "application", "查看数据", ("title", "dataset")),
            _st("compose_layout", "生成布局", ["choose_data"], "application", "调整布局", model=True),
            _st("preview_dashboard", "预览驾驶舱", ["compose_layout"], "application", "查看预览"),
            _st("save_dashboard", "保存驾驶舱草稿", ["preview_dashboard"], "application", "保存应用"),
        ],
    },
    {
        "id": "create_rule", "title": "创建规则", "category": "governance",
        "description": "定义规则作用域、条件与严重级别，测试后审批启用。",
        "required": {"name": "规则名称", "condition": "触发条件"},
        "optional": {"object_type": "目标类型", "object_refs": "试运行对象列表", "severity": "严重级别"},
        "example": {"name": "收费站拥堵", "condition": "status == 'congested'", "severity": "high"},
        "steps": [
            _st("define_scope", "定义规则作用域", [], "governance", "查看规则", ("name",)),
            _st("draft_condition", "起草规则条件", ["define_scope"], "governance", "编辑条件", ("condition",), True),
            _st("test_rule", "测试规则", ["draft_condition"], "governance", "查看测试"),
            _st("review_rule", "审阅规则", ["test_rule"], "governance", "确认审阅", approval=True),
            _st("activate_rule", "启用规则", ["review_rule"], "governance", "启用规则"),
        ],
    },
    {
        "id": "execute_action", "title": "执行业务动作", "category": "governance",
        "description": "校验能力输入、预览影响、批准后通过统一执行账本调用。",
        "required": {"capability_id": "已注册业务动作 action_ref", "target": "目标对象引用"},
        "optional": {"args": "能力参数"},
        "example": {"capability_id": "Vehicle.recharge", "target": "Vehicle/V001", "args": {"amount": 10}},
        "steps": [
            _st("validate_input", "校验动作输入", [], "application", "查看能力", ("capability_id", "target")),
            _st("preview_impact", "预览影响范围", ["validate_input"], "application", "查看预览"),
            _st("explain_impact", "解释影响", ["preview_impact"], "application", "查看解释", model=True),
            _st("approve_action", "批准动作", ["explain_impact"], "application", "确认执行", approval=True),
            _st("invoke_action", "执行业务动作", ["approve_action"], "application", "执行"),
            _st("verify_outcome", "验证执行结果", ["invoke_action"], "operations", "查看收据"),
        ],
    },
    {
        "id": "diagnose_repair", "title": "诊断修复", "category": "governance",
        "description": "收集故障证据、定位原因、审批修复并验证恢复。",
        "required": {"symptom": "故障症状描述"},
        "optional": {"object_ref": "故障对象引用", "component": "组件",
                     "rule_version": "待消除的异常规则版本", "action_ref": "已注册修复动作",
                     "args": "动作参数"},
        "example": {"symptom": "投影持续漂移", "component": "projection"},
        "steps": [
            _st("collect_evidence", "收集故障证据", [], "governance", "查看证据", ("symptom",)),
            _st("identify_cause", "定位根因", ["collect_evidence"], "governance", "查看原因", ("component",), True),
            _st("propose_fix", "提出修复方案", ["identify_cause"], "governance", "确认方案"),
            _st("approve_fix", "批准修复", ["propose_fix"], "governance", "确认修复", approval=True),
            _st("apply_fix", "执行修复", ["approve_fix"], "governance", "执行修复"),
            _st("verify_fix", "验证修复", ["apply_fix"], "operations", "查看验证"),
        ],
    },
]
# Missing structured definitions are manual checkpoints, never inferred writes.
AUTOMATION_INPUTS = {
    "create_ontology": ("objects",),
    "configure_mapping": ("draft_ref", "asset", "key_fields"),
    "analyze_anomaly": ("object_refs", "rule_version"),
    "build_dashboard": ("query_refs",),
    "create_rule": ("object_type", "object_refs"),
}

TEMPLATE_BY_ID = {row["id"]: row for row in TEMPLATES}


def _digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def templates_contract() -> dict:
    return {
        "schema": TEMPLATE_SCHEMA,
        "plan": "task.plan(template_id, inputs, context_ref) -> plan_version, steps[], missing[]",
        "templates": [{"id": t["id"], "title": t["title"], "category": t["category"],
                       "required": sorted(t["required"]), "steps": len(t["steps"])}
                      for t in TEMPLATES],
        "permission": "editor builds/persists a plan and instantiates; viewer reads templates",
        "plan_fields": {
            "plan_version": "sha256 of template/version/inputs/context snapshot",
            "steps": "DAG steps with manual_entry, checkpoint, input_keys, optional approval/model flag",
            "missing": "sorted missing required fields", "ambiguous": "sorted ambiguous fields",
            "status": "ready|needs_input|needs_disambiguation|superseded",
        },
        "invalidation": "a changed input supersedes older plans for the same template/context; "
                        "tasks from old plans become plan_stale and approvals_valid=false",
        "scenarios": list(SCENARIOS),
        "replay": "replay(workspace, actor, template_id, inputs, scenario) records first_failure_step and manual_intervention",
        "errors": ["validation", "not_found", "access_denied", "conflict"],
    }


class TaskTemplateLibrary:
    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return templates_contract()

    def list_templates(self, workspace_id: str, actor: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        return [deepcopy({key: row.get(key) for key in (
            "id", "title", "category", "description", "required", "optional",
            "example", "steps")}) for row in TEMPLATES]

    def get_template(self, workspace_id: str, actor: str, template_id: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = TEMPLATE_BY_ID.get(template_id)
        if row is None:
            raise NotFoundError(f"unknown task template: {template_id!r}")
        return deepcopy(row)

    def _validate_inputs(self, template: dict, inputs: dict) -> tuple[list[str], list[str]]:
        missing: list[str] = []
        ambiguous: list[str] = []
        for name in template["required"]:
            value = inputs.get(name)
            if value is None or value == "" or value == [] or value == {}:
                missing.append(name)
            elif name != "mappings" and isinstance(value, list) and len(value) > 1:
                ambiguous.append(name)
            elif (isinstance(value, dict) and isinstance(value.get("candidates"), list)
                  and len(value["candidates"]) > 1):
                ambiguous.append(name)
        return sorted(missing), sorted(ambiguous)

    def _build_steps(self, workspace_id: str, template: dict, inputs: dict,
                     missing: list[str], ambiguous: list[str]) -> list[dict]:
        steps = []
        for raw in template["steps"]:
            step = deepcopy(raw)
            missing_execution = [k for k in AUTOMATION_INPUTS.get(template["id"], ()) if not inputs.get(k)]
            if template["id"] == "create_rule" and not isinstance(inputs.get("condition"), dict):
                missing_execution.append("condition")
            if template["id"] == "diagnose_repair" and step["id"] != "collect_evidence":
                missing_execution.extend(k for k in ("object_ref", "rule_version", "action_ref")
                                         if not inputs.get(k))
            if missing_execution:
                step["requires_approval"] = False
                step["kind"] = "manual"
                step["manual_entry"]["required_inputs"] = missing_execution
            else:
                step.update(kind="business", max_attempts=1)
            if not missing_execution and step["id"] == "save_mapping":
                step["requires_approval"] = True
            entry = step.get("manual_entry") or {}
            if entry.get("route"):
                entry = dict(entry)
                entry["deep_link"] = f"#/w/{workspace_id}/{entry['route']}"
                step["manual_entry"] = entry
            step["needs_inputs"] = sorted(
                key for key in step.get("input_keys") or []
                if key in missing or key in ambiguous)
            step["status"] = "planned"
            steps.append(step)
        return steps

    def _find_plan(self, workspace_id: str, plan_ref: str) -> dict | None:
        return self._ctx.repo.get(TASK_PLAN_KIND, workspace_id, plan_ref)

    def get_plan(self, workspace_id: str, actor: str, plan_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        plan = self._find_plan(workspace_id, plan_ref)
        if plan is None:
            raise NotFoundError(f"task plan not found: {plan_ref!r}")
        if plan.get("actor") != actor:
            raise AccessDeniedError("plan belongs to another user")
        return deepcopy(plan)

    def plan(self, workspace_id: str, actor: str, template_id: str,
             inputs: dict | None = None, context_ref: str | None = None,
             *, persist: bool = True, invalidate: bool = True) -> dict:
        if type(persist) is not bool or type(invalidate) is not bool or (persist and not invalidate):
            raise ValidationError("persisted plans must invalidate obsolete plans")
        self._ctx.require(actor, workspace_id, "editor" if persist else "viewer")
        template = TEMPLATE_BY_ID.get(template_id)
        if template is None:
            raise NotFoundError(f"unknown task template: {template_id!r}")
        inputs = deepcopy(inputs or {})
        if not isinstance(inputs, dict):
            raise ValidationError("inputs must be an object")
        context = None
        if context_ref:
            context = self._platform.context.get(workspace_id, actor, context_ref)
        missing, ambiguous = self._validate_inputs(template, inputs)
        context_version = context.get("version") if context else None
        digest = _digest({"actor": actor, "template_id": template_id, "template_version": 2,
                          "inputs": inputs, "context_ref": context_ref,
                          "context_version": context_version})
        plan_version = digest[:24]
        plan_ref = "plan_" + digest[:16]
        steps = self._build_steps(workspace_id, template, inputs, missing, ambiguous)
        status = ("needs_input" if missing else
                  "needs_disambiguation" if ambiguous else "ready")
        now = self._ctx.clock()
        record = {
            "id": plan_ref, "schema": TEMPLATE_SCHEMA, "plan_ref": plan_ref,
            "workspace_id": workspace_id, "template_id": template_id,
            "template_version": 2, "template_title": template["title"],
            "plan_version": plan_version, "input_digest": digest,
            "inputs": inputs, "inputs_digest": digest, "context_ref": context_ref,
            "context_version": context_version, "steps": steps,
            "manual_steps": [step["id"] for step in steps if step["kind"] == "manual"],
            "execution_inputs": sorted({key for step in steps
                                        for key in step["manual_entry"].get("required_inputs", [])}),
            "missing": missing, "ambiguous": ambiguous, "status": status,
            "ready": status == "ready",
            "execution_ready": status == "ready" and all(s["kind"] == "business" for s in steps),
            "created_at": now, "updated_at": now,
            "actor": actor, "approvals_valid": True, "supersedes": [],
        }
        if not persist:
            return record
        with self._ctx.transaction():
            previous = self._ctx.repo.get(TASK_PLAN_KIND, workspace_id, plan_ref)
            if previous and previous.get("superseded_by"):
                raise ValidationError("plan already superseded; use a new task context")
            if previous:
                return deepcopy(previous)
            for old in list(self._ctx.repo.list(TASK_PLAN_KIND, workspace_id)):
                if old.get("id") == plan_ref:
                    continue
                if (not context_ref or old.get("actor") != actor or old.get("template_id") != template_id
                        or old.get("context_ref") != context_ref
                        or old.get("status") == "superseded"):
                    continue
                if old.get("input_digest") == digest:
                    continue
                old["status"] = "superseded"
                old["approvals_valid"] = False
                old["superseded_by"] = plan_ref
                old["superseded_at"] = now
                old["updated_at"] = now
                self._ctx.repo.put(TASK_PLAN_KIND, workspace_id, old["id"], old)
                record["supersedes"].append(old["id"])
                if hasattr(self._platform, "task_workflow"):
                    self._platform.task_workflow.invalidate_plan(
                        workspace_id, actor, old["id"],
                        "upstream inputs changed; replan required", plan_ref)
            self._ctx.repo.put(TASK_PLAN_KIND, workspace_id, plan_ref, record)
            self._ctx.audit_event(actor, workspace_id, "task.plan", plan_ref,
                                      {"template_id": template_id, "status": status,
                                       "missing": missing, "ambiguous": ambiguous})
        return deepcopy(record)

    def instantiate(self, workspace_id: str, actor: str, plan_ref: str,
                    task_id: str | None = None) -> dict:
        with self._ctx.transaction():
            return self._instantiate(workspace_id, actor, plan_ref, task_id)

    def _instantiate(self, workspace_id: str, actor: str, plan_ref: str,
                     task_id: str | None, preview_digest: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        plan = self._find_plan(workspace_id, plan_ref)
        if plan is None:
            raise NotFoundError(f"task plan not found: {plan_ref!r}")
        if plan["actor"] != actor:
            raise AccessDeniedError("plan belongs to another user")
        if plan.get("template_version") != 2:
            raise ValidationError("legacy template plan; replan before instantiating")
        if plan.get("status") != "ready":
            raise ValidationError(
                f"task plan is not ready ({plan.get('status')}): "
                f"missing={plan.get('missing')} ambiguous={plan.get('ambiguous')}")
        if plan.get("superseded_by"):
            raise ValidationError("task plan was superseded; replan first")
        context_task = None
        if plan.get("context_ref"):
            context_task = self._platform.context.get(workspace_id, actor, plan["context_ref"])["task_id"]
            if task_id and task_id != context_task:
                raise ValidationError("workflow task_id differs from bound context")
        task = self._platform.task_workflow._start(
            workspace_id, actor, task_id or context_task or plan_ref,
            deepcopy(plan["steps"]), inputs=deepcopy(plan["inputs"]),
            metadata={"plan_ref": plan["plan_ref"], "template_id": plan["template_id"],
                      "preview_digest": preview_digest,
                      "template_version": plan.get("template_version"),
                      "input_digest": plan.get("input_digest"),
                      "context_ref": plan.get("context_ref")})
        task["plan_ref"] = plan["plan_ref"]
        return task

    def replay(self, workspace_id: str, actor: str, template_id: str,
               inputs: dict | None = None, scenario: str = "normal") -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if scenario not in SCENARIOS:
            raise ValidationError(f"unknown replay scenario {scenario!r}")
        template = TEMPLATE_BY_ID.get(template_id)
        if template is None:
            raise NotFoundError(f"unknown task template: {template_id!r}")
        replay_inputs = deepcopy(inputs or template.get("example") or {})
        fields = list(template["required"])
        if scenario == "missing" and fields:
            replay_inputs.pop(fields[0], None)
        elif scenario == "ambiguous" and fields:
            replay_inputs[fields[0]] = ["candidate-a", "candidate-b"]
        plan = self.plan(workspace_id, actor, template_id, replay_inputs,
                         persist=False, invalidate=False)
        first_failure = None
        intervention = {"needed": False, "reason": None}
        ok = plan["status"] == "ready"
        if scenario == "normal":
            if not ok:
                first_failure = self._first_input_step(plan)
                intervention = {"needed": True, "reason": plan["status"],
                                "missing": plan["missing"], "ambiguous": plan["ambiguous"],
                                "manual_entry": first_failure.get("manual_entry") if first_failure else None}
        elif scenario in ("missing", "ambiguous"):
            ok = False
            first_failure = self._first_input_step(plan)
            intervention = {"needed": True, "reason": plan["status"],
                            "fields": plan["missing"] if scenario == "missing" else plan["ambiguous"],
                            "manual_entry": first_failure.get("manual_entry") if first_failure else None}
            if first_failure:
                intervention["step_id"] = first_failure["id"]
        elif scenario == "offline":
            ok = False
            first_failure = next((s for s in plan["steps"] if s.get("requires_model")), None)
            if first_failure is None:
                first_failure = plan["steps"][0]
            intervention = {"needed": True, "reason": "model_offline",
                            "step_id": first_failure["id"],
                            "fallback": "manual_entry",
                            "manual_entry": first_failure.get("manual_entry")}
        elif scenario == "wrong_tool":
            ok = False
            first_failure = plan["steps"][0]
            intervention = {"needed": True, "reason": "wrong_tool_selected",
                            "step_id": first_failure["id"],
                            "fallback": "confirm_tool_and_manual_entry",
                            "manual_entry": first_failure.get("manual_entry")}
        return {
            "template_id": template_id, "scenario": scenario, "ok": ok,
            "source": "planning_simulation", "executed": False, "release_eligible": False,
            "plan_version": plan["plan_version"], "status": plan["status"],
            "missing": plan["missing"], "ambiguous": plan["ambiguous"],
            "steps": [{"id": s["id"], "status": s["status"],
                       "manual_entry": s.get("manual_entry")} for s in plan["steps"]],
            "first_failure_step": first_failure["id"] if first_failure else None,
            "manual_intervention": intervention,
        }

    @staticmethod
    def _first_input_step(plan: dict) -> dict | None:
        targeted = sorted(k for k in plan["missing"] + plan["ambiguous"])
        for step in plan["steps"]:
            if set(step.get("input_keys") or []) & set(targeted):
                return step
        return plan["steps"][0] if plan["steps"] else None


__all__ = ["TaskTemplateLibrary", "TEMPLATES", "TEMPLATE_BY_ID", "templates_contract",
           "TASK_PLAN_KIND", "TEMPLATE_SCHEMA", "SCENARIOS"]
