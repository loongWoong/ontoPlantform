"""Bounded live-read previews and projection freshness (M04.3)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any

from ..errors import (
    AccessDeniedError, ConnectorError, NotFoundError, QuerySourceTimeoutError,
    ValidationError,
)
from ..ports.query import Scan
from .common import ApplicationContext
from .semantic_query import digest as plan_digest

PREVIEW_SCHEMA = "onto.binding-preview/1"
PLAN_KIND = "binding_preview_plan"
PREVIEW_BUDGET_KEYS = {"max_rows", "limit", "max_scan_rows", "timeout_ms", "max_bytes"}
OPS = {"eq", "gt", "gte", "lt", "lte", "in"}
AGGS = {"count", "sum", "avg", "min", "max"}


def preview_contract() -> dict:
    return {
        "schema": PREVIEW_SCHEMA,
        "preview": "binding.preview(binding_ref, filters, budget) -> plan_ref, pushdown[], watermark",
        "binding_ref": "read_plan id, app_id:alias, or projection id (optionally projection:<id>)",
        "pushdown": "filter/sort/pagination/aggregate that source can execute vs local computation",
        "budget": sorted(PREVIEW_BUDGET_KEYS),
        "live": "external binding is always read live; projection mode is explicitly not live",
        "projection": "watermark/refreshed_at/lineage plus stale/lag/source_available; offline is cached never realtime",
        "watermark": "live content digest; projection stores last run watermark separately",
        "errors": ["access_denied", "not_found", "validation", "source_unavailable/timeout"],
        "permission": "viewer plus read_plan.readers membership",
    }


def _digest(rows: Any) -> str:
    raw = json.dumps(rows, sort_keys=True, ensure_ascii=False, default=str,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class BindingPreview:
    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return preview_contract()

    def _resolve(self, workspace_id: str, binding_ref: str) -> tuple[str, dict]:
        if not isinstance(binding_ref, str) or not binding_ref.strip():
            raise ValidationError("binding_ref is required")
        ref = binding_ref.strip()
        row = self._ctx.repo.get("read_plan", workspace_id, ref)
        if row is not None and row.get("spec"):
            return "live", row
        if ":" in ref or "/" in ref:
            app_id, alias = ref.replace("/", ":", 1).split(":", 1)
            row = self._ctx.repo.get("read_plan", workspace_id,
                                     plan_digest([app_id, alias]))
            if row is not None and row.get("spec"):
                return "live", row
        projection_id = ref[len("projection:"):] if ref.startswith("projection:") else ref
        projection = self._ctx.repo.get("projection", workspace_id, projection_id)
        if projection is not None:
            return "projection", projection
        raise NotFoundError(f"read binding not found: {binding_ref!r}")

    @staticmethod
    def _mapping(root: dict) -> tuple[dict[str, str], dict[str, str], str]:
        by_prop, by_field = {}, {}
        id_field = str(root.get("id_field") or "id")
        for item in root.get("fields") or []:
            prop = str(item.get("property") or "")
            field = str(item.get("source_field") or "")
            if prop and field:
                by_prop[prop] = field
                by_field[field] = prop
        by_prop["$id"] = id_field
        by_field[id_field] = "$id"
        return by_prop, by_field, id_field

    def _budget(self, budget: Any, spec: dict) -> dict:
        if budget is None:
            return {"max_rows": int(spec.get("limit") or 20)}
        if isinstance(budget, (int, float)) and not isinstance(budget, bool):
            budget = {"max_rows": int(budget)}
        if not isinstance(budget, dict):
            raise ValidationError("budget must be a number or object")
        unknown = sorted(set(budget) - PREVIEW_BUDGET_KEYS)
        if unknown:
            raise ValidationError(f"unknown budget fields: {unknown}")
        out = deepcopy(budget)
        raw_limit = out.get("max_rows", out.get("limit", spec.get("limit") or 20))
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            raise ValidationError("budget.max_rows must be an integer") from None
        if limit < 1:
            raise ValidationError("budget.max_rows must be at least 1")
        out["max_rows"] = min(limit, 100)
        if "max_scan_rows" in out:
            try:
                out["max_scan_rows"] = int(out["max_scan_rows"])
            except (TypeError, ValueError):
                raise ValidationError("budget.max_scan_rows must be an integer") from None
            if out["max_scan_rows"] < 1:
                raise ValidationError("budget.max_scan_rows must be at least 1")
        if "timeout_ms" in out:
            try:
                out["timeout_ms"] = max(1, min(30000, int(out["timeout_ms"])))
            except (TypeError, ValueError):
                raise ValidationError("budget.timeout_ms must be an integer") from None
        return out

    def _filters(self, filters: Any, by_prop: dict[str, str]) -> list[dict]:
        items = filters
        if items is None:
            return []
        if isinstance(items, dict):
            expanded = []
            for key, value in items.items():
                prop, op = key.rsplit("__", 1) if "__" in key else (key, "eq")
                expanded.append({"property": prop, "op": op, "value": value})
            items = expanded
        if not isinstance(items, list):
            raise ValidationError("filters must be an object or list")
        normalized = []
        for item in items:
            if not isinstance(item, dict):
                raise ValidationError("each filter must be an object")
            prop = str(item.get("property") or item.get("field") or "")
            op = str(item.get("op") or "eq")
            if "__" in prop and "op" not in item:
                prop, op = prop.rsplit("__", 1)
            if prop not in by_prop:
                raise ValidationError(f"unmapped filter property: {prop!r}")
            if op not in OPS:
                raise ValidationError(f"unsupported filter operator: {op!r}")
            normalized.append({"property": prop, "field": by_prop[prop],
                               "op": op, "value": item.get("value")})
        return normalized

    def _sort(self, sort: Any, by_prop: dict[str, str]) -> dict | None:
        if not sort:
            return None
        if not isinstance(sort, dict):
            raise ValidationError("sort must be an object")
        prop = str(sort.get("by") or sort.get("property") or "")
        if prop not in by_prop:
            raise ValidationError(f"unmapped sort property: {prop!r}")
        direction = str(sort.get("direction") or "asc").lower()
        if direction not in ("asc", "desc"):
            raise ValidationError("sort.direction must be asc or desc")
        return {"property": prop, "field": by_prop[prop],
                "direction": direction}

    def _aggregate(self, aggregate: Any, by_prop: dict[str, str]) -> dict | None:
        if not aggregate:
            return None
        if not isinstance(aggregate, dict):
            raise ValidationError("aggregate must be an object")
        groups = aggregate.get("group_by") or []
        if isinstance(groups, str):
            groups = [groups]
        group_specs = []
        for prop in groups:
            if prop not in by_prop:
                raise ValidationError(f"unmapped aggregate group property: {prop!r}")
            group_specs.append({"property": prop, "field": by_prop[prop]})
        metrics = aggregate.get("metrics") or []
        metric_specs = []
        for i, raw in enumerate(metrics):
            if isinstance(raw, (list, tuple)) and len(raw) >= 2:
                raw = {"op": raw[0], "field": raw[1] if len(raw) > 1 else None,
                       "as": raw[2] if len(raw) > 2 else f"m{i}"}
            if not isinstance(raw, dict):
                raise ValidationError("aggregate metric must be an object")
            op = str(raw.get("op") or "count").lower()
            if op not in AGGS:
                raise ValidationError(f"unsupported aggregate op: {op!r}")
            prop = raw.get("field") or raw.get("property")
            alias = str(raw.get("as") or (f"{op}_{prop}" if prop else op))
            field = None
            if prop is not None:
                if prop not in by_prop:
                    raise ValidationError(f"unmapped aggregate metric property: {prop!r}")
                field = by_prop[prop]
            metric_specs.append({"op": op, "field": field, "as": alias})
        if not metric_specs:
            raise ValidationError("aggregate needs at least one metric")
        return {"group_by": group_specs, "metrics": metric_specs}

    @staticmethod
    def _local_compare(value: Any, op: str, expected: Any) -> bool:
        try:
            if op == "in":
                return value in expected
            return {"eq": value == expected, "gt": value > expected,
                    "gte": value >= expected, "lt": value < expected,
                    "lte": value <= expected}[op]
        except (TypeError, ValueError):
            return False

    def _local_filter(self, rows: list[dict], filters: list[dict]) -> list[dict]:
        return [row for row in rows if all(
            self._local_compare(row.get(item["field"]), item["op"], item["value"])
            for item in filters)]

    def _local_sort(self, rows: list[dict], sort: dict | None) -> list[dict]:
        if not sort:
            return rows
        def key(row):
            value = row.get(sort["field"])
            return (value is None, str(value) if value is not None else "")
        return sorted(rows, key=key, reverse=sort["direction"] == "desc")

    def _local_aggregate(self, rows: list[dict], agg: dict) -> list[dict]:
        groups = agg["group_by"]
        buckets: dict[tuple, list[dict]] = {}
        for row in rows:
            key = tuple(row.get(g["field"]) for g in groups)
            buckets.setdefault(key, []).append(row)
        out = []
        for key, members in buckets.items():
            result = {g["property"]: value for g, value in zip(groups, key)}
            for metric in agg["metrics"]:
                field = metric["field"]
                values = [m.get(field) for m in members if m.get(field) is not None] \
                    if field else members
                op = metric["op"]
                if op == "count":
                    val = len(members) if field is None else len(values)
                elif op == "sum":
                    val = sum(v for v in values if isinstance(v, (int, float)))
                elif op == "avg":
                    nums = [v for v in values if isinstance(v, (int, float))]
                    val = (sum(nums) / len(nums)) if nums else None
                elif op == "min":
                    val = min(values) if values else None
                else:
                    val = max(values) if values else None
                result[metric["as"]] = val
            out.append(result)
        return out

    def _plan(self, workspace_id: str, binding_ref: str, binding: dict, kind: str,
              budget: dict, filters: list[dict], sort: dict | None,
              aggregate: dict | None) -> dict:
        digest = _digest({"binding": binding_ref, "kind": kind, "budget": budget,
                          "filters": filters, "sort": sort, "aggregate": aggregate})
        return {"id": "preview_plan_" + digest[:16],
                "schema": PREVIEW_SCHEMA, "workspace_id": workspace_id,
                "binding_ref": binding_ref, "binding_kind": kind,
                "revision": binding.get("revision"),
                "budget": budget, "filters": filters, "sort": sort,
                "aggregate": aggregate, "created_at": self._ctx.clock()}

    def _store(self, plan: dict, result: dict, actor: str) -> dict:
        plan_ref = plan["id"]
        record = {**plan, **{k: deepcopy(v) for k, v in result.items()
                             if k not in ("rows",)},
                  "plan_ref": plan_ref, "actor": actor, "rows_preview": result.get("rows", [])[:100]}
        # Keep the plan separate from the row preview; callers receive plan_ref.
        record["id"] = plan_ref
        self._ctx.repo.put(PLAN_KIND, plan["workspace_id"], plan_ref, record)
        return result

    def _live(self, workspace_id: str, actor: str, binding: dict,
              budget: dict, filters: Any, sort: Any,
              aggregate: Any) -> dict:
        spec = binding.get("spec") or {}
        if actor not in (spec.get("readers") or []):
            raise AccessDeniedError("external query not authorized")
        root = spec.get("root") or {}
        source = self._ctx.repo.get("datasource", workspace_id,
                                    str(root.get("source_id") or ""))
        if source is None:
            raise NotFoundError("binding datasource not found")
        asset_name = str(root.get("asset") or "")
        if asset_name not in (source.get("assets") or {}):
            raise NotFoundError(f"binding asset not found: {asset_name!r}")
        from ..infrastructure.datasource.query import reader_for
        reader = reader_for(source, asset_name)
        caps = set(getattr(reader, "capabilities", ()))
        by_prop, by_field, id_field = self._mapping(root)
        normalized_filters = self._filters(filters, by_prop)
        normalized_sort = self._sort(sort, by_prop)
        normalized_agg = self._aggregate(aggregate, by_prop)
        limit = int(budget["max_rows"])
        filter_source = "filter" in caps
        sort_source = bool(normalized_sort and "sort" in caps)
        pagination_source = "pagination" in caps
        aggregate_source = bool(normalized_agg and "aggregate" in caps)
        local_filter = bool(normalized_filters) and not filter_source
        local_sort = bool(normalized_sort) and not sort_source
        local_agg = bool(normalized_agg) and not aggregate_source
        required_scan = limit
        if local_filter:
            required_scan = min(limit * 10, 1000)
        if local_agg:
            required_scan = max(required_scan, min(limit * 10, 1000))
        max_scan = int(budget.get("max_scan_rows") or required_scan)
        pushdown = [
            {"operation": "filter", "location": "source" if filter_source else "local",
             "fields": [f["field"] for f in normalized_filters],
             "reason": "connector supports filter" if filter_source
             else "connector cannot push filter; local scope"},
            {"operation": "sort", "location": "source" if sort_source else (
                "local" if normalized_sort else "none"),
             "by": normalized_sort["property"] if normalized_sort else None,
             "reason": "connector supports sort" if sort_source
             else ("connector cannot push sort" if normalized_sort else "no sort requested")},
            {"operation": "pagination", "location": "source" if pagination_source else "local",
             "limit": limit, "reason": "bounded limit"},
            {"operation": "aggregate", "location": "source" if aggregate_source else (
                "local" if normalized_agg else "none"),
             "reason": "connector supports aggregate" if aggregate_source
             else ("aggregate calculated locally" if normalized_agg else "no aggregate requested")},
        ]
        plan = self._plan(workspace_id, str(binding.get("id") or ""), binding, "live",
                          budget, normalized_filters, normalized_sort, normalized_agg)
        if max_scan < required_scan:
            result = {**plan, "plan_ref": plan["id"], "status": "budget_exceeded",
                      "executed": False, "mode": "live", "live": False,
                      "realtime": False, "rows": [], "row_count": 0,
                      "pushdown": pushdown, "watermark": None,
                      "budget": {**budget, "required_scan_rows": required_scan,
                                 "max_scan_rows": max_scan},
                      "message": "预览预算不足：请缩小过滤范围或提高 max_scan_rows"}
            return self._store(plan, result, actor)
        columns = tuple(dict.fromkeys([
            id_field, *by_prop.values(),
            *(f["field"] for f in normalized_filters),
            *([normalized_sort["field"]] if normalized_sort else []),
            *(g["field"] for g in (normalized_agg or {}).get("group_by", [])),
            *(m["field"] for m in (normalized_agg or {}).get("metrics", []) if m["field"]),
        ]))
        predicates = tuple((f["field"], f["op"], f["value"])
                           for f in (normalized_filters if filter_source else []))
        scan = Scan(columns, predicates, id_field, max_scan,
                    max(0.05, budget.get("timeout_ms", 5000) / 1000.0),
                    order_by=(normalized_sort["field"] if sort_source else ""),
                    descending=(normalized_sort["direction"] == "desc"
                                if sort_source and normalized_sort else False),
                    group_by=tuple(g["field"] for g in (normalized_agg or {}).get("group_by", []))
                    if aggregate_source else (),
                    aggregates=tuple((m["as"], m["op"], m["field"])
                                     for m in (normalized_agg or {}).get("metrics", []))
                    if aggregate_source else ())
        try:
            rows = reader.scan(scan)
        except Exception as exc:
            status = "timeout" if isinstance(exc, QuerySourceTimeoutError) or any(
                word in str(exc).lower() for word in ("timed out", "timeout")) else "source_unavailable"
            result = {**plan, "plan_ref": plan["id"], "status": status,
                      "executed": False, "mode": "live", "live": False,
                      "realtime": False, "rows": [], "row_count": 0,
                      "pushdown": pushdown, "watermark": None,
                      "message": "源读取不可用，未把缓存当作实时数据"}
            return self._store(plan, result, actor)
        if local_filter:
            rows = self._local_filter(rows, normalized_filters)
        if normalized_agg and not aggregate_source:
            rows = self._local_aggregate(rows, normalized_agg)
            if normalized_sort:
                rows = self._local_sort(rows, normalized_sort)
        elif normalized_sort and not sort_source:
            rows = self._local_sort(rows, normalized_sort)
        # A local computation that consumed the whole scan cap may have missed
        # matching rows beyond the cap; ask for a narrower scope instead of
        # presenting an incomplete result as complete.
        if (local_filter or local_agg) and len(rows) >= max_scan and len(rows) >= limit:
            truncated_local = True
        else:
            truncated_local = False
        rows = rows[:limit]
        watermark = "sha256:" + _digest(rows)
        result = {**plan, "plan_ref": plan["id"], "status": "ok", "executed": True,
                  "mode": "live", "live": True, "realtime": True, "stale": False,
                  "rows": rows, "row_count": len(rows), "pushdown": pushdown,
                  "watermark": watermark, "source_watermark": watermark,
                  "read_at": self._ctx.clock(), "refreshed_at": self._ctx.clock(),
                  "lineage": {"binding_ref": str(binding.get("id") or ""),
                              "app_id": binding.get("app_id"),
                              "alias": binding.get("alias"),
                              "revision": binding.get("revision"),
                              "source_id": source.get("id"), "source_kind": source.get("kind"),
                              "asset": asset_name, "object_type": root.get("object_type"),
                              "fields": deepcopy(root.get("fields") or [])},
                  "truncated_local_estimate": truncated_local,
                  "budget": {**budget, "max_scan_rows": max_scan,
                             "required_scan_rows": required_scan}}
        if truncated_local:
            result["status"] = "budget_exceeded"
            result["message"] = "本地计算达到扫描上限，请缩小过滤范围"
            result["rows"] = []
            result["row_count"] = 0
        return self._store(plan, result, actor)

    def _projection(self, workspace_id: str, actor: str, projection: dict,
                    budget: dict) -> dict:
        source_id = str(projection.get("datasource_id") or "")
        source = self._ctx.repo.get("datasource", workspace_id, source_id)
        runs = [row for row in self._ctx.repo.list("projection_run", workspace_id)
                if row.get("projection_id") == projection.get("id")]
        latest = runs[-1] if runs else None
        lineage = {"projection_id": projection.get("id"), "source_id": source_id,
                   "object_mappings": deepcopy(projection.get("object_mappings") or []),
                   "relation_mappings": deepcopy(projection.get("relation_mappings") or [])}
        plan = self._plan(workspace_id, str(projection.get("id") or ""), projection,
                          "projection", budget, [], None, None)
        source_available = source is not None
        source_watermark = None
        if source is not None:
            try:
                from .data_usecases import _source_connector, _source_watermark
                connector = _source_connector(str(source.get("kind") or ""),
                                               source.get("config") or {}, workspace_id)
                asset_names = []
                for mapping in (projection.get("object_mappings") or []):
                    if mapping.get("asset"):
                        asset_names.append(str(mapping["asset"]))
                for mapping in (projection.get("relation_mappings") or []):
                    if mapping.get("asset"):
                        asset_names.append(str(mapping["asset"]))
                rows_by_asset = {}
                for name in dict.fromkeys(asset_names):
                    asset = (source.get("assets") or {}).get(name)
                    if asset is None:
                        continue
                    rows_by_asset[name] = connector.fetch(asset.get("config") or {})
                source_watermark = _source_watermark(rows_by_asset)
            except Exception:
                source_available = False
        if latest is None:
            status = "not_built"
            stale = True
        elif not source_available:
            status = "stale_offline"
            stale = True
        elif latest.get("watermark") != source_watermark:
            status = "stale"
            stale = True
        else:
            status = "up_to_date"
            stale = False
        rows = []
        if latest is not None:
            gateway = self._ctx.gateway_for(workspace_id)
            for ref in (latest.get("object_refs") or [])[:budget["max_rows"]]:
                try:
                    obj = gateway.get_object(str(ref))
                except Exception:
                    obj = None
                if obj:
                    rows.append(obj)
            if self._ctx.security is not None:
                rows = self._ctx.security.filter_objects(workspace_id, actor, rows)
        result = {**plan, "plan_ref": plan["id"], "status": status,
                  "executed": latest is not None, "mode": "projection",
                  "live": False, "realtime": False, "cached": True,
                  "stale": stale, "source_available": source_available,
                  "rows": rows, "row_count": len(rows), "pushdown": [],
                  "watermark": latest.get("watermark") if latest else None,
                  "source_watermark": source_watermark,
                  "refreshed_at": latest.get("finished_at") if latest else None,
                  "read_at": self._ctx.clock(), "lineage": lineage,
                  "lag_reason": None if not stale else (
                      "not_built" if latest is None else
                      "source_unavailable" if not source_available else
                      "source_watermark_changed"),
                  "budget": budget}
        if not source_available:
            result["message"] = "源当前不可用；这是投影缓存，不是实时数据"
        return self._store(plan, result, actor)

    def preview(self, workspace_id: str, actor: str, binding_ref: str,
                filters: Any = None, budget: Any = None, *,
                sort: Any = None, aggregate: Any = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        kind, binding = self._resolve(workspace_id, binding_ref)
        if kind == "projection":
            if filters or sort or aggregate:
                raise ValidationError(
                    "filter/sort/aggregate preview applies to live bindings, not projections")
            return self._projection(workspace_id, actor, binding,
                                    self._budget(budget, {}))
        return self._live(workspace_id, actor, binding,
                          self._budget(budget, binding.get("spec") or {}),
                          filters, sort, aggregate)


__all__ = ["BindingPreview", "preview_contract", "PREVIEW_SCHEMA", "PLAN_KIND"]
