"""Contextual capability search, previews and resumable form steps (M02.3)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import re
from typing import Any

from ..errors import AccessDeniedError, ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext
from .task_templates import TEMPLATES
from .verifier import CapabilityVerifier

RECOMMENDATION_SCHEMA = "onto.capability-search/1"
STEP_KIND = "capability_recommendation_step"
MAX_PAGE = 8


def recommendation_contract() -> dict:
    return {
        "schema": RECOMMENDATION_SCHEMA,
        "search": "capability.search(intent, context_ref, cursor) -> candidates[], next_cursor",
        "candidates": "published, authorized, precondition-compatible, relevant capabilities",
        "fields": ["capability_id", "function", "name", "score", "reasons",
                   "missing_inputs", "defaults", "preview", "evidence", "understanding",
                   "step_ref"],
        "limit": "first page at most 8; cursor is an opaque offset",
        "form": "capability.open_form(step_ref) / submit_form(step_ref, inputs)",
        "form_return": "same step_ref/task_id/context_ref; missing inputs can be filled",
        "execution": "capability.execute(step_ref, candidate_id, idempotency_key)",
        "wrong_tool": "candidate_id mismatch raises before any execution",
        "permission": "viewer for search/form, editor for execution",
        "errors": ["access_denied", "validation", "not_found", "conflict (stale context)"],
    }


def _digest(value: Any) -> str:
    raw = repr(value).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _tokens(text: str) -> set[str]:
    text = text.lower()
    tokens = set(re.findall(r"[a-z0-9_]+", text))
    for seq in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(seq) == 1:
            tokens.add(seq)
        for i in range(len(seq) - 1):
            tokens.add(seq[i:i + 2])
    return {token for token in tokens if token}


_TEMPLATE_TEXTS = [
    (row["id"], " ".join([row["title"], row["description"],
                         " ".join(step["title"] for step in row["steps"]),
                         " ".join(str(v) for v in (row.get("example") or {}).values())]))
    for row in TEMPLATES
]


class CapabilityRecommendationService:
    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return recommendation_contract()

    def _context(self, workspace_id: str, actor: str,
                 context_ref: str | None) -> dict | None:
        if not context_ref:
            return None
        return self._platform.context.get(workspace_id, actor, context_ref)

    @staticmethod
    def _context_types(context: dict | None) ->set[str]:
        if not context:
            return set()
        types = {row.get("object_type") for row in (context.get("focus") or [])}
        types.update(row.get("object_type") for row in (context.get("choices") or []))
        return {value for value in types if value}

    @staticmethod
    def _target(context: dict | None, cap: dict) -> str | None:
        if not context or context.get("state") != "ready":
            return None
        focus = context.get("focus") or []
        if len(focus) == 1 and focus[0].get("object_type") == cap.get("target_type"):
            return focus[0].get("ref")
        return None

    def _authorized(self, workspace_id: str, actor: str, cap: dict) -> dict:
        try:
            decision = self._platform.policy.check(
                workspace_id, actor, actor,
                {"type": "capability", "id": cap.get("id")},
                "capability.invoke")
            return {"allow": bool(decision.get("allow")),
                    "constraints": decision.get("constraints") or {}}
        except Exception:
            return {"allow": False, "constraints": {}}

    @staticmethod
    def _input_fields(cap: dict) -> list[dict]:
        result = []
        for raw in cap.get("inputs") or []:
            if not hasattr(raw, "get"):
                continue
            result.append({"name": raw.get("name"), "type": raw.get("type"),
                           "description": raw.get("description") or "",
                           "required": bool(raw.get("required")),
                           "default": raw.get("default"),
                           "enum": raw.get("enum"), "minimum": raw.get("minimum"),
                           "maximum": raw.get("maximum"),
                           "object_type": raw.get("object_type")})
        return result

    def _relevance(self, intent: str, cap: dict) -> tuple[int, int, list[str]]:
        query = _tokens(intent)
        if not query:
            return 0, 0, []
        cap_text = " ".join(str(cap.get(key) or "") for key in
                            ("name", "key", "description", "target_type")).lower()
        cap_tokens = _tokens(cap_text)
        direct = 0
        for value in (cap.get("name"), cap.get("key"), cap.get("description")):
            if value and len(str(value)) >= 2 and str(value).lower() in intent.lower():
                direct += 5
        overlap_count = len(query & cap_tokens)
        # A generic target word (for example "车辆") shared by every candidate
        # is not enough for a multi-term intent.  Require two overlaps unless
        # the intent itself is a single-term lookup or there is a direct match.
        enough = overlap_count >= min(2, len(query))
        intent_score = (overlap_count * 2 + direct) if (direct or enough) else 0
        template_score = 0
        template_matches: list[str] = []
        for template_id, template_text in _TEMPLATE_TEXTS:
            # A template only boosts a candidate when the intent and the
            # candidate share a term with that template.  A bare template
            # match must not make every authorized capability relevant.
            overlap = query & cap_tokens & _tokens(template_text)
            if overlap:
                template_score = max(template_score, len(overlap) * 2)
                template_matches.append(template_id)
        reasons = []
        if intent_score:
            reasons.append("intent")
        if template_score:
            reasons.extend(f"template:{tid}" for tid in template_matches[:3])
        return intent_score, template_score, reasons

    def _context_score(self, cap: dict, context: dict | None,
                       target: str | None) -> tuple[int, list[str]]:
        score = 0
        reasons = []
        if context and cap.get("target_type") in self._context_types(context):
            score += 6
            reasons.append("current_object_type")
        if target:
            score += 2
            reasons.append("current_object")
        return score, reasons

    def _preview(self, workspace_id: str, actor: str, cap: dict,
                 target: str | None) -> dict:
        try:
            return self._platform.capabilities.validate(
                workspace_id, actor, cap["id"], {}, target=target)
        except Exception as exc:
            return {"schema": "onto.capability-validation/1", "ready": False,
                    "issues": [{"code": "preview_unavailable", "message": str(exc)}],
                    "missing_fields": [], "defaults": {}, "preview_ref": None}

    def _step_ref(self, workspace_id: str, context_ref: str | None,
                  intent: str, cap: dict) -> str:
        digest = _digest({"workspace_id": workspace_id, "context_ref": context_ref,
                          "intent": intent, "capability_id": cap.get("id")})
        return "capstep_" + digest[:16]

    def _step(self, workspace_id: str, actor: str, step_ref: str) -> dict:
        if not isinstance(step_ref, str) or not step_ref.strip():
            raise ValidationError("step_ref must be a non-empty reference")
        row = self._ctx.repo.get(STEP_KIND, workspace_id, step_ref.strip())
        if row is None:
            raise NotFoundError(f"capability form step not found: {step_ref!r}")
        if row.get("context_ref"):
            self._platform.context.get(workspace_id, actor, row["context_ref"])
        return row

    def _field_names(self, cap: dict) -> list[str]:
        return [field["name"] for field in self._input_fields(cap)]

    def search(self, workspace_id: str, actor: str, intent: str,
               context_ref: str | None = None, cursor: str | int | None = None,
               limit: int = MAX_PAGE) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if not isinstance(intent, str):
            raise ValidationError("intent must be a string")
        try:
            offset = int(cursor) if cursor not in (None, "") else 0
        except (TypeError, ValueError):
            raise ValidationError("cursor must be an opaque non-negative cursor") from None
        if offset < 0:
            raise ValidationError("cursor must be non-negative")
        try:
            page_size = max(1, min(int(limit), MAX_PAGE))
        except (TypeError, ValueError):
            page_size = MAX_PAGE
        context = self._context(workspace_id, actor, context_ref)
        focus_types = self._context_types(context)
        candidates: list[tuple[int, dict, dict, int, int]] = []
        for cap in self._platform.capabilities.list(workspace_id, actor):
            if cap.get("lifecycle") != "published":
                continue
            allowed = self._authorized(workspace_id, actor, cap)
            if not allowed["allow"]:
                continue
            target = self._target(context, cap)
            if context and focus_types and cap.get("target_type") not in focus_types:
                continue
            missing_pre = [f["name"] for f in self._input_fields(cap)
                           if f.get("required")]
            pre_result = None
            if target and not missing_pre:
                pre_result = CapabilityVerifier(self._ctx).check_preconditions(
                    workspace_id, f"{cap.get('target_type')}.{cap.get('key')}",
                    target, {})
                if pre_result and not pre_result.get("ok"):
                    continue
            intent_score, template_score, reasons = self._relevance(intent, cap)
            context_score, context_reasons = self._context_score(cap, context, target)
            score = intent_score + template_score + context_score
            candidates.append((score, cap, {"allowed": True,
                                             "constraints": allowed["constraints"]},
                               intent_score, template_score))
            # keep reasons on a side map so ranking remains simple
            cap["_recommendation_reasons"] = reasons + context_reasons
            cap["_precondition"] = pre_result
        if intent.strip():
            focused = [row for row in candidates if row[3] > 0]
            if focused:
                eligible = focused
            elif context:
                eligible = [row for row in candidates
                            if row[1].get("target_type") in focus_types]
            else:
                # No relevance hit and no object scope: do not fill the list
                # with unrelated authorized tools scoring zero.
                eligible = []
        else:
            eligible = [row for row in candidates
                        if not context or row[1].get("target_type") in focus_types]
        eligible.sort(key=lambda row: (-row[0], str(row[1].get("name") or ""),
                                       str(row[1].get("id") or "")))
        page = eligible[offset:offset + page_size]
        result_candidates = []
        for score, cap, authorization, intent_score, template_score in page:
            target = self._target(context, cap)
            preview = self._preview(workspace_id, actor, cap, target)
            step_ref = self._step_ref(workspace_id, context_ref, intent, cap)
            step_record = {
                "id": step_ref, "schema": RECOMMENDATION_SCHEMA,
                "workspace_id": workspace_id, "step_ref": step_ref,
                "task_id": context.get("task_id") if context else None,
                "context_ref": context_ref, "intent": intent,
                "capability_id": cap.get("id"),
                "function": f"{cap.get('target_type')}.{cap.get('key')}",
                "target_type": cap.get("target_type"), "target": target,
                "inputs": deepcopy(preview.get("normalized_input") or {}),
                "status": "ready" if preview.get("ready") else "needs_input",
                "missing_inputs": list(preview.get("missing_fields") or []),
                "preview_ref": preview.get("preview_ref"),
                "created_at": self._ctx.clock(), "updated_at": self._ctx.clock(),
                "updated_by": actor,
            }
            self._ctx.repo.put(STEP_KIND, workspace_id, step_ref, step_record)
            fields = self._input_fields(cap)
            understanding = {
                "task_id": context.get("task_id") if context else None,
                "state": context.get("state") if context else None,
                "context_ref": context_ref,
                "focus_refs": context.get("focus_refs") if context else [],
                "filters": deepcopy(context.get("filters") if context else {}),
                "time_window": deepcopy(context.get("time_window") if context else None),
                "timezone": context.get("timezone") if context else None,
            }
            evidence = {
                "context_ref": context_ref,
                "task_id": context.get("task_id") if context else None,
                "version": context.get("version") if context else None,
                "focus_refs": context.get("focus_refs") if context else [],
                "filters": deepcopy(context.get("filters") if context else {}),
                "issue_count": len(context.get("issues") or []) if context else 0,
            }
            result_candidates.append({
                "id": cap.get("id"), "capability_id": cap.get("id"),
                "key": cap.get("key"), "function": f"{cap.get('target_type')}.{cap.get('key')}",
                "name": cap.get("name"), "description": cap.get("description") or "",
                "target_type": cap.get("target_type"), "risk": cap.get("risk") or "normal",
                "score": score, "reasons": cap.get("_recommendation_reasons") or [],
                "authorized": True, "authorization": authorization,
                "precondition": cap.get("_precondition"),
                "missing_inputs": list(preview.get("missing_fields") or []),
                "defaults": deepcopy(preview.get("defaults") or {}),
                "preview": preview,
                "understanding": understanding, "evidence": evidence,
                "step_ref": step_ref,
                "form": {"step_ref": step_ref, "fields": fields},
                "manual_entry": {"label": "打开能力", "route": "capability",
                                 "deep_link": f"#/w/{workspace_id}/capability?capability={cap.get('id')}"},
            })
        next_cursor = str(offset + page_size) if offset + page_size < len(eligible) else None
        return {
            "schema": RECOMMENDATION_SCHEMA, "intent": intent,
            "context_ref": context_ref, "context": deepcopy(context),
            "understanding": {
                "task_id": context.get("task_id") if context else None,
                "state": context.get("state") if context else None,
                "focus_refs": context.get("focus_refs") if context else [],
                "filters": deepcopy(context.get("filters") if context else {}),
                "time_window": deepcopy(context.get("time_window") if context else None),
                "timezone": context.get("timezone") if context else None,
            },
            "candidates": result_candidates, "next_cursor": next_cursor,
            "total": len(eligible), "limit": page_size,
        }

    def _step_view(self, workspace_id: str, actor: str, step: dict) -> dict:
        cap = self._platform.capabilities.list(workspace_id, actor)
        cap_row = next((row for row in cap if row.get("id") == step.get("capability_id")), None)
        rows = self._input_fields(cap_row or {})
        return {**deepcopy(step), "form": {"step_ref": step.get("step_ref"),
                                          "fields": rows},
                "missing_inputs": list(step.get("missing_inputs") or [])}

    def open_form(self, workspace_id: str, actor: str, step_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        step = self._step(workspace_id, actor, step_ref)
        if not self._authorized(workspace_id, actor,
                                {"id": step.get("capability_id")}).get("allow"):
            raise AccessDeniedError("capability is no longer authorized")
        return self._step_view(workspace_id, actor, step)

    def submit_form(self, workspace_id: str, actor: str, step_ref: str,
                    inputs: dict) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if not isinstance(inputs, dict):
            raise ValidationError("inputs must be an object")
        step = self._step(workspace_id, actor, step_ref)
        if step.get("status") == "executed":
            raise ValidationError("step has already been executed")
        if not self._authorized(workspace_id, actor,
                                {"id": step.get("capability_id")}).get("allow"):
            raise AccessDeniedError("capability is no longer authorized")
        merged = deepcopy(step.get("inputs") or {})
        merged.update(deepcopy(inputs))
        preview = self._platform.capabilities.validate(
            workspace_id, actor, str(step.get("capability_id")), merged,
            target=step.get("target"))
        step.update({
            "inputs": merged, "status": "ready" if preview.get("ready") else "needs_input",
            "missing_inputs": list(preview.get("missing_fields") or []),
            "preview_ref": preview.get("preview_ref"),
            "updated_at": self._ctx.clock(), "updated_by": actor,
        })
        self._ctx.repo.put(STEP_KIND, workspace_id, step_ref, step)
        view = self._step_view(workspace_id, actor, step)
        view["preview"] = preview
        return view

    def execute(self, workspace_id: str, actor: str, step_ref: str,
                candidate_id: str | None = None,
                idempotency_key: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        step = self._step(workspace_id, actor, step_ref)
        if candidate_id is not None and candidate_id != step.get("capability_id"):
            raise ValidationError(
                "selected capability does not match the recommended step; nothing executed")
        if not self._authorized(workspace_id, actor,
                                {"id": step.get("capability_id")}).get("allow"):
            raise AccessDeniedError("capability is no longer authorized")
        if step.get("status") != "ready":
            raise ValidationError(
                "form still has missing inputs; fill the form before executing")
        key = str(idempotency_key or "").strip()
        if not key:
            raise ValidationError("idempotency_key is required for execution")
        result = self._platform.channel.invoke(
            workspace_id, actor, str(step.get("function")), {
                "target": step.get("target"), "args": deepcopy(step.get("inputs") or {}),
                "idempotency_key": key,
            }, write=True, channel="assistant")
        step.update({"status": "executed", "execution_id": result.get("execution_id"),
                     "result": result, "updated_at": self._ctx.clock(),
                     "updated_by": actor})
        self._ctx.repo.put(STEP_KIND, workspace_id, step_ref, step)
        return result


__all__ = ["CapabilityRecommendationService", "recommendation_contract",
           "RECOMMENDATION_SCHEMA", "STEP_KIND", "MAX_PAGE"]
