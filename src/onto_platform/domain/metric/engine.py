"""Pure manual-recompute engine for declarative metrics."""

from __future__ import annotations

import json
import math
from collections import OrderedDict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from .model import MetricDefinition, metric_formula


def parse_time(value) -> datetime:
    """Parse a date/datetime into UTC; naive values are treated as UTC."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime.combine(value, time())
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("empty timestamp")
        if len(text) == 10:
            parsed = date.fromisoformat(text)
            dt = datetime.combine(parsed, time())
        else:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    else:
        raise ValueError("unsupported timestamp")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _number(value) -> bool:
    return (type(value) in (int, float) and math.isfinite(value))


def _round(value, precision: int):
    if value is None:
        return None
    quantum = Decimal(1).scaleb(-precision)
    rounded = Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP)
    return int(rounded) if precision == 0 else float(rounded)


def _reduce(defn: MetricDefinition, rows: list[dict]) -> tuple[object, int, int, int]:
    if defn.aggregation == "count":
        return _round(len(rows), defn.precision), len(rows), 0, 0
    values: list[float | int] = []
    nulls = invalid = 0
    for obj in rows:
        value = (obj.get("properties") or {}).get(defn.field)
        if value is None:
            nulls += 1
            if defn.null_handling == "zero":
                values.append(0)
            continue
        if not _number(value):
            invalid += 1
            continue
        values.append(value)
    if defn.aggregation == "sum":
        result = sum(values) if values else 0
    elif defn.aggregation == "avg":
        result = (sum(values) / len(values)) if values else None
    elif defn.aggregation == "min":
        result = min(values) if values else None
    elif defn.aggregation == "max":
        result = max(values) if values else None
    else:  # validated definitions cannot reach this branch
        result = None
    return _round(result, defn.precision), len(values), nulls, invalid


def evaluate_metric(defn: MetricDefinition, objects: list[dict], at: datetime) -> dict:
    """Evaluate over an already-authorized, immutable snapshot of objects."""
    at = parse_time(at)
    start = None
    rows: list[dict] = []
    missing_time = invalid_time = outside = 0
    if defn.time_field and defn.window_seconds:
        start = at - timedelta(seconds=defn.window_seconds)
        for obj in objects:
            raw = (obj.get("properties") or {}).get(defn.time_field)
            if raw is None:
                missing_time += 1
                continue
            try:
                stamp = parse_time(raw)
            except (TypeError, ValueError):
                invalid_time += 1
                continue
            if stamp < start or stamp > at:
                outside += 1
                continue
            rows.append(obj)
    else:
        rows = list(objects)

    value, included, nulls, invalid = _reduce(defn, rows)

    groups: list[dict] = []
    if defn.dimensions:
        buckets: "OrderedDict[str, list[dict]]" = OrderedDict()
        keys: dict[str, dict] = {}
        for obj in rows:
            props = obj.get("properties") or {}
            key = {name: props.get(name) for name in defn.dimensions}
            encoded = json.dumps(key, sort_keys=True, ensure_ascii=False, default=str)
            keys.setdefault(encoded, key)
            buckets.setdefault(encoded, []).append(obj)
        for encoded in sorted(buckets):
            group_rows = buckets[encoded]
            group_value, group_included, group_nulls, group_invalid = _reduce(
                defn, group_rows)
            groups.append({
                "group": keys[encoded], "value": group_value,
                "rows": len(group_rows), "included_values": group_included,
                "null_values": group_nulls, "invalid_values": group_invalid,
            })

    return {
        "value": value,
        "groups": groups,
        "rows_total": len(objects),
        "rows_considered": len(rows),
        "rows_excluded_window": outside,
        "rows_missing_time": missing_time,
        "rows_invalid_time": invalid_time,
        "included_values": included,
        "null_values": nulls,
        "invalid_values": invalid,
        "computed_at": at.isoformat(),
        "window": None if start is None else {
            "field": defn.time_field, "seconds": defn.window_seconds,
            "start": start.isoformat(), "end": at.isoformat(),
            "inclusive_end": True,
        },
        "formula": metric_formula(defn),
    }
