"""Data profile checks, key candidates and standard coverage (M04.2)."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from typing import Any

from ..errors import NotFoundError, ValidationError
from .common import ApplicationContext

PROFILE_SCHEMA = "onto.data-profile/1"
SNAPSHOT_KIND = "source_snapshot"
REPORT_KIND = "profile_report"
STANDARD_KIND = "data_standard"
_TIME_NAMES = ("time", "date", "timestamp", "created", "updated", "modified")
BUILTIN_STANDARDS = {
    "generic": {"id": "generic", "name": "通用画像", "not_null": [], "unique": [],
                "enums": {}, "units": {}, "time_fields": []},
    "default": {"id": "default", "name": "通用画像", "not_null": [], "unique": [],
                "enums": {}, "units": {}, "time_fields": []},
    "generic.v1": {"id": "generic", "name": "通用画像", "not_null": [], "unique": [],
                   "enums": {}, "units": {}, "time_fields": []},
}


def profile_contract() -> dict:
    return {
        "schema": PROFILE_SCHEMA,
        "check": "profile.check(snapshot_ref, key_fields[], standard_ref) -> violations[], coverage",
        "metrics": ["null_counts", "distinct_counts", "uniqueness/key_check",
                    "enums", "units", "time_distribution"],
        "key_fields": "string[] or list of fields; single or composite business key",
        "full_scope": "only complete (non-truncated) coverage may confirm uniqueness; "
                      "sample-only results have requires_full_check",
        "standards": "generic/default built-ins plus register_standard; rules not_null/unique/enums/units/time_fields",
        "violations": "field-level violations with fix suggestions",
        "reports": "persisted profile_report with previous_report_ref, before/after kept",
        "permission": "viewer checks; editor registers standards",
        "errors": ["validation", "not_found", "access_denied"],
    }


def _digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _norm_key_fields(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or any(not isinstance(x, str) or not x for x in raw):
        raise ValidationError("key_fields must be a list of field names")
    return list(dict.fromkeys(raw))


def _norm_rules(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ValidationError("standard rules must be an object")
    allowed = {"id", "name", "not_null", "unique", "enums", "units", "time_fields"}
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ValidationError(f"unknown standard rules: {unknown}")
    unique = raw.get("unique") or []
    if isinstance(unique, (str, list)) and (not unique or isinstance(unique, str)
                                             or all(isinstance(x, str) for x in unique)):
        unique = [unique] if unique else []
    normalized_unique = []
    for item in unique:
        if isinstance(item, str):
            normalized_unique.append([item])
        elif isinstance(item, list) and item and all(isinstance(x, str) for x in item):
            normalized_unique.append(list(dict.fromkeys(item)))
        else:
            raise ValidationError("standard.unique must contain field lists")
    units = raw.get("units") or {}
    enums = raw.get("enums") or {}
    if not isinstance(units, dict) or not isinstance(enums, dict):
        raise ValidationError("standard units/enums must be objects")
    return {"id": raw.get("id"), "name": raw.get("name") or raw.get("id") or "标准",
            "not_null": [str(x) for x in (raw.get("not_null") or [])],
            "unique": normalized_unique,
            "enums": {str(k): list(v) for k, v in enums.items()},
            "units": {str(k): str(v) for k, v in units.items()},
            "time_fields": [str(x) for x in (raw.get("time_fields") or [])]}


def _full_scope(asset: dict) -> tuple[bool, int, int | None]:
    sample = asset.get("sample") or []
    total = asset.get("total_count", asset.get("row_count"))
    if type(total) is not int or total < 0 or asset.get("total_verified") is not True:
        total = None
    full = (not asset.get("truncated") and asset.get("read_status") == "readable"
            and bool(sample) and total == len(sample))
    return full, len(sample), total


class DataProfile:
    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return profile_contract()

    def register_standard(self, workspace_id: str, actor: str, standard_id: str,
                          rules: dict) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not standard_id or not isinstance(standard_id, str):
            raise ValidationError("standard_id is required")
        normalized = _norm_rules({**rules, "id": standard_id,
                                  "name": rules.get("name") or standard_id})
        with self._ctx.transaction():
            self._ctx.repo.put(STANDARD_KIND, workspace_id, standard_id, normalized)
            self._ctx.audit_event(actor, workspace_id, "profile.standard_registered",
                                  standard_id, {"not_null": len(normalized["not_null"]),
                                                "unique": len(normalized["unique"])})
        return normalized

    def list_standards(self, workspace_id: str, actor: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = {k: deepcopy(v) for k, v in BUILTIN_STANDARDS.items()}
        for row in self._ctx.repo.list(STANDARD_KIND, workspace_id):
            rows[str(row.get("id"))] = deepcopy(row)
        return list(rows.values())

    def _standard(self, workspace_id: str, standard_ref: Any) -> dict:
        if standard_ref is None:
            return deepcopy(BUILTIN_STANDARDS["generic"])
        if isinstance(standard_ref, dict):
            return _norm_rules(standard_ref)
        if standard_ref in BUILTIN_STANDARDS:
            return deepcopy(BUILTIN_STANDARDS[standard_ref])
        row = self._ctx.repo.get(STANDARD_KIND, workspace_id, str(standard_ref))
        if row is None:
            raise NotFoundError(f"data standard not found: {standard_ref!r}")
        return deepcopy(row)

    @staticmethod
    def _value_key(row: dict, fields: list[str]) -> str:
        return json.dumps([row.get(field) for field in fields], sort_keys=True,
                          ensure_ascii=False, default=str)

    def _key_check(self, asset: dict, fields: list[str]) -> dict:
        sample = asset.get("sample") or []
        full, sample_n, total_n = _full_scope(asset)
        columns = {str(col.get("name")) for col in (asset.get("columns") or [])}
        present = set(columns)
        for row in sample[:1]:
            present.update(str(key) for key in row)
        missing = [field for field in fields if field not in present]
        if missing:
            return {"asset": asset.get("name"), "fields": fields, "status": "missing_fields",
                    "missing_fields": missing, "sample_size": sample_n, "total_rows": total_n,
                    "full_scope": full, "requires_full_check": True,
                    "duplicate_count": 0, "duplicates": []}
        counts = Counter(self._value_key(row, fields) for row in sample)
        duplicates = []
        for key, count in counts.items():
            if count > 1:
                values = json.loads(key)
                duplicates.append({"values": dict(zip(fields, values)), "count": count})
        status = "blocked" if duplicates else (
            "confirmed" if full else "needs_full_check")
        suggested_add = None
        if duplicates and len(fields) == 1:
            field = fields[0]
            for other in sorted(columns):
                if other in fields:
                    continue
                other_type = next((str(col.get("type") or "").lower()
                                   for col in (asset.get("columns") or [])
                                   if col.get("name") == other), "")
                if any(part in other_type for part in (
                        "int", "number", "float", "real", "double", "decimal", "numeric")):
                    # Prefer a categorical companion to a measure for a
                    # suggested composite key.
                    continue
                combo = fields + [other]
                c = Counter(self._value_key(row, combo) for row in sample)
                if c and all(n == 1 for n in c.values()):
                    suggested_add = combo
                    break
        return {"asset": asset.get("name"), "fields": fields, "status": status,
                "sample_size": sample_n, "total_rows": total_n,
                "full_scope": full, "requires_full_check": not full,
                "duplicate_count": len(duplicates), "duplicates": duplicates[:20],
                "suggested_add_field": suggested_add}

    @staticmethod
    def _time_stats(columns: list[dict], sample: list[dict], standard: dict) -> tuple[dict, list[dict]]:
        explicit = set(standard.get("time_fields") or [])
        candidates = []
        for col in columns:
            name = str(col.get("name") or "")
            ctype = str(col.get("type") or "").lower()
            if name in explicit or any(part in name.lower() for part in _TIME_NAMES) or \
                    any(part in ctype for part in ("date", "time")):
                candidates.append(name)
        result: dict[str, dict] = {}
        violations: list[dict] = []
        for name in candidates:
            values = [row.get(name) for row in sample if row.get(name) not in (None, "")]
            parsed = []
            invalid = 0
            for value in values:
                text = str(value).replace("Z", "+00:00")
                try:
                    parsed.append(datetime.fromisoformat(text))
                except ValueError:
                    invalid += 1
            result[name] = {
                "count": len(values), "parsed": len(parsed), "invalid": invalid,
                "min": min(parsed).isoformat() if parsed else None,
                "max": max(parsed).isoformat() if parsed else None,
                "format": "ISO 8601",
            }
            if invalid:
                violations.append({
                    "code": "invalid_time", "severity": "error",
                    "asset": None, "field": name, "fields": [name],
                    "message": f"{name}: {invalid} value(s) are not ISO 8601",
                    "fix": {"action": "normalize_time", "field": name,
                            "format": "ISO 8601", "suggestion": "解析后统一为 ISO 8601 再重验"},
                })
        return result, violations

    def check(self, workspace_id: str, actor: str, snapshot_ref: str,
              key_fields: Any = None, standard_ref: Any = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        snapshot = self._ctx.repo.get(SNAPSHOT_KIND, workspace_id, str(snapshot_ref))
        if snapshot is None:
            raise NotFoundError(f"discovery snapshot not found: {snapshot_ref!r}")
        fields = _norm_key_fields(key_fields)
        standard = self._standard(workspace_id, standard_ref)
        assets = snapshot.get("assets") or []
        violations: list[dict] = []
        profiles: dict[str, dict] = {}
        key_checks: dict[str, dict] = {}
        key_candidates: dict[str, list[dict]] = {}
        sample_rows = total_rows = columns_checked = 0
        known_total = bool(assets) and not any(snapshot.get(k) for k in (
            "denied_count", "timeout_count", "read_failed_count"))
        all_full = known_total
        for asset in assets:
            name = str(asset.get("name") or "")
            sample = asset.get("sample") or []
            columns = asset.get("columns") or []
            column_names = [str(col.get("name")) for col in columns]
            full, sample_n, total_n = _full_scope(asset)
            all_full = all_full and full
            sample_rows += sample_n
            known_total = known_total and total_n is not None
            total_rows += total_n or 0
            columns_checked += len(column_names)
            null_counts = {col: sum(1 for row in sample if row.get(col) in (None, ""))
                           for col in column_names}
            distinct_counts = {col: len({json.dumps(row.get(col), sort_keys=True,
                                                    ensure_ascii=False, default=str)
                                          for row in sample}) for col in column_names}
            enum_values = {col: sorted({row.get(col) for row in sample
                                        if row.get(col) is not None}, key=str)[:50]
                           for col in column_names if len(sample) <= 100}
            times, time_violations = self._time_stats(columns, sample, standard)
            # Key candidates: non-null unique columns, flagged blocked when they repeat.
            candidates = []
            rejected = []
            for col in column_names:
                counts = Counter(self._value_key(row, [col]) for row in sample)
                if sample and null_counts.get(col, 0) == 0 and len(counts) == len(sample):
                    candidates.append({"fields": [col], "status": "confirmed" if full else "needs_full_check",
                                       "sample_size": sample_n, "total_rows": total_n,
                                       "requires_full_check": not full})
                elif any(n > 1 for n in counts.values()):
                    rejected.append({"fields": [col], "status": "blocked",
                                     "max_duplicates": max(counts.values())})
            key_candidates[name] = candidates
            if fields:
                check = self._key_check(asset, fields)
                key_checks[name] = check
                if check["status"] == "blocked":
                    for dup in check.get("duplicates") or []:
                        fix = {"action": "choose_other_key" if not check.get(
                            "suggested_add_field") else "add_key_field",
                            "fields": check["fields"], "suggestion": "唯一性阻塞，禁止确认该键"}
                        if check.get("suggested_add_field"):
                            fix["suggested_key_fields"] = check["suggested_add_field"]
                        violations.append({
                            "code": "duplicate_key", "severity": "error", "asset": name,
                            "fields": check["fields"], "key": dup["values"],
                            "count": dup["count"], "message":
                                f"{name}: 键 {check['fields']} 在样本中重复 {dup['count']} 次",
                            "fix": fix,
                        })
                elif check["status"] == "needs_full_check":
                    violations.append({
                        "code": "sample_only", "severity": "warning", "asset": name,
                        "fields": fields, "message": "抽样范围内未发现重复，但仅全范围检查可证明唯一性",
                        "requires_full_check": True,
                        "fix": {"action": "rerun_full_scan", "fields": fields,
                                "suggestion": "对全量数据重验后再确认主键"},
                    })
                elif check["status"] == "missing_fields":
                    for missing_field in check.get("missing_fields") or []:
                        violations.append({
                            "code": "missing_key_field", "severity": "error", "asset": name,
                            "field": missing_field, "fields": check["fields"],
                            "message": f"{name}: 缺少键字段 {missing_field}",
                            "fix": {"action": "add_key_field", "field": missing_field,
                                    "suggestion": "补充字段或选择可用联合键后重验"},
                        })
            # Standard rules.
            for field in standard.get("not_null") or []:
                if field not in column_names:
                    violations.append({
                        "code": "standard_missing_field", "severity": "error",
                        "asset": name, "field": field, "fields": [field],
                        "message": f"{name}: 标准要求字段 {field} 不存在",
                        "fix": {"action": "add_field", "field": field,
                                "suggestion": "补充字段映射后重验"}})
                elif null_counts.get(field, 0):
                    violations.append({
                        "code": "not_null", "severity": "error", "asset": name,
                        "field": field, "fields": [field], "count": null_counts[field],
                        "message": f"{name}.{field}: {null_counts[field]} 个空值",
                        "fix": {"action": "fill_or_clean", "field": field,
                                "suggestion": "补齐空值或增加默认值并重验"}})
            for unique_spec in standard.get("unique") or []:
                if unique_spec == fields:
                    continue
                check = self._key_check(asset, unique_spec)
                if check["status"] == "blocked":
                    violations.append({
                        "code": "standard_duplicate_key", "severity": "error",
                        "asset": name, "fields": unique_spec,
                        "duplicate_count": check["duplicate_count"],
                        "message": f"{name}: 标准唯一键 {unique_spec} 在样本中重复",
                        "fix": {"action": "deduplicate", "fields": unique_spec,
                                "suggestion": "清洗重复值后重验"}})
                elif check["status"] == "needs_full_check":
                    violations.append({
                        "code": "standard_unique_unconfirmed", "severity": "warning",
                        "asset": name, "fields": unique_spec,
                        "message": f"{name}: 标准唯一键 {unique_spec} 仅抽样验证",
                        "requires_full_check": True,
                        "fix": {"action": "rerun_full_scan", "fields": unique_spec,
                                "suggestion": "全量重验唯一性"}})
            for field, allowed in (standard.get("enums") or {}).items():
                observed = [row.get(field) for row in sample
                            if row.get(field) not in (None, "")]
                bad = sorted({str(v) for v in observed if v not in allowed})
                if bad:
                    violations.append({
                        "code": "enum_invalid", "severity": "error", "asset": name,
                        "field": field, "fields": [field], "values": bad[:20],
                        "message": f"{name}.{field}: {len(bad)} 个值不在标准枚举中",
                        "fix": {"action": "normalize_enum", "field": field,
                                "allowed_values": list(allowed),
                                "suggestion": "映射到标准枚举或补充标准后重验"}})
            units = {}
            for field, expected_unit in (standard.get("units") or {}).items():
                col = next((c for c in columns if c.get("name") == field), None)
                observed = col.get("unit") if col else None
                status = "unverified"
                units[field] = {"expected": expected_unit, "observed": observed,
                                "status": status}
                violations.append({
                    "code": "unit_unverified", "severity": "warning", "asset": name,
                    "field": field, "fields": [field], "expected": expected_unit,
                    "message": f"{name}.{field}: 快照未声明单位 {expected_unit}，待确认",
                    "fix": {"action": "declare_unit", "field": field,
                            "unit": expected_unit, "suggestion": "确认单位并补充到标准/映射"}})
            for item in time_violations:
                violations.append({**item, "asset": name})
            profiles[name] = {
                "asset": name, "sample_size": sample_n, "total_rows": total_n,
                "full_scope": full, "sample_limit": asset.get("sample_limit"),
                "null_counts": null_counts, "distinct_counts": distinct_counts,
                "enums": enum_values, "units": units, "time_distribution": times,
                "key_check": key_checks.get(name), "key_candidates": candidates,
                "rejected_key_candidates": rejected,
                "read_status": asset.get("read_status"),
            }
        coverage = {
            "assets": [str(asset.get("name")) for asset in assets],
            "assets_checked": len(assets), "columns_checked": columns_checked,
            "sample_rows": sample_rows, "total_rows": total_rows if known_total else None,
            "full_scope": all_full, "scope": "full" if all_full else "sample",
            "confirmation": "confirmed" if all_full else "pending_full_check",
            "percent": round(100 * sample_rows / total_rows, 2) if known_total and total_rows else None,
        }
        report_id = "profile_report_" + _digest({
            "snapshot_ref": snapshot_ref, "key_fields": fields,
            "standard_ref": standard_ref if isinstance(standard_ref, (str, type(None))) else "inline",
            "standard": standard, "violations": violations, "coverage": coverage,
        })[:16]
        previous = None
        for row in self._ctx.repo.list(REPORT_KIND, workspace_id):
            if row.get("snapshot_ref") == snapshot_ref and row.get("report_ref") != report_id:
                if previous is None or str(row.get("created_at") or "") >= str(
                        previous.get("created_at") or ""):
                    previous = row
        report = {
            "id": report_id, "report_ref": report_id, "schema": PROFILE_SCHEMA,
            "workspace_id": workspace_id, "snapshot_ref": snapshot_ref,
            "connection_ref": snapshot.get("connection_ref"), "actor": actor,
            "key_fields": fields, "standard_ref": standard_ref,
            "standard": standard, "violations": violations, "coverage": coverage,
            "profiles": profiles, "key_checks": key_checks,
            "key_candidates": key_candidates,
            "previous_report_ref": previous.get("report_ref") if previous else None,
            "created_at": self._ctx.clock(),
        }
        with self._ctx.transaction():
            self._ctx.repo.put(REPORT_KIND, workspace_id, report_id, report)
            self._ctx.audit_event(actor, workspace_id, "profile.checked", report_id,
                                  {"snapshot_ref": snapshot_ref,
                                   "key_fields": fields, "violations": len(violations),
                                   "full_scope": all_full})
        return report

    def reports(self, workspace_id: str, actor: str,
                snapshot_ref: str | None = None) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = [row for row in self._ctx.repo.list(REPORT_KIND, workspace_id)
                if snapshot_ref is None or row.get("snapshot_ref") == snapshot_ref]
        return sorted(rows, key=lambda row: str(row.get("created_at") or ""))


__all__ = ["DataProfile", "profile_contract", "PROFILE_SCHEMA", "REPORT_KIND",
           "STANDARD_KIND", "BUILTIN_STANDARDS"]
