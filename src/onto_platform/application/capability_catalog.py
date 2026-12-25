"""Versioned capability catalogue for the AI-native contract (next-ai M01.2).

A catalogue is a declarative contract shared by forms, assistive clients and
the MCP adapter.  Publishing validates the whole batch first, then swaps the
current pointer atomically; old catalogue versions stay readable and aliases
continue to resolve to their replacement so existing clients do not break.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any

from ..errors import ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext

CATALOG_SCHEMA = "onto.capability-catalog/1"
RISK_LEVELS = ("R0", "R1", "R2", "R3", "R4", "R5")
REQUIRED_ENTRY_FIELDS = (
    "id", "version", "name", "description", "counterexamples",
    "preconditions", "permission", "risk", "input_schema", "output_schema",
    "examples", "errors", "idempotency", "verification",
)
OPTIONAL_ENTRY_FIELDS = (
    "aliases", "dependencies", "surfaces", "replaced_by", "deprecated",
    "metadata",
)
_ALLOWED_ENTRY_FIELDS = frozenset(REQUIRED_ENTRY_FIELDS + OPTIONAL_ENTRY_FIELDS)
_CATALOG_KIND = "capability_catalog"
_VERSION_KIND = "capability_catalog_version"
_CURRENT_ID = "current"


def catalog_contract() -> dict:
    """Machine-readable input shape used by contract tests and clients."""
    return {
        "schema": CATALOG_SCHEMA,
        "risk_levels": list(RISK_LEVELS),
        "required_entry_fields": list(REQUIRED_ENTRY_FIELDS),
        "optional_entry_fields": list(OPTIONAL_ENTRY_FIELDS),
        "entry_contract": {
            "id": "stable non-empty string; unique in every catalogue version",
            "version": "non-empty contract/version string",
            "name": "human-readable name",
            "description": "plain-language purpose",
            "counterexamples": "non-empty list of strings excluding misuse",
            "preconditions": "list of precondition statements",
            "permission": "string or list of required authorization actions",
            "risk": "R0..R5",
            "input_schema": "JSON-schema-like object (top-level type=object)",
            "output_schema": "JSON-schema-like object",
            "examples": "list of {input, output, rejected?} examples",
            "errors": "list of {code, message, retryable?} failure responses",
            "idempotency": "none | required | natural_key",
            "verification": "string or object naming how the result is checked",
            "aliases": "optional old ids that resolve to this capability",
            "dependencies": "optional capability ids that must exist",
            "surfaces": "optional discovery/call surfaces by channel",
        },
    }


def _require_text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{path} must be a non-empty string")
    return value.strip()


def _text_list(value: Any, path: str) -> list[str]:
    if not isinstance(value, list) or any(
            not isinstance(item, str) or not item.strip() for item in value):
        raise ValidationError(f"{path} must be a list of non-empty strings")
    return [item.strip() for item in value]


def _object_list(value: Any, path: str) -> list[dict]:
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValidationError(f"{path} must be a list of objects")
    return deepcopy(value)


def _schema_obj(value: Any, path: str, *, input_schema: bool = False) -> dict:
    if not isinstance(value, dict):
        raise ValidationError(f"{path} must be an object")
    if input_schema and value.get("type") not in (None, "object"):
        raise ValidationError(f"{path}.type must be 'object' for form generation")
    return deepcopy(value)


def _validate_entry(raw: Any, index: int) -> dict:
    path = f"entries[{index}]"
    if not isinstance(raw, dict):
        raise ValidationError(f"{path} must be an object")
    unknown = sorted(set(raw) - _ALLOWED_ENTRY_FIELDS)
    if unknown:
        raise ValidationError(f"{path} has unknown fields: {', '.join(unknown)}")
    missing = [name for name in REQUIRED_ENTRY_FIELDS if name not in raw]
    if missing:
        raise ValidationError(f"{path} is missing fields: {', '.join(missing)}")
    entry = deepcopy(raw)
    entry["id"] = _require_text(raw["id"], f"{path}.id")
    entry["version"] = _require_text(raw["version"], f"{path}.version")
    entry["name"] = _require_text(raw["name"], f"{path}.name")
    entry["description"] = _require_text(raw["description"], f"{path}.description")
    entry["counterexamples"] = _text_list(raw["counterexamples"], f"{path}.counterexamples")
    if not entry["counterexamples"]:
        raise ValidationError(f"{path}.counterexamples must not be empty")
    if not isinstance(raw["preconditions"], list):
        raise ValidationError(f"{path}.preconditions must be a list")
    entry["preconditions"] = deepcopy(raw["preconditions"])
    permission = raw["permission"]
    if isinstance(permission, str):
        permission = _require_text(permission, f"{path}.permission")
    elif isinstance(permission, list):
        permission = _text_list(permission, f"{path}.permission")
        if not permission:
            raise ValidationError(f"{path}.permission must not be empty")
    else:
        raise ValidationError(f"{path}.permission must be a string or list")
    entry["permission"] = permission
    if raw["risk"] not in RISK_LEVELS:
        raise ValidationError(f"{path}.risk must be one of {', '.join(RISK_LEVELS)}")
    entry["input_schema"] = _schema_obj(raw["input_schema"], f"{path}.input_schema",
                                         input_schema=True)
    entry["output_schema"] = _schema_obj(raw["output_schema"], f"{path}.output_schema")
    entry["examples"] = _object_list(raw["examples"], f"{path}.examples")
    entry["errors"] = _object_list(raw["errors"], f"{path}.errors")
    for i, error in enumerate(entry["errors"]):
        if not isinstance(error.get("code"), str) or not error["code"].strip():
            raise ValidationError(f"{path}.errors[{i}].code must be a non-empty string")
        if not isinstance(error.get("message"), str) or not error["message"].strip():
            raise ValidationError(f"{path}.errors[{i}].message must be a non-empty string")
    idempotency = raw["idempotency"]
    if idempotency not in ("none", "required", "natural_key"):
        raise ValidationError(
            f"{path}.idempotency must be none, required or natural_key")
    verification = raw["verification"]
    if isinstance(verification, str):
        _require_text(verification, f"{path}.verification")
    elif not isinstance(verification, dict):
        raise ValidationError(f"{path}.verification must be a string or object")
    aliases = raw.get("aliases", [])
    aliases = _text_list(aliases, f"{path}.aliases")
    if entry["id"] in aliases:
        raise ValidationError(f"{path}.aliases must not contain its own id")
    if len(set(aliases)) != len(aliases):
        raise ValidationError(f"{path}.aliases contains duplicates")
    dependencies = _text_list(raw.get("dependencies", []), f"{path}.dependencies")
    if entry["id"] in dependencies:
        raise ValidationError(f"{path}.dependencies must not contain its own id")
    if "deprecated" in raw and not isinstance(raw["deprecated"], bool):
        raise ValidationError(f"{path}.deprecated must be a boolean")
    replaced_by = raw.get("replaced_by")
    if replaced_by is not None:
        replaced_by = _require_text(replaced_by, f"{path}.replaced_by")
    if raw.get("deprecated") and not replaced_by:
        raise ValidationError(f"{path}.replaced_by is required when deprecated")
    surfaces = raw.get("surfaces", {})
    if not isinstance(surfaces, dict):
        raise ValidationError(f"{path}.surfaces must be an object")
    metadata = raw.get("metadata", {})
    if not isinstance(metadata, dict):
        raise ValidationError(f"{path}.metadata must be an object")
    entry.update({
        "aliases": aliases, "dependencies": dependencies,
        "replaced_by": replaced_by, "deprecated": bool(raw.get("deprecated", False)),
        "surfaces": deepcopy(surfaces), "metadata": deepcopy(metadata),
    })
    return entry


def _index(entries: list[dict]) -> tuple[dict[str, dict], dict[str, str]]:
    by_id: dict[str, dict] = {}
    aliases: dict[str, str] = {}
    for entry in entries:
        if entry["id"] in by_id:
            raise ValidationError(f"duplicate capability id: {entry['id']!r}")
        by_id[entry["id"]] = entry
    for entry in entries:
        for alias in entry.get("aliases", []):
            if alias in by_id:
                raise ValidationError(
                    f"alias {alias!r} is already a capability id in this catalogue")
            if alias in aliases:
                raise ValidationError(f"duplicate capability alias: {alias!r}")
            aliases[alias] = entry["id"]
    return by_id, aliases


def _validate_references(entries: list[dict], by_id: dict[str, dict],
                         aliases: dict[str, str]) -> None:
    known = set(by_id) | set(aliases)
    for entry in entries:
        for dep in entry.get("dependencies", []):
            if dep not in known:
                raise ValidationError(
                    f"capability {entry['id']!r} has unknown dependency {dep!r}")
        replaced = entry.get("replaced_by")
        if replaced is not None and replaced not in known:
            raise ValidationError(
                f"capability {entry['id']!r} has unknown replaced_by {replaced!r}")
        if replaced is not None and replaced == entry["id"]:
            raise ValidationError(
                f"capability {entry['id']!r} cannot replace itself")


def _previous_aliases(entries: list[dict]) -> dict[str, str]:
    return {alias: entry["id"] for entry in entries
            for alias in entry.get("aliases", [])}


def _validate_migration(previous: list[dict], current: list[dict],
                        current_ids: dict[str, dict],
                        current_aliases: dict[str, str]) -> None:
    if not previous:
        return
    old_ids = {entry["id"] for entry in previous}
    removed = sorted(old_ids - set(current_ids))
    missing_alias = [old for old in removed if old not in current_aliases]
    if missing_alias:
        raise ValidationError(
            "breaking rename or removal without an alias: "
            + ", ".join(missing_alias))
    # An old alias must stay resolvable too, otherwise old clients silently
    # drift to a different capability after a later publication.
    for alias, old_target in _previous_aliases(previous).items():
        if alias not in current_ids and alias not in current_aliases:
            raise ValidationError(
                f"deprecated alias {alias!r} was removed; keep it on the "
                "replacement entry")
    # A new id must not recycle an id that used to be an alias of another.
    old_aliases = _previous_aliases(previous)
    recycled = sorted(new_id for new_id in current_ids if new_id in old_aliases)
    if recycled:
        raise ValidationError(
            "capability id was previously a deprecated alias and cannot be "
            "reused: " + ", ".join(recycled))


def _fingerprint(entries: list[dict]) -> str:
    raw = json.dumps(entries, ensure_ascii=False, sort_keys=True, default=str)
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def entry_views(entry: dict) -> dict:
    """Project one catalogue entry into form, tool-summary and example views."""
    input_schema = entry.get("input_schema") or {}
    properties = input_schema.get("properties") or {}
    required = set(input_schema.get("required") or [])
    fields = []
    if isinstance(properties, dict):
        for name, spec in properties.items():
            spec = spec if isinstance(spec, dict) else {}
            field = {
                "name": name,
                "type": spec.get("type", "string"),
                "required": name in required,
                "title": spec.get("title") or name,
                "description": spec.get("description") or "",
            }
            if "enum" in spec:
                field["enum"] = deepcopy(spec["enum"])
            if "default" in spec:
                field["default"] = deepcopy(spec["default"])
            fields.append(field)
    return {
        "form": {"fields": fields, "required": [f["name"] for f in fields
                                               if f["required"]]},
        "tool_summary": {
            "name": entry["id"],
            "version": entry["version"],
            "description": entry["description"],
            "input_schema": deepcopy(entry.get("input_schema") or {}),
            "output_schema": deepcopy(entry.get("output_schema") or {}),
            "permission": deepcopy(entry.get("permission")),
            "risk": entry.get("risk"),
            "idempotency": entry.get("idempotency"),
        },
        "examples": deepcopy(entry.get("examples") or []),
    }


class CapabilityCatalog:
    """Registry use cases bound to one platform context (M01.2)."""

    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def _pointer(self, workspace_id: str) -> dict | None:
        return self._ctx.repo.get(_CATALOG_KIND, workspace_id, _CURRENT_ID)

    def _version_row(self, workspace_id: str, version: str | None) -> dict | None:
        if version is None:
            pointer = self._pointer(workspace_id)
            version = pointer.get("catalog_version") if pointer else None
        if not version:
            return None
        return self._ctx.repo.get(_VERSION_KIND, workspace_id, f"catalog:{version}")

    def get(self, workspace_id: str, actor: str, version: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        pointer = self._pointer(workspace_id)
        if pointer is None and version is None:
            return {
                "schema": CATALOG_SCHEMA, "catalog_version": None,
                "entry_count": 0, "entries": [], "published_at": None,
                "published_by": None, "fingerprint": None,
            }
        row = self._version_row(workspace_id, version)
        if row is None:
            raise NotFoundError(f"capability catalog version {version!r} not found")
        return {
            "schema": row.get("schema", CATALOG_SCHEMA),
            "catalog_version": row["catalog_version"],
            "entry_count": len(row.get("entries", [])),
            "entries": deepcopy(row.get("entries", [])),
            "published_at": row.get("published_at"),
            "published_by": row.get("published_by"),
            "previous_version": row.get("previous_version"),
            "fingerprint": row.get("fingerprint"),
            "compatibility": deepcopy(row.get("compatibility", {})),
        }

    def list(self, workspace_id: str, actor: str, version: str | None = None) -> dict:
        """Alias used by the MCP discovery surface; same shape as get()."""
        return self.get(workspace_id, actor, version=version)

    def describe(self, workspace_id: str, actor: str, capability_id: str,
                 version: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if not isinstance(capability_id, str) or not capability_id.strip():
            raise ValidationError("capability_id must be a non-empty string")
        catalog = self.get(workspace_id, actor, version=version)
        entries = catalog.get("entries", [])
        by_id, aliases = _index(entries)
        requested = capability_id.strip()
        if requested in by_id:
            selected = by_id[requested]
            return {
                "capability": deepcopy(selected),
                "views": entry_views(selected),
                "requested_id": requested,
                "resolved_id": requested,
                "deprecated_alias": None,
                "warning": None,
                "catalog_version": catalog["catalog_version"],
            }
        resolved_id = aliases.get(requested)
        if resolved_id is None:
            raise NotFoundError(f"capability {requested!r} not found")
        return {
            "capability": deepcopy(by_id[resolved_id]),
            "views": entry_views(by_id[resolved_id]),
            "requested_id": requested,
            "resolved_id": resolved_id,
            "deprecated_alias": requested,
            "warning": (
                f"能力标识 {requested!r} 已弃用，请改用 {resolved_id!r}；"
                "旧标识仍保留兼容解析。"),
            "catalog_version": catalog["catalog_version"],
        }

    def versions(self, workspace_id: str, actor: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = self._ctx.repo.list(_VERSION_KIND, workspace_id)
        rows.sort(key=lambda row: int(row.get("catalog_version") or 0))
        return [
            {key: deepcopy(row.get(key)) for key in (
                "catalog_version", "entry_count", "published_at",
                "published_by", "previous_version", "fingerprint", "schema")}
            for row in rows
        ]

    def publish(self, workspace_id: str, actor: str, entries: list[dict],
                base_version: str | None = None,
                compatibility: dict | None = None) -> dict:
        """Validate all entries, then atomically switch the current pointer."""
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(entries, list):
            raise ValidationError("entries must be a list")
        if compatibility is not None and not isinstance(compatibility, dict):
            raise ValidationError("compatibility must be an object")
        normalized = [_validate_entry(entry, index)
                      for index, entry in enumerate(entries)]
        by_id, aliases = _index(normalized)
        _validate_references(normalized, by_id, aliases)

        with self._ctx.transaction():
            pointer = self._pointer(workspace_id)
            stored, pointer_version = self._ctx.repo.get_versioned(
                _CATALOG_KIND, workspace_id, _CURRENT_ID) or ({}, 0)
            current_version = (stored or {}).get("catalog_version")
            if current_version is None:
                if base_version not in (None, ""):
                    raise ConcurrencyConflictError(
                        "capability catalog base_version does not exist")
                previous = []
            else:
                if not base_version:
                    raise ValidationError(
                        "base_version is required when a catalogue already exists")
                if str(base_version) != str(current_version):
                    raise ConcurrencyConflictError(
                        "capability catalog base_version is stale "
                        f"(expected {current_version!r}, got {base_version!r})")
                previous_row = self._version_row(workspace_id, current_version)
                if previous_row is None:
                    raise NotFoundError(
                        f"current capability catalog {current_version!r} is missing")
                previous = previous_row.get("entries", [])
            _validate_migration(previous, normalized, by_id, aliases)
            version = str(int(current_version or 0) + 1)
            now = self._ctx.clock()
            fingerprint = _fingerprint(normalized)
            version_id = f"catalog:{version}"
            self._ctx.repo.put(_VERSION_KIND, workspace_id, version_id, {
                "id": version_id, "workspace_id": workspace_id,
                "catalog_version": version, "schema": CATALOG_SCHEMA,
                "entries": normalized, "entry_count": len(normalized),
                "previous_version": current_version,
                "published_at": now, "published_by": actor,
                "fingerprint": fingerprint,
                "compatibility": deepcopy(compatibility or {}),
            })
            self._ctx.repo.put_if_version(
                _CATALOG_KIND, workspace_id, _CURRENT_ID, {
                    "id": _CURRENT_ID, "workspace_id": workspace_id,
                    "catalog_version": version, "schema": CATALOG_SCHEMA,
                    "published_at": now, "published_by": actor,
                    "entry_count": len(normalized),
                    "current_version_id": version_id,
                    "fingerprint": fingerprint,
                }, pointer_version)
            self._ctx.audit_event(actor, workspace_id,
                                  "capability_catalog.publish", version,
                                  {"entry_count": len(normalized),
                                   "base_version": current_version})
        return {
            "catalog_version": version,
            "schema": CATALOG_SCHEMA,
            "entry_count": len(normalized),
            "previous_version": current_version,
            "published_at": now,
            "published_by": actor,
            "fingerprint": fingerprint,
            "entry_ids": sorted(by_id),
        }
