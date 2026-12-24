"""F06: multi-page application orchestration with runtime parameters.

A page is a small declarative contract over existing application views:
ordered components share typed page parameters, can carry those parameters
to another page, and are evaluated under the requesting actor's security
policy.  Pages never replace the existing view/query contract.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timezone
import re

from ..domain.application.model import Application
from ..errors import NotFoundError, ValidationError
from .common import ApplicationContext, active_ontology_row

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PAGE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
PARAM_TYPES = ("string", "number", "integer", "boolean", "date")
MAX_COMPONENTS = 20
MAX_LINKS = 20
MAX_OBJECTS = 500


def _text(value) -> str:
    return str(value or "").strip()


def _ontology(ctx, wid, supplied=None):
    if supplied is not None:
        return supplied
    return active_ontology_row(ctx, wid) or {}


def _param_def(raw, index: int) -> dict:
    if not isinstance(raw, dict):
        raise ValidationError(f"page parameter[{index}] must be an object")
    name = _text(raw.get("name"))
    if not _NAME.match(name):
        raise ValidationError(
            f"page parameter[{index}] needs a name matching [A-Za-z_][A-Za-z0-9_]*")
    kind = _text(raw.get("type") or "string")
    if kind not in PARAM_TYPES:
        raise ValidationError(
            f"page parameter {name!r}: type must be one of {list(PARAM_TYPES)}")
    return {
        "name": name,
        "label": _text(raw.get("label")) or name,
        "type": kind,
        "required": bool(raw.get("required", False)),
        "default": raw.get("default"),
    }


def _coerce(kind: str, name: str, value):
    if value is None:
        return None
    try:
        if kind == "integer":
            if isinstance(value, bool):
                raise ValueError
            return int(value)
        if kind == "number":
            if isinstance(value, bool):
                raise ValueError
            return float(value)
        if kind == "boolean":
            if isinstance(value, bool):
                return value
            text = str(value).strip().lower()
            if text in {"true", "1"}:
                return True
            if text in {"false", "0"}:
                return False
            raise ValueError
        if kind == "date":
            return date.fromisoformat(str(value)).isoformat()
        return str(value)
    except (TypeError, ValueError):
        raise ValidationError(
            f"page parameter {name!r}: value {value!r} is not {kind}") from None


def _params(values, definitions) -> tuple[dict, dict]:
    by_name = {item["name"]: item for item in definitions}
    unknown = sorted(set(values or {}) - set(by_name))
    if unknown:
        raise ValidationError(
            "unknown page parameters: " + ", ".join(unknown))
    resolved = {}
    for name, definition in by_name.items():
        raw = (values or {}).get(name)
        if raw is None or raw == "":
            raw = definition.get("default")
        if raw is None or raw == "":
            if definition.get("required"):
                raise ValidationError(f"page parameter {name!r} is required")
            continue
        value = _coerce(definition["type"], name, raw)
        definition["default"] = value if name in (values or {}) else \
            _coerce(definition["type"], name, definition.get("default")) \
            if definition.get("default") not in (None, "") else None
        resolved[name] = value
    return resolved, by_name


def _placeholder(value):
    if isinstance(value, dict) and set(value) == {"$param"}:
        return value.get("$param")
    return None


def _placeholders(value) -> set[str]:
    if isinstance(value, dict):
        name = _placeholder(value)
        if name is not None:
            return {str(name)}
        found: set[str] = set()
        for item in value.values():
            found |= _placeholders(item)
        return found
    if isinstance(value, list):
        found = set()
        for item in value:
            found |= _placeholders(item)
        return found
    return set()


def _validate_page_components(ctx, wid, app, ontology, raw) -> dict:
    page_id = _text(raw.get("id"))
    if not _PAGE_ID.match(page_id):
        raise ValidationError(
            f"page id {page_id!r} must match [A-Za-z0-9][A-Za-z0-9_-]*")
    params = [_param_def(item, index)
              for index, item in enumerate(raw.get("parameters") or [])]
    names = [item["name"] for item in params]
    if len(names) != len(set(names)):
        raise ValidationError(f"page {page_id!r}: duplicate parameter names")
    components = raw.get("components") or []
    if (not isinstance(components, list) or not components
            or len(components) > MAX_COMPONENTS):
        raise ValidationError(
            f"page {page_id!r}: components must contain 1..{MAX_COMPONENTS} items")
    normalized_components = []
    seen_component_ids: set[str] = set()
    for index, item in enumerate(components):
        if not isinstance(item, dict):
            raise ValidationError(
                f"page {page_id!r}: component[{index}] must be an object")
        component_id = _text(item.get("id")) or f"component_{index + 1}"
        if not _PAGE_ID.match(component_id):
            raise ValidationError(
                f"page {page_id!r}: component id {component_id!r} is invalid")
        if component_id in seen_component_ids:
            raise ValidationError(
                f"page {page_id!r}: duplicate component id {component_id!r}")
        seen_component_ids.add(component_id)
        kind = _text(item.get("kind") or "view")
        if kind != "view":
            raise ValidationError(
                f"page {page_id!r}: component {component_id!r} kind must be 'view'")
        view_alias = _text(item.get("view"))
        view = app.views.get(view_alias)
        if view is None:
            raise ValidationError(
                f"page {page_id!r}: component {component_id!r} references "
                f"missing view {view_alias!r}")
        object_type = view.object_type
        if not object_type and view.query_alias and app.queries.get(view.query_alias):
            object_type = app.queries[view.query_alias].object_type
        properties = ((ontology.get("objects") or {}).get(object_type) or {}).get(
            "properties") or {}
        filters = item.get("filters") or {}
        if not isinstance(filters, dict):
            raise ValidationError(
                f"page {page_id!r}: component {component_id!r} filters must be an object")
        if filters and view.query_alias:
            raise ValidationError(
                f"page {page_id!r}: component {component_id!r} cannot add filters "
                f"to query-bound view {view_alias!r}")
        for key in filters:
            prop = str(key).split("__")[0]
            if prop not in properties:
                raise ValidationError(
                    f"page {page_id!r}: component {component_id!r} filter {key!r} "
                    f"does not name a property of {object_type!r}")
        missing = sorted(_placeholders(filters) - set(names))
        if missing:
            raise ValidationError(
                f"page {page_id!r}: component {component_id!r} references "
                f"undefined parameters: {', '.join(missing)}")
        limit_raw = item.get("limit", 200)
        try:
            limit = int(limit_raw)
        except (TypeError, ValueError):
            raise ValidationError(
                f"page {page_id!r}: component {component_id!r} limit must be an integer") from None
        if not 1 <= limit <= MAX_OBJECTS:
            raise ValidationError(
                f"page {page_id!r}: component {component_id!r} limit must be "
                f"between 1 and {MAX_OBJECTS}")
        normalized_components.append({
            "id": component_id,
            "kind": "view",
            "view": view_alias,
            "title": _text(item.get("title")) or view.title or view_alias,
            "filters": deepcopy(filters),
            "limit": limit,
        })
    links = raw.get("links") or []
    if not isinstance(links, list) or len(links) > MAX_LINKS:
        raise ValidationError(f"page {page_id!r}: links must be a list of at most {MAX_LINKS}")
    normalized_links = []
    for index, item in enumerate(links):
        if not isinstance(item, dict):
            raise ValidationError(
                f"page {page_id!r}: link[{index}] must be an object")
        to = _text(item.get("page"))
        if not to:
            raise ValidationError(f"page {page_id!r}: link[{index}] needs page")
        mapping = item.get("params") or {}
        if not isinstance(mapping, dict):
            raise ValidationError(
                f"page {page_id!r}: link[{index}].params must be an object")
        for target_param, source_param in mapping.items():
            if str(source_param) not in names:
                raise ValidationError(
                    f"page {page_id!r}: link[{index}] references undefined "
                    f"source parameter {source_param!r}")
        normalized_links.append({
            "label": _text(item.get("label")) or to,
            "page": to,
            "params": {str(key): str(value) for key, value in mapping.items()},
        })
    return {"id": page_id, "title": _text(raw.get("title")) or page_id,
            "description": _text(raw.get("description")),
            "parameters": params, "components": normalized_components,
            "links": normalized_links}


def validate_pages(ctx, wid, app: Application, pages, ontology=None) -> list[dict]:
    if not isinstance(pages, list):
        raise ValidationError("application pages must be a list")
    normalized = [_validate_page_components(
        ctx, wid, app, _ontology(ctx, wid, ontology), raw)
        for raw in pages]
    ids = [page["id"] for page in normalized]
    if len(ids) != len(set(ids)):
        raise ValidationError("application page ids must be unique")
    known = set(ids)
    for page in normalized:
        for link in page["links"]:
            if link["page"] in known:
                targets = next(item for item in normalized if item["id"] == link["page"])
                target_params = {p["name"] for p in targets["parameters"]}
                unknown = sorted(set(link["params"]) - target_params)
                if unknown:
                    raise ValidationError(
                        f"page {page['id']!r}: link to {link['page']!r} targets "
                        f"undefined parameters: {', '.join(unknown)}")
            # A link may point at a page defined later; existence is checked
            # after all pages are normalized.
    for page in normalized:
        missing = sorted({link["page"] for link in page["links"]} - known)
        if missing:
            raise ValidationError(
                f"page {page['id']!r}: links reference unknown pages: "
                f"{', '.join(missing)}")
    return normalized


def _resolved(values, definitions) -> dict:
    params, by_name = _params(values, deepcopy(definitions))
    return params


def _resolved_filters(filters, values):
    resolved = {}
    for key, value in (filters or {}).items():
        name = _placeholder(value)
        if name is not None:
            if name in values:
                resolved[key] = values[name]
            continue
        resolved[key] = deepcopy(value)
    return resolved


def _load(ctx, wid, aid) -> Application:
    return Application.from_dict(ctx.must_get("application", wid, aid))


class SetApplicationPages:
    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def __call__(self, workspace_id: str, app_id: str, actor: str,
                 pages: list[dict]) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        app = _load(self._ctx, workspace_id, app_id)
        if app.lifecycle == "published":
            raise ValidationError(
                "published applications are immutable; clone it into a draft "
                "to edit pages")
        app.pages = validate_pages(self._ctx, workspace_id, app, pages)
        app.updated_at = self._ctx.clock()
        self._ctx.save("application", app.to_dict())
        self._ctx.audit_event(actor, workspace_id, "application.set_pages",
                              app_id, {"page_ids": [p["id"] for p in app.pages]})
        return app.to_dict()


class PreviewApplicationPage:
    """Evaluate one page for the requested actor (never trusts client data)."""

    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def __call__(self, workspace_id: str, app_id: str, actor: str,
                 page_id: str, params: dict | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        app = _load(self._ctx, workspace_id, app_id)
        if app.lifecycle != "published":
            self._ctx.require(actor, workspace_id, "editor")
        page = next((item for item in app.pages if item.get("id") == page_id), None)
        if page is None:
            raise NotFoundError(
                f"page {page_id!r} not found in application {app_id!r}")
        values = _resolved(params or {}, page.get("parameters") or [])
        gateway = self._ctx.gateway_for(workspace_id)
        components = []
        for component in page.get("components") or []:
            view = app.views.get(component["view"])
            if view is None:
                raise ValidationError(
                    f"page {page_id!r} references missing view "
                    f"{component['view']!r}")
            filters = _resolved_filters(component.get("filters"), values)
            limit = int(component.get("limit") or 200)
            if view.query_alias:
                from .application_usecases import RunAppQuery
                result = RunAppQuery(self._ctx)(workspace_id, app_id, actor,
                                               view.query_alias, params=values)
                objects = list(result.get("objects") or [])
                total = len(objects)
                meta = result.get("meta")
                visible = objects
            else:
                rows = gateway.find_objects(view.object_type, filters)
                total = len(rows)
                visible = self._ctx.security.filter_objects(
                    workspace_id, actor, rows, resource_type=view.object_type)
                meta = None
            components.append({
                "id": component["id"], "kind": component["kind"],
                "view": component["view"],
                "title": component.get("title") or view.title or view.alias,
                "object_type": view.object_type, "filters": filters,
                "objects": visible[:limit], "total": len(visible),
                "truncated": len(visible) > limit,
                "meta": meta,
            })
        links = []
        for link in page.get("links") or []:
            carried = {target: values[source]
                       for target, source in (link.get("params") or {}).items()
                       if source in values}
            links.append({"label": link["label"], "page": link["page"],
                          "params": carried})
        return {
            "application_id": app_id, "page": page, "params": values,
            "as_actor": actor, "lifecycle": app.lifecycle,
            "published": app.lifecycle == "published",
            "components": components, "links": links,
            "evaluated_at": self._ctx.clock(),
        }


def _version_dict(row: dict) -> dict:
    snapshot = row.get("snapshot") or {}
    return {
        "id": row["id"], "application_id": row.get("application_id"),
        "version": row.get("version"), "created_at": row.get("created_at"),
        "actor": row.get("actor"), "note": row.get("note", ""),
        "name": snapshot.get("name"), "lifecycle": snapshot.get("lifecycle"),
        "view_count": len(snapshot.get("views") or {}),
        "query_count": len(snapshot.get("queries") or {}),
        "page_count": len(snapshot.get("pages") or []),
    }


class ListApplicationVersions:
    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def __call__(self, workspace_id: str, app_id: str, actor: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        app = _load(self._ctx, workspace_id, app_id)
        lineage = app.lineage_id or app.id
        rows = [row for row in self._ctx.repo.list("application_version", workspace_id)
                if (row.get("lineage_id") or row.get("application_id")) == lineage]
        rows.sort(key=lambda row: int(row.get("version") or 0), reverse=True)
        return {"application_id": app_id, "lineage_id": lineage,
                "versions": [_version_dict(row) for row in rows]}


class RollbackApplicationVersion:
    """Restore a published snapshot as a new draft after re-validation.

    Published rows stay immutable and keep serving.  The returned draft shares
    the lineage id, so the same version list (and the next publish) records a
    new version rather than rewriting history.
    """

    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def __call__(self, workspace_id: str, app_id: str, actor: str,
                 version_id: str) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        app = _load(self._ctx, workspace_id, app_id)
        lineage = app.lineage_id or app.id
        version = self._ctx.repo.get("application_version", workspace_id, version_id)
        version_lineage = (version or {}).get("lineage_id") or (
            (version or {}).get("snapshot") or {}).get("lineage_id") \
            or (version or {}).get("application_id")
        if version is None or version_lineage != lineage:
            raise NotFoundError(f"application version not found: {version_id!r}")
        snapshot = deepcopy(version.get("snapshot") or {})
        candidate = Application.from_dict(snapshot)
        new_id = self._ctx.id_factory()
        candidate.id = new_id
        candidate.workspace_id = workspace_id
        candidate.lineage_id = lineage
        candidate.name = f"{candidate.name or app.name} · 回滚草稿"
        candidate.lifecycle = "draft"
        candidate.created_at = self._ctx.clock()
        candidate.updated_at = self._ctx.clock()
        from .application_usecases import PublishApplication
        problems = PublishApplication(self._ctx)._problems(workspace_id, candidate)
        if problems:
            raise ValidationError(
                "cannot roll back to this version: " + "; ".join(problems))
        self._ctx.save("application", candidate.to_dict())
        self._ctx.audit_event(actor, workspace_id, "application.rollback",
                              new_id, {"source_application_id": app_id,
                                       "to_version": version.get("version"),
                                       "lineage_id": lineage})
        return {"application": candidate.to_dict(),
                "rolled_back_to": version.get("version"),
                "source_application_id": app_id}
