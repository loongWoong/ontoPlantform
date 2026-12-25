"""Application candidate bundles, approval publishing, rollback and guarded exports (M08.4)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json

from ..errors import AccessDeniedError, ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext

APP_DELIVERY_SCHEMA = "onto.app-delivery/1"
BUNDLE_KIND = "app_candidate_bundle"
APPROVAL_KIND = "app_publish_approval"
PUBLISHED_KIND = "app_published_version"
POINTER_KIND = "app_publish_pointer"
EXPORT_KIND = "app_export"


def app_delivery_contract() -> dict:
    return {
        "schema": APP_DELIVERY_SCHEMA,
        "bundle": "app.bundle(name, artifact_refs, navigation, roles, description?) -> bundle_ref candidate",
        "role_preview": "app.role_preview(bundle_ref, role) -> allowed/visible columns/navigation/artifacts",
        "approval": "app.request_publish_approval -> approval_ref; another editor approves",
        "publish": "app.publish(bundle_ref, approval_ref) -> published_ref, previous_ref; pointer switch and old version retained",
        "rollback": "app.rollback(app_name, published_ref?) switches pointer to prior/target published record",
        "export": "app.export(bundle_ref, role, ttl_seconds) -> export_ref, token, expires_at; editor only",
        "download": "app.download(export_ref, token) rechecks current membership/role and re-applies current field mask, never widens generated scope",
        "visibility": "role hidden_columns/allowed_columns remove values from role preview/export/download",
        "permissions": "application.publish owner; application.export editor; viewer can read published/role preview/download only if still a member",
        "errors": ["validation", "not_found", "conflict", "access_denied"],
    }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _flatten(row: dict) -> dict:
    out = deepcopy(row)
    dims = out.pop("dimensions", None)
    if isinstance(dims, dict):
        for key, value in dims.items():
            out.setdefault(key, value)
    return out


class AppDeliveryService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return app_delivery_contract()

    # ---- helpers ---------------------------------------------------------
    def _bundle(self, workspace_id: str, bundle_ref: str) -> dict:
        row = self._ctx.repo.get(BUNDLE_KIND, workspace_id, bundle_ref)
        if row is None:
            raise NotFoundError(f"app bundle not found: {bundle_ref!r}")
        return row

    def _role_map(self, bundle: dict) -> dict[str, dict]:
        out = {}
        raw = bundle.get("roles") or []
        if isinstance(raw, dict):
            for name, spec in raw.items():
                out[str(name)] = {"name": str(name), **deepcopy(spec if isinstance(spec, dict) else {})}
        else:
            for item in raw:
                spec = deepcopy(item) if isinstance(item, dict) else {"name": str(item)}
                name = str(spec.get("name") or spec.get("role") or spec.get("id") or "").strip()
                if name:
                    spec["name"] = name
                    out[name] = spec
        return out

    def _role_spec(self, bundle: dict, role: str) -> dict:
        roles = self._role_map(bundle)
        if role not in roles:
            raise ValidationError(f"role {role!r} is not a bundle role: {sorted(roles)}")
        return roles[role]

    def _membership_role(self, workspace_id: str, actor: str) -> str:
        row = self._ctx.repo.get("membership", workspace_id, actor)
        return str((row or {}).get("role") or "")

    def _require_publish(self, actor: str, workspace_id: str) -> None:
        self._ctx.require_action(actor, workspace_id, "application.publish")

    def _require_export(self, actor: str, workspace_id: str) -> None:
        self._ctx.require_action(actor, workspace_id, "application.export")

    @staticmethod
    def _normalize_roles(raw) -> list[dict]:
        if raw is None:
            raw = ["owner", "editor", "viewer"]
        if isinstance(raw, dict):
            items = [{"name": key, **(value if isinstance(value, dict) else {})}
                     for key, value in raw.items()]
        else:
            items = list(raw)
        roles = []
        for item in items:
            spec = deepcopy(item) if isinstance(item, dict) else {"name": str(item)}
            name = str(spec.get("name") or spec.get("role") or spec.get("id") or "").strip()
            if not name:
                raise ValidationError("bundle role requires a name")
            spec["name"] = name
            spec["allowed"] = bool(spec.get("allowed", True))
            spec["hidden_columns"] = [str(x) for x in (spec.get("hidden_columns") or spec.get("hidden") or [])]
            allowed = spec.get("allowed_columns") or spec.get("visible_columns") or spec.get("fields")
            spec["allowed_columns"] = [str(x) for x in allowed] if allowed is not None else None
            roles.append(spec)
        return roles

    def _query_rows(self, record: dict) -> tuple[list[str], list[dict]]:
        result = record.get("result") or {}
        rows_raw = result.get("rows")
        if rows_raw is None:
            rows_raw = result.get("values")
        if rows_raw is None:
            rows_raw = result.get("items") or []
        rows = [_flatten(row) for row in rows_raw if isinstance(row, dict)]
        columns = result.get("columns")
        if isinstance(columns, list) and columns:
            columns = [str(c) for c in columns]
        else:
            columns = []
        for row in rows:
            for key in row:
                if key not in columns:
                    columns.append(str(key))
        return columns, rows

    def _visible_columns(self, role_spec: dict, columns: list[str]) -> tuple[list[str], list[str]]:
        allowed = role_spec.get("allowed_columns")
        hidden = set(role_spec.get("hidden_columns") or [])
        visible = []
        for column in columns:
            if allowed is not None and column not in allowed:
                continue
            if column in hidden:
                continue
            visible.append(column)
        hidden_columns = [c for c in columns if c not in visible]
        return visible, hidden_columns

    def _filtered_rows(self, role_spec: dict, columns: list[str],
                       rows: list[dict]) -> tuple[list[str], list[str], list[dict]]:
        visible, hidden = self._visible_columns(role_spec, columns)
        return visible, hidden, [
            {key: row.get(key) for key in visible if key in row} for row in rows]

    # ---- bundle / role preview ------------------------------------------
    def bundle(self, workspace_id: str, actor: str, name: str,
               artifact_refs: list[str], *, navigation=None, roles=None,
               description: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("app name is required")
        if not isinstance(artifact_refs, list) or not artifact_refs:
            raise ValidationError("artifact_refs must be a non-empty list")
        artifacts = []
        query_refs = []
        for ref in artifact_refs:
            artifact = self._platform.view.get_artifact(workspace_id, actor, str(ref))
            if artifact.get("status") != "ready":
                raise ValidationError(f"artifact {ref!r} is not ready")
            summary = {"artifact_ref": ref,
                       "draft_ref": artifact.get("draft_ref"),
                       "draft_digest": artifact.get("draft_digest"),
                       "engine_version": artifact.get("engine_version"),
                       "engine_digest": artifact.get("engine_digest"),
                       "query_refs": list(artifact.get("query_refs") or []),
                       "artifact_digest": _digest({k: artifact.get(k) for k in
                           ("draft_ref", "draft_digest", "engine_version", "engine_digest",
                            "components", "query_refs")})}
            artifacts.append(summary)
            for query_ref in summary["query_refs"]:
                if query_ref not in query_refs:
                    query_refs.append(query_ref)
        dependencies = []
        for query_ref in query_refs:
            try:
                query = self._platform.query.get(workspace_id, actor, query_ref)
            except Exception:
                raise ValidationError(f"query dependency not readable: {query_ref!r}") from None
            columns, _rows = self._query_rows(query)
            result = query.get("result") or {}
            dependencies.append({"query_ref": query_ref,
                                 "kind": query.get("kind"),
                                 "metric_version": query.get("metric_version"),
                                 "dimensions": list(query.get("dimensions") or []),
                                 "unit": result.get("unit") or "",
                                 "columns": columns,
                                 "evidence_ref": query.get("evidence_ref"),
                                 "result_ref": query.get("result_ref"),
                                 "query_digest": _digest({k: query.get(k) for k in
                                     ("kind", "metric_version", "dimensions", "sort",
                                      "window", "evidence_ref", "result_ref", "result")})})
        normalized_roles = self._normalize_roles(roles)
        bundle_ref = "app_bundle_" + self._ctx.id_factory()
        bundle = {"id": bundle_ref, "bundle_ref": bundle_ref,
                  "schema": APP_DELIVERY_SCHEMA, "workspace_id": workspace_id,
                  "name": name.strip(), "description": str(description or ""),
                  "status": "candidate", "artifacts": artifacts,
                  "artifact_refs": list(artifact_refs), "query_refs": query_refs,
                  "query_dependencies": dependencies,
                  "navigation": deepcopy(navigation or []),
                  "roles": normalized_roles,
                  "artifact_digest": _digest([a["artifact_digest"] for a in artifacts]),
                  "query_digest": _digest([d["query_digest"] for d in dependencies]),
                  "created_at": self._ctx.clock(), "created_by": actor}
        bundle["bundle_digest"] = _digest({k: bundle.get(k) for k in
            ("workspace_id", "name", "artifacts", "query_dependencies",
             "navigation", "roles")})
        self._ctx.repo.put(BUNDLE_KIND, workspace_id, bundle_ref, bundle)
        self._ctx.audit_event(actor, workspace_id, "app.bundle", bundle_ref,
                              {"name": bundle["name"], "artifacts": len(artifacts),
                               "queries": len(dependencies)})
        return bundle

    def get_bundle(self, workspace_id: str, actor: str, bundle_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        return self._bundle(workspace_id, bundle_ref)

    def role_preview(self, workspace_id: str, actor: str, bundle_ref: str,
                     role: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        bundle = self._bundle(workspace_id, bundle_ref)
        spec = self._role_spec(bundle, role)
        queries = []
        for dep in bundle.get("query_dependencies") or []:
            try:
                query = self._platform.query.get(workspace_id, actor, dep["query_ref"])
                columns, rows = self._query_rows(query)
            except Exception:
                columns, rows = list(dep.get("columns") or []), []
            visible, hidden, preview_rows = self._filtered_rows(spec, columns, rows[:5])
            queries.append({"query_ref": dep["query_ref"], "columns": visible,
                            "hidden_columns": hidden, "preview_rows": preview_rows})
        allowed = bool(spec.get("allowed", True))
        return {"schema": APP_DELIVERY_SCHEMA, "bundle_ref": bundle_ref,
                "bundle_digest": bundle.get("bundle_digest"), "role": role,
                "allowed": allowed,
                "artifacts": deepcopy(bundle.get("artifacts") or []) if allowed else [],
                "navigation": deepcopy(bundle.get("navigation") or []) if allowed else [],
                "queries": queries if allowed else [],
                "hidden_columns": sorted({c for q in queries for c in q["hidden_columns"]}),
                "role_policy": {k: deepcopy(spec.get(k)) for k in
                                ("allowed", "hidden_columns", "allowed_columns")}}

    # ---- approval and publish --------------------------------------------
    def request_publish_approval(self, workspace_id: str, actor: str,
                                 bundle_ref: str, ttl_seconds: int = 3600) -> dict:
        self._require_publish(actor, workspace_id)
        bundle = self._bundle(workspace_id, bundle_ref)
        if type(ttl_seconds) is not int or ttl_seconds <= 0:
            raise ValidationError("ttl_seconds must be a positive integer")
        approval_ref = "app_publish_approval_" + self._ctx.id_factory()
        now = self._ctx.clock()
        row = {"id": approval_ref, "approval_ref": approval_ref,
               "workspace_id": workspace_id, "bundle_ref": bundle_ref,
               "bundle_digest": bundle.get("bundle_digest"),
               "requester": actor, "status": "pending", "comment": "",
               "created_at": now,
               "expires_at": _iso(_parse(now) + timedelta(seconds=ttl_seconds))}
        self._ctx.repo.put(APPROVAL_KIND, workspace_id, approval_ref, row)
        return row

    def approve_publish(self, workspace_id: str, actor: str, approval_ref: str,
                        approved: bool = True, comment: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if type(approved) is not bool:
            raise ValidationError("approved must be explicit boolean")
        row = self._ctx.repo.get(APPROVAL_KIND, workspace_id, approval_ref)
        if row is None:
            raise NotFoundError(f"app publish approval not found: {approval_ref!r}")
        if row.get("status") != "pending":
            raise ValidationError("app publish approval is not pending")
        if actor == row.get("requester"):
            raise ValidationError("app publish approval requires a different editor")
        if _parse(self._ctx.clock()) >= _parse(row["expires_at"]):
            raise ValidationError("app publish approval has expired")
        row = deepcopy(row)
        row.update({"status": "approved" if approved else "rejected",
                    "approver": actor, "approved_at": self._ctx.clock(),
                    "comment": str(comment or "")})
        self._ctx.repo.put(APPROVAL_KIND, workspace_id, approval_ref, row)
        return row

    def _check_approval(self, workspace_id: str, actor: str, bundle: dict,
                        approval_ref: str | None) -> dict:
        if not approval_ref:
            raise ValidationError("app publish requires approval_ref")
        approval = self._ctx.repo.get(APPROVAL_KIND, workspace_id, str(approval_ref))
        if approval is None:
            raise NotFoundError(f"app publish approval not found: {approval_ref!r}")
        if approval.get("status") != "approved":
            raise ValidationError("app publish approval is not approved")
        if approval.get("bundle_ref") != bundle.get("bundle_ref") or \
                approval.get("bundle_digest") != bundle.get("bundle_digest"):
            raise ValidationError("app publish approval is bound to a different bundle/digest")
        if _parse(self._ctx.clock()) >= _parse(approval["expires_at"]):
            raise ValidationError("app publish approval has expired")
        return approval

    def _pointer_id(self, workspace_id: str, name: str) -> str:
        return "app_pointer_" + _digest({"workspace_id": workspace_id,
                                         "name": str(name).strip()})[:24]

    def publish(self, workspace_id: str, actor: str, bundle_ref: str,
                approval_ref: str | None = None) -> dict:
        self._require_publish(actor, workspace_id)
        bundle = self._bundle(workspace_id, bundle_ref)
        if bundle.get("status") == "archived":
            raise ValidationError("archived bundle cannot be published")
        approval = self._check_approval(workspace_id, actor, bundle, approval_ref)
        pointer_id = self._pointer_id(workspace_id, bundle["name"])
        pointer = self._ctx.repo.get(POINTER_KIND, workspace_id, pointer_id) or {
            "id": pointer_id, "workspace_id": workspace_id, "app_name": bundle["name"],
            "published_ref": None, "previous_ref": None, "history": []}
        previous_ref = pointer.get("published_ref")
        published_ref = "app_published_" + self._ctx.id_factory()
        published = {"id": published_ref, "published_ref": published_ref,
                     "schema": APP_DELIVERY_SCHEMA, "workspace_id": workspace_id,
                     "app_name": bundle["name"], "bundle_ref": bundle_ref,
                     "bundle": deepcopy(bundle), "bundle_digest": bundle.get("bundle_digest"),
                     "artifact_digest": bundle.get("artifact_digest"),
                     "query_digest": bundle.get("query_digest"),
                     "approval_ref": approval_ref, "approver": approval.get("approver"),
                     "published_by": actor, "published_at": self._ctx.clock(),
                     "status": "active", "previous_ref": previous_ref,
                     "navigation": deepcopy(bundle.get("navigation") or []),
                     "roles": deepcopy(bundle.get("roles") or []),
                     "query_dependencies": deepcopy(bundle.get("query_dependencies") or [])}
        try:
            self._ctx.repo.put(PUBLISHED_KIND, workspace_id, published_ref, published)
            pointer = deepcopy(pointer)
            pointer.update({"published_ref": published_ref,
                            "previous_ref": previous_ref,
                            "bundle_ref": bundle_ref,
                            "bundle_digest": bundle.get("bundle_digest"),
                            "updated_at": self._ctx.clock(), "updated_by": actor})
            pointer.setdefault("history", []).append({"published_ref": published_ref,
                "previous_ref": previous_ref, "bundle_ref": bundle_ref,
                "at": self._ctx.clock(), "actor": actor})
            self._ctx.repo.put(POINTER_KIND, workspace_id, pointer_id, pointer)
        except Exception:
            pointer = deepcopy(pointer)
            pointer["published_ref"] = previous_ref
            try:
                self._ctx.repo.put(POINTER_KIND, workspace_id, pointer_id, pointer)
            except Exception:
                pass
            raise
        if previous_ref:
            old = self._ctx.repo.get(PUBLISHED_KIND, workspace_id, previous_ref)
            if old is not None:
                old = deepcopy(old)
                old["status"] = "superseded"
                old["superseded_at"] = self._ctx.clock()
                old["superseded_by"] = published_ref
                self._ctx.repo.put(PUBLISHED_KIND, workspace_id, previous_ref, old)
        approval = deepcopy(approval)
        approval.update({"status": "consumed", "consumed_at": self._ctx.clock(),
                         "published_ref": published_ref})
        self._ctx.repo.put(APPROVAL_KIND, workspace_id, approval["approval_ref"], approval)
        self._ctx.audit_event(actor, workspace_id, "app.published", published_ref,
                              {"bundle_ref": bundle_ref, "previous_ref": previous_ref})
        return {"schedule": APP_DELIVERY_SCHEMA,
                "published_ref": published_ref, "previous_ref": previous_ref,
                "pointer_ref": pointer_id, "app_name": bundle["name"],
                "bundle_ref": bundle_ref, "published": deepcopy(published)}

    def rollback(self, workspace_id: str, actor: str, app_name: str,
                 published_ref: str | None = None) -> dict:
        self._require_publish(actor, workspace_id)
        pointer_id = self._pointer_id(workspace_id, app_name)
        pointer = self._ctx.repo.get(POINTER_KIND, workspace_id, pointer_id)
        if pointer is None:
            raise NotFoundError(f"published app not found: {app_name!r}")
        current_ref = pointer.get("published_ref")
        target_ref = published_ref or pointer.get("previous_ref")
        if not target_ref:
            raise ValidationError("no previous published version to roll back to")
        target = self._ctx.repo.get(PUBLISHED_KIND, workspace_id, target_ref)
        if target is None:
            raise NotFoundError(f"published version not found: {target_ref!r}")
        pointer = deepcopy(pointer)
        pointer.setdefault("history", []).append({"action": "rollback",
            "from_ref": current_ref, "to_ref": target_ref,
            "at": self._ctx.clock(), "actor": actor})
        pointer.update({"previous_ref": current_ref, "published_ref": target_ref,
                        "bundle_ref": target.get("bundle_ref"),
                        "bundle_digest": target.get("bundle_digest"),
                        "updated_at": self._ctx.clock(), "updated_by": actor})
        self._ctx.repo.put(POINTER_KIND, workspace_id, pointer_id, pointer)
        current = self._ctx.repo.get(PUBLISHED_KIND, workspace_id, current_ref) \
            if current_ref else None
        if current is not None:
            current = deepcopy(current)
            current["status"] = "superseded"
            current["superseded_at"] = self._ctx.clock()
            self._ctx.repo.put(PUBLISHED_KIND, workspace_id, current_ref, current)
        target = deepcopy(target)
        target["status"] = "active"
        target["reactivated_at"] = self._ctx.clock()
        self._ctx.repo.put(PUBLISHED_KIND, workspace_id, target_ref, target)
        self._ctx.audit_event(actor, workspace_id, "app.rollback", target_ref,
                              {"app_name": app_name, "from_ref": current_ref})
        return {"published_ref": target_ref, "previous_ref": current_ref,
                "pointer_ref": pointer_id, "app_name": app_name,
                "rolled_back": True, "published": target}

    def resolve(self, workspace_id: str, actor: str, app_name: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        pointer = self._ctx.repo.get(POINTER_KIND, workspace_id,
                                     self._pointer_id(workspace_id, app_name))
        if pointer is None or not pointer.get("published_ref"):
            raise NotFoundError(f"published app not found: {app_name!r}")
        row = self._ctx.repo.get(PUBLISHED_KIND, workspace_id, pointer["published_ref"])
        if row is None:
            raise NotFoundError("published app pointer is broken")
        return row

    def get_published(self, workspace_id: str, actor: str, published_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(PUBLISHED_KIND, workspace_id, published_ref)
        if row is None:
            raise NotFoundError(f"published app not found: {published_ref!r}")
        return row

    def list_published(self, workspace_id: str, actor: str,
                       app_name: str | None = None) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = self._ctx.repo.list(PUBLISHED_KIND, workspace_id)
        if app_name is not None:
            rows = [row for row in rows if row.get("app_name") == app_name]
        return sorted(rows, key=lambda row: (str(row.get("published_at") or ""),
                                             str(row.get("published_ref") or "")))

    # ---- exports ---------------------------------------------------------
    def export(self, workspace_id: str, actor: str, bundle_ref: str,
               role: str = "viewer", ttl_seconds: int = 3600) -> dict:
        self._require_export(actor, workspace_id)
        bundle = self._bundle(workspace_id, bundle_ref)
        spec = self._role_spec(bundle, role)
        if not spec.get("allowed", True):
            raise AccessDeniedError(f"role {role!r} is not allowed to export this app")
        if type(ttl_seconds) is not int or ttl_seconds <= 0:
            raise ValidationError("ttl_seconds must be a positive integer")
        sections = []
        visible_by_query = {}
        for dep in bundle.get("query_dependencies") or []:
            try:
                query = self._platform.query.get(workspace_id, actor, dep["query_ref"])
                columns, rows = self._query_rows(query)
            except Exception:
                raise ValidationError(f"query dependency not readable: {dep['query_ref']!r}") from None
            visible, hidden, filtered_rows = self._filtered_rows(spec, columns, rows)
            visible_by_query[dep["query_ref"]] = visible
            sections.append({"query_ref": dep["query_ref"], "columns": visible,
                             "rows": filtered_rows,
                             "hidden_column_count": len(hidden),
                             "row_count": len(rows)})
        export_ref = "app_export_" + self._ctx.id_factory()
        token = "share_" + self._ctx.id_factory().replace("-", "")
        now = _parse(self._ctx.clock())
        expires = _iso(now + timedelta(seconds=ttl_seconds))
        record = {"id": export_ref, "export_ref": export_ref,
                  "schema": APP_DELIVERY_SCHEMA, "workspace_id": workspace_id,
                  "bundle_ref": bundle_ref, "bundle_digest": bundle.get("bundle_digest"),
                  "target_role": role,
                  "generated_by": actor,
                  "created_at": _iso(now), "expires_at": expires,
                  "ttl_seconds": ttl_seconds, "status": "active",
                  "share_token": token,
                  "share_link": f"/api/workspaces/{workspace_id}/app/exports/{export_ref}/download?token={token}",
                  "data_scope": {"query_refs": [d["query_ref"] for d in bundle.get("query_dependencies") or []],
                                 "columns_by_query": visible_by_query,
                                 "row_counts": {s["query_ref"]: s["row_count"] for s in sections}},
                  "sections": sections, "download_count": 0}
        self._ctx.repo.put(EXPORT_KIND, workspace_id, export_ref, record)
        self._ctx.audit_event(actor, workspace_id, "app.export", export_ref,
                              {"bundle_ref": bundle_ref, "target_role": role,
                               "expires_at": expires})
        return {"export_ref": export_ref, "token": token,
                "download_token": token, "share_link": record["share_link"],
                "expires_at": expires, "ttl_seconds": ttl_seconds,
                "target_role": role, "bundle_ref": bundle_ref,
                "columns_by_query": visible_by_query,
                "data_scope": record["data_scope"],
                "sections": deepcopy(sections), "status": "active"}

    def download(self, workspace_id: str, actor: str, export_ref: str,
                 token: str | None = None) -> dict:
        # Current membership is always rechecked: removing a member blocks the
        # share link even if the token/expiry is still valid.
        self._ctx.require(actor, workspace_id, "viewer")
        record = self._ctx.repo.get(EXPORT_KIND, workspace_id, export_ref)
        if record is None:
            raise NotFoundError(f"app export not found: {export_ref!r}")
        if record.get("status") != "active":
            raise AccessDeniedError("app export has been revoked")
        if _parse(self._ctx.clock()) >= _parse(record["expires_at"]):
            raise AccessDeniedError("app export has expired")
        if token is not None and token != record.get("share_token"):
            raise AccessDeniedError("app export share token is invalid")
        bundle = self._bundle(workspace_id, record["bundle_ref"])
        roles = self._role_map(bundle)
        current_role = self._membership_role(workspace_id, actor)
        current_spec = roles.get(current_role) or roles.get(record.get("target_role")) or {
            "name": current_role, "allowed": True, "hidden_columns": [], "allowed_columns": None}
        if not current_spec.get("allowed", True):
            raise AccessDeniedError(f"current role {current_role!r} cannot download")
        # Apply current role mask to the already-generated data scope. This is
        # an intersection only; a newly-granted role can never widen the export.
        filtered_sections = []
        columns_by_query = {}
        for section in record.get("sections") or []:
            rows = [dict(row) for row in (section.get("rows") or [])]
            columns = []
            for row in rows:
                for key in row:
                    if key not in columns:
                        columns.append(key)
            visible, hidden, filtered_rows = self._filtered_rows(current_spec, columns, rows)
            columns_by_query[section["query_ref"]] = visible
            filtered_sections.append({"query_ref": section["query_ref"],
                                      "columns": visible,
                                      "rows": filtered_rows,
                                      "hidden_column_count": len(hidden),
                                      "row_count": len(rows)})
        record = deepcopy(record)
        record["download_count"] = int(record.get("download_count") or 0) + 1
        record["last_downloaded_at"] = self._ctx.clock()
        record["last_downloaded_by"] = actor
        self._ctx.repo.put(EXPORT_KIND, workspace_id, export_ref, record)
        self._ctx.audit_event(actor, workspace_id, "app.export.download", export_ref,
                              {"token_used": token is not None,
                               "current_role": current_role,
                               "download_count": record["download_count"]})
        return {"export_ref": export_ref, "bundle_ref": record.get("bundle_ref"),
                "target_role": record.get("target_role"),
                "downloaded_by": actor, "downloaded_role": current_role,
                "expires_at": record["expires_at"],
                "download_count": record["download_count"],
                "columns_by_query": columns_by_query,
                "sections": filtered_sections,
                "data_scope": {"query_refs": [s["query_ref"] for s in filtered_sections],
                               "columns_by_query": columns_by_query}}

    def get_export(self, workspace_id: str, actor: str, export_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(EXPORT_KIND, workspace_id, export_ref)
        if row is None:
            raise NotFoundError(f"app export not found: {export_ref!r}")
        return row

    def revoke_export(self, workspace_id: str, actor: str, export_ref: str) -> dict:
        self._require_export(actor, workspace_id)
        row = self._ctx.repo.get(EXPORT_KIND, workspace_id, export_ref)
        if row is None:
            raise NotFoundError(f"app export not found: {export_ref!r}")
        row = deepcopy(row)
        row["status"] = "revoked"
        row["revoked_at"] = self._ctx.clock()
        row["revoked_by"] = actor
        self._ctx.repo.put(EXPORT_KIND, workspace_id, export_ref, row)
        return row


__all__ = ["AppDeliveryService", "app_delivery_contract", "APP_DELIVERY_SCHEMA",
           "BUNDLE_KIND", "APPROVAL_KIND", "PUBLISHED_KIND", "POINTER_KIND", "EXPORT_KIND"]
