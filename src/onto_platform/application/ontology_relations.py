"""Ontology relation definitions, path selection and cardinality checks (M05.2)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from ..domain.ontology.model import CARDINALITIES, normalize_cardinality
from ..errors import NotFoundError, ValidationError
from .common import ApplicationContext

RELATION_SCHEMA = "onto.ontology-relation/1"


def relation_contract() -> dict:
    return {
        "schema": RELATION_SCHEMA,
        "check": "relation.check(draft_ref, endpoints, cardinality) -> paths[], violations[]",
        "route": "GET/POST ontology draft relations/check, define, paths/select",
        "endpoints": "[source,target] or {source,target}",
        "checks": ["missing endpoint", "duplicate relation name", "cardinality conflict",
                   "source/target key field existence", "key field type compatibility",
                   "isolated edge endpoints", "multiple legal paths require explicit choice"],
        "path": "edges include relation, from/to, direction, inverse, cardinality; path_id stable",
        "selection": "select_path pins path_id/edges/path_version into the draft; no auto choice",
        "samples": "up to 2 source-target objects when runtime is available",
        "permission": "viewer check; editor define/select",
        "errors": ["validation", "not_found", "access_denied"],
    }


def _digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _endpoints(raw):
    if isinstance(raw, dict):
        source = raw.get("source") or raw.get("from") or raw.get("start")
        target = raw.get("target") or raw.get("to") or raw.get("end")
    elif isinstance(raw, (list, tuple)) and len(raw) == 2:
        source, target = raw
    else:
        raise ValidationError("endpoints must be [source,target] or {source,target}")
    if not isinstance(source, str) or not isinstance(target, str) or not source or not target:
        raise ValidationError("endpoints source and target must be object type names")
    return source, target


def _keys(raw):
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return str(raw[0]), str(raw[1])
    if isinstance(raw, dict):
        source = raw.get("source") or raw.get("source_key") or raw.get("from")
        target = raw.get("target") or raw.get("target_key") or raw.get("to")
        if source is not None and target is not None:
            return str(source), str(target)
    raise ValidationError("keys must be [source_key,target_key] or {source,target}")


class OntologyRelations:
    def __init__(self, ctx: ApplicationContext, platform: object) -> None:
        self._ctx = ctx
        self._platform = platform
        self._edit = platform.ontology_edit

    def describe(self) -> dict:
        return relation_contract()

    def _draft(self, workspace_id: str, draft_ref: str) -> dict:
        return self._edit._draft(workspace_id, draft_ref)

    def _paths(self, draft: dict, source: str, target: str,
               max_depth: int = 5) -> list[dict]:
        adjacency: dict[str, list[dict]] = {}
        for name, rel in (draft.get("relations") or {}).items():
            if not isinstance(rel, dict):
                continue
            src, dst = rel.get("source"), rel.get("target")
            if src and dst:
                adjacency.setdefault(src, []).append({
                    "relation": name, "from": src, "to": dst,
                    "direction": "forward", "inverse": rel.get("inverse") or "",
                    "cardinality": rel.get("cardinality") or "",
                    "description": rel.get("description") or ""})
                adjacency.setdefault(dst, []).append({
                    "relation": name, "from": dst, "to": src,
                    "direction": "inverse", "inverse": rel.get("inverse") or "",
                    "cardinality": rel.get("cardinality") or "",
                    "description": rel.get("description") or ""})
        paths: list[dict] = []

        def walk(node: str, visited: list[str], edges: list[dict]):
            if node == target:
                if edges:
                    paths.append(self._path_view(edges))
                return
            if len(edges) >= max_depth:
                return
            for edge in adjacency.get(node, []):
                nxt = edge["to"]
                if nxt in visited:
                    continue
                walk(nxt, [*visited, nxt], [*edges, edge])

        if source in (draft.get("objects") or {}) and target in (draft.get("objects") or {}):
            walk(source, [source], [])
        # Stable order: fewer hops first, then path_id.
        paths.sort(key=lambda row: (row["hops"], row["path_id"]))
        return paths

    @staticmethod
    def _path_view(edges: list[dict]) -> dict:
        clean = [{key: edge.get(key) for key in
                  ("relation", "from", "to", "direction", "inverse", "cardinality",
                   "description")} for edge in edges]
        digest = _digest(clean)
        return {"path_id": "path_" + digest[:16], "path_version": "pathver_" + digest[:24],
                "hops": len(clean), "edges": clean,
                "cardinality": clean[0].get("cardinality") if len(clean) == 1 else "composed",
                "semantics": [f"{e.get('from')} -[{e.get('relation')}]-> {e.get('to')}"
                              for e in clean]}

    def _endpoint_violations(self, draft: dict, source: str, target: str) -> list[dict]:
        violations = []
        objects = draft.get("objects") or {}
        for side, name in (("source", source), ("target", target)):
            if name not in objects:
                violations.append({"code": "missing_endpoint", "severity": "error",
                                   "field": side, "object_type": name,
                                   "message": f"{side} object type not defined: {name!r}"})
        return violations

    def _key_violations(self, draft: dict, source: str, target: str, keys) -> list[dict]:
        if keys is None:
            return []
        src_key, dst_key = keys
        violations = []
        source_obj = (draft.get("objects") or {}).get(source) or {}
        target_obj = (draft.get("objects") or {}).get(target) or {}
        src_prop = (source_obj.get("properties") or {}).get(src_key)
        dst_prop = (target_obj.get("properties") or {}).get(dst_key)
        if src_prop is None:
            violations.append({"code": "missing_key_field", "severity": "error",
                               "side": "source", "object_type": source, "field": src_key,
                               "message": f"{source}.{src_key} is not a property"})
        if dst_prop is None:
            violations.append({"code": "missing_key_field", "severity": "error",
                               "side": "target", "object_type": target, "field": dst_key,
                               "message": f"{target}.{dst_key} is not a property"})
        if src_prop is not None and dst_prop is not None \
                and src_prop.get("type") != dst_prop.get("type"):
            violations.append({"code": "key_type_mismatch", "severity": "error",
                               "side": "both", "fields": [src_key, dst_key],
                               "source_type": src_prop.get("type"),
                               "target_type": dst_prop.get("type"),
                               "message": "source and target connection key types differ"})
        return violations

    def _samples(self, workspace_id: str, actor: str, source: str,
                 target: str) -> dict:
        result = {"source": [], "target": []}
        for side, name in (("source", source), ("target", target)):
            try:
                data = self._platform.unified_objects(
                    workspace_id, actor, name, limit=2)
                result[side] = [row.get("object") for row in (data.get("records") or [])]
            except Exception:
                result[side] = []
        return result

    def check(self, workspace_id: str, actor: str, draft_ref: str,
              endpoints, cardinality: str, **options) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        draft = self._draft(workspace_id, draft_ref)
        source, target = _endpoints(endpoints)
        card = normalize_cardinality(str(cardinality or ""))
        violations: list[dict] = []
        if card not in CARDINALITIES or not card:
            violations.append({"code": "invalid_cardinality", "severity": "error",
                               "value": cardinality,
                               "message": f"unsupported cardinality: {cardinality!r}"})
        violations.extend(self._endpoint_violations(draft, source, target))
        keys = _keys(options.get("keys") if "keys" in options else options.get("connection_keys"))
        violations.extend(self._key_violations(draft, source, target, keys))
        name = options.get("name") or options.get("relation")
        if name:
            existing = (draft.get("relations") or {}).get(name)
            inverse = str(options.get("inverse") or options.get("inverse_name") or "")
            if existing is not None:
                same = (existing.get("source") == source and existing.get("target") == target
                        and existing.get("cardinality") == card and not options.get("mode") == "update")
                if same:
                    violations.append({"code": "duplicate_relation", "severity": "error",
                                       "relation": name,
                                       "message": f"relation {name!r} already exists"})
                elif existing.get("source") == source and existing.get("target") == target \
                        and existing.get("cardinality") != card:
                    violations.append({"code": "cardinality_conflict", "severity": "error",
                                       "relation": name, "existing": existing.get("cardinality"),
                                       "proposed": card,
                                       "message": "existing relation has a different cardinality"})
                if inverse and any(other != name and rel.get("inverse") == inverse
                                   for other, rel in (draft.get("relations") or {}).items()):
                    violations.append({"code": "duplicate_inverse", "severity": "error",
                                       "relation": name, "inverse": inverse,
                                       "message": "inverse name already used"})
        paths = self._paths(draft, source, target)
        # If the caller already pinned a selection, return only that immutable
        # path version instead of re-choosing current paths.
        selected = (draft.get("path_selections") or {}).get(f"{source}->{target}")
        pinned_version = options.get("path_version") or options.get("selected_path_version")
        if pinned_version:
            if selected is None or selected.get("path_version") != pinned_version:
                raise NotFoundError(f"pinned path version not found: {pinned_version!r}")
            paths = [{"path_id": selected["path_id"],
                      "path_version": selected["path_version"],
                      "hops": selected["hops"], "edges": deepcopy(selected["edges"]),
                      "cardinality": selected.get("cardinality"),
                      "semantics": selected.get("semantics") or []}]
            pinned = True
        else:
            pinned = False
            requested_path = options.get("path_id") or options.get("selected_path")
            if requested_path:
                paths = [row for row in paths if row["path_id"] == requested_path]
                if not paths:
                    violations.append({"code": "path_not_found", "severity": "error",
                                       "path_id": requested_path,
                                       "message": "requested path is not valid for these endpoints"})
        if not paths and not any(v["code"] in ("missing_endpoint", "invalid_cardinality")
                                 for v in violations):
            violations.append({"code": "no_path", "severity": "warning",
                               "message": "no relation path connects these endpoints"})
        if len(paths) > 1:
            violations.append({"code": "multiple_paths", "severity": "warning",
                               "count": len(paths), "auto_selected": False,
                               "message": "多个合法路径，必须明确选择口径，不自动择一"})
        return {"schema": RELATION_SCHEMA, "draft_ref": draft_ref,
                "endpoints": {"source": source, "target": target},
                "cardinality": card, "keys": list(keys) if keys else None,
                "paths": paths, "violations": violations,
                "requires_choice": len(paths) > 1 and not pinned,
                "auto_selected": None if len(paths) > 1 and not pinned else (
                    paths[0]["path_id"] if len(paths) == 1 else None),
                "pinned": pinned, "selected": deepcopy(selected),
                "samples": self._samples(workspace_id, actor, source, target)}

    def define(self, workspace_id: str, actor: str, draft_ref: str, name: str,
               endpoints, cardinality: str, *, inverse_name: str = "",
               keys=None, description: str = "", mode: str = "add",
               direction: str = "forward") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("relation name is required")
        if direction not in ("forward", "inverse", "both"):
            raise ValidationError("direction must be forward, inverse or both")
        name = name.strip()
        draft = self._draft(workspace_id, draft_ref)
        relations = draft.get("relations") or {}
        if name in relations and mode != "update":
            raise ValidationError(f"relation {name!r} already exists; use mode=update explicitly")
        checked = self.check(workspace_id, actor, draft_ref, endpoints, cardinality,
            name=name, inverse=inverse_name, keys=keys, mode=mode)
        errors = [v for v in checked["violations"] if v.get("severity") == "error"
                  and v["code"] not in ("duplicate_relation",)]
        if errors:
            raise ValidationError("; ".join(str(v.get("message")) for v in errors))
        source, target = _endpoints(endpoints)
        card = normalize_cardinality(str(cardinality))
        self._edit._history_push(draft, actor, "relation.define", None)
        existing = relations.get(name) or {}
        relations[name] = {
            "name": name, "source": source, "target": target,
            "description": description or existing.get("description") or "",
            "cardinality": card, "inverse": inverse_name or existing.get("inverse") or "",
            "source_key": keys[0] if keys else existing.get("source_key"),
            "target_key": keys[1] if keys else existing.get("target_key"),
            "direction": direction, "keys": list(keys) if keys else existing.get("keys"),
        }
        draft["relations"] = relations
        draft["updated_at"] = self._ctx.clock()
        self._edit._save(draft)
        return draft

    def select_path(self, workspace_id: str, actor: str, draft_ref: str,
                    source: str, target: str, path_id: str) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(path_id, str) or not path_id:
            raise ValidationError("path_id is required")
        draft = self._draft(workspace_id, draft_ref)
        paths = self._paths(draft, str(source), str(target))
        path = next((row for row in paths if row["path_id"] == path_id), None)
        if path is None:
            raise ValidationError("path is not valid for these endpoints")
        self._edit._history_push(draft, actor, "relation.select_path", None)
        selection = {
            "source": str(source), "target": str(target), "path_id": path["path_id"],
            "path_version": path["path_version"], "hops": path["hops"],
            "edges": deepcopy(path["edges"]), "cardinality": path.get("cardinality"),
            "semantics": path.get("semantics") or [],
            "selected_at": self._ctx.clock(), "selected_by": actor,
        }
        draft.setdefault("path_selections", {})[f"{source}->{target}"] = selection
        draft["updated_at"] = self._ctx.clock()
        self._edit._save(draft)
        return selection

    def selected_path(self, workspace_id: str, actor: str, draft_ref: str,
                      source: str, target: str) -> dict | None:
        self._ctx.require(actor, workspace_id, "viewer")
        draft = self._draft(workspace_id, draft_ref)
        return deepcopy((draft.get("path_selections") or {}).get(f"{source}->{target}"))


__all__ = ["OntologyRelations", "relation_contract", "RELATION_SCHEMA"]
