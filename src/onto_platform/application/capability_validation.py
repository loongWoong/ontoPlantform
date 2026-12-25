"""Read-only capability preflight and version-bound preview (next-ai M01.3).

The preview never invokes an implementation and never edits the capability
row.  It normalises a caller input, reports field-path issues with repair
options, and stores a content-addressed summary that is tied to the exact
capability definition version and target state.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from typing import Any

from ..domain.capability.model import Capability, _matches_input_type
from ..domain.values import ObjectRef
from ..errors import NotFoundError, ValidationError
from .common import ApplicationContext, active_ontology_row, published_ontology_row

VALIDATION_SCHEMA = "onto.capability-validation/1"
PREVIEW_SCHEMA = "onto.capability-preview/1"
PREVIEW_KIND = "capability_preview"


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def capability_resource_version(capability: Any) -> str:
    """Stable content version of a capability definition.

    Timestamps are deliberately excluded: re-saving an unchanged definition is
    not a new contract.  Every executable and input-shaping field is included.
    """
    row = capability.to_dict() if isinstance(capability, Capability) else dict(capability)
    payload = {key: row.get(key) for key in (
        "id", "key", "name", "target_type", "description", "inputs",
        "implementation", "contract", "risk", "lifecycle",
    )}
    return "sha256:" + _sha(payload)


def _has_value(args: dict, name: str) -> bool:
    return name in args and args.get(name) not in (None, "")


def _base_issue(code: str, path: str, field: str | None, message: str,
                **extra: Any) -> dict:
    row = {"code": code, "path": path, "field": field, "message": message,
           "severity": "error", "retryable": False, "fixes": []}
    row.update(extra)
    return row


def _number_candidate(item: Any, value: Any) -> Any:
    """A fix suggestion only; the original wire value is never coerced here."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        if item.type == "integer":
            if not (text.isdigit() or (text[:1] in "+-" and text[1:].isdigit())):
                return None
            return int(text)
        number = float(text)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _value_for_default(item: Any, value: Any) -> bool:
    return _matches_input_type(value, item.type)


def _constraint_issues(item: Any, value: Any, path: str, field: str) -> list[dict]:
    """Field-level enum/range/type checks shared by preview only."""
    issues: list[dict] = []
    if not _matches_input_type(value, item.type):
        candidate = _number_candidate(item, value)
        fixes = []
        if candidate is not None:
            fixes.append({"action": "set", "field": field, "value": candidate,
                          "label": f"将输入转换为 {item.type} {candidate}"})
        issues.append(_base_issue(
            "invalid_type", path, field,
            f"{path} must be {item.type}, got {type(value).__name__}",
            expected=item.type, actual_type=type(value).__name__, fixes=fixes))
        return issues
    if item.type == "object_ref" and item.object_type:
        try:
            ref = ObjectRef.parse(value)
        except (ValidationError, TypeError):
            ref = None
        if ref is not None and ref.type != item.object_type:
            issues.append(_base_issue(
                "object_ref_type", path, field,
                f"{path} must reference {item.object_type}, got {ref.type}",
                expected=item.object_type, actual=ref.type))
    if item.enum is not None and value not in item.enum:
        fixes = [{"action": "set", "field": field, "value": option,
                  "label": f"使用允许值 {option!r}"}
                 for option in item.enum[:20]]
        issues.append(_base_issue(
            "enum", path, field,
            f"{path} must be one of {item.enum}",
            allowed=list(item.enum), fixes=fixes))
    if item.type in ("number", "integer"):
        if item.minimum is not None and value < item.minimum:
            issues.append(_base_issue(
                "range", path, field,
                f"{path} must be >= {item.minimum}",
                minimum=item.minimum, maximum=item.maximum,
                fixes=[{"action": "set", "field": field, "value": item.minimum,
                        "label": f"提高到下限 {item.minimum}"}]))
        if item.maximum is not None and value > item.maximum:
            issues.append(_base_issue(
                "range", path, field,
                f"{path} must be <= {item.maximum}",
                minimum=item.minimum, maximum=item.maximum,
                fixes=[{"action": "set", "field": field, "value": item.maximum,
                        "label": f"降低到上限 {item.maximum}"}]))
    elif item.type == "date":
        if item.minimum is not None and value < item.minimum:
            issues.append(_base_issue(
                "range", path, field,
                f"{path} must be on or after {item.minimum}",
                minimum=item.minimum, maximum=item.maximum,
                fixes=[{"action": "set", "field": field, "value": item.minimum,
                        "label": f"调整到最早日期 {item.minimum}"}]))
        if item.maximum is not None and value > item.maximum:
            issues.append(_base_issue(
                "range", path, field,
                f"{path} must be on or before {item.maximum}",
                minimum=item.minimum, maximum=item.maximum,
                fixes=[{"action": "set", "field": field, "value": item.maximum,
                        "label": f"调整到最晚日期 {item.maximum}"}]))
    return issues


def _target_context(ctx: ApplicationContext, capability: Capability,
                    target: str | None) -> tuple[str | None, dict | None, list[dict]]:
    issues: list[dict] = []
    if target in (None, ""):
        return None, None, issues
    if not isinstance(target, str):
        issues.append(_base_issue("invalid_target", "target", None,
                                  "target must be an ObjectRef string"))
        return None, None, issues
    ref_text = target.strip()
    try:
        ref = ObjectRef.parse(ref_text)
    except Exception:
        issues.append(_base_issue(
            "invalid_target", "target", None,
            f"target must be Type/Id, got {target!r}"))
        return None, None, issues
    if ref.type != capability.target_type:
        issues.append(_base_issue(
            "target_type", "target", None,
            f"target must be {capability.target_type}/<id>, got {ref}"))
        return ref_text, None, issues
    try:
        obj = ctx.gateway_for_versioned(capability.workspace_id).get_object(str(ref)) \
            if hasattr(ctx, "gateway_for_versioned") else \
            ctx.gateway_for(capability.workspace_id).get_object(str(ref))
    except Exception:
        obj = None
    if obj is None:
        issues.append(_base_issue(
            "target_not_found", "target", None,
            f"target object {ref} does not exist or is not readable",
            fixes=[{"action": "set", "field": "target",
                    "label": "选择现有目标对象"}]))
    return ref_text, obj, issues


def _target_property_default(ctx: ApplicationContext, capability: Capability,
                             props: dict | None, name: str) -> tuple[Any, str] | None:
    """Resolve a default declared on the target type's property when present."""
    ontology = active_ontology_row(ctx, capability.workspace_id) \
        or published_ontology_row(ctx, capability.workspace_id)
    spec = ((ontology or {}).get("objects") or {}).get(capability.target_type) or {}
    prop = (spec.get("properties") or {}).get(name) or {}
    if prop.get("default") is not None:
        return prop["default"], f"{capability.target_type}.{name}.default"
    return None


def _preview_changes(capability: Capability, target_obj: dict | None,
                     normalized: dict) -> list[dict]:
    if target_obj is None:
        return []
    props = target_obj.get("properties") or {}
    contract = capability.contract or {}
    post = {}
    for condition in contract.get("postconditions") or []:
        if isinstance(condition, dict) and condition.get("property"):
            post.setdefault(condition["property"], []).append(condition)
    fields: list[str] = []
    for name in list(contract.get("effects") or []) + list(post):
        if name not in fields:
            fields.append(name)
    changes: list[dict] = []
    for field in fields:
        before = props.get(field)
        after = None
        known = False
        condition = (post.get(field) or [None])[0]
        if condition is not None:
            op = condition.get("op")
            if op in ("eq", "changed", "unchanged"):
                if op == "unchanged":
                    after, known = before, True
                elif op == "eq":
                    after, known = condition.get("value"), True
            elif op == "eq_prev_plus":
                arg = ((condition.get("value") or {}).get("args")
                       if isinstance(condition.get("value"), dict) else None)
                delta = normalized.get(arg)
                if (type(before) in (int, float) and not isinstance(before, bool)
                        and type(delta) in (int, float) and not isinstance(delta, bool)):
                    after, known = before + delta, True
        changes.append({
            "field": field, "path": f"target.properties.{field}",
            "before": before, "after": after, "known": known,
            "changed": (after != before) if known else None,
            "postcondition": condition.get("op") if condition else None,
        })
    return changes


def _affected_resources(capability: Capability, target: str | None,
                        target_obj: dict | None, normalized: dict) -> list[dict]:
    resources: list[dict] = []
    if target:
        resources.append({"kind": "target", "ref": target,
                          "type": capability.target_type,
                          "exists": target_obj is not None,
                          "properties": sorted((target_obj or {}).get("properties") or {})})
    for item in capability.inputs:
        if item.type != "object_ref" or not _has_value(normalized, item.name):
            continue
        value = normalized.get(item.name)
        if value not in ("", None):
            resources.append({"kind": "input_ref", "ref": value,
                              "type": item.object_type or "", "input": item.name})
    return resources


class ValidateCapability:
    """Run the deterministic, side-effect-free capability preflight."""

    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def __call__(self, workspace_id: str, actor: str, capability_id: str,
                 input: Any, resource_version: str | None = None,
                 target: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        try:
            row = self._ctx.must_get("capability", workspace_id, capability_id)
        except NotFoundError:
            # A documented semantic id may precede its adapter registration.
            if capability_id == "object_type.create":
                return self._validate_object_type_create(
                    workspace_id, actor, input, resource_version)
            raise
        capability = Capability.from_dict(row)
        current_version = capability_resource_version(row)

        if not isinstance(input, dict):
            input = {} if input is None else input
            raw = {}
            issues: list[dict] = [_base_issue(
                "invalid_input", "input", None, "input must be an object")]
        else:
            raw = dict(input)
            issues = []

        if resource_version is not None and str(resource_version) != current_version:
            issues.append(_base_issue(
                "version_conflict", "resource_version", None,
                "capability definition changed; refresh the preview",
                submitted=str(resource_version), current=current_version,
                fixes=[{"action": "refresh", "label": "重新读取能力定义并预检"}]))

        normalized: dict = {}
        defaults: dict[str, dict] = {}
        missing_fields: list[str] = []
        units = {item.name: item.unit for item in capability.inputs if item.unit}
        declared = {item.name: item for item in capability.inputs}
        for item in capability.inputs:
            path = f"input.{item.name}"
            if not _has_value(raw, item.name):
                if item.default is not None:
                    normalized[item.name] = deepcopy(item.default)
                    defaults[item.name] = {
                        "value": deepcopy(item.default),
                        "source": item.default_source or "capability_input",
                    }
                elif (target_obj := _target_context(self._ctx, capability, target)[1]) is not None:
                    resolved = _target_property_default(
                        self._ctx, capability, target_obj.get("properties"), item.name)
                    if resolved is not None:
                        value, source_ref = resolved
                        normalized[item.name] = deepcopy(value)
                        defaults[item.name] = {
                            "value": deepcopy(value), "source": "target_property_default",
                            "source_ref": source_ref,
                        }
                    elif item.required:
                        missing_fields.append(item.name)
                        issues.append(_base_issue(
                            "required", path, item.name,
                            f"{path} is required", expected=item.type,
                            fixes=[{"action": "fill", "field": item.name,
                                    "type": item.type, "label": f"填写 {item.name}"}]))
                elif item.required:
                    missing_fields.append(item.name)
                    issues.append(_base_issue(
                        "required", path, item.name,
                        f"{path} is required", expected=item.type,
                        fixes=[{"action": "fill", "field": item.name,
                                "type": item.type, "label": f"填写 {item.name}"}]))
                continue
            value = raw[item.name]
            normalized[item.name] = value
            issues.extend(_constraint_issues(item, value, path, item.name))
            if item.type == "object_ref" and _matches_input_type(value, item.type):
                try:
                    found = self._ctx.gateway_for(workspace_id).get_object(value)
                except Exception:
                    found = None
                # Only check existence for a well-formed object ref.  Hidden or
                # missing references must not be silently treated as valid.
                if found is None and not any(
                        issue["path"] == path for issue in issues):
                    issues.append(_base_issue(
                        "object_not_found", path, item.name,
                        f"{path} references missing object {value}"))
        for name in sorted(set(raw) - set(declared)):
            issues.append(_base_issue(
                "unknown_field", f"input.{name}", name,
                f"input.{name} is not a declared input",
                fixes=[{"action": "remove", "field": name,
                        "label": f"移除未知字段 {name}"}]))
        # Mutual exclusion is checked only for supplied values; applying a
        # default never turns a valid single choice into a conflict.
        checked_pairs: set[tuple[str, str]] = set()
        for item in capability.inputs:
            for other in item.mutually_exclusive:
                pair = tuple(sorted((item.name, other)))
                if pair in checked_pairs:
                    continue
                checked_pairs.add(pair)
                if _has_value(raw, item.name) and _has_value(raw, other):
                    issues.append(_base_issue(
                        "mutually_exclusive", f"input.{item.name}", item.name,
                        f"{item.name} and {other} are mutually exclusive",
                        fields=[item.name, other],
                        fixes=[{"action": "clear", "field": other,
                                "label": f"清除 {other}"},
                               {"action": "clear", "field": item.name,
                                "label": f"清除 {item.name}"}]))

        # Preview version/target state is deterministic and does not depend on
        # when or by whom it was requested.
        target_ref, target_obj, target_issues = _target_context(
            self._ctx, capability, target)
        issues.extend(target_issues)
        target_digest = _sha(target_obj.get("properties") or {}) if target_obj else None
        changes = _preview_changes(capability, target_obj, normalized)
        resources = _affected_resources(capability, target_ref, target_obj, normalized)

        # de-duplicate only exact repeated issue rows while preserving the
        # deterministic field order produced above.
        unique_issues: list[dict] = []
        seen_issues: set[str] = set()
        for issue in issues:
            marker = _canonical({k: issue.get(k) for k in ("code", "path", "fields")})
            if marker not in seen_issues:
                seen_issues.add(marker)
                unique_issues.append(issue)
        issues = sorted(unique_issues, key=lambda row: (
            row.get("path") or "", row.get("code") or ""))
        ready = not issues

        payload = {
            "schema": PREVIEW_SCHEMA,
            "capability_id": capability.id,
            "function": capability.function_name,
            "capability_risk": capability.risk,
            "risk_tier": "R4" if capability.risk == "high" else "R2",
            "resource_version": current_version,
            "submitted_resource_version": resource_version,
            "target": target_ref,
            "target_state_digest": target_digest,
            "raw_input": raw,
            "normalized_input": normalized,
            "input_digest": _sha(normalized),
            "defaults": defaults,
            "units": units,
            "issues": issues,
            "changes": changes,
            "affected_resources": resources,
        }
        preview_ref = "preview://" + _sha(payload)
        record = {**deepcopy(payload), "id": preview_ref,
                  "workspace_id": workspace_id, "actor": actor,
                  "created_at": self._ctx.clock(), "read_only": True}
        with self._ctx.transaction():
            self._ctx.repo.put(PREVIEW_KIND, workspace_id, preview_ref, record)
        return {
            "schema": VALIDATION_SCHEMA,
            "capability_id": capability.id,
            "function": capability.function_name,
            "risk_tier": payload["risk_tier"],
            "capability_risk": capability.risk,
            "resource_version": current_version,
            "submitted_resource_version": resource_version,
            "ready": ready,
            "issues": issues,
            "normalized_input": normalized,
            "defaults": defaults,
            "units": units,
            "missing_fields": sorted(missing_fields),
            "fixes": [dict(fix) for issue in issues for fix in issue.get("fixes", [])],
            "changes": changes,
            "affected_resources": resources,
            "preview_ref": preview_ref,
            "read_only": True,
        }

    def _validate_object_type_create(self, workspace_id: str, actor: str,
                                     input: Any, resource_version: str | None) -> dict:
        """Preview the documented semantic capability before its real adapter.

        The ontology is already the source of truth for names; this small
        adapter lets the validation contract identify a duplicate object type
        without mutating a draft.  It intentionally does not publish anything.
        """
        ontology = active_ontology_row(self._ctx, workspace_id)
        current_version = "sha256:" + _sha(ontology or {})
        raw = input if isinstance(input, dict) else {}
        issues: list[dict] = []
        if resource_version is not None and str(resource_version) != current_version:
            issues.append(_base_issue(
                "version_conflict", "resource_version", None,
                "ontology draft changed; refresh the preview",
                submitted=str(resource_version), current=current_version))
        name = raw.get("name")
        if name in (None, ""):
            issues.append(_base_issue("required", "input.name", "name",
                                      "input.name is required",
                                      fixes=[{"action": "fill", "field": "name"}]))
        elif not isinstance(name, str):
            issues.append(_base_issue("invalid_type", "input.name", "name",
                                      "input.name must be string"))
        else:
            names = set((ontology or {}).get("objects") or {})
            if name in names:
                issues.append(_base_issue(
                    "duplicate_object", "input.name", "name",
                    f"object type {name!r} already exists in the active draft",
                    fixes=[{"action": "set", "field": "name",
                            "label": "更换对象标识"}]))
        for key in sorted(set(raw) - {"name", "description", "properties"}):
            issues.append(_base_issue(
                "unknown_field", f"input.{key}", key,
                f"input.{key} is not a declared input",
                fixes=[{"action": "remove", "field": key}]))
        normalized = {k: deepcopy(raw[k]) for k in ("name", "description", "properties")
                      if k in raw}
        issues = sorted(issues, key=lambda row: (row.get("path") or "", row.get("code") or ""))
        payload = {"schema": PREVIEW_SCHEMA, "capability_id": "object_type.create",
                   "risk_tier": "R2", "raw_input": raw,
                   "resource_version": current_version, "normalized_input": normalized,
                   "input_digest": _sha(normalized),
                   "issues": issues}
        preview_ref = "preview://" + _sha(payload)
        record = {**deepcopy(payload), "id": preview_ref,
                  "workspace_id": workspace_id, "actor": actor,
                  "created_at": self._ctx.clock(), "read_only": True}
        with self._ctx.transaction():
            self._ctx.repo.put(PREVIEW_KIND, workspace_id, preview_ref, record)
        return {
            "schema": VALIDATION_SCHEMA, "capability_id": "object_type.create",
            "function": "object_type.create", "resource_version": current_version,
            "submitted_resource_version": resource_version,
            "risk_tier": "R2",
            "ready": not issues, "issues": issues, "normalized_input": normalized,
            "defaults": {}, "units": {}, "missing_fields": [],
            "fixes": [dict(fix) for issue in issues for fix in issue.get("fixes", [])],
            "changes": [], "affected_resources": [], "preview_ref": preview_ref,
            "read_only": True,
        }


__all__ = ["ValidateCapability", "capability_resource_version",
           "VALIDATION_SCHEMA", "PREVIEW_SCHEMA"]
