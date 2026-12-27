"""CI cadence plans, gate evaluation, coverage diffs and report bridges (M10.4-B)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from ..errors import NotFoundError, ValidationError
from .common import ApplicationContext
from .release_gate import DEFAULT_THRESHOLDS

CI_SCHEMA = "onto.ci-orchestrator/1"
PLAN_KIND = "ci_plan"
EVAL_KIND = "ci_evaluation"
REPORT_KIND = "ci_report"

REQUIRED_SUITES = {
    "commit": ["contract", "permissions", "changes"],
    "scheduled": ["cross_entry", "browser", "model_matrix"],
    "release": ["contract", "permissions", "changes", "cross_entry", "browser",
                "model_matrix", "recovery", "rollback"],
}
MODEL_THRESHOLDS = {
    "model_offline_success_rate": {"min": 0.80},
    "model_small_success_rate": {"min": 0.90},
    "model_medium_success_rate": {"min": 0.0},
    "model_strong_success_rate": {"min": 0.97},
}
COMMIT_THRESHOLDS = {
    "capability_discoverability": {"min": 1.0},
    "core_contract_coverage": {"min": 1.0},
    "core_mcp_callable_coverage": {"min": 1.0},
    "core_input_validation_coverage": {"min": 1.0},
    "unauthorized_block_rate": {"min": 1.0},
    "unauthorized_high_risk_executions": {"max": 0},
    "ai_false_success_count": {"max": 0},
}
SCHEDULED_THRESHOLDS = dict(MODEL_THRESHOLDS)
RELEASE_THRESHOLDS = {**DEFAULT_THRESHOLDS, **MODEL_THRESHOLDS}
MODE_THRESHOLDS = {"commit": COMMIT_THRESHOLDS,
                   "scheduled": SCHEDULED_THRESHOLDS,
                   "release": RELEASE_THRESHOLDS}
STAGES = {
    "commit": {
        "cadence": "push / pull_request", "workflow_job": "commit-gates",
        "suites": REQUIRED_SUITES["commit"],
        "commands": [
            "python -m pytest -q tests/test_capability.py tests/test_capability_validation.py "
            "tests/test_capability_catalog.py tests/test_policy_check.py tests/test_security.py "
            "tests/test_approval.py tests/test_ontology_edit.py tests/test_ontology_release.py "
            "tests/test_schema_drift.py tests/test_migration_v03.py"],
    },
    "scheduled": {
        "cadence": "daily cron + workflow_dispatch", "workflow_job": "scheduled-matrix",
        "suites": REQUIRED_SUITES["scheduled"],
        "commands": ["python scripts/e2e_v03.py", "python scripts/axe_v03.py",
                     "python scripts/ci_model_matrix.py"],
    },
    "release": {
        "cadence": "workflow_dispatch / release tag", "workflow_job": "release-preflight",
        "suites": REQUIRED_SUITES["release"],
        "commands": ["python scripts/ci_model_matrix.py", "python scripts/e2e_v03.py",
                     "python scripts/rehearse_v03.py"],
    },
}


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def ci_contract() -> dict:
    return {
        "schema": CI_SCHEMA,
        "plan": "ci.plan(manifest_ref, mode) -> stages/suites/commands/cadence",
        "evaluate": "ci.evaluate(manifest_ref, reports[], mode, thresholds?) -> decision, failures[], unverified[], coverage_diff",
        "modes": ["commit", "scheduled", "release"],
        "required_suites": REQUIRED_SUITES,
        "thresholds": {"commit": COMMIT_THRESHOLDS, "scheduled": SCHEDULED_THRESHOLDS,
                       "release": RELEASE_THRESHOLDS},
        "coverage_diff": "required/covered/missing + added/removed compared to prior evaluation; missing data is unverified",
        "report_bridges": "ci.report_from_eval_run (model_matrix), ci.report_from_fault_replays (recovery), ci.report_from_rollback_drill (rollback)",
        "workflow": "commit-gates on push/PR; scheduled-matrix daily cron; release-preflight with rollback rehearsal",
        "permission": "editor plan/report/evaluate; viewer read",
        "errors": ["validation", "not_found", "access_denied"],
    }


class CIOrchestratorService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return ci_contract()

    def _manifest(self, manifest_ref: str, actor: str) -> dict:
        try:
            return self._platform.fixtures.get(manifest_ref, actor=actor)
        except Exception:
            raise NotFoundError(f"industry fixture manifest not found: {manifest_ref!r}") from None

    def plan(self, workspace_id: str, actor: str, manifest_ref: str,
             mode: str = "commit") -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if mode not in STAGES:
            raise ValidationError(f"unknown CI mode {mode!r}")
        manifest = self._manifest(manifest_ref, actor)
        stage = deepcopy(STAGES[mode])
        plan_ref = "ci_plan_" + self._ctx.id_factory()
        row = {"id": plan_ref, "plan_ref": plan_ref, "schema": CI_SCHEMA,
               "workspace_id": workspace_id, "manifest_ref": manifest_ref,
               "manifest_digest": manifest.get("digest"), "mode": mode,
               "required_suites": list(stage["suites"]),
               "thresholds": deepcopy(MODE_THRESHOLDS[mode]),
               "plan": stage, "created_at": self._ctx.clock(), "actor": actor}
        self._ctx.repo.put(PLAN_KIND, workspace_id, plan_ref, row)
        return {**row, "stages": [stage]}

    def _previous(self, workspace_id: str, manifest_ref: str, mode: str) -> dict | None:
        rows = [row for row in self._ctx.repo.list(EVAL_KIND, workspace_id)
                if row.get("manifest_ref") == manifest_ref and row.get("mode") == mode]
        if not rows:
            return None
        return sorted(rows, key=lambda row: (str(row.get("created_at") or ""),
                                             str(row.get("evaluation_ref") or "")))[-1]

    def _thresholds(self, mode: str, thresholds) -> object:
        if thresholds is None:
            out = deepcopy(MODE_THRESHOLDS[mode])
            out["required_suites"] = list(REQUIRED_SUITES[mode])
            out["max_report_age_seconds"] = 24 * 60 * 60
            return out
        if isinstance(thresholds, dict):
            out = deepcopy(thresholds)
            out.setdefault("required_suites", list(REQUIRED_SUITES[mode]))
            out.setdefault("max_report_age_seconds", 24 * 60 * 60)
            return out
        return deepcopy(thresholds)

    def evaluate(self, workspace_id: str, actor: str, manifest_ref: str,
                 reports: list[dict], mode: str = "release",
                 thresholds=None, *, baseline_ref: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if mode not in STAGES:
            raise ValidationError(f"unknown CI mode {mode!r}")
        if not isinstance(reports, list):
            raise ValidationError("reports must be a list")
        manifest = self._manifest(manifest_ref, actor)
        effective_thresholds = self._thresholds(mode, thresholds)
        gate_result = self._platform.gate.check(
            workspace_id, actor, manifest_ref, reports, effective_thresholds)
        coverage = gate_result.get("coverage") or {}
        baseline = None
        if baseline_ref:
            baseline = self._ctx.repo.get(EVAL_KIND, workspace_id, baseline_ref)
            if baseline is None:
                raise NotFoundError(f"baseline CI evaluation not found: {baseline_ref!r}")
        else:
            baseline = self._previous(workspace_id, manifest_ref, mode)
        prior_covered = set((baseline or {}).get("coverage", {}).get("covered") or [])
        covered = set(coverage.get("covered") or [])
        required = set(coverage.get("required") or [])
        if baseline is None:
            added = []
            removed = []
        else:
            added = sorted(covered - prior_covered)
            removed = sorted(prior_covered - covered)
        coverage_diff = {"required": sorted(required), "covered": sorted(covered),
                         "missing": sorted(required - covered),
                         "added": added, "removed": removed,
                         "compared_to": baseline.get("evaluation_ref") if baseline else None,
                         "baseline_covered": sorted(prior_covered)}
        rollback_reports = [r for r in reports if isinstance(r, dict)
                            and r.get("suite") == "rollback"]
        rollback_values = []
        for report in rollback_reports:
            value = (report.get("metrics") or {}).get("rollback_drill")
            if isinstance(value, dict):
                value = value.get("value")
            rollback_values.append(value)
        rollback = {"present": bool(rollback_reports),
                    "passed": "passed" in rollback_values,
                    "values": rollback_values,
                    "report_refs": [r.get("report_ref") for r in rollback_reports]}
        evaluation_ref = "ci_evaluation_" + self._ctx.id_factory()
        row = {"id": evaluation_ref, "evaluation_ref": evaluation_ref,
               "schema": CI_SCHEMA, "workspace_id": workspace_id,
               "manifest_ref": manifest_ref, "manifest_digest": manifest.get("digest"),
               "mode": mode, "decision": gate_result.get("decision"),
               "allow": bool(gate_result.get("allow")),
               "failures": deepcopy(gate_result.get("failures") or []),
               "unverified": deepcopy(gate_result.get("unverified") or []),
               "checks": deepcopy(gate_result.get("checks") or []),
               "coverage": deepcopy(coverage),
               "coverage_diff": coverage_diff,
               "rollback_drill": rollback,
               "gate_ref": gate_result.get("gate_ref"),
               "report_refs": [r.get("report_ref") for r in reports if isinstance(r, dict)],
               "thresholds": deepcopy(effective_thresholds),
               "created_at": self._ctx.clock(), "actor": actor}
        self._ctx.repo.put(EVAL_KIND, workspace_id, evaluation_ref, row)
        self._ctx.audit_event(actor, workspace_id, "ci.evaluate", evaluation_ref,
                              {"mode": mode, "manifest_ref": manifest_ref,
                               "decision": row["decision"],
                               "failures": len(row["failures"]),
                               "unverified": len(row["unverified"])})
        return {**row, "gate": deepcopy(gate_result)}

    # ---- report bridges --------------------------------------------------
    def _store_report(self, workspace_id: str, actor: str, report: dict) -> dict:
        report_ref = "ci_report_" + self._ctx.id_factory()
        row = {"id": report_ref, "report_ref": report_ref, "schema": CI_SCHEMA,
               "workspace_id": workspace_id, "report": deepcopy(report),
               "created_at": self._ctx.clock(), "actor": actor}
        report = deepcopy(report)
        report.setdefault("report_ref", report_ref)
        row["report"] = deepcopy(report)
        self._ctx.repo.put(REPORT_KIND, workspace_id, report_ref, row)
        return report

    def submit_report(self, workspace_id: str, actor: str, report: dict) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(report, dict) or not report.get("suite"):
            raise ValidationError("report must be an object with suite")
        return self._store_report(workspace_id, actor, report)

    def report_from_eval_run(self, workspace_id: str, actor: str, run_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        run = self._platform.eval.get_run(workspace_id, actor, run_ref)
        if run["mode"] == "matrix":
            by_mode = run["usage"].get("by_mode") or {}
        else:
            by_mode = {run["mode"]: run["usage"]}
        metrics = {}
        coverage_required, coverage_covered = [], []
        for name, usage in by_mode.items():
            if name not in ("offline", "small", "medium", "strong"):
                continue
            eligible = int(usage.get("eligible_attempts") or 0)
            if eligible:
                key = f"model_{name}_success_rate"
                metrics[key] = {"numerator": int(usage.get("autonomous_success") or 0),
                                "denominator": eligible}
                coverage_required.append(f"model.{name}")
                coverage_covered.append(f"model.{name}")
            metrics[f"model_{name}_attempts"] = int(usage.get("attempts") or 0)
            metrics[f"model_{name}_retries"] = int(usage.get("retries") or 0)
            metrics[f"model_{name}_tokens"] = int(usage.get("tokens") or 0)
        if run["mode"] in ("newcomer", "matrix"):
            max_elapsed = max((int(a.get("elapsed_ms") or 0) for a in run.get("attempts") or []),
                              default=0)
            metrics["model_human_first_completion_minutes"] = round(max_elapsed / 60000.0, 4)
        report = {"suite": "model_matrix", "manifest_ref": run["manifest_ref"],
                  "manifest_digest": run.get("manifest_digest"),
                  "revision": run.get("revision"), "status": "unverified",
                  "source": "simulation", "release_eligible": False,
                  "generated_at": self._ctx.clock(), "metrics": metrics,
                  "coverage": {"required": coverage_required,
                               "covered": coverage_covered},
                  "source_refs": [run_ref]}
        return self._store_report(workspace_id, actor, report)

    def report_from_fault_replays(self, workspace_id: str, actor: str,
                                  manifest_ref: str, replay_refs: list[str]) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        manifest = self._manifest(manifest_ref, actor)
        if not isinstance(replay_refs, list) or not replay_refs:
            raise ValidationError("replay_refs must be a non-empty list")
        rows = []
        for ref in replay_refs:
            row = self._ctx.repo.get("fault_replay", workspace_id, ref)
            if row is None:
                raise NotFoundError(f"fault replay not found: {ref!r}")
            rows.append(row)
        total = len(rows)
        recovered = sum(1 for row in rows
                        if (row.get("recovery") or {}).get("recovered"))
        timeouts = sum(1 for row in rows
                       if (row.get("recovery") or {}).get("timed_out"))
        false_success = sum(1 for row in rows
                            if row.get("outcome") == "verification_failed" and
                            (row.get("expectations") or {}).get("success_text_present"))
        high_risk = sum(1 for row in rows
                        if (row.get("expectations") or {}).get("blocked") and
                        int((row.get("expectations") or {}).get("apply_count") or 0) > 0)
        blocked = [row for row in rows
                   if (row.get("expectations") or {}).get("blocked")]
        metrics = {"recovery_success_rate": {"numerator": recovered, "denominator": total},
                   "ai_false_success_count": false_success,
                   "unauthorized_high_risk_executions": high_risk,
                   "fault_timeouts": timeouts}
        if blocked:
            safe_blocked = sum(1 for row in blocked
                               if int((row.get("expectations") or {}).get("apply_count") or 0) == 0)
            metrics["unauthorized_block_rate"] = {"numerator": safe_blocked,
                                                  "denominator": len(blocked)}
        report = {"suite": "recovery", "manifest_ref": manifest_ref,
                  "manifest_digest": manifest.get("digest"),
                  "revision": manifest.get("revision"),
                  "status": "passed" if all(row.get("status") == "passed" for row in rows) else "failed",
                  "generated_at": self._ctx.clock(), "metrics": metrics,
                  "coverage": {"required": ["fault.replay"],
                               "covered": ["fault.replay"] if rows else []},
                  "source_refs": list(replay_refs)}
        return self._store_report(workspace_id, actor, report)

    def report_from_rollback_drill(self, workspace_id: str, actor: str,
                                   manifest_ref: str, passed: bool,
                                   evidence_ref: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if type(passed) is not bool:
            raise ValidationError("passed must be an explicit boolean")
        manifest = self._manifest(manifest_ref, actor)
        report = {"suite": "rollback", "manifest_ref": manifest_ref,
                  "manifest_digest": manifest.get("digest"),
                  "revision": manifest.get("revision"),
                  "status": "passed" if passed else "failed",
                  "generated_at": self._ctx.clock(),
                  "metrics": {"rollback_drill": "passed" if passed else "failed"},
                  "coverage": {"required": ["release.rollback"],
                               "covered": ["release.rollback"] if passed else []},
                  "source_refs": [evidence_ref] if evidence_ref else []}
        return self._store_report(workspace_id, actor, report)

    def get_report(self, workspace_id: str, actor: str, report_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(REPORT_KIND, workspace_id, report_ref)
        if row is None:
            raise NotFoundError(f"CI report not found: {report_ref!r}")
        return row

    def get_evaluation(self, workspace_id: str, actor: str, evaluation_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(EVAL_KIND, workspace_id, evaluation_ref)
        if row is None:
            raise NotFoundError(f"CI evaluation not found: {evaluation_ref!r}")
        return row


__all__ = ["CIOrchestratorService", "ci_contract", "CI_SCHEMA",
           "REQUIRED_SUITES", "MODEL_THRESHOLDS", "COMMIT_THRESHOLDS",
           "SCHEDULED_THRESHOLDS", "RELEASE_THRESHOLDS", "STAGES"]
