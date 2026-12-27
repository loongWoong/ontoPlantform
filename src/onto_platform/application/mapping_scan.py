"""Single pass mapping checks. Retain at most five examples per field.

A snapshot is evidence only for its visible sample. A full scan is requested
explicitly by an editor, reads the source in place, and reports a digest so
confirmation can detect a change even outside the sample.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import sqlite3

from ..errors import ConcurrencyConflictError, ValidationError
from .source_discovery import _mask_row, _quote_ident, sensitive_field


def _sqlite(source):
    path = Path(str((source.get("config") or {}).get("path") or ""))
    if not path.is_file():
        raise ValidationError("无法读取已配置的 SQLite 数据库。")
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("BEGIN")
    return connection


def asset_options(source):
    """Return column names only. Do not fetch a network source while filling the form."""
    if source["kind"] != "sqlite":
        options = []
        for name, asset in (source.get("assets") or {}).items():
            rows = (asset.get("config") or {}).get("rows") or []
            cols = list(dict.fromkeys(k for row in rows[:100] if isinstance(row, dict) for k in row))
            options.append({"id": name, "label": name, "columns": cols})
        return options
    db = _sqlite(source)
    try:
        names = db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                           "AND name NOT LIKE 'sqlite_%' ORDER BY name")
        return [{"id": name, "label": name,
                 "columns": [col["name"] for col in db.execute(f"PRAGMA table_info({_quote_ident(name)})")]}
                for name, in names]
    finally:
        db.close()


def _source_rows(source, asset):
    name = asset["name"]
    if source["kind"] == "sqlite":
        db = _sqlite(source)
        try:
            cur = db.execute(f"SELECT * FROM {_quote_ident(name)}")
            if [c[0] for c in cur.description] != [c["name"] for c in asset["columns"]]:
                raise ConcurrencyConflictError("表结构已变，请重新发现数据源。")
            for row in cur:
                yield dict(row)
        except sqlite3.Error:
            raise ValidationError("读取 SQLite 数据失败，请检查连接和表结构。") from None
        finally:
            db.close()
    elif source["kind"] == "static":
        config = ((source.get("assets") or {}).get(name) or {}).get("config") or {}
        if not isinstance(config.get("rows"), list):
            raise ValidationError("静态数据表已变化，请重新发现数据源。")
        yield from config["rows"]
    else:
        raise ValidationError("该连接器未提供可核验的全表读取方式。")


def _matches(value, prop, matches_type):
    if value is None:
        return not prop.get("required")
    if isinstance(value, float) and not math.isfinite(value):
        return False
    if not matches_type(value, prop.get("type", "")):
        return False
    if prop.get("type") == "datetime":
        try:
            datetime.fromisoformat(value)
        except ValueError:
            return False
    return True


def _convert(service, field, prop, raw):
    after = None
    try:
        if raw is not None and raw != "":
            after = service._transform(raw, field["transform"])
        if after is None or after == "":
            policy = field["null_policy"]
            after = deepcopy(field.get("default")) if policy == "default" else None
            if policy == "error" or ((policy == "default" or prop.get("required")) and after in (None, "")):
                return None, "null_value"
        if not _matches(after, prop, service._matches_type):
            return None, "type_mismatch"
        if after is not None and (
            (prop.get("enum") and after not in prop["enum"])
            or (prop.get("minimum") is not None and after < prop["minimum"])
            or (prop.get("maximum") is not None and after > prop["maximum"])
        ):
            return None, "constraint_violation"
        return after, "ok"
    except (ValueError, TypeError, OverflowError):
        return None, "transform_error"


_ERRORS = {
    "null_value": "空值不符合目标属性或空值策略。",
    "transform_error": "源值转换失败。",
    "type_mismatch": "转换结果与目标类型不一致。",
    "constraint_violation": "转换结果超出枚举或范围。",
    "invalid_key": "主键必须为非空标量。",
    "masked_value": "脱敏样本不能用于验证转换，请在源端校验。",
    "unique_violation": "属性值违反唯一性约束。",
}


def scan(service, snapshot, asset, spec, props, keys, blockers, *, full=False):
    fields, sample = spec.get("fields") or [], asset.get("sample") or []
    total = asset.get("total_count", asset.get("row_count"))
    readable = asset.get("read_status") == "readable"
    known_source = snapshot.get("kind") in ("static", "sqlite")
    if not known_source or asset.get("total_verified") is False:
        total = None
    direct = full and known_source and readable
    if direct:
        source = service._ctx.must_get("datasource", snapshot["workspace_id"], snapshot["connection_ref"])
        if source["kind"] != snapshot["kind"]:
            raise ConcurrencyConflictError("数据源类型已变化，请重新发现。")
        rows = _source_rows(source, asset)
    else:
        rows = iter(sample)
    report = [{**deepcopy(f), "samples": [], "errors": 0, "first_error": None} for f in fields]
    by_source = {f["source_field"]: f["target_property"] for f in fields}
    targets = {f["target_property"] for f in fields}
    normalized_keys = [k if k in targets else by_source.get(k, k) for k in keys]
    if not keys or len(set(normalized_keys)) != len(keys):
        blockers.append({"code": "invalid_key_fields", "severity": "error", "message": "请指定互不重复的主键字段。"})
    key_counts, problems, unique = Counter(), {}, {}
    masked = {f["target_property"] for f in fields if sensitive_field(f["source_field"])}
    digest = hashlib.sha256()
    checked = 0

    def error(code, name, index):
        issue = problems.setdefault((code, name), {"code": code, "severity": "error", "field": name,
                                    "index": index, "count": 0, "message": _ERRORS[code]})
        issue["count"] += 1

    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValidationError("数据表包含格式错误的记录。")
        if direct and index < len(sample) and _mask_row(row) != sample[index]:
            raise ConcurrencyConflictError("样本已变，请重新发现数据源。")
        checked += 1
        values = {}
        for f in report:
            target, raw = f["target_property"], row.get(f["source_field"])
            prop = props.get(target) or {}
            hidden = target in masked
            if hidden and not direct and raw == "***":
                value, code = None, "masked_value"
            else:
                value, code = _convert(service, f, prop, raw)
            if code == "ok" and value is not None and prop.get("unique"):
                seen = unique.setdefault(target, set())
                key = json.dumps(value, sort_keys=True, default=str)
                if key in seen:
                    code = "unique_violation"
                seen.add(key)
            if code != "ok":
                error(code, target, index)
                if not f["errors"]:
                    f["first_error"] = {"index": index, "code": code}
                f["errors"] += 1
            if index < 5:
                f["samples"].append({"index": index, "before": "***" if hidden else raw,
                                     "after": "***" if hidden else value,
                                     "status": "null_error" if code == "null_value" else code})
            values[target] = value
        digest.update(json.dumps(values, sort_keys=True, default=str, ensure_ascii=False).encode("utf-8"))
        if normalized_keys and all(k in targets for k in normalized_keys):
            key = tuple(values[k] for k in normalized_keys)
            if any(v is None or isinstance(v, (dict, list)) or isinstance(v, str) and not v.strip() for v in key):
                error("invalid_key", ",".join(keys), index)
            else:
                key_counts[key] += 1
    blockers.extend(problems.values())
    duplicates = []
    for key, count in key_counts.items():
        if count > 1:
            duplicates.append({"values": {name: "***" if target in masked else value
                                          for name, target, value in zip(keys, normalized_keys, key)},
                               "count": count})
            if len(duplicates) == 20:
                break
    if duplicates:
        blockers.append({"code": "duplicate_key", "severity": "error", "key_fields": keys,
                         "duplicates": duplicates,
                         "fix": {"action": "choose_composite_key", "suggestion": "补充站点等字段组成联合键后确认重验"},
                         "message": "转换后的主键值重复。"})
    if direct and total != checked:
        raise ConcurrencyConflictError("数据行数已变，请重新发现。")
    complete = bool(readable and type(total) is int and checked == total and checked
                    and (direct or not asset.get("truncated")) and not any(k[0] == "masked_value" for k in problems))
    if not complete:
        blockers.append({"code": "incomplete_scope", "severity": "error",
                         "message": "数据为空、不可读或只完成样本验证，无法确认全部记录。"})
    return report, {"sample_rows": len(sample), "checked_rows": checked, "total_rows": total,
                    "asset": asset.get("name"), "sample_limit": asset.get("sample_limit"),
                    "mode": "source" if direct else "snapshot", "full_scope": complete,
                    "data_digest": digest.hexdigest()}

