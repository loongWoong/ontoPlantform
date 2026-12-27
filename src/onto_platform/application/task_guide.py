"""Human and agent entry points for a standard task, scoped to one actor."""
from __future__ import annotations

from copy import deepcopy
import json
from typing import Any

from ..errors import AccessDeniedError, ConcurrencyConflictError, NotFoundError, ValidationError
from .business_actions import APPROVAL_KIND, PREVIEW_KIND, _parse_time
from .common import ApplicationContext, published_ontology_row
from .task_contract import KINDS, contract, recommend
from .task_handoff import GRANT_KIND, SCOPE_LEVEL
from . import task_delegation, task_practice, task_routing
from .task_preflight import validate_inputs
from .task_templates import TEMPLATE_BY_ID
from .task_workflow import TASK_RUN_KIND

_TERMINAL = {"succeeded", "cancelled", "failed"}


def _keys(row, *names):
    return {key: deepcopy(row[key]) for key in names if key in row}


def _page(rows, offset, limit):
    if type(limit) is not int or type(offset) is not int or not 1 <= limit <= 100 or offset < 0:
        raise ValidationError("limit must be 1–100 and offset must be non-negative")
    end = offset + limit
    return {"items": rows[offset:end], "total": len(rows), "offset": offset,
            "next_offset": end if end < len(rows) else None}


def _object_types(ontology):
    return [{"id": name, "label": obj.get("description") or name,
             "properties": [_keys(prop, "name", "type", "description", "required", "unit", "enum")
                            for prop in (obj.get("properties") or {}).values()],
             "identity": obj.get("identity", [])}
            for name, obj in (ontology or {}).get("objects", {}).items()]


def _table_rows(items, system_label):
    """Keep computed labels distinct from ontology property and dimension names."""
    names = {key for props, _ in items for key in props}
    alias = "属性 · " + system_label
    while alias in names:
        alias = "属性 · " + alias
    return [{system_label: value, **{alias if k == system_label else k: v for k, v in fields.items()}}
            for fields, value in items]


def _summary(task):
    template = TEMPLATE_BY_ID[task["template_id"]]
    step = next((s for s in task["steps"] if s["status"] not in ("succeeded", "cancelled")), None)
    return {
        **_keys(task, "id", "template_id", "owner", "created_at", "updated_at", "plan_stale"),
        "title": template["title"], "risk": KINDS[template["id"]].risk,
        "status": task["status"], "steps_total": len(task["steps"]),
        "steps_done": sum(s["status"] == "succeeded" for s in task["steps"]),
        "current": _keys(step, "id", "title", "status") if step else None,
    }


class TaskGuide:
    def __init__(self, ctx: ApplicationContext, platform: Any):
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return contract()

    def get_catalog(self, workspace_id: str, actor: str, intent: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if not isinstance(intent, str) or len(intent) > 2000:
            raise ValidationError("请将任务描述限制在 2000 字以内。")
        ontology = published_ontology_row(self._ctx, workspace_id)
        data = contract()
        blocked = []
        try:
            self._ctx.require(actor, workspace_id, "editor")
        except AccessDeniedError:
            blocked = list(KINDS)
        else:
            try:
                self._ctx.require_action(actor, workspace_id, "release.deploy")
            except AccessDeniedError:
                blocked.append("publish_ontology")
        # A failed permission probe can clear request scope. Restore the caller's read scope.
        self._ctx.require(actor, workspace_id, "viewer")
        allowed = {k for k in KINDS if k not in blocked}
        selection = task_routing.protect(recommend(intent, ontology), intent, allowed)
        obj = selection["suggested_inputs"].get("object_type")
        if obj and selection["candidates"] in (["query_objects"], ["create_rule"]):
            from .task_suggestions import suggest
            hidden = self._platform.objects._masked_fields(workspace_id, actor, obj)
            selection = suggest(selection, intent, ontology, hidden)
        for row in data["templates"]:
            row["enabled"] = row["id"] in allowed
        if selection["needs_choice"]:
            selection.update(next_action="choose_template" if len(selection["candidates"]) != 1 else "choose_object")
        else:
            kind = selection["candidates"][0]
            fields = next(row["fields"] for row in data["templates"] if row["id"] == kind)
            missing = [f for f in fields if f["required"] and f["key"] not in selection["suggested_inputs"]]
            if selection.get("clarifications"):
                selection.update(next_action="clarify", question=selection["clarifications"][0]["message"])
            elif missing:
                selection.update(next_action="complete_inputs", question="请补充" + missing[0]["label"] + "。")
            else:
                selection.update(next_action="validate")
            selection["missing"] = [f["key"] for f in missing]
        config = self._ctx.repo.get("llm_config", workspace_id, "llm") or {}
        return {**data, "actor": actor, "selection": selection,
                "model_available": bool(allowed and config.get("provider") == "openai" and config.get("model")),
                "has_ontology": bool(self._ctx.repo.list("ontology", workspace_id)),
                "has_published": bool(ontology)}

    def recommend(self, workspace_id: str, actor: str, intent: str, model: bool = False) -> dict:
        if type(model) is not bool:
            raise ValidationError("请明确是否使用工作空间模型。")
        data = self.get_catalog(workspace_id, actor, intent)
        selection = data["selection"]
        if not model:
            return selection
        allowed = {t["id"]: t["title"] for t in data["templates"] if t["enabled"]}
        answer = task_routing.assist(self._ctx, workspace_id, intent, selection, allowed)
        # A user can lose access during a slow provider request.
        current = self.get_catalog(workspace_id, actor, intent)
        if (current["selection"] != selection or any(t["id"] in answer["candidates"] and
                                                      not t["enabled"] for t in current["templates"])):
            return {**current["selection"], "model_status": "stale", "notice": "空间状态已变化，请重新检查。"}
        return answer

    def get_options(self, workspace_id: str, actor: str, resource: str,
                    parent: str = "", search: str = "", offset: int = 0, limit: int = 50) -> dict:
        """Allowlisted resource fields only. Never serialize source configs or object bodies."""
        self._ctx.require(actor, workspace_id, "editor")
        if not all(isinstance(s, str) for s in (resource, parent, search)):
            raise ValidationError("resource, parent and search must be strings")
        repo, wid = self._ctx.repo, workspace_id
        rows = []
        if resource == "objects":
            ontology = (self._platform.ontology_edit.get(wid, actor, parent) if parent
                        else published_ontology_row(self._ctx, wid))
            rows = _object_types(ontology)
            if not parent:
                for item in rows:
                    hidden = self._platform.objects._masked_fields(wid, actor, item["id"])
                    if hidden:
                        item["properties"] = [prop for prop in item["properties"] if prop["name"] not in hidden]
                        item["identity"] = [key for key in item["identity"] if key not in hidden]
        elif resource == "paths":
            from .task_sources import choices
            rows = choices(self._platform, wid, actor, parent)
        elif resource == "instances":
            if not parent:
                raise ValidationError("请选择对象类型。")
            matches = self._ctx.gateway_for(wid).find_objects(parent)
            if self._ctx.security:
                matches = self._ctx.security.filter_objects(wid, actor, matches, resource_type=parent)
            for obj in matches:
                ref = f"{parent}/{obj['id']}"
                label = (obj.get("properties") or {}).get("name")
                rows.append({"id": ref, "label": label if isinstance(label, str) else ref})
        elif resource == "sources":
            rows = [{"id": row["id"], "label": row["name"], "kind": row["kind"]}
                    for row in repo.list("datasource", wid)]
        elif resource == "assets":
            source = self._ctx.must_get("datasource", wid, parent)
            from .mapping_scan import asset_options
            rows = asset_options(source)
        elif resource == "drafts":
            rows = [{"id": row["id"], "label": " · ".join(row["objects"]) or "空草稿",
                     **_keys(row, "base_version", "created_at", "updated_at", "created_by")}
                    for row in repo.list("ontology_edit_draft", wid)
                    if row.get("status") not in ("deleted", "discarded")]
        elif resource == "releases":
            self._ctx.require_action(actor, wid, "release.deploy")
            listing = self._platform.releases.list(wid, actor)
            current = (listing.get("deployment") or {}).get("release_id")
            rows = [{"id": row["id"], "label": row.get("note") or f"版本 {row['schema_version']}",
                     "current": row["id"] == current, "unavailable": bool(row["missing_capability_ids"]),
                     **_keys(row, "created_at", "fingerprint", "schema_version")}
                    for row in reversed(listing["releases"])]
        elif resource == "queries":
            rows = [{"id": r["query_ref"], "label": str(r.get("metric_version") or r.get("object_type")
                                                       or r.get("type_ref") or r["query_ref"]),
                     **_keys(r, "kind", "created_at", "version", "dimensions", "evidence_ref")}
                    for r in repo.list("saved_query", wid)
                    if r.get("evidence_ref") and r.get("created_by") == actor]
        elif resource == "rules":
            rows = [{"id": f"{r['id']}@v{r['version']}", "label": r["name"],
                     **_keys(r, "severity", "object_type", "version", "message")}
                    for r in repo.list("rule", wid) if r["lifecycle"] == "published"
                    and (not parent or r["object_type"] == parent)]
        elif resource == "capabilities":
            rows = [{"id": row["id"], "label": row.get("name") or row["key"],
                     **_keys(row, "target_type", "description", "risk")}
                    for row in repo.list("capability", wid)
                    if row["lifecycle"] == "published" and (not parent or row["target_type"] == parent)]
        elif resource == "actions":
            rows = [{"id": row["action_ref"], "label": row["name"],
                     **_keys(row, "target_type", "params_schema", "affected_fields", "description")}
                    for row in self._platform.action.list(wid, actor)
                    if not parent or row["target_type"] == parent]
        elif resource == "history":
            entries = self._ctx.gateway_for(wid).observe_changes(0)
            if entries:
                rows = [{"id": "retained", "label": "历史可用范围",
                         "start": entries[0]["ts"], "end": self._ctx.clock()}]
        elif resource == "members":
            rows = [{"id": r["user"], "label": r["user"], "role": r["role"]}
                    for r in self._platform.workspaces.list_members(wid, actor)
                    if r["user"] != actor and r["role"] in ("owner", "editor")]
        else:
            raise ValidationError("unknown task option resource")
        query = search.strip().casefold()
        if query:
            rows = [r for r in rows if query in (r["id"] + " " + r["label"]).casefold()]
        if resource != "releases":
            rows.sort(key=lambda r: (r.get("updated_at", r.get("created_at", "")), r["id"]),
                      reverse=resource in ("drafts", "queries"))
        return _page(rows, offset, limit)

    def validate(self, workspace_id: str, actor: str, template_id: str, inputs: dict) -> dict:
        return validate_inputs(self._platform, workspace_id, actor, template_id, inputs)

    def begin(self, workspace_id: str, actor: str, template_id: str, inputs: dict,
              preview_digest: str, task_id: str) -> dict:
        """Persist the validated plan and initial checkpoint together. Do not execute."""
        self._ctx.require(actor, workspace_id, "editor")
        if (not isinstance(task_id, str) or not task_id or len(task_id) > 128
                or not all(ch.isalnum() or ch in "-_" for ch in task_id)):
            raise ValidationError("任务编号仅允许字母、数字、下划线和短横线。")
        with self._ctx.transaction():
            current = self._ctx.repo.get(TASK_RUN_KIND, workspace_id, task_id)
            if current:
                if (current.get("owner") == actor and current.get("template_id") == template_id
                        and isinstance(inputs, dict) and isinstance(preview_digest, str) and preview_digest
                        and json.dumps(current.get("inputs"), sort_keys=True) == json.dumps(inputs, sort_keys=True)
                        and current.get("preview_digest") == preview_digest):
                    return self._platform.task_workflow.get(workspace_id, actor, task_id)
                raise ConcurrencyConflictError("任务编号已存在，请读取原任务。")
            if self._ctx.repo.get("interaction_context", workspace_id, task_id):
                raise ConcurrencyConflictError("已有同名任务上下文，请更换任务编号。")
            result = self.validate(workspace_id, actor, template_id, inputs)
            if not result["valid"]:
                raise ValidationError(result["issues"][0]["message"])
            if not preview_digest or preview_digest != result["preview_digest"]:
                raise ConcurrencyConflictError("输入或资源已经变化，请重新检查计划。")
            context = self._platform.context.resolve(workspace_id, actor, task_id, [])
            templates = self._platform.task_templates
            plan = templates.plan(workspace_id, actor, template_id, inputs, context["context_ref"])
            if plan["manual_steps"]:
                raise ValidationError("任务仍缺少必要字段，请补全后再开始。")
            templates._instantiate(workspace_id, actor, plan["plan_ref"], task_id,
                                  preview_digest=preview_digest)
        return self._platform.task_workflow.get(workspace_id, actor, task_id)

    def revise(self, workspace_id: str, actor: str, task_id: str, checkpoint_version: int,
               inputs: dict, preview_digest: str, replacement_id: str) -> dict:
        """Replace an eligible plan after a fresh preview. Never transfer approvals or grants."""
        service = self._platform.task_workflow
        self._ctx.require(actor, workspace_id, "editor")
        with self._ctx.transaction():
            old = service.get(workspace_id, actor, task_id)
            template = old.get("template_id")
            if template not in KINDS or task_id == replacement_id:
                raise ValidationError("需要标准任务和新的任务编号。")
            if old.get("replaced_by") == replacement_id:
                return self.begin(workspace_id, actor, template, inputs, preview_digest, replacement_id)
            if type(checkpoint_version) is not int or checkpoint_version != old["checkpoint_version"]:
                raise ConcurrencyConflictError("任务已变化，请刷新后重新确认。")
            mode = old.get("revision_mode")
            if not mode:
                raise ValidationError("该任务已有写入或正在运行，无法替换。请先检查执行记录。")
            if self._ctx.repo.get(TASK_RUN_KIND, workspace_id, replacement_id):
                raise ConcurrencyConflictError("新任务编号已使用。")
            self.begin(workspace_id, actor, template, inputs, preview_digest, replacement_id)
            replacement, version = service._load(workspace_id, replacement_id)
            replacement["replaces"] = task_id
            service._save(replacement, version)
            old, version = service._load(workspace_id, task_id)
            old.update(plan_stale=True, approvals_valid=False, replaced_by=replacement_id,
                       status="failed" if mode == "repair_mapping" else "cancelled", updated_at=self._ctx.clock())
            for s in old["steps"]:
                if s["status"] != "succeeded" and not (mode == "repair_mapping" and s["status"] == "failed"):
                    s.update(status="cancelled", approved=False)
            service._record(old, actor, "task.replaced", None, {"replacement_id": replacement_id})
            service._save(old, version)
            service._close_permissions(old, actor, "task.replaced")
            self._ctx.audit_event(actor, workspace_id, "task.replaced", task_id,
                                  {"replacement_id": replacement_id})
            return service.get(workspace_id, actor, replacement_id)

    def list_tasks(self, workspace_id: str, actor: str, status: str = "",
                   offset: int = 0, limit: int = 25) -> dict:
        editable = task_delegation.can_edit(self._ctx, workspace_id, actor)
        rows = [{**_summary(r), "subject": "" if not editable else next((str(r["inputs"][k])[:80] for k in
                 ("name", "title", "object_type", "target", "object_ref", "dataset", "version")
                 if r["inputs"].get(k)), "")} for r in self._ctx.repo.list(TASK_RUN_KIND, workspace_id)
                if r.get("template_id") in KINDS and r["owner"] == actor
                and (not status or r["status"] == status or status == "open" and r["status"] not in _TERMINAL)]
        rows.sort(key=lambda row: (row["updated_at"], row["id"]), reverse=True)
        return _page(rows, offset, limit)

    def list_grants(self, workspace_id: str, actor: str, task_id: str = "",
                    offset: int = 0, limit: int = 25, direction: str = "all") -> dict:
        editable = task_delegation.can_edit(self._ctx, workspace_id, actor)
        if direction not in ("all", "incoming", "issued"):
            raise ValidationError("请指定全部、收到或发出的授权。")
        now = _parse_time(self._ctx.clock())
        rows = []
        for row in self._ctx.repo.list(GRANT_KIND, workspace_id):
            if actor not in (row["delegator"], row["delegate_id"]):
                continue
            if direction == "incoming" and actor != row["delegate_id"]:
                continue
            if direction == "issued" and actor != row["delegator"]:
                continue
            if task_id and task_id != row["task_id"]:
                continue
            expired = _parse_time(row["expires_at"]) <= now
            if row["status"] != "active" or expired:
                continue
            task = self._ctx.repo.get(TASK_RUN_KIND, workspace_id, row["task_id"])
            if not task or task.get("template_id") not in KINDS:
                continue
            if actor == row["delegate_id"]:
                try:
                    self._platform.tasks._authorize(workspace_id, actor, row["task_id"], row["grant_ref"], "task.read")
                except (AccessDeniedError, ValidationError, NotFoundError):
                    continue
                finally:
                    self._ctx.require(actor, workspace_id, "viewer")
            item = _keys(row, "grant_ref", "task_id", "scope", "delegate_ref", "delegator",
                         "expires_at", "constraints")
            if not editable and actor == row["delegate_id"]:
                item["scope"] = [s for s in item["scope"] if SCOPE_LEVEL[s] == "viewer"]
                item["constraints"]["steps"] = []
            if "task.read" in row["scope"] or actor == row["delegator"]:
                item["task"] = _summary(task)
            rows.append(item)
        rows.sort(key=lambda r: r["expires_at"])
        return _page(rows, offset, limit)


    def get_review(self, workspace_id: str, actor: str, approval_ref: str) -> dict:
        """Show explicitly scoped business fields, never a raw action or object record."""
        self._ctx.require(actor, workspace_id, "editor")
        request = self._ctx.must_get(APPROVAL_KIND, workspace_id, approval_ref)
        preview = self._ctx.must_get(PREVIEW_KIND, workspace_id, request["preview_ref"])
        obj = self._platform.action._target_visible(workspace_id, actor, preview["target_ref"])
        visible = obj.get("properties") or {}
        affected = preview["impact"]["affected_fields"]
        status = request["status"]
        if status in ("pending", "approved") and _parse_time(request["expires_at"]) <= _parse_time(self._ctx.clock()):
            status = "expired"
        # A reviewer with hidden affected fields must not approve a blind change.
        try:
            self._platform.action._require_visible_fields(workspace_id, actor, preview["target_ref"], affected)
            hidden = False
        except AccessDeniedError:
            hidden = True
        stale = any(visible.get(k) != preview["target_before"].get(k) for k in affected)
        return {
            **_keys(request, "approval_ref", "preview_ref", "requester", "approver", "comment",
                    "created_at", "expires_at", "approved_at", "receipt_ref"),
            "status": status, "action": preview["action_name"], "target": preview["target_ref"],
            "params": {} if hidden else deepcopy(preview["params"]),
            "before": {k: preview["target_before"][k] for k in affected
                       if not hidden and k in preview["target_before"] and k in visible
                       and visible[k] == preview["target_before"][k]},
            "affected_fields": affected, "compensable": preview.get("compensable", False),
            "can_review": actor != request["requester"] and status == "pending" and not hidden and not stale,
            "restricted": hidden, "stale": stale,
        }

    def list_reviews(self, workspace_id: str, actor: str, offset: int = 0, limit: int = 25) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        pending = []
        for request in self._ctx.repo.list(APPROVAL_KIND, workspace_id):
            if request["status"] != "pending" or actor == request["requester"]:
                continue
            try:
                review = self.get_review(workspace_id, actor, request["approval_ref"])
            except (AccessDeniedError, NotFoundError):
                continue
            if review["can_review"]:
                pending.append(_keys(review, "approval_ref", "action", "target", "requester", "expires_at"))
        pending.sort(key=lambda row: row["expires_at"])
        return _page(pending, offset, limit)

    def get_practice(self, workspace_id: str, actor: str) -> dict:
        """Read the caller's first and most recent query practice, including stopped attempts."""
        return task_practice.summary(self._ctx, workspace_id, actor)

    def start_practice(self, workspace_id: str, actor: str, previous_attempts: int) -> dict:
        """Start an opt-in timer before choosing an object, or recover an open session."""
        return task_practice.start(self._ctx, workspace_id, actor, previous_attempts)

    def record_practice(self, workspace_id: str, actor: str, practice_id: str, practice_version: int,
                        event: str, value: str | None = None) -> dict:
        """select (type), hint, assistant, human, answer (visible ID or 0 if empty), stop."""
        return task_practice.record(self, workspace_id, actor, practice_id, practice_version, event, value)

    def save_query(self, workspace_id: str, actor: str, task_id: str, checkpoint_version: int) -> dict:
        from .task_sources import save_query
        return save_query(self, workspace_id, actor, task_id, checkpoint_version)

    def get_result(self, workspace_id: str, actor: str, task_id: str) -> dict:
        """Re-authorize and recompute display data. Never return a stale page as verified."""
        task = self._platform.task_workflow.get(workspace_id, actor, task_id)
        if task.get("status") != "succeeded" or task.get("plan_stale"):
            raise ValidationError("请在任务完成复验后查看结果。")
        results = task["results"]
        if task.get("template_id") == "query_objects":
            from .template_execution import query_result
            page, summary = query_result(self._platform, workspace_id, actor, results["build_query"])
            prior = results["verify_result"]
            if not prior.get("result_digest") or any(summary.get(k) != v for k, v in prior.items()):
                raise ConcurrencyConflictError("结果或可见范围已变，请重新查询。")
            obj_type = summary["object_type"]
            ontology = published_ontology_row(self._ctx, workspace_id) or {}
            fields = (ontology.get("objects", {}).get(obj_type) or {}).get("properties") or {}
            hidden = self._platform.objects._masked_fields(workspace_id, actor, obj_type)
            names = dict.fromkeys(k for r in page["records"] for k in r["object"]["properties"])
            columns = [{"name": name, **_keys(fields.get(name) or {}, "description", "type", "unit")}
                       for name in names if name not in hidden]
            return {"kind": "objects", **summary, "columns": columns, "total": page["total"], "has_more": page["has_more"],
                    "sources": [_keys(s, "kind", "label", "alias", "revision", "returned", "read_at", "pages")
                                for s in page["read_paths"]],
                    "differences": [{"对象": r["object"]["id"], "属性": field,
                                     "采用来源": r["paths"][0]["label"], "采用值": r["object"]["properties"].get(field),
                                     "其他来源": other["label"], "其他值": other["object"]["properties"].get(field)}
                                    for r in page["records"] for other in r["conflicts"] for field in other["fields"]],
                    "lineage": [{"source": r["paths"][0]["kind"], "paths": [s["label"] for s in r["paths"]],
                                 "conflicts": len(r["conflicts"])} for r in page["records"]],
                    "rows": [_keys(r["object"], "id", "type", "properties") for r in page["records"]]}
        if task.get("template_id") == "build_dashboard":
            ref = results["save_dashboard"]["artifact_ref"]
            preview = self._platform.view.preview(workspace_id, actor, ref)
            if not preview.get("interactive") or set(preview["query_refs"]) != set(task["inputs"]["query_refs"]):
                raise ConcurrencyConflictError("驾驶舱绑定已改变，请重新预览。")
            tables = [self._read_query(workspace_id, actor, q) for q in preview["query_refs"]]
            return {"kind": "dashboard", "tables": tables,
                    **_keys(preview, "artifact_ref", "components", "query_refs", "interactive")}
        if task["template_id"] in ("execute_action", "diagnose_repair"):
            ref = (results.get("invoke_action") or results.get("apply_fix"))["receipt_ref"]
            receipt = self._platform.action.get_receipt(workspace_id, actor, ref)
            if receipt["status"] != "succeeded" or not receipt["verification"]["readback_ok"]:
                raise ValidationError("未取得已核验的业务回执。")
            return {"kind": "receipt", "receipt_ref": ref, "changes": receipt["verification"]["changed_fields"]}
        if task["template_id"] in ("create_rule", "analyze_anomaly"):
            ref = (results.get("test_rule") or results.get("calculate_anomaly"))["evidence_ref"]
            report = self._platform.rule.get_evidence(workspace_id, actor, ref)
            hits = [{"对象": h["object_ref"], "规则": h["rule_name"], "属性": h.get("field"),
                     "观测值": h.get("actual"), "期望值": h.get("expected"),
                     "命中原因": h.get("explanation") or h.get("message")} for h in report["hits"]]
            comparison = report.get("comparison")
            tables = []
            if comparison:
                labels = {"clear": "未命中", "hit": "命中", "unknown": "证据不足"}
                changes = [{"对象": row["object_ref"], "开始": labels[row["start"]], "结束": labels[row["end"]]}
                           for row in comparison["changes"]]
                tables.append({"title": "起止时点命中对比", "rows": changes, "total": len(changes),
                               "evidence_ref": ref})
            tables.append({"title": "结束时命中记录" if comparison else "试算命中记录",
                           "rows": hits, "total": len(hits), "evidence_ref": ref})
            return {"kind": "rule", "tables": tables, "window": report.get("window")}
        from .task_results import design_result
        return design_result(self._platform, workspace_id, actor, task)

    def _read_query(self, wid, actor, ref):
        service = self._platform.query
        saved = service.get(wid, actor, ref)
        # Recompute with today's object/field permissions. Never send stored rows.
        fresh = service._execute(wid, actor, service._tree(saved))
        page = fresh["result"]
        if saved["kind"] == "object":
            rows = _table_rows([(r["object"]["properties"], r["object"]["id"]) for r in page["rows"]], "对象标识")
        else:
            rows = _table_rows([(r.get("dimensions", {}), r.get("value")) for r in page["values"]], "数值")
        return {"query_ref": ref, "evidence_ref": fresh["result_ref"],
                "title": saved.get("metric_version") or saved.get("type_ref") or saved.get("object_type"),
                "rows": rows, "total": page.get("total", len(rows)), "unit": page.get("unit", ""),
                "has_more": page.get("has_more", False)}

