"""Run real, reproducible object selection and query checks on isolated fixtures."""
import argparse
import json
from pathlib import Path
from urllib.request import Request, urlopen

from onto_platform.application.industry_fixtures import FIXTURES
from onto_platform.bootstrap import PlatformConfig, build_platform


def choose(model, prompt, choices):
    request = Request("http://127.0.0.1:11434/api/generate", data=json.dumps({
        "model": model, "stream": False, "prompt": prompt,
        "format": {"type": "object", "properties": {
            "object_type": {"type": "string", "enum": choices}}, "required": ["object_type"]},
        "options": {"temperature": 0, "seed": 42, "num_predict": 64}
    }).encode(), headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=90) as response:
        result = json.load(response)
    return json.loads(result["response"])["object_type"], result.get("eval_count")


def verify(platform, model=None, replay=None):
    attempts = []
    for key, fixture in sorted(FIXTURES.items()):
        wid = platform.fixtures.seed(key)["workspace_id"]
        catalog = {obj["name"]: obj["description"] for obj in fixture["ontology"]["objects"]}
        for target, description in catalog.items():
            prompt = f"从{catalog}选择与「{description}」对应的类型，仅返回含object_type的JSON。"
            attempt = {"dataset": key, "revision": fixture["revision"], "prompt": prompt,
                       "expected": target, "ok": False}
            attempts.append(attempt)
            try:
                if replay is not None:
                    saved = replay["attempts"][len(attempts)-1]
                    if any(saved[k] != attempt[k] for k in ("dataset", "revision", "prompt")):
                        raise ValueError("fixture or prompt changed")
                    selected = saved["selected"]
                elif model:
                    selected, attempt["output_tokens"] = choose(model, prompt, list(catalog))
                else:
                    selected = target  # manual selection, no model
                attempt["selected"] = selected
                if selected not in catalog:
                    raise ValueError("invalid selection")
                plan = platform.task_templates.plan(wid, "admin", "query_objects",
                                                     {"object_type": selected})
                task_id = f"check-{target}"
                task = platform.task_templates.instantiate(wid, "admin", plan["plan_ref"], task_id)
                for _ in plan["steps"]:
                    task = platform.task_workflow.resume(wid, "admin", task_id, task["checkpoint_version"])
                    if task.get("error"):
                        raise ValueError(task["error"])
                actual = platform.task_workflow.get(wid, "admin", task_id)["results"]["verify_result"]
                expected = sum(row["type"] == target for row in fixture["records"])
                attempt.update(count=actual["count"], expected_count=expected,
                               ok=task["status"] == "succeeded" and actual["count"] == expected
                               and actual["object_type"] == target and bool(actual["result_digest"]))
            except Exception as exc:
                attempt["error"] = str(exc)
    return {"suite": "object_query_smoke", "model": model,
            "source": "replay" if replay is not None else "live" if model else "offline",
            "attempts": attempts, "passed": sum(a["ok"] for a in attempts),
            "total": len(attempts), "release_eligible": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--model")
    mode.add_argument("--replay", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    platform = build_platform(PlatformConfig(store="memory"))
    try:
        report = verify(platform, args.model, json.loads(args.replay.read_text()) if args.replay else None)
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        print(report["source"], report["passed"], "/", report["total"])
        if not report["total"] or report["total"] != report["passed"]:
            raise SystemExit(1)
    finally:
        platform.close()
