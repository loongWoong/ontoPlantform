"""Intelligence use cases: AskOntology (deterministic) + RunAgent (LLM loop)."""

from __future__ import annotations

import json

from ..domain.intelligence.model import SemanticIndex
from ..errors import QueryNotConfiguredError, ValidationError
from ..ports.llm import LLMProvider
from .agent_runner import AgentRunner
from .common import ApplicationContext


def _ontology_of(ctx: ApplicationContext, workspace_id: str):
    items = ctx.repo.list("ontology", workspace_id)
    if not items:
        raise ValidationError(f"workspace {workspace_id!r} has no ontology")
    return items[0]


class AskOntology:
    """Deterministic natural-language query over the business world.

    Semantic Layer (design.txt §26): 用户语言 -> 本体概念 -> Runtime State。
    v0.1 resolves vocabulary terms, locates mentioned objects (values
    appearing in the question) and expands one hop of relations - no LLM
    required, fully auditable.
    """

    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def __call__(self, workspace_id: str, actor: str, question: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        ontology_data = _ontology_of(self._ctx, workspace_id)
        ontology = _ontology_from_dict(ontology_data)
        index = SemanticIndex.from_ontology(ontology)
        gateway = self._ctx.gateway_for(workspace_id)

        hits = index.resolve(question)
        object_types: list[str] = []
        property_hits: list[dict] = []
        for hit in hits:
            if hit["kind"] == "object":
                if hit["concept"] not in object_types:
                    object_types.append(hit["concept"])
            elif hit["kind"] == "property":
                property_hits.append(hit)
                owner = hit["concept"].split(".")[0]
                if owner not in object_types:
                    object_types.append(owner)
            elif hit["kind"] == "relation":
                rdef = ontology.relations.get(hit["concept"])
                if rdef and rdef.source not in object_types:
                    object_types.append(rdef.source)

        found: list[dict] = []
        for object_type in object_types:
            try:
                candidates = gateway.find_objects(object_type)
            except Exception:
                continue  # type not published yet
            mentioned = [
                obj
                for obj in candidates
                if _mentions(obj, question)
            ]
            found.extend(mentioned or candidates[:10])

        related_objects: list[dict] = []
        for obj in found[:10]:
            ref = f"{obj['type']}/{obj['id']}"
            for relation in ontology.relations.values():
                if relation.source == obj["type"]:
                    direction = "out"
                elif relation.target == obj["type"]:
                    direction = "in"
                else:
                    continue
                for edge in gateway.related(ref, relation.name, direction):
                    target = gateway.get_object(edge)
                    if target:
                        related_objects.append(
                            {"from": ref, "relation": relation.name, "object": target}
                        )

        answer = ""  # composed after the PEP has masked both result sets
        # The result of a natural-language read is an API/LLM payload, not a
        # raw kernel dump: row scopes and field masks apply exactly as they do
        # to GET /state/find.
        security = getattr(self._ctx, "security", None)
        if security is not None:
            grouped: dict[str, list[dict]] = {}
            for obj in found:
                grouped.setdefault(str(obj.get("type") or "object"),
                                   []).append(obj)
            masked: list[dict] = []
            for object_type, rows in grouped.items():
                masked.extend(security.filter_objects(
                    workspace_id, actor, rows, resource_type=object_type))
            found = masked
            masked_related = []
            for item in related_objects:
                target = item.get("object") or {}
                rows = security.filter_objects(
                    workspace_id, actor, [target],
                    resource_type=str(target.get("type") or "object"))
                if rows:
                    masked_related.append({**item, "object": rows[0]})
            related_objects = masked_related
        # Compose only from the masked rows: the deterministic answer is a
        # user/LLM-facing sink too, not an internal audit view.
        answer = _compose_answer(question, hits, found, related_objects)
        self._ctx.audit_event(actor, workspace_id, "intelligence.ask", "ask",
                              {"question": question, "concepts": [h["term"] for h in hits]})
        return {
            "question": question,
            "answer": answer,
            "concepts": hits,
            "objects": found,
            "related": related_objects,
        }


class RunAgent:
    """LLM-driven agent loop; provider comes from the platform config."""

    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def __call__(self, workspace_id: str, actor: str, goal: str,
                 provider: LLMProvider | None = None,
                 max_steps: int = 8,
                 context: dict | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        effective = provider or self._ctx.llm_for(workspace_id)
        if effective is None:
            raise ValidationError(
                "no LLM provider configured: save a workspace model in "
                "Settings to run the autonomous agent. Without a model you "
                "can still use「问一问」deterministic semantic retrieval or "
                "create a rule from the deterministic rule-pack templates.")
        ontology_data = _ontology_of(self._ctx, workspace_id)
        ontology = _ontology_from_dict(ontology_data)
        ontology_text = SemanticIndex.from_ontology(ontology).context_text(ontology)
        gateway = self._ctx.gateway_for(workspace_id)
        from .agent_runner import make_audited_invoker

        security = getattr(self._ctx, "security", None)

        def masker(value, object_type=None):
            if security is None or value is None:
                return value
            rows = value if isinstance(value, list) else [value]
            dicts = [row for row in rows if isinstance(row, dict)]
            if not dicts:
                return value
            try:
                masked = security.filter_objects(
                    workspace_id, actor, dicts,
                    resource_type=str(object_type or "object"))
            except Exception:
                # An agent observation must fail closed: a policy error is
                # not permission to paste an unmasked business row into the
                # model prompt.
                return {"redacted": True, "reason": "not authorized"}
            return masked if isinstance(value, list) else (masked[0] if masked
                                                           else None)

        from .application_usecases import RunAppQuery

        def named_query(app_id, alias, params):
            try:
                return RunAppQuery(self._ctx)(
                    workspace_id, app_id, actor, alias, params=params,
                    agent=True)
            except QueryNotConfiguredError:
                # No external read-plan: the named query is an ordinary
                # runtime object-set query.  The agent flag only gates
                # external read plans, so this fallback does not bypass it.
                return RunAppQuery(self._ctx)(
                    workspace_id, app_id, actor, alias, params=params)

        context = context or {}
        if not isinstance(context, dict):
            raise ValidationError("agent context must be an object")
        if set(context) - {"refs", "sets"}:
            raise ValidationError(
                "agent context only supports refs and sets")
        refs = context.get("refs") or []
        sets = context.get("sets") or []
        if (not isinstance(refs, list) or len(refs) > 20
                or any(not isinstance(ref, str) or "/" not in ref
                       for ref in refs)):
            raise ValidationError(
                "context.refs must be up to 20 Type/Id references")
        if not isinstance(sets, list) or len(sets) > 10:
            raise ValidationError(
                "context.sets must be up to 10 saved sets")
        context_summary = {"refs": [], "sets": []}
        context_snippets: list[str] = []
        for ref in refs:
            obj = gateway.get_object(ref)
            if obj is None:
                context_summary["refs"].append(
                    {"ref": ref, "status": "not_found"})
                context_snippets.append(
                    f"REFERENCED OBJECT {ref}: not found")
                continue
            visible = masker(obj, obj.get("type"))
            if visible is None:
                context_summary["refs"].append(
                    {"ref": ref, "status": "not_visible"})
                context_snippets.append(
                    f"REFERENCED OBJECT {ref}: not visible to this actor")
                continue
            context_summary["refs"].append({
                "ref": ref, "status": "ok",
                "object_type": visible.get("type"),
                "object_id": visible.get("id"),
            })
            context_snippets.append(
                f"REFERENCED OBJECT {ref}:\n"
                + json.dumps(visible, ensure_ascii=False,
                             default=str)[:4000])
        for item in sets:
            if (not isinstance(item, dict)
                    or not isinstance(item.get("app_id"), str)
                    or not isinstance(item.get("alias"), str)):
                raise ValidationError(
                    "context.sets entries need app_id and alias")
            params = item.get("params") or {}
            if not isinstance(params, dict):
                raise ValidationError(
                    "context set params must be an object")
            entry = {"app_id": item["app_id"], "alias": item["alias"]}
            try:
                result = named_query(item["app_id"], item["alias"], params)
                objects = list(result.get("objects") or [])
                context_summary["sets"].append({
                    **entry, "status": "ok", "returned": len(objects),
                    "param_keys": sorted(params),
                })
                context_snippets.append(
                    f"REFERENCED SET {item['app_id']}/{item['alias']}"
                    f" ({len(objects)} objects):\n"
                    + json.dumps(objects[:20], ensure_ascii=False,
                                 default=str)[:4000])
            except Exception as exc:  # context failure is evidence, not a crash
                context_summary["sets"].append({
                    **entry, "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                })
                context_snippets.append(
                    f"REFERENCED SET {item['app_id']}/{item['alias']}: "
                    f"{type(exc).__name__}: {exc}")
        context_text = "\n\n".join(context_snippets)
        run = AgentRunner(
            gateway, effective, ontology_text, max_steps=max_steps,
            # agent actions are governed like any other capability invocation
            invoker=make_audited_invoker(self._ctx, workspace_id, gateway,
                                          actor=actor),
            masker=masker, named_query=named_query,
        ).run(goal, context_text=context_text)
        run_dict = run.to_dict()
        run_dict.update({"id": run.run_id, "workspace_id": workspace_id,
                         "actor": actor,
                         "created_at": self._ctx.clock()})
        run_dict["context"] = context_summary
        run_dict["tool_calls"] = [
            {"index": step.index,
             "tool": str((step.action or {}).get("tool") or ""),
             "args": (step.action or {}).get("args") or {},
             "ok": not str(step.observation or "").startswith("tool error:"),
             "error": (str(step.observation) if
                       str(step.observation or "").startswith("tool error:")
                       else "")}
            for step in run.steps
        ]
        with self._ctx.transaction():
            self._ctx.save("agent_run", run_dict)
            for step in run.steps:
                self._ctx.save("agent_step", {
                    **step.to_dict(),
                    "id": f"{run.run_id}_s{step.index}",
                    "workspace_id": workspace_id,
                    "run_id": run.run_id,
                })
            self._ctx.audit_event(actor, workspace_id, "intelligence.agent",
                                  "agent", {"goal": goal, "ok": run.ok,
                                            "run_id": run.run_id,
                                            "steps": len(run.steps)})
        return run_dict


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------


def _ontology_from_dict(data: dict):
    from ..domain.ontology.model import Ontology

    return Ontology.from_dict(data)


def _mentions(obj: dict, question: str) -> bool:
    """True when any string property value of the object appears in the question."""
    for value in obj.get("properties", {}).values():
        if isinstance(value, str) and len(value) >= 2 and value in question:
            return True
    return False


def _compose_answer(question: str, hits: list[dict], objects: list[dict],
                    related: list[dict]) -> str:
    parts: list[str] = []
    if hits:
        terms = "、".join(h["term"] for h in hits)
        concepts = "、".join(sorted({h["concept"] for h in hits}))
        parts.append(f"识别业务术语：{terms} → {concepts}")
    if objects:
        lines = []
        for obj in objects[:10]:
            props = ", ".join(f"{k}={v}" for k, v in list(obj["properties"].items())[:6])
            lines.append(f"- {obj['type']}/{obj['id']}: {props}")
        parts.append("运行时状态：\n" + "\n".join(lines))
    else:
        parts.append("运行时状态中未找到匹配对象。")
    if related:
        lines = [
            f"- {r['from']} --{r['relation']}--> "
            f"{r['object']['type']}/{r['object']['id']}"
            for r in related[:10]
        ]
        parts.append("关联对象：\n" + "\n".join(lines))
    return "\n".join(parts)
