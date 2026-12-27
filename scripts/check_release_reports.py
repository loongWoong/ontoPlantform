"""Fail closed on missing, simulated or incomplete trusted CI evidence."""
import argparse
import json
from pathlib import Path

from onto_platform.application.ci_orchestrator import MODEL_THRESHOLDS, REQUIRED_SUITES
from onto_platform.application.industry_fixtures import FIXTURES
from onto_platform.bootstrap import build_platform, PlatformConfig


def check(platform, bundle, revision):
    if not revision or bundle.get("commit") != revision:
        raise ValueError("release evidence does not match this commit")
    decisions = {}
    for key, fixture in FIXTURES.items():
        manifest = platform.fixtures.freeze(key, fixture["oracle_ref"], fixture["revision"])
        digest = platform.fixtures.get(manifest)["digest"]
        reports = bundle["reports"][key]
        if sorted(r["suite"] for r in reports) != sorted(REQUIRED_SUITES["release"]):
            raise ValueError(f"{key}: expected one report per release suite")
        if len({r["report_ref"] for r in reports}) != len(reports):
            raise ValueError("duplicate report reference")
        for report in reports:
            if (report.get("manifest_digest") != digest or report.get("status") != "passed"
                    or not report.get("generated_at") or not report.get("source_refs")):
                raise ValueError(f"{key}: missing or invalid report evidence")
            if report["suite"] == "model_matrix":
                if report.get("source") != "live":
                    raise ValueError("release requires live model reports")
                for metric in MODEL_THRESHOLDS:
                    value = report["metrics"][metric]
                    n, d = value["numerator"], value["denominator"]
                    if (type(n) is not int or type(d) is not int or not 0 <= n <= d
                            or d == 0 or set(value) != {"numerator", "denominator"}):
                        raise ValueError("invalid model attempt counts")
        wid = platform.workspaces.create("Release " + key, actor="admin")["id"]
        result = platform.ci.evaluate(wid, "admin", manifest, reports, "release")
        decisions[key] = {k: result[k] for k in ("allow", "failures", "unverified")}
    return decisions


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", required=True)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    if not args.bundle.is_file():
        parser.error("missing release report bundle; simulation is not release evidence")
    platform = build_platform(PlatformConfig(store="memory"))
    try:
        decisions = check(platform, json.loads(args.bundle.read_text()), args.commit)
        print(json.dumps(decisions, ensure_ascii=False, indent=2))
        if not decisions or not all(row["allow"] for row in decisions.values()):
            raise SystemExit(1)
    finally:
        platform.close()
