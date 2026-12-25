"""Schema drift detection, dependency impact and recheck blocks (M04.4)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any

from ..errors import GateError, NotFoundError, ValidationError
from .common import ApplicationContext

SCHEMA = "onto.schema-drift/1"
DIFF_KIND = "schema_diff_report"
BLOCK_KIND = "schema_block"
REMAP_KIND = "schema_remap_task"
RECHECK_KIND = "schema_recheck_report"
_TYPE_ALIAS = {
    "int": "integer", "bigint": "integer", "smallint": "integer",
    "integer": "integer", "real": "number", "float": "number",
    "double": "number", "numeric": "number", "decimal": "number",
    "double precision": "number", "number": "number",
    "varchar": "string", "char": "string", "text": "string",
    "string": "string", "bool": "boolean", "boolean": "boolean",
    "date": "date", "datetime": "datetime", "timestamp": "datetime",
    "timestamptz": "datetime",
}
_WIDEN = {("integer", "number"), ("date", "datetime")}
_MENTION_KINDS = ("application", "ui_draft", "ui_generation", "smartui_rule_pack",
                  "rule_pack", "dashboard", "report", "component")


def schema_drift_contract() -> dict:
    return {
        "schema": SCHEMA,
        "diff": "schema.diff(before_ref, after_ref) -> breaking[], affected_refs[]",
        "breaking": ["asset_removed", "column_removed", "type_narrowed", "type_changed",
                     "unit_changed", "nullability_narrowed", "enum_narrowed"],
        "non_breaking": ["asset_added", "column_added", "type_widened"],
        "affected": "bindings (projection/read_plan), metrics, rules, components/apps",
        "block": "active schema_block for affected refs; unrelated refs stay allowed",
        "recheck": "schema.recheck(diff_ref, after_ref) clears block only when restored diff is non-breaking",
        "remap": "creates schema_remap_task; never overwrites online binding definitions",
        "permission": "viewer for diff/recheck? recheck requires editor; diff viewer",
        "errors": ["not_found", "validation", "access_denied", "gate_error"],
    }


def _digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _type(value: Any) -> str:
    text = str(value or "").strip().lower()
    return _TYPE_ALIAS.get(text, text or "unknown")


def _mentions(value: Any, targets: set[str]) -> bool:
    if isinstance(value, str):
        return value in targets
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key) in targets or _mentions(item, targets):
                return True
        return False
    if isinstance(value, list):
        return any(_mentions(item, targets) for item in value)
    return False


class SchemaDrift:
    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return schema_drift_contract()

    def _snapshot(self, workspace_id: str, ref: str) -> dict:
        row = self._ctx.repo.get("source_snapshot", workspace_id, ref)
        if row is None:
            raise NotFoundError(f"schema snapshot not found: {ref!r}")
        return row

    @staticmethod
    def _assets(snapshot: dict) -> dict[str, dict[str, dict]]:
        out = {}
        for asset in snapshot.get("assets") or []:
            cols = {}
            for col in asset.get("columns") or []:
                if isinstance(col, dict) and col.get("name"):
                    cols[str(col["name"])] = col
            out[str(asset.get("name"))] = cols
        return out

    def _compute(self, workspace_id: str, before_ref: str, after_ref: str) -> dict:
        before = self._snapshot(workspace_id, before_ref)
        after = self._snapshot(workspace_id, after_ref)
        b_assets, a_assets = self._assets(before), self._assets(after)
        breaking: list[dict] = []
        added: list[dict] = []
        for asset_name in sorted(set(b_assets) - set(a_assets)):
            breaking.append({"kind": "asset_removed", "asset": asset_name,
                             "field": None, "message": f"资产 {asset_name} 已删除"})
        for asset_name in sorted(set(a_assets) - set(b_assets)):
            added.append({"kind": "asset_added", "asset": asset_name,
                          "message": f"新增资产 {asset_name}"})
        for asset_name in sorted(set(a_assets) & set(b_assets)):
            b_cols, a_cols = b_assets[asset_name], a_assets[asset_name]
            for field in sorted(set(a_cols) - set(b_cols)):
                added.append({"kind": "column_added", "asset": asset_name,
                              "field": field, "message": f"新增列 {asset_name}.{field}"})
            for field in sorted(set(b_cols) - set(a_cols)):
                breaking.append({"kind": "column_removed", "asset": asset_name,
                                 "field": field, "before": b_cols[field].get("type"),
                                 "message": f"删除列 {asset_name}.{field}"})
            for field in sorted(set(a_cols) & set(b_cols)):
                b_col, a_col = b_cols[field], a_cols[field]
                bt, at = _type(b_col.get("type")), _type(a_col.get("type"))
                if bt != at:
                    if (bt, at) in _WIDEN:
                        added.append({"kind": "type_widened", "asset": asset_name,
                                      "field": field, "before": bt, "after": at,
                                      "message": f"{asset_name}.{field} 类型变宽 {bt} → {at}"})
                    else:
                        kind = "type_narrowed" if at in ("integer", "date", "datetime", "boolean") \
                            else "type_changed"
                        breaking.append({"kind": kind, "asset": asset_name, "field": field,
                                         "before": bt, "after": at,
                                         "message": f"{asset_name}.{field} 类型 {bt} → {at} 不兼容"})
                bu = b_col.get("unit")
                au = a_col.get("unit")
                if bu is not None and au is not None and str(bu) != str(au):
                    breaking.append({"kind": "unit_changed", "asset": asset_name,
                                     "field": field, "before": bu, "after": au,
                                     "message": f"{asset_name}.{field} 单位 {bu} → {au}"})
                if b_col.get("nullable") is not False and a_col.get("nullable") is False:
                    breaking.append({"kind": "nullability_narrowed", "asset": asset_name,
                                     "field": field, "before": b_col.get("nullable"),
                                     "after": False,
                                     "message": f"{asset_name}.{field} 变为非空"})
                be, ae = b_col.get("enum"), a_col.get("enum")
                if isinstance(be, list) and isinstance(ae, list) and set(ae) < set(be):
                    breaking.append({"kind": "enum_narrowed", "asset": asset_name,
                                     "field": field, "before": be, "after": ae,
                                     "message": f"{asset_name}.{field} 枚举范围收窄"})
        return {"before": before, "after": after, "breaking": breaking,
                "added": added,
                "changed_assets": sorted({item["asset"] for item in breaking if item.get("asset")}),
                "changed_fields": {(item["asset"], item["field"])
                                   for item in breaking if item.get("field")}}

    def _map_dependencies(self, workspace_id: str, source_ids: set[str],
                          changed_fields: set[tuple[str, str]]) -> dict:
        projections = self._ctx.repo.list("projection", workspace_id)
        plans = self._ctx.repo.list("read_plan", workspace_id)
        prop_map: dict[tuple[str, str], set[str]] = {}
        affected_projections: dict[str, dict] = {}
        affected_plans: dict[str, dict] = {}

        def mapping_matches(mapping: dict) -> tuple[bool, list[str]]:
            if not isinstance(mapping, dict):
                return False, []
            asset = str(mapping.get("asset") or "")
            if not asset:
                return False, []
            reason = []
            if asset in (mapping.get("_asset") or asset,) and str(mapping.get("source_id") or "") in source_ids:
                pass
            # mapping caller checks source at its level
            if any(a == asset and f for a, f in changed_fields):
                changed = sorted({f for a, f in changed_fields if a == asset})
                fields = [str(item.get("source_field")) for item in mapping.get("fields") or []
                          if str(item.get("source_field")) in changed]
                if str(mapping.get("id_field") or "") in changed:
                    fields.append(str(mapping.get("id_field")))
                if fields:
                    object_type = str(mapping.get("object_type") or "")
                    for field in fields:
                        prop_map.setdefault((asset, field), set())
                        if object_type:
                            prop_map[(asset, field)].add(object_type + ":" + next((
                                str(item.get("property") or "") for item in mapping.get("fields") or []
                                if str(item.get("source_field")) == field),
                                "$id" if str(mapping.get("id_field")) == field else field))
                    return True, fields
            return False, []

        def collect_maps(spec: Any, asset_root: dict | None = None):
            found = []
            if not isinstance(spec, dict):
                return found
            if "root" in spec and isinstance(spec["root"], dict):
                root = spec["root"]
                if str(root.get("source_id") or "") in source_ids:
                    hit, fields = mapping_matches(root)
                    if hit:
                        found.append((root, fields))
                for join in (spec.get("joins") or {}).values():
                    if isinstance(join, dict):
                        target = join.get("target")
                        if isinstance(target, dict):
                            found.extend(collect_maps({"root": target,
                                                       "joins": join.get("joins") or {}}))
                        elif "target" not in join and "asset" in join:
                            found.extend(collect_maps({"root": join}))
            elif "asset" in spec:
                if str(spec.get("source_id") or "") in source_ids:
                    hit, fields = mapping_matches(spec)
                    if hit:
                        found.append((spec, fields))
                for join in (spec.get("joins") or {}).values():
                    if isinstance(join, dict) and isinstance(join.get("target"), dict):
                        found.extend(collect_maps({"root": join["target"],
                                                   "joins": join.get("joins") or {}}))
            return found

        for row in projections:
            if str(row.get("datasource_id") or "") not in source_ids:
                continue
            hits = []
            for mapping in row.get("object_mappings") or []:
                mapping = dict(mapping)
                mapping["source_id"] = row.get("datasource_id")
                hit, fields = mapping_matches(mapping)
                if hit:
                    hits.extend(fields)
            for mapping in row.get("relation_mappings") or []:
                asset = str(mapping.get("asset") or "")
                changed = sorted({f for a, f in changed_fields if a == asset})
                fields = [str(mapping.get(key) or "") for key in
                          ("source_field", "target_field") if str(mapping.get(key) or "") in changed]
                if fields:
                    hits.extend(fields)
            if hits:
                affected_projections[str(row.get("id"))] = {
                    "kind": "projection", "id": str(row.get("id")),
                    "name": row.get("name") or "", "fields": sorted(set(hits))}
        for row in plans:
            hits = []
            for mapping, fields in collect_maps(row.get("spec") or {}):
                hits.extend(fields)
            if hits:
                affected_plans[str(row.get("id"))] = {
                    "kind": "read_plan", "id": str(row.get("id")),
                    "app_id": row.get("app_id"), "alias": row.get("alias"),
                    "fields": sorted(set(hits))}
        return {"prop_map": prop_map, "projections": affected_projections,
                "read_plans": affected_plans}

    def _affected(self, workspace_id: str, computed: dict) -> dict:
        before = computed["before"]
        after = computed["after"]
        source_ids = {str(before.get("connection_ref") or ""),
                      str(after.get("connection_ref") or "")} - {""}
        changed_fields = computed["changed_fields"]
        mappings = self._map_dependencies(workspace_id, source_ids, changed_fields)
        props: dict[str, set[str]] = {}
        prop_by_type: dict[str, set[str]] = {}
        for (asset, field), pairs in mappings["prop_map"].items():
            for item in pairs:
                if ":" in item:
                    object_type, prop = item.split(":", 1)
                    props.setdefault(asset, set()).add(prop)
                    prop_by_type.setdefault(object_type, set()).add(prop)
        # If no mapping exists, source field names are still candidates for
        # direct property/rule dependencies.
        for asset, field in changed_fields:
            props.setdefault(asset, set()).add(field)
        targets = {prop for values in props.values() for prop in values}
        affected_details = list(mappings["projections"].values()) + \
            list(mappings["read_plans"].values())
        metrics = []
        for row in self._ctx.repo.list("metric", workspace_id):
            object_type = str(row.get("object_type") or "")
            fields = {str(row.get("field") or ""), str(row.get("time_field") or "")}
            fields.update(str(x) for x in (row.get("dimensions") or []))
            fields.discard("")
            matched = sorted(fields & (prop_by_type.get(object_type) or targets))
            if matched:
                detail = {"kind": "metric", "id": str(row.get("id")),
                          "key": row.get("key"), "name": row.get("name") or "",
                          "object_type": object_type, "fields": matched}
                metrics.append(detail)
        affected_details.extend(metrics)
        rules = []
        for row in self._ctx.repo.list("rule", workspace_id):
            rule_targets = prop_by_type.get(str(row.get("object_type") or "")) or targets
            if _mentions(row.get("condition"), rule_targets) or _mentions(row.get("when"), rule_targets) \
                    or _mentions(row.get("aggregate"), rule_targets):
                fields = sorted(target for target in rule_targets if _mentions(row, {target}))
                detail = {"kind": "rule", "id": str(row.get("id")),
                          "name": row.get("name") or "", "object_type": row.get("object_type"),
                          "fields": fields}
                rules.append(detail)
        affected_details.extend(rules)
        components = []
        for kind in _MENTION_KINDS:
            for row in self._ctx.repo.list(kind, workspace_id):
                if not _mentions(row, targets):
                    continue
                fields = sorted(target for target in targets if _mentions(row, {target}))
                components.append({"kind": kind, "id": str(row.get("id")),
                                   "name": row.get("name") or row.get("title") or "",
                                   "fields": fields})
        affected_details.extend(components)
        refs = [f"{row.get('kind')}:{row.get('id')}" for row in affected_details
                if row.get("id")]
        return {"affected_refs": list(dict.fromkeys(refs)),
                "affected_details": affected_details,
                "affected_properties": sorted(targets),
                "metrics": metrics, "rules": rules, "components": components}

    def diff(self, workspace_id: str, actor: str, before_ref: str,
             after_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if not before_ref or not after_ref:
            raise ValidationError("before_ref and after_ref are required")
        if before_ref == after_ref:
            raise ValidationError("before_ref and after_ref must differ")
        computed = self._compute(workspace_id, before_ref, after_ref)
        affected = self._affected(workspace_id, computed)
        diff_id = "schema_diff_" + _digest({
            "before": before_ref, "after": after_ref,
            "breaking": computed["breaking"], "affected": affected["affected_refs"]})[:16]
        block = None
        task = None
        if computed["breaking"]:
            block_id = "schema_block_" + _digest({"diff": diff_id})[:16]
            block = {"id": block_id, "block_ref": block_id, "schema": SCHEMA,
                     "workspace_id": workspace_id, "diff_ref": diff_id,
                     "status": "blocked", "affected_refs": affected["affected_refs"],
                     "breaking": deepcopy(computed["breaking"]),
                     "created_at": self._ctx.clock()}
            task_id = "schema_remap_" + _digest({"diff": diff_id})[:16]
            task = {"id": task_id, "task_ref": task_id, "schema": SCHEMA,
                    "workspace_id": workspace_id, "diff_ref": diff_id,
                    "status": "open", "affected_refs": affected["affected_refs"],
                    "fields": [{"asset": item.get("asset"), "field": item.get("field"),
                                "kind": item.get("kind")}
                               for item in computed["breaking"]],
                    "created_at": self._ctx.clock(), "resolved_at": None,
                    "note": "修复生成新绑定版本，不覆盖线上定义"}
            with self._ctx.transaction():
                self._ctx.repo.put(BLOCK_KIND, workspace_id, block_id, block)
                self._ctx.repo.put(REMAP_KIND, workspace_id, task_id, task)
                self._ctx.audit_event(actor, workspace_id, "schema.diff_blocked",
                                      block_id, {"diff_ref": diff_id,
                                                 "breaking": len(computed["breaking"]),
                                                 "affected": len(affected["affected_refs"])})
        report = {"id": diff_id, "diff_ref": diff_id, "schema": SCHEMA,
                  "workspace_id": workspace_id, "before_ref": before_ref,
                  "after_ref": after_ref, "breaking": computed["breaking"],
                  "added": computed["added"], **affected,
                  "status": "blocked" if computed["breaking"] else "clear",
                  "block_ref": block and block["block_ref"],
                  "remap_task_ref": task and task["task_ref"],
                  "created_at": self._ctx.clock(), "actor": actor}
        with self._ctx.transaction():
            self._ctx.repo.put(DIFF_KIND, workspace_id, diff_id, report)
            self._ctx.audit_event(actor, workspace_id, "schema.diff", diff_id,
                                  {"breaking": len(computed["breaking"]),
                                   "affected": len(affected["affected_refs"])})
        return report

    def get(self, workspace_id: str, actor: str, diff_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(DIFF_KIND, workspace_id, diff_ref)
        if row is None:
            raise NotFoundError(f"schema diff not found: {diff_ref!r}")
        return row

    def recheck(self, workspace_id: str, actor: str, diff_ref: str,
                after_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        old = self._ctx.repo.get(DIFF_KIND, workspace_id, diff_ref)
        if old is None:
            raise NotFoundError(f"schema diff not found: {diff_ref!r}")
        computed = self._compute(workspace_id, old["before_ref"], after_ref)
        affected = self._affected(workspace_id, computed)
        passed = not computed["breaking"]
        block = self._ctx.repo.get(BLOCK_KIND, workspace_id,
                                   str(old.get("block_ref") or "")) if old.get("block_ref") else None
        task = self._ctx.repo.get(REMAP_KIND, workspace_id,
                                  str(old.get("remap_task_ref") or "")) if old.get("remap_task_ref") else None
        status = "resolved" if passed else "blocked"
        if passed:
            now = self._ctx.clock()
            if block is not None:
                block.update({"status": "resolved", "resolved_at": now,
                              "resolved_by": actor, "recheck_ref": after_ref})
                self._ctx.repo.put(BLOCK_KIND, workspace_id, block["id"], block)
            if task is not None:
                task.update({"status": "resolved", "resolved_at": now,
                             "resolved_by": actor, "recheck_ref": after_ref})
                self._ctx.repo.put(REMAP_KIND, workspace_id, task["id"], task)
        recheck_id = "schema_recheck_" + _digest({
            "diff_ref": diff_ref, "after_ref": after_ref,
            "breaking": computed["breaking"], "affected": affected["affected_refs"]})[:16]
        result = {"id": recheck_id, "recheck_ref": recheck_id,
                  "schema": SCHEMA, "workspace_id": workspace_id,
                  "diff_ref": diff_ref, "before_ref": old["before_ref"],
                  "after_ref": after_ref, "passed": passed,
                  "status": status, "breaking": computed["breaking"],
                  "added": computed["added"], **affected,
                  "block": deepcopy(block), "remap_task": deepcopy(task),
                  "created_at": self._ctx.clock(), "actor": actor}
        with self._ctx.transaction():
            self._ctx.repo.put(RECHECK_KIND, workspace_id, recheck_id, result)
            self._ctx.audit_event(actor, workspace_id, "schema.recheck", recheck_id,
                                  {"diff_ref": diff_ref, "passed": passed})
        return result

    def blocks(self, workspace_id: str, actor: str,
               target_ref: str | None = None) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = [row for row in self._ctx.repo.list(BLOCK_KIND, workspace_id)
                if row.get("status") == "blocked"]
        if target_ref:
            rows = [row for row in rows if self._ref_matches(row, target_ref)]
        return rows

    @staticmethod
    def _ref_matches(block: dict, target_ref: str) -> bool:
        for ref in block.get("affected_refs") or []:
            if ref == target_ref:
                return True
            if ":" in ref and ref.split(":", 1)[1] == target_ref:
                return True
        return False

    def is_blocked(self, workspace_id: str, actor: str, target_ref: str) -> bool:
        return bool(self.blocks(workspace_id, actor, target_ref))

    def assert_publish_allowed(self, workspace_id: str, actor: str,
                               target_ref: str) -> None:
        if self.is_blocked(workspace_id, actor, target_ref):
            raise GateError(
                f"schema drift blocks {target_ref!r}; restore the field and recheck first")

    def remap_tasks(self, workspace_id: str, actor: str,
                    status: str | None = None) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = list(self._ctx.repo.list(REMAP_KIND, workspace_id))
        if status:
            rows = [row for row in rows if row.get("status") == status]
        return rows


__all__ = ["SchemaDrift", "schema_drift_contract", "SCHEMA", "DIFF_KIND",
           "BLOCK_KIND", "REMAP_KIND", "RECHECK_KIND"]
