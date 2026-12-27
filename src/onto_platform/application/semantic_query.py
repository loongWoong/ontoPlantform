"""Owner-published, read-only plans for application queries.

A plan is scoped to one alias. Only values and a keyset cursor can vary at
run time. No external row is installed in the runtime or its change journal.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections import OrderedDict, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from functools import wraps
from dataclasses import dataclass
from threading import BoundedSemaphore, Lock

from ..domain.application.model import Application
from ..domain.data.model import ObjectMapping
from ..errors import (
    AccessDeniedError,
    ConnectorError,
    PlatformError,
    QueryBindingChangedError,
    QueryFieldMismatchError,
    QueryNotConfiguredError,
    QuerySourceTimeoutError,
    ValidationError,
    classify,
)
from ..ports.query import QueryConnector, Scan
from .common import published_ontology_row

SLOTS = BoundedSemaphore(8)


class ScanCache:
    """Bounded, process-local scan cache. Authorization is always evaluated again."""

    def __init__(self):
        self.lock = Lock()
        self.entries = OrderedDict()

    def get(self, key):
        with self.lock:
            item = self.entries.get(key)
            if item and time.monotonic() < item[0]:
                self.entries.move_to_end(key)
                return item[1:]
            self.entries.pop(key, None)
            return None

    def put(self, key, ttl, rows, read_at):
        if len(json.dumps(rows, default=str)) > 262144:
            return
        with self.lock:
            self.entries[key] = (time.monotonic() + ttl, rows, read_at)
            while len(self.entries) > 128:
                self.entries.popitem(last=False)


CACHE = ScanCache()


def check(ok, message):
    if not ok:
        raise ValidationError(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def scalar(value, kind=None):
    types = {"integer": (int,), "number": (int, float), "boolean": (bool,),
             "string": (str,), "date": (str,), "datetime": (str,)}
    check(type(value) in types.get(kind, (int, float, str, bool)), "invalid scalar type")
    if type(value) is float:
        check(math.isfinite(value), "non-finite number")
    if type(value) is int:
        check(-(2**63) <= value < 2**63, "integer outside supported range")
    return value


@dataclass
class Binding:
    mapping: ObjectMapping
    source: dict
    props: dict
    columns: dict
    reader: QueryConnector

    def predicate(self, name, value):
        prop, _, op = name.partition("__")
        check(prop in self.columns and op in ("", "eq", "gt", "gte", "lt", "lte"),
              "unsupported filter or unmapped property")
        kind = self.props.get(prop, {}).get("type")
        return self.columns[prop], op or "eq", scalar(value, kind)

    def scan(self, predicates, limit, deadline, *, order_by: str = "",
             descending: bool = False, offset: int = 0,
             group_by: tuple[str, ...] = (),
             aggregates: tuple[tuple[str, str, str | None], ...] = ()):
        where = [*self.fixed(), *predicates]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise QuerySourceTimeoutError("external read timed out")
        try:
            rows = self.reader.scan(
                Scan(tuple(dict.fromkeys(self.columns.values())),
                     tuple(where), self.mapping.id_field, limit, remaining,
                     order_by=order_by, descending=descending, offset=offset,
                     group_by=group_by, aggregates=aggregates))
        except PlatformError as exc:
            # Connectors currently expose timeouts either as ConnectorError
            # messages or as driver exceptions.  Promote them to one stable
            # contract so an interface can offer "retry" instead of calling
            # every failed read a permission or mapping problem.
            text = str(exc).lower()
            if time.monotonic() >= deadline or "timed out" in text or "timeout" in text:
                raise QuerySourceTimeoutError("external read timed out") from None
            raise
        except Exception as exc:
            text = (type(exc).__name__ + " " + str(exc)).lower()
            if (time.monotonic() >= deadline or "timed out" in text
                    or "timeout" in text or "interrupted" in text):
                raise QuerySourceTimeoutError("external read timed out") from None
            raise
        if time.monotonic() >= deadline:
            raise QuerySourceTimeoutError("external read timed out")
        return rows

    def fixed(self):
        return [(k, "eq", scalar(v)) for k, v in self.mapping.filter.items()]

    def unique_rows(self, rows):
        """Collapse exact duplicate join rows; reject conflicting duplicates.

        A join table can return the same target row more than once without
        meaning there are two target objects. Exact repeats are idempotent and
        must not become duplicate edges or consume the expansion budget.
        """
        unique = []
        by_identity = {}
        for row in rows:
            identity = str(row[self.mapping.id_field])
            if identity in by_identity:
                if by_identity[identity] != row:
                    raise ValidationError("invalid or duplicate source identity")
                continue
            by_identity[identity] = row
            unique.append(row)
        return unique

    def objects(self, rows):
        seen, result = set(), []
        for r in rows:
            key = r[self.mapping.id_field]
            check(type(key) in (str, int) and str(key) and "/" not in str(key)
                  and str(key) not in seen, "invalid or duplicate source identity")
            seen.add(str(key))
            values = {}
            for f in self.mapping.fields:
                value = r[f.source_field]
                schema = self.props[f.property]
                if value is None:
                    check(not schema.get("required"), "missing required property")
                else:
                    scalar(value, schema.get("type"))
                values[f.property] = value
            result.append(dict(type=self.mapping.object_type, id=str(key),
                               properties=values, source="external", read_only=True))
        return result


def bind(ctx, wid, ontology, config, name):
    from ..infrastructure.datasource.query import identifier, reader_for

    source = ctx.must_get("datasource", wid, config["source_id"])
    mapping = ObjectMapping.from_dict(config)
    schema = ontology["objects"][name]
    check(mapping.object_type == name and mapping.asset in source["assets"], "invalid mapping")
    identity = schema.get("identity") or []
    check(not identity or identity == [mapping.id_field], "identity mismatch")
    props = schema.get("properties", {})
    columns = {"$id": mapping.id_field}
    for f in mapping.fields:
        check(f.property in props and f.property not in columns, "invalid or duplicate property")
        unit = props[f.property].get("unit")
        check(not unit or f.unit == unit, "unit mismatch")
        columns[f.property] = f.source_field
    for field in columns.values():
        identifier(field)
    check(set(mapping.filter) <= set(columns.values()), "unmapped mandatory filter")
    check(set(config) <= {"source_id", "asset", "object_type", "id_field", "fields",
                          "filter", "exclude_missing_id"}, "unknown mapping option")
    return Binding(mapping, source, props, columns, reader_for(source, mapping.asset))


class Plan:
    def __init__(self, ctx, wid, query, spec):
        check(isinstance(spec, dict) and set(spec) <= {
            "root", "joins", "params", "readers", "limit", "max_related", "timeout_ms",
            "allow_agent", "cache_seconds", "window", "sort",
            "aggregate"}, "unknown plan option")
        self.ctx, self.wid, self.query, self.spec = ctx, wid, query, spec
        # Set by each read attempt; a caller can inspect it after an exception
        # to identify which source step/mapping failed the query.
        self.last_step = None
        ontology = published_ontology_row(ctx, wid)
        check(ontology, "publish the ontology before binding")
        self.root = bind(ctx, wid, ontology, spec["root"], query.object_type)
        self.params = spec.get("params", {})
        check(isinstance(self.params, dict) and len(self.params) <= 16, "invalid parameters")
        for name, expr in self.params.items():
            check(isinstance(name, str) and name and isinstance(expr, str), "invalid parameter")
            prop = expr.split("__")[0]
            kind = self.root.props.get(prop, {}).get("type")
            self.root.predicate(expr, {"number": 0, "integer": 0, "boolean": True}.get(kind, ""))
        self.ttl = spec.get("cache_seconds", 0)
        check(type(self.ttl) is int and 0 <= self.ttl <= 300, "invalid cache TTL")
        self.window = spec.get("window")
        if self.window is not None:
            start, end = self.window["start"], self.window["end"]
            check(self.params[start].endswith("__gte") and
                  self.params[end] == self.params[start][:-5] + "__lt" and
                  type(self.window["days"]) is int and 0 < self.window["days"] <= 366,
                  "invalid time window")
        self.fixed = [self.root.predicate(k, v) for k, v in query.filters.items()]
        self.limit = spec.get("limit", 50)
        self.cap = spec.get("max_related", 500)
        self.timeout = spec.get("timeout_ms", 3000)
        for n, maximum in [(self.limit, 500), (self.cap, 2000), (self.timeout, 30000)]:
            check(type(n) is int and 0 < n <= maximum, "invalid execution budget")
        check(isinstance(spec.get("readers"), list) and spec["readers"]
              and all(isinstance(a, str) and a for a in spec["readers"]), "explicit readers required")
        check(type(spec.get("allow_agent", False)) is bool, "invalid agent policy")
        joins = spec.get("joins", {})
        check(isinstance(joins, dict) and set(joins) == {e["relation"] for e in query.expand}
              and len(query.expand) == len(joins) <= 8, "bind each expansion exactly once")
        self.edges = []
        self.bindings = [self.root]

        def bind_edge(parent_index, item, join, path, ancestors):
            # Only owner-declared paths may be followed. The runtime accepts
            # filter values and a cursor, never an arbitrary relation or table.
            check(len(path) < 3 and len(self.edges) < 8, "relationship budget exceeded")
            rel, direction = item["relation"], item["direction"]
            check(direction in ("in", "out"), "invalid relation direction")
            edge = ontology["relations"][rel]
            start, end = ("source", "target") if direction == "out" else ("target", "source")
            parent = self.bindings[parent_index]
            check(edge[start] == parent.mapping.object_type, "relation direction mismatch")
            check(set(join) <= {"local", "remote", "target", "joins"}, "invalid join")
            other = bind(ctx, wid, ontology, join["target"], edge[end])
            left, right = join["local"], join["remote"]
            check(left in parent.columns and right in other.columns, "unmapped join key")
            route = [*path, rel]
            check(not path or edge[end] not in ancestors, "cyclic relationship path")
            self.edges.append((parent_index, dict(item, path=route), left, right, other))
            child_index = len(self.bindings)
            self.bindings.append(other)
            nested = join.get("joins", {})
            check(isinstance(nested, dict), "invalid nested joins")
            for name, config in nested.items():
                child = dict(config)
                direction = child.pop("direction")
                bind_edge(child_index, dict(relation=name, direction=direction), child,
                          route, ancestors | {edge[end]})

        for item in query.expand:
            bind_edge(0, item, joins[item["relation"]], [], {query.object_type})
        self.sort = None
        sort = spec.get("sort")
        if sort is not None:
            check(isinstance(sort, dict) and set(sort) <= {"by", "direction"}
                  and sort.get("by"), "invalid sort (expected {by, direction})")
            by = str(sort["by"])
            direction = str(sort.get("direction") or "asc").lower()
            check(direction in ("asc", "desc"),
                  "sort direction must be asc or desc")
            check("sort" in getattr(self.root.reader, "capabilities", frozenset()),
                  f"{self.root.source['kind']} connector does not support sort pushdown")
            self.sort = {"by": by, "direction": direction}
        self.aggregate = None
        aggregate = spec.get("aggregate")
        if aggregate is not None:
            check(isinstance(aggregate, dict)
                  and set(aggregate) <= {"group_by", "metrics", "offset"},
                  "invalid aggregate (expected {group_by, metrics, offset})")
            check(not query.expand,
                  "aggregate plans cannot declare relation expansions")
            check("aggregate" in getattr(self.root.reader, "capabilities", frozenset()),
                  f"{self.root.source['kind']} connector does not support aggregate pushdown")
            group = aggregate.get("group_by") or []
            check(isinstance(group, list) and len(group) <= 8
                  and all(isinstance(name, str) and name for name in group),
                  "aggregate group_by must be a list of properties")
            check(len(set(group)) == len(group), "duplicate aggregate group_by")
            check(all(name == "$id" or name in self.root.columns for name in group),
                  "aggregate group_by property is not mapped")
            metrics = aggregate.get("metrics") or []
            check(isinstance(metrics, list) and 0 < len(metrics) <= 16,
                  "aggregate metrics must be a non-empty list")
            normalized = []
            aliases = set(group)
            for metric in metrics:
                check(isinstance(metric, dict)
                      and set(metric) <= {"as", "op", "field"}
                      and metric.get("as") and metric.get("op"),
                      "invalid aggregate metric")
                alias = str(metric["as"])
                op = str(metric["op"]).lower()
                field = metric.get("field")
                check(re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", alias) is not None,
                      "aggregate alias must be a SQL identifier")
                check(alias not in aliases, "duplicate aggregate alias")
                check(op in ("count", "sum", "avg", "min", "max"),
                      f"unsupported aggregate metric {op!r}")
                if op == "count" and field in (None, ""):
                    field = None
                else:
                    check(isinstance(field, str) and bool(field),
                          "aggregate metric needs a field")
                    check(field in self.root.columns,
                          "aggregate metric field is not mapped")
                normalized.append({"as": alias, "op": op, "field": field})
                aliases.add(alias)
            offset = aggregate.get("offset", 0)
            check(type(offset) is int and 0 <= offset <= 100000,
                  "invalid aggregate offset")
            if self.sort is not None:
                check(self.sort["by"] in set(group) | {m["as"] for m in normalized},
                      "aggregate sort must reference a group_by property or metric alias")
            self.aggregate = {"group_by": group, "metrics": normalized,
                              "offset": offset}
        if self.aggregate is None and self.sort is not None:
            check(self.sort["by"] == "$id" or self.sort["by"] in self.root.columns,
                  "sort property is not mapped")
        self.fingerprint = digest([query.to_dict(), ontology["id"], ontology.get("version"),
                                   ontology["objects"], ontology["relations"],
                                   [b.source for b in self.bindings],
                                   self.sort, self.aggregate])

    def execute(self, actor, params, cursor, explain, revision):
        check(isinstance(params, dict) and set(params) == set(self.params),
              "expected parameters: " + ", ".join(self.params))
        where = self.fixed + [self.root.predicate(expr, params[name])
                              for name, expr in self.params.items()]
        if self.window is not None:
            lower, upper = (params[self.window[k]] for k in ("start", "end"))
            check(isinstance(lower, str) and isinstance(upper, str) and len(lower) == len(upper) == 10,
                  "expected YYYY-MM-DD dates")
            dates = [datetime.strptime(d, "%Y-%m-%d") for d in (lower, upper)]
            check(0 < (dates[1] - dates[0]).days <= self.window["days"], "outside time window")
        if self.aggregate is not None and cursor is not None:
            raise ValidationError(
                "aggregate plans do not accept keyset cursors; use aggregate.offset")
        if (cursor is not None and self.sort is not None
                and (self.sort["by"] != "$id" or self.sort["direction"] != "asc")):
            raise ValidationError(
                "cursor pagination requires sort by $id ascending")
        if cursor is not None:
            check(type(cursor) in (int, str), "invalid cursor")
            where.append(self.root.predicate("$id__gt", cursor))
        meta = dict(read_only=True, consistency="independent_reads", steps=[],
                    limit=self.limit, next_cursor=None, complete=True)
        deadline = time.monotonic() + self.timeout / 1000

        if self.aggregate is not None:
            return self._execute_aggregate(
                actor, params, explain, revision, where, deadline)

        def read(binding, filters, limit, join=None, *, sort_by=None,
                 descending=False, offset=0, aggregate_requested=False):
            start = time.monotonic()
            step = dict(object_type=binding.mapping.object_type, source_id=binding.source["id"],
                        asset=binding.mapping.asset, kind=binding.source["kind"],
                        operation="batch_lookup" if join else "scan", limit=limit,
                        operators=[op for _, op, _ in [*binding.fixed(), *filters]])
            step["source_name"] = str(binding.source.get("name") or "")
            step.update(path=join["path"] if join else [],
                        order_by=sort_by or binding.mapping.id_field,
                        sort_direction="desc" if descending else "asc",
                        truncated=False,
                        pushdown={
                            "filter": {"location": "source"},
                            "sort": {"location": "source",
                                     "by": sort_by or binding.mapping.id_field,
                                     "direction": "desc" if descending else "asc"},
                            "pagination": {
                                "location": "source",
                                "mode": "offset" if offset else (
                                    "keyset" if cursor is not None else "limit"),
                                "offset": offset, "limit": limit},
                            "aggregate": {
                                "location": "source" if aggregate_requested
                                else "none",
                                "reason": ("" if aggregate_requested
                                           else "该步只读取对象行，未请求聚合")},
                        })
            meta["steps"].append(step)
            self.last_step = step
            sec = self.ctx.security
            def authorize(objects):
                if not sec:
                    return objects
                return sec.filter_objects(self.wid, actor, objects,
                                          resource_type=binding.mapping.object_type)
            authorize([])
            if explain or (join and not filters[0][2]):
                return [], []
            cached = None
            if self.ttl:
                token = digest([self.ctx.instance_id, self.wid, actor, revision,
                                self.fingerprint, binding.mapping.to_dict(), binding.source["id"],
                                filters, limit])
                cached = CACHE.get(token)
            if cached is None:
                source_order = (binding.columns.get(sort_by, "")
                                if sort_by else "")
                if not source_order and not descending and not offset:
                    # Keep the historical call shape for monkeypatched
                    # Binding.scan callbacks that only accept five args.
                    rows = binding.scan(filters, limit + 1, deadline)
                else:
                    rows = binding.scan(
                        filters, limit + 1, deadline, order_by=source_order,
                        descending=descending, offset=offset)
                read_at = self.ctx.clock()
            else:
                rows, read_at = cached
            rows = binding.unique_rows(rows)
            step["cache_hit"] = cached is not None
            if time.monotonic() > deadline:
                raise QuerySourceTimeoutError("external read timed out")
            objects = binding.objects(rows)
            if len(rows) > limit:
                step["truncated"] = True
                meta["complete"] = False
                if not join and (sort_by is None or (
                        sort_by == "$id" and not descending)):
                    meta["next_cursor"] = rows[limit-1][binding.mapping.id_field]
            objects = objects[:limit]
            visible = authorize(objects)
            # Do not reveal inaccessible primary keys through pagination.
            if len(visible) != len(objects):
                raise AccessDeniedError("query exceeds authorized row scope")
            for raw, masked in zip(objects, visible):
                for prop, col in binding.columns.items():
                    if col in {f[0] for f in [*binding.fixed(), *filters]} and prop != "$id":
                        check(raw["properties"][prop] == masked["properties"].get(prop),
                              "masked fields cannot be used as predicates")
            if self.ttl and cached is None:
                CACHE.put(token, self.ttl, rows, read_at)
            step.update(rows=len(visible), read_at=read_at,
                        elapsed_ms=round((time.monotonic()-start)*1000, 2))
            return visible, rows[:limit]

        root_sort = self.sort["by"] if self.sort else None
        root_descending = bool(self.sort
                               and self.sort["direction"] == "desc")
        objects, raw = read(
            self.root, where, self.limit, sort_by=root_sort,
            descending=root_descending)
        expansions = []
        pages = [(objects, raw)]
        for parent_index, item, left, right, other in self.edges:
            parents = defaultdict(list)
            parent = self.bindings[parent_index]
            for obj, row in zip(*pages[parent_index]):
                key = row[parent.columns[left]]
                if key is not None:
                    if left != "$id":
                        check(obj["properties"].get(left) == key, "masked join key")
                    parents[key].append(obj["type"] + "/" + obj["id"])
            children, rows = read(other, [(other.columns[right], "in", list(parents))],
                                  self.cap, item)
            pages.append((children, rows))
            links = []
            seen_links: set[tuple[str, str, str]] = set()
            matched_keys: set = set()
            for child, row in zip(children, rows):
                key = row[other.columns[right]]
                check(key in parents, "incompatible join key types")
                matched_keys.add(key)
                for ref in parents[key]:
                    link_key = (ref, child["type"], child["id"])
                    if link_key in seen_links:
                        continue
                    check(len(links) < self.cap, "expansion exceeds edge budget")
                    seen_links.add(link_key)
                    links.append({"from": ref, "object": child})
            unresolved = sorted({
                ref for key, refs in parents.items() if key not in matched_keys
                for ref in refs
            })
            expansions.append({**item, "objects": links, "unresolved": unresolved})
        reads = []
        for index, step in enumerate(meta["steps"]):
            if not step.get("read_at"):
                continue
            reads.append({
                "step": index,
                "object_type": step.get("object_type"),
                "source_id": step.get("source_id"),
                "source_name": step.get("source_name", ""),
                "kind": step.get("kind"),
                "asset": step.get("asset"),
                "path": list(step.get("path") or []),
                "operation": step.get("operation"),
                "read_at": step.get("read_at"),
                "cache_hit": bool(step.get("cache_hit")),
            })
        parsed_reads = []
        for item in reads:
            try:
                text = str(item["read_at"])
                if text.endswith("Z"):
                    text = text[:-1] + "+00:00"
                moment = datetime.fromisoformat(text)
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=timezone.utc)
                parsed_reads.append(moment)
            except (TypeError, ValueError):
                continue
        sources = sorted({
            (item.get("source_id") or "", item.get("source_name") or "",
             str(item.get("kind") or ""))
            for item in reads
        })
        earliest = min(parsed_reads) if parsed_reads else None
        latest = max(parsed_reads) if parsed_reads else None
        meta["consistency_detail"] = {
            "mode": "independent_reads",
            "transactional_snapshot": False,
            "source_count": len(sources),
            "sources": [
                {"source_id": source_id, "name": name, "kind": kind}
                for source_id, name, kind in sources
            ],
            "read_count": len(reads),
            "cached_reads": sum(1 for item in reads if item["cache_hit"]),
            "reads": reads,
            "earliest_read_at": earliest.isoformat() if earliest else None,
            "latest_read_at": latest.isoformat() if latest else None,
            "read_span_ms": (
                max(0, int((latest - earliest).total_seconds() * 1000))
                if earliest is not None and latest is not None else None),
            "complete": bool(meta["complete"]),
            "snapshot_guidance": (
                "外部查询按步骤从各源独立读取，不是跨源事务快照。"
                "需要可验证的一致快照时，请先物化到运行时，"
                "再按 /state/history 的 change seq 固定点回读；"
                "也可重跑同一查询比较 result_digest 与各步 read_at 作为复核证据。"
            ),
        }
        meta["result_digest"] = "sha256:" + hashlib.sha256(json.dumps(
            {"objects": objects, "expand": expansions},
            ensure_ascii=False, sort_keys=True, default=str,
        ).encode("utf-8")).hexdigest()
        meta["outcome"] = "explain" if explain else ("ok" if objects else "empty")
        meta["plan"] = {
            "mode": "rows",
            "sort": self.sort or {"by": "$id", "direction": "asc"},
            "aggregate": None,
            "pushdown": {"filter": "source", "sort": "source",
                         "pagination": "source", "aggregate": "none"},
        }
        return dict(query=self.query.alias, objects=objects, expand=expansions, meta=meta)

    def _execute_aggregate(self, actor, params, explain, revision, where, deadline):
        """Run the root-only group/metric plan with source-side aggregation."""
        started = time.monotonic()
        aggregate = self.aggregate
        group = list(aggregate["group_by"])
        metrics = list(aggregate["metrics"])
        group_columns = tuple(self.root.columns[name] for name in group)
        metric_specs = tuple(
            (item["as"], item["op"],
             None if item["field"] is None else self.root.columns[item["field"]])
            for item in metrics)
        sort_by = self.sort["by"] if self.sort else None
        if sort_by is None:
            order_column = ""
            descending = False
            display_order = group[0] if group else None
        elif sort_by in group:
            order_column = self.root.columns[sort_by]
            descending = self.sort["direction"] == "desc"
            display_order = sort_by
        else:
            # Sorting by an aggregate output alias is valid without a source
            # column (the SQL ORDER BY resolves the SELECT alias).
            order_column = sort_by
            descending = self.sort["direction"] == "desc"
            display_order = sort_by
        meta = dict(read_only=True, consistency="independent_reads", steps=[],
                    limit=self.limit, next_cursor=None, complete=True,
                    aggregate={"group_by": group, "metrics": metrics,
                               "rows": [], "offset": aggregate["offset"]})
        expression = ("group_by " + ", ".join(group) + "; "
                      + ", ".join(f"{m['op']}({m['field'] or '*'}) as {m['as']}"
                                  for m in metrics))
        step = dict(object_type=self.root.mapping.object_type,
                    source_id=self.root.source["id"],
                    source_name=str(self.root.source.get("name") or ""),
                    asset=self.root.mapping.asset, kind=self.root.source["kind"],
                    operation="aggregate", limit=self.limit,
                    operators=[op for _, op, _ in [*self.root.fixed(), *where]],
                    path=[], order_by=display_order, truncated=False,
                    cache_hit=False,
                    sort_direction="desc" if descending else "asc",
                    group_by=group, metrics=metrics,
                    pushdown={
                        "filter": {"location": "source"},
                        "sort": {"location": "source", "by": display_order,
                                 "direction": "desc" if descending else "asc"},
                        "pagination": {"location": "source",
                                       "mode": "offset",
                                       "offset": aggregate["offset"],
                                       "limit": self.limit},
                        "aggregate": {"location": "source",
                                      "group_by": group,
                                      "metrics": metrics},
                    })
        meta["steps"].append(step)
        self.last_step = step
        security = self.ctx.security
        if security is not None:
            # An aggregate cannot be masked row-by-row after reduction.  Only
            # allow a pushed aggregate when no row scope/field mask applies;
            # otherwise reject with the location/next step in the error.
            from ..domain.security.model import Resource

            principal = security.principal(actor, self.wid)
            tenant = security.tenant_context(self.wid)
            decision = security.decision_for(
                principal, tenant, "object.read",
                Resource(type=self.root.mapping.object_type, id="",
                         tenant_id=tenant.tenant_id, workspace_id=self.wid),
                check_scope=False)
            if not decision.allow:
                raise AccessDeniedError(
                    f"action 'object.read' denied on "
                    f"{self.root.mapping.object_type!r}: {decision.reason}")
            scope = decision.scope
            scoped = False
            if scope:
                clauses = scope.get("all") if isinstance(scope, dict) else None
                scoped = not (isinstance(clauses, list) and clauses and all(
                    clause.get("field") in ("tenant_id", "workspace_id")
                    and clause.get("op") == "eq"
                    and clause.get("valueFrom") in (
                        "context.tenant_id", "context.workspace_id")
                    for clause in clauses))
            if scoped or any(o.kind == "field_mask"
                             for o in decision.obligations):
                raise ValidationError(
                    "aggregate pushdown is unsafe while object.read has row "
                    "scope or field masks; narrow the query or aggregate "
                    "after a masked row read")
            security.filter_objects(self.wid, actor, [],
                                    resource_type=self.root.mapping.object_type)
        if explain:
            rows = []
            read_at = None
        else:
            rows = self.root.scan(
                where, self.limit + 1, deadline,
                order_by=order_column, descending=descending,
                offset=aggregate["offset"], group_by=group_columns,
                aggregates=metric_specs)
            read_at = self.ctx.clock()
        if time.monotonic() > deadline:
            raise QuerySourceTimeoutError("external read timed out")
        if len(rows) > self.limit:
            rows = rows[:self.limit]
            meta["complete"] = False
            step["truncated"] = True
        output = []
        for row in rows:
            item = {name: row.get(self.root.columns[name]) for name in group}
            for metric in metrics:
                item[metric["as"]] = row.get(metric["as"])
            output.append(item)
        step.update(rows=len(output), read_at=read_at,
                    elapsed_ms=round((time.monotonic() - started) * 1000, 2))
        meta["aggregate"]["rows"] = output
        meta["result_digest"] = "sha256:" + hashlib.sha256(json.dumps(
            output, ensure_ascii=False, sort_keys=True, default=str).encode(
                "utf-8")).hexdigest()
        if read_at is not None:
            reads = [{"step": 0,
                      "object_type": self.root.mapping.object_type,
                      "source_id": self.root.source["id"],
                      "source_name": str(self.root.source.get("name") or ""),
                      "kind": self.root.source["kind"],
                      "asset": self.root.mapping.asset, "path": [],
                      "operation": "aggregate", "read_at": read_at,
                      "cache_hit": False}]
        else:
            reads = []
        meta["consistency_detail"] = {
            "mode": "independent_reads",
            "transactional_snapshot": False,
            "source_count": 1 if reads else 0,
            "sources": [{"source_id": self.root.source["id"],
                         "name": str(self.root.source.get("name") or ""),
                         "kind": self.root.source["kind"]}] if reads else [],
            "read_count": len(reads), "cached_reads": 0, "reads": reads,
            "earliest_read_at": read_at, "latest_read_at": read_at,
            "read_span_ms": 0 if read_at else None,
            "complete": bool(meta["complete"]),
            "snapshot_guidance": "聚合在单个源端一次读取内完成；跨源或需要固定点回读时请先物化到运行时。",
        }
        meta["outcome"] = ("explain" if explain
                           else ("ok" if output else "empty"))
        meta["plan"] = {"mode": "aggregate", "expression": expression,
                        "pushdown": dict(step["pushdown"])}
        return dict(query=self.query.alias, objects=[], expand=[], meta=meta)


def guarded(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except PlatformError:
            raise
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError):
            raise ValidationError("invalid read binding, parameters or source values") from None
        except Exception:
            raise ConnectorError("external scan failed or timed out") from None
    return call


class ReadPlans:
    def __init__(self, ctx):
        self.ctx = ctx

    @guarded
    def configure(self, wid, app_id, actor, alias, spec):
        ctx = self.ctx
        ctx.require(actor, wid, "owner")
        app = Application.from_dict(ctx.must_get("application", wid, app_id))
        query = app.queries[alias]
        key = digest([app_id, alias])
        row = dict(id=key, workspace_id=wid, app_id=app_id, alias=alias,
                   revision=ctx.id_factory(), spec=deepcopy(spec))
        if spec is not None:
            plan = Plan(ctx, wid, query, spec)
            row["fingerprint"] = plan.fingerprint
            for binding in plan.bindings:
                binding.scan([], 0, time.monotonic() + plan.timeout / 1000)
        with ctx.transaction():
            ctx.save("read_plan", deepcopy(row))
            ctx.audit_event(actor, wid, "query.bind" if spec is not None else "query.unbind",
                            app_id, {"revision": row["revision"], "alias": alias})
        return row

    def catalog(self, wid, actor):
        """Public query inputs use the published schema, never the draft or source config."""
        ctx = self.ctx
        ctx.require(actor, wid, "viewer")
        schema = published_ontology_row(ctx, wid) or {}
        objects = schema.get("objects", {})
        apps = {a["id"]: a for a in ctx.repo.list("application", wid)}
        entries = []
        for row in ctx.repo.list("read_plan", wid):
            spec = row.get("spec")
            query = apps.get(row["app_id"], {}).get("queries", {}).get(row["alias"])
            if not spec or not query:
                continue
            allowed = actor in spec["readers"]
            entry = dict(app_id=row["app_id"], alias=row["alias"], allowed=allowed,
                         revision=row["revision"], object_type=query.get("object_type", ""),
                         inputs=[], targets=[])
            if allowed:
                props = objects.get(query["object_type"], {}).get("properties", {})
                window = spec.get("window") or {}
                for name, expr in spec.get("params", {}).items():
                    prop, _, op = expr.partition("__")
                    kind = props.get(prop, {}).get("type", "string")
                    if name in (window.get("start"), window.get("end")):
                        kind = "date"
                    entry["inputs"].append(dict(name=name, property=prop, op=op or "eq", type=kind))
                pending = list(spec.get("joins", {}).values())
                for join in pending:
                    target = join["target"]["object_type"]
                    if target not in entry["targets"]:
                        entry["targets"].append(target)
                    pending.extend(join.get("joins", {}).values())
                entry["allow_agent"] = spec.get("allow_agent", False)
                entry["aggregate"] = spec.get("aggregate") is not None
                entry["window_days"] = window.get("days")
            entries.append(entry)
        return dict(plans=entries, objects=objects, relations=schema.get("relations", {}),
                    version=schema.get("version"))

    def inspect(self, wid, app_id, actor, alias):
        self.ctx.require(actor, wid, "owner")
        return deepcopy(self.ctx.repo.get("read_plan", wid, digest([app_id, alias]))) or {"spec": None}

    @guarded
    def run(self, wid, app_id, actor, query, params, cursor, explain, agent, expected_revision=None):
        ctx = self.ctx
        row = ctx.repo.get("read_plan", wid, digest([app_id, query.alias]))
        if not row or row["spec"] is None:
            if expected_revision is not None:
                raise QueryNotConfiguredError(
                    "external query is not configured; bind a read plan")
            if params or cursor is not None or explain or agent:
                raise QueryNotConfiguredError(
                    "external query is not configured; bind a read plan")
            return None
        spec = row["spec"]
        info = dict(revision=row["revision"], trace_id=ctx.id_factory(), alias=query.alias,
                    status="failed", agent=agent, explain=explain)
        started = time.monotonic()
        plan = None
        try:
            # Authorization comes before any revision/binding detail: a revoked
            # reader must learn "denied", never whether a newer plan exists.
            if actor not in spec["readers"] or (agent and not spec.get("allow_agent")):
                raise AccessDeniedError("external query not authorized")
            if expected_revision is not None and row["revision"] != expected_revision:
                raise QueryBindingChangedError(
                    "external query binding changed; refresh the query catalog")
            try:
                plan = Plan(ctx, wid, query, spec)
            except QueryBindingChangedError:
                raise
            except QueryFieldMismatchError:
                raise
            except ValidationError as exc:
                raise QueryBindingChangedError(
                    "binding changed; republish the plan (" + str(exc) + ")") from None
            if plan.fingerprint != row["fingerprint"]:
                raise QueryBindingChangedError(
                    "binding changed; republish the plan")
            if not SLOTS.acquire(blocking=False):
                raise ConnectorError("external query capacity exhausted")
            try:
                result = plan.execute(actor, params, cursor, explain, row["revision"])
            finally:
                SLOTS.release()
            info["status"] = "ok"
            result["meta"].update(info)
            info["steps"] = result["meta"]["steps"]
            info["consistency_detail"] = result["meta"].get("consistency_detail")
            return result
        except Exception as exc:
            details = classify(exc)
            info.update(error_code=details["code"],
                        retryable=details["retryable"],
                        error_type=details["type"])
            failed_step = getattr(plan, "last_step", None) if plan is not None else None
            if isinstance(failed_step, dict):
                info["failure_step"] = {
                    key: failed_step.get(key) for key in (
                        "object_type", "source_id", "source_name", "kind",
                        "asset", "operation", "path", "limit", "rows",
                        "elapsed_ms", "read_at", "cache_hit",
                    )
                }
            raise
        finally:
            info["duration_ms"] = round(
                (time.monotonic() - started) * 1000, 2)
            ctx.audit_event(actor, wid, "query.external", app_id, info)
