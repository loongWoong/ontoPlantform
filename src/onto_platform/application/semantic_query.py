"""Owner-published, read-only plans for application queries.

A plan is scoped to one alias. Only values and a keyset cursor can vary at
run time. No external row is installed in the runtime or its change journal.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from collections import OrderedDict, defaultdict
from copy import deepcopy
from datetime import datetime
from functools import wraps
from dataclasses import dataclass
from threading import BoundedSemaphore, Lock

from ..domain.application.model import Application
from ..domain.data.model import ObjectMapping
from ..errors import AccessDeniedError, ConnectorError, PlatformError, ValidationError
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

    def scan(self, predicates, limit, deadline):
        where = [*self.fixed(), *predicates]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ConnectorError("query timed out")
        return self.reader.scan(Scan(tuple(dict.fromkeys(self.columns.values())),
                                     tuple(where), self.mapping.id_field, limit, remaining))

    def fixed(self):
        return [(k, "eq", scalar(v)) for k, v in self.mapping.filter.items()]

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
            "allow_agent", "cache_seconds", "window"}, "unknown plan option")
        self.ctx, self.wid, self.query, self.spec = ctx, wid, query, spec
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
        for item in query.expand:
            rel, direction = item["relation"], item["direction"]
            edge = ontology["relations"][rel]
            start, end = ("source", "target") if direction == "out" else ("target", "source")
            check(edge[start] == query.object_type, "relation direction mismatch")
            join = joins[rel]
            check(set(join) == {"local", "remote", "target"}, "invalid join")
            other = bind(ctx, wid, ontology, join["target"], edge[end])
            left, right = join["local"], join["remote"]
            check(left in self.root.columns and right in other.columns, "unmapped join key")
            self.edges.append((item, left, right, other))
        self.bindings = [self.root, *(e[3] for e in self.edges)]
        self.fingerprint = digest([query.to_dict(), ontology["id"], ontology.get("version"),
                                   ontology["objects"], ontology["relations"],
                                   [b.source for b in self.bindings]])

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
        if cursor is not None:
            check(type(cursor) in (int, str), "invalid cursor")
            where.append(self.root.predicate("$id__gt", cursor))
        meta = dict(read_only=True, consistency="independent_reads", steps=[],
                    limit=self.limit, next_cursor=None, complete=True)
        deadline = time.monotonic() + self.timeout / 1000

        def read(binding, filters, limit, join=None):
            start = time.monotonic()
            step = dict(object_type=binding.mapping.object_type, source_id=binding.source["id"],
                        asset=binding.mapping.asset, kind=binding.source["kind"],
                        operation="batch_lookup" if join else "scan", limit=limit,
                        operators=[op for _, op, _ in [*binding.fixed(), *filters]])
            meta["steps"].append(step)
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
                rows = binding.scan(filters, limit + 1, deadline)
                read_at = self.ctx.clock()
            else:
                rows, read_at = cached
            step["cache_hit"] = cached is not None
            if time.monotonic() > deadline:
                raise ConnectorError("query timed out")
            objects = binding.objects(rows)
            if len(rows) > limit:
                meta["complete"] = False
                if not join:
                    meta["next_cursor"] = rows[limit-1][binding.mapping.id_field]
            objects = objects[:limit]
            visible = authorize(objects)
            # Do not reveal inaccessible primary keys through pagination.
            if len(visible) != len(objects):
                raise AccessDeniedError("query exceeds authorized row scope")
            for raw, masked in zip(objects, visible):
                for prop, col in binding.columns.items():
                    if col in {f[0] for f in filters} and prop != "$id":
                        check(raw["properties"][prop] == masked["properties"].get(prop),
                              "masked fields cannot be used as predicates")
            if self.ttl and cached is None:
                CACHE.put(token, self.ttl, rows, read_at)
            step.update(rows=len(visible), read_at=read_at,
                        elapsed_ms=round((time.monotonic()-start)*1000, 2))
            return visible, rows[:limit]

        objects, raw = read(self.root, where, self.limit)
        expansions = []
        for item, left, right, other in self.edges:
            parents = defaultdict(list)
            for obj, row in zip(objects, raw):
                key = row[self.root.columns[left]]
                if key is not None:
                    if left != "$id":
                        check(obj["properties"].get(left) == key, "masked join key")
                    parents[key].append(obj["type"] + "/" + obj["id"])
            children, rows = read(other, [(other.columns[right], "in", list(parents))],
                                  self.cap, item)
            links = []
            for child, row in zip(children, rows):
                key = row[other.columns[right]]
                check(key in parents, "incompatible join key types")
                for ref in parents[key]:
                    check(len(links) < self.cap, "expansion exceeds edge budget")
                    links.append({"from": ref, "object": child})
            expansions.append({**item, "objects": links})
        return dict(query=self.query.alias, objects=objects, expand=expansions, meta=meta)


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
                         revision=row["revision"], inputs=[], targets=[])
            if allowed:
                props = objects.get(query["object_type"], {}).get("properties", {})
                window = spec.get("window") or {}
                for name, expr in spec.get("params", {}).items():
                    prop, _, op = expr.partition("__")
                    kind = props.get(prop, {}).get("type", "string")
                    if name in (window.get("start"), window.get("end")):
                        kind = "date"
                    entry["inputs"].append(dict(name=name, property=prop, op=op or "eq", type=kind))
                entry["targets"] = [j["target"]["object_type"] for j in spec.get("joins", {}).values()]
                entry["allow_agent"] = spec.get("allow_agent", False)
                entry["window_days"] = window.get("days")
            entries.append(entry)
        return dict(plans=entries, objects=objects, relations=schema.get("relations", {}),
                    version=schema.get("version"))

    def inspect(self, wid, app_id, actor, alias):
        self.ctx.require(actor, wid, "owner")
        return deepcopy(self.ctx.repo.get("read_plan", wid, digest([app_id, alias]))) or {"spec": None}

    @guarded
    def run(self, wid, app_id, actor, query, params, cursor, explain, agent):
        ctx = self.ctx
        row = ctx.repo.get("read_plan", wid, digest([app_id, query.alias]))
        if not row or row["spec"] is None:
            check(not (params or cursor is not None or explain or agent), "no virtual plan")
            return None
        spec = row["spec"]
        info = dict(revision=row["revision"], trace_id=ctx.id_factory(), alias=query.alias,
                    status="failed", agent=agent, explain=explain)
        try:
            if actor not in spec["readers"] or (agent and not spec.get("allow_agent")):
                raise AccessDeniedError("external query not authorized")
            plan = Plan(ctx, wid, query, spec)
            check(plan.fingerprint == row["fingerprint"], "binding changed; republish the plan")
            if not SLOTS.acquire(blocking=False):
                raise ConnectorError("external query capacity exhausted")
            try:
                result = plan.execute(actor, params, cursor, explain, row["revision"])
            finally:
                SLOTS.release()
            info["status"] = "ok"
            result["meta"].update(info)
            info["steps"] = result["meta"]["steps"]
            return result
        finally:
            ctx.audit_event(actor, wid, "query.external", app_id, info)
