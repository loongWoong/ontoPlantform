"""Task context resolution and disambiguation (next-ai M02.2).

C0  identity/workspace/task refs are stored with the context.
C1  focus, filters, timezone and selection are normalised together.
C2  ontology semantics are fetched only when explicitly requested.
C3  reads return compact evidence; C4 reads use stable cursor paging.
A context_ref is version-bound.  A newer resolution invalidates old pages.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone as dt_timezone
import hashlib
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Any

from ..errors import AccessDeniedError, ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext, published_ontology_row

CONTEXT_SCHEMA = "onto.interaction-context/1"
CONTEXT_KIND = "interaction_context"
CONTEXT_REF_KIND = "interaction_context_ref"


def context_contract() -> dict:
    return {
        "schema": CONTEXT_SCHEMA,
        "resolve": "context.resolve(task_id, focus_refs[], filters) -> context_ref, choices[]",
        "fields": {
            "task_id": "string", "workspace_ref": "string", "context_ref": "string",
            "version": "integer", "focus": "array", "choices": "array",
            "filters": "object", "timezone": "string", "selection": "array",
            "state": "ready|needs_disambiguation|unresolved", "query_submitted": "boolean",
        },
        "filters": ["object_type", "time_window {from,to} or {relative:'last_month'}",
                    "timezone", "free-form business filters"],
        "permission": "workspace.read (viewer); revoked actors cannot resolve old refs",
        "errors": ["validation (bad timezone/time window/filter)",
                   "access_denied (old ref after revocation)",
                   "conflict (stale context version/page)"],
        "time": "left-closed/right-open [from, to), ISO 8601 with offset",
        "paging": "context.read(context_ref, cursor) returns evidence summaries; max 100 per page",
        "examples": [{"focus_refs": ["济南西收费站"], "filters": {"time_window": {"relative": "last_month"}}}],
    }


def _sha(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def _parse_time(value: Any, tz: ZoneInfo, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field} must be an ISO 8601 time string")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValidationError(f"{field} must be an ISO 8601 time string") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def _label(obj: dict) -> str:
    props = obj.get("properties") or {}
    for key in ("name", "title", "plate", "display_name"):
        if isinstance(props.get(key), str) and props[key].strip():
            return props[key].strip()
    return str(obj.get("id") or "?")


def _summary(obj: dict, matched_by: str = "") -> dict:
    props = obj.get("properties") or {}
    row = {"ref": f"{obj.get('type')}/{obj.get('id')}",
           "object_type": obj.get("type"), "id": obj.get("id"),
           "label": _label(obj)}
    if matched_by:
        row["matched_by"] = matched_by
    return row


class ContextService:
    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def _require(self, actor: str, workspace_id: str) -> None:
        # This also pins the governed repository to the requested workspace.
        self._ctx.require(actor, workspace_id, "viewer")

    def _current(self, workspace_id: str, task_id: str) -> dict | None:
        return self._ctx.repo.get(CONTEXT_KIND, workspace_id, task_id)

    def _load_ref(self, workspace_id: str, context_ref: str) -> dict:
        if not isinstance(context_ref, str) or not context_ref.strip():
            raise ValidationError("context_ref must be a non-empty reference")
        index = self._ctx.repo.get(CONTEXT_REF_KIND, workspace_id, context_ref)
        if index is not None:
            row = self._current(workspace_id, str(index.get("task_id") or ""))
            if row is not None:
                return row
        raise NotFoundError(f"context not found: {context_ref!r}")

    def _visible_objects(self, workspace_id: str, actor: str) -> list[dict]:
        ontology = published_ontology_row(self._ctx, workspace_id) or {}
        gateway = self._ctx.gateway_for(workspace_id)
        rows: list[dict] = []
        for object_type in sorted((ontology.get("objects") or {})):
            try:
                found = gateway.find_objects(object_type)
            except Exception:
                continue
            if self._ctx.security is not None:
                try:
                    found = self._ctx.security.filter_objects(
                        workspace_id, actor, found, resource_type=object_type)
                except Exception:
                    found = []
            rows.extend(found)
        return rows

    def _find_focus(self, workspace_id: str, actor: str,
                    items: list[Any]) -> tuple[list[dict], list[dict], list[str]]:
        """Return (resolved, candidates, issues) for explicit refs/names."""
        visible = self._visible_objects(workspace_id, actor)
        by_ref = {f"{obj.get('type')}/{obj.get('id')}": obj for obj in visible}
        resolved: dict[str, tuple[dict, str]] = {}
        candidates: dict[str, dict] = {}
        issues: list[str] = []
        for item in items:
            ref_text = ""
            matched_by = ""
            if isinstance(item, dict):
                if item.get("ref"):
                    ref_text = str(item["ref"])
                elif item.get("type") and item.get("id") is not None:
                    ref_text = f"{item['type']}/{item['id']}"
                else:
                    issues.append("focus item must be a ref string or {type,id}")
                    continue
                matched_by = "reference"
            elif isinstance(item, str):
                ref_text = item.strip()
                matched_by = "reference" if "/" in ref_text else "name"
            else:
                issues.append("focus item must be a string or object")
                continue
            if not ref_text:
                issues.append("focus ref must not be empty")
                continue
            if ref_text in by_ref:
                resolved[ref_text] = (by_ref[ref_text], matched_by)
                continue
            # A bare value matches object id first, then the display-name-like
            # string properties.  Use all visible object types so ambiguity is
            # surfaced across types too.
            hits: list[tuple[dict, str]] = []
            for obj in visible:
                if str(obj.get("id")) == ref_text:
                    hits.append((obj, "id"))
                    continue
                for value in (obj.get("properties") or {}).values():
                    if isinstance(value, str) and value.strip().casefold() == ref_text.casefold():
                        hits.append((obj, "property"))
                        break
            if not hits:
                issues.append(f"focus {item!r} matched no visible object")
            for obj, how in hits:
                candidate = _summary(obj, how)
                candidates.setdefault(candidate["ref"], candidate)
        out = [resolved[key][0] for key in sorted(resolved)]
        return out, [candidates[key] for key in sorted(candidates)], issues

    def _normalize_filters(self, filters: dict | None, timezone_name: str | None,
                           now_text: str) -> tuple[dict, str, dict | None]:
        if filters is None:
            filters = {}
        if not isinstance(filters, dict):
            raise ValidationError("filters must be an object")
        data = deepcopy(filters)
        tz_name = str(timezone_name or data.pop("timezone", "") or "UTC").strip()
        try:
            tz = ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValidationError(f"unknown timezone {tz_name!r}") from None
        window = data.pop("time_window", None)
        if window is None and any(key in data for key in ("from", "to", "start", "end")):
            window = {"from": data.pop("from", data.pop("start", None)),
                      "to": data.pop("to", data.pop("end", None))}
        normalized: dict | None = None
        if window is not None:
            if not isinstance(window, dict):
                raise ValidationError("time_window must be an object")
            relative = window.get("relative")
            if relative:
                if relative not in ("last_month", "last_30_days"):
                    raise ValidationError(f"unsupported relative time window {relative!r}")
                end = _parse_time(now_text, tz, "now")
                start = end - timedelta(days=30)
            else:
                start_raw = window.get("from", window.get("start"))
                end_raw = window.get("to", window.get("end"))
                if start_raw is None or end_raw is None:
                    raise ValidationError("time_window needs from and to")
                start = _parse_time(start_raw, tz, "time_window.from")
                end = _parse_time(end_raw, tz, "time_window.to")
            if start >= end:
                raise ValidationError("time_window.from must be before time_window.to")
            normalized = {"from": start.isoformat(timespec="seconds"),
                          "to": end.isoformat(timespec="seconds"),
                          "boundary": "left_closed_right_open"}
            data["time_window"] = normalized
        return data, tz_name, normalized

    def resolve(self, workspace_id: str, actor: str, task_id: str,
                focus_refs: list[Any] | None = None,
                filters: dict | None = None, *,
                timezone: str | None = None,
                selection: list[Any] | None = None) -> dict:
        return self._resolve(workspace_id, actor, task_id, focus_refs, filters,
                             timezone=timezone, selection=selection, owner=actor)

    def _resolve(self, workspace_id: str, actor: str, task_id: str, focus_refs=None, filters=None,
                 *, timezone=None, selection=None, owner: str) -> dict:
        self._require(actor, workspace_id)
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValidationError("task_id must be a non-empty string")
        task_id = task_id.strip()
        previous = self._current(workspace_id, task_id)
        if previous and previous.get("owner") != (owner or actor):
            raise AccessDeniedError("task context belongs to another user")
        version = int((previous or {}).get("version") or 0) + 1
        now_text = self._ctx.clock()
        normalized_filters, tz_name, window = self._normalize_filters(
            filters, timezone, now_text)
        explicit = selection if selection is not None else focus_refs
        issues: list[str] = []
        if explicit is not None:
            if not isinstance(explicit, list):
                raise ValidationError("focus_refs/selection must be a list")
            resolved, candidates, issues = self._find_focus(
                workspace_id, actor, explicit)
            focus_refs_used = [f"{obj.get('type')}/{obj.get('id')}" for obj in resolved]
        elif previous:
            # A follow-up (e.g. "最近一月") keeps the previously selected
            # unique focus.  An unresolved ambiguity stays unresolved.
            focus_refs_used = list(previous.get("focus_refs") or [])
            resolved = []
            candidates = deepcopy(previous.get("choices") or [])
            if focus_refs_used:
                resolved, _extra, _issues = self._find_focus(
                    workspace_id, actor, focus_refs_used)
            else:
                resolved = []
            if previous.get("state") == "needs_disambiguation":
                issues = list(previous.get("issues") or [])
            elif previous.get("state") == "unresolved":
                issues = list(previous.get("issues") or [])
            else:
                issues = []
        else:
            focus_refs_used = []
            resolved, candidates, issues = [], [], ["no focus resolved"]

        if resolved and len(resolved) == 1 and not candidates:
            state = "ready"
            focus = [_summary(resolved[0], "selected")]
            choices: list[dict] = []
        elif resolved and len(resolved) > 1:
            state = "needs_disambiguation"
            focus = []
            choices = [_summary(obj, "selected") for obj in resolved]
            issues = issues or ["multiple focus objects supplied; choose which one 'it' refers to"]
        elif candidates:
            state = "needs_disambiguation"
            focus = []
            choices = candidates
            issues = issues or ["focus is ambiguous; choose an object before querying"]
        else:
            state = "unresolved"
            focus = []
            choices = []
        context_ref = "context://" + _sha({
            "workspace_id": workspace_id, "task_id": task_id,
            "version": version}).replace("-", "")[:28]
        record = {
            "id": task_id, "schema": CONTEXT_SCHEMA, "task_id": task_id,
            "workspace_id": workspace_id, "workspace_ref": f"workspace://{workspace_id}",
            "workspace": {"id": workspace_id, "name": (repository_workspace_name(self._ctx, workspace_id) or "")},
            "owner": owner or actor, "version": version, "context_ref": context_ref,
            "state": state, "focus_refs": focus_refs_used,
            "focus": focus, "choices": choices, "issues": issues,
            "filters": normalized_filters, "time_window": window,
            "timezone": tz_name, "selection": focus_refs_used,
            "query_submitted": False, "created_at": now_text, "updated_at": now_text,
        }
        with self._ctx.transaction():
            current = self._current(workspace_id, task_id)
            if (current or {}).get("context_ref") != (previous or {}).get("context_ref"):
                raise ConcurrencyConflictError("task context changed, reload and retry")
            self._ctx.repo.put(CONTEXT_KIND, workspace_id, task_id, record)
            self._ctx.repo.put(CONTEXT_REF_KIND, workspace_id, context_ref, {
                "id": context_ref, "workspace_id": workspace_id,
                "task_id": task_id, "version": version,
                "context_ref": context_ref,
            })
        return deepcopy(record)

    def get(self, workspace_id: str, actor: str, context_ref: str,
            include_semantics: bool = False) -> dict:
        self._require(actor, workspace_id)
        record = self._load_ref(workspace_id, context_ref)
        if actor != record.get("owner"):
            raise AccessDeniedError("delegate must use task handoff")
        current = self._current(workspace_id, record.get("task_id") or "")
        if current is None or current.get("context_ref") != context_ref:
            raise ConcurrencyConflictError(
                "stale context reference: a newer scope/focus/version exists")
        out = deepcopy(current)
        if include_semantics:
            ontology = published_ontology_row(self._ctx, workspace_id) or {}
            types = {item.get("object_type") for item in (out.get("focus") or [])}
            semantics = {}
            for type_name in sorted(t for t in types if t):
                spec = (ontology.get("objects") or {}).get(type_name) or {}
                properties = {}
                for name, prop in (spec.get("properties") or {}).items():
                    properties[name] = {key: prop.get(key) for key in (
                        "type", "description", "unit", "enum", "required", "minimum",
                        "maximum", "default") if prop.get(key) is not None}
                semantics[type_name] = {"description": spec.get("description", ""),
                                        "identity": spec.get("identity") or [],
                                        "properties": properties}
            out["semantics"] = semantics
        return out

    def semantics(self, workspace_id: str, actor: str, context_ref: str) -> dict:
        return self.get(workspace_id, actor, context_ref, include_semantics=True)

    def read(self, workspace_id: str, actor: str, context_ref: str,
             cursor: int = 0, limit: int = 20) -> dict:
        self._require(actor, workspace_id)
        record = self._load_ref(workspace_id, context_ref)
        if record.get("owner") == actor:
            record = self.get(workspace_id, actor, context_ref)
        else:
            # Older SDKs page by context_ref only. Require a live, task-specific
            # evidence grant on every page, even after the first successful read.
            from .task_handoff import GRANT_KIND, TaskHandoffService
            authorized = False
            if record.get("context_ref") == context_ref:
                handoff = TaskHandoffService(self._ctx, None)
                for grant in self._ctx.repo.list(GRANT_KIND, workspace_id):
                    if grant["task_id"] != record["task_id"] or grant["delegate_id"] != actor:
                        continue
                    try:
                        handoff._authorize(workspace_id, actor, record["task_id"], grant["grant_ref"], "evidence.read")
                    except AccessDeniedError:
                        continue
                    authorized = True
                    break
            if not authorized:
                raise AccessDeniedError("a live evidence grant is required")
        if record.get("state") != "ready":
            raise ValidationError(
                f"focus is {record.get('state')!r}; resolve or select one object before querying")
        if type(cursor) is not int or cursor < 0:
            raise ValidationError("cursor must be a non-negative integer")
        if type(limit) is not int or not 0 < limit <= 100:
            raise ValidationError("limit must be between 1 and 100")
        gateway = self._ctx.gateway_for(workspace_id)
        items: list[dict] = []
        missing: list[str] = []
        for ref in record.get("focus_refs") or []:
            obj = gateway.get_object(ref)
            if obj is None:
                missing.append(ref)
                continue
            if self._ctx.security is not None:
                try:
                    visible_rows = self._ctx.security.filter_objects(
                        workspace_id, actor, [obj], resource_type=obj.get("type"))
                except Exception:
                    visible_rows = []
                if not visible_rows:
                    missing.append(ref)
                    continue
                obj = visible_rows[0]
            props = dict(obj.get("properties") or {})
            # A read only returns a compact evidence summary; callers page for
            # larger detail rather than receiving an unbounded raw payload.
            items.append({"ref": ref, "object_type": obj.get("type"), "id": obj.get("id"),
                          "label": _label(obj), "properties": props})
        page = items[cursor:cursor + limit]
        next_cursor = cursor + len(page) if cursor + len(page) < len(items) else None
        return {**deepcopy(record), "items": page, "cursor": cursor, "limit": limit,
                "next_cursor": next_cursor, "total": len(items), "missing": missing,
                "evidence_summary": {"returned": len(page), "total": len(items),
                                     "missing": len(missing),
                                     "refs": [item["ref"] for item in page]}}


def repository_workspace_name(ctx: ApplicationContext, workspace_id: str) -> str:
    row = ctx.repo.get("workspace", None, workspace_id)
    return str((row or {}).get("name") or "")


__all__ = ["ContextService", "context_contract", "CONTEXT_SCHEMA", "CONTEXT_KIND",
           "CONTEXT_REF_KIND"]
