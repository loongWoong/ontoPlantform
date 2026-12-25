"""Versioned metric computation, goal bindings and authorized drilldown (M06.3)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..errors import NotFoundError, ValidationError
from .common import ApplicationContext

METRIC_ANALYTICS_SCHEMA = "onto.metric-compute/1"
CONFIG_KIND = "metric_analytics_config"
GOAL_KIND = "metric_goal"
RESULT_KIND = "metric_compute_result"
_MISSING_POLICIES = {"mark_incomplete", "skip", "fail"}
_GRANULARITIES = {"total", "raw", "hour", "day", "month"}


def metric_compute_contract() -> dict:
    return {
        "schema": METRIC_ANALYTICS_SCHEMA,
        "compute": "metric.compute(metric_version, window, dimensions[], goal_ref?) -> values[], unit, completeness",
        "config": "dimensions, granularity, dedupe_key, unit/source_unit/factor, timezone, denominator_field, missing_policy, expected scope",
        "goal": "goal_ref binds metric version, target, period, direction, tolerance; actual/target/gap/formula/watermark",
        "accuracy": "Decimal aggregation and HALF_UP rounding; conversion from source_unit to unit once; no float approximation for money",
        "missing": "zero denominator -> not computable; missing expected group -> value null and incomplete, never zero-filled or announced as met",
        "drilldown": "result_ref rows are re-authorized and filtered through security on read",
        "permission": "viewer compute/read; editor configure/create goal",
        "errors": ["validation", "not_found", "access_denied"],
    }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def _decimal(value, label="value") -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValidationError(f"{label} must be a decimal value")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationError(f"{label} must be a decimal value") from None
    if not result.is_finite():
        raise ValidationError(f"{label} must be finite")
    return result


def _parse_dt(value, tz: ZoneInfo | timezone = timezone.utc) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValidationError(f"invalid RFC3339 timestamp {value!r}") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(timezone.utc)


def _round_decimal(value: Decimal | None, precision: int):
    if value is None:
        return None, None
    quantum = Decimal(1).scaleb(-precision)
    rounded = value.quantize(quantum, rounding=ROUND_HALF_UP)
    number = int(rounded) if precision == 0 else float(rounded)
    return number, format(rounded, "f")


class MetricAnalytics:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return metric_compute_contract()

    def _rows(self, workspace_id: str, key: str) -> list[dict]:
        return sorted([row for row in self._ctx.repo.list("metric", workspace_id)
                       if row.get("key") == key],
                      key=lambda row: int(row.get("version") or 0))

    def _resolve_metric(self, workspace_id: str, metric_version) -> dict:
        rows = list(self._ctx.repo.list("metric", workspace_id))
        if isinstance(metric_version, dict):
            key = str(metric_version.get("key") or "")
            version = metric_version.get("version")
            ident = metric_version.get("id")
            if ident:
                found = next((row for row in rows if row.get("id") == ident), None)
                if found:
                    return found
            if key:
                versions = sorted([row for row in rows if row.get("key") == key],
                                  key=lambda row: int(row.get("version") or 0))
                if version is not None:
                    version = int(version)
                    found = next((row for row in versions if row.get("version") == version), None)
                    if found:
                        return found
                elif versions:
                    return versions[-1]
            raise NotFoundError(f"metric not found: {metric_version!r}")
        if not isinstance(metric_version, str) or not metric_version.strip():
            raise ValidationError("metric_version is required")
        text = metric_version.strip()
        found = next((row for row in rows if row.get("id") == text), None)
        if found:
            return found
        if text.startswith("metric:"):
            ident = text.split(":", 1)[1]
            found = next((row for row in rows if row.get("id") == ident), None)
            if found:
                return found
        key, version = text, None
        for marker in ("@v", "@", ":v", ":"):
            if marker in text:
                left, right = text.rsplit(marker, 1)
                if right.isdigit():
                    key, version = left, int(right)
                    break
        versions = sorted([row for row in rows if row.get("key") == key],
                          key=lambda row: int(row.get("version") or 0))
        if not versions:
            raise NotFoundError(f"metric not found: {metric_version!r}")
        if version is None:
            return versions[-1]
        found = next((row for row in versions if row.get("version") == version), None)
        if found is None:
            raise NotFoundError(f"metric {key!r} version {version} not found")
        return found

    def _spec(self, workspace_id: str, object_type: str) -> dict:
        from .common import published_ontology_row
        ontology = published_ontology_row(self._ctx, workspace_id)
        if ontology is None:
            raise ValidationError("workspace has no published ontology")
        spec = (ontology.get("objects") or {}).get(object_type)
        if not isinstance(spec, dict):
            raise ValidationError(f"object type {object_type!r} is not defined")
        return spec

    def _default_config(self, metric: dict) -> dict:
        return {"metric_key": metric.get("key"), "metric_version": metric.get("version"),
                "dimensions": list(metric.get("dimensions") or []),
                "granularity": "total", "dedupe_key": ["$id"], "unit": metric.get("unit") or "",
                "source_unit": metric.get("unit") or "", "conversion_factor": "1",
                "timezone": "UTC", "denominator_field": None,
                "missing_policy": "mark_incomplete", "expected_dimensions": {},
                "expected_groups": [], "goal_ref": None, "revision": 0}

    def configure(self, workspace_id: str, actor: str, metric_key: str,
                  version: int | None = None, config: dict | None = None, **changes) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        rows = self._rows(workspace_id, metric_key)
        if not rows:
            raise NotFoundError(f"metric not found: {metric_key!r}")
        metric = rows[-1] if version is None else next(
            (row for row in rows if row.get("version") == version), None)
        if metric is None:
            raise NotFoundError(f"metric {metric_key!r} version {version} not found")
        incoming = dict(config or {})
        incoming.update(changes)
        previous = self._ctx.repo.get(CONFIG_KIND, workspace_id,
            f"{metric_key}@v{metric.get('version')}") or self._default_config(metric)
        merged = dict(previous)
        merged.update(incoming)
        spec = self._spec(workspace_id, str(metric.get("object_type") or ""))
        props = spec.get("properties") or {}
        dimensions = merged.get("dimensions")
        if not isinstance(dimensions, list):
            raise ValidationError("dimensions must be a list")
        for name in dimensions:
            if name not in props:
                raise ValidationError(f"dimension {name!r} is not a property of the object type")
        if merged.get("granularity") not in _GRANULARITIES:
            raise ValidationError(f"granularity must be one of {sorted(_GRANULARITIES)}")
        dedupe = merged.get("dedupe_key")
        if isinstance(dedupe, str):
            dedupe = [dedupe]
        if not isinstance(dedupe, list) or not dedupe:
            raise ValidationError("dedupe_key must be a non-empty list")
        for field in dedupe:
            if field != "$id" and field not in props:
                raise ValidationError(f"dedupe_key field {field!r} is not a property")
        merged["dedupe_key"] = dedupe
        try:
            tz = ZoneInfo(str(merged.get("timezone") or "UTC"))
        except ZoneInfoNotFoundError:
            raise ValidationError(f"unknown timezone {merged.get('timezone')!r}") from None
        merged["timezone"] = str(merged.get("timezone") or "UTC")
        if merged.get("denominator_field") is not None:
            if merged["denominator_field"] not in props:
                raise ValidationError("denominator_field is not a property")
            if props[merged["denominator_field"]].get("type") not in ("number", "integer"):
                raise ValidationError("denominator_field must be numeric")
        if merged.get("missing_policy") not in _MISSING_POLICIES:
            raise ValidationError(f"missing_policy must be one of {sorted(_MISSING_POLICIES)}")
        if "conversion_factor" in incoming and incoming.get("conversion_factor") not in (None, ""):
            factor = incoming.get("conversion_factor")
        elif incoming.get("source_unit") is not None or incoming.get("unit") is not None:
            if merged.get("source_unit") == "分" and merged.get("unit") == "元":
                factor = "0.01"
            elif merged.get("source_unit") == "元" and merged.get("unit") == "分":
                factor = "100"
            elif (merged.get("source_unit") == previous.get("source_unit")
                  and merged.get("unit") == previous.get("unit")):
                factor = previous.get("conversion_factor") or "1"
            else:
                factor = "1"
        else:
            factor = merged.get("conversion_factor")
        if factor in (None, ""):
            factor = "1"
        factor_dec = _decimal(factor, "conversion_factor")
        if factor_dec <= 0:
            raise ValidationError("conversion_factor must be positive")
        merged["conversion_factor"] = format(factor_dec, "f")
        expected_dims = merged.get("expected_dimensions") or {}
        if not isinstance(expected_dims, dict):
            raise ValidationError("expected_dimensions must be an object")
        for dim, values in expected_dims.items():
            if dim not in dimensions:
                raise ValidationError(f"expected dimension {dim!r} is not configured")
            if not isinstance(values, list) or not values:
                raise ValidationError("expected_dimensions values must be non-empty lists")
        expected_groups = merged.get("expected_groups") or []
        if not isinstance(expected_groups, list):
            raise ValidationError("expected_groups must be a list")
        for group in expected_groups:
            if not isinstance(group, dict):
                raise ValidationError("expected_groups entries must be objects")
            for dim in group:
                if dim not in dimensions:
                    raise ValidationError(f"expected group dimension {dim!r} is not configured")
        record = {"id": f"{metric_key}@v{metric.get('version')}", "workspace_id": workspace_id,
                  "metric_key": metric_key, "metric_version": metric.get("version"),
                  "dimensions": dimensions, "granularity": merged["granularity"],
                  "dedupe_key": dedupe, "unit": str(merged.get("unit") or ""),
                  "source_unit": str(merged.get("source_unit") or ""),
                  "conversion_factor": merged["conversion_factor"],
                  "timezone": merged["timezone"],
                  "denominator_field": merged.get("denominator_field"),
                  "missing_policy": merged["missing_policy"],
                  "expected_dimensions": deepcopy(expected_dims),
                  "expected_groups": deepcopy(expected_groups),
                  "goal_ref": merged.get("goal_ref"),
                  "revision": int(previous.get("revision") or 0) + 1,
                  "updated_at": self._ctx.clock(), "updated_by": actor}
        self._ctx.repo.put(CONFIG_KIND, workspace_id, record["id"], record)
        return record

    def get_config(self, workspace_id: str, actor: str, metric_version) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        metric = self._resolve_metric(workspace_id, metric_version)
        return self._ctx.repo.get(CONFIG_KIND, workspace_id,
            f"{metric.get('key')}@v{metric.get('version')}") or self._default_config(metric)

    def create_goal(self, workspace_id: str, actor: str, name: str, metric_version,
                    target, period, *, direction: str = "higher_is_better",
                    tolerance="0", unit: str | None = None,
                    dimensions: list[str] | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("goal name is required")
        if direction not in ("higher_is_better", "lower_is_better"):
            raise ValidationError("direction must be higher_is_better or lower_is_better")
        metric = self._resolve_metric(workspace_id, metric_version)
        target_dec = _decimal(target, "target")
        tolerance_dec = _decimal(tolerance, "tolerance")
        if tolerance_dec < 0:
            raise ValidationError("tolerance must be non-negative")
        if isinstance(period, str):
            period_norm = {"label": period}
        elif isinstance(period, dict):
            period_norm = deepcopy(period)
        else:
            raise ValidationError("period must be an object or label")
        goal_ref = "metric_goal_" + self._ctx.id_factory()
        record = {"id": goal_ref, "goal_ref": goal_ref, "workspace_id": workspace_id,
                  "name": name.strip(), "metric_key": metric.get("key"),
                  "metric_version": metric.get("version"),
                  "target": format(target_dec, "f"), "tolerance": format(tolerance_dec, "f"),
                  "direction": direction, "unit": unit if unit is not None else metric.get("unit"),
                  "period": period_norm, "dimensions": list(dimensions or []),
                  "created_at": self._ctx.clock(), "created_by": actor}
        self._ctx.repo.put(GOAL_KIND, workspace_id, goal_ref, record)
        self._ctx.audit_event(actor, workspace_id, "metric.goal_created", goal_ref,
                              {"metric": metric.get("key"), "version": metric.get("version")})
        return record

    def get_goal(self, workspace_id: str, actor: str, goal_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(GOAL_KIND, workspace_id, goal_ref)
        if row is None:
            raise NotFoundError(f"goal not found: {goal_ref!r}")
        return row

    def list_goals(self, workspace_id: str, actor: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        return self._ctx.repo.list(GOAL_KIND, workspace_id)

    def _normalize_window(self, raw, metric: dict, config: dict, goal: dict | None) -> tuple[dict, datetime | None, datetime | None]:
        tz = ZoneInfo(config.get("timezone") or "UTC")
        if raw is None and goal and isinstance(goal.get("period"), dict):
            raw = goal.get("period")
        start = end = None
        if raw is None:
            pass
        elif isinstance(raw, (list, tuple)) and len(raw) == 2:
            start, end = raw
        elif isinstance(raw, str):
            start = raw
        elif isinstance(raw, dict):
            start = raw.get("start", raw.get("from", raw.get("begin")))
            end = raw.get("end", raw.get("to", raw.get("until", raw.get("at"))))
            if raw.get("seconds") is not None and end is None:
                end = self._ctx.clock()
                start = _parse_dt(end, tz) - timedelta(seconds=int(raw["seconds"]))
            elif end is not None and start is None and metric.get("window_seconds"):
                start = _parse_dt(end, tz) - timedelta(seconds=int(metric["window_seconds"]))
        else:
            raise ValidationError("window must be an object, [start,end] or timestamp")
        start_dt = _parse_dt(start, tz) if start not in (None, "") else None
        end_dt = _parse_dt(end, tz) if end not in (None, "") else None
        if start_dt and end_dt and start_dt > end_dt:
            raise ValidationError("window start must not be after end")
        return {"start": start_dt.isoformat() if start_dt else None,
                "end": end_dt.isoformat() if end_dt else None,
                "timezone": str(config.get("timezone") or "UTC")}, start_dt, end_dt

    def _dedupe(self, rows: list[dict], keys: list[str]) -> tuple[list[dict], int]:
        chosen: dict[tuple, dict] = {}
        missing = 0
        for obj in rows:
            props = obj.get("properties") or {}
            values = []
            for key in keys:
                value = obj.get("id") if key == "$id" else props.get(key)
                if value is None:
                    missing += 1
                    values = None
                    break
                values.append(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str))
            if values is None:
                continue
            k = tuple(values)
            previous = chosen.get(k)
            if previous is None or (str(obj.get("updated_at") or ""), str(obj.get("id") or "")) >= (
                    str(previous.get("updated_at") or ""), str(previous.get("id") or "")):
                chosen[k] = obj
        return list(chosen.values()), len(rows) - len(chosen) - missing

    @staticmethod
    def _bucket(dt: datetime, tz: ZoneInfo, granularity: str) -> str:
        local = dt.astimezone(tz)
        if granularity == "hour":
            return local.strftime("%Y-%m-%dT%H:00%z")
        if granularity == "month":
            return local.strftime("%Y-%m")
        if granularity == "day":
            return local.date().isoformat()
        return ""

    def _aggregate(self, rows: list[dict], metric: dict, config: dict,
                   tz: ZoneInfo) -> dict:
        aggregation = str(metric.get("aggregation") or "count")
        precision = int(metric.get("precision") or 0)
        factor = Decimal(str(config.get("conversion_factor") or "1"))
        field = metric.get("field")
        nulls = invalid = 0
        values: list[Decimal] = []
        if aggregation == "count":
            numerator = Decimal(len(rows))
            included = len(rows)
        else:
            included = 0
            for obj in rows:
                raw = (obj.get("properties") or {}).get(field)
                if raw is None:
                    nulls += 1
                    continue
                try:
                    dec = _decimal(raw, field)
                except ValidationError:
                    invalid += 1
                    continue
                values.append(dec * factor)  # converted exactly once
                included += 1
            if not values:
                numerator = None
            elif aggregation == "sum":
                numerator = sum(values, Decimal(0))
            elif aggregation == "avg":
                numerator = sum(values, Decimal(0)) / Decimal(len(values))
            elif aggregation == "min":
                numerator = min(values)
            elif aggregation == "max":
                numerator = max(values)
            else:
                raise ValidationError(f"unsupported aggregation {aggregation!r}")
        denominator = None
        denom_raw = config.get("denominator_field")
        if denom_raw:
            denom_vals: list[Decimal] = []
            for obj in rows:
                raw = (obj.get("properties") or {}).get(denom_raw)
                if raw is None:
                    continue
                try:
                    denom_vals.append(_decimal(raw, denom_raw))
                except ValidationError:
                    invalid += 1
            denominator = sum(denom_vals, Decimal(0)) if denom_vals else Decimal(0)
        if numerator is None:
            return {"value": None, "value_exact": None, "computable": False,
                    "status": "no_data", "rows": len(rows), "included_values": included,
                    "null_values": nulls, "invalid_values": invalid,
                    "denominator": None}
        if denominator is not None:
            if denominator == 0:
                return {"value": None, "value_exact": None, "computable": False,
                        "status": "not_computable", "rows": len(rows),
                        "included_values": included, "null_values": nulls,
                        "invalid_values": invalid, "denominator": format(denominator, "f")}
            result = numerator / denominator
        else:
            result = numerator
        number, exact = _round_decimal(result, precision)
        return {"value": number, "value_exact": exact, "computable": True,
                "status": "ok", "rows": len(rows), "included_values": included,
                "null_values": nulls, "invalid_values": invalid,
                "denominator": format(denominator, "f") if denominator is not None else None}

    def _expected_groups(self, config: dict, dimensions: list[str]) -> list[dict]:
        expected = []
        for group in config.get("expected_groups") or []:
            expected.append({dim: group.get(dim) for dim in dimensions})
        dims = config.get("expected_dimensions") or {}
        if dims:
            import itertools
            names = [dim for dim in dimensions if dim in dims]
            if names and len(names) == len(dimensions):
                for combo in itertools.product(*(dims[name] for name in names)):
                    expected.append(dict(zip(names, combo)))
        # De-duplicate while preserving deterministic ordering.
        seen, unique = set(), []
        for group in expected:
            key = json.dumps(group, sort_keys=True, ensure_ascii=False, default=str)
            if key not in seen:
                seen.add(key); unique.append(group)
        return unique

    def compute(self, workspace_id: str, actor: str, metric_version,
                window=None, dimensions=None, goal_ref: str | None = None,
                predicate=None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        metric = self._resolve_metric(workspace_id, metric_version)
        key, version = metric.get("key"), metric.get("version")
        config = self._ctx.repo.get(CONFIG_KIND, workspace_id, f"{key}@v{version}") \
            or self._default_config(metric)
        tz = ZoneInfo(str(config.get("timezone") or "UTC"))
        goal = None
        if goal_ref is not None:
            goal = self.get_goal(workspace_id, actor, goal_ref)
            if goal.get("metric_key") != key or int(goal.get("metric_version") or 0) != int(version):
                raise ValidationError("goal is bound to a different metric version")
        elif config.get("goal_ref"):
            goal = self._ctx.repo.get(GOAL_KIND, workspace_id, config["goal_ref"])
        requested_dims = list(config.get("dimensions") or []) if dimensions is None else list(dimensions)
        for name in requested_dims:
            if name not in (config.get("dimensions") or []):
                raise ValidationError(f"dimension {name!r} is not configured for this metric")
        window_norm, start_dt, end_dt = self._normalize_window(window, metric, config, goal)
        objects = self._ctx.gateway_for(workspace_id).find_objects(metric.get("object_type") or "")
        if self._ctx.security is not None:
            objects = self._ctx.security.filter_objects(
                workspace_id, actor, objects, resource_type=metric.get("object_type") or "")
        if predicate is not None:
            # Pre-aggregation detail filter: evaluate the typed object
            # predicate over authorized runtime objects before any grouping.
            filtered, cursor = [], None
            while True:
                page = self._platform.objects.query(
                    workspace_id, actor, metric.get("object_type") or "", predicate,
                    None, cursor, limit=500, paths=[{"kind": "runtime"}])
                filtered.extend(row.get("object") for row in page.get("rows") or [])
                cursor = page.get("next_cursor")
                if not cursor:
                    break
            objects = [obj for obj in filtered if isinstance(obj, dict)]
        time_field = metric.get("time_field")
        considered, excluded_window, missing_time, invalid_time = [], 0, 0, 0
        for obj in objects:
            if time_field and (start_dt or end_dt):
                raw = (obj.get("properties") or {}).get(time_field)
                if raw is None:
                    missing_time += 1
                    continue
                try:
                    stamp = _parse_dt(raw, tz)
                except ValidationError:
                    invalid_time += 1
                    continue
                if (start_dt and stamp < start_dt) or (end_dt and stamp > end_dt):
                    excluded_window += 1
                    continue
            considered.append(obj)
        deduped, duplicates_removed = self._dedupe(considered, list(config.get("dedupe_key") or ["$id"]))
        granularity = str(config.get("granularity") or "total")
        buckets: dict[str, list[dict]] = {}
        bucket_keys: dict[str, dict] = {}
        if requested_dims or granularity in ("hour", "day", "month"):
            for obj in deduped:
                props = obj.get("properties") or {}
                group = {dim: props.get(dim) for dim in requested_dims}
                if granularity in ("hour", "day", "month"):
                    if not time_field:
                        raise ValidationError("time granularity requires time_field")
                    raw = props.get(time_field)
                    if raw is None:
                        continue
                    try:
                        group["time_bucket"] = self._bucket(_parse_dt(raw, tz), tz, granularity)
                    except ValidationError:
                        continue
                encoded = json.dumps(group, sort_keys=True, ensure_ascii=False, default=str)
                buckets.setdefault(encoded, []).append(obj)
                bucket_keys[encoded] = group
        else:
            encoded = "{}"
            buckets[encoded] = deduped
            bucket_keys[encoded] = {}
        values = []
        expected = self._expected_groups(config, requested_dims) if requested_dims else []
        expected_seen = set()
        sorted_keys = sorted(buckets)
        for encoded in sorted_keys:
            group = bucket_keys[encoded]
            agg = self._aggregate(buckets[encoded], metric, config, tz)
            if expected:
                ekey = json.dumps(group, sort_keys=True, ensure_ascii=False, default=str)
                expected_seen.add(ekey)
            values.append({"dimensions": group, "group": group, **agg})
        missing_groups, unexpected_groups = [], []
        if expected:
            for group in expected:
                encoded = json.dumps(group, sort_keys=True, ensure_ascii=False, default=str)
                if encoded in expected_seen:
                    continue
                missing_groups.append(group)
                values.append({"dimensions": group, "group": group,
                               "value": None, "value_exact": None,
                               "computable": False, "status": "missing",
                               "rows": 0, "included_values": 0,
                               "null_values": 0, "invalid_values": 0,
                               "denominator": None, "missing": True})
            expected_keys = {json.dumps(group, sort_keys=True, ensure_ascii=False, default=str)
                             for group in expected}
            for group in bucket_keys.values():
                encoded = json.dumps(group, sort_keys=True, ensure_ascii=False, default=str)
                if encoded not in expected_keys:
                    unexpected_groups.append(group)
                    for row in values:
                        if row.get("dimensions") == group:
                            row["unexpected"] = True
        overall = self._aggregate(deduped, metric, config, tz)
        missing_policy = config.get("missing_policy") or "mark_incomplete"
        complete = not missing_groups and not unexpected_groups and invalid_time == 0
        ratio = None
        if expected:
            ratio = float(Decimal(len(expected) - len(missing_groups)) / Decimal(len(expected)))
        elif invalid_time or invalid_time:
            complete = False
        completeness = {"complete": complete, "expected_groups": len(expected),
                        "observed_groups": len(buckets), "missing_groups": missing_groups,
                        "unexpected_groups": unexpected_groups, "scope_ratio": ratio,
                        "rows_total": len(objects), "rows_considered": len(considered),
                        "rows_excluded_window": excluded_window,
                        "rows_missing_time": missing_time,
                        "rows_invalid_time": invalid_time,
                        "duplicates_removed": duplicates_removed,
                        "deduplicated_rows": len(deduped),
                        "null_values": overall.get("null_values", 0),
                        "invalid_values": overall.get("invalid_values", 0),
                        "missing_policy": missing_policy}
        if missing_policy == "fail" and not complete:
            raise ValidationError(
                "metric scope is incomplete under missing_policy=fail: "
                f"missing_groups={len(missing_groups)}, invalid_time={invalid_time}")
        watermark = {"time_field": time_field, "start": window_norm.get("start"),
                     "end": window_norm.get("end"), "max": None, "min": None}
        if time_field:
            stamps = []
            for obj in deduped:
                raw = (obj.get("properties") or {}).get(time_field)
                if raw is None:
                    continue
                try:
                    stamps.append(_parse_dt(raw, tz))
                except ValidationError:
                    pass
            if stamps:
                watermark["max"] = max(stamps).isoformat()
                watermark["min"] = min(stamps).isoformat()
        goal_view = None
        if goal is not None:
            target = _decimal(goal.get("target"), "target")
            tolerance = _decimal(goal.get("tolerance") or "0", "tolerance")
            actual = overall.get("value")
            if actual is None or not overall.get("computable"):
                met, status, gap = False, "not_computable", None
            elif not complete:
                met, status, gap = False, "incomplete", None
            else:
                actual_dec = _decimal(actual, "actual")
                gap = actual_dec - target
                if goal.get("direction") == "lower_is_better":
                    met = actual_dec <= target + tolerance
                else:
                    met = actual_dec >= target - tolerance
                status = "met" if met else "not_met"
            goal_view = {"goal_ref": goal.get("goal_ref"), "name": goal.get("name"),
                         "metric_key": key, "metric_version": version,
                         "target": float(target), "target_exact": format(target, "f"),
                         "actual": actual, "gap": float(gap) if gap is not None else None,
                         "gap_exact": format(gap, "f") if gap is not None else None,
                         "direction": goal.get("direction"), "tolerance": float(tolerance),
                         "period": goal.get("period"), "met": met,
                         "announced": bool(met), "status": status,
                         "goal_met": bool(met)}
        formula = self._formula(metric, config, requested_dims)
        result_ref = "metric_result_" + self._ctx.id_factory()
        public_values = deepcopy(values)
        stored_values = deepcopy(values)
        # Store authorized object references separately for later drilldown.
        group_rows = {}
        for index, row in enumerate(stored_values):
            group = row.get("dimensions") or {}
            if not row.get("missing"):
                match = []
                for enc in sorted_keys:
                    if bucket_keys[enc] == group:
                        match = buckets[enc]
                        break
                group_rows[str(index)] = [f"{obj.get('type')}/{obj.get('id')}" for obj in match]
        record = {"id": result_ref, "result_ref": result_ref,
                  "workspace_id": workspace_id, "actor": actor,
                  "metric_key": key, "metric_version": version,
                  "object_type": metric.get("object_type"),
                  "window": window_norm, "dimensions": requested_dims,
                  "detail_filter": deepcopy(predicate),
                  "values": stored_values, "overall": overall,
                  "unit": str(config.get("unit") or metric.get("unit") or ""),
                  "completeness": completeness, "goal": goal_view,
                  "formula": formula, "watermark": watermark,
                  "read_at": self._ctx.clock(), "group_rows": group_rows}
        self._ctx.repo.put(RESULT_KIND, workspace_id, result_ref, record)
        return {"schema": METRIC_ANALYTICS_SCHEMA, "result_ref": result_ref,
                "metric_key": key, "metric_version": version,
                "metric_ref": f"{key}@v{version}", "values": public_values,
                "overall": overall,
                "unit": str(config.get("unit") or metric.get("unit") or ""),
                "completeness": completeness, "goal": goal_view,
                "formula": formula, "watermark": watermark,
                "window": window_norm, "dimensions": requested_dims,
                "precision": int(metric.get("precision") or 0),
                "detail_filter": deepcopy(predicate),
                "read_at": record["read_at"]}

    @staticmethod
    def _formula(metric: dict, config: dict, dimensions: list[str]) -> str:
        field = metric.get("field")
        aggregation = metric.get("aggregation") or "count"
        formula = f"count({metric.get('object_type')})" if aggregation == "count" else \
            f"{aggregation}({metric.get('object_type')}.{field})"
        if config.get("source_unit") and config.get("unit") and config.get("source_unit") != config.get("unit"):
            formula += f" [convert {config.get('source_unit')}->{config.get('unit')} x{config.get('conversion_factor')} once]"
        if config.get("denominator_field"):
            formula += f" / sum({metric.get('object_type')}.{config.get('denominator_field')})"
        if dimensions:
            formula += " group by " + ", ".join(dimensions)
        if metric.get("time_field"):
            formula += f" time_field={metric.get('time_field')}"
        return formula

    def drilldown(self, workspace_id: str, actor: str, result_ref: str,
                  group_index: int = 0, limit: int = 100) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        record = self._ctx.repo.get(RESULT_KIND, workspace_id, result_ref)
        if record is None:
            raise NotFoundError(f"metric result not found: {result_ref!r}")
        if type(group_index) is not int or group_index < 0 or group_index >= len(record["values"]):
            raise ValidationError("group_index is out of range")
        refs = (record.get("group_rows") or {}).get(str(group_index)) or []
        gateway = self._ctx.gateway_for(workspace_id)
        rows = []
        for ref in refs[:max(0, int(limit))]:
            obj = gateway.get_object(ref)
            if obj is None:
                continue
            rows.append(obj)
        if self._ctx.security is not None:
            rows = self._ctx.security.filter_objects(
                workspace_id, actor, rows,
                resource_type=str(record.get("object_type") or ""))
        return {"result_ref": result_ref, "metric_key": record.get("metric_key"),
                "metric_version": record.get("metric_version"),
                "group_index": group_index,
                "group": record["values"][group_index].get("dimensions"),
                "rows": rows, "returned": len(rows), "total": len(refs),
                "authorized": True}


__all__ = ["MetricAnalytics", "metric_compute_contract", "METRIC_ANALYTICS_SCHEMA",
           "CONFIG_KIND", "GOAL_KIND", "RESULT_KIND"]
