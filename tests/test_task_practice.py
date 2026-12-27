"""Opt-in measurement on actual query results, separate from model evaluation simulations."""
from datetime import datetime, timedelta, timezone

import pytest

from onto_platform.errors import AccessDeniedError, ConcurrencyConflictError, NotFoundError, ValidationError


def record(p, w, session, event, value=None, actor="admin"):
    return p.task_guide.record_practice(w, actor, session["practice_id"], session["practice_version"],
                                        event, value)


def choose(p, w):
    start = p.task_guide.start_practice(w, "admin", 0)
    return record(p, w, start, "select", "Vehicle")


def finish_query(p, w, session):
    tid = session["task_id"]
    run = p.task_workflow.get(w, "admin", tid)
    assert run["revision_mode"] is None and run["practice"]["practice_id"] == session["practice_id"]
    assert "practice" not in p.tasks.get_progress(w, "admin", tid)
    assert p.tasks.run_checks(w, "admin", tid, run["checkpoint_version"])["status"] == "succeeded"
    return p.task_guide.get_result(w, "admin", tid)["rows"][0]["id"]


@pytest.mark.parametrize("seconds,within", [(900, True), (901, False)])
def test_timed_first_task_includes_choice_and_verification(platform, workspace_id, monkeypatch, seconds, within):
    p, w = platform, workspace_id
    g = p.task_guide
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(p.ctx, "clock", lambda: now.isoformat())
    s = g.start_practice(w, "admin", 0)
    assert s == g.start_practice(w, "admin", 0) == g.start_practice(w, "admin", 1)
    assert s["status"] == "choosing" and s["task_id"] is None
    assert not g.list_tasks(w, "admin")["total"]
    now += timedelta(seconds=60)
    hint = record(p, w, s, "hint")
    assert hint["elapsed_ms"] == 60_000 and hint["help_at"] == {"choose": 1}
    with pytest.raises(ConcurrencyConflictError):
        record(p, w, s, "hint")
    with pytest.raises(ValidationError):
        record(p, w, hint, "select", "NoSuchType")
    active = record(p, w, hint, "select", "Vehicle")
    with pytest.raises(ValidationError):
        record(p, w, active, "answer", "V001")
    active = record(p, w, active, "assistant")
    visible = finish_query(p, w, active)
    wrong = record(p, w, active, "answer", "SECRET-WRONG")
    assert wrong["status"] == "active" and wrong["wrong_answers"] == 1
    helped = record(p, w, wrong, "human")
    now += timedelta(seconds=seconds - 60)
    done = record(p, w, helped, "answer", f"  {visible}  ")
    assert done["help_count"] == 3 and done["help_at"] == {"choose": 1, "resolve_scope": 1, "answer": 1}
    assert done["elapsed_ms"] == 1000 * seconds and done["within_15_minutes"] is within
    assert done["status"] == "completed" and not done["empty_result"]
    saved = str(p.ctx.repo.list("query_practice", w))
    assert "SECRET-WRONG" not in saved and visible not in saved
    now += timedelta(days=3)
    with pytest.raises(ConcurrencyConflictError):
        record(p, w, done, "hint")
    other = g.start_practice(w, "admin", 1)
    assert other["attempt"] == 2 and other["elapsed_ms"] == 0
    assert g.get_practice(w, "admin")["first"] == done
    with pytest.raises(ConcurrencyConflictError):
        g.start_practice(w, "admin", 0)
    assert record(p, w, other, "stop")["within_15_minutes"] is None


def test_practice_permissions_and_cancelled_attempt(platform, workspace_id):
    p, w = platform, workspace_id
    g = p.task_guide
    p.workspaces.add_member(w, "bob", "editor", "admin")
    p.workspaces.add_member(w, "reader", "viewer", "admin")
    assert not g.get_practice(w, "reader")["enabled"]
    with pytest.raises(AccessDeniedError):
        g.start_practice(w, "reader", 0)
    with pytest.raises(ValidationError):
        g.start_practice(w, "admin", False)
    s = choose(p, w)
    assert not g.get_practice(w, "bob")["first"]
    with pytest.raises(NotFoundError):
        record(p, w, s, "stop", actor="bob")
    with pytest.raises(ValidationError):
        record(p, w, s, "invalid")
    with pytest.raises(ValidationError):
        record(p, w, s, "select", "Vehicle")
    run = p.task_workflow.get(w, "admin", s["task_id"])
    with pytest.raises(ValidationError):
        g.revise(w, "admin", s["task_id"], run["checkpoint_version"], run["inputs"], run["preview_digest"], "other")
    p.task_workflow.cancel(w, "admin", s["task_id"], run["checkpoint_version"])
    assert g.get_practice(w, "admin")["first"]["status"] == "stopped"
    with pytest.raises(ConcurrencyConflictError):
        record(p, w, s, "answer", "V001")
    assert g.start_practice(w, "admin", 1)["attempt"] == 2


def test_practice_revalidates_page_even_after_success(platform, workspace_id, monkeypatch):
    from onto_platform.application import template_execution
    p, w = platform, workspace_id
    s = choose(p, w)
    answer = finish_query(p, w, s)
    original = template_execution.query_result
    def changed(*args):
        page, digest = original(*args)
        return page, {**digest, "result_digest": "different"}
    monkeypatch.setattr(template_execution, "query_result", changed)
    with pytest.raises(ConcurrencyConflictError):
        record(p, w, s, "answer", answer)
    assert p.task_guide.get_practice(w, "admin")["latest"]["wrong_answers"] == 0
    assert record(p, w, s, "stop")["status"] == "stopped"
    assert p.task_workflow.get(w, "admin", s["task_id"])["status"] == "succeeded"


def test_practice_mcp_replay_is_counted_once(platform, workspace_id):
    from test_guided_mcp import build_server, read, write
    server = build_server(platform=platform, workspace_id=workspace_id, actor="admin", enable_write=True)
    s = write(server, "task_guide", "start_practice", "start", previous_attempts=0)
    write(server, "task_guide", "record_practice", "hint", practice_id=s["practice_id"],
          practice_version=s["practice_version"], event="hint")
    assert read(server, "task_guide", "get_practice")["first"]["help_count"] == 1
