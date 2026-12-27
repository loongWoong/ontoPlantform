"""Immutable query trees, explicit follow-up refinement and evidence (M06.4)."""

from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
import json

from ..errors import AccessDeniedError, NotFoundError, ValidationError
from .common import ApplicationContext, published_ontology_row

QUERY_REFINE_SCHEMA = "onto.query-refine/1"
QUERY_KIND = "saved_query"
QUERY_EVIDENCE_KIND = "query_evidence"
QUERY_FEEDBACK_KIND = "query_feedback"


def query_refine_contract() -> dict:
    return {
        "schema": QUERY_REFINE_SCHEMA,
        "create": "query.create(kind?, tree fields) -> query_ref, result, evidence_ref",
        "refine": "query.refine(query_ref, patch) -> diff, query_ref, evidence_ref",
        "immutability": "every refine creates a new immutable query version; parent/root refs retained",
        "stages": "detail_filter applies before aggregation; post_filter/aggregate_filter applies after aggregation",
        "ambiguity": "metric patch key 'filter' returns candidates detail_filter/post_filter without changing the original",
        "only_explicit": "patch updates only keys present in patch; all other tree fields stay unchanged",
        "evidence": "versions, window, rules, input_digest, result_ref and result_digest for recomputation",
        "feedback": "query.feedback records correct/incorrect/partial and optional correction",
        "permission": "viewer read/refine/recompute; editor feedback? viewer feedback accepted",
        "errors": ["validation", "not_found", "access_denied", "conflict"],
    }


def _digest(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _diff(old: dict, new: dict) -> dict:
    changes = []
    for key in sorted((set(old) | set(new)) - {"id", "query_ref", "created_at",
                                                "created_by", "parent_ref", "version"}):
        if old.get(key) != new.get(key):
            changes.append({"path": key, "before": deepcopy(old.get(key)),
                            "after": deepcopy(new.get(key))})
    return {"changes": changes, "changed": bool(changes),
            "count": len(changes)}


class QueryRefineService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return query_refine_contract()

    def _query(self, workspace_id: str, query_ref: str, actor: str) -> dict:
        row = self._ctx.repo.get(QUERY_KIND, workspace_id, query_ref)
        if row is None:
            raise NotFoundError(f"query not found: {query_ref!r}")
        if row.get("created_by") != actor and not self._shared_binding(workspace_id, actor, row):
            raise AccessDeniedError("请使用自己保存的查询。")
        return row

    def _shared_binding(self, workspace_id, actor, row):
        # Older page bindings had no creator. Never infer ownership for modern
        # snapshots, raw objects or unversioned data without evidence.
        if (any(key in row for key in ("schema", "created_by", "visibility_digest"))
                or not row.get("evidence_ref") or row.get("workspace_id") != workspace_id):
            return False
        if "rows" not in (row.get("result") or {}):
            return True
        if row.get("kind") != "metric" or not row.get("metric_version") or not row.get("result_ref"):
            return False
        # Only the workspace owner may rebuild the legacy metric bundle. Other
        # users receive its role-filtered export, never the underlying rows.
        self._ctx.require(actor, workspace_id, "owner")
        return True

    def _visibility(self, workspace_id, actor):
        security = self._ctx.security
        if not security:
            return _digest([workspace_id, actor])
        principal = security.principal(actor, workspace_id)
        policy = security.active_policy(workspace_id)
        return _digest([workspace_id, actor, principal.tenant_id, sorted(principal.roles),
                        principal.attributes, policy.hash, policy.version])

    def _require_snapshot_access(self, workspace_id, actor, row):
        """Historical data requires its original visibility. Recompute uses current rights."""
        if self._shared_binding(workspace_id, actor, row):
            return
        if row.get("visibility_digest") != self._visibility(workspace_id, actor):
            # Revalidate pre-upgrade snapshots and changed policy contexts. Never
            # rewrite an immutable result with partially redacted data.
            fresh = self._execute(workspace_id, actor, self._tree(row))
            field = "rows" if row["kind"] == "object" else "values"
            if (fresh["result"].get(field) != row["result"].get(field)
                    or fresh["result"].get("total") != row["result"].get("total")):
                raise AccessDeniedError("可见范围已变化，请按当前权限重新计算。")
        if row.get("kind") != "object":
            return
        from .semantic_query import digest
        for path in row.get("paths") or []:
            if path.get("kind") != "virtual":
                continue
            ref = digest([path["app_id"], path["alias"]])
            plan = self._ctx.repo.get("read_plan", workspace_id, ref) or {}
            spec = plan.get("spec") or {}
            if actor not in spec.get("readers", []) or (
                "revision" in path and (path["revision"] != plan.get("revision") or not spec.get("allow_agent"))
            ):
                raise AccessDeniedError("读取计划或授权已变更，请重新选择可用路径。")
        result = row.get("result") or {}
        masked = self._platform.objects._masked_fields(workspace_id, actor, result.get("object_type"))
        if set(result.get("auth_scope", {}).get("masked_fields", [])) != masked:
            raise AccessDeniedError("对象字段权限已变化，请按当前权限重新计算。")

    @staticmethod
    def _tree(record: dict) -> dict:
        return {key: deepcopy(value) for key, value in record.items()
                if key not in ("id", "query_ref", "workspace_id", "tenant_id", "version",
                               "parent_ref", "root_ref", "created_at", "created_by",
                               "evidence_ref", "result", "result_ref", "diff", "schema", "visibility_digest")}

    def _normalize_post_leaf(self, node: dict):
        if not isinstance(node, dict):
            raise ValidationError("post_filter must be an object")
        op = str(node.get("op") or "").lower()
        if op in ("and", "all", "or", "any"):
            children = node.get("children") or [node.get("left"), node.get("right")]
            if not isinstance(children, list) or not children:
                raise ValidationError("post_filter and/or needs children")
            return {"op": "and" if op in ("and", "all") else "or",
                    "children": [self._normalize_post_leaf(child) for child in children]}
        if op == "not":
            child = node.get("child", node.get("predicate"))
            if child is None:
                raise ValidationError("post_filter not needs child")
            return {"op": "not", "child": self._normalize_post_leaf(child)}
        if op:
            return {"op": op, "field": str(node.get("field") or "value"),
                    "value": node.get("value")}
        # Accept flat {"value__gt": 10000} / {"value": 10000}.
        children = []
        for key, value in node.items():
            field, sep, suffix = str(key).partition("__")
            children.append({"op": suffix if sep else "eq",
                             "field": field or "value", "value": value})
        return {"op": "and", "children": children}

    @staticmethod
    def _post_value(row: dict, field: str):
        if field in ("value", "value_exact"):
            raw = row.get("value_exact") if row.get("value_exact") is not None else row.get("value")
            if raw is None:
                return None
            try:
                return Decimal(str(raw))
            except InvalidOperation:
                return None
        dims = row.get("dimensions") or {}
        if field in dims:
            return dims.get(field)
        return row.get(field)

    def _match_post(self, node: dict, row: dict) -> bool:
        op = node["op"].lower()
        if op == "and":
            return all(self._match_post(child, row) for child in node["children"])
        if op == "or":
            return any(self._match_post(child, row) for child in node["children"])
        if op == "not":
            return not self._match_post(node["child"], row)
        actual = self._post_value(row, node.get("field") or "value")
        expected = node.get("value")
        if op in ("gt", "gte", "lt", "lte"):
            if actual is None:
                return False
            try:
                left, right = (actual if isinstance(actual, Decimal)
                               else Decimal(str(actual))), Decimal(str(expected))
            except (InvalidOperation, ValueError):
                return False
            return {"gt": left > right, "gte": left >= right,
                    "lt": left < right, "lte": left <= right}[op]
        if op == "eq":
            return actual == expected or (isinstance(actual, Decimal) and
                str(actual) == str(expected))
        if op == "ne":
            return not self._match_post({"op": "eq", "field": node.get("field"), "value": expected}, row)
        if op == "in":
            return actual in (expected or [])
        if op == "between":
            if not isinstance(expected, list) or len(expected) != 2 or actual is None:
                return False
            lo = Decimal(str(expected[0])); hi = Decimal(str(expected[1]))
            return lo <= actual <= hi
        raise ValidationError(f"unsupported post_filter operator {op!r}")

    def _normalize_sort(self, sort):
        if sort is None:
            return None
        if isinstance(sort, str):
            items = [part.strip() for part in sort.split(",") if part.strip()]
            return [{"field": item[1:], "order": "desc"} if item.startswith("-")
                    else {"field": item, "order": "asc"} for item in items]
        if isinstance(sort, dict):
            sort = [sort]
        if not isinstance(sort, list):
            raise ValidationError("sort must be a field, -field or list")
        result = []
        for item in sort:
            if isinstance(item, str):
                item = ({"field": item[1:], "order": "desc"} if item.startswith("-")
                        else {"field": item, "order": "asc"})
            if not isinstance(item, dict) or not item.get("field"):
                raise ValidationError("sort item needs field")
            order = str(item.get("order") or "asc").lower()
            if order not in ("asc", "desc"):
                raise ValidationError("sort order must be asc or desc")
            result.append({"field": str(item["field"]), "order": order})
        return result

    def _post_view(self, result: dict, tree: dict) -> dict:
        out = deepcopy(result)
        values = out.get("values") or []
        before_count = len(values)
        post_filter = tree.get("post_filter")
        if post_filter is not None:
            normalized = self._normalize_post_leaf(post_filter)
            values = [row for row in values if self._match_post(normalized, row)]
        sort = self._normalize_sort(tree.get("sort"))
        if sort:
            for spec in reversed(sort):
                def key(row, field=spec["field"]):
                    value = self._post_value(row, field)
                    if value is None:
                        return (1, "")
                    if isinstance(value, Decimal):
                        return (0, value)
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        return (0, Decimal(str(value)))
                    return (0, str(value))
                values = sorted(values, key=key, reverse=spec["order"] == "desc")
        limit = tree.get("limit")
        if limit is not None:
            if type(limit) is not int or limit <= 0:
                raise ValidationError("limit must be a positive integer")
            values = values[:limit]
        out["values"] = values
        out["values_before_post_filter"] = before_count
        out["post_filter"] = deepcopy(post_filter)
        out["sort"] = deepcopy(sort)
        out["limit"] = limit
        # Keep goal/overall from the source result; filtered groups are the
        # presentation result only, not the metric's original computation.
        return out

    def _execute(self, workspace_id: str, actor: str, tree: dict) -> dict:
        kind = tree.get("kind") or "object"
        if kind == "object":
            result = self._platform.objects.query(
                workspace_id, actor, tree.get("type_ref") or tree.get("object_type") or "",
                tree.get("predicate"), tree.get("sort"), None,
                limit=int(tree.get("limit") or 50), paths=tree.get("paths"))
            return {"kind": "object", "result": result,
                    "result_ref": result.get("evidence_ref"),
                    "result_digest": _digest(result.get("rows") or []),
                    "versions": {"ontology_version": result.get("ontology_version"),
                                 "ontology_id": result.get("ontology_id")},
                    "window": None}
        if kind == "metric":
            result = self._platform.metric.compute(
                workspace_id, actor, tree.get("metric_version"), tree.get("window"),
                tree.get("dimensions"), tree.get("goal_ref"),
                predicate=tree.get("detail_filter"))
            filtered = self._post_view(result, tree)
            ontology = published_ontology_row(self._ctx, workspace_id) or {}
            return {"kind": "metric", "result": filtered,
                    "result_ref": result.get("result_ref"),
                    "result_digest": _digest(filtered.get("values") or []),
                    "versions": {"ontology_version": ontology.get("version"),
                                 "ontology_id": ontology.get("id"),
                                 "metric_version": result.get("metric_version"),
                                 "metric_key": result.get("metric_key")},
                    "window": result.get("window")}
        raise ValidationError("query kind must be object or metric")

    def _evidence(self, workspace_id: str, actor: str, query_ref: str,
                  tree: dict, result: dict, executed: dict, parent_evidence_ref=None,
                  diff=None) -> str:
        rules = {"detail_filter": deepcopy(tree.get("detail_filter") if tree.get("kind") == "metric"
                                            else tree.get("predicate")),
                 "post_filter": deepcopy(tree.get("post_filter")),
                 "sort": deepcopy(tree.get("sort")),
                 "dimensions": deepcopy(tree.get("dimensions")),
                 "limit": tree.get("limit")}
        metric = None
        if tree.get("kind") == "metric":
            metric = {"metric_version": result.get("metric_version"),
                      "metric_key": result.get("metric_key")}
            try:
                cfg = self._platform.metric.get_config(workspace_id, actor,
                    {"key": result.get("metric_key"), "version": result.get("metric_version")})
                rules.update({"unit": cfg.get("unit"), "source_unit": cfg.get("source_unit"),
                              "conversion_factor": cfg.get("conversion_factor"),
                              "dedupe_key": cfg.get("dedupe_key"),
                              "granularity": cfg.get("granularity"),
                              "timezone": cfg.get("timezone"),
                              "missing_policy": cfg.get("missing_policy")})
            except Exception:
                pass
        base_ref = executed.get("result_ref")
        input_digest = _digest({"tree": tree, "versions": executed.get("versions")})
        evidence_ref = "query_evidence_" + self._ctx.id_factory()
        record = {"id": evidence_ref, "evidence_ref": evidence_ref,
                  "workspace_id": workspace_id, "query_ref": query_ref,
                  "schema": QUERY_REFINE_SCHEMA, "kind": tree.get("kind"),
                  "versions": deepcopy(executed.get("versions") or {}),
                  "window": deepcopy(executed.get("window")),
                  "rules": rules, "metric": metric,
                  "input_digest": input_digest,
                  "result_ref": base_ref,
                  "result_digest": executed.get("result_digest"),
                  "parent_evidence_ref": parent_evidence_ref,
                  "diff": deepcopy(diff) if diff is not None else None,
                  "computed_at": self._ctx.clock(), "actor": actor}
        self._ctx.repo.put(QUERY_EVIDENCE_KIND, workspace_id, evidence_ref, record)
        return evidence_ref

    def _store_query(self, workspace_id: str, actor: str, tree: dict, *,
                     parent: dict | None = None) -> dict:
        if set(tree) != set(self._tree(tree)):
            raise ValidationError("query metadata and evidence are assigned by the server")
        query_ref = "query_" + self._ctx.id_factory()
        visibility = self._visibility(workspace_id, actor)
        executed = self._execute(workspace_id, actor, tree)
        if visibility != self._visibility(workspace_id, actor):
            raise AccessDeniedError("查询期间权限发生变化，请重新计算。")
        evidence_ref = self._evidence(workspace_id, actor, query_ref, tree,
                                      executed["result"], executed,
                                      parent_evidence_ref=(parent or {}).get("evidence_ref"))
        record = {"id": query_ref, "query_ref": query_ref,
                  "workspace_id": workspace_id, "schema": QUERY_REFINE_SCHEMA,
                  "version": int((parent or {}).get("version") or 0) + 1,
                  "parent_ref": (parent or {}).get("query_ref"),
                  "root_ref": (parent or {}).get("root_ref") or query_ref,
                  "created_at": self._ctx.clock(), "created_by": actor,
                  "evidence_ref": evidence_ref,
                  "result_ref": executed.get("result_ref"),
                  "visibility_digest": visibility,
                  "result": deepcopy(executed["result"]),
                  **deepcopy(tree)}
        self._ctx.repo.put(QUERY_KIND, workspace_id, query_ref, record)
        return {"query_ref": query_ref, "evidence_ref": evidence_ref,
                "result": executed["result"], "query": record}

    def create(self, workspace_id: str, actor: str, kind: str | None = None,
               **tree) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if kind is None:
            kind = "metric" if tree.get("metric_version") else "object"
        tree = deepcopy(tree)
        tree["kind"] = kind
        if kind not in ("object", "metric"):
            raise ValidationError("query kind must be object or metric")
        return self._store_query(workspace_id, actor, tree)

    def get(self, workspace_id: str, actor: str, query_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._query(workspace_id, query_ref, actor)
        self._require_snapshot_access(workspace_id, actor, row)
        return row

    def get_evidence(self, workspace_id: str, actor: str, evidence_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(QUERY_EVIDENCE_KIND, workspace_id, evidence_ref)
        if row is None:
            raise NotFoundError(f"query evidence not found: {evidence_ref!r}")
        if row.get("actor", actor) != actor:
            raise AccessDeniedError("查询证据属于其他账号。")
        return row

    def refine(self, workspace_id: str, actor: str, query_ref: str,
               patch: dict) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if not isinstance(patch, dict) or not patch:
            raise ValidationError("patch must specify at least one explicit field")
        original = self._query(workspace_id, query_ref, actor)
        old_tree = self._tree(original)
        kind = old_tree.get("kind") or "object"
        if kind == "metric" and "filter" in patch:
            candidates = [
                {"patch_key": "detail_filter", "stage": "before_aggregation",
                 "meaning": "先按明细字段过滤，再按单位汇总",
                 "example": {"detail_filter": patch.get("filter")}},
                {"patch_key": "post_filter", "stage": "after_aggregation",
                 "meaning": "先聚合，再对聚合结果/value 过滤",
                 "example": {"post_filter": patch.get("filter")}},
            ]
            return {"ambiguous": True, "query_ref": query_ref,
                    "diff": {"changes": [], "changed": False, "count": 0},
                    "evidence_ref": original.get("evidence_ref"),
                    "candidates": candidates,
                    "message": "filter 在聚合查询中含义不明确；原查询未改变，请选择候选"}
        aliases = {"predicate": "detail_filter" if kind == "metric" else "predicate",
                   "filter": "predicate", "having": "post_filter",
                   "aggregate_filter": "post_filter", "order_by": "sort",
                   "where": "detail_filter" if kind == "metric" else "predicate"}
        allowed = ({"metric_version", "window", "dimensions", "detail_filter",
                    "post_filter", "sort", "limit", "goal_ref", "description"}
                   if kind == "metric" else
                   {"type_ref", "object_type", "predicate", "sort", "paths",
                    "limit", "description"})
        new_tree = deepcopy(old_tree)
        explicit = {}
        for key, value in patch.items():
            canonical = aliases.get(key, key)
            if canonical not in allowed:
                raise ValidationError(f"unsupported patch field {key!r} for {kind} query")
            explicit[canonical] = deepcopy(value)
        for canonical, value in explicit.items():
            new_tree[canonical] = value
        diff = _diff(old_tree, new_tree)
        if not diff["changed"]:
            # Still return a new immutable version/evidence so an explicit
            # no-op follow-up is auditable and never mutates the parent.
            pass
        stored = self._store_query(workspace_id, actor, new_tree, parent=original)
        new_query = stored["query"]
        new_query["diff"] = diff
        self._ctx.repo.put(QUERY_KIND, workspace_id, new_query["query_ref"], new_query)
        evidence = self._ctx.repo.get(QUERY_EVIDENCE_KIND, workspace_id,
                                      new_query["evidence_ref"])
        evidence["diff"] = diff
        evidence["parent_query_ref"] = query_ref
        self._ctx.repo.put(QUERY_EVIDENCE_KIND, workspace_id,
                           new_query["evidence_ref"], evidence)
        self._ctx.audit_event(actor, workspace_id, "query.refine",
                              new_query["query_ref"], {"parent_ref": query_ref,
                                                       "changed": diff["count"]})
        return {"query_ref": new_query["query_ref"], "evidence_ref": new_query["evidence_ref"],
                "diff": diff, "ambiguous": False, "query": new_query,
                "result": stored["result"]}

    def recompute(self, workspace_id: str, actor: str, query_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        record = self._query(workspace_id, query_ref, actor)
        tree = self._tree(record)
        executed = self._execute(workspace_id, actor, tree)
        evidence_ref = self._evidence(workspace_id, actor, query_ref, tree,
                                      executed["result"], executed,
                                      parent_evidence_ref=record.get("evidence_ref"))
        return {"query_ref": query_ref, "evidence_ref": evidence_ref,
                "result_ref": executed.get("result_ref"), "result": executed["result"],
                "recomputed": True, "original_unchanged": True}

    def feedback(self, workspace_id: str, actor: str, query_ref: str,
                 verdict: str, comment: str = "", correction: dict | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if verdict not in ("correct", "incorrect", "partial"):
            raise ValidationError("verdict must be correct/incorrect/partial")
        self._query(workspace_id, query_ref, actor)
        feedback_ref = "query_feedback_" + self._ctx.id_factory()
        record = {"id": feedback_ref, "feedback_ref": feedback_ref,
                  "workspace_id": workspace_id, "query_ref": query_ref,
                  "verdict": verdict, "comment": str(comment or ""),
                  "correction": deepcopy(correction), "created_at": self._ctx.clock(),
                  "actor": actor}
        self._ctx.repo.put(QUERY_FEEDBACK_KIND, workspace_id, feedback_ref, record)
        return record

    def list_feedback(self, workspace_id: str, actor: str, query_ref: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        self._query(workspace_id, query_ref, actor)
        return [row for row in self._ctx.repo.list(QUERY_FEEDBACK_KIND, workspace_id)
                if row.get("query_ref") == query_ref]


__all__ = ["QueryRefineService", "query_refine_contract", "QUERY_REFINE_SCHEMA",
           "QUERY_KIND", "QUERY_EVIDENCE_KIND", "QUERY_FEEDBACK_KIND"]
