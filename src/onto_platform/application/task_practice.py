"""Opt-in first-query practice. Only the participant can read their timing and help counts."""
from __future__ import annotations

from ..errors import ConcurrencyConflictError, NotFoundError, ValidationError
from .business_actions import _parse_time
from .task_delegation import can_edit

KIND = "query_practice"
_INDEX = "query_practice_index"
_OPEN = ("choosing", "active")
_HELP = ("hint", "assistant", "human")


def _view(ctx, row, version, task=None):
    current = {k: row[k] for k in ("status", "attempt", "started_at", "help", "wrong_answers",
                                     "object_type", "finished_at", "empty_result", "help_at") if k in row}
    if row["status"] == "active":
        if task is None:
            task = ctx.repo.get("task_run", row["workspace_id"], row["id"])
        if not task or task["status"] in ("failed", "cancelled") or task.get("plan_stale"):
            current.update(status="stopped", finished_at=(task or row).get("updated_at", row["started_at"]))
    end = current.get("finished_at") or ctx.clock()
    elapsed = int((_parse_time(end) - _parse_time(row["started_at"])).total_seconds() * 1000)
    completed = current["status"] == "completed"
    return {**current, "practice_id": row["id"], "practice_version": version,
            "task_id": row["id"] if "object_type" in row else None,
            "elapsed_ms": max(0, elapsed), "help_count": sum(row["help"].values()),
            "within_15_minutes": 0 <= elapsed <= 900_000 if completed else None}


def attach(ctx, task):
    """Only attach to the owner's private task detail, never to the shared progress object."""
    got = ctx.repo.get_versioned(KIND, task["workspace_id"], task["id"])
    if got and got[0]["owner"] == task["owner"] and "object_type" in got[0]:
        task["practice"] = _view(ctx, *got, task)
        if task["practice"]["status"] in _OPEN:
            task["revision_mode"] = None


def summary(ctx, wid, actor):
    if not can_edit(ctx, wid, actor):
        return {"enabled": False, "attempts": 0, "latest": None, "first": None}
    with ctx.transaction():
        index = ctx.repo.get(_INDEX, wid, actor)
        if not index:
            return {"enabled": True, "attempts": 0, "latest": None, "first": None}
        def read(key):
            return _view(ctx, *ctx.load_versioned(KIND, wid, index[key]))
        latest = read("latest")
        return {"enabled": True, "attempts": index["attempts"], "latest": latest,
                "first": latest if index["attempts"] == 1 else read("first")}


def start(ctx, wid, actor, previous_attempts):
    ctx.require(actor, wid, "editor")
    if type(previous_attempts) is not int or previous_attempts < 0:
        raise ValidationError("请先读取当前体验次数。")
    with ctx.transaction():
        state = summary(ctx, wid, actor)
        latest = state["latest"]
        if state["attempts"] == previous_attempts + 1:
            return latest  # duplicate request, including a lost start acknowledgement
        if state["attempts"] != previous_attempts:
            raise ConcurrencyConflictError("体验记录已变化，请刷新。")
        if latest and latest["status"] in _OPEN:
            return latest
        key = "practice_" + ctx.id_factory()
        row = {"id": key, "workspace_id": wid, "owner": actor, "attempt": previous_attempts + 1,
               "status": "choosing", "started_at": ctx.clock(), "wrong_answers": 0,
               "help": dict.fromkeys(_HELP, 0), "help_at": {}}
        version = ctx.save_versioned(KIND, row, 0)
        ctx.save_versioned(_INDEX, {"id": actor, "workspace_id": wid, "attempts": row["attempt"],
                                   "first": state["first"]["practice_id"] if latest else key,
                                   "latest": key}, previous_attempts)
        return _view(ctx, row, version)


def _select(guide, wid, actor, row, value):
    if row["status"] != "choosing" or not isinstance(value, str) or not value.strip():
        raise ValidationError("请选择本次查询的对象类型。")
    if guide._ctx.repo.get("task_run", wid, row["id"]):
        raise ConcurrencyConflictError("编号已被占用，请结束体验后重新开始。")
    inputs = {"object_type": value, "limit": 5}
    check = guide.validate(wid, actor, "query_objects", inputs)
    if not check["valid"]:
        raise ValidationError(check["issues"][0]["message"])
    guide.begin(wid, actor, "query_objects", inputs, check["preview_digest"], row["id"])
    row.update(status="active", object_type=value)


def _answer(guide, wid, actor, row, value):
    if (row["status"] != "active" or not isinstance(value, str)
            or not value.strip() or len(value) > 1024):
        raise ValidationError("请先完成查询，然后输入一条结果的对象标识。")
    # Recheck access, data and the original result digest, including when the page is empty.
    page = guide.get_result(wid, actor, row["id"])
    valid = {str(item["id"]) for item in page["rows"]}
    if not page["total"]:
        valid = {"0"}
    if value.strip() in valid:
        row.update(status="completed", empty_result=not page["total"])
    else:
        row["wrong_answers"] += 1


def record(guide, wid, actor, practice_id, practice_version, event, value):
    ctx = guide._ctx
    ctx.require(actor, wid, "editor")
    if not isinstance(practice_id, str) or not practice_id or not isinstance(event, str):
        raise ValidationError("请指定体验编号和操作。")
    with ctx.transaction():
        row, version = ctx.load_versioned(KIND, wid, practice_id)
        if row["owner"] != actor:
            raise NotFoundError("找不到本次体验。")
        if (type(practice_version) is not int or practice_version != version
                or _view(ctx, row, version)["status"] not in _OPEN):
            raise ConcurrencyConflictError("体验已结束或进度已变化，请刷新。")
        if event == "select":
            _select(guide, wid, actor, row, value)
        elif event == "answer":
            _answer(guide, wid, actor, row, value)
        elif event in _HELP:
            task = ctx.repo.get("task_run", wid, practice_id) or {}
            stage = next((s["id"] for s in task.get("steps", []) if s["status"] != "succeeded"),
                         "answer" if row["status"] == "active" else "choose")
            row["help"][event] += 1
            row["help_at"][stage] = row["help_at"].get(stage, 0) + 1
        elif event == "stop":
            row["status"] = "stopped"
        else:
            raise ValidationError("仅支持选择对象、请求提示、记录助手或人工帮助、核对答案和结束。")
        if row["status"] not in _OPEN:
            row["finished_at"] = ctx.clock()
        version = ctx.save_versioned(KIND, row, version)
        return _view(ctx, row, version)
