"""Version-bound rule evaluation with tri-state missing evidence and replay (M07.1)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from ..domain.rule.engine import evaluate_rule
from ..domain.rule.graph import analyze_rule_graph
from ..domain.rule.model import MISSING, RuleSpec
from ..errors import AccessDeniedError, ConcurrencyConflictError, NotFoundError, ValidationError
from .common import ApplicationContext, published_ontology_row

RULE_EVAL_SCHEMA = "onto.rule-evaluation/1"
EVIDENCE_KIND = "rule_evaluation_evidence"
_NULL_OPS = {"is_null", "not_null"}


def rule_evaluation_contract() -> dict:
    return {
        "schema": RULE_EVAL_SCHEMA,
        "evaluate": "rule.evaluate(rule_version, object_refs[], window) -> hits[], unknowns[], evidence_ref",
        "rule_version": "rule id, id@vN, or {id, version}; exact version required",
        "time": "compare_endpoints replays each object at start and end. Other windows annotate a current-state trial.",
        "tri_state": "condition/when uses true/false/unknown; missing/null fields without null operators are unknowns, never normal",
        "hit": "rule/version/object/priority/severity/field/actual/operator/expected/trace/explanation",
        "evidence": "rule snapshot, ontology version, window, refs, hits, unknowns, input digest, trial/no side effects",
        "replay": "positive/negative samples, false positives/negatives, added/disappeared hits, conflict blocks auto disposition",
        "permission": "viewer evaluate/replay/read evidence",
        "errors": ["validation", "not_found", "access_denied"],
    }


def _digest(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _parse_time(value, label="time"):
    from datetime import datetime, timezone
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValidationError(f"invalid RFC3339 {label} {value!r}") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def _split_ref(ref: object) -> tuple[str, str]:
    if not isinstance(ref, str) or "/" not in ref:
        raise ValidationError("object_ref must be 'Type/Id'")
    object_type, _, object_id = ref.partition("/")
    if not object_type or not object_id:
        raise ValidationError("object_ref must be 'Type/Id'")
    return object_type, object_id


def _actual(obj: dict, field: str):
    if field == "$id":
        return obj.get("id")
    if field == "$type":
        return obj.get("type")
    props = obj.get("properties") or {}
    return props[field] if field in props else MISSING


def _normalize_window(window):
    if window is None:
        return None
    if isinstance(window, (list, tuple)) and len(window) == 2:
        start, end = window
    elif isinstance(window, dict):
        start = window.get("start", window.get("from"))
        end = window.get("end", window.get("to", window.get("at")))
    else:
        raise ValidationError("window must be {start,end} or [start,end]")
    start_dt = _parse_time(start, "window.start") if start not in (None, "") else None
    end_dt = _parse_time(end, "window.end") if end not in (None, "") else None
    if start_dt and end_dt and start_dt > end_dt:
        raise ValidationError("window start must not be after end")
    if isinstance(window, dict) and window.get("mode") == "compare_endpoints":
        if not start_dt or not end_dt or start_dt == end_dt:
            raise ValidationError("请填写不同的起止时间。")
        return {"mode": "compare_endpoints", "start": start_dt, "end": end_dt}
    return {"start": start_dt, "end": end_dt}


class RuleTraceService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return rule_evaluation_contract()

    def _resolve_rule(self, workspace_id: str, rule_version) -> dict:
        version = None
        ident = None
        if isinstance(rule_version, dict):
            ident = rule_version.get("id") or rule_version.get("rule_id")
            version = rule_version.get("version")
        elif isinstance(rule_version, str):
            text = rule_version.strip()
            if not text:
                raise ValidationError("rule_version is required")
            if "@v" in text:
                ident, raw = text.rsplit("@v", 1)
                if not raw.isdigit():
                    raise ValidationError("rule version must be an integer")
                version = int(raw)
            else:
                ident = text
        else:
            raise ValidationError("rule_version must be rule id/id@vN/object")
        if ident and str(ident).startswith("rule:"):
            ident = str(ident).split(":", 1)[1]
        row = self._ctx.repo.get("rule", workspace_id, str(ident or ""))
        if row is None:
            raise NotFoundError(f"rule not found: {ident!r}")
        if version is not None and int(row.get("version") or 0) != int(version):
            raise NotFoundError(
                f"rule version {version} not available for {ident!r}; current is {row.get('version')}")
        return row

    def _leaf_trace(self, node: dict, obj: dict) -> dict:
        field = node.get("field")
        op = node.get("op")
        actual = _actual(obj, field)
        expected = node.get("value")
        unknown = (field in obj.get("_restricted_fields", ())
                   or ((actual is MISSING or actual is None) and op not in _NULL_OPS))
        trace = {"field": field, "op": op, "expected": deepcopy(expected),
                 "actual": None if actual is MISSING else deepcopy(actual),
                 "missing": actual is MISSING, "result": "unknown"}
        if unknown:
            return trace
        # Same pure operator implementation as the published rule engine.
        try:
            from ..domain.rule.engine import evaluate_condition
            result = bool(evaluate_condition(node, obj))
        except Exception:
            result = False
        trace["result"] = "true" if result else "false"
        return trace

    def _eval_node(self, node: dict, obj: dict) -> tuple[str, list[dict]]:
        if not isinstance(node, dict) or not node:
            return "true", []
        if "all" in node:
            traces, states = [], []
            for child in node["all"]:
                state, trace = self._eval_node(child, obj)
                states.append(state); traces.extend(trace)
            result = "false" if "false" in states else (
                "unknown" if "unknown" in states else "true")
            return result, traces
        if "any" in node:
            traces, states = [], []
            for child in node["any"]:
                state, trace = self._eval_node(child, obj)
                states.append(state); traces.extend(trace)
            result = "true" if "true" in states else (
                "unknown" if "unknown" in states else "false")
            return result, traces
        if "not" in node:
            state, trace = self._eval_node(node["not"], obj)
            return ({"true": "false", "false": "true", "unknown": "unknown"}[state]), trace
        trace = self._leaf_trace(node, obj)
        return trace["result"], [trace]

    def _visible(self, wid, actor, obj):
        if not obj or self._ctx.security is None:
            return obj
        rows = self._ctx.security.filter_objects(wid, actor, [obj], resource_type=obj["type"])
        if not rows:
            return None
        # A masked placeholder must never participate in a rule comparison.
        props = rows[0].get("properties", {})
        hidden = self._platform.objects._masked_fields(wid, actor, obj["type"])
        hidden |= {k for k, v in obj["properties"].items() if k not in props or props[k] != v}
        return {**rows[0], "_restricted_fields": hidden,
                "properties": {k: v for k, v in props.items() if k not in hidden}}

    def _evaluate_object(self, workspace_id: str, actor: str, rule: RuleSpec,
                         ref: str, at: str | None = None) -> tuple[dict | None, dict | None]:
        gateway = self._ctx.gateway_for(workspace_id)
        obj = self._visible(workspace_id, actor, gateway.get_object(ref))
        if at and obj is not None:
            old = self._platform.history.object_at_time(workspace_id, actor, ref, at)
            if not old or not old["exists"] or not old["head_seq"]:
                obj = None
            else:
                hidden = obj.get("_restricted_fields", set())
                obj = {**obj, "properties": {k: v for k, v in old["properties"].items() if k not in hidden}}
        if obj is None:
            return None, {"rule_id": rule.id, "rule_version": rule.version,
                          "object_ref": ref, "reason": "missing_object",
                          "message": "对象不存在，无法判断规则命中（不视为正常）"}
        if obj.get("type") != rule.object_type:
            return None, {"rule_id": rule.id, "rule_version": rule.version,
                          "object_ref": ref, "reason": "object_type_mismatch",
                          "expected_type": rule.object_type,
                          "actual_type": obj.get("type"),
                          "message": "对象类型不适用该规则（不视为正常）"}
        when_state, when_trace = self._eval_node(rule.when, obj) if rule.when else ("true", [])
        if when_state == "false":
            return None, None
        if when_state == "unknown":
            missing = [t for t in when_trace if t.get("result") == "unknown"]
            return None, {"rule_id": rule.id, "rule_version": rule.version,
                          "object_ref": ref, "reason": "missing_when_field",
                          "missing_fields": [{"field": t.get("field"), "op": t.get("op")}
                                             for t in missing],
                          "trace": when_trace,
                          "message": "规则适用前提缺少字段，无法判断，不视为正常"}
        if rule.kind == "aggregate":
            # Aggregate constraints use the existing published engine for hit
            # semantics; missing evidence remains represented by unknowns for
            # constraint rules and by the aggregate engine's own MISSING path.
            try:
                from ..domain.rule.engine import evaluate_aggregate_rule
                spec = rule.aggregate if isinstance(rule.aggregate, dict) else {}
                relation = str(spec.get("relation") or "")
                children = []
                for child_ref in (gateway.related(ref, relation) or []) if relation else []:
                    child = self._visible(workspace_id, actor, gateway.get_object(child_ref))
                    if not child:
                        raise ValidationError("incomplete relation scope")
                    children.append(child)
                eval_result = evaluate_aggregate_rule(rule, obj, children)
            except Exception:
                eval_result = None
            if eval_result is None:
                return None, {"rule_id": rule.id, "object_ref": ref, "reason": "incomplete_aggregate",
                              "message": "聚合对象范围不完整，无法判断。"}
            if not eval_result.violations:
                return None, None
            violation = eval_result.violations[0]
            hit = {"rule_id": rule.id, "rule_name": rule.name,
                   "rule_version": rule.version, "object_ref": ref,
                   "object_type": rule.object_type, "object_id": obj.get("id"),
                   "severity": rule.severity, "priority": rule.priority,
                   "message": rule.message, "field": violation.get("field") or "",
                   "actual": (violation.get("detail") or {}).get("actual"),
                   "operator": (violation.get("detail") or {}).get("op"),
                   "expected": (violation.get("detail") or {}).get("expected"),
                   "condition": deepcopy(rule.condition), "when": deepcopy(rule.when),
                   "trace": when_trace,
                   "explanation": f"规则 {rule.name} v{rule.version} 的聚合条件成立"}
            return hit, None
        state, trace = self._eval_node(rule.condition, obj)
        if state == "unknown":
            missing = [t for t in trace if t.get("result") == "unknown"]
            return None, {"rule_id": rule.id, "rule_version": rule.version,
                          "object_ref": ref, "reason": "missing_field",
                          "missing_fields": [{"field": t.get("field"), "op": t.get("op")}
                                             for t in missing],
                          "trace": trace,
                          "message": "规则条件缺少字段，无法判断，不视为正常"}
        if state == "false":
            return None, None
        evaluated = evaluate_rule(rule, obj)
        if not evaluated.violations:
            # This should be unreachable under the same operator semantics; be
            # conservative and report unknown rather than silently normal.
            return None, {"rule_id": rule.id, "rule_version": rule.version,
                          "object_ref": ref, "reason": "inconsistent_condition",
                          "trace": trace, "message": "条件追踪与规则引擎结果不一致"}
        violation = evaluated.violations[0]
        detail = violation.get("detail") or {}
        hit = {"rule_id": rule.id, "rule_name": rule.name,
               "rule_version": rule.version, "object_ref": ref,
               "object_type": violation.get("object_type") or rule.object_type,
               "object_id": violation.get("object_id") or obj.get("id"),
               "severity": rule.severity, "priority": rule.priority,
               "message": rule.message, "field": violation.get("field") or "",
               "actual": deepcopy(detail.get("actual")), "operator": detail.get("op"),
               "expected": deepcopy(detail.get("expected")), "matched": True,
               "condition": deepcopy(rule.condition), "when": deepcopy(rule.when),
               "trace": trace + when_trace,
               "judgment": {"condition": deepcopy(rule.condition),
                            "actual": deepcopy(detail.get("actual")),
                            "operator": detail.get("op"),
                            "expected": deepcopy(detail.get("expected")),
                            "trace": trace + when_trace}}
        hit["explanation"] = (f"规则《{rule.name}》v{rule.version} 在对象 {ref} 命中："
                              f"{hit['field']} 实际值 {hit['actual']!r} 满足 {hit['operator']} "
                              f"{hit['expected']!r}（优先级 {rule.priority}）")
        return hit, None

    def _evaluate_snapshot(self, workspace_id: str, actor: str, row: dict,
                           refs: list[str], window) -> tuple[list[dict], list[dict]]:
        rule = RuleSpec.from_dict(row)
        hits, unknowns = [], []
        at = (window["end"] if isinstance(window, dict) and window.get("mode") == "compare_endpoints" else None)
        if at and rule.kind == "aggregate":
            raise ValidationError("关系历史不完整，聚合规则仅支持当前状态试算。")
        for ref in refs:
            _split_ref(ref)
            hit, unknown = self._evaluate_object(workspace_id, actor, rule, ref, at)
            if hit:
                hits.append(hit)
            if unknown:
                unknowns.append(unknown)
        hits.sort(key=lambda item: (int(item.get("priority") or 100),
                                    str(item.get("object_ref") or ""),
                                    str(item.get("rule_id") or "")))
        unknowns.sort(key=lambda item: (str(item.get("object_ref") or ""),
                                         str(item.get("reason") or "")))
        return hits, unknowns

    def _comparison(self, wid, actor, rule, refs, window, hits, unknowns):
        if not window or window.get("mode") != "compare_endpoints":
            return None
        earlier, missing = self._evaluate_snapshot(wid, actor, rule, refs, {**window, "end": window["start"]})
        def states(violations, absent):
            state = {ref: "clear" for ref in refs}
            state.update({hit["object_ref"]: "hit" for hit in violations})
            state.update({item["object_ref"]: "unknown" for item in absent})
            return state
        before, after = states(earlier, missing), states(hits, unknowns)
        return {"start": window["start"], "end": window["end"], "hits": earlier,
                "unknowns": missing, "changes": [
                    {"object_ref": ref, "start": before[ref], "end": after[ref]} for ref in refs]}

    def evaluate(self, workspace_id: str, actor: str, rule_version,
                 object_refs: list[str], window=None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if isinstance(object_refs, str) or not isinstance(object_refs, (list, tuple)):
            raise ValidationError("object_refs must be a list of 'Type/Id' references")
        if not object_refs:
            raise ValidationError("object_refs must not be empty")
        refs = [str(ref) for ref in object_refs]
        for ref in refs:
            _split_ref(ref)
        row = self._resolve_rule(workspace_id, rule_version)
        window_norm = _normalize_window(window)
        if window_norm and window_norm.get("mode") == "compare_endpoints":
            if window_norm["end"] > _parse_time(self._ctx.clock()):
                raise ValidationError("结束时间不能晚于当前时间。")
        hits, unknowns = self._evaluate_snapshot(workspace_id, actor, row, refs, window_norm)
        comparison = self._comparison(workspace_id, actor, row, refs, window_norm, hits, unknowns)
        complete = not unknowns and not (comparison or {}).get("unknowns")
        evidence_ref = "rule_eval_evidence_" + self._ctx.id_factory()
        ontology = published_ontology_row(self._ctx, workspace_id) or {}
        input_digest = _digest({"rule": row, "object_refs": refs,
                                "window": window_norm,
                                "ontology_version": ontology.get("version")})
        evidence = {"id": evidence_ref, "evidence_ref": evidence_ref,
                    "schema": RULE_EVAL_SCHEMA, "workspace_id": workspace_id,
                    "rule_id": row.get("id"), "rule_version": row.get("version"),
                    "rule_label": f"{row.get('id')}@v{row.get('version')}",
                    "rule": deepcopy(row), "object_refs": refs,
                    "window": window_norm, "comparison": comparison,
                    "ontology_id": ontology.get("id"),
                    "ontology_version": ontology.get("version"),
                    "hits": deepcopy(hits), "unknowns": deepcopy(unknowns),
                    "input_digest": input_digest,
                    "evaluated_at": self._ctx.clock(), "actor": actor,
                    "trial": True, "side_effects": False}
        self._ctx.repo.put(EVIDENCE_KIND, workspace_id, evidence_ref, evidence)
        self._ctx.audit_event(actor, workspace_id, "rule.evaluate.versioned",
                              evidence_ref, {"rule_id": row.get("id"),
                                             "rule_version": row.get("version"),
                                             "hits": len(hits), "unknowns": len(unknowns),
                                             "trial": True})
        return {"schema": RULE_EVAL_SCHEMA, "rule_id": row.get("id"),
                "rule_version": row.get("version"),
                "rule_label": evidence["rule_label"],
                "rule": deepcopy(row), "object_refs": refs,
                "window": window_norm, "hits": hits, "unknowns": unknowns, "comparison": comparison,
                "evidence_ref": evidence_ref, "hit_count": len(hits),
                "unknown_count": len(unknowns),
                "passed": not any(hit.get("severity") == "error" for hit in hits)
                and complete,
                "complete": complete, "trial": True, "side_effects": False,
                "priority": row.get("priority"), "severity": row.get("severity")}

    def get_evidence(self, workspace_id: str, actor: str, evidence_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(EVIDENCE_KIND, workspace_id, evidence_ref)
        if row is None:
            raise NotFoundError(f"rule evidence not found: {evidence_ref!r}")
        if row.get("object_refs") and row.get("rule"):
            # A different collaborator may read a trial only if visible results
            # still match the exact recorded rule and facts.
            hits, unknowns = self._evaluate_snapshot(workspace_id, actor, row["rule"],
                                                      row["object_refs"], row.get("window"))
            comparison = self._comparison(workspace_id, actor, row["rule"], row["object_refs"],
                                          row.get("window"), hits, unknowns)
            if row.get("hits") != hits or row.get("unknowns") != unknowns or row.get("comparison") != comparison:
                if row.get("actor") != actor:
                    raise AccessDeniedError("当前可见范围无法还原该试算。")
                raise ConcurrencyConflictError("试算数据或权限已变化，请重新核对规则。")
        return row

    def replay(self, workspace_id: str, actor: str, rule_version: str,
               samples: list, *, baseline_rule=None, window=None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if not isinstance(samples, list) or not samples:
            raise ValidationError("samples must be a non-empty list")
        refs = []
        expected: dict[str, bool | None] = {}
        for index, sample in enumerate(samples):
            if isinstance(sample, str):
                ref, exp = sample, None
            elif isinstance(sample, dict) and sample.get("object_ref"):
                ref = str(sample["object_ref"])
                exp = sample.get("expected_hit", sample.get("expected"))
                if isinstance(exp, str):
                    exp = {"hit": True, "miss": False, "positive": True,
                           "negative": False}.get(exp.lower())
            else:
                raise ValidationError(f"sample[{index}] needs object_ref")
            _split_ref(ref)
            if exp is not None and type(exp) is not bool:
                raise ValidationError("sample expected_hit must be boolean")
            refs.append(ref); expected[ref] = exp
        result = self.evaluate(workspace_id, actor, rule_version, refs, window)
        hit_refs = {hit["object_ref"] for hit in result["hits"]}
        unknown_refs = {row.get("object_ref") for row in result["unknowns"]}
        sample_rows, false_pos, false_neg, mismatches = [], [], [], []
        for ref in refs:
            actual = ref in hit_refs
            unknown = ref in unknown_refs
            exp = expected.get(ref)
            passed = None if exp is None else (actual == exp and not unknown)
            sample_rows.append({"object_ref": ref, "expected_hit": exp,
                                "actual_hit": actual, "unknown": unknown,
                                "passed": passed})
            if exp is False and actual:
                false_pos.append(ref)
            if exp is True and (not actual or unknown):
                false_neg.append(ref)
            if exp is not None and passed is False:
                mismatches.append({"object_ref": ref, "expected_hit": exp,
                                   "actual_hit": actual, "unknown": unknown})
        baseline_rows = None
        added, disappeared = [], []
        if baseline_rule is not None:
            baseline_row = (self._resolve_rule(workspace_id, baseline_rule)
                            if isinstance(baseline_rule, str)
                            else (baseline_rule if isinstance(baseline_rule, dict)
                                  else RuleSpec.from_dict(baseline_rule).to_dict()))
            baseline_hits, _baseline_unknowns = self._evaluate_snapshot(
                workspace_id, actor, baseline_row, refs, window)
            baseline_rows = {hit["object_ref"] for hit in baseline_hits}
            added = sorted(hit_refs - baseline_rows)
            disappeared = sorted(baseline_rows - hit_refs)
        else:
            added = sorted(hit_refs)
        # Conflicts are checked against the same versioned rule graph.
        candidate_id = result["rule_id"]
        all_rules = [RuleSpec.from_dict(row) for row in
                     self._ctx.repo.list("rule", workspace_id)
                     if row.get("enabled", True)]
        graph = analyze_rule_graph(all_rules)
        conflicts = []
        for pair in graph.get("conflict_pairs") or []:
            if candidate_id not in pair.get("rule_ids", []):
                continue
            other_id = next(rid for rid in pair["rule_ids"] if rid != candidate_id)
            other_row = next((row for row in self._ctx.repo.list("rule", workspace_id)
                              if row.get("id") == other_id), None)
            if other_row is None:
                continue
            other_hits, _ = self._evaluate_snapshot(workspace_id, actor, other_row,
                                                    refs, window)
            other_refs = {hit["object_ref"] for hit in other_hits}
            overlap = sorted(set(hit_refs) & other_refs)
            if overlap:
                conflicts.append({"rule_ids": pair["rule_ids"],
                                  "names": pair.get("names"),
                                  "object_refs": overlap})
        return {"schema": RULE_EVAL_SCHEMA, "rule_id": result["rule_id"],
                "rule_version": result["rule_version"],
                "evaluation": result, "sample_results": sample_rows,
                "mismatches": mismatches, "false_positives": false_pos,
                "false_negatives": false_neg,
                "unknowns": result["unknowns"],
                "added_hits": added, "disappeared_hits": disappeared,
                "all_samples_pass": not mismatches and not unknown_refs,
                "conflicts": conflicts,
                "auto_disposition_allowed": not conflicts,
                "evidence_ref": result["evidence_ref"], "trial": True,
                "side_effects": False}


__all__ = ["RuleTraceService", "rule_evaluation_contract", "RULE_EVAL_SCHEMA",
           "EVIDENCE_KIND"]
