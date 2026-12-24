"""Business metric definitions and versioned, manually recomputable evaluation."""

from __future__ import annotations

from ..domain.metric.engine import evaluate_metric, parse_time
from ..domain.metric.model import MetricDefinition, validate_metric_definition
from ..errors import ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext, active_ontology_row


EDITABLE_FIELDS = (
    "name", "description", "object_type", "aggregation", "field", "unit",
    "precision", "dimensions", "time_field", "window_seconds", "null_handling",
)


def _by_key(rows: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(str(row.get("key") or ""), []).append(row)
    for versions in grouped.values():
        versions.sort(key=lambda row: int(row.get("version") or 0))
    return grouped


class MetricUseCases:
    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def _validate(self, workspace_id: str, defn: MetricDefinition) -> None:
        ontology = active_ontology_row(self._ctx, workspace_id)
        spec = ((ontology or {}).get("objects") or {}).get(defn.object_type)
        problems = validate_metric_definition(defn, spec)
        if problems:
            raise ValidationError("metric validation failed: " + "; ".join(problems))

    def _rows(self, workspace_id: str, key: str) -> list[dict]:
        return sorted(
            [row for row in self._ctx.repo.list("metric", workspace_id)
             if row.get("key") == key],
            key=lambda row: int(row.get("version") or 0))

    def list(self, workspace_id: str, actor: str, include_versions: bool = False) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = list(self._ctx.repo.list("metric", workspace_id))
        if include_versions:
            return sorted(rows, key=lambda row: (
                str(row.get("name") or ""), str(row.get("key") or ""),
                int(row.get("version") or 0)))
        latest = [versions[-1] for versions in _by_key(rows).values()]
        return sorted(latest, key=lambda row: (
            str(row.get("name") or ""), str(row.get("key") or "")))

    def versions(self, workspace_id: str, actor: str, key: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = self._rows(workspace_id, key)
        if not rows:
            raise NotFoundError(f"metric not found: {key!r}")
        return rows

    def get(self, workspace_id: str, actor: str, key: str,
            version: int | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = self._rows(workspace_id, key)
        if not rows:
            raise NotFoundError(f"metric not found: {key!r}")
        if version is None:
            return rows[-1]
        if type(version) is not int:
            raise ValidationError("version must be an integer")
        for row in rows:
            if row.get("version") == version:
                return row
        raise NotFoundError(f"metric {key!r} version {version} not found")

    def create(self, workspace_id: str, actor: str, key: str, name: str,
               object_type: str, aggregation: str, field: str | None = None,
               unit: str = "", precision: int = 0, dimensions: list[str] | None = None,
               time_field: str | None = None, window_seconds: int | None = None,
               null_handling: str = "skip", description: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if self._rows(workspace_id, key):
            raise ValidationError(
                f"metric key {key!r} already exists; edit it to create a new version")
        now = self._ctx.clock()
        defn = MetricDefinition(
            id=self._ctx.id_factory(), workspace_id=workspace_id,
            key=key, name=name, description=description,
            object_type=object_type, aggregation=aggregation, field=field,
            unit=unit, precision=precision, dimensions=list(dimensions or []),
            time_field=time_field, window_seconds=window_seconds,
            null_handling=null_handling, version=1,
            created_by=actor, created_at=now, updated_at=now,
        )
        self._validate(workspace_id, defn)
        self._ctx.save("metric", defn.to_dict())
        self._ctx.audit_event(actor, workspace_id, "metric.create",
                              f"{defn.key}@v{defn.version}",
                              {"metric": defn.key, "version": defn.version})
        return defn.to_dict()

    def update(self, workspace_id: str, actor: str, key: str, changes: dict,
               expected_version: int | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        rows = self._rows(workspace_id, key)
        if not rows:
            raise NotFoundError(f"metric not found: {key!r}")
        current = rows[-1]
        if expected_version is not None:
            if type(expected_version) is not int:
                raise ValidationError("expected_version must be an integer")
            if expected_version != current.get("version"):
                raise ConcurrencyConflictError(
                    f"metric {key!r} is at version {current.get('version')}, "
                    f"expected {expected_version}")
        if not isinstance(changes, dict) or not changes:
            raise ValidationError("nothing to update: provide at least one metric field")
        unknown = sorted(set(changes) - set(EDITABLE_FIELDS))
        if unknown:
            raise ValidationError(f"unknown metric fields: {unknown}")
        data = dict(current)
        data.update(changes)
        data["id"] = self._ctx.id_factory()
        data["version"] = int(current.get("version") or 0) + 1
        data["created_by"] = actor
        data["created_at"] = self._ctx.clock()
        data["updated_at"] = data["created_at"]
        defn = MetricDefinition.from_dict(data)
        self._validate(workspace_id, defn)
        self._ctx.save("metric", defn.to_dict())
        self._ctx.audit_event(
            actor, workspace_id, "metric.update", f"{key}@v{defn.version}",
            {"metric": key, "version": defn.version,
             "previous_version": current.get("version"),
             "changed_fields": sorted(changes)})
        return defn.to_dict()

    def evaluate(self, workspace_id: str, actor: str, key: str,
                 version: int | None = None, at: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self.get(workspace_id, actor, key, version)
        defn = MetricDefinition.from_dict(row)
        now = self._ctx.clock()
        if at is not None:
            try:
                parse_time(at)
            except (TypeError, ValueError):
                raise ValidationError(
                    "at must be an ISO-8601 datetime or YYYY-MM-DD date") from None
            now = at
        objects = self._ctx.gateway_for(workspace_id).find_objects(defn.object_type)
        security = self._ctx.security
        if security is not None:
            objects = security.filter_objects(
                workspace_id, actor, objects, resource_type=defn.object_type)
        computed = evaluate_metric(defn, objects, parse_time(now))
        computed.update({
            "definition": dict(row),
            "object_type": defn.object_type,
            "aggregation": defn.aggregation,
            "field": defn.field,
            "dimensions": list(defn.dimensions),
            "unit": defn.unit,
            "precision": defn.precision,
            "null_handling": defn.null_handling,
            "version": defn.version,
            "computed_at": computed["computed_at"],
            "read_at": self._ctx.clock(),
            "source": "runtime_gateway",
        })
        self._ctx.audit_event(
            actor, workspace_id, "metric.evaluate", f"{key}@v{defn.version}",
            {"metric": key, "version": defn.version,
             "rows_total": computed["rows_total"],
             "rows_considered": computed["rows_considered"]})
        return computed
