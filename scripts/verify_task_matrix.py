"""End-to-end repeatability of guided tasks using isolated local fixtures.

The model can select a template only. Missing parameters and confirmation gates
are supplied by scripted operators. Each expected business outcome is checked
against the fixture, independently of the workflow's own success flag.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import inspect
import json
from math import ceil
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.verify_task_routing import (
    KINDS, TEMPLATES, LLMResponse, OpenAICompatProvider, make_platform, parse_choice, scenario, seed_workspace,
)

SCHEMA = "onto.task-repetition/1"
LOCAL = "http://127.0.0.1:11434"
TASKS = {
    "connect_data": "请探查交易库的 vehicles 表结构",
    "create_ontology": "搭建园区与设备的对象关系模型",
    "configure_mapping": "为车辆表配置字段映射并校验联合主键",
    "publish_ontology": "把当前的本体版本上线",
    "query_objects": "查询余额大于 10 的车辆，最多返回 20 条",
    "analyze_anomaly": "请分析车辆命中余额预警的原因",
    "build_dashboard": "将保存的车辆清单做成运营看板",
    "create_rule": "为车辆创建规则，余额高于十元就提醒",
    "execute_action": "为账户 A1 发起一笔扣费申请",
    "diagnose_repair": "请排查并修复账户余额异常",
}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def fixture_digest():
    """Bind the data and builders actually used. Unrelated test cases may change independently."""
    from conftest import VEHICLES, STATIONS, TRANSACTIONS, RECHARGE_SOURCE
    from test_business_actions import _world, DeductHandler
    from test_ontology_mapping import _snapshot, _draft, ROWS, FIELDS
    builders = (seed_workspace, scenario, _world, DeductHandler, _snapshot, _draft)
    return digest({"builders": {f.__name__: inspect.getsource(f) for f in builders},
                   "values": [VEHICLES, STATIONS, TRANSACTIONS, RECHARGE_SOURCE, ROWS, FIELDS]})


def runtime(model):
    with urlopen(LOCAL + "/api/tags", timeout=5) as response:
        entry = next(x for x in json.load(response)["models"] if x["name"] == model)
    with urlopen(LOCAL + "/api/version", timeout=5) as response:
        version = json.load(response)["version"]
    return {"model": model, "provider": "ollama", "version": version, "digest": entry["digest"],
            "parameter_size": entry["details"]["parameter_size"], "quantization": entry["details"]["quantization_level"]}


def verify_business(p, w, task_id, kind, args):
    out = p.task_guide.get_result(w, "admin", task_id)
    tables = out.get("tables") or []
    rows = tables[0]["rows"] if tables else []
    if kind == "connect_data":
        assert sorted(r["字段"] for r in rows) == ["balance", "plate", "vid"]
        return {"columns": 3}
    if kind == "create_ontology":
        assert {r["对象"] for r in rows if r["主键"] and r["属性"] == "code"} == {"Device", "Site"}
        assert tables[1]["rows"] == [{"关系": "locatedAt", "起点": "Device", "终点": "Site", "基数": "many-to-one"}]
        assert p.ontologies.get(w, "admin")["lifecycle"] == "validated"
        return {"keyed_types": 2, "relations": 1}
    if kind == "configure_mapping":
        assert {r["目标属性"] for r in rows if r["主键"]} == {"vehicle_id","site_id"}
        assert len(rows) == 4
        assert p.mapping.get(w, "admin", args["draft_ref"])["confirmed_key_fields"] == ["vehicle_id","site_id"]
        return {"mappings": 4, "key_fields": 2}
    if kind == "publish_ontology":
        assert rows[0]["当前版本"] == args["version"] and rows[0]["对象类型数"] == 2
        assert len(p.ctx.repo.list("deployment_task", w)) == 1
        return {"active_release_matches": True, "deployments": 1}
    if kind in ("query_objects","build_dashboard"):
        if kind == "query_objects":
            values = {r["id"]: r["properties"]["balance"] for r in out["rows"]}
            assert out["total"] == 2
        else:
            values = {r["对象标识"]: r["balance"] for r in rows}
            assert out["artifact_ref"] and out["query_refs"] == args["query_refs"]
        assert values == {"V001":100, "V002":20}
        return {"vehicles": values}
    if kind in ("analyze_anomaly","create_rule"):
        hit, = rows
        assert (hit["对象"],hit["属性"],hit["观测值"],hit["期望值"]) == ("Vehicle/V001","balance",100,10)
        assert not p.ctx.repo.list("action_execution", w)
        return {"rule_hits": 1, "actions": 0}
    assert kind in ("execute_action", "diagnose_repair")
    assert out["changes"] == [{"field":"balance","before":1000,"after":900}]
    assert p.ctx.gateway_for(w).get_object("Account/A1")["properties"]["balance"] == 900
    call, = p.ctx.repo.list("action_execution", w)
    assert call["status"] == "succeeded"
    return {"balance":900, "actions":1}


def execute(p, w, kind, values, selection, case):
    suggested = selection["suggested_inputs"]
    # No silently overridden suggestion. All other fields come from a named
    # fixture, never inferred from an expected result by the model.
    assert all(k in values and values[k] == v for k,v in suggested.items())
    assert not selection.get("clarifications")
    args = {**values, **suggested}
    case.update(suggested_fields=sorted(suggested), fixture_fields=sorted(set(args)-set(suggested)))
    guide = p.task_guide
    preview = guide.validate(w,"admin",kind,args)
    assert preview["valid"] and preview["executed"] is False
    run = guide.begin(w,"admin",kind,args,preview["preview_digest"],"repeat")
    for _ in range(len(run["steps"])):
        state = p.tasks.get_progress(w,"admin","repeat")
        if state["status"] == "succeeded":
            break
        assert state["next_action"] in ("resume","confirm","review")
        if state["can_run_checks"]:
            result = p.tasks.run_checks(w,"admin","repeat",state["version"])
            assert result["checks_completed"] and not result.get("error")
            case["checks"] += len(result["checks_completed"])
        else:
            update = {}
            if state["next_action"] == "review":
                if kind in ("execute_action","diagnose_repair"):
                    request, = guide.list_reviews(w, "reviewer")["items"]
                    p.action.approve(w,"reviewer",request["approval_ref"],True)
                    case["independent_approvals"] += 1
                update["approve_step"] = state["step"]
            case["operator_steps"] += 1
            result = p.tasks.resume(w,"admin","repeat",None,state["version"],update)
            assert not result.get("error")
    final = p.task_workflow.get(w,"admin","repeat")
    assert final["status"] == "succeeded" and all(s["attempts"] == 1 for s in final["steps"])
    case["proof"] = verify_business(p,w,"repeat",kind,args)
    case["passed"] = True


def verify(rounds=3, model=None, replay=None):
    assert __debug__ and set(TASKS) == set(KINDS)
    if not 1 <= rounds <= 20 or (replay and model):
        raise ValueError("choose a single mode and 1-20 rounds")
    source = json.loads(replay.read_text()) if replay else None
    mode = "live" if model else ("replay" if source else "offline")
    settings = {"rounds":rounds, "templates":len(TASKS), "temperature":0, "tokens_per_request":48,
                "timeout_seconds":15, "model_requests_per_case":1 if (model or replay) else 0,
                "role":"template_selection_only", "operators":"scripted", "retries":0,
                "dataset_digest":digest(TASKS), "fixture_digest":fixture_digest()}
    if source is not None:
        if source.get("mode") != "live" or source.get("schema") != SCHEMA:
            raise ValueError("expected a live guided task matrix")
        if source.get("settings") != settings:
            recorded = source.get("settings") or {}
            changed = sorted(k for k in set(recorded) | set(settings) if recorded.get(k) != settings.get(k))
            raise ValueError(f"replay inputs changed: {changed}. Re-run the live suite before replaying.")
        assert len(source["cases"]) == rounds*len(TASKS)
        model = source["runtime"]["model"]
    environment = source["runtime"] if source else runtime(model) if model else None
    labels = {t["id"]:t["title"] for t in TEMPLATES}
    provider_complete = OpenAICompatProvider.complete
    cases = []

    def capture(provider, messages):
        fingerprint = digest([model, provider._response_format, provider._temperature, provider._max_tokens,
                              [[message.role,message.content] for message in messages]])
        assert "prompt_digest" not in case
        case["prompt_digest"] = fingerprint
        if source:
            row = source["cases"][len(cases)]
            assert row["prompt_digest"] == fingerprint
            response = LLMResponse(row["reply"],usage=row["usage"])
        else:
            response = provider_complete(provider, messages)
        case.update(reply=response.content, usage=response.usage, raw=parse_choice(response.content,labels))
        return response

    for index in range(rounds):
        for kind,prompt in TASKS.items():
            p = make_platform()
            case = {"round":index+1,"expected":kind,"intent":prompt,"checks":0,"operator_steps":0,
                    "independent_approvals":0,"passed":False}
            stage = "fixture"
            start = perf_counter()
            try:
                w, args = scenario(p, seed_workspace(p), kind)
                if model:
                    p.ctx.repo.put("llm_config",w,"llm",{"provider":"openai","model":model,"base_url":LOCAL+"/v1"})
                stage = "recommend"
                with patch.object(OpenAICompatProvider,"complete",capture):
                    answer = p.task_guide.recommend(w,"admin",prompt,bool(model))
                case.update(candidates=answer["candidates"], next_action=answer["next_action"],
                            model_status=answer.get("model_status"))
                assert not p.ctx.repo.list("task_run",w)
                if answer["candidates"] != [kind] or answer["needs_choice"]:
                    case["failure"] = "incorrect_or_ambiguous"
                else:
                    stage = "execution_or_outcome"
                    execute(p,w,kind,args,answer,case)
            except Exception as exc:
                case["failure"] = stage + ":" + type(exc).__name__
                print(kind, case["failure"], str(exc)[:120], flush=True)
            finally:
                case["elapsed_ms"] = round((perf_counter() - start)*1000,1)
                p.close()
            if source:
                assert {**source["cases"][len(cases)], "elapsed_ms":0} == {**case, "elapsed_ms":0}, kind
            cases.append(case)
        print("round",index+1,"verified",sum(c["passed"] for c in cases),"/",len(cases),flush=True)
    labels = Counter(c["model_status"] for c in cases if c["model_status"])
    summary = {"total":len(cases),"passed":sum(c["passed"] for c in cases),
               "first_pass":sum(c["passed"] for c in cases if c["round"] == 1),
               "model_replies":sum("reply" in c for c in cases),"model_status":dict(labels),
               "raw_correct":sum(c.get("raw")==c["expected"] for c in cases) if model else None,
               "tokens":sum((c.get("usage") or {}).get("total_tokens",0) for c in cases),
               "p95_ms":sorted(c["elapsed_ms"] for c in cases)[ceil(len(cases)*.95)-1],
               **{key:sum(c[key] for c in cases) for key in ("checks","operator_steps","independent_approvals")}}
    return {"schema":SCHEMA,"mode":mode,"created_at":datetime.now(timezone.utc).isoformat(),
            "settings":settings,"runtime":environment,"summary":summary,"cases":cases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    opts = parser.add_mutually_exclusive_group()
    opts.add_argument("--model")
    opts.add_argument("--replay",type=Path)
    parser.add_argument("--rounds",type=int,default=3)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    report = verify(args.rounds,args.model,args.replay)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n",encoding="utf-8")
    summary = report["summary"]
    print(summary)
    ok = summary["total"] == summary["passed"] and (
        report["mode"] == "offline" or summary["model_replies"] == summary["total"])
    sys.exit(0 if ok else 1)

