"""Typed object-set queries, stable cursors and dynamic/frozen sets (M06.1)."""

from __future__ import annotations

import base64
from copy import deepcopy
from functools import reduce
import hashlib
import json
from operator import itemgetter

from ..errors import AccessDeniedError, ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext, published_ontology_row

OBJECT_QUERY_SCHEMA = "onto.object-query/1"
EVIDENCE_KIND = "object_query_evidence"
SET_KIND = "object_set"
_FILTER_OPS = {"eq", "ne", "gt", "gte", "lt", "lte", "in", "contains",
               "exists", "is_null", "starts_with", "between"}


def object_query_contract() -> dict:
    return {
        "schema": OBJECT_QUERY_SCHEMA,
        "query": "objects.query(type_ref, predicate, sort, cursor) -> rows[], next_cursor, evidence_ref",
        "predicate": "typed AND/OR/NOT leaves or legacy flat field__op operators",
        "binding": "cursor binds query digest, ontology version, snapshot digest and actor/masked scope",
        "sort": "field / -field or [{field,order}]; business key and object id always appended",
        "merge": "delegates to UnifiedObjectQuery: runtime+virtual merge by ontology identity and explicit conflicts",
        "security": "masked fields are rejected for filtering/sorting and never used for inference",
        "sets": "dynamic conditions vs frozen snapshot membership are distinct records",
        "permission": "viewer query/read; editor save set",
        "errors": ["validation", "access_denied", "conflict", "not_found"],
    }


def _digest(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _encode_cursor(value: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(value, ensure_ascii=False,
        sort_keys=True, default=str).encode("utf-8")).decode("ascii").rstrip("=")


def _decode_cursor(text: str) -> dict:
    try:
        padding = "=" * (-len(text) % 4)
        return json.loads(base64.urlsafe_b64decode((text + padding).encode()).decode("utf-8"))
    except Exception:
        raise ValidationError("invalid query cursor") from None


def _type_ok(value, kind: str) -> bool:
    if kind in ("string", "datetime"):
        return isinstance(value, str)
    if kind == "integer":
        return type(value) is int
    if kind == "number":
        return type(value) in (int, float)
    if kind == "boolean":
        return type(value) is bool
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    return True


class ObjectSetService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return object_query_contract()

    def _ontology(self, workspace_id: str) -> dict:
        row = published_ontology_row(self._ctx, workspace_id)
        if row is None:
            raise ValidationError("workspace has no published ontology to query")
        return row

    def _masked_fields(self, workspace_id: str, actor: str, object_type: str) -> set[str]:
        security = self._ctx.security
        if security is None:
            return set()
        try:
            from ..domain.security.model import Resource
            principal = security.principal(actor, workspace_id)
            tenant = security.tenant_context(workspace_id)
            decision = security.decision_for(
                principal, tenant, "object.read",
                Resource(type=object_type, id="", tenant_id=tenant.tenant_id,
                         workspace_id=workspace_id), check_scope=False)
            return {spec["field"] for obligation in decision.obligations
                    if obligation.kind == "field_mask"
                    for spec in obligation.value.get("fields", [])}
        except Exception:
            raise

    def _normalize_predicate(self, predicate, object_spec: dict,
                             masked: set[str], field_alias: str = "field") -> dict:
        props = object_spec.get("properties") or {}

        def validate_field(field):
            if not isinstance(field, str) or not field:
                raise ValidationError("predicate field must be a non-empty string")
            if field in masked:
                raise AccessDeniedError(
                    f"field {field!r} is masked and cannot be used to filter or infer")
            if field != "$id" and field not in props:
                raise ValidationError(f"unknown predicate property {field!r}")
            return field

        def value_ok(field, value, op):
            if op in ("exists", "is_null"):
                return
            kind = "string" if field == "$id" else str((props.get(field) or {}).get("type") or "string")
            if op == "in":
                if not isinstance(value, list):
                    raise ValidationError("in predicate requires an array value")
                if not all(_type_ok(item, kind) for item in value):
                    raise ValidationError(f"in predicate value type does not match {field!r}")
            elif op == "between":
                if not isinstance(value, list) or len(value) != 2 \
                        or not all(_type_ok(item, kind) for item in value):
                    raise ValidationError("between predicate requires two typed values")
            elif op in ("contains", "starts_with"):
                if not isinstance(value, str):
                    raise ValidationError(f"{op} predicate requires a string value")
            elif not _type_ok(value, kind):
                raise ValidationError(f"predicate value type does not match {field!r}")

        def norm(node):
            if node is None:
                return {"op": "all", "children": []}
            if not isinstance(node, dict):
                raise ValidationError("predicate must be an object")
            op = str(node.get("op") or "").lower()
            if op in ("and", "all", "or", "any"):
                children = node.get("children")
                if children is None and op in ("and", "or"):
                    children = [node.get("left"), node.get("right")]
                if not isinstance(children, list) or not children:
                    raise ValidationError("and/or predicate needs children")
                return {"op": "and" if op in ("and", "all") else "or",
                        "children": [norm(child) for child in children]}
            if op == "not":
                child = node.get("child", node.get("predicate"))
                if child is None:
                    raise ValidationError("not predicate needs a child")
                return {"op": "not", "child": norm(child)}
            if not op:
                # Legacy flat form {field: value} or {field__op: value}.
                parts = []
                for key, value in node.items():
                    name, sep, suffix = str(key).partition("__")
                    leaf_op = suffix if sep else "eq"
                    if leaf_op not in _FILTER_OPS:
                        raise ValidationError(f"unsupported predicate operator {leaf_op!r}")
                    field = validate_field(name)
                    value_ok(field, value, leaf_op)
                    parts.append({"op": leaf_op, "field": field, "value": value})
                return {"op": "and", "children": parts}
            field = str(node.get("field") or node.get("property") or "")
            if op in _FILTER_OPS:
                field = validate_field(field)
                if op in ("exists", "is_null"):
                    value = bool(node.get("value", True))
                else:
                    if "value" not in node:
                        raise ValidationError(f"predicate operator {op!r} requires value")
                    value = node.get("value")
                    value_ok(field, value, op)
                return {"op": op, "field": field, "value": value}
            raise ValidationError(f"unsupported predicate operator {op!r}")

        return norm(predicate)

    @staticmethod
    def _matches_leaf(obj: dict, leaf: dict) -> bool:
        field, op, expected = leaf["field"], leaf["op"], leaf.get("value")
        props = obj.get("properties") or {}
        actual = obj.get("id") if field == "$id" else props.get(field)
        if op == "eq":
            return actual == expected
        if op == "ne":
            return actual != expected
        if op == "gt":
            return actual is not None and actual > expected
        if op == "gte":
            return actual is not None and actual >= expected
        if op == "lt":
            return actual is not None and actual < expected
        if op == "lte":
            return actual is not None and actual <= expected
        if op == "in":
            return actual in expected
        if op == "contains":
            try:
                return actual is not None and expected in actual
            except TypeError:
                return False
        if op == "exists":
            return (actual is not None) == bool(expected)
        if op == "is_null":
            return (actual is None) == bool(expected)
        if op == "starts_with":
            return isinstance(actual, str) and actual.startswith(expected)
        if op == "between":
            return actual is not None and expected[0] <= actual <= expected[1]
        return False

    def _matches(self, node: dict, obj: dict) -> bool:
        op = node["op"]
        if op == "all":
            return True
        if op == "and":
            return all(self._matches(child, obj) for child in node["children"])
        if op == "or":
            return any(self._matches(child, obj) for child in node["children"])
        if op == "not":
            return not self._matches(node["child"], obj)
        return self._matches_leaf(obj, node)

    def _all_records(self, workspace_id: str, actor: str, object_type: str,
                     paths) -> list[dict]:
        rows, offset = [], 0
        while True:
            result = self._platform.unified_objects(
                workspace_id, actor, object_type, paths=paths, limit=500, offset=offset)
            rows.extend(result.get("records") or [])
            if not result.get("has_more"):
                return rows
            next_offset = result.get("next_offset")
            if not isinstance(next_offset, int) or next_offset <= offset:
                raise ValidationError("unified query returned a non-advancing cursor")
            offset = next_offset

    def _normalize_sort(self, sort, object_spec: dict, masked: set[str]) -> list[dict]:
        props = object_spec.get("properties") or {}
        if sort is None:
            return []
        if isinstance(sort, str):
            items = [part.strip() for part in sort.split(",") if part.strip()]
            sort = [{"field": item[1:], "order": "desc"} if item.startswith("-")
                    else {"field": item, "order": "asc"} for item in items]
        if isinstance(sort, dict):
            sort = [sort]
        if not isinstance(sort, list):
            raise ValidationError("sort must be a field, -field, or list")
        normalized = []
        for item in sort:
            if isinstance(item, str):
                item = ({"field": item[1:], "order": "desc"} if item.startswith("-")
                        else {"field": item, "order": "asc"})
            if not isinstance(item, dict):
                raise ValidationError("sort entry must be an object")
            field = str(item.get("field") or "")
            order = str(item.get("order") or "asc").lower()
            if field in masked:
                raise AccessDeniedError(
                    f"field {field!r} is masked and cannot be used to sort or infer")
            if field != "$id" and field not in props:
                raise ValidationError(f"unknown sort property {field!r}")
            if order not in ("asc", "desc"):
                raise ValidationError("sort order must be asc or desc")
            normalized.append({"field": field, "order": order})
        return normalized

    def _sort_records(self, records: list[dict], sort: list[dict]) -> list[dict]:
        def sort_value(record, field):
            obj = record["object"]
            value = obj.get("id") if field == "$id" else (obj.get("properties") or {}).get(field)
            if value is None:
                return (1, "")
            if isinstance(value, bool):
                return (0, int(value))
            if isinstance(value, (int, float)):
                return (0, value)
            return (0, str(value))
        ordered = sorted(records, key=lambda row: (str(row.get("business_key") or ""),
                                                   str(row["object"].get("type") or ""),
                                                   str(row["object"].get("id") or "")))
        for spec in reversed(sort):
            ordered = sorted(ordered, key=lambda row: sort_value(row, spec["field"]),
                             reverse=spec["order"] == "desc")
        return ordered

    def _query_all(self, workspace_id: str, actor: str, type_ref: str,
                   predicate, sort, paths, *, limit: int) -> dict:
        ontology = self._ontology(workspace_id)
        object_type = str(type_ref or "").split(":", 1)[-1] if str(type_ref or "").startswith("object:") else str(type_ref or "")
        object_spec = (ontology.get("objects") or {}).get(object_type)
        if not isinstance(object_spec, dict):
            raise ValidationError(f"object type {object_type!r} is not defined")
        if type(limit) is not int or not 0 < limit <= 500:
            raise ValidationError("limit must be between 1 and 500")
        if paths is None:
            paths = [{"kind": "runtime"}]
        if not isinstance(paths, list) or not paths:
            raise ValidationError("paths must be a non-empty list")
        masked = self._masked_fields(workspace_id, actor, object_type)
        normalized = self._normalize_predicate(predicate, object_spec, masked)
        normalized_sort = self._normalize_sort(sort, object_spec, masked)
        all_records = self._all_records(workspace_id, actor, object_type, paths)
        filtered = [row for row in all_records
                    if self._matches(normalized, row["object"])]
        ordered = self._sort_records(filtered, normalized_sort)
        snapshot_rows = [{ "business_key": row.get("business_key"),
                           "object": row.get("object"),
                           "paths": [{"path_id": p.get("path_id"),
                                      "kind": p.get("kind"),
                                      "label": p.get("label")}
                                     for p in row.get("paths") or []]}
                         for row in ordered]
        snapshot_digest = _digest(snapshot_rows)
        auth_scope = {"actor": actor, "masked_fields": sorted(masked)}
        query_digest = _digest({"schema": OBJECT_QUERY_SCHEMA,
                                "workspace_id": workspace_id, "object_type": object_type,
                                "predicate": normalized, "sort": normalized_sort,
                                "paths": paths, "ontology_version": ontology.get("version"),
                                "ontology_id": ontology.get("id"),
                                "auth_scope": auth_scope})
        return {"ontology": ontology, "object_type": object_type,
                "object_spec": object_spec, "masked": masked, "predicate": normalized,
                "sort": normalized_sort, "paths": paths, "ordered": ordered,
                "snapshot_digest": snapshot_digest, "query_digest": query_digest,
                "auth_scope": auth_scope, "limit": limit}

    def query(self, workspace_id: str, actor: str, type_ref: str,
              predicate=None, sort=None, cursor: str | None = None, *,
              limit: int = 50, paths=None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        context = self._query_all(workspace_id, actor, type_ref, predicate, sort,
                                  paths, limit=limit)
        offset = 0
        if cursor:
            decoded = _decode_cursor(cursor)
            if decoded.get("query_digest") != context["query_digest"]:
                raise ValidationError("cursor does not match query, sort or authorization scope")
            if decoded.get("snapshot_digest") != context["snapshot_digest"]:
                raise ConcurrencyConflictError(
                    "object snapshot changed since cursor; restart the query")
            offset = int(decoded.get("offset") or 0)
        ordered = context["ordered"]
        page = ordered[offset:offset + context["limit"]]
        next_offset = offset + len(page)
        next_cursor = _encode_cursor({"query_digest": context["query_digest"],
                                      "snapshot_digest": context["snapshot_digest"],
                                      "offset": next_offset}) \
            if next_offset < len(ordered) else None
        evidence_ref = "object_query_evidence_" + _digest({
            "workspace_id": workspace_id, "query_digest": context["query_digest"],
            "snapshot_digest": context["snapshot_digest"], "offset": offset,
            "limit": context["limit"]})[:24]
        evidence = {"id": evidence_ref, "evidence_ref": evidence_ref,
                    "workspace_id": workspace_id, "actor": actor,
                    "schema": OBJECT_QUERY_SCHEMA,
                    "object_type": context["object_type"],
                    "ontology_id": context["ontology"].get("id"),
                    "ontology_version": context["ontology"].get("version"),
                    "predicate": context["predicate"], "sort": context["sort"],
                    "paths": context["paths"], "auth_scope": context["auth_scope"],
                    "query_digest": context["query_digest"],
                    "snapshot_digest": context["snapshot_digest"],
                    "offset": offset, "limit": context["limit"],
                    "total": len(ordered), "returned": len(page),
                    "row_ids": [row["object"].get("id") for row in page],
                    "created_at": self._ctx.clock()}
        self._ctx.repo.put(EVIDENCE_KIND, workspace_id, evidence_ref, evidence)
        return {"schema": OBJECT_QUERY_SCHEMA, "object_type": context["object_type"],
                "ontology_id": context["ontology"].get("id"),
                "ontology_version": context["ontology"].get("version"),
                "predicate": context["predicate"], "sort": context["sort"],
                "query_digest": context["query_digest"],
                "snapshot_digest": context["snapshot_digest"],
                "rows": deepcopy(page), "total": len(ordered),
                "returned": len(page), "limit": context["limit"],
                "offset": offset, "has_more": next_cursor is not None,
                "next_cursor": next_cursor, "evidence_ref": evidence_ref,
                "auth_scope": context["auth_scope"]}

    def get_evidence(self, workspace_id: str, actor: str, evidence_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(EVIDENCE_KIND, workspace_id, evidence_ref)
        if row is None:
            raise NotFoundError(f"query evidence not found: {evidence_ref!r}")
        return row

    def save_set(self, workspace_id: str, actor: str, name: str, type_ref: str,
                 predicate=None, sort=None, paths=None, *, mode: str = "dynamic",
                 limit: int = 500) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not name or not str(name).strip():
            raise ValidationError("object set name is required")
        if mode not in ("dynamic", "snapshot"):
            raise ValidationError("mode must be dynamic or snapshot")
        context = self._query_all(workspace_id, actor, type_ref, predicate, sort,
                                  paths, limit=limit)
        set_ref = "object_set_" + self._ctx.id_factory()
        base = {"id": set_ref, "set_ref": set_ref, "workspace_id": workspace_id,
                "name": str(name).strip(), "type_ref": context["object_type"],
                "ontology_id": context["ontology"].get("id"),
                "ontology_version": context["ontology"].get("version"),
                "predicate": deepcopy(context["predicate"]),
                "sort": deepcopy(context["sort"]), "paths": deepcopy(context["paths"]),
                "mode": mode, "auth_scope": context["auth_scope"],
                "query_digest": context["query_digest"], "created_at": self._ctx.clock(),
                "created_by": actor}
        if mode == "snapshot":
            rows = deepcopy(context["ordered"])
            base.update({"snapshot_digest": context["snapshot_digest"],
                         "rows": rows, "total": len(rows),
                         "frozen_at": self._ctx.clock()})
        else:
            base.update({"condition_version": 1})
        self._ctx.repo.put(SET_KIND, workspace_id, set_ref, base)
        self._ctx.audit_event(actor, workspace_id, "objects.set_saved", set_ref,
                              {"mode": mode, "type_ref": context["object_type"]})
        return base

    def get_set(self, workspace_id: str, actor: str, set_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(SET_KIND, workspace_id, set_ref)
        if row is None:
            raise NotFoundError(f"object set not found: {set_ref!r}")
        if row.get("mode") == "dynamic":
            # Re-evaluate the saved condition under the current ontology.
            result = self.query(workspace_id, actor, row["type_ref"], row["predicate"],
                                row["sort"], None, limit=500, paths=row["paths"])
            row = deepcopy(row)
            row["rows"] = result["rows"]
            row["total"] = result["total"]
            row["current_snapshot_digest"] = result["snapshot_digest"]
            row["dynamic"] = True
        return row

    def list_sets(self, workspace_id: str, actor: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        return self._ctx.repo.list(SET_KIND, workspace_id)


__all__ = ["ObjectSetService", "object_query_contract", "OBJECT_QUERY_SCHEMA",
           "EVIDENCE_KIND", "SET_KIND"]
