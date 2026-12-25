"""Ontology mapping validation and scoped external handoff (M05.3)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any

from ..errors import ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext

MAPPING_SCHEMA = "onto.ontology-mapping/1"
MAPPING_DRAFT_KIND = "mapping_draft"
REPORT_KIND = "mapping_validation_report"
MAPPING_TASK_KIND = "mapping_task"
TRANSFORMS = {"", "raw", "trim", "upper", "lower", "int", "integer", "float", "decimal",
              "date", "datetime", "bool"}
NULL_POLICIES = {"error", "nullable", "default"}


def mapping_contract() -> dict:
    return {
        "schema": MAPPING_SCHEMA,
        "validate": "mapping.validate(draft_ref, snapshot_ref, key_fields[]) -> report_ref, blockers[]",
        "configure": "per-field source_field, transform, null_policy/default, target_property, key",
        "report_binding": "draft digest + snapshot digest + mapping version; either change requires revalidation",
        "composite_key": "explicit confirm_keys required before composite key validation can pass",
        "handoff": "handoff creates task-scoped grant; load_authorized uses task_id + grant_ref and never source credentials",
        "submit": "old draft digest/report rejected with ConcurrencyConflictError; stale report requires reload/revalidate",
        "permission": "viewer validate/load; editor configure/confirm/handoff/submit",
        "errors": ["validation", "conflict", "not_found", "access_denied"],
    }


def _digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _draft_digest(draft: dict) -> str:
    return _digest({key: draft.get(key) or {} for key in
                    ("objects", "relations", "vocabulary", "path_selections")})


class OntologyMapping:
    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform
        self._edit = platform.ontology_edit

    def describe(self) -> dict:
        return mapping_contract()

    def _draft(self, workspace_id: str, draft_ref: str) -> dict:
        return self._edit._draft(workspace_id, draft_ref)

    def _snapshot(self, workspace_id: str, snapshot_ref: str) -> dict:
        row = self._ctx.repo.get("source_snapshot", workspace_id, snapshot_ref)
        if row is None:
            raise NotFoundError(f"snapshot not found: {snapshot_ref!r}")
        return row

    def _spec(self, workspace_id: str, draft_ref: str) -> dict | None:
        return self._ctx.repo.get(MAPPING_DRAFT_KIND, workspace_id, draft_ref)

    def _save_spec(self, spec: dict) -> dict:
        spec["updated_at"] = self._ctx.clock()
        self._ctx.repo.put(MAPPING_DRAFT_KIND, spec["workspace_id"], spec["draft_ref"], spec)
        return spec

    def configure(self, workspace_id: str, actor: str, draft_ref: str,
                  snapshot_ref: str, fields: list[dict], *,
                  key_fields: list[str] | None = None,
                  asset: str | None = None, target_type: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        draft = self._draft(workspace_id, draft_ref)
        snapshot = self._snapshot(workspace_id, snapshot_ref)
        if not isinstance(fields, list):
            raise ValidationError("fields must be a list")
        normalized = []
        names = set()
        for raw in fields:
            if not isinstance(raw, dict):
                raise ValidationError("each field mapping must be an object")
            name = str(raw.get("target_property") or raw.get("property") or "")
            if not name:
                raise ValidationError("mapping needs target_property")
            if name in names:
                raise ValidationError(f"duplicate target property mapping: {name!r}")
            names.add(name)
            normalized.append({
                "source_field": str(raw.get("source_field") or raw.get("source") or ""),
                "target_property": name,
                "transform": str(raw.get("transform") or ""),
                "null_policy": str(raw.get("null_policy") or "error"),
                "default": deepcopy(raw.get("default")),
                "is_key": bool(raw.get("is_key", False)),
            })
        keys = [str(k) for k in (key_fields or [])]
        for row in normalized:
            row["is_key"] = bool(row.get("is_key") or row["target_property"] in keys
                                 or row["source_field"] in keys)
        previous = self._spec(workspace_id, draft_ref) or {}
        version = int(previous.get("version") or 0) + 1
        confirmed = previous.get("confirmed_key_fields")
        if keys and list(confirmed or []) != keys:
            # A changed candidate key requires an explicit fresh confirmation.
            confirmed = None
        spec = {"id": draft_ref, "workspace_id": workspace_id,
                "schema": MAPPING_SCHEMA, "draft_ref": draft_ref,
                "snapshot_ref": snapshot_ref, "asset": asset or previous.get("asset"),
                "target_type": target_type or previous.get("target_type"),
                "fields": normalized, "key_fields": keys,
                "confirmed_key_fields": confirmed,
                "version": version, "created_at": previous.get("created_at") or self._ctx.clock(),
                "updated_by": actor, "updated_at": self._ctx.clock(),
                "draft_digest": _draft_digest(draft),
                "snapshot_digest": snapshot.get("digest")}
        spec = self._save_spec(spec)
        self._ctx.audit_event(actor, workspace_id, "mapping.configured", draft_ref,
                              {"version": version, "fields": len(normalized),
                               "keys": keys})
        return spec

    def get(self, workspace_id: str, actor: str, draft_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        spec = self._spec(workspace_id, draft_ref)
        if spec is None:
            raise NotFoundError(f"mapping draft not found for {draft_ref!r}")
        return spec

    def confirm_keys(self, workspace_id: str, actor: str, draft_ref: str,
                     key_fields: list[str]) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(key_fields, list) or not key_fields or any(
                not isinstance(k, str) or not k for k in key_fields):
            raise ValidationError("key_fields must be a non-empty list")
        spec = self._spec(workspace_id, draft_ref)
        if spec is None:
            raise NotFoundError(f"mapping draft not found for {draft_ref!r}")
        spec["confirmed_key_fields"] = list(dict.fromkeys(key_fields))
        spec["key_fields"] = list(spec["confirmed_key_fields"])
        spec["confirmed_by"] = actor
        spec["confirmed_at"] = self._ctx.clock()
        spec["version"] = int(spec.get("version") or 0) + 1
        self._save_spec(spec)
        self._ctx.audit_event(actor, workspace_id, "mapping.keys_confirmed", draft_ref,
                              {"key_fields": spec["confirmed_key_fields"]})
        return spec

    @staticmethod
    def _transform(value: Any, transform: str) -> Any:
        op = (transform or "raw").lower()
        if op in ("", "raw"):
            return value
        if op == "trim":
            return value.strip() if isinstance(value, str) else value
        if op == "upper":
            return value.upper() if isinstance(value, str) else value
        if op == "lower":
            return value.lower() if isinstance(value, str) else value
        if op in ("int", "integer"):
            return int(value)
        if op in ("float", "decimal"):
            return float(value)
        if op == "bool":
            if isinstance(value, bool):
                return value
            if str(value).lower() in ("true", "1", "yes", "y", "on"):
                return True
            if str(value).lower() in ("false", "0", "no", "n", "off"):
                return False
            raise ValueError("not a boolean")
        if op in ("date", "datetime"):
            from datetime import date, datetime
            if isinstance(value, (date, datetime)):
                return value.isoformat()
            text = str(value).strip().replace("Z", "+00:00")
            if op == "date":
                return datetime.fromisoformat(text).date().isoformat()
            return datetime.fromisoformat(text).isoformat()
        raise ValueError(f"unknown transform {transform!r}")

    @staticmethod
    def _matches_type(value: Any, expected: str) -> bool:
        if value is None:
            return True
        if expected in ("string", "datetime"):
            return isinstance(value, str)
        if expected == "object":
            return isinstance(value, dict)
        if expected == "array":
            return isinstance(value, list)
        if expected == "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        if expected == "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        if expected == "boolean":
            return isinstance(value, bool)
        return True

    def _key_source_fields(self, spec: dict, key_fields: list[str]) -> list[str]:
        result = []
        by_target = {row["target_property"]: row["source_field"] for row in spec.get("fields") or []}
        by_source = {row["source_field"] for row in spec.get("fields") or []}
        for key in key_fields:
            if key in by_target:
                result.append(by_target[key])
            elif key in by_source:
                result.append(key)
            else:
                result.append(key)
        return result

    def _validate(self, workspace_id: str, actor: str, draft_ref: str,
                  snapshot_ref: str, key_fields: list[str],
                  write_report: bool = True) -> dict:
        draft = self._draft(workspace_id, draft_ref)
        snapshot = self._snapshot(workspace_id, snapshot_ref)
        spec = self._spec(workspace_id, draft_ref)
        blockers: list[dict] = []
        fields_report: list[dict] = []
        if spec is None:
            spec = {"draft_ref": draft_ref, "workspace_id": workspace_id,
                    "fields": [], "key_fields": [], "version": 0,
                    "snapshot_ref": snapshot_ref}
            blockers.append({"code": "mapping_not_configured", "severity": "error",
                             "message": "configure field mappings first"})
        if spec.get("snapshot_ref") not in (None, snapshot_ref):
            blockers.append({"code": "snapshot_mismatch", "severity": "error",
                             "message": "mapping was configured against a different snapshot",
                             "expected": spec.get("snapshot_ref"), "actual": snapshot_ref})
        asset_name = spec.get("asset")
        assets = {str(a.get("name")): a for a in snapshot.get("assets") or []}
        if not asset_name or asset_name not in assets:
            blockers.append({"code": "snapshot_asset_missing", "severity": "error",
                             "asset": asset_name, "message": "snapshot asset is missing"})
            asset = {"sample": [], "columns": [], "sample_count": 0, "total_count": 0}
        else:
            asset = assets[asset_name]
        columns = {str(c.get("name")): c for c in asset.get("columns") or []}
        target_type = str(spec.get("target_type") or "")
        target_obj = (draft.get("objects") or {}).get(target_type) if target_type else None
        if target_obj is None:
            blockers.append({"code": "target_type_missing", "severity": "error",
                             "target_type": target_type,
                             "message": "target object type is missing in draft"})
        target_props = (target_obj or {}).get("properties") or {}
        sample = asset.get("sample") or []
        mapped_targets = set()
        for field in spec.get("fields") or []:
            target = field.get("target_property")
            source = field.get("source_field")
            mapped_targets.add(target)
            if source not in columns:
                blockers.append({"code": "source_field_missing", "severity": "error",
                                 "source_field": source, "target_property": target,
                                 "message": f"source field {source!r} is missing in snapshot"})
            if target not in target_props:
                blockers.append({"code": "target_property_missing", "severity": "error",
                                 "source_field": source, "target_property": target,
                                 "message": f"target property {target!r} is missing in draft"})
            if field.get("transform", "") not in TRANSFORMS:
                blockers.append({"code": "invalid_transform", "severity": "error",
                                 "field": target, "transform": field.get("transform"),
                                 "message": "unknown transform"})
            if field.get("null_policy") not in NULL_POLICIES:
                blockers.append({"code": "invalid_null_policy", "severity": "error",
                                 "field": target, "null_policy": field.get("null_policy"),
                                 "message": "unknown null policy"})
            samples_out = []
            errors = 0
            for index, row in enumerate(sample[:5]):
                before = row.get(source)
                after = None
                status = "ok"
                if before is None or before == "":
                    policy = field.get("null_policy") or "error"
                    if policy == "error":
                        status = "null_error"
                        errors += 1
                    elif policy == "default":
                        after = deepcopy(field.get("default"))
                    # nullable keeps None
                else:
                    try:
                        after = self._transform(before, field.get("transform") or "raw")
                        if target in target_props and not self._matches_type(
                                after, str(target_props[target].get("type") or "")):
                            status = "type_mismatch"
                            errors += 1
                    except Exception as exc:
                        status = "transform_error"
                        after = None
                        errors += 1
                        if not any(b.get("code") == "transform_error"
                                   and b.get("field") == target for b in blockers):
                            blockers.append({"code": "transform_error", "severity": "error",
                                             "field": target, "message": str(exc)})
                samples_out.append({"index": index, "before": before, "after": after,
                                    "status": status})
            if any(item.get("status") == "null_error" for item in samples_out):
                blockers.append({"code": "null_value", "severity": "error",
                                 "field": target, "message": "null value violates error policy"})
            if any(item.get("status") == "type_mismatch" for item in samples_out):
                blockers.append({"code": "type_mismatch", "severity": "error",
                                 "field": target, "message": "transformed value type does not match target"})
            fields_report.append({"source_field": source, "target_property": target,
                                  "transform": field.get("transform") or "",
                                  "null_policy": field.get("null_policy") or "error",
                                  "default": field.get("default"),
                                  "is_key": bool(field.get("is_key")),
                                  "samples": samples_out, "errors": errors})
        # Required target properties without a field mapping.
        for prop_name, prop in target_props.items():
            if prop.get("required") and prop_name not in mapped_targets:
                blockers.append({"code": "required_property_unmapped", "severity": "error",
                                 "field": prop_name,
                                 "message": f"required property {target_type}.{prop_name} is not mapped"})
        keys = [str(k) for k in key_fields]
        for key in keys:
            if key not in mapped_targets and key not in {row.get("source_field") for row in spec.get("fields") or []}:
                blockers.append({"code": "unknown_key_field", "severity": "error",
                                 "field": key, "message": "key field is not mapped"})
        confirmed = spec.get("confirmed_key_fields") or []
        if len(keys) > 1 and list(confirmed) != keys:
            blockers.append({"code": "composite_key_unconfirmed", "severity": "error",
                             "key_fields": keys, "fix": {"action": "confirm_keys",
                                                         "key_fields": keys},
                             "message": "人工确认复合键后才能继续"})
        if len(keys) == 1 and keys[0] in (confirmed or []) and len(keys) > 1:
            pass
        source_keys = self._key_source_fields(spec, keys)
        if keys and all(k in columns for k in source_keys):
            counts: dict[tuple, int] = {}
            for row in sample:
                key = tuple(row.get(field) for field in source_keys)
                counts[key] = counts.get(key, 0) + 1
            duplicated = [{"values": dict(zip(keys, key)), "count": count}
                          for key, count in counts.items() if count > 1]
            if duplicated:
                blockers.append({"code": "duplicate_key", "severity": "error",
                                 "key_fields": keys, "duplicates": duplicated[:20],
                                 "fix": {"action": "choose_composite_key",
                                         "suggestion": "补充站点等字段组成联合键后确认重验"},
                                 "message": "key values repeat in the snapshot sample"})
        draft_digest = _draft_digest(draft)
        snapshot_digest = snapshot.get("digest") or _digest(snapshot.get("assets") or [])
        report_seed = {"draft_ref": draft_ref, "draft_digest": draft_digest,
                       "snapshot_ref": snapshot_ref, "snapshot_digest": snapshot_digest,
                       "mapping_version": spec.get("version"), "key_fields": keys,
                       "confirmed_key_fields": confirmed,
                       "blockers": blockers, "fields": fields_report}
        report_ref = "mapping_report_" + _digest(report_seed)[:16]
        report = {"id": report_ref, "report_ref": report_ref, "schema": MAPPING_SCHEMA,
                  "workspace_id": workspace_id, "draft_ref": draft_ref,
                  "snapshot_ref": snapshot_ref, "draft_digest": draft_digest,
                  "snapshot_digest": snapshot_digest,
                  "mapping_version": spec.get("version"), "key_fields": keys,
                  "confirmed_key_fields": list(confirmed or []),
                  "blockers": blockers, "fields": fields_report,
                  "valid": not blockers,
                  "coverage": {"sample_rows": len(sample), "total_rows": asset.get("total_count",
                              asset.get("row_count")), "asset": asset_name,
                              "sample_limit": asset.get("sample_limit"),
                              "full_scope": not bool(asset.get("truncated"))},
                  "created_at": self._ctx.clock(), "actor": actor}
        if write_report:
            self._ctx.repo.put(REPORT_KIND, workspace_id, report_ref, report)
        return report

    def validate(self, workspace_id: str, actor: str, draft_ref: str,
                 snapshot_ref: str, key_fields: list[str] | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        spec = self._spec(workspace_id, draft_ref)
        keys = list(key_fields) if key_fields is not None else list((spec or {}).get("key_fields") or [])
        return self._validate(workspace_id, actor, draft_ref, snapshot_ref, keys)

    def _current_report(self, workspace_id: str, report_ref: str,
                        draft_ref: str, draft_digest: str) -> dict:
        report = self._ctx.repo.get(REPORT_KIND, workspace_id, report_ref)
        if report is None:
            raise NotFoundError(f"mapping report not found: {report_ref!r}")
        if report.get("draft_ref") != draft_ref or report.get("draft_digest") != draft_digest:
            raise ConcurrencyConflictError("mapping report/draft changed; revalidate before submit")
        return report

    def load_authorized(self, workspace_id: str, actor: str, task_id: str,
                        grant_ref: str) -> dict:
        task, grant = self._platform.tasks._authorize(
            workspace_id, actor, task_id, grant_ref, "task.read")
        mapping_task = self._ctx.repo.get(MAPPING_TASK_KIND, workspace_id, task_id)
        if mapping_task is None:
            raise NotFoundError(f"mapping task not found: {task_id!r}")
        draft = self._draft(workspace_id, mapping_task["draft_ref"])
        spec = self._spec(workspace_id, mapping_task["draft_ref"]) or {}
        snapshot = self._snapshot(workspace_id, mapping_task["snapshot_ref"])
        # Only expose the ontology/mapping metadata and sanitized snapshot
        # columns; never return datasource config, credential_ref or raw rows.
        safe_snapshot = {"snapshot_ref": snapshot.get("snapshot_ref"),
                         "digest": snapshot.get("digest"),
                         "assets": [{"name": a.get("name"),
                                     "columns": deepcopy(a.get("columns") or []),
                                     "sample_count": a.get("sample_count"),
                                     "total_count": a.get("total_count")}
                                    for a in snapshot.get("assets") or []]}
        return {"task_id": task_id, "draft_ref": mapping_task["draft_ref"],
                "snapshot_ref": mapping_task["snapshot_ref"],
                "draft_version": _draft_digest(draft),
                "draft": {key: deepcopy(draft.get(key) or {}) for key in
                          ("objects", "relations", "vocabulary", "path_selections")},
                "mapping": {"version": spec.get("version"), "asset": spec.get("asset"),
                            "target_type": spec.get("target_type"),
                            "fields": deepcopy(spec.get("fields") or []),
                            "key_fields": deepcopy(spec.get("key_fields") or []),
                            "confirmed_key_fields": deepcopy(spec.get("confirmed_key_fields") or [])},
                "snapshot": safe_snapshot,
                "delegation": {"grant_ref": grant_ref, "scope": grant.get("scope"),
                               "expires_at": grant.get("expires_at")}}

    def handoff(self, workspace_id: str, actor: str, task_id: str, draft_ref: str,
                delegate_ref: str, *, scopes: list[str] | None = None,
                expires_at: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        spec = self._spec(workspace_id, draft_ref)
        if spec is None:
            raise NotFoundError(f"mapping draft not found for {draft_ref!r}")
        self._platform.context.resolve(workspace_id, actor, task_id)
        grant = self._platform.tasks.handoff(
            workspace_id, actor, task_id, delegate_ref,
            scopes or ["task.read", "input.write"], expires_at)
        mapping_task = {"id": task_id, "workspace_id": workspace_id,
                        "task_id": task_id, "draft_ref": draft_ref,
                        "snapshot_ref": spec["snapshot_ref"],
                        "owner": actor, "created_at": self._ctx.clock()}
        self._ctx.repo.put(MAPPING_TASK_KIND, workspace_id, task_id, mapping_task)
        report = self._validate(workspace_id, actor, draft_ref, spec["snapshot_ref"],
                                list(spec.get("key_fields") or []))
        self._ctx.audit_event(actor, workspace_id, "mapping.handoff", task_id,
                              {"draft_ref": draft_ref, "grant_ref": grant})
        return {"task_id": task_id, "grant_ref": grant, "draft_ref": draft_ref,
                "snapshot_ref": spec["snapshot_ref"],
                "draft_digest": _draft_digest(self._draft(workspace_id, draft_ref)),
                "report_ref": report["report_ref"]}

    def submit(self, workspace_id: str, actor: str, task_id: str, grant_ref: str,
               draft_ref: str, draft_digest: str, *, key_fields: list[str] | None = None,
               snapshot_ref: str | None = None, report_ref: str | None = None) -> dict:
        task, grant = self._platform.tasks._authorize(
            workspace_id, actor, task_id, grant_ref, "input.write")
        mapping_task = self._ctx.repo.get(MAPPING_TASK_KIND, workspace_id, task_id)
        if mapping_task is None or mapping_task.get("draft_ref") != draft_ref:
            raise ValidationError("mapping task and draft_ref do not match")
        draft = self._draft(workspace_id, draft_ref)
        current = _draft_digest(draft)
        if draft_digest != current:
            raise ConcurrencyConflictError(
                "draft version conflict; reload and compare the latest draft before submitting")
        if snapshot_ref is not None and snapshot_ref != mapping_task.get("snapshot_ref"):
            raise ValidationError("snapshot_ref does not match the delegated task")
        spec = self._spec(workspace_id, draft_ref) or {}
        if report_ref:
            report = self._current_report(workspace_id, report_ref, draft_ref, current)
            if report.get("mapping_version") != spec.get("version") or \
                    report.get("snapshot_ref") != mapping_task.get("snapshot_ref"):
                raise ConcurrencyConflictError("validation report is stale; revalidate")
        keys = list(key_fields) if key_fields is not None else list(spec.get("key_fields") or [])
        report = self._validate(workspace_id, actor, draft_ref,
                                mapping_task["snapshot_ref"], keys)
        return {"task_id": task_id, "draft_ref": draft_ref, "draft_digest": current,
                "report_ref": report["report_ref"], "valid": report["valid"],
                "blockers": report["blockers"], "delegation": {
                    "grant_ref": grant_ref, "scope": grant.get("scope")}}


__all__ = ["OntologyMapping", "mapping_contract", "MAPPING_SCHEMA", "MAPPING_DRAFT_KIND",
           "REPORT_KIND", "MAPPING_TASK_KIND"]
