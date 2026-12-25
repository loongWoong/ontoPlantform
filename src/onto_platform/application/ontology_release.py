"""Frozen ontology release candidates, approval binding and safe apply/rollback (M05.4)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json

from ..domain.ontology.compat import check_compatible
from ..domain.ontology.model import Ontology
from ..domain.ontology.validation import validate_ontology
from ..errors import ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext
from .ontology_impact import _migration_step, _structural_diff
from .ontology_usecases import SchemaPublisher, _state_violations

RELEASE_SCHEMA = "onto.ontology-release/1"
CANDIDATE_KIND = "ontology_release_candidate"
APPROVAL_KIND = "ontology_release_approval"
RELEASE_KIND = "ontology_release"
EVENT_KIND = "ontology_release_event"
_MENTION_KINDS = ("rule", "application", "ui_draft", "ui_generation",
                  "smartui_rule_pack", "rule_pack", "workflow_round",
                  "workflow_cq", "workflow_review", "workflow_run", "workflow_sample")


def release_contract() -> dict:
    return {
        "schema": RELEASE_SCHEMA,
        "preview": "release.preview(draft_ref) -> candidate_ref, impact (version diff, breaking, migration, rollback, affected)",
        "apply": "release.apply(candidate_ref, approval_ref) -> release_ref, checks[]",
        "approval": "request_approval -> approval_ref; approve by a different editor; bound to frozen candidate digest",
        "baseline": "apply switches only when current live definition equals the frozen preview baseline",
        "draft_change": "draft digest change after freeze makes apply conflict; re-preview and re-approve",
        "replay": "after publish replay parameter-free read plans and return passed/failed results",
        "rollback": "failed apply restores last usable definition; rollback event is separate; business data is not rewritten",
        "permission": "viewer get candidates/releases; editor preview/request/apply/rollback; approval by another editor",
        "errors": ["validation", "conflict", "not_found", "access_denied", "gate_error"],
    }


def _digest(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _now(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _definition_digest(row: dict) -> str:
    return _digest({key: row.get(key) or {} for key in
                    ("objects", "relations", "vocabulary")})


def _mentions(value, targets: set[str]) -> bool:
    if isinstance(value, str):
        return value in targets
    if isinstance(value, dict):
        return any(str(key) in targets or _mentions(item, targets)
                   for key, item in value.items())
    if isinstance(value, list):
        return any(_mentions(item, targets) for item in value)
    return False


class OntologyRelease:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform
        self._edit = platform.ontology_edit
        self._publisher = SchemaPublisher(ctx)

    def describe(self) -> dict:
        return release_contract()

    def _draft(self, workspace_id: str, draft_ref: str) -> dict:
        return self._edit._draft(workspace_id, draft_ref)

    def _live(self, workspace_id: str) -> dict:
        return self._edit._live(workspace_id)

    def _candidate(self, workspace_id: str, candidate_ref: str) -> dict:
        row = self._ctx.repo.get(CANDIDATE_KIND, workspace_id, candidate_ref)
        if row is None:
            raise NotFoundError(f"release candidate not found: {candidate_ref!r}")
        return row

    def _approval(self, workspace_id: str, approval_ref: str) -> dict:
        row = self._ctx.repo.get(APPROVAL_KIND, workspace_id, approval_ref)
        if row is None:
            raise NotFoundError(f"release approval not found: {approval_ref!r}")
        return row

    def _candidate_payload(self, live: dict, draft: dict) -> dict:
        payload = deepcopy(live)
        payload.update({
            "id": "ontology_" + self._ctx.id_factory(),
            "version": int(live.get("version") or 1) + 1,
            "schema_version": int(live.get("version") or 1) + 1,
            "parent_version": int(live.get("version") or 1),
            "schema_fingerprint": "", "lifecycle": "published",
            "objects": deepcopy(draft.get("objects") or {}),
            "relations": deepcopy(draft.get("relations") or {}),
            "vocabulary": deepcopy(draft.get("vocabulary") or {}),
            "created_at": self._ctx.clock(), "updated_at": self._ctx.clock(),
        })
        # Normalize through the domain model, stripping relation-only extension
        # keys such as source_key/target_key that are not part of RelationSpec.
        return Ontology.from_dict(payload).to_dict()

    def _affected(self, workspace_id: str, old: dict, new: dict,
                  changes: dict) -> dict:
        changed_objects = set(changes.get("objects_added") or []) | set(
            changes.get("objects_removed") or []) | {row["object"] for row in
            changes.get("objects_changed") or []}
        changed_props = set()
        for path in (changes.get("properties_added") or []) + (
                changes.get("properties_removed") or []):
            changed_props.add(path.split(".", 1)[-1])
        for row in changes.get("properties_changed") or []:
            changed_props.add(row["path"].split(".", 1)[-1])
        targets = set(changed_objects) | changed_props | set(
            changes.get("relations_added") or []) | set(
            changes.get("relations_removed") or []) | {row["relation"] for row in
            changes.get("relations_changed") or []}
        rules, pages, workflows, other = [], [], [], []
        for kind in _MENTION_KINDS:
            for row in self._ctx.repo.list(kind, workspace_id):
                # Restrict rules when they declare an object_type so an
                # unrelated object's equally named property is not conflated.
                if kind == "rule" and row.get("object_type") and row.get("object_type") not in changed_objects:
                    rule_targets = targets & {str(row.get("object_type")),
                                             *(changed_props)}
                    if not any(_mentions(row.get(part), rule_targets)
                               for part in ("condition", "when", "aggregate")):
                        continue
                if not _mentions(row, targets):
                    continue
                detail = {"kind": kind, "id": str(row.get("id")),
                          "name": row.get("name") or row.get("title") or "",
                          "fields": sorted(t for t in targets if _mentions(row, {t}))}
                if kind == "rule":
                    rules.append(detail)
                elif kind in ("application", "ui_draft", "ui_generation"):
                    pages.append(detail)
                elif kind.startswith("workflow_"):
                    workflows.append(detail)
                else:
                    other.append(detail)
        return {"rules": rules, "pages": pages, "workflows": workflows,
                "other": other, "changed_objects": sorted(changed_objects),
                "changed_properties": sorted(changed_props),
                "affected_refs": [f"{row['kind']}:{row['id']}"
                                  for row in rules + pages + workflows + other]}

    def preview(self, workspace_id: str, actor: str, draft_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        draft = self._draft(workspace_id, draft_ref)
        live = self._live(workspace_id)
        old_dict = deepcopy(live)
        new_dict = self._candidate_payload(live, draft)
        changes = _structural_diff(old_dict, new_dict)
        problems = check_compatible(old_dict, new_dict)
        ontology = Ontology.from_dict(new_dict)
        validation_errors = validate_ontology(ontology)
        violations = _state_violations(self._ctx, workspace_id, ontology)
        affected = self._affected(workspace_id, old_dict, new_dict, changes)
        breaking = list(problems)
        migration_plan = [{"problem": problem, "action": _migration_step(problem)}
                          for problem in breaking]
        rollback_plan = [
            "保留上一可用定义（版本冻结在候选记录），回退只切换 TBox/定义与运行时 schema。",
            "已写入的业务对象、事件、审计和外部业务数据不自动回滚；需要数据修复时另走迁移任务并保留对照记录。",
            "发布后回放关键查询；失败时恢复上一可用定义并记录独立 rollback 发布事件。"]
        candidate_ref = "onto_candidate_" + self._ctx.id_factory()
        candidate_digest = _digest({"draft_ref": draft_ref,
                                    "draft_digest": _digest({k: draft.get(k) or {} for k in
                                                             ("objects", "relations", "vocabulary", "path_selections")}),
                                    "base_digest": _definition_digest(live),
                                    "base_version": int(live.get("version") or 1),
                                    "payload": {k: new_dict.get(k) for k in
                                                ("objects", "relations", "vocabulary")}})
        candidate = {
            "id": candidate_ref, "candidate_ref": candidate_ref,
            "schema": RELEASE_SCHEMA, "workspace_id": workspace_id,
            "draft_ref": draft_ref, "draft_digest": _digest({k: draft.get(k) or {} for k in
                                                             ("objects", "relations", "vocabulary", "path_selections")}),
            "base_ontology_id": live.get("id"), "base_version": int(live.get("version") or 1),
            "base_digest": _definition_digest(live),
            "candidate_digest": candidate_digest,
            "ontology_payload": new_dict, "status": "preview",
            "changes": changes, "breaking": breaking,
            "compatibility": {"problems": problems, "compatible": not problems},
            "validation_errors": validation_errors,
            "runtime_impact": {"violation_count": len(violations),
                               "violations": violations,
                               "needs_allow_breaking": bool(violations)},
            "migration_plan": migration_plan, "rollback_plan": rollback_plan,
            "affected": affected, "created_at": self._ctx.clock(),
            "created_by": actor,
        }
        self._ctx.repo.put(CANDIDATE_KIND, workspace_id, candidate_ref, candidate)
        self._ctx.audit_event(actor, workspace_id, "ontology.release.preview",
                              candidate_ref, {"draft_ref": draft_ref,
                                              "base_version": candidate["base_version"],
                                              "breaking": len(breaking)})
        return {"candidate_ref": candidate_ref, "candidate_digest": candidate_digest,
                "base_version": candidate["base_version"], "diff": changes,
                "breaking": breaking, "migration_plan": migration_plan,
                "rollback_plan": rollback_plan, "affected": affected,
                "compatibility": {"problems": problems, "compatible": not problems},
                "validation_errors": validation_errors, "runtime_impact": candidate["runtime_impact"],
                "candidate": candidate}

    def get_candidate(self, workspace_id: str, actor: str, candidate_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        return self._candidate(workspace_id, candidate_ref)

    def request_approval(self, workspace_id: str, actor: str, candidate_ref: str,
                         ttl_seconds: int = 3600) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        candidate = self._candidate(workspace_id, candidate_ref)
        if candidate.get("validation_errors"):
            raise ValidationError("candidate has validation errors; fix and re-preview")
        approval_ref = "onto_approval_" + self._ctx.id_factory()
        now = self._ctx.clock()
        approval = {"id": approval_ref, "approval_ref": approval_ref,
                    "schema": RELEASE_SCHEMA, "workspace_id": workspace_id,
                    "candidate_ref": candidate_ref,
                    "candidate_digest": candidate.get("candidate_digest"),
                    "requester": actor, "status": "pending", "comment": "",
                    "created_at": now,
                    "expires_at": (_now(now) + timedelta(seconds=int(ttl_seconds))).isoformat(
                        timespec="seconds")}
        self._ctx.repo.put(APPROVAL_KIND, workspace_id, approval_ref, approval)
        self._ctx.audit_event(actor, workspace_id, "ontology.release.approval_requested",
                              approval_ref, {"candidate_ref": candidate_ref})
        return {"approval_ref": approval_ref, "approval": approval}

    def approve(self, workspace_id: str, actor: str, approval_ref: str,
                approved: bool = True, comment: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if type(approved) is not bool:
            raise ValidationError("approved must be explicit boolean")
        approval = self._approval(workspace_id, approval_ref)
        if approval.get("status") != "pending":
            raise ValidationError("approval is not pending")
        if actor == approval.get("requester"):
            raise ValidationError("release approval requires a different editor")
        if _now(self._ctx.clock()) >= _now(approval["expires_at"]):
            raise ValidationError("approval has expired")
        approval.update({"status": "approved" if approved else "rejected",
                         "approver": actor, "approved_at": self._ctx.clock(),
                         "comment": str(comment or "")})
        self._ctx.repo.put(APPROVAL_KIND, workspace_id, approval_ref, approval)
        self._ctx.audit_event(actor, workspace_id, "ontology.release.approval_decided",
                              approval_ref, {"approved": approved,
                                             "candidate_ref": approval["candidate_ref"]})
        return approval

    def _replay_queries(self, workspace_id: str, actor: str) -> dict:
        rows = []
        for row in self._ctx.repo.list("read_plan", workspace_id):
            spec = row.get("spec")
            if not spec:
                continue
            app_id, alias = row.get("app_id"), row.get("alias")
            app = self._ctx.repo.get("application", workspace_id, app_id) or {}
            if alias not in (app.get("queries") or {}):
                continue
            if spec.get("params"):
                rows.append({"app_id": app_id, "alias": alias,
                             "status": "skipped", "reason": "query requires parameters"})
                continue
            try:
                output = self._platform.apps.run_query(
                    workspace_id, app_id, actor, alias, params={}, cursor=None,
                    explain=False, expected_revision=row.get("revision"))
                rows.append({"app_id": app_id, "alias": alias, "status": "passed",
                             "objects": len(output.get("objects") or []),
                             "result_digest": _digest(output)})
            except Exception as exc:
                rows.append({"app_id": app_id, "alias": alias, "status": "failed",
                             "error": str(exc)})
        return {"total": len(rows), "passed": sum(r["status"] == "passed" for r in rows),
                "failed": sum(r["status"] == "failed" for r in rows),
                "skipped": sum(r["status"] == "skipped" for r in rows), "results": rows}

    def _publish_definition(self, workspace_id: str, actor: str, row: dict,
                            action: str) -> dict:
        ontology = Ontology.from_dict(row)
        return self._publisher.publish(
            workspace_id, actor, action=action, ontology=ontology)

    def _restore_definition(self, workspace_id: str, actor: str,
                            previous: dict, reason: str) -> dict:
        with self._ctx.transaction():
            row = deepcopy(previous)
            row["lifecycle"] = "published"
            row["updated_at"] = self._ctx.clock()
            self._ctx.repo.put("ontology", workspace_id, row["id"], row)
            # remove any not-yet-committed candidate published record pointer
            for item in self._ctx.repo.list("ontology", workspace_id):
                if item.get("id") != row.get("id") and item.get("parent_version") == row.get("version"):
                    item["lifecycle"] = "deprecated"
                    item["updated_at"] = self._ctx.clock()
                    self._ctx.repo.put("ontology", workspace_id, item["id"], item)
        self._publish_definition(workspace_id, actor, row, "ontology.release.rollback")
        return row

    def apply(self, workspace_id: str, actor: str, candidate_ref: str,
              approval_ref: str, *, simulate_failure: bool = False) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        candidate = self._candidate(workspace_id, candidate_ref)
        # Frozen candidate content must still match its digest.
        recomputed = _digest({"draft_ref": candidate.get("draft_ref"),
                              "draft_digest": candidate.get("draft_digest"),
                              "base_digest": candidate.get("base_digest"),
                              "base_version": candidate.get("base_version"),
                              "payload": {k: (candidate.get("ontology_payload") or {}).get(k)
                                          for k in ("objects", "relations", "vocabulary")}})
        if recomputed != candidate.get("candidate_digest"):
            raise ConcurrencyConflictError("candidate content changed after freeze; re-preview")
        approval = self._approval(workspace_id, approval_ref)
        if approval.get("candidate_ref") != candidate_ref or approval.get(
                "candidate_digest") != candidate.get("candidate_digest"):
            raise ValidationError("approval is bound to a different candidate")
        if approval.get("status") != "approved":
            raise ValidationError("release approval is not approved")
        if _now(self._ctx.clock()) >= _now(approval["expires_at"]):
            raise ValidationError("approval has expired")
        live = self._live(workspace_id)
        if int(live.get("version") or 1) != int(candidate.get("base_version") or 0) \
                or _definition_digest(live) != candidate.get("base_digest"):
            raise ConcurrencyConflictError(
                "current ontology version does not equal the preview baseline; re-preview")
        current_draft = self._draft(workspace_id, candidate["draft_ref"])
        current_draft_digest = _digest({k: current_draft.get(k) or {} for k in
                                        ("objects", "relations", "vocabulary", "path_selections")})
        if current_draft_digest != candidate.get("draft_digest"):
            raise ConcurrencyConflictError(
                "draft changed after candidate freeze; re-preview and re-approve")
        checks = [
            {"name": "candidate_frozen", "status": "passed"},
            {"name": "approval_bound", "status": "passed"},
            {"name": "baseline_current", "status": "passed"},
            {"name": "draft_matches_candidate", "status": "passed"},
            {"name": "schema_validation",
             "status": "passed" if not candidate.get("validation_errors") else "failed",
             "errors": candidate.get("validation_errors") or []},
            {"name": "compatibility",
             "status": "warning" if candidate.get("breaking") else "passed",
             "breaking": candidate.get("breaking") or []},
            {"name": "runtime_state", "status": "warning"
             if candidate.get("runtime_impact", {}).get("violation_count") else "passed"},
        ]
        if candidate.get("validation_errors"):
            raise ValidationError("candidate has schema validation errors; re-preview")
        new_row = deepcopy(candidate["ontology_payload"])
        new_row["created_at"] = self._ctx.clock()
        new_row["updated_at"] = self._ctx.clock()
        old_row = deepcopy(live)
        release_ref = "onto_release_" + self._ctx.id_factory()
        # Publish to the runtime first.  The previous definition is retained
        # verbatim in the release record, so failure can restore it.
        try:
            self._publish_definition(workspace_id, actor, new_row,
                                     "ontology.release.apply")
            new_schema = self._ctx.repo.get("schema_payload", workspace_id,
                                            workspace_id) or {}
            if new_schema.get("schema"):
                from .releases import schema_fingerprint
                new_row["schema_fingerprint"] = schema_fingerprint(new_schema["schema"])
            replay = None
            if simulate_failure:
                replay = {"total": 0, "passed": 0, "failed": 0, "skipped": 0,
                          "results": [], "simulated_failure": True}
                checks.append({"name": "query_replay", "status": "failed",
                               "simulated": True, "passed": 0, "failed": 1,
                               "skipped": 0})
            else:
                replay = self._replay_queries(workspace_id, actor)
                checks.append({"name": "query_replay",
                               "status": "failed" if replay["failed"] else "passed",
                               "passed": replay["passed"], "failed": replay["failed"],
                               "skipped": replay["skipped"]})
            failed = bool(simulate_failure) or bool(replay.get("failed"))
            if failed:
                # Restore only definitions/runtime schema.  Business data is
                # deliberately not rewritten by a release rollback.
                with self._ctx.transaction():
                    self._ctx.repo.put(EVENT_KIND, workspace_id, "rollback_" + release_ref, {
                        "id": "rollback_" + release_ref, "event_ref": "rollback_" + release_ref,
                        "event": "rollback", "release_ref": release_ref,
                        "workspace_id": workspace_id, "candidate_ref": candidate_ref,
                        "from_version": int(new_row.get("version") or 0),
                        "to_version": int(old_row.get("version") or 0),
                        "to_ontology_id": old_row.get("id"),
                        "reason": "simulated publish failure" if simulate_failure
                        else "post-release query replay failed",
                        "definition_restored": True, "business_data_rewritten": False,
                        "data_policy": "rollback definition/runtime only; written business data is not rewritten",
                        "created_at": self._ctx.clock(), "actor": actor})
                self._restore_definition(workspace_id, actor, old_row,
                                         "simulated failure" if simulate_failure else "query replay failed")
                record = {"id": release_ref, "release_ref": release_ref, "schema": RELEASE_SCHEMA,
                          "workspace_id": workspace_id, "candidate_ref": candidate_ref,
                          "approval_ref": approval_ref, "status": "rolled_back",
                          "old_ontology_id": old_row.get("id"),
                          "old_version": int(old_row.get("version") or 0),
                          "new_ontology_id": new_row.get("id"),
                          "new_version": int(new_row.get("version") or 0),
                          "checks": checks, "query_replay": replay,
                          "rollback_event_ref": "rollback_" + release_ref,
                          "created_at": self._ctx.clock(), "actor": actor}
                self._ctx.repo.put(RELEASE_KIND, workspace_id, release_ref, record)
                self._ctx.audit_event(actor, workspace_id, "ontology.release.rolled_back",
                                      release_ref, {"candidate_ref": candidate_ref})
                return {"release_ref": release_ref, "status": "rolled_back",
                        "rolled_back": True, "checks": checks,
                        "query_replay": replay, "release": record}
            # Commit the definition switch only after runtime publish and replay.
            with self._ctx.transaction():
                old_row["lifecycle"] = "deprecated"
                old_row["updated_at"] = self._ctx.clock()
                new_row["lifecycle"] = "published"
                new_row["updated_at"] = self._ctx.clock()
                self._ctx.repo.put("ontology", workspace_id, old_row["id"], old_row)
                self._ctx.repo.put("ontology", workspace_id, new_row["id"], new_row)
                approval["status"] = "consumed"
                approval["consumed_at"] = self._ctx.clock()
                approval["release_ref"] = release_ref
                self._ctx.repo.put(APPROVAL_KIND, workspace_id, approval_ref, approval)
                record = {"id": release_ref, "release_ref": release_ref,
                          "schema": RELEASE_SCHEMA, "workspace_id": workspace_id,
                          "candidate_ref": candidate_ref, "approval_ref": approval_ref,
                          "status": "released", "event": "apply",
                          "old_ontology_id": old_row.get("id"),
                          "old_version": int(old_row.get("version") or 0),
                          "new_ontology_id": new_row.get("id"),
                          "new_version": int(new_row.get("version") or 0),
                          "new_digest": _definition_digest(new_row),
                          "previous_definition": old_row,
                          "checks": checks, "query_replay": replay,
                          "migration_plan": candidate.get("migration_plan") or [],
                          "rollback_plan": candidate.get("rollback_plan") or [],
                          "created_at": self._ctx.clock(), "actor": actor}
                self._ctx.repo.put(RELEASE_KIND, workspace_id, release_ref, record)
                self._ctx.audit_event(actor, workspace_id, "ontology.release.applied",
                                      release_ref, {"candidate_ref": candidate_ref,
                                                    "new_version": new_row.get("version")})
            return {"release_ref": release_ref, "status": "released",
                    "rolled_back": False, "checks": checks, "query_replay": replay,
                    "release": record}
        except Exception:
            # If publishing or replay raised before commit, restore the old
            # definition if the runtime moved; never rewrite business data.
            try:
                current_live = self._live(workspace_id)
                if current_live.get("id") != old_row.get("id") or \
                        int(current_live.get("version") or 0) != int(old_row.get("version") or 0):
                    self._restore_definition(workspace_id, actor, old_row, "apply exception")
            except Exception:
                pass
            raise

    def get_release(self, workspace_id: str, actor: str, release_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(RELEASE_KIND, workspace_id, release_ref)
        if row is None:
            raise NotFoundError(f"release not found: {release_ref!r}")
        return row

    def rollback(self, workspace_id: str, actor: str, release_ref: str,
                 reason: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        release = self.get_release(workspace_id, actor, release_ref)
        if release.get("status") != "released":
            raise ValidationError("only a released event can be rolled back")
        live = self._live(workspace_id)
        if live.get("id") != release.get("new_ontology_id"):
            raise ConcurrencyConflictError("current ontology is not this release; cannot roll back")
        previous = deepcopy(release.get("previous_definition") or {})
        if not previous:
            raise ValidationError("release has no previous definition snapshot")
        self._restore_definition(workspace_id, actor, previous, reason or "manual rollback")
        event_ref = "rollback_" + release_ref + "_" + self._ctx.id_factory()
        event = {"id": event_ref, "event_ref": event_ref, "event": "rollback",
                 "release_ref": release_ref, "workspace_id": workspace_id,
                 "from_version": int(live.get("version") or 0),
                 "to_version": int(previous.get("version") or 0),
                 "to_ontology_id": previous.get("id"),
                 "reason": str(reason or ""), "definition_restored": True,
                 "business_data_rewritten": False,
                 "data_policy": "rollback definition/runtime only; written business data is not rewritten",
                 "created_at": self._ctx.clock(), "actor": actor}
        self._ctx.repo.put(EVENT_KIND, workspace_id, event_ref, event)
        release = deepcopy(release)
        release["status"] = "rolled_back"
        release["rollback_event_ref"] = event_ref
        self._ctx.repo.put(RELEASE_KIND, workspace_id, release_ref, release)
        self._ctx.audit_event(actor, workspace_id, "ontology.release.rollback",
                              event_ref, {"release_ref": release_ref,
                                          "reason": reason,
                                          "data_rewritten": False})
        return event


__all__ = ["OntologyRelease", "release_contract", "RELEASE_SCHEMA", "CANDIDATE_KIND",
           "APPROVAL_KIND", "RELEASE_KIND", "EVENT_KIND"]
