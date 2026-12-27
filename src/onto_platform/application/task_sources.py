"""Pinned read plans for tasks and the saved queries built from their results."""
from __future__ import annotations

from datetime import date

from ..errors import AccessDeniedError, ConcurrencyConflictError, ValidationError
from .semantic_query import scalar


def choices(p, wid, actor, object_type):
    if not object_type:
        raise ValidationError("请先选择对象类型。")
    apps = {a["id"]: a["name"] for a in p.ctx.repo.list("application", wid)}
    plans = p.applications.read_plans.catalog(wid, actor)["plans"]
    return [{"id": f'{r["app_id"]}/{r["alias"]}', "label": f'{apps[r["app_id"]]} · {r["alias"]}',
             "app_id": r["app_id"], "alias": r["alias"], "revision": r["revision"],
             "inputs": r["inputs"], "window_days": r["window_days"]}
            for r in plans if r["allowed"] and r.get("allow_agent") and r["object_type"] == object_type
            and not r.get("aggregate")]


def validate_paths(p, wid, actor, object_type, paths):
    """Never contact the source during preview. Execution rechecks the pinned binding."""
    if paths is None:
        return
    if not isinstance(paths, list) or not 1 <= len(paths) <= 8:
        raise ValidationError("请选择 1 至 8 条读取路径。")
    plans = None
    seen = set()
    for path in paths:
        if not isinstance(path, dict):
            raise ValidationError("读取路径格式不正确。")
        if path == {"kind": "runtime"}:
            key = "runtime"
        elif (path.get("kind") == "virtual" and set(path) <= {"kind", "alias", "app_id", "revision", "params"}
              and all(isinstance(path.get(k), str) and path[k] for k in ("app_id", "alias"))):
            key = (path["app_id"], path["alias"])
            if plans is None:
                plans = {(r["app_id"], r["alias"]): r for r in choices(p, wid, actor, object_type)}
            plan = plans.get(key)
            if not plan:
                raise AccessDeniedError("该虚拟查询不可用，请检查对象、读取权限和智能体授权。")
            if not isinstance(path.get("revision"), str) or path["revision"] != plan["revision"]:
                raise ValidationError("读取计划已变化，请重新选择虚拟查询。")
            params = path.get("params", {})
            if not isinstance(params, dict) or set(params) != {k["name"] for k in plan["inputs"]}:
                raise ValidationError("请完整填写读取计划的参数。")
            window = {}
            for item in plan["inputs"]:
                value = params[item["name"]]
                if item["type"] == "date":
                    try:
                        window[item["op"]] = date.fromisoformat(value)
                        if window[item["op"]].isoformat() != value:
                            raise ValueError
                    except (TypeError, ValueError):
                        raise ValidationError("日期格式应为 YYYY-MM-DD。") from None
                else:
                    scalar(value, item["type"])
            if plan["window_days"] is not None and not 0 < (window["lt"] - window["gte"]).days <= plan["window_days"]:
                raise ValidationError(f'请核对日期先后，跨度不得超过 {plan["window_days"]} 天。')
        else:
            raise ValidationError("不支持的读取路径，请从当前空间的读取计划中选择。")
        if key in seen:
            raise ValidationError("同一读取路径只能选择一次。")
        seen.add(key)


def save_query(guide, wid, actor, task_id, checkpoint_version):
    """Persist one verified query per task. Roll back any semantic drift."""
    p, ctx = guide._platform, guide._ctx
    ctx.require(actor, wid, "editor")
    with ctx.transaction():
        task = p.task_workflow.get(wid, actor, task_id)
        if type(checkpoint_version) is not int or task["checkpoint_version"] != checkpoint_version:
            raise ConcurrencyConflictError("任务已变化，请先刷新结果。")
        if task.get("template_id") != "query_objects":
            raise ValidationError("仅对象查询可保存为驾驶舱数据。")
        verified = guide.get_result(wid, actor, task_id)
        query = task["results"]["build_query"]
        previous = ctx.repo.get("task_saved_query", wid, task_id)
        if previous:
            saved = p.query.get(wid, actor, previous["query_ref"])
        else:
            saved = p.query.create(wid, actor, kind="object", type_ref=query["object_type"],
                                   predicate=query.get("filters"), limit=query["limit"],
                                   paths=query.get("paths"))["query"]
        page = saved["result"]
        rows = [{k: r["object"][k] for k in ("id", "type", "properties") if k in r["object"]} for r in page["rows"]]
        if rows != verified["rows"] or page["total"] != verified["total"]:
            raise ConcurrencyConflictError("保存查询与复验结果不一致，请重新查询。")
        row = {"id": task_id, "workspace_id": wid, "task_id": task_id, "query_ref": saved["query_ref"],
               "evidence_ref": saved["evidence_ref"], "object_type": query["object_type"],
               "count": len(rows), "total": page["total"]}
        if not previous:
            ctx.save_versioned("task_saved_query", row, 0)
            ctx.audit_event(actor, wid, "task.query_saved", task_id, {"query_ref": row["query_ref"]})
        return row

