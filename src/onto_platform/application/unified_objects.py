"""Q01: one read protocol over materialized runtime and virtual query rows.

The two sources already return the same object shape.  This service adds the
missing merge step: business identity from the published ontology, explicit
read-path provenance, conflict visibility, one shared filter language and
offset pagination over the deduplicated set.
"""

from __future__ import annotations

import json
from typing import Any

from ..errors import ValidationError
from .common import ApplicationContext, published_ontology_row


_FILTER_OPS = {"eq", "ne", "gt", "gte", "lt", "lte", "in", "contains"}


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _matches(obj: dict, filters: dict) -> bool:
    props = obj.get("properties") or {}
    for key, expected in filters.items():
        name, _, op = str(key).partition("__")
        op = op or "eq"
        actual = obj.get("id") if name == "$id" else props.get(name)
        if op == "eq":
            ok = actual == expected
        elif op == "ne":
            ok = actual != expected
        elif op == "gt":
            ok = actual is not None and actual > expected
        elif op == "gte":
            ok = actual is not None and actual >= expected
        elif op == "lt":
            ok = actual is not None and actual < expected
        elif op == "lte":
            ok = actual is not None and actual <= expected
        elif op == "in":
            ok = actual in expected if isinstance(expected, (list, tuple, set)) else actual == expected
        elif op == "contains":
            ok = actual is not None and expected in actual
        else:  # validated before evaluation; keep this total
            ok = False
        if not ok:
            return False
    return True


def _identity_fields(object_spec: dict) -> list[str]:
    fields = list(object_spec.get("identity") or [])
    return fields or ["$id"]


def _identity_values(obj: dict, identity_fields: list[str]) -> tuple[list[Any], bool]:
    props = obj.get("properties") or {}
    values: list[Any] = []
    complete = True
    for field in identity_fields:
        if field == "$id":
            value = obj.get("id")
        else:
            value = props.get(field)
            # External read bindings constrain the source id_field to the
            # ontology identity.  That value becomes the virtual object's id
            # and is not repeated as a mapped property by `bind`.
            if ((value is None or value == "") and len(identity_fields) == 1
                    and (obj.get("read_only") is True
                         or obj.get("source") == "external")):
                value = obj.get("id")
        if value is None or value == "":
            complete = False
        values.append(value)
    return values, complete


def _key(values: list[Any], complete: bool, obj: dict) -> str:
    if not complete:
        return "$ref:" + str(obj.get("type")) + "/" + str(obj.get("id"))
    if len(values) == 1:
        return str(values[0])
    return _canonical(values)


class UnifiedObjectQuery:
    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def __call__(self, workspace_id: str, actor: str, object_type: str,
                 *, filters: dict | None = None, paths: list[dict] | None = None,
                 limit: int = 50, offset: int = 0) -> dict:
        ctx = self._ctx
        ctx.require(actor, workspace_id, "viewer")
        ontology = published_ontology_row(ctx, workspace_id)
        if ontology is None:
            raise ValidationError("workspace has no published ontology to query")
        object_spec = (ontology.get("objects") or {}).get(object_type)
        if not isinstance(object_spec, dict):
            raise ValidationError(f"object type {object_type!r} is not defined")
        filters = filters or {}
        if not isinstance(filters, dict):
            raise ValidationError("filters must be an object")
        if len(filters) > 32:
            raise ValidationError("too many filters")
        for key in filters:
            name, _, op = str(key).partition("__")
            if op and op not in _FILTER_OPS:
                raise ValidationError(f"unsupported filter operator {op!r}")
            if name != "$id" and name not in (object_spec.get("properties") or {}):
                raise ValidationError(f"unknown filter property {name!r}")
        if type(limit) is not int or not 0 < limit <= 500:
            raise ValidationError("limit must be between 1 and 500")
        if type(offset) is not int or offset < 0 or offset > 100000:
            raise ValidationError("offset must be between 0 and 100000")
        if paths is None:
            paths = [{"kind": "runtime"}]
        if not isinstance(paths, list) or not paths:
            raise ValidationError("paths must be a non-empty list")

        results: list[tuple[dict, list[dict], str]] = []
        path_summaries: list[dict] = []
        for index, descriptor in enumerate(paths):
            if not isinstance(descriptor, dict) or descriptor.get("kind") not in (
                    "runtime", "virtual"):
                raise ValidationError("path kind must be runtime or virtual")
            if descriptor["kind"] == "runtime":
                gateway = ctx.gateway_for(workspace_id)
                rows = [row for row in gateway.find_objects(object_type)
                        if isinstance(row, dict)]
                if ctx.security is not None:
                    rows = ctx.security.filter_objects(
                        workspace_id, actor, rows, resource_type=object_type)
                read_at = ctx.clock()
                label = "runtime"
                summary = {"index": index, "kind": "runtime", "label": label,
                           "path_id": "runtime", "status": "ok",
                           "returned": len(rows), "read_at": read_at}
            else:
                app_id, alias = descriptor.get("app_id"), descriptor.get("alias")
                if not isinstance(app_id, str) or not app_id \
                        or not isinstance(alias, str) or not alias:
                    raise ValidationError(
                        "virtual path needs app_id and alias")
                params = descriptor.get("params") or {}
                if not isinstance(params, dict):
                    raise ValidationError("virtual path params must be an object")
                from .application_usecases import RunAppQuery

                revision = descriptor.get("revision")
                if revision is not None and (not isinstance(revision, str) or not revision):
                    raise ValidationError("请提供有效的读取计划版本。")
                # Standard tasks bind a revision. A saved query must use the same
                # agent permissions and page semantics as its originating task.
                execute = RunAppQuery(ctx)
                rows, seen, cursor, pages = [], set(), None, 0
                while True:
                    result = execute(workspace_id, app_id, actor, alias, params=params, cursor=cursor,
                                     agent=revision is not None, expected_revision=revision)
                    pages += 1
                    rows.extend(result.get("objects") or [])
                    meta = result.get("meta") or {}
                    if revision is None or meta.get("complete") is True:
                        break
                    cursor = meta.get("next_cursor")
                    if (type(cursor) not in (int, str) or cursor in seen or pages >= 100
                            or any(s.get("truncated") and s.get("path") for s in meta.get("steps", []))):
                        raise ValidationError("读取计划未能完整返回对象，请缩小查询范围或调整源端分页。")
                    seen.add(cursor)
                label = f"{app_id}/{alias}"
                summary = {"index": index, "kind": "virtual", "label": label,
                           "path_id": label, "app_id": app_id, "alias": alias,
                           "status": "ok", "returned": len(rows),
                           "revision": meta.get("revision"), "pages": pages,
                           "trace_id": meta.get("trace_id"),
                           "read_at": meta.get("consistency_detail", {}).get(
                               "latest_read_at")}
            path_summaries.append(summary)
            results.append((summary, rows, str(label)))

        identity = _identity_fields(object_spec)
        identity_masked = False
        if ctx.security is not None and identity != ["$id"]:
            from ..domain.security.model import Resource

            principal = ctx.security.principal(actor, workspace_id)
            tenant = ctx.security.tenant_context(workspace_id)
            decision = ctx.security.decision_for(
                principal, tenant, "object.read",
                Resource(type=object_type, id="",
                         tenant_id=tenant.tenant_id, workspace_id=workspace_id),
                check_scope=False)
            masked = {
                spec["field"] for obligation in decision.obligations
                if obligation.kind == "field_mask"
                for spec in obligation.value.get("fields", [])
            }
            if set(identity) & masked:
                # Masked identity values may be equal for different records;
                # never merge on a value the caller cannot actually see.
                identity = ["$id"]
                identity_masked = True
        merged: dict[str, dict] = {}
        raw_returned = 0
        for summary, rows, label in results:
            raw_returned += len(rows)
            for obj in rows:
                if obj.get("type") != object_type:
                    raise ValidationError(
                        f"read path {label} returned another object type")
                values, complete = _identity_values(obj, identity)
                if complete:
                    normalized = dict(obj.get("properties") or {})
                    for field, value in zip(identity, values):
                        if field != "$id" and normalized.get(field) in (None, ""):
                            normalized[field] = value
                    obj = {**obj, "properties": normalized}
                key = _key(values, complete, obj)
                path_info = {"path_id": summary["path_id"], "kind": summary["kind"],
                             "label": label, "index": summary["index"],
                             "object_id": obj.get("id")}
                record = merged.get(key)
                if record is None:
                    record = {
                        "object": obj,
                        "business_key": key,
                        "business_key_complete": complete,
                        "identity_values": dict(zip(identity, values)),
                        "paths": [path_info],
                        "selection": {
                            "path_id": summary["path_id"],
                            "path_order": summary["index"],
                            "reason": "only_read_path",
                        },
                        "conflicts": [],
                    }
                    merged[key] = record
                    continue
                chosen = record["object"]
                chosen_props = chosen.get("properties") or {}
                other_props = obj.get("properties") or {}
                fields = sorted(
                    field for field in set(chosen_props) | set(other_props)
                    if chosen_props.get(field) != other_props.get(field))
                record["paths"].append(path_info)
                if fields:
                    record["conflicts"].append({
                        "path_id": summary["path_id"], "label": label,
                        "fields": fields,
                        "object": obj,
                    })
                    record["selection"]["reason"] = (
                        "preferred_path_with_conflict")
                else:
                    record["selection"]["reason"] = "preferred_path_same_identity"

        rows = [record for record in merged.values()
                if _matches(record["object"], filters)]
        rows.sort(key=lambda item: (str(item["business_key"]),
                                    str(item["object"].get("type")),
                                    str(item["object"].get("id"))))
        total = len(rows)
        page = rows[offset:offset + limit]
        duplicate_groups = sum(1 for row in rows if len(row["paths"]) > 1)
        conflict_count = sum(1 for row in rows if row["conflicts"])
        return {
            "object_type": object_type,
            "identity": identity,
            "identity_source": ("ontology" if identity != ["$id"]
                                else "runtime_id"),
            "identity_masked_fallback": identity_masked,
            "preference": "caller_path_order",
            "read_paths": path_summaries,
            "raw_returned": raw_returned,
            "total": total,
            "returned": len(page),
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(page) < total,
            "next_offset": offset + len(page) if offset + len(page) < total else None,
            "duplicate_groups": duplicate_groups,
            "merged_duplicates": sum(len(row["paths"]) - 1 for row in rows),
            "conflict_count": conflict_count,
            "records": page,
        }
