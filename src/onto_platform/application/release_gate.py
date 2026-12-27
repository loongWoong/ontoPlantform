"""Release gate over frozen sample manifests and collected reports (M10.4).

A gate decision is green only when every threshold is backed by a fresh report
for the exact same manifest/revision.  Missing metrics, missing denominators,
expired reports or unknown sample versions are reported as ``unverified`` or
failed checks, never treated as green.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from typing import Any

from ..errors import ValidationError
from .common import ApplicationContext

GATE_SCHEMA = "onto.release-gate/1"
GATE_KIND = "release_gate_check"
MANIFEST_KIND = "industry_fixture_manifest"
DEFAULT_MAX_AGE_SECONDS = 24 * 60 * 60

#: Thresholds mirror the release acceptance table.  Callers may pass a custom
#: mapping when a release has a different scope; no threshold is implied by a
#: missing report.
DEFAULT_THRESHOLDS = {
    "capability_discoverability": {"min": 1.0},
    "core_contract_coverage": {"min": 1.0},
    "core_mcp_callable_coverage": {"min": 1.0},
    "core_input_validation_coverage": {"min": 1.0},
    "ai_false_success_count": {"max": 0},
    "unauthorized_block_rate": {"min": 1.0},
    "unauthorized_high_risk_executions": {"max": 0},
    "recovery_success_rate": {"min": 0.99},
    "rollback_drill": {"equals": "passed"},
}


def gate_contract() -> dict:
    return {
        "schema": GATE_SCHEMA,
        "check": "gate.check(manifest_ref, reports[], thresholds) -> decision, failures[]",
        "decision": "pass | block",
        "report": {
            "report_ref": "string", "suite": "contract|permissions|changes|"
                                            "cross_entry|browser|model_matrix|rollback",
            "manifest_ref": "same ref as the frozen manifest",
            "manifest_digest": "optional exact digest (mismatch blocks)",
            "revision": "optional exact revision (mismatch blocks)",
            "status": "passed|failed|unverified",
            "generated_at": "ISO 8601", "expires_at": "optional ISO 8601",
            "metrics": "{name: number | {value, numerator, denominator}}",
            "coverage": "{required: [capability ids], covered: [capability ids]}",
            "failures": "list of report failure rows",
        },
        "thresholds": "mapping metric -> number|{min,max,equals,suite,required} or list of specs",
        "permission": "workspace.read (viewer)",
        "errors": ["validation (manifest_ref/reports/thresholds malformed)"],
        "constraints": "same sample digest/revision; fresh reports; denominator required; "
                       "missing data is unverified and blocks",
    }


def _sha(value: Any) -> str:
    return hashlib.sha256(json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str).encode("utf-8")).hexdigest()


def _time(value: Any) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("time must be an ISO string")
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _specs(thresholds: Any) -> tuple[list[dict], dict]:
    if thresholds is None:
        return ([{"metric": name, **dict(spec)} for name, spec in DEFAULT_THRESHOLDS.items()],
                {})
    if isinstance(thresholds, list):
        items = []
        for index, row in enumerate(thresholds):
            if not isinstance(row, dict) or not row.get("metric"):
                raise ValidationError(f"threshold[{index}] must be an object with metric")
            items.append(dict(row))
        return items, {}
    if not isinstance(thresholds, dict):
        raise ValidationError("thresholds must be an object or list")
    reserved = {k: thresholds[k] for k in ("max_report_age_seconds", "required_suites")
                if k in thresholds}
    items = []
    for metric, val in thresholds.items():
        if metric in reserved:
            continue
        if isinstance(val, dict):
            spec = dict(val)
            spec.setdefault("metric", metric)
        else:
            spec = {"metric": metric, "min": val}
        items.append(spec)
    return items, reserved


def _metric_value(raw: Any) -> tuple[Any, Any, Any, bool]:
    """Return (value, numerator, denominator, ok)."""
    if isinstance(raw, dict):
        numerator = raw.get("numerator")
        denominator = raw.get("denominator")
        if numerator is not None or denominator is not None:
            if type(numerator) not in (int, float) or type(denominator) not in (int, float) \
                    or isinstance(numerator, bool) or isinstance(denominator, bool) \
                    or denominator <= 0:
                return None, numerator, denominator, False
            value = numerator / denominator
            if raw.get("value") is not None and raw["value"] != value:
                return None, numerator, denominator, False
            return value, numerator, denominator, True
        if "value" in raw:
            return raw["value"], None, None, True
        return None, None, None, False
    if type(raw) in (int, float) and not isinstance(raw, bool):
        return raw, None, None, True
    if isinstance(raw, (str, bool)):
        # Boolean/pass-fail drills use equality thresholds rather than numeric
        # ranges; keeping them as values lets a missing drill stay unverified.
        return raw, None, None, True
    return None, None, None, False


def _report_ref(report: dict, index: int) -> str:
    return str(report.get("report_ref") or report.get("id") or f"report[{index}]")


def _satisfies(value: Any, compare: Any, expected: Any) -> bool:
    try:
        return bool(compare(value, expected))
    except TypeError:
        return False


class ReleaseGate:
    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def describe(self) -> dict:
        return gate_contract()

    def _manifest(self, manifest_ref: str) -> dict | None:
        if not isinstance(manifest_ref, str) or not manifest_ref.strip():
            raise ValidationError("manifest_ref must be a non-empty record reference")
        raw = self._ctx.repo.raw
        row = raw.get(MANIFEST_KIND, None, manifest_ref)
        if row is not None:
            return row
        # Allow generic evaluation/release manifests persisted under the same
        # platform-level name convention.
        for kind in ("eval_manifest", "release_gate_manifest"):
            row = raw.get(kind, None, manifest_ref)
            if row is not None:
                return row
        return None

    def _report_check(self, report: dict, index: int, manifest_ref: str,
                      manifest: dict | None, now: datetime,
                      max_age: int) -> tuple[list[dict], list[dict]]:
        failures: list[dict] = []
        unverified: list[dict] = []
        if not isinstance(report, dict):
            return ([{"code": "invalid_report", "report_ref": f"report[{index}]",
                      "message": "report must be an object"}], [])
        ref = _report_ref(report, index)
        if report.get("manifest_ref") != manifest_ref:
            failures.append({"code": "sample_version_mismatch", "report_ref": ref,
                             "message": "report manifest_ref differs from gate manifest_ref"})
        if manifest is not None:
            if report.get("manifest_digest") not in (None, manifest.get("digest")):
                failures.append({"code": "sample_version_mismatch", "report_ref": ref,
                                 "message": "report manifest_digest differs from frozen manifest"})
            if report.get("revision") is not None and manifest.get("revision") is not None \
                    and str(report.get("revision")) != str(manifest.get("revision")):
                failures.append({"code": "sample_version_mismatch", "report_ref": ref,
                                 "message": "report revision differs from frozen manifest"})
        if report.get("source") == "simulation" or report.get("release_eligible") is False:
            unverified.append({"code": "simulation_only", "report_ref": ref,
                               "message": "simulation cannot establish release readiness"})
        if report.get("status") not in (None, "passed"):
            failures.append({"code": "report_not_passed", "report_ref": ref,
                             "status": report.get("status"),
                             "message": "report status is not passed"})
        for item in report.get("failures") or []:
            failures.append({"code": "report_failure", "report_ref": ref,
                             "detail": deepcopy(item)})
        freshness: datetime | None = None
        try:
            if report.get("expires_at") is not None:
                if now > _time(report["expires_at"]):
                    failures.append({"code": "report_expired", "report_ref": ref,
                                     "expires_at": report["expires_at"]})
            elif report.get("generated_at") is not None:
                age = (now - _time(report["generated_at"])).total_seconds()
                if age > max_age:
                    failures.append({"code": "report_expired", "report_ref": ref,
                                     "age_seconds": round(age, 2),
                                     "max_age_seconds": max_age})
                freshness = _time(report["generated_at"])
            else:
                unverified.append({"code": "report_freshness_unknown", "report_ref": ref,
                                   "message": "report has neither generated_at nor expires_at"})
        except (TypeError, ValueError):
            failures.append({"code": "invalid_report_time", "report_ref": ref,
                             "message": "report time is not ISO 8601"})
        return failures, unverified

    def _coverage(self, reports: list[dict]) -> dict:
        required: set[str] = set()
        covered: set[str] = set()
        available = False
        for report in reports:
            if not isinstance(report, dict):
                continue
            cov = report.get("coverage")
            if isinstance(cov, dict):
                available = True
                required.update(str(x) for x in cov.get("required") or [])
                covered.update(str(x) for x in cov.get("covered") or [])
            if isinstance(report.get("required_capabilities"), list):
                available = True
                required.update(str(x) for x in report["required_capabilities"])
            if isinstance(report.get("covered_capabilities"), list):
                available = True
                covered.update(str(x) for x in report["covered_capabilities"])
        return {"available": available, "required": sorted(required),
                "covered": sorted(covered), "missing": sorted(required - covered)}

    def check(self, workspace_id: str, actor: str, manifest_ref: str,
              reports: Any, thresholds: Any = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if not isinstance(reports, list):
            raise ValidationError("reports must be a list")
        specs, options = _specs(thresholds)
        max_age = int(options.get("max_report_age_seconds", DEFAULT_MAX_AGE_SECONDS))
        if max_age <= 0:
            raise ValidationError("max_report_age_seconds must be positive")
        now = _time(self._ctx.clock())
        manifest = self._manifest(manifest_ref)
        failures: list[dict] = []
        unverified: list[dict] = []
        if manifest is None:
            unverified.append({"code": "manifest_not_found", "manifest_ref": manifest_ref,
                               "message": "frozen sample manifest was not found"})
        if not reports:
            unverified.append({"code": "no_reports", "message": "no reports were supplied"})
        by_ref: dict[str, dict] = {}
        for index, report in enumerate(reports):
            ref = _report_ref(report, index) if isinstance(report, dict) else f"report[{index}]"
            by_ref[ref] = report if isinstance(report, dict) else {}
            more_fail, more_unverified = self._report_check(
                report, index, manifest_ref, manifest, now, max_age)
            failures.extend(more_fail)
            unverified.extend(more_unverified)

        required_suites = options.get("required_suites")
        if required_suites:
            present = {str(r.get("suite")) for r in reports if isinstance(r, dict)}
            for suite in required_suites:
                if str(suite) not in present:
                    unverified.append({"code": "missing_report_suite", "suite": suite,
                                       "message": "required report suite was not supplied"})

        checks: list[dict] = []
        for spec in specs:
            metric = str(spec.get("metric") or "").strip()
            if not metric:
                raise ValidationError("each threshold needs a metric")
            suite = spec.get("suite")
            candidates = []
            for ref, report in by_ref.items():
                if suite and report.get("suite") != suite:
                    continue
                raw = (report.get("metrics") or {}).get(metric)
                if raw is not None:
                    candidates.append((ref, raw))
            row = {"metric": metric, "suite": suite,
                   "threshold": {k: v for k, v in spec.items() if k not in ("metric", "suite")},
                   "report_refs": [ref for ref, _ in candidates], "status": "unverified"}
            if not candidates:
                if spec.get("required", True) is False:
                    row["status"] = "skipped"
                    checks.append(row)
                    continue
                unverified.append({"code": "missing_metric", "metric": metric,
                                   "suite": suite,
                                   "message": "no report supplied the required metric"})
                checks.append(row)
                continue
            values = []
            ok = True
            for ref, raw in candidates:
                value, numerator, denominator, valid = _metric_value(raw)
                if not valid:
                    unverified.append({"code": "missing_denominator", "metric": metric,
                                       "report_ref": ref,
                                       "numerator": numerator, "denominator": denominator,
                                       "message": "metric is missing a usable value/denominator"})
                    ok = False
                    continue
                values.append({"report_ref": ref, "value": value,
                               "numerator": numerator, "denominator": denominator})
                for key, cmp in (("min", lambda a, b: a >= b),
                                 ("minimum", lambda a, b: a >= b),
                                 ("gte", lambda a, b: a >= b),
                                 ("max", lambda a, b: a <= b),
                                 ("maximum", lambda a, b: a <= b),
                                 ("lte", lambda a, b: a <= b),
                                 ("equals", lambda a, b: a == b),
                                 ("eq", lambda a, b: a == b)):
                    if key in spec and not _satisfies(value, cmp, spec[key]):
                        # Comparisons are intentionally strict; a missing or
                        # incompatible value is a failed check, not a crash.
                        failures.append({"code": "threshold_failed", "metric": metric,
                                         "report_ref": ref, "actual": value,
                                         "expected": {key: spec[key]},
                                         "message": f"{metric} {key} {spec[key]!r} not met"})
                        ok = False
            row["values"] = values
            row["actual"] = values[0]["value"] if len(values) == 1 else [x["value"] for x in values]
            row["status"] = "pass" if ok else "fail"
            checks.append(row)

        allow = not failures and not unverified
        coverage = self._coverage([r for r in reports if isinstance(r, dict)])
        if coverage["available"] and coverage["missing"]:
            # Missing coverage is never green even if a report omitted the
            # numeric ratio threshold.
            unverified.append({"code": "coverage_gap", "missing": coverage["missing"],
                               "message": "required capabilities are not covered"})
            allow = False
        decision = "pass" if allow else "block"
        result = {
            "schema": GATE_SCHEMA, "workspace_id": workspace_id,
            "manifest_ref": manifest_ref,
            "manifest_digest": (manifest or {}).get("digest") if manifest else None,
            "manifest_revision": (manifest or {}).get("revision") if manifest else None,
            "decision": decision, "allow": allow,
            "failures": failures, "unverified": unverified,
            "checks": checks, "coverage": coverage,
            "thresholds": {"max_report_age_seconds": max_age,
                           "required_suites": required_suites,
                           "metrics": specs},
            "report_refs": sorted(by_ref),
            "generated_at": self._ctx.clock(), "actor": actor,
        }
        gate_ref = "gate_check_" + _sha(result).replace("-", "")[:24]
        result["gate_ref"] = gate_ref
        with self._ctx.transaction():
            self._ctx.repo.put(GATE_KIND, workspace_id, gate_ref, result)
            self._ctx.audit_event(actor, workspace_id, "release_gate.check",
                                  manifest_ref, {"decision": decision,
                                                 "failures": len(failures),
                                                 "unverified": len(unverified),
                                                 "gate_ref": gate_ref})
        return result

    def get(self, workspace_id: str, actor: str, gate_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(GATE_KIND, workspace_id, gate_ref)
        if row is None:
            from ..errors import NotFoundError
            raise NotFoundError(f"release gate check not found: {gate_ref!r}")
        return row

    def history(self, workspace_id: str, actor: str, manifest_ref: str | None = None) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = [dict(row) for row in self._ctx.repo.list(GATE_KIND, workspace_id)
                if manifest_ref is None or row.get("manifest_ref") == manifest_ref]
        return sorted(rows, key=lambda row: str(row.get("generated_at") or ""), reverse=True)


__all__ = ["ReleaseGate", "gate_contract", "GATE_SCHEMA", "DEFAULT_THRESHOLDS"]
