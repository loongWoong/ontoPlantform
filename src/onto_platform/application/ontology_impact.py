"""F03: pre-publish ontology diff, impact and migration guidance.

Read-only.  Publishing itself stays guarded by the existing compatibility and
runtime-state gates; this view explains why those gates would block and what
work is needed before a narrower schema can ship.
"""

from __future__ import annotations

from ..domain.ontology.compat import check_compatible
from ..domain.ontology.validation import validate_ontology
from .common import ApplicationContext
from .ontology_usecases import (
    _last_published_ontology,
    _load_versioned_ontology,
    _state_violations,
)


def _fields_between(old: dict, new: dict) -> list[str]:
    keys = (set(old) | set(new)) - {"name"}
    return sorted(key for key in keys if old.get(key) != new.get(key))


def _structural_diff(old: dict | None, new: dict) -> dict:
    old = old or {}
    old_objects = old.get("objects") or {}
    new_objects = new.get("objects") or {}
    old_relations = old.get("relations") or {}
    new_relations = new.get("relations") or {}

    added = sorted(set(new_objects) - set(old_objects))
    removed = sorted(set(old_objects) - set(new_objects))
    obj_changes = []
    p_added: list[str] = []
    p_removed: list[str] = []
    p_changed: list[dict] = []
    for name in sorted(set(new_objects) & set(old_objects)):
        old_obj, new_obj = old_objects[name], new_objects[name]
        changed = [
            field for field in ("description", "identity", "category",
                                "state_machine")
            if old_obj.get(field) != new_obj.get(field)
        ]
        if changed:
            obj_changes.append({"object": name, "fields": changed})
        old_props = old_obj.get("properties") or {}
        new_props = new_obj.get("properties") or {}
        p_added.extend(f"{name}.{p}" for p in
                       sorted(set(new_props) - set(old_props)))
        p_removed.extend(f"{name}.{p}" for p in
                         sorted(set(old_props) - set(new_props)))
        for prop in sorted(set(new_props) & set(old_props)):
            fields = _fields_between(old_props[prop], new_props[prop])
            if fields:
                p_changed.append({
                    "path": f"{name}.{prop}", "fields": fields,
                    "before": {key: old_props[prop].get(key) for key in fields},
                    "after": {key: new_props[prop].get(key) for key in fields},
                })
    r_added = sorted(set(new_relations) - set(old_relations))
    r_removed = sorted(set(old_relations) - set(new_relations))
    r_changed = []
    for name in sorted(set(new_relations) & set(old_relations)):
        fields = _fields_between(old_relations[name], new_relations[name])
        if fields:
            r_changed.append({"relation": name, "fields": fields})
    top_fields = sorted(
        key for key in ("name", "description", "profile")
        if old.get(key) != new.get(key))
    return {
        "objects_added": added, "objects_removed": removed,
        "objects_changed": obj_changes,
        "properties_added": p_added, "properties_removed": p_removed,
        "properties_changed": p_changed,
        "relations_added": r_added, "relations_removed": r_removed,
        "relations_changed": r_changed,
        "ontology_fields_changed": top_fields,
        "counts": {
            "objects_added": len(added), "objects_removed": len(removed),
            "properties_added": len(p_added),
            "properties_removed": len(p_removed),
            "properties_changed": len(p_changed),
            "relations_added": len(r_added),
            "relations_removed": len(r_removed),
            "relations_changed": len(r_changed),
        },
    }


def _migration_step(problem: str) -> str:
    msg = problem.lower()
    if ("object type" in msg and "removed" in msg):
        return ("先导出/归档该类型的现有对象，建立到替代类型的映射并更新引用，"
                "确认运行时实例清零后再移除类型。")
    if "identity changed" in msg:
        return ("为现有对象回填新主键、校验唯一性，并更新外部引用与幂等键；"
                "先用迁移脚本做旧新身份对照表。")
    if "removed; migrate its data" in msg:
        return "先导出并转换该属性数据，给新属性回填值，确认映射/查询不再引用后再删除。"
    if "type changed" in msg:
        return "在 ETL/回填脚本中把现有值转换为新类型，记录无法转换的引用并重跑校验。"
    if "became required" in msg:
        return "先给缺少该属性的现有对象回填值（或保留可选/提供默认），再发布。"
    if "enum introduced" in msg or "enum narrowed" in msg:
        return "扫描现有值并维护旧值到新枚举的映射，批量修正不合规值或先放宽枚举。"
    if "minimum raised" in msg:
        return "查出低于新下限的对象，修正数据或调整下限后再发布。"
    if "maximum lowered" in msg:
        return "查出高于新上限的对象，修正数据或调整上限后再发布。"
    if "became unique" in msg:
        return "先按新唯一键查重，合并重复对象或补齐唯一值，验证无冲突后再加约束。"
    if "relation" in msg and "removed" in msg:
        return "先迁移或删除不再存在的关联链接，确认应用/查询不引用该关系后再移除。"
    if "cardinality narrowed" in msg:
        return "检查两边链接数量，拆分或删除超出新基数的链接，保留迁移前后核对记录。"
    if "endpoints changed" in msg:
        return "导出受影响链接，按新端点映射后再回填，验证引用双方存在后再发布。"
    return "按问题说明迁移现有对象/链接并复核；无法迁移时回退该草稿变更。"


class OntologyImpact:
    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def __call__(self, workspace_id: str, actor: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        ontology, version = _load_versioned_ontology(self._ctx, workspace_id)
        previous = _last_published_ontology(self._ctx, workspace_id, ontology.id)
        old_dict = previous.to_dict() if previous is not None else None
        new_dict = ontology.to_dict()
        problems = check_compatible(old_dict, new_dict) if old_dict else []
        validation_errors = validate_ontology(ontology)
        violations = _state_violations(self._ctx, workspace_id, ontology)
        return {
            "workspace_id": workspace_id,
            "ontology_id": ontology.id,
            "draft_version": ontology.version,
            "base_version": previous.version if previous is not None else None,
            "baseline": previous is None,
            "compatible": not problems,
            "problems": problems,
            "validation_errors": validation_errors,
            "changes": _structural_diff(old_dict, new_dict),
            "migration_plan": [
                {"problem": problem, "action": _migration_step(problem)}
                for problem in problems
            ],
            "runtime_impact": {
                "violation_count": len(violations),
                "violations": violations,
                "needs_allow_breaking": bool(violations),
            },
            "can_publish": not problems and not validation_errors,
        }
