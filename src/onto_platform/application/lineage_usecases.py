"""Attribute and metric lineage (R04).

Lineage is metadata, not a second data source: it composes the published
runtime descriptor, mapping/run records and a real business-metric evaluation
already subject to the caller's row scope and field masks.  No raw property
value is returned by this endpoint.
"""

from __future__ import annotations

from typing import Any

from ..errors import ValidationError
from .common import ApplicationContext


class LineageUseCases:
    def __init__(self, ctx: ApplicationContext, metrics: Any) -> None:
        self._ctx = ctx
        self._metrics = metrics

    def _masked_fields(self, workspace_id: str, actor: str,
                       object_type: str) -> list[str]:
        """Ask the same policy PDP used by object reads which fields are masked.

        This is intentionally read-only and not recorded as another decision:
        the caller has already passed ``viewer`` and the lineage endpoint only
        reports metadata.  On any PEP failure fail closed (mask every field).
        """
        security = self._ctx.security
        if security is None:
            return []
        try:
            from ..domain.security.model import Resource

            principal = security.principal(actor, workspace_id)
            tenant = security.tenant_context(workspace_id)
            decision = security.decision_for(
                principal, tenant, "object.read",
                Resource(type=object_type, id="", tenant_id=tenant.tenant_id,
                         workspace_id=workspace_id),
                check_scope=False, record=False, bind_context=False)
            names: set[str] = set()
            for obligation in decision.obligations:
                if getattr(obligation, "kind", "") != "field_mask":
                    continue
                for spec in (getattr(obligation, "value", {}) or {}).get("fields") or []:
                    name = spec.get("field") if isinstance(spec, dict) else None
                    if isinstance(name, str) and name:
                        names.add(name)
            return sorted(names)
        except Exception:
            # Metadata is not a value, but never report a field as unmasked if
            # the policy decision could not be established.
            return ["*"]

    def _sources(self, workspace_id: str, object_type: str,
                 fields_used: set[str] | None,
                 masked_fields: list[str]) -> list[dict]:
        sources = {row["id"]: row
                   for row in self._ctx.repo.list("datasource", workspace_id)}
        runs = self._ctx.repo.list("projection_run", workspace_id)
        result: list[dict] = []
        for projection in self._ctx.repo.list("projection", workspace_id):
            for mapping in projection.get("object_mappings") or []:
                if mapping.get("object_type") != object_type:
                    continue
                fields = mapping.get("fields") or []
                if fields_used is not None:
                    fields = [item for item in fields
                              if item.get("property") in fields_used]
                    if not fields:
                        continue
                projection_runs = [run for run in runs
                                   if run.get("projection_id") == projection.get("id")]
                latest = max(
                    projection_runs,
                    key=lambda run: str(run.get("finished_at")
                                        or run.get("started_at") or ""),
                    default=None,
                )
                source = sources.get(projection.get("datasource_id"), {})
                result.append({
                    "projection_id": projection.get("id"),
                    "projection_name": projection.get("name", ""),
                    "datasource_id": projection.get("datasource_id"),
                    "datasource_name": source.get("name", ""),
                    "source_kind": source.get("kind", ""),
                    "asset": mapping.get("asset", ""),
                    "id_field": mapping.get("id_field", ""),
                    "mapping_filter": mapping.get("filter") or {},
                    "exclude_missing_id": mapping.get("exclude_missing_id"),
                    "fields": [
                        {**item, "masked": item.get("property") in masked_fields
                         or "*" in masked_fields}
                        for item in fields
                    ],
                    "last_run": None if latest is None else {
                        "id": latest.get("id"),
                        "status": latest.get("status"),
                        "finished_at": latest.get("finished_at"),
                        "started_at": latest.get("started_at"),
                        "actor": latest.get("actor"),
                    },
                })
        return result

    def _target(self, workspace_id: str, actor: str, object_type: str,
                field_name: str | None) -> tuple[dict, list[str]]:
        descriptor = self._ctx.gateway_for(workspace_id).describe_object(object_type)
        props = descriptor.get("properties") or {}
        if field_name is not None and field_name not in props:
            raise ValidationError(
                f"unknown property {field_name!r} for object type {object_type!r}")
        masked = self._masked_fields(workspace_id, actor, object_type)
        target = {
            "object_type": object_type,
            "object_label": descriptor.get("name") or object_type,
            "property": field_name,
            "property_schema": (None if field_name is None
                                else props.get(field_name) or {}),
        }
        return target, masked

    def property_lineage(self, workspace_id: str, actor: str,
                         object_type: str, field_name: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        target, masked = self._target(workspace_id, actor, object_type, field_name)
        sources = self._sources(workspace_id, object_type, {field_name}, masked)
        metrics = [
            {key: row.get(key) for key in (
                "key", "name", "version", "aggregation", "field", "unit",
                "precision", "dimensions", "time_field", "window_seconds",
                "null_handling")}
            for row in self._metrics.list(workspace_id, actor)
            if row.get("object_type") == object_type
            and (row.get("field") == field_name
                 or field_name in (row.get("dimensions") or [])
                 or row.get("time_field") == field_name)
        ]
        newest_run = max(
            (source["last_run"] for source in sources if source["last_run"]),
            key=lambda run: str(run.get("finished_at") or run.get("started_at") or ""),
            default=None,
        )
        return {
            "kind": "property",
            "target": target,
            "masked": "*" in masked or field_name in masked,
            "masked_fields": masked,
            "metrics": metrics,
            "sources": sources,
            "conditions": {
                "object_type": object_type,
                "property": field_name,
                "mapping_filters": [s["mapping_filter"] for s in sources
                                    if s.get("mapping_filter")],
            },
            "read_time": {
                "metadata_read_at": self._ctx.clock(),
                "source_read_at": (newest_run or {}).get("finished_at"),
            },
            "notes": ([] if sources else
                      ["没有投影映射使用该属性；它可能来自手工写入、能力写入或外部只读路径。"]),
        }

    def metric_lineage(self, workspace_id: str, actor: str, key: str,
                       version: int | None = None, at: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        definition = self._metrics.get(
            workspace_id, actor, key, version=version)
        evaluation = self._metrics.evaluate(
            workspace_id, actor, key, version=version, at=at)
        object_type = definition.get("object_type", "")
        field_name = definition.get("field")
        target, masked = self._target(workspace_id, actor, object_type, field_name)
        used_fields = {
            name for name in [
                field_name, *(definition.get("dimensions") or []),
                definition.get("time_field"),
            ] if name
        }
        sources = self._sources(
            workspace_id, object_type, used_fields or None, masked)
        source_read_at = max(
            (source["last_run"] for source in sources if source["last_run"]),
            key=lambda run: str(run.get("finished_at") or run.get("started_at") or ""),
            default=None,
        )
        return {
            "kind": "metric",
            "target": {
                **target,
                "key": definition.get("key"),
                "name": definition.get("name"),
                "version": definition.get("version"),
            },
            "definition": definition,
            "evaluation": {key: evaluation.get(key) for key in (
                "value", "groups", "rows_total", "rows_considered",
                "rows_excluded_window", "rows_missing_time",
                "rows_invalid_time", "included_values", "null_values",
                "invalid_values", "computed_at", "read_at", "formula",
                "window", "unit", "precision", "version", "object_type",
                "aggregation", "field", "dimensions", "null_handling")},
            "masked": "*" in masked or bool(used_fields & set(masked)),
            "masked_fields": masked,
            "sources": sources,
            "conditions": {
                "object_type": object_type,
                "aggregation": definition.get("aggregation"),
                "field": field_name,
                "dimensions": definition.get("dimensions") or [],
                "fields_used": sorted(used_fields),
                "time_field": definition.get("time_field"),
                "window_seconds": definition.get("window_seconds"),
                "window": evaluation.get("window"),
                "null_handling": definition.get("null_handling"),
                "mapping_filters": [s["mapping_filter"] for s in sources
                                    if s.get("mapping_filter")],
            },
            "read_time": {
                "computed_at": evaluation.get("computed_at"),
                "read_at": evaluation.get("read_at"),
                "metadata_read_at": self._ctx.clock(),
                "source_read_at": (source_read_at or {}).get("finished_at"),
            },
            "notes": ([] if sources else
                      ["没有投影映射使用该指标所需的字段；请核对该指标是否只能由手工或外部数据提供。"]),
        }
