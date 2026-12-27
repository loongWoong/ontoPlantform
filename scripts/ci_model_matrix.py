#!/usr/bin/env python3
"""Run the frozen-profile model matrix used by scheduled CI (M10.4-B).

This is a deterministic, offline smoke matrix.  It exits non-zero only when
an evaluation run cannot be produced; the simulated output is never valid release evidence.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from onto_platform.bootstrap import PlatformConfig, build_platform  # noqa: E402
from onto_platform.application.industry_fixtures import FIXTURES  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=str(ROOT / "docs" / "ci-model-matrix.json"))
    args = parser.parse_args()
    platform = build_platform(PlatformConfig(store="memory"))
    try:
        workspace = platform.workspaces.create("CI模型矩阵", actor="admin")
        wid = workspace["id"]
        runs = []
        for key in sorted(FIXTURES):
            fixture = FIXTURES[key]
            manifest = platform.fixtures.freeze(
                key, fixture["oracle_ref"], fixture["revision"])
            result = platform.eval.run(wid, "admin", manifest, "matrix", 42,
                                       {"repeats": 1})
            if not result.get("attempts"):
                raise RuntimeError(f"model matrix produced no attempts for {key}")
            if result["usage"]["by_mode"]["offline"]["model_calls"] != 0:
                raise RuntimeError(f"offline group called a model for {key}")
            runs.append({"dataset_ref": key, "manifest_ref": manifest,
                         "run_ref": result["run_ref"],
                         "usage": result["usage"]})
        payload = {"source": "simulation", "release_eligible": False, "schema": "onto.ci-model-matrix/1", "runs": runs,
                   "python": sys.version.split()[0]}
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({"ok": True, "runs": len(runs),
                          "output": str(output)}, ensure_ascii=False))
        return 0
    finally:
        platform.close()


if __name__ == "__main__":
    raise SystemExit(main())
