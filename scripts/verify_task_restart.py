"""Process-exit fault injection across all guided checkpoints, on temporary SQLite files.

For each case a disposable Python subprocess exits without cleanup at the claim
or commit boundary. A fresh platform opens the files, reconciles the checkpoint,
and continues under the original actor. No real releases or external calls.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.verify_task_matrix import scenario, seed_workspace, verify_business, TEMPLATES
from test_business_actions import DeductHandler
from test_task_guide import begin
from onto_platform.bootstrap import PlatformConfig, build_platform
from onto_platform.application.task_recovery import EXTERNAL
from onto_platform.application.security import context
from onto_platform.errors import ConcurrencyConflictError

TABLES = ("action_approval","action_execution","action_intent","action_preview","deployment_task",
          "mapping_draft","mapping_validation_report","ontology","page_plan_draft","rule","saved_query",
          "source_snapshot","task_run","view_artifact","view_compile_attempt")
EXIT = 73


def open_store(root, wid=None):
    context.clear()
    p = build_platform(PlatformConfig(store="sqlite", db_path=str(root/"store.sqlite"),
        runtime_data_dir=str(root/"runtime"), code_dir=str(root/"code")))
    if wid:
        p.action.register_handler("adjust", DeductHandler(p,wid))
    return p


def read(p,w):
    return p.task_workflow.get(w,"admin","guided")


def step_args(p,w,run):
    step = next(s for s in run["steps"] if s["status"] != "succeeded")
    assert step["status"] in ("ready","waiting_approval"), (step["id"],run["status"],step.get("error"))
    patch = {}
    if step["requires_approval"]:
        patch["approve_step"] = step["id"]
        if run["template_id"] in ("execute_action","diagnose_repair"):
            pending = p.task_guide.list_reviews(w,"reviewer")["items"]
            if pending:
                request, = pending
                p.action.approve(w,"reviewer",request["approval_ref"],True)
    return w,"admin","guided",run["checkpoint_version"],patch


def advance(p,w,run):
    response = p.task_workflow.resume(*step_args(p,w,run))
    assert not response.get("error"),response.get("error")
    return read(p,w)


def complete(p,w,run):
    for _ in run["steps"]:
        if run["status"] == "succeeded":
            break
        run = advance(p,w,run)
    assert run["status"]=="succeeded"
    proof = verify_business(p,w,"guided",run["template_id"],run["inputs"])
    return {"proof":proof,"records":{t:n for t in TABLES if (n:=len(p.ctx.repo.list(t,w)))}}


def child():
    root = Path.cwd()
    template, sid, boundary = json.loads(sys.stdin.read())
    with closing(open_store(root)) as p:
        w, inputs = scenario(p,seed_workspace(p),template)
        run = begin(p,w,template,inputs)
        for step in run["steps"]:
            if step["id"] == sid:
                args = step_args(p,w,run)
                def interrupt(*_,**__):
                    (root/"interrupted.json").write_text(json.dumps({
                        "workspace":w,"previous":run["checkpoint_version"],"step":sid}),encoding="utf-8")
                    os._exit(EXIT)
                setattr(p.task_workflow,"_execute_step" if boundary=="claimed" else "_complete",interrupt)
                p.task_workflow.resume(*args)
                raise AssertionError("interruption point not reached")
            run = advance(p,w,run)
    raise AssertionError("missing step")


def verify_one(template,sid,boundary,baseline):
    with TemporaryDirectory(prefix="onto-restart-") as name:
        root = Path(name)
        proc = subprocess.run([sys.executable,str(Path(__file__).resolve()),"--child"],
            input=json.dumps([template,sid,boundary]), text=True, cwd=root, capture_output=True,timeout=50)
        if proc.returncode != EXIT:
            raise AssertionError(f"child exit {proc.returncode}: " + proc.stderr[-350:])
        marker = json.loads((root/"interrupted.json").read_text(encoding="utf-8"))
        w = marker["workspace"]
        with closing(open_store(root,w)) as p:
            run = read(p,w)
            assert run["status"] == "running"
            claimed, = [s for s in run["steps"] if s["status"]=="running"]
            assert claimed["id"] == marker["step"] == sid
            version = run["checkpoint_version"]
            assert version > marker["previous"]
            try:
                p.task_workflow.resume(w,"admin","guided",marker["previous"])
            except ConcurrencyConflictError:
                pass
            else:
                raise AssertionError("old checkpoint accepted")
            recovery = p.task_workflow.reconcile(w,"admin","guided",version)
            expected = "confirmed" if sid in EXTERNAL and boundary=="before_checkpoint" else "not_dispatched"
            assert recovery["reconciliation"] == expected and recovery["dispatched"] is False, recovery
            actual = complete(p,w,read(p,w))
            assert actual == baseline, (actual,baseline)
            return expected


def verify(templates=None):
    if not __debug__:
        raise RuntimeError("verification needs Python assertions enabled")
    rows, controls = [], {}
    for spec in TEMPLATES:
        kind = spec["id"]
        if templates and kind not in templates:
            continue
        with TemporaryDirectory(prefix="onto-normal-") as name, closing(open_store(Path(name))) as p:
            w, inputs = scenario(p,seed_workspace(p),kind)
            controls[kind] = complete(p,w,begin(p,w,kind,inputs))
        for step in spec["steps"]:
            for boundary in ("claimed","before_checkpoint"):
                row = {"template":kind,"step":step["id"],"boundary":boundary,"passed":False}
                try:
                    row["outcome"] = verify_one(kind,step["id"],boundary,controls[kind])
                    row["passed"] = True
                except Exception as exc:
                    import traceback
                    row["error"] = type(exc).__name__
                    traceback.print_exc(limit=4)
                rows.append(row)
        print(kind,sum(x["passed"] for x in rows),"/",len(rows),flush=True)
    return {"schema":"onto.restart-matrix/1","created_at":datetime.now(timezone.utc).isoformat(),
            "mode":"local_sqlite_process_exit","controls":controls,"cases":rows,
            "summary":{"total":len(rows),"passed":sum(x["passed"] for x in rows),
                       "confirmed":sum(x.get("outcome")=="confirmed" for x in rows)}}


if __name__=="__main__":
    if sys.argv[1:]==["--child"]:
        child()
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template",action="append", choices=[s["id"] for s in TEMPLATES])
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    report=verify(args.template)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    summary=report["summary"]
    print(summary)
    sys.exit(0 if summary["total"] and summary["passed"]==summary["total"] else 1)

