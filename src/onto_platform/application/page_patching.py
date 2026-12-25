"""Stable-component-ID local page patches, inverse operations and undo (M08.3)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from ..errors import ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext
from .page_planner import DRAFT_KIND

PAGE_PATCH_SCHEMA = "onto.page-patch/1"
PATCH_KIND = "page_patch"


def page_patch_contract() -> dict:
    return {
        "schema": PAGE_PATCH_SCHEMA,
        "patch": "page.patch(draft_ref, component_id, changes) -> new_ref, affected_ids[], inverse_patch",
        "stable_ids": "component_id cannot be renamed; new draft keeps all previous component ids",
        "merge": "nested changes merge; __delete__ marker deletes; inverse_patch reverses previous values",
        "affected": "changed component; when query/binding/filter changes, all components sharing old/new query + query ids + applying shared filter ids",
        "inverse": "inverse_patch bound to successor from_ref + expected draft digest; undo on mismatch raises conflict",
        "immutability": "old draft untouched; new draft stores parent_draft_ref/before_ref and patch record",
        "undo": "page.undo applies inverse only on matching successor and recompiles/revalidates",
        "compare": "page.compare returns left/right changed component snapshots for conflict review",
        "permission": "editor patch/undo; viewer read/compare",
    }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def _apply(old, changes):
    updated = deepcopy(old)
    inverse = {}
    for key, value in changes.items():
        if isinstance(value, dict) and value.get("__delete__") is True:
            if key in updated:
                inverse[key] = deepcopy(updated[key])
                del updated[key]
            else:
                inverse[key] = {"__delete__": True}
            continue
        if key not in updated:
            updated[key] = deepcopy(value)
            inverse[key] = {"__delete__": True}
        elif isinstance(updated[key], dict) and isinstance(value, dict):
            updated[key], child_inverse = _apply(updated[key], value)
            if child_inverse:
                inverse[key] = child_inverse
        elif updated[key] != value:
            inverse[key] = deepcopy(updated[key])
            updated[key] = deepcopy(value)
    return updated, inverse


def _diff(old, new, path=""):
    changes = []
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(set(old) | set(new)):
            child = f"{path}.{key}" if path else str(key)
            if key not in old:
                changes.append({"path": child, "before": None, "after": deepcopy(new[key])})
            elif key not in new:
                changes.append({"path": child, "before": deepcopy(old[key]), "after": None})
            else:
                changes.extend(_diff(old[key], new[key], child))
    elif old != new:
        changes.append({"path": path, "before": deepcopy(old), "after": deepcopy(new)})
    return changes


class PagePatchService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return page_patch_contract()

    def _draft(self, workspace_id: str, draft_ref: str) -> dict:
        row = self._ctx.repo.get(DRAFT_KIND, workspace_id, draft_ref)
        if row is None:
            raise NotFoundError(f"page draft not found: {draft_ref!r}")
        return row

    def _filters(self, draft: dict) -> list[dict]:
        raw = draft.get("shared_filters") or []
        if isinstance(raw, dict):
            return [{"id": key, **deepcopy(value)} for key, value in raw.items()
                    if isinstance(value, dict)]
        return [deepcopy(item) for item in raw if isinstance(item, dict)]

    def _affected(self, old_draft: dict, old_component: dict,
                  new_component: dict, changes: dict, component_id: str) -> tuple[list[str], list[dict]]:
        old_q = old_component.get("query_ref")
        new_q = new_component.get("query_ref")
        binding_changed = any(key in changes for key in
                              ("query_ref", "binding", "filters", "shared_filters", "query_refs"))
        affected_components = {component_id}
        if binding_changed:
            for comp in old_draft.get("components") or []:
                if comp.get("query_ref") in {old_q, new_q}:
                    affected_components.add(comp.get("component_id"))
        query_ids = []
        for comp in old_draft.get("components") or []:
            if comp.get("component_id") in affected_components:
                q = comp.get("query_ref")
                if q and f"query:{q}" not in query_ids:
                    query_ids.append(f"query:{q}")
        if new_q and f"query:{new_q}" not in query_ids:
            query_ids.append(f"query:{new_q}")
        filter_ids = []
        affected_filters = []
        wanted_filter_ids = set()
        for comp in old_draft.get("components") or []:
            if comp.get("component_id") == component_id:
                for item in comp.get("shared_filters") or comp.get("filters") or []:
                    if isinstance(item, str):
                        wanted_filter_ids.add(item)
                binding = comp.get("binding") or {}
                for item in binding.get("shared_filters") or binding.get("filters") or []:
                    if isinstance(item, str):
                        wanted_filter_ids.add(item)
        for row in self._filters(old_draft):
            fid = str(row.get("id") or "")
            applies = row.get("applies_to") or row.get("components") or []
            qrefs = row.get("query_refs") or ([row.get("query_ref")] if row.get("query_ref") else [])
            applies_affected = bool(set(applies) & affected_components)
            query_affected = bool(set(qrefs) & {old_q, new_q})
            global_filter = bool(row.get("global") or (not applies and not qrefs))
            if fid in wanted_filter_ids or applies_affected or query_affected or global_filter:
                if fid and fid not in filter_ids:
                    filter_ids.append(fid)
                    affected_filters.append(row)
        affected_ids = list(dict.fromkeys(
            [component_id] + sorted(affected_components - {component_id}) +
            query_ids + [f"filter:{fid}" for fid in filter_ids]))
        return affected_ids, affected_filters

    def patch(self, workspace_id: str, actor: str, draft_ref: str,
              component_id: str, changes: dict) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        old = deepcopy(self._draft(workspace_id, draft_ref))
        if not isinstance(component_id, str) or not component_id:
            raise ValidationError("component_id is required")
        if not isinstance(changes, dict) or not changes:
            raise ValidationError("changes must be a non-empty object")
        if "component_id" in changes and changes["component_id"] != component_id:
            raise ValidationError("component_id is stable and cannot be renamed")
        components = deepcopy(old.get("components") or [])
        index = next((i for i, comp in enumerate(components)
                      if comp.get("component_id") == component_id), None)
        if index is None:
            raise NotFoundError(f"component not found: {component_id!r}")
        before_component = deepcopy(components[index])
        updated_component, inverse_changes = _apply(before_component, changes)
        updated_component["component_id"] = component_id
        components[index] = updated_component
        new_draft = deepcopy(old)
        new_ref = "page_draft_" + self._ctx.id_factory()
        new_draft.update({"id": new_ref, "page_draft_ref": new_ref, "draft_ref": new_ref,
                          "parent_draft_ref": draft_ref, "before_ref": draft_ref,
                          "after_ref": new_ref, "components": components,
                          "updated_at": self._ctx.clock(), "updated_by": actor})
        new_draft["draft_version"] = int(old.get("draft_version") or 1) + 1
        new_draft["page_draft_digest"] = _digest({
            "components": components,
            "query_refs": new_draft.get("query_refs") or [],
            "unresolved": new_draft.get("unresolved") or []})
        affected_ids, affected_filters = self._affected(
            old, before_component, updated_component, changes, component_id)
        inverse_patch = {"schema": PAGE_PATCH_SCHEMA, "from_ref": new_ref,
                         "before_ref": draft_ref, "after_ref": new_ref,
                         "component_id": component_id,
                         "changes": inverse_changes,
                         "expected_draft_digest": new_draft["page_draft_digest"],
                         "affected_ids": deepcopy(affected_ids)}
        patch_ref = "page_patch_" + self._ctx.id_factory()
        patched_component_ids = sorted({str(c.get("component_id")) for c in components})
        patch_record = {"id": patch_ref, "patch_ref": patch_ref,
                        "schema": PAGE_PATCH_SCHEMA, "workspace_id": workspace_id,
                        "old_ref": draft_ref, "new_ref": new_ref,
                        "before_ref": draft_ref, "after_ref": new_ref,
                        "component_id": component_id, "changes": deepcopy(changes),
                        "inverse_changes": inverse_changes,
                        "inverse_patch": deepcopy(inverse_patch),
                        "affected_ids": affected_ids,
                        "affected_shared_filters": affected_filters,
                        "component_ids": patched_component_ids,
                        "created_at": self._ctx.clock(), "actor": actor}
        self._ctx.repo.put(DRAFT_KIND, workspace_id, new_ref, new_draft)
        self._ctx.repo.put(PATCH_KIND, workspace_id, patch_ref, patch_record)
        self._ctx.audit_event(actor, workspace_id, "page.patch", patch_ref,
                              {"draft_ref": draft_ref, "new_ref": new_ref,
                               "component_id": component_id,
                               "affected": affected_ids})
        return {"schema": PAGE_PATCH_SCHEMA, "new_ref": new_ref,
                "draft_ref": new_ref, "before_ref": draft_ref, "after_ref": new_ref,
                "patch_ref": patch_ref, "page_draft": deepcopy(new_draft),
                "affected_ids": affected_ids,
                "affected_shared_filters": affected_filters,
                "inverse_patch": inverse_patch, "changes": deepcopy(changes),
                "component_id": component_id}

    def undo(self, workspace_id: str, actor: str, draft_ref: str,
             inverse_patch: dict, *, engine_version: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(inverse_patch, dict):
            raise ValidationError("inverse_patch must be an object")
        if inverse_patch.get("from_ref") != draft_ref:
            raise ConcurrencyConflictError(
                "inverse_patch is bound to a different successor draft; compare both versions and redo")
        current = self._draft(workspace_id, draft_ref)
        if inverse_patch.get("expected_draft_digest") and \
                inverse_patch.get("expected_draft_digest") != current.get("page_draft_digest"):
            raise ConcurrencyConflictError(
                "successor draft digest changed; inverse_patch no longer matches; compare both versions")
        result = self.patch(workspace_id, actor, draft_ref,
                            str(inverse_patch.get("component_id") or ""),
                            deepcopy(inverse_patch.get("changes") or {}))
        result["undo"] = True
        result["undo_of_ref"] = draft_ref
        # Recompile/revalidate the undone draft; failure keeps diagnostics and
        # does not roll back the immutable old refs.
        try:
            validation = self._platform.view.compile(
                workspace_id, actor, result["new_ref"],
                engine_version or "0.1.0")
        except Exception as exc:
            validation = {"status": "validation_failed", "compiled": False,
                          "diagnostics": [{"code": "compile_exception",
                                           "severity": "error", "message": str(exc)}]}
        result["validation"] = validation
        result["diagnostics"] = validation.get("diagnostics") or []
        result["compiled"] = bool(validation.get("compiled"))
        return result

    def compare(self, workspace_id: str, actor: str, left_ref: str,
                right_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        left = self._draft(workspace_id, left_ref)
        right = self._draft(workspace_id, right_ref)
        left_by = {c.get("component_id"): c for c in left.get("components") or []}
        right_by = {c.get("component_id"): c for c in right.get("components") or []}
        changed, entries = [], []
        for cid in sorted(set(left_by) | set(right_by)):
            lc, rc = left_by.get(cid), right_by.get(cid)
            if lc == rc:
                continue
            changed.append(cid)
            entries.append({"component_id": cid, "left": deepcopy(lc),
                            "right": deepcopy(rc), "diff": _diff(lc, rc)})
        return {"schema": PAGE_PATCH_SCHEMA, "left_ref": left_ref, "right_ref": right_ref,
                "changed_component_ids": changed, "components": entries,
                "left_digest": left.get("page_draft_digest"),
                "right_digest": right.get("page_draft_digest"),
                "identical": not changed}

    def get_patch(self, workspace_id: str, actor: str, patch_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(PATCH_KIND, workspace_id, patch_ref)
        if row is None:
            raise NotFoundError(f"page patch not found: {patch_ref!r}")
        return row


__all__ = ["PagePatchService", "page_patch_contract", "PAGE_PATCH_SCHEMA", "PATCH_KIND"]
