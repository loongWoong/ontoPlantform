"""Datasource discovery snapshots with explicit sampling and safe paging (M04.1)."""

from __future__ import annotations

from copy import deepcopy
import fnmatch
import hashlib
from itertools import islice
import json
from pathlib import Path
import sqlite3
from typing import Any

from ..errors import ConnectorError, NotFoundError, QuerySourceTimeoutError, ValidationError
from .common import ApplicationContext

DISCOVERY_SCHEMA = "onto.source-discovery/1"
SNAPSHOT_KIND = "source_snapshot"
_SENSITIVE = ("password", "secret", "token", "api_key", "apikey", "authorization",
              "phone", "mobile", "id_card", "idcard", "email", "plate")
_MASK = "***"
_REQUIRED_CONFIG = {
    "static": (), "sqlite": ("path",), "rest": ("base_url",),
    "mysql": ("profile",), "trino": ("profile",), "elasticsearch": ("profile",),
}


def discovery_contract() -> dict:
    return {
        "schema": DISCOVERY_SCHEMA,
        "discover": "source.discover(connection_ref, scope, cursor) -> snapshot_ref, assets[], denied_count",
        "pagination": "same snapshot pages; cursor encodes snapshot_ref and offset",
        "scope": "null/'*', list include names, or {include,exclude,read_only,max_assets}",
        "credential": "credential_ref env:/vault:/secret:/ref: only; raw secret fields rejected",
        "phases": ["network", "auth", "read"],
        "snapshot": "content-addressed by metadata, visible samples and read status; assets dedupe by stable id",
        "sampling": "explicit limit 1..100; sensitive field values masked",
        "denied": "denied asset names are omitted, only denied_count is returned",
        "timeout": "partial snapshot returns timeout count/status and a cursor; retry cursor reads same snapshot",
        "errors": ["validation", "not_found", "access_denied"],
    }


def _digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _mask_value(value: Any) -> Any:
    if value is None or value == "":
        return value
    return _MASK


def sensitive_field(key: str) -> bool:
    return any(part in str(key).lower() for part in _SENSITIVE)


def _mask_row(row: dict) -> dict:
    out = {}
    for key, value in row.items():
        if sensitive_field(key):
            out[key] = _mask_value(value)
        else:
            out[key] = value
    return out


def _asset_id(workspace_id: str, connection_ref: str, name: str) -> str:
    return "asset_" + _digest([workspace_id, connection_ref, name])[:16]


def _classify(exc: Exception) -> str:
    text = str(exc).lower()
    if isinstance(exc, PermissionError) or any(word in text for word in (
            "permission denied", "not authorized", "unauthorized", "access denied",
            "forbidden", "401", "403")):
        return "read_denied"
    if isinstance(exc, QuerySourceTimeoutError) or isinstance(exc, TimeoutError) or any(
            word in text for word in ("timed out", "timeout")):
        return "timeout"
    if any(word in text for word in ("expired", "credential", "invalid password",
                                      "authentication", "login")):
        return "credential_expired"
    if any(word in text for word in ("network", "connection refused", "unreachable",
                                      "dns", "socket")):
        return "network_error"
    return "read_failed"


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


class SourceDiscovery:
    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return discovery_contract()

    def _scope(self, scope: Any) -> dict:
        if scope in (None, ""):
            return {"include": None, "exclude": [], "read_only": True, "max_assets": 1000}
        if scope == "*":
            return {"include": None, "exclude": [], "read_only": True, "max_assets": 1000}
        if isinstance(scope, list):
            return {"include": [str(x) for x in scope], "exclude": [],
                    "read_only": True, "max_assets": 1000}
        if not isinstance(scope, dict):
            raise ValidationError("scope must be a list or object")
        allowed = {"include", "exclude", "read_only", "max_assets"}
        unknown = sorted(set(scope) - allowed)
        if unknown:
            raise ValidationError(f"unknown scope fields: {unknown}")
        if scope.get("read_only") is False:
            raise ValidationError("source discovery is read-only; read_only=false is rejected")
        include = scope.get("include")
        if include is not None:
            if isinstance(include, str):
                include = [include]
            if not isinstance(include, list):
                raise ValidationError("scope.include must be a list")
            include = [str(x) for x in include]
        exclude = scope.get("exclude") or []
        if isinstance(exclude, str):
            exclude = [exclude]
        if not isinstance(exclude, list):
            raise ValidationError("scope.exclude must be a list")
        max_assets = int(scope.get("max_assets") or 1000)
        if not 1 <= max_assets <= 1000:
            raise ValidationError("scope.max_assets must be between 1 and 1000")
        return {"include": include, "exclude": [str(x) for x in exclude],
                "read_only": True, "max_assets": max_assets}

    def _matches(self, name: str, scope: dict) -> bool:
        if scope.get("include") is not None and not any(
                fnmatch.fnmatch(name, pattern) for pattern in scope["include"]):
            return False
        return not any(fnmatch.fnmatch(name, pattern) for pattern in scope.get("exclude") or [])

    def _validate_config(self, source: dict) -> None:
        config = source.get("config") or {}
        if not isinstance(config, dict):
            raise ValidationError("datasource config must be an object")
        raw = {"password", "api_key", "apikey", "token", "secret", "authorization"}
        if raw & set(config):
            raise ValidationError(
                "connection config must use credential_ref, not raw secret fields")
        ref = config.get("credential_ref")
        if ref is not None:
            if not isinstance(ref, str) or not ref.startswith(
                    ("env:", "vault:", "secret:", "ref:")) or any(ch.isspace() for ch in ref):
                raise ValidationError(
                    "credential_ref must be an env:/vault:/secret:/ref: reference")
        kind = str(source.get("kind") or "")
        required = _REQUIRED_CONFIG.get(kind)
        if required is not None:
            missing = [key for key in required if not config.get(key)]
            if missing:
                raise ValidationError(
                    f"datasource kind {kind!r} requires config fields {missing}")

    def _snapshot_for_cursor(self, workspace_id: str, cursor: Any) -> tuple[dict, int]:
        if not isinstance(cursor, str) or "|" not in cursor:
            raise ValidationError("cursor must be an opaque snapshot cursor")
        ref, offset_text = cursor.split("|", 1)
        try:
            offset = int(offset_text)
        except ValueError:
            raise ValidationError("invalid snapshot cursor") from None
        if offset < 0:
            raise ValidationError("invalid snapshot cursor")
        row = self._ctx.repo.get(SNAPSHOT_KIND, workspace_id, ref)
        if row is None:
            raise ValidationError("snapshot cursor is no longer available")
        return row, offset

    def _result(self, snapshot: dict, offset: int, page_size: int,
                status: str = "ok", **extra: Any) -> dict:
        assets = snapshot.get("assets") or []
        page = deepcopy(assets[offset:offset + page_size])
        next_cursor = (f"{snapshot['snapshot_ref']}|{offset + page_size}"
                       if offset + page_size < len(assets) else None)
        return {
            "schema": DISCOVERY_SCHEMA, "snapshot_ref": snapshot["snapshot_ref"],
            "connection_ref": snapshot.get("connection_ref"),
            "assets": page, "denied_count": snapshot.get("denied_count", 0),
            "total_assets": len(assets), "next_cursor": next_cursor,
            "status": status, **extra,
        }

    def discover(self, workspace_id: str, actor: str, connection_ref: str,
                 scope: Any = None, cursor: str | None = None, *,
                 limit: int = 20) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(connection_ref, str) or not connection_ref.strip():
            raise ValidationError("connection_ref must be a datasource reference")
        connection_ref = connection_ref.strip()
        parsed_scope = self._scope(scope)
        try:
            page_size = max(1, min(100, int(limit)))
        except (TypeError, ValueError):
            raise ValidationError("sample limit must be an integer") from None
        if cursor not in (None, ""):
            snapshot, offset = self._snapshot_for_cursor(workspace_id, cursor)
            if snapshot.get("connection_ref") != connection_ref:
                raise ValidationError("cursor belongs to another connection")
            if scope not in (None, "", "*") and snapshot.get("scope_digest") != _digest(parsed_scope):
                raise ValidationError("cursor belongs to another discovery scope")
            return self._result(snapshot, offset, page_size)

        source = self._ctx.repo.get("datasource", workspace_id, connection_ref)
        if source is None:
            raise NotFoundError(f"datasource not found: {connection_ref!r}")
        self._validate_config(source)
        source_kind = str(source.get("kind") or "")
        scope_digest = _digest(parsed_scope)
        assets: list[dict] = []
        denied_count = 0
        timeout_count = 0
        read_failed = 0
        diagnostics = {"phase": "connection", "network": "ok", "auth": "ok"}

        if source_kind == "sqlite":
            try:
                found_assets, denied_count, timeout_count = self._sqlite_assets(
                    workspace_id, connection_ref, source, parsed_scope, page_size)
                assets.extend(found_assets)
            except Exception as exc:
                category = _classify(exc)
                return self._connection_failure(workspace_id, connection_ref, category,
                                                 scope_digest, cursor)
        else:
            try:
                from .data_usecases import _source_connector
                connector = _source_connector(source_kind, source.get("config") or {},
                                              workspace_id)
                tested = connector.test()
                if tested is False:
                    raise ConnectorError("connector reported not ready")
            except Exception as exc:
                category = _classify(exc)
                return self._connection_failure(workspace_id, connection_ref, category,
                                                 scope_digest, cursor)
            declared = source.get("assets") or {}
            for name, asset in declared.items():
                if not self._matches(str(name), parsed_scope):
                    continue
                if len(assets) >= parsed_scope["max_assets"]:
                    break
                row = self._generic_asset(workspace_id, connection_ref, str(name),
                                           asset or {}, connector, page_size, source_kind)
                if row.get("_denied"):
                    denied_count += 1
                    continue
                if row.get("_timeout"):
                    timeout_count += 1
                if row.get("_read_failed"):
                    read_failed += 1
                row.pop("_denied", None)
                row.pop("_timeout", None)
                row.pop("_read_failed", None)
                assets.append(row)

        deduped = list({row["asset_id"]: row for row in assets}.values())
        digest = _digest({"connection_ref": connection_ref, "kind": source_kind,
                          "scope_digest": scope_digest, "assets": deduped,
                          "timeout_count": timeout_count, "read_failed_count": read_failed,
                          "denied_count": denied_count})
        snapshot_ref = "snapshot_" + digest[:16]
        snapshot = {
            "id": snapshot_ref, "snapshot_ref": snapshot_ref,
            "schema": DISCOVERY_SCHEMA, "workspace_id": workspace_id,
            "connection_ref": connection_ref, "kind": source_kind,
            "scope": parsed_scope, "scope_digest": scope_digest,
            "assets": deduped, "denied_count": denied_count,
            "timeout_count": timeout_count, "read_failed_count": read_failed,
            "digest": digest, "created_at": self._ctx.clock(),
            "actor": actor, "diagnostics": diagnostics,
        }
        with self._ctx.transaction():
            previous = self._ctx.repo.get(SNAPSHOT_KIND, workspace_id, snapshot_ref)
            if previous:
                if previous.get("digest") != digest:
                    raise ValidationError("snapshot reference conflict")
                snapshot = previous
            else:
                self._ctx.repo.put(SNAPSHOT_KIND, workspace_id, snapshot_ref, snapshot)
            self._ctx.audit_event(actor, workspace_id, "source.discovered",
                                  connection_ref, {"snapshot_ref": snapshot_ref,
                                                   "asset_count": len(deduped),
                                                   "denied_count": denied_count,
                                                   "timeout_count": timeout_count})
        status = "partial" if timeout_count or read_failed else "ok"
        return self._result(snapshot, 0, page_size, status=status,
                            timeout_count=timeout_count,
                            read_failed_count=read_failed)

    def _connection_failure(self, workspace_id: str, connection_ref: str,
                            category: str, scope_digest: str,
                            cursor: str | None) -> dict:
        status = {"credential_expired": "credential_expired",
                  "timeout": "network_timeout",
                  "network_error": "network_error"}.get(category, "connection_error")
        next_action = None
        if category == "credential_expired":
            next_action = {"action": "update_credential_ref",
                           "message": "凭据已过期，请更新 credential_ref 后重试"}
        return {"schema": DISCOVERY_SCHEMA, "snapshot_ref": None, "assets": [],
                "denied_count": 0, "next_cursor": cursor, "status": status,
                "diagnostics": {"phase": "connection", "category": category},
                "next_action": next_action, "scope_digest": scope_digest}

    @staticmethod
    def _column_type(values: list[Any]) -> str:
        for value in values:
            if value is None:
                continue
            if isinstance(value, bool):
                return "boolean"
            if isinstance(value, int):
                return "integer"
            if isinstance(value, float):
                return "number"
            return "string"
        return "unknown"

    def _generic_asset(self, workspace_id: str, connection_ref: str, name: str,
                       asset: dict, connector: Any, limit: int, source_kind: str) -> dict:
        config = asset.get("config") if isinstance(asset, dict) else {}
        config = config if isinstance(config, dict) else {}
        rows: list[dict] = []
        status = "readable"
        flags: dict = {}
        total = None
        try:
            if source_kind == "static":
                records = config.get("rows")
                if not isinstance(records, list):
                    raise ValidationError("静态表缺少完整记录。")
                total = len(records)
                rows = records[:limit + 1]
            else:
                # A connector may be paginated or streaming. Even exhausting a
                # single fetch is not proof of the source's total row count.
                rows = list(islice(connector.fetch(config), limit + 1))
        except Exception as exc:
            category = _classify(exc)
            if category == "read_denied":
                flags["_denied"] = True
                return flags
            if category == "timeout":
                flags["_timeout"] = True
                status = "timeout"
            else:
                flags["_read_failed"] = True
                status = "read_failed"
        limited = rows[:limit]
        columns = []
        if limited:
            for key in dict.fromkeys(k for row in limited if isinstance(row, dict) for k in row):
                values = [row.get(key) for row in limited if isinstance(row, dict)]
                columns.append({"name": str(key), "type": self._column_type(values),
                                "nullable": any(v is None for v in values)})
        keys = config.get("keys") or config.get("primary_key") or config.get("key_fields") or []
        if isinstance(keys, str):
            keys = [keys]
        return {
            "asset_id": _asset_id(workspace_id, connection_ref, name),
            "name": name, "asset_kind": "asset", "columns": columns,
            "keys": [str(k) for k in keys],
            "updated_at": config.get("updated_at") or config.get("modified_at"),
            "sample": [_mask_row(row) for row in limited if isinstance(row, dict)],
            "sample_limit": limit, "sample_count": len(limited),
            "total_count": total, "total_verified": total is not None, "truncated": len(rows) > limit,
            "read_status": status,
            **flags,
        }

    def _sqlite_assets(self, workspace_id: str, connection_ref: str, source: dict,
                       scope: dict, limit: int) -> tuple[list[dict], int, int]:
        path = Path(str((source.get("config") or {}).get("path") or ""))
        if not path.exists():
            raise ConnectorError("sqlite database file does not exist")
        uri = path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        assets: list[dict] = []
        denied = 0
        timeouts = 0
        try:
            conn.execute("BEGIN")
            names = conn.execute(
                "SELECT name, type FROM sqlite_master "
                "WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name").fetchall()
            for entry in names:
                name = str(entry["name"])
                if not self._matches(name, scope):
                    continue
                if len(assets) >= scope["max_assets"]:
                    break
                info = conn.execute(f"PRAGMA table_info({_quote_ident(name)})").fetchall()
                columns = [{"name": str(col["name"]), "type": str(col["type"] or "unknown"),
                            "nullable": not bool(col["notnull"]),
                            "primary_key": bool(col["pk"])} for col in info]
                keys = [str(col["name"]) for col in info if col["pk"]]
                for idx in conn.execute(f"PRAGMA index_list({_quote_ident(name)})").fetchall():
                    if not idx["unique"]:
                        continue
                    for col in conn.execute(f"PRAGMA index_info({_quote_ident(idx['name'])})"):
                        col_name = str(col["name"])
                        if col_name not in keys:
                            keys.append(col_name)
                sample_full = None
                updated_at = None
                table_timeout = False
                for candidate in ("updated_at", "modified_at", "changed_at", "last_modified"):
                    if any(str(col["name"]).lower() == candidate for col in info):
                        updated_at = candidate
                        break
                try:
                    rows = conn.execute(
                        f"SELECT * FROM {_quote_ident(name)} LIMIT ?", (limit,)).fetchall()
                    sample_full = [dict(row) for row in rows]
                    total_probe = conn.execute(
                        f"SELECT COUNT(*) AS n FROM {_quote_ident(name)}").fetchone()
                    total = int(total_probe["n"]) if total_probe else None
                    timestamp = None
                    if updated_at:
                        tv = conn.execute(
                            f"SELECT MAX({_quote_ident(updated_at)}) AS v "
                            f"FROM {_quote_ident(name)}").fetchone()
                        timestamp = tv["v"] if tv else None
                except Exception as exc:
                    category = _classify(exc)
                    if category == "read_denied":
                        denied += 1
                        continue
                    if category == "timeout":
                        timeouts += 1
                        table_timeout = True
                        sample_full, total, timestamp = [], None, None
                    else:
                        sample_full, total, timestamp = [], None, None
                sample = [_mask_row(row) for row in sample_full or []]
                assets.append({
                    "asset_id": _asset_id(workspace_id, connection_ref, name),
                    "name": name, "asset_kind": str(entry["type"] or "table"),
                    "columns": columns, "keys": keys, "updated_at": timestamp,
                    "updated_at_field": updated_at,
                    "sample": sample, "sample_limit": limit,
                    "sample_count": len(sample), "truncated": bool(total is not None and total > len(sample)),
                    "read_status": "timeout" if table_timeout else ("read_failed" if total is None else "readable"),
                    "row_count": total, "total_verified": total is not None,
                })
        finally:
            conn.close()
        return assets, denied, timeouts


__all__ = ["SourceDiscovery", "discovery_contract", "DISCOVERY_SCHEMA",
           "SNAPSHOT_KIND"]
