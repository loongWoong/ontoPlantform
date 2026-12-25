"""Suggestion-based ontology edit drafts, independent from the live version (M05.1)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
from typing import Any

from ..domain.ontology.model import TYPE_KINDS
from ..errors import ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext, active_ontology_row

EDIT_SCHEMA = "onto.ontology-edit/1"
DRAFT_KIND = "ontology_edit_draft"
SAVED_KIND = "ontology_saved_draft"
_PROP_FIELDS = (
    "name", "type", "description", "required", "enum", "minimum", "maximum",
    "unique", "unit", "precision", "default", "temporal", "derived",
)
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ID_CANDIDATES = {"id", "code", "key", "serial", "number", "no", "uuid"}


def edit_contract() -> dict:
    return {
        "schema": EDIT_SCHEMA,
        "draft": "ontology.draft(base_version, type_patch) -> draft_ref, diff",
        "suggest": "from business terms or fields, with source; types/units/identity/aliases",
        "actions": ["accept_suggestion", "reject_suggestion", "edit_suggestion", "undo", "save_draft"],
        "conflicts": "same-name property with different meaning requires an explicit choice",
        "duplicate": "existing property needs explicit update; never guesses merge/add",
        "validation": "identifier/type/required/enum/identity/unique compatibility",
        "safety": "draft and saved draft are separate records; live ontology is never rewritten",
        "permission": "viewer for reads; editor for all draft mutations",
        "errors": ["validation", "conflict", "not_found", "access_denied"],
    }


def _digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _diff(base: dict, draft: dict) -> dict:
    base_objects = base.get("objects") or {}
    draft_objects = draft.get("objects") or {}
    added_objects = sorted(set(draft_objects) - set(base_objects))
    removed_objects = sorted(set(base_objects) - set(draft_objects))
    changed_objects, added_properties, updated_properties, removed_properties = [], [], [], []
    for name in sorted(set(base_objects) & set(draft_objects)):
        if base_objects[name] == draft_objects[name]:
            continue
        changed_objects.append(name)
        b_props = base_objects[name].get("properties") or {}
        d_props = draft_objects[name].get("properties") or {}
        added_properties.extend({"object_type": name, "name": prop}
                                for prop in sorted(set(d_props) - set(b_props)))
        removed_properties.extend({"object_type": name, "name": prop}
                                  for prop in sorted(set(b_props) - set(d_props)))
        updated_properties.extend({"object_type": name, "name": prop}
                                  for prop in sorted(set(b_props) & set(d_props))
                                  if b_props[prop] != d_props[prop])
    base_rel, draft_rel = base.get("relations") or {}, draft.get("relations") or {}
    base_vocab, draft_vocab = base.get("vocabulary") or {}, draft.get("vocabulary") or {}
    return {"added_objects": added_objects, "removed_objects": removed_objects,
            "changed_objects": changed_objects,
            "added_properties": added_properties,
            "updated_properties": updated_properties,
            "removed_properties": removed_properties,
            "added_relations": sorted(set(draft_rel) - set(base_rel)),
            "removed_relations": sorted(set(base_rel) - set(draft_rel)),
            "updated_relations": sorted(k for k in set(base_rel) & set(draft_rel)
                                        if base_rel[k] != draft_rel[k]),
            "added_vocabulary": sorted(set(draft_vocab) - set(base_vocab)),
            "updated_vocabulary": sorted(k for k in set(base_vocab) & set(draft_vocab)
                                         if base_vocab[k] != draft_vocab[k]),
            "removed_vocabulary": sorted(set(base_vocab) - set(draft_vocab))}


def _prop_defaults(name: str, raw: dict | None = None) -> dict:
    raw = raw or {}
    result = {key: deepcopy(raw.get(key)) for key in _PROP_FIELDS if key in raw}
    result["name"] = name
    result.setdefault("type", "string")
    result.setdefault("description", "")
    result.setdefault("required", False)
    result.setdefault("enum", [])
    result.setdefault("minimum", None)
    result.setdefault("maximum", None)
    result.setdefault("unique", False)
    result.setdefault("unit", "")
    result.setdefault("precision", None)
    result.setdefault("default", None)
    result.setdefault("temporal", "")
    return result


def _infer_type(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return "string"


class OntologyEdit:
    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return edit_contract()

    def _live(self, workspace_id: str) -> dict:
        row = active_ontology_row(self._ctx, workspace_id)
        if row is None:
            raise NotFoundError("ontology not found")
        return deepcopy(row)

    def _save(self, draft: dict) -> dict:
        self._ctx.repo.put(DRAFT_KIND, draft["workspace_id"], draft["id"], draft)
        return draft

    def _history_push(self, draft: dict, actor: str, action: str,
                      suggestion_id: str | None = None) -> None:
        before = {key: deepcopy(draft.get(key)) for key in
                  ("objects", "relations", "vocabulary", "suggestions", "status",
                   "path_selections")}
        draft.setdefault("history", []).append({
            "at": self._ctx.clock(), "actor": actor, "action": action,
            "suggestion_id": suggestion_id, "before": before})

    def _draft(self, workspace_id: str, draft_ref: str) -> dict:
        row = self._ctx.repo.get(DRAFT_KIND, workspace_id, str(draft_ref or ""))
        if row is None:
            raise NotFoundError(f"ontology edit draft not found: {draft_ref!r}")
        return deepcopy(row)

    def draft(self, workspace_id: str, actor: str, base_version: Any = None,
              type_patch: Any = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        live = self._live(workspace_id)
        current_version = int(live.get("version") or 1)
        if base_version not in (None, "", "current", "published", "draft"):
            try:
                requested = int(base_version)
            except (TypeError, ValueError):
                raise ValidationError("base_version must be an integer") from None
            if requested != current_version:
                raise ConcurrencyConflictError(
                    f"ontology version conflict: requested {requested}, current {current_version}")
        draft_id = "ontology_draft_" + self._ctx.id_factory()
        base = {key: deepcopy(live.get(key) or {}) for key in
                ("objects", "relations", "vocabulary")}
        draft = {"id": draft_id, "draft_ref": draft_id, "schema": EDIT_SCHEMA,
                 "workspace_id": workspace_id, "base_version": current_version,
                 "base_lifecycle": live.get("lifecycle"),
                 "base_digest": _digest(base), "status": "draft",
                 "objects": deepcopy(base["objects"]),
                 "relations": deepcopy(base["relations"]),
                 "vocabulary": deepcopy(base["vocabulary"]),
                 "suggestions": [], "path_selections": {}, "history": [],
                 "created_at": self._ctx.clock(),
                 "created_by": actor, "updated_at": self._ctx.clock()}
        if type_patch is not None:
            patches = type_patch if isinstance(type_patch, list) else [type_patch]
            for patch in patches:
                self._apply_type_patch(draft, patch)
            draft["history"].append({"at": self._ctx.clock(), "actor": actor,
                                     "action": "type_patch", "before": deepcopy(base)})
        self._validate(draft)
        draft["base_diff"] = _diff({"objects": base["objects"],
                                    "relations": base["relations"],
                                    "vocabulary": base["vocabulary"]}, draft)
        self._save(draft)
        self._ctx.audit_event(actor, workspace_id, "ontology.draft", draft_id,
                              {"base_version": current_version})
        return {"draft_ref": draft_id, "diff": draft["base_diff"], "draft": draft}

    def _apply_type_patch(self, draft: dict, patch: Any) -> None:
        if not isinstance(patch, dict):
            raise ValidationError("type_patch must be an object or list")
        name = str(patch.get("object_type") or patch.get("name") or "").strip()
        if not name:
            return
        objects = draft["objects"]
        if name not in objects:
            objects[name] = {"name": name, "description": patch.get("description", ""),
                             "properties": {}, "identity": list(patch.get("identity") or []),
                             "category": patch.get("category") or "object",
                             "state_machine": patch.get("state_machine")}
        target = objects[name]
        if "description" in patch:
            target["description"] = str(patch.get("description") or "")
        if "identity" in patch:
            target["identity"] = list(patch.get("identity") or [])
        if "category" in patch:
            target["category"] = str(patch.get("category") or "object")
        if "state_machine" in patch:
            target["state_machine"] = patch.get("state_machine")
        props = patch.get("properties") or []
        if isinstance(props, dict):
            props = [{**value, "name": key} for key, value in props.items()]
        existing = target.setdefault("properties", {})
        for raw in props:
            if not isinstance(raw, dict) or not raw.get("name"):
                raise ValidationError("each property patch needs a name")
            pname = str(raw["name"])
            if pname in existing:
                incoming = _prop_defaults(pname, raw)
                updated = deepcopy(existing[pname])
                for key, value in incoming.items():
                    if key in raw:
                        updated[key] = value
                existing[pname] = updated
            else:
                existing[pname] = _prop_defaults(pname, raw)

    def _validate(self, draft: dict) -> None:
        for name, obj in (draft.get("objects") or {}).items():
            if not _IDENTIFIER.match(str(name)):
                raise ValidationError(f"invalid object type name: {name!r}")
            props = obj.get("properties") or {}
            if not isinstance(props, dict):
                raise ValidationError(f"object {name}: properties must be an object")
            for pname, prop in props.items():
                if not _IDENTIFIER.match(str(pname)):
                    raise ValidationError(f"invalid property name: {pname!r}")
                if str(prop.get("type") or "") not in TYPE_KINDS:
                    raise ValidationError(f"{name}.{pname}: unsupported type {prop.get('type')!r}")
                enum = prop.get("enum") or []
                if not isinstance(enum, list):
                    raise ValidationError(f"{name}.{pname}: enum must be a list")
                if len({json.dumps(x, sort_keys=True, default=str) for x in enum}) != len(enum):
                    raise ValidationError(f"{name}.{pname}: enum values must be unique")
                if prop.get("required") is not None and not isinstance(prop.get("required"), bool):
                    raise ValidationError(f"{name}.{pname}: required must be boolean")
            identity = obj.get("identity") or []
            if len(set(identity)) != len(identity):
                raise ValidationError(f"{name}: identity fields must be unique")
            missing_identity = [field for field in identity if field not in props]
            if missing_identity:
                raise ValidationError(f"{name}: identity fields missing: {missing_identity}")
            state = obj.get("state_machine")
            if isinstance(state, dict) and state.get("field") not in (None, *props.keys()):
                raise ValidationError(f"{name}: state machine field {state.get('field')!r} is not a property")

    def get(self, workspace_id: str, actor: str, draft_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        return self._draft(workspace_id, draft_ref)

    def _next_id(self, suffix: str) -> str:
        return suffix + "_" + self._ctx.id_factory()

    def suggest(self, workspace_id: str, actor: str, draft_ref: str,
                terms: Any = None, fields: Any = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        draft = self._draft(workspace_id, draft_ref)
        if terms is None and fields is None:
            raise ValidationError("provide terms or fields to generate suggestions")
        objects = draft.get("objects") or {}
        added = []
        if fields is not None:
            if not isinstance(fields, list):
                raise ValidationError("fields must be a list")
            for raw in fields:
                if not isinstance(raw, dict):
                    raise ValidationError("each field must be an object")
                name = str(raw.get("name") or raw.get("field") or "").strip()
                target = str(raw.get("object_type") or raw.get("target") or "")
                if not name or not target:
                    raise ValidationError("field suggestion needs name and object_type")
                if target not in objects:
                    raise ValidationError(f"target object type not found: {target!r}")
                sample = raw.get("sample", raw.get("value"))
                inferred = _infer_type(sample) if sample is not None else "string"
                prop = _prop_defaults(name, raw)
                if "type" not in raw and sample is not None:
                    prop["type"] = inferred
                existing = (objects[target].get("properties") or {}).get(name)
                kind = "update_property" if existing else "add_property"
                conflicts = []
                for other, obj in objects.items():
                    if other == target:
                        continue
                    other_prop = (obj.get("properties") or {}).get(name)
                    if other_prop and (other_prop.get("type") != prop.get("type")
                                       or other_prop.get("unit") != prop.get("unit")
                                       or other_prop.get("description") != prop.get("description")):
                        conflicts.append({"object_type": other, "property": name,
                                          "type": other_prop.get("type"),
                                          "unit": other_prop.get("unit"),
                                          "description": other_prop.get("description")})
                suggestion = {
                    "id": self._next_id("sug"), "kind": kind,
                    "target_object_type": target, "property": name,
                    "payload": prop, "status": "pending",
                    "source": {"kind": "field", "field": name,
                               "origin": raw.get("source") or "provided"},
                    "requires_choice": bool(existing is None and conflicts),
                    "choices": ([{"value": "define_new", "label": "作为独立属性定义"}] +
                                [{"value": "reuse", "object_type": c["object_type"],
                                  "property": c["property"]} for c in conflicts]),
                    "conflicts": conflicts,
                    "compatibility": self._compat(existing, prop),
                }
                if _IDENTIFIER.match(name) and (name.lower() in _ID_CANDIDATES
                                                  or name.lower().endswith("_id")
                                                  or raw.get("identity_candidate")):
                    suggestion["identity_candidate"] = True
                    identity_suggestion = {
                        "id": self._next_id("sug"), "kind": "propose_identity",
                        "target_object_type": target, "property": name,
                        "payload": {"object_type": target, "fields": [name]},
                        "source": {"kind": "field_identity", "field": name},
                        "status": "pending", "requires_choice": False,
                        "choices": [], "conflicts": [],
                    }
                    draft.setdefault("suggestions", []).append(identity_suggestion)
                    added.append(identity_suggestion)
                draft.setdefault("suggestions", []).append(suggestion)
                added.append(suggestion)
        if terms is not None:
            if not isinstance(terms, list):
                raise ValidationError("terms must be a list")
            for raw in terms:
                term = raw.get("term") if isinstance(raw, dict) else str(raw)
                term = str(term or "").strip()
                if not term:
                    continue
                if isinstance(raw, dict):
                    if raw.get("create_object") or raw.get("new_object"):
                        obj_name = str(raw.get("object_name") or raw.get("name")
                                       or raw.get("object_type") or term)
                        if obj_name in objects:
                            raise ValidationError(
                                f"object type {obj_name!r} already exists; cannot guess update")
                        suggestion = {
                            "id": self._next_id("sug"), "kind": "add_object",
                            "target_object_type": obj_name,
                            "payload": {"name": obj_name,
                                        "description": raw.get("description") or term,
                                        "properties": {}, "identity": [],
                                        "category": raw.get("category") or "object",
                                        "state_machine": raw.get("state_machine")},
                            "source": {"kind": "business_term", "term": term},
                            "status": "pending", "requires_choice": False,
                            "choices": [], "conflicts": [],
                        }
                        draft.setdefault("suggestions", []).append(suggestion)
                        added.append(suggestion)
                        continue
                    concept = str(raw.get("concept") or raw.get("object_type") or "")
                    if not concept and raw.get("alias_for"):
                        concept = str(raw.get("alias_for"))
                    if not concept:
                        raise ValidationError("term suggestion needs concept or object_type")
                else:
                    raise ValidationError("terms must map a term to a concept")
                if concept not in objects and "." not in concept:
                    raise ValidationError(f"term concept object type not found: {concept!r}")
                existing_term = (draft.get("vocabulary") or {}).get(term)
                if existing_term:
                    if existing_term.get("concept") != concept:
                        raise ValidationError(
                            f"term {term!r} already means {existing_term.get('concept')!r}")
                    suggestion = {"id": self._next_id("sug"), "kind": "link_alias",
                                  "payload": {"term": term, "concept": concept},
                                  "source": {"kind": "business_term", "term": term},
                                  "status": "pending", "requires_choice": False,
                                  "choices": [], "conflicts": []}
                else:
                    suggestion = {"id": self._next_id("sug"), "kind": "add_alias",
                                  "payload": {"term": term, "concept": concept},
                                  "source": {"kind": "business_term", "term": term},
                                  "status": "pending", "requires_choice": False,
                                  "choices": [], "conflicts": []}
                draft.setdefault("suggestions", []).append(suggestion)
                added.append(suggestion)
        if added:
            draft["updated_at"] = self._ctx.clock()
        self._save(draft)
        return {"draft_ref": draft["id"], "suggestions": added, "draft": draft}

    @staticmethod
    def _compat(existing: dict | None, prop: dict) -> dict:
        if not existing:
            return {"status": "new", "breaking": False}
        changes = []
        old_type, new_type = existing.get("type"), prop.get("type")
        if old_type != new_type:
            widening = (old_type, new_type) in {("integer", "number"),
                                                ("date", "datetime")}
            changes.append({"field": "type", "before": old_type, "after": new_type,
                            "breaking": not widening})
        old_unit, new_unit = existing.get("unit"), prop.get("unit")
        if old_unit != new_unit:
            changes.append({"field": "unit", "before": old_unit, "after": new_unit,
                            "breaking": bool(old_unit and new_unit)})
        if existing.get("required") is False and prop.get("required") is True:
            changes.append({"field": "required", "before": False, "after": True,
                            "breaking": False})
        old_enum, new_enum = existing.get("enum") or [], prop.get("enum") or []
        if old_enum and new_enum and set(new_enum) < set(old_enum):
            changes.append({"field": "enum", "before": old_enum, "after": new_enum,
                            "breaking": True})
        return {"status": "compatible" if not any(c["breaking"] for c in changes)
                else "requires_confirmation",
                "breaking": any(c["breaking"] for c in changes), "changes": changes}

    def accept_suggestion(self, workspace_id: str, actor: str, draft_ref: str,
                          suggestion_id: str, edits: dict | None = None,
                          choice: Any = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        draft = self._draft(workspace_id, draft_ref)
        suggestion = next((row for row in draft.get("suggestions") or []
                           if row.get("id") == suggestion_id), None)
        if suggestion is None:
            raise NotFoundError(f"suggestion not found: {suggestion_id!r}")
        if suggestion.get("status") != "pending":
            raise ValidationError("suggestion is not pending")
        payload = deepcopy(suggestion.get("payload") or {})
        if edits:
            if not isinstance(edits, dict):
                raise ValidationError("edits must be an object")
            payload.update(deepcopy(edits))
        if suggestion.get("requires_choice") and choice not in (
                "define_new", "new", "distinct", "keep_new"):
            raise ValidationError(
                "same-name property has a different meaning; choose define_new or reject")
        self._history_push(draft, actor, "accept_suggestion", suggestion_id)
        kind = suggestion.get("kind")
        objects = draft["objects"]
        if kind in ("add_property", "update_property"):
            target = str(suggestion.get("target_object_type") or "")
            name = str(payload.get("name") or suggestion.get("property") or "")
            if target not in objects:
                draft["history"].pop()
                raise ValidationError(f"target object type not found: {target!r}")
            existing = (objects[target].get("properties") or {}).get(name)
            if existing is not None and kind == "add_property":
                draft["history"].pop()
                raise ValidationError(
                    f"property {target}.{name} already exists; use explicit update")
            if existing is not None and suggestion.get("kind") == "update_property":
                compat = self._compat(existing, payload)
                if compat["breaking"] and not payload.get("confirm_breaking"):
                    draft["history"].pop()
                    raise ValidationError(
                        "incompatible property change requires confirm_breaking=true")
            objects[target].setdefault("properties", {})[name] = _prop_defaults(name, payload)
            if suggestion.get("identity_candidate") and payload.get("adopt_identity"):
                objects[target]["identity"] = [name]
        elif kind == "add_object":
            name = str(payload.get("name") or suggestion.get("target_object_type") or "")
            if not name or name in objects:
                draft["history"].pop()
                raise ValidationError(
                    f"object type {name!r} already exists; explicit update required")
            objects[name] = {"name": name, "description": str(payload.get("description") or ""),
                             "properties": {}, "identity": list(payload.get("identity") or []),
                             "category": payload.get("category") or "object",
                             "state_machine": payload.get("state_machine") or None}
        elif kind in ("add_alias", "link_alias"):
            term = str(payload.get("term") or "")
            concept = str(payload.get("concept") or "")
            existing = (draft.get("vocabulary") or {}).get(term)
            if existing and existing.get("concept") != concept:
                draft["history"].pop()
                raise ValidationError(f"term {term!r} already maps to a different concept")
            kind_term = "property" if "." in concept else "object"
            draft.setdefault("vocabulary", {})[term] = {
                "term": term, "concept": concept, "kind": kind_term, "aliases": []}
        elif kind == "propose_identity":
            target = str(payload.get("object_type") or suggestion.get("target_object_type") or "")
            if target not in objects:
                draft["history"].pop()
                raise ValidationError(f"target object type not found: {target!r}")
            objects[target]["identity"] = list(payload.get("fields") or payload.get("identity") or [])
        else:
            draft["history"].pop()
            raise ValidationError(f"unsupported suggestion kind: {kind!r}")
        try:
            self._validate(draft)
        except ValidationError:
            before = draft["history"].pop()["before"]
            for key, value in before.items():
                draft[key] = value
            raise
        suggestion["status"] = "accepted"
        suggestion["decided_at"] = self._ctx.clock()
        suggestion["choice"] = choice
        draft["updated_at"] = self._ctx.clock()
        self._save(draft)
        return draft

    apply_suggestion = accept_suggestion
    apply = accept_suggestion

    def reject_suggestion(self, workspace_id: str, actor: str, draft_ref: str,
                          suggestion_id: str, reason: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        draft = self._draft(workspace_id, draft_ref)
        suggestion = next((row for row in draft.get("suggestions") or []
                           if row.get("id") == suggestion_id), None)
        if suggestion is None:
            raise NotFoundError(f"suggestion not found: {suggestion_id!r}")
        if suggestion.get("status") != "pending":
            raise ValidationError("suggestion is not pending")
        self._history_push(draft, actor, "reject_suggestion", suggestion_id)
        suggestion.update({"status": "rejected", "reason": reason,
                           "decided_at": self._ctx.clock()})
        draft["updated_at"] = self._ctx.clock()
        self._save(draft)
        return draft

    def edit_suggestion(self, workspace_id: str, actor: str, draft_ref: str,
                        suggestion_id: str, edits: dict) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        draft = self._draft(workspace_id, draft_ref)
        suggestion = next((row for row in draft.get("suggestions") or []
                           if row.get("id") == suggestion_id), None)
        if suggestion is None:
            raise NotFoundError(f"suggestion not found: {suggestion_id!r}")
        if suggestion.get("status") != "pending":
            raise ValidationError("only a pending suggestion can be edited")
        if not isinstance(edits, dict):
            raise ValidationError("edits must be an object")
        self._history_push(draft, actor, "edit_suggestion", suggestion_id)
        suggestion.setdefault("payload", {}).update(deepcopy(edits))
        suggestion["edited"] = True
        draft["updated_at"] = self._ctx.clock()
        self._save(draft)
        return draft

    def undo(self, workspace_id: str, actor: str, draft_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        draft = self._draft(workspace_id, draft_ref)
        history = draft.get("history") or []
        if not history:
            raise ValidationError("nothing to undo")
        last = history.pop()
        before = last.get("before") or {}
        for key in ("objects", "relations", "vocabulary", "suggestions", "status",
                    "path_selections"):
            if key in before:
                draft[key] = before[key]
        draft["updated_at"] = self._ctx.clock()
        draft["history"] = history
        self._save(draft)
        return draft

    def save_draft(self, workspace_id: str, actor: str, draft_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        draft = self._draft(workspace_id, draft_ref)
        self._validate(draft)
        content = {key: deepcopy(draft.get(key)) for key in
                   ("objects", "relations", "vocabulary")}
        saved_ref = "ontology_saved_" + _digest({
            "workspace_id": workspace_id, "base_version": draft.get("base_version"),
            "content": content})[:16]
        saved = {"id": saved_ref, "saved_ref": saved_ref, "schema": EDIT_SCHEMA,
                 "workspace_id": workspace_id, "draft_ref": draft["id"],
                 "base_version": draft.get("base_version"), **content,
                 "created_at": self._ctx.clock(), "actor": actor}
        self._ctx.repo.put(SAVED_KIND, workspace_id, saved_ref, saved)
        draft["status"] = "saved"
        draft["saved_ref"] = saved_ref
        draft["updated_at"] = self._ctx.clock()
        self._save(draft)
        self._ctx.audit_event(actor, workspace_id, "ontology.draft_saved", draft["id"],
                              {"saved_ref": saved_ref,
                               "base_version": draft.get("base_version")})
        return {"draft": draft, "saved_ref": saved_ref, "saved": saved,
                "live_unchanged": True}


__all__ = ["OntologyEdit", "edit_contract", "EDIT_SCHEMA", "DRAFT_KIND", "SAVED_KIND"]
