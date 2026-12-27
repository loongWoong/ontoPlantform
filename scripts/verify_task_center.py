"""Run the production console against an isolated server and three fixture users.

Run npm ci and npm run build in frontend first. Chrome is used by default.
For bundled Chromium, run npx playwright install chromium in frontend and use
CHROME_CHANNEL=bundled. No production credentials or workspace is used.
"""
from pathlib import Path
import json
import os
import secrets
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT.parent / "ontoRK/src"), str(ROOT)]
from conftest import http_server, make_platform, seed_workspace
from onto_platform.application.security import context as auth_context


def main():
    os.environ["ONTO_SESSION_SECRET"] = secrets.token_urlsafe(36)
    os.environ["ONTO_API_TOKEN"] = secrets.token_urlsafe(36)
    p = make_platform()
    wid = seed_workspace(p)
    empty = p.workspaces.create("建模演练", actor="admin")["id"]
    for name in ("reviewer", "helper"):
        p.workspaces.add_member(wid, name, "editor", "admin")
    p.releases.cut(wid, "admin", "浏览器验收版")
    from test_task_zero_etl import setup_path
    virtual, _, _ = setup_path(p, params={"minimum": "balance__gte"})
    args = {"virtual": virtual, "wid": wid, "empty": empty, "users": {}, "scenario": os.environ.get("SCENARIO", "all")}
    for user in ("admin", "reviewer", "helper"):
        auth_context.clear()
        p.identity_directory.upsert_user(user, display_name=user)
        args["users"][user] = p.identity.sessions.issue(user)
    auth_context.clear()
    server = http_server.__wrapped__(p, wid)
    args["base"], _ = next(server)
    try:
        args["out"] = os.environ.get("ONTO_BROWSER_OUTPUT") or tempfile.mkdtemp(prefix="onto-ui-")
        Path(args["out"]).mkdir(exist_ok=True, parents=True)
        print("Browser artifacts", args["out"], flush=True)
        subprocess.run(["node", str(ROOT / "tests/manual/task_center.cjs")], cwd=ROOT,
                       input=json.dumps(args), text=True, check=True, timeout=280)
        report = {"scenario": args["scenario"], "environment": "isolated", "scripted": True,
                  "browser": os.environ.get("CHROME_CHANNEL", "chrome"), "participants": 0,
                  "catalog_widths": [1440, 1024, 820, 768, 390, 320]}
        if args["scenario"] in ("all", "practice"):
            practice = p.task_guide.get_practice(wid, "admin")["first"]
            assert practice["status"] == "completed" and not practice["empty_result"]
            assert practice["help_count"] == practice["wrong_answers"] == 1
            assert "INCORRECT-ANSWER" not in str(p.ctx.repo.list("query_practice", wid))
            report["practice"] = {"result": "verified", "hints": 1, "corrections": 1, "reloads": 2}
        if args["scenario"] in ("all", "virtual"):
            p.ctx.require("admin", virtual, "editor")
            saved, = p.ctx.repo.list("saved_query", virtual)
            assert saved["paths"][0]["kind"] == "virtual"
            assert saved["paths"][0]["params"] == {"minimum": 10}
            assert saved["result"]["rows"][0]["object"]["properties"]["balance"] == 80
            assert saved["result"]["total"] == 2
            report["virtual"] = {"source": "virtual", "minimum": 10, "first_balance": 80, "total": 2}
            print("Confirmed persisted virtual path, priority, parameters and result")
        if args["scenario"] == "all":
            p.ctx.require("admin", wid, "editor")
            runs = p.ctx.repo.list("task_run", wid)
            verified = {r["template_id"] for r in runs if r["status"] == "succeeded"}
            model = p.ontologies.get(empty, "admin")
            assert model["lifecycle"] == "validated" and model["objects"]["Device"]["identity"] == ["code"]
            assert model["relations"]["locatedAt"]["cardinality"] == "many-to-one"
            verified.add("create_ontology")
            p.ctx.require("admin", wid, "editor")
            from onto_platform.application.task_contract import KINDS
            assert verified == set(KINDS), verified
            executions = p.ctx.repo.list("action_execution", wid)
            assert len(executions) == 2 and all(r["status"] == "succeeded" for r in executions)
            assert p.ctx.gateway_for(wid).get_object("Vehicle/V001")["properties"]["balance"] == 120
            assert len(p.ctx.repo.list("saved_query", wid)) == 1
            assert len(p.ctx.repo.list("deployment_task", wid)) == 1
            assert p.ctx.repo.list("mapping_validation_report", wid)[-1]["coverage"]["full_scope"]
            assert p.ctx.repo.list("task_handoff", wid)[0]["status"] == "revoked"
            report.update(verified=sorted(verified), action_calls=2, final_balance=120, saved_queries=1,
                          deployments=1, mapping_checked="full_scope", delegation="revoked")
        out = Path(args["out"])
        audits = json.loads((out / "accessibility.json").read_text(encoding="utf-8"))
        assert audits and not any(a["issues"] for a in audits)
        report["axe_checks"] = [a["label"] for a in audits]
        (out / "acceptance.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report))
    finally:
        next(server, None)
        p.close()


if __name__ == "__main__":
    main()

