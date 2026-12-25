"""Intent-driven page plan drafts with query-reference bindings (M08.1)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from ..errors import NotFoundError, ValidationError
from .common import ApplicationContext

PAGE_PLAN_SCHEMA = "onto.page-plan/1"
DRAFT_KIND = "page_plan_draft"


def page_plan_contract() -> dict:
    return {
        "schema": PAGE_PLAN_SCHEMA,
        "plan": "page.plan(intent, context_ref, query_refs[]) -> page_draft, unresolved[]",
        "intent": "audience, question, object_type, dimensions, metrics, time, visualization (string or object)",
        "bindings": "components bind query_ref, dimension fields, value field, unit and evidence/result refs; no model-supplied business literals",
        "types": "trend / ranking / table / bar / summary selected from intent and query shape",
        "states": "empty -> '无匹配'; error -> show reason, never zero",
        "unresolved": "missing statistical definition/query binding/context prevents compilation and asks a question",
        "permission": "viewer read; editor plan (draft creation)",
        "errors": ["validation", "not_found", "access_denied"],
    }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


class PagePlannerService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return page_plan_contract()

    def _normalize_intent(self, intent) -> dict:
        if isinstance(intent, str):
            data = {"question": intent.strip()}
        elif isinstance(intent, dict):
            data = deepcopy(intent)
        else:
            raise ValidationError("intent must be a question string or object")
        question = str(data.get("question") or data.get("text") or data.get("title") or "").strip()
        if not question:
            raise ValidationError("intent.question is required")
        return {
            "audience": str(data.get("audience") or data.get("for") or "业务用户"),
            "question": question,
            "object_type": data.get("object_type") or data.get("object"),
            "dimensions": list(data.get("dimensions") or data.get("dims") or []),
            "metrics": list(data.get("metrics") or data.get("measures") or []),
            "time": deepcopy(data.get("time") or data.get("time_range") or data.get("window")),
            "visualization": data.get("visualization") or data.get("chart") or data.get("view"),
            "description": str(data.get("description") or ""),
        }

    def _context(self, workspace_id: str, actor: str, context_ref: str | None) -> tuple[dict | None, list[dict]]:
        if not context_ref:
            return None, []
        try:
            row = self._platform.context.get(workspace_id, actor, str(context_ref))
            return row, []
        except Exception as exc:
            return None, [{"code": "missing_context", "question": "上下文引用无效或已过期，请重新选择上下文。",
                           "message": str(exc), "context_ref": context_ref}]

    def _query_meta(self, workspace_id: str, actor: str, query_ref: str) -> tuple[dict | None, dict | None]:
        try:
            row = self._platform.query.get(workspace_id, actor, query_ref)
        except Exception:
            return None, {"code": "missing_query_binding",
                          "question": f"查询引用 {query_ref!r} 不存在或不可读，请重新生成查询并绑定。",
                          "query_ref": query_ref}
        result = row.get("result") or {}
        unit = result.get("unit")
        if not unit and row.get("metric_version"):
            try:
                cfg = self._platform.metric.get_config(
                    workspace_id, actor, row.get("metric_version"))
                unit = cfg.get("unit") or ""
            except Exception:
                unit = ""
        evidence_ref = row.get("evidence_ref")
        if not evidence_ref and result.get("evidence_ref"):
            evidence_ref = result.get("evidence_ref")
        meta = {
            "query_ref": query_ref, "kind": row.get("kind") or "object",
            "metric_version": row.get("metric_version"),
            "dimensions": list(row.get("dimensions") or row.get("dimension") or []),
            "sort": row.get("sort"), "window": row.get("window"),
            "unit": unit or "", "evidence_ref": evidence_ref,
            "result_ref": row.get("result_ref") or result.get("result_ref"),
            "query_evidence": row.get("evidence_ref"),
            "filter_stages": {"detail_filter": row.get("detail_filter"),
                              "post_filter": row.get("post_filter")},
        }
        if not meta["evidence_ref"] and not meta["result_ref"]:
            return None, {"code": "missing_query_binding",
                          "question": f"查询引用 {query_ref!r} 缺少结果/证据引用，无法回查数值。",
                          "query_ref": query_ref}
        return meta, None

    @staticmethod
    def _choose_type(intent: dict, query: dict) -> str:
        viz = intent.get("visualization")
        aliases = {"ranking": "ranking", "rank": "ranking", "排行": "ranking",
                   "排名": "ranking", "trend": "trend", "趋势": "trend",
                   "table": "table", "detail": "table", "明细": "table",
                   "bar": "bar", "柱状图": "bar", "summary": "summary"}
        if viz:
            chosen = aliases.get(str(viz).lower(), str(viz).lower())
            if chosen in ("trend", "ranking", "table", "bar", "summary"):
                return chosen
        text = str(intent.get("question") or "")
        if any(word in text for word in ("趋势", "走势", "trend")):
            return "trend"
        if any(word in text for word in ("排行", "排名", "榜", "ranking")):
            return "ranking"
        if any(word in text for word in ("明细", "列表", "详情", "table")):
            return "table"
        if query.get("kind") == "object":
            return "table"
        sort = query.get("sort")
        if query.get("dimensions") and (isinstance(sort, str) and "value" in sort and sort.startswith("-")):
            return "ranking"
        if query.get("dimensions"):
            return "bar"
        return "summary"

    def _component(self, intent: dict, query: dict, index: int, component_type: str) -> dict:
        dims = query.get("dimensions") or []
        dimension_field = dims[0] if dims else None
        title = intent.get("question") or f"组件 {index + 1}"
        binding = {
            "query_ref": query["query_ref"],
            "query_kind": query.get("kind"),
            "metric_version": query.get("metric_version"),
            "dimension_fields": dims,
            "dimension_field": dimension_field,
            "value_field": "value",
            "unit": query.get("unit") or "",
            "window": deepcopy(query.get("window")),
            "sort": deepcopy(query.get("sort")),
            "filter_stages": deepcopy(query.get("filter_stages")),
            "evidence_ref": query.get("evidence_ref"),
            "result_ref": query.get("result_ref"),
            "data_source": "query_ref",
        }
        component = {
            "component_id": f"component_{index + 1}_{component_type}",
            "type": component_type, "title": title,
            "query_ref": query["query_ref"], "binding": binding,
            "states": {
                "loading": {"kind": "loading"},
                "empty": {"kind": "empty", "text": "无匹配", "zero_fill": False},
                "error": {"kind": "error", "show_reason": True,
                          "text": "查询失败，显示原因而非零"},
            },
            "evidence_entry": {
                "enabled": True, "label": "查看证据",
                "query_ref": query["query_ref"],
                "evidence_ref": query.get("evidence_ref"),
                "result_ref": query.get("result_ref"),
                "per_value_reference": True,
            },
            "layout": {"x": 0, "y": index * 4, "w": 12, "h": 4},
        }
        if component_type == "trend":
            component["binding"]["x_field"] = "time_bucket"
        elif component_type == "ranking":
            component["binding"]["order"] = "desc"
        elif component_type == "table":
            component["binding"]["columns"] = (dims + ["value"]) if dims else ["value"]
        return component

    def plan(self, workspace_id: str, actor: str, intent, context_ref: str | None,
             query_refs: list[str] | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        normalized = self._normalize_intent(intent)
        if query_refs is None:
            query_refs = []
        if not isinstance(query_refs, list) or any(
                not isinstance(ref, str) or not ref for ref in query_refs):
            raise ValidationError("query_refs must be a list of query references")
        context, unresolved = self._context(workspace_id, actor, context_ref)
        if context:
            if not normalized.get("time"):
                normalized["time"] = deepcopy(context.get("time_window"))
            if not normalized.get("audience"):
                normalized["audience"] = context.get("owner") or "业务用户"
        queries, seen = [], set()
        for ref in query_refs:
            if ref in seen:
                continue
            seen.add(ref)
            meta, issue = self._query_meta(workspace_id, actor, ref)
            if issue:
                unresolved.append(issue)
            elif meta:
                queries.append(meta)
        if not queries:
            if not normalized["metrics"]:
                candidates = []
                try:
                    candidates = [{"key": row.get("key"), "name": row.get("name"),
                                   "unit": row.get("unit"), "version": row.get("version")}
                                  for row in self._platform.business_metrics.list(
                                      workspace_id, actor)[:20]]
                except Exception:
                    candidates = []
                unresolved.append({
                    "code": "missing_statistical_definition",
                    "question": "请先明确统计口径：要统计哪个指标（如收费金额）、按哪个维度（如单位/站点）、时间范围是什么？",
                    "fields": ["metrics", "dimensions", "time"],
                    "candidates": candidates,
                })
            else:
                unresolved.append({
                    "code": "missing_query_binding",
                    "question": "已识别指标但缺少可回查的查询引用，请先生成查询并绑定 query_ref。",
                    "metrics": normalized["metrics"], "fields": ["query_refs"],
                })
        components = []
        for index, query in enumerate(queries):
            ctype = self._choose_type(normalized, query)
            components.append(self._component(normalized, query, index, ctype))
        draft_ref = "page_draft_" + self._ctx.id_factory()
        status = "ready" if components and not unresolved else "needs_clarification"
        sanitized_intent = {key: deepcopy(normalized.get(key)) for key in
                            ("audience", "question", "object_type", "dimensions",
                             "metrics", "time", "visualization", "description")}
        draft = {
            "id": draft_ref, "page_draft_ref": draft_ref, "schema": PAGE_PLAN_SCHEMA,
            "draft_ref": draft_ref, "workspace_id": workspace_id, "status": status,
            "compilable": status == "ready" and not unresolved,
            "title": normalized["question"], "intent": sanitized_intent,
            "context_ref": context_ref,
            "audience": normalized["audience"], "question": normalized["question"],
            "dimensions": normalized["dimensions"], "metrics": normalized["metrics"],
            "time": deepcopy(normalized["time"]),
            "query_refs": [query["query_ref"] for query in queries],
            "components": components, "unresolved": deepcopy(unresolved),
            "provenance": {"business_values": "query_ref_bindings_only",
                           "model_literal_values_rejected": True,
                           "data_bindings": [{"component_id": c["component_id"],
                                              "query_ref": c["query_ref"]}
                                             for c in components]},
            "created_at": self._ctx.clock(), "created_by": actor,
            "page_draft_digest": _digest({"components": components,
                                          "query_refs": [q["query_ref"] for q in queries],
                                          "unresolved": unresolved}),
        }
        self._ctx.repo.put(DRAFT_KIND, workspace_id, draft_ref, draft)
        self._ctx.audit_event(actor, workspace_id, "page.plan", draft_ref,
                              {"status": status, "components": len(components),
                               "unresolved": len(unresolved)})
        return {"page_draft_ref": draft_ref, "page_draft": deepcopy(draft),
                "unresolved": deepcopy(unresolved), "compilable": draft["compilable"]}

    def get_draft(self, workspace_id: str, actor: str, draft_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(DRAFT_KIND, workspace_id, draft_ref)
        if row is None:
            raise NotFoundError(f"page draft not found: {draft_ref!r}")
        return row

    def list_drafts(self, workspace_id: str, actor: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        return sorted(self._ctx.repo.list(DRAFT_KIND, workspace_id),
                      key=lambda row: (str(row.get("created_at") or ""),
                                       str(row.get("id") or "")))


__all__ = ["PagePlannerService", "page_plan_contract", "PAGE_PLAN_SCHEMA", "DRAFT_KIND"]
