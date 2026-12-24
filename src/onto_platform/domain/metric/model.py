"""Declarative business metric definitions (R01).

A metric names one aggregate over the properties of one object type. Every
edit creates a new immutable version; a computation always records the exact
definition version, time window, null rule and sample counts it used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field as dc_field

AGGREGATIONS = ("count", "sum", "avg", "min", "max")
NULL_HANDLING = ("skip", "zero")
_NUMERIC_AGGREGATIONS = frozenset({"sum", "avg", "min", "max"})
_SCALAR_TYPES = frozenset({"string", "number", "integer", "boolean", "datetime", "date"})
_KEY = re.compile(r"^[A-Za-z0-9_]+$")


@dataclass(slots=True)
class MetricDefinition:
    id: str = ""
    workspace_id: str = ""
    key: str = ""
    name: str = ""
    description: str = ""
    object_type: str = ""
    aggregation: str = "count"
    field: str | None = None
    unit: str = ""
    precision: int = 0
    dimensions: list[str] = dc_field(default_factory=list)
    time_field: str | None = None
    window_seconds: int | None = None
    null_handling: str = "skip"
    version: int = 1
    created_by: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id, "workspace_id": self.workspace_id,
            "key": self.key, "name": self.name, "description": self.description,
            "object_type": self.object_type, "aggregation": self.aggregation,
            "field": self.field, "unit": self.unit, "precision": self.precision,
            "dimensions": list(self.dimensions),
            "time_field": self.time_field, "window_seconds": self.window_seconds,
            "null_handling": self.null_handling, "version": self.version,
            "created_by": self.created_by,
            "created_at": self.created_at, "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "MetricDefinition":
        data = data or {}
        dimensions = data.get("dimensions") or []
        return cls(
            id=str(data.get("id") or ""),
            workspace_id=str(data.get("workspace_id") or ""),
            key=str(data.get("key") or ""),
            name=str(data.get("name") or ""),
            description=str(data.get("description") or ""),
            object_type=str(data.get("object_type") or ""),
            aggregation=str(data.get("aggregation") or "count"),
            field=(None if data.get("field") in (None, "")
                   else str(data.get("field"))),
            unit=str(data.get("unit") or ""),
            precision=data.get("precision", 0),
            dimensions=list(dimensions) if isinstance(dimensions, list) else dimensions,
            time_field=(None if data.get("time_field") in (None, "")
                        else str(data.get("time_field"))),
            window_seconds=data.get("window_seconds"),
            null_handling=str(data.get("null_handling") or "skip"),
            version=data.get("version", 1),
            created_by=str(data.get("created_by") or ""),
            created_at=str(data.get("created_at") or ""),
            updated_at=str(data.get("updated_at") or ""),
        )


def validate_metric_definition(defn: MetricDefinition, object_spec: dict | None) -> list[str]:
    """Validate a definition against the active ontology's object shape."""
    problems: list[str] = []
    if not defn.key or not _KEY.fullmatch(defn.key):
        problems.append(f"key {defn.key!r} is not an identifier")
    if not defn.name.strip():
        problems.append("name must not be empty")
    if not defn.object_type:
        problems.append("object_type is required")
        return problems
    if object_spec is None:
        problems.append(f"object type {defn.object_type!r} is not defined in the ontology")
        return problems
    props = object_spec.get("properties") or {}
    if not isinstance(props, dict):
        problems.append("object type has malformed properties")
        props = {}
    if defn.aggregation not in AGGREGATIONS:
        problems.append(
            f"aggregation {defn.aggregation!r} not in {list(AGGREGATIONS)}")
    if defn.aggregation == "count":
        if defn.field:
            problems.append("count must not declare a field; it counts objects")
        if defn.null_handling != "skip":
            problems.append("count does not accept null_handling; use skip")
    else:
        if not defn.field:
            problems.append(f"aggregation {defn.aggregation} requires a field")
        elif defn.field not in props:
            problems.append(
                f"field {defn.field!r} is not a property of {defn.object_type}")
        elif props[defn.field].get("type") not in ("number", "integer"):
            problems.append(
                f"field {defn.field!r} must be number or integer for {defn.aggregation}")
    if type(defn.precision) is not int or not 0 <= defn.precision <= 12:
        problems.append("precision must be an integer between 0 and 12")
    if not isinstance(defn.unit, str):
        problems.append("unit must be a string")
    if defn.null_handling not in NULL_HANDLING:
        problems.append(
            f"null_handling {defn.null_handling!r} not in {list(NULL_HANDLING)}")
    if not isinstance(defn.dimensions, list):
        problems.append("dimensions must be a list")
    else:
        seen: set[str] = set()
        for name in defn.dimensions:
            if not isinstance(name, str) or not name:
                problems.append("dimensions must contain non-empty property names")
                continue
            if name in seen:
                problems.append(f"duplicate dimension {name!r}")
            seen.add(name)
            if name not in props:
                problems.append(
                    f"dimension {name!r} is not a property of {defn.object_type}")
            elif props[name].get("type") not in _SCALAR_TYPES:
                problems.append(
                    f"dimension {name!r} must be a scalar property")
    if defn.time_field is not None:
        if not isinstance(defn.time_field, str) or not defn.time_field:
            problems.append("time_field must be a property name")
        elif defn.time_field not in props:
            problems.append(
                f"time_field {defn.time_field!r} is not a property of {defn.object_type}")
        elif props[defn.time_field].get("type") not in ("datetime", "date"):
            problems.append(
                f"time_field {defn.time_field!r} must be datetime or date")
    if defn.window_seconds is not None:
        if type(defn.window_seconds) is not int or defn.window_seconds <= 0:
            problems.append("window_seconds must be a positive integer")
        if not defn.time_field:
            problems.append("window_seconds requires time_field")
    if defn.time_field and defn.window_seconds is None:
        problems.append("time_field requires window_seconds")
    if type(defn.version) is not int or defn.version < 1:
        problems.append("version must be a positive integer")
    return problems


def metric_formula(defn: MetricDefinition) -> str:
    source = defn.object_type
    if defn.aggregation == "count":
        formula = f"count({source})"
    else:
        formula = f"{defn.aggregation}({source}.{defn.field})"
    if defn.null_handling == "zero" and defn.aggregation != "count":
        formula += " [null/missing as 0]"
    if defn.dimensions:
        formula += " group by " + ", ".join(defn.dimensions)
    if defn.time_field and defn.window_seconds:
        formula += f" where {defn.time_field} in last {defn.window_seconds}s"
    return formula
