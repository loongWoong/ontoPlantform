"""Evaluate published constraints on the exact authorized record being rendered."""

import json

from ...domain.rule.engine import _field_value, evaluate_rule
from ...domain.rule.model import MISSING, RuleSpec
from ...domain.security.model import Resource
from ..rule_usecases import RuleUseCases


def fields(node):
    if not isinstance(node, dict):
        return
    if "field" in node:
        yield node["field"]
    for key in ("all", "any"):
        for child in node.get(key, []):
            yield from fields(child)
    if "not" in node:
        yield from fields(node["not"])


def constraint_evidence(platform, wid, actor, record):
    object_type = record["type"]
    rules = [RuleSpec.from_dict(row) for row in RuleUseCases(platform.ctx).list(
        wid, actor, lifecycle="published")
        if row["object_type"] == object_type and row["enabled"]]
    if not rules:
        return []
    security = platform.ctx.security
    masked = set()
    if security:
        tenant = security.tenant_context(wid)
        decision = security.decision_for(
            security.principal(actor, wid), tenant, "object.read",
            Resource(type=object_type, id="", tenant_id=tenant.tenant_id, workspace_id=wid),
            check_scope=False)
        if not decision.allow:
            return []
        masked = {spec["field"] for obligation in decision.obligations
                  if obligation.kind == "field_mask"
                  for spec in obligation.value.get("fields", [])}
    now = platform.ctx.clock()
    evidence = []
    for rule in rules:
        names = sorted(set(fields(rule.condition)) | set(fields(rule.when)))
        inputs = {key: _field_value(record, key) for key in names
                  if key.split(".")[0] not in masked}
        if rule.kind == "aggregate":
            status = "需完整关联集，未评估"
        elif len(inputs) != len(names) or any(v is MISSING for v in inputs.values()):
            status = "输入缺失或受限，未评估"
        else:
            evaluation = evaluate_rule(rule, record)
            status = "前置条件不满足" if evaluation.skipped else (
                "命中" if evaluation.violations else "未命中")
        inputs = {key: value for key, value in inputs.items() if value is not MISSING}
        evidence.append(dict(
            ruleId=rule.id, name=rule.name, version=rule.version, priority=rule.priority,
            objectRef=f"{object_type}/{record['id']}", severity=rule.severity,
            evaluatedAt=now, predicate=rule.condition, when=rule.when, inputs=inputs,
            status=status, hit=status == "命中", kind=rule.kind,
            dependsOn=list(rule.depends_on),
            conflictsWith=list(rule.conflicts_with),
            condition=f"{rule.name} · v{rule.version}",
            value=status + " " + json.dumps(inputs, ensure_ascii=False),
        ))
    return evidence
