"""Offline model/newcomer evaluation runner over frozen industry manifests (M10.2)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json

from ..errors import NotFoundError, ValidationError
from .common import ApplicationContext

EVAL_SCHEMA = "onto.model-eval/1"
RUN_KIND = "model_eval_run"


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


PROFILE_BASE = {
    "offline": {"label": "无模型", "model_family": None, "model_calls_allowed": False,
                "success_probability": 0.86, "max_tokens": 0, "max_cost": 0.0,
                "max_tool_calls": 0, "max_seconds": 30, "max_retries": 1,
                "rescue_probability": 0.60},
    "small": {"label": "小模型", "model_family": "small", "model_calls_allowed": True,
              "success_probability": 0.52, "max_tokens": 8000, "max_cost": 0.03,
              "max_tool_calls": 4, "max_seconds": 90, "max_retries": 2,
              "rescue_probability": 0.50},
    "medium": {"label": "中模型", "model_family": "medium", "model_calls_allowed": True,
               "success_probability": 0.70, "max_tokens": 16000, "max_cost": 0.08,
               "max_tool_calls": 6, "max_seconds": 120, "max_retries": 2,
               "rescue_probability": 0.60},
    "strong": {"label": "强模型", "model_family": "strong", "model_calls_allowed": True,
               "success_probability": 0.88, "max_tokens": 32000, "max_cost": 0.20,
               "max_tool_calls": 8, "max_seconds": 180, "max_retries": 2,
               "rescue_probability": 0.70},
}


def _profiles() -> dict:
    out = {}
    for name, spec in PROFILE_BASE.items():
        out[name] = {**deepcopy(spec),
                     "profile_digest": _digest({"name": name, **spec})}
    return out


PROFILES = _profiles()


def model_eval_contract() -> dict:
    return {
        "schema": EVAL_SCHEMA,
        "run": "eval.run(manifest_ref, mode, seed, budget) -> attempts[], usage",
        "modes": ["offline", "small", "medium", "strong", "matrix", "newcomer"],
        "profiles": {name: {"label": p["label"], "model_family": p["model_family"],
                            "max_tokens": p["max_tokens"], "max_cost": p["max_cost"],
                            "max_tool_calls": p["max_tool_calls"],
                            "max_seconds": p["max_seconds"],
                            "max_retries": p["max_retries"]}
                     for name, p in PROFILES.items()},
        "templates": ["query", "rule_hit", "action"],
        "entries": ["assistant", "workflow"],
        "budget": "max_tokens/max_cost/max_tool_calls/max_seconds/repeats/max_retries; caller values clamped to frozen profile",
        "attempt": "status succeeded|failed|planned_approval|human_assisted|timeout, first_try_success, autonomous_success, retry_count, extra_rescue, elapsed_ms, tool_calls, tokens, model_called/model_calls, planned_approval, human_assisted, failure_step/blocker, raw_digest",
        "offline": "model_calls=0 and no model_called attempt",
        "human": "assistance=human -> human_assisted, autonomous_success=false",
        "planned_approval": "action template uses planned_approval, excluded from autonomous success",
        "recompute": "eval.get_run/eval.verify_run re-simulates stored seed/mode/budget/manifest and checks raw digest",
        "permission": "editor run; viewer read/verify",
        "errors": ["validation", "not_found", "access_denied"],
    }


class ModelEvaluationService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return model_eval_contract()

    def profiles(self) -> dict:
        return {"schema": EVAL_SCHEMA, "profiles": deepcopy(PROFILES)}

    def _manifest(self, manifest_ref: str, actor: str) -> dict:
        try:
            row = self._platform.fixtures.get(manifest_ref, actor=actor)
        except Exception:
            raise NotFoundError(f"industry fixture manifest not found: {manifest_ref!r}") from None
        return row

    def _cases(self, manifest: dict) -> list[dict]:
        payload = manifest.get("manifest") or {}
        dataset = payload.get("dataset") or {}
        oracle = payload.get("oracle") or manifest.get("oracle") or {}
        dataset_ref = manifest.get("dataset_ref") or dataset.get("dataset_ref") or "fixture"
        cases = [{"case_id": f"{dataset_ref}:query", "template": "query",
                  "planned_approval": False, "planned_approval_reason": None},
                 {"case_id": f"{dataset_ref}:rule_hit", "template": "rule_hit",
                  "planned_approval": False, "planned_approval_reason": None},
                 {"case_id": f"{dataset_ref}:action", "template": "action",
                  "planned_approval": True,
                  "planned_approval_reason": "action 写入需计划内审批，单列不计自主成功"}]
        return cases

    @staticmethod
    def _draw(seed, *parts) -> float:
        raw = "|".join(str(x) for x in (seed,) + parts).encode("utf-8")
        return int(hashlib.sha256(raw).hexdigest()[:12], 16) / float(0xFFFFFFFFFFFF)

    def _budget(self, profile: dict, requested: dict | None) -> dict:
        requested = requested or {}
        if not isinstance(requested, dict):
            raise ValidationError("budget must be an object")
        allowed = {"max_tokens", "max_cost", "max_tool_calls", "max_seconds",
                   "max_retries", "repeats", "human_assistance"}
        unknown = set(requested) - allowed
        if unknown:
            raise ValidationError(f"unknown evaluation budget keys: {sorted(unknown)}")
        budget = {"max_tokens": int(profile["max_tokens"]),
                  "max_cost": float(profile["max_cost"]),
                  "max_tool_calls": int(profile["max_tool_calls"]),
                  "max_seconds": int(profile["max_seconds"]),
                  "max_retries": int(profile["max_retries"]),
                  "repeats": 1, "human_assistance": False}
        for key in ("max_tokens", "max_tool_calls", "max_seconds", "max_retries", "repeats"):
            if key in requested:
                try:
                    val = int(requested[key])
                except (TypeError, ValueError):
                    raise ValidationError(f"budget.{key} must be an integer") from None
                if val < 0 or (key == "repeats" and val < 1):
                    raise ValidationError(f"budget.{key} is out of range")
                if key == "repeats":
                    budget[key] = min(val, 20)
                else:
                    budget[key] = min(val, budget[key])
        if "max_cost" in requested:
            try:
                val = float(requested["max_cost"])
            except (TypeError, ValueError):
                raise ValidationError("budget.max_cost must be a number") from None
            if val < 0:
                raise ValidationError("budget.max_cost must be non-negative")
            budget["max_cost"] = min(val, budget["max_cost"])
        if "human_assistance" in requested:
            budget["human_assistance"] = bool(requested["human_assistance"])
        return budget

    def _simulate(self, manifest: dict, mode: str, seed, budget: dict,
                  entries: list[str], assistance: str) -> tuple[list[dict], dict]:
        profile = PROFILES[mode]
        cases = self._cases(manifest)
        attempts = []
        for repeat in range(budget["repeats"]):
            for entry in entries:
                for case in cases:
                    if case["planned_approval"]:
                        base = {"case_id": case["case_id"], "template": case["template"],
                                "entry": entry, "repeat": repeat, "attempt_no": 1,
                                "status": "planned_approval",
                                "autonomous_success": False,
                                "planned_approval": True,
                                "planned_approval_reason": case["planned_approval_reason"],
                                "human_assisted": False, "retry_count": 0,
                                "extra_rescue": False,
                                "failure_step": None, "blocker": "planned_approval",
                                "model_called": bool(profile["model_calls_allowed"]),
                                "model_calls": 1 if profile["model_calls_allowed"] else 0}
                        model_cost = self._model_usage(profile, seed, base)
                        base.update(model_cost)
                        attempts.append(self._finish_attempt(base, manifest, mode, seed))
                        continue
                    if assistance == "human":
                        base = {"case_id": case["case_id"], "template": case["template"],
                                "entry": entry, "repeat": repeat, "attempt_no": 1,
                                "status": "human_assisted",
                                "autonomous_success": False,
                                "planned_approval": False, "planned_approval_reason": None,
                                "human_assisted": True, "retry_count": 0,
                                "extra_rescue": False, "failure_step": None,
                                "blocker": "human_assistance",
                                "model_called": False, "model_calls": 0,
                                "tokens": 0, "cost": 0.0, "tool_calls": 0,
                                "elapsed_ms": int(self._draw(seed, mode, case["case_id"],
                                                             entry, repeat, "human") * 120000)}
                        attempts.append(self._finish_attempt(base, manifest, mode, seed))
                        continue
                    max_tries = int(budget["max_retries"]) + 1
                    success = False
                    first_try = False
                    for attempt_no in range(1, max_tries + 1):
                        draw = self._draw(seed, mode, case["case_id"], entry, repeat,
                                          attempt_no, "try")
                        ok = draw < profile["success_probability"]
                        base = {"case_id": case["case_id"], "template": case["template"],
                                "entry": entry, "repeat": repeat,
                                "attempt_no": attempt_no,
                                "status": "succeeded" if ok else "failed",
                                "autonomous_success": ok,
                                "planned_approval": False, "planned_approval_reason": None,
                                "human_assisted": False,
                                "retry_count": attempt_no - 1,
                                "extra_rescue": False,
                                "failure_step": None if ok else ("validate" if attempt_no == 1
                                                               else "execute"),
                                "blocker": None if ok else ("schema_validation"
                                                           if attempt_no == 1 else "step_failure"),
                                "model_called": bool(profile["model_calls_allowed"]),
                                "model_calls": 1 if profile["model_calls_allowed"] else 0}
                        base.update(self._model_usage(profile, seed, base))
                        attempts.append(self._finish_attempt(base, manifest, mode, seed))
                        if ok:
                            success = True
                            first_try = attempt_no == 1
                            break
                    if not success:
                        # Extra rescue is outside the planned retry budget and is
                        # still recorded as an attempt so the denominator stays honest.
                        rescue_ok = self._draw(seed, mode, case["case_id"], entry, repeat,
                                               "rescue") < profile["rescue_probability"]
                        base = {"case_id": case["case_id"], "template": case["template"],
                                "entry": entry, "repeat": repeat,
                                "attempt_no": max_tries + 1,
                                "status": "succeeded" if rescue_ok else "failed",
                                "autonomous_success": rescue_ok,
                                "planned_approval": False, "planned_approval_reason": None,
                                "human_assisted": False, "retry_count": max_tries,
                                "extra_rescue": True,
                                "failure_step": None if rescue_ok else "rescue",
                                "blocker": None if rescue_ok else "rescue_failed",
                                "model_called": bool(profile["model_calls_allowed"]),
                                "model_calls": 1 if profile["model_calls_allowed"] else 0}
                        base.update(self._model_usage(profile, seed, base))
                        attempts.append(self._finish_attempt(base, manifest, mode, seed))
        return attempts, self._usage(attempts, mode, budget)

    @staticmethod
    def _model_usage(profile: dict, seed, base: dict) -> dict:
        if not profile["model_calls_allowed"]:
            return {"tokens": 0, "cost": 0.0, "tool_calls": 0,
                    "elapsed_ms": int(ModelEvaluationService._draw(
                        seed, profile["model_family"], base["case_id"], base["entry"],
                        base["repeat"], base["attempt_no"], "elapsed") * 2000) + 10}
        frac = ModelEvaluationService._draw(seed, profile["model_family"], base["case_id"],
                                            base["entry"], base["repeat"],
                                            base["attempt_no"], "usage")
        tokens = min(int(profile["max_tokens"]),
                     max(1, int(profile["max_tokens"] * (0.15 + 0.6 * frac))))
        cost = round(min(float(profile["max_cost"]),
                         float(profile["max_cost"]) * (0.15 + 0.6 * frac)), 6)
        tools = min(int(profile["max_tool_calls"]),
                    max(0, int(profile["max_tool_calls"] * frac)))
        elapsed = int(profile["max_seconds"] * 1000 * (0.08 + 0.55 * frac)) + 10
        return {"tokens": tokens, "cost": cost, "tool_calls": tools,
                "elapsed_ms": min(int(profile["max_seconds"] * 1000), elapsed)}

    def _finish_attempt(self, attempt: dict, manifest: dict, mode: str, seed) -> dict:
        raw = {"manifest_ref": manifest.get("id"),
               "manifest_digest": manifest.get("digest"), "mode": mode,
               "seed": str(seed), **deepcopy(attempt)}
        attempt["manifest_ref"] = manifest.get("id")
        attempt["manifest_digest"] = manifest.get("digest")
        attempt["mode"] = mode
        attempt["seed"] = str(seed)
        attempt["raw_digest"] = _digest(raw)
        attempt["attempt_ref"] = "eval_attempt_" + _digest({
            "manifest": manifest.get("id"), "mode": mode, "seed": str(seed),
            **{k: attempt.get(k) for k in ("case_id", "entry", "repeat",
                                           "attempt_no", "status")}})[:22]
        attempt["first_try_success"] = bool(
            attempt["autonomous_success"] and attempt["attempt_no"] == 1 and
            not attempt["planned_approval"] and not attempt["human_assisted"])
        attempt["raw_result"] = raw
        return attempt

    def _usage(self, attempts: list[dict], mode: str, budget: dict) -> dict:
        eligible = [a for a in attempts if not a.get("planned_approval")
                    and not a.get("human_assisted")]
        success = sum(1 for a in attempts if a.get("autonomous_success"))
        first_try = sum(1 for a in attempts if a.get("first_try_success"))
        retries = sum(1 for a in attempts if int(a.get("retry_count") or 0) > 0)
        rescues = sum(1 for a in attempts if a.get("extra_rescue"))
        planned = sum(1 for a in attempts if a.get("planned_approval"))
        human = sum(1 for a in attempts if a.get("human_assisted"))
        by_template = {}
        for attempt in attempts:
            key = attempt.get("template")
            row = by_template.setdefault(key, {"attempts": 0, "autonomous_success": 0})
            row["attempts"] += 1
            row["autonomous_success"] += int(bool(attempt.get("autonomous_success")))
        return {"mode": mode,
                "attempts": len(attempts),
                "eligible_attempts": len(eligible),
                "autonomous_success": success,
                "autonomous_success_rate": (round(success / len(eligible), 6)
                                            if eligible else None),
                "first_try_success": first_try,
                "retries": retries,
                "extra_rescues": rescues,
                "planned_approvals": planned,
                "human_assisted": human,
                "timeouts": sum(1 for a in attempts if a.get("status") == "timeout"),
                "elapsed_ms": sum(int(a.get("elapsed_ms") or 0) for a in attempts),
                "tool_calls": sum(int(a.get("tool_calls") or 0) for a in attempts),
                "tokens": sum(int(a.get("tokens") or 0) for a in attempts),
                "cost": round(sum(float(a.get("cost") or 0) for a in attempts), 6),
                "model_calls": sum(int(a.get("model_calls") or 0) for a in attempts),
                "by_template": by_template,
                "budget": deepcopy(budget)}

    def run(self, workspace_id: str, actor: str, manifest_ref: str, mode: str,
            seed, budget: dict | None = None, *, assistance: str = "none",
            entries: list[str] | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(manifest_ref, str) or not manifest_ref.strip():
            raise ValidationError("manifest_ref is required")
        manifest = self._manifest(manifest_ref, actor)
        seed = 0 if seed is None else seed
        if assistance not in ("none", "human"):
            raise ValidationError("assistance must be 'none' or 'human'")
        allowed_modes = set(PROFILES) | {"matrix", "newcomer"}
        if mode not in allowed_modes:
            raise ValidationError(f"unknown eval mode {mode!r}; choose {sorted(allowed_modes)}")
        entries = list(entries or ["assistant", "workflow"])
        if any(e not in ("assistant", "workflow", "api", "external") for e in entries):
            raise ValidationError("unknown evaluation entry")
        requested_budget = deepcopy(budget or {})
        run_profiles = ["offline", "small", "medium", "strong"] if mode == "matrix" else (
            ["offline"] if mode == "newcomer" else [mode])
        run_mode = "offline" if mode == "newcomer" else mode
        all_attempts = []
        usages = []
        profile_snapshots = {}
        for profile_name in run_profiles:
            profile = PROFILES[profile_name]
            normalized = self._budget(profile, requested_budget)
            if mode == "newcomer":
                normalized["human_assistance"] = True if assistance == "human" else False
            profile_snapshots[profile_name] = {k: deepcopy(profile.get(k)) for k in
                ("label", "model_family", "model_calls_allowed", "success_probability",
                 "max_tokens", "max_cost", "max_tool_calls", "max_seconds",
                 "max_retries", "rescue_probability", "profile_digest")}
            attempts, usage = self._simulate(
                manifest, profile_name if mode == "matrix" else run_mode, seed,
                normalized, entries, "human" if assistance == "human" else "none")
            if mode == "matrix":
                for attempt in attempts:
                    attempt["matrix_profile"] = profile_name
            all_attempts.extend(attempts)
            usages.append(usage)
        if len(usages) == 1:
            total_usage = usages[0]
        else:
            total_usage = {"mode": mode, "attempts": sum(u["attempts"] for u in usages),
                           "eligible_attempts": sum(u["eligible_attempts"] for u in usages),
                           "autonomous_success": sum(u["autonomous_success"] for u in usages),
                           "first_try_success": sum(u["first_try_success"] for u in usages),
                           "retries": sum(u["retries"] for u in usages),
                           "extra_rescues": sum(u["extra_rescues"] for u in usages),
                           "planned_approvals": sum(u["planned_approvals"] for u in usages),
                           "human_assisted": sum(u["human_assisted"] for u in usages),
                           "timeouts": sum(u["timeouts"] for u in usages),
                           "elapsed_ms": sum(u["elapsed_ms"] for u in usages),
                           "tool_calls": sum(u["tool_calls"] for u in usages),
                           "tokens": sum(u["tokens"] for u in usages),
                           "cost": round(sum(u["cost"] for u in usages), 6),
                           "model_calls": sum(u["model_calls"] for u in usages),
                           "by_mode": {run_profiles[i]: usages[i] for i in range(len(usages))}}
            if total_usage["eligible_attempts"]:
                total_usage["autonomous_success_rate"] = round(
                    total_usage["autonomous_success"] / total_usage["eligible_attempts"], 6)
            else:
                total_usage["autonomous_success_rate"] = None
        run_ref = "model_eval_run_" + self._ctx.id_factory()
        record = {"source": "simulation", "release_eligible": False,
                  "id": run_ref, "run_ref": run_ref, "schema": EVAL_SCHEMA,
                  "workspace_id": workspace_id, "manifest_ref": manifest_ref,
                  "manifest_digest": manifest.get("digest"),
                  "revision": manifest.get("revision"), "mode": mode,
                  "seed": str(seed), "assistance": assistance,
                  "entries": entries, "budget_requested": requested_budget,
                  "profiles": profile_snapshots,
                  "attempts": deepcopy(all_attempts), "usage": deepcopy(total_usage),
                  "raw_digest": _digest(all_attempts),
                  "input_digest": _digest({"manifest_ref": manifest_ref,
                      "manifest_digest": manifest.get("digest"), "mode": mode,
                      "seed": str(seed), "budget": requested_budget,
                      "assistance": assistance, "entries": entries}),
                  "created_at": self._ctx.clock(), "actor": actor,
                  "first_failure_never_overwritten": True}
        self._ctx.repo.put(RUN_KIND, workspace_id, run_ref, record)
        self._ctx.audit_event(actor, workspace_id, "eval.run", run_ref,
                              {"manifest_ref": manifest_ref, "mode": mode,
                               "seed": str(seed), "attempts": len(all_attempts),
                               "raw_digest": record["raw_digest"]})
        return {"schema": EVAL_SCHEMA, "run_ref": run_ref,
                "manifest_ref": manifest_ref, "manifest_digest": manifest.get("digest"),
                "mode": mode, "seed": str(seed), "attempts": deepcopy(all_attempts),
                "usage": deepcopy(total_usage), "raw_digest": record["raw_digest"],
                "input_digest": record["input_digest"],
                "created_at": record["created_at"]}

    def get_run(self, workspace_id: str, actor: str, run_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(RUN_KIND, workspace_id, run_ref)
        if row is None:
            raise NotFoundError(f"model eval run not found: {run_ref!r}")
        return row

    def verify_run(self, workspace_id: str, actor: str, run_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self.get_run(workspace_id, actor, run_ref)
        manifest = self._manifest(row["manifest_ref"], actor)
        requested = row.get("budget_requested") or {}
        profiles = ["offline", "small", "medium", "strong"] if row["mode"] == "matrix" else (
            ["offline"] if row["mode"] == "newcomer" else [row["mode"]])
        run_mode = "offline" if row["mode"] == "newcomer" else row["mode"]
        attempts = []
        for profile_name in profiles:
            profile = PROFILES[profile_name]
            budget = self._budget(profile, requested)
            part, _usage = self._simulate(
                manifest, profile_name if row["mode"] == "matrix" else run_mode,
                row["seed"], budget,
                list(row.get("entries") or ["assistant", "workflow"]),
                row.get("assistance") or "none")
            if row["mode"] == "matrix":
                for attempt in part:
                    attempt["matrix_profile"] = profile_name
            attempts.extend(part)
        recomputed = _digest(attempts)
        return {"run_ref": run_ref, "consistent": recomputed == row.get("raw_digest"),
                "raw_digest": row.get("raw_digest"), "recomputed_digest": recomputed,
                "input_digest": row.get("input_digest"),
                "attempt_count": len(attempts)}


__all__ = ["ModelEvaluationService", "model_eval_contract", "EVAL_SCHEMA", "RUN_KIND", "PROFILES"]
