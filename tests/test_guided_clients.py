"""The same task is shared by the REST SDKs and MCP, including revoked sessions."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sdk/python"))
from onto_sdk import OntoAccessDeniedError, OntoClient, OntoConflictError, OntoValidationError


def start_query(client, wid, tid):
    guide = client.guide(wid)
    assert len(guide.catalog()["templates"]) == 10
    assert any(c["id"] == "Vehicle" for c in guide.options("objects")["items"])
    answer = guide.recommend("查询车辆")
    assert answer["candidates"] == ["query_objects"]
    values = answer["suggested_inputs"]
    check = guide.validate("query_objects", values)
    assert check["valid"] and not check["executed"]
    state = guide.begin(tid, "query_objects", values, check["preview_digest"])
    assert guide.begin(tid, "query_objects", values, check["preview_digest"]) == state
    return client.task(wid, tid)


def test_guide_sdk_run_checks_revise_and_verify(platform, http_server):
    url, w = http_server
    owner = OntoClient(url, actor="admin")
    guide = owner.guide(w)
    ref = start_query(owner, w, "case")
    assert guide.tasks("open")["total"] == 1
    version = ref.get()["checkpoint_version"]
    for n in (True, 11, 0):
        with pytest.raises(OntoValidationError):
            ref.run_checks(version, limit=n)
    first = ref.run_checks(version, limit=1)
    assert first["checks_completed"] == ["resolve_scope"]
    with pytest.raises(OntoConflictError):
        ref.run_checks(version)
    values = {"object_type": "Vehicle", "limit": 1}
    digest = guide.validate("query_objects", values)["preview_digest"]
    new = ref.revise(first["checkpoint_version"], values, digest, "narrow")
    assert ref.get()["status"] == "cancelled"
    assert new["replaces"] == "case"
    current = owner.task(w, "narrow")
    last = current.run_checks(new["checkpoint_version"])
    assert last["next_action"] == "stop" and last["status"] == "succeeded"
    assert len(current.result()["rows"]) == 1
    with pytest.raises(OntoConflictError):
        current.save_query(last["version"] - 1)
    saved = current.save_query(last["version"])
    assert saved["count"] == 1 and saved["object_type"] == "Vehicle"
    assert current.save_query(last["version"])["query_ref"] == saved["query_ref"]
    assert len(platform.ctx.repo.list("saved_query", w)) == 1
    with pytest.raises(OntoValidationError):
        current.reconcile(last["checkpoint_version"])


def test_guide_never_writes_drafts_or_approves_while_running_checks(platform, http_server):
    from test_task_guide import scenario
    url, w = http_server
    w, inputs = scenario(platform, w, "execute_action")
    owner = OntoClient(url, actor="admin")
    g = owner.guide(w)
    check = g.validate("execute_action", inputs)
    task = g.begin("purchase", "execute_action", inputs, check["preview_digest"])
    ref = owner.task(w, task["id"])
    checked = ref.run_checks(task["checkpoint_version"])
    assert checked["checks_completed"] == ["validate_input"]
    assert checked["next_action"] == "confirm" and checked["effect"] == "draft"
    assert ref.run_checks(checked["version"])["checks_completed"] == []
    assert not platform.ctx.repo.list("action_approval", w)
    for _ in range(2):
        ref.resume(ref.progress()["version"])
    reviewer = OntoClient(url, actor="reviewer").guide(w)
    req, = reviewer.reviews()["items"]
    approval = req["approval_ref"]
    assert reviewer.review(approval)["before"]["balance"] == 1000
    with pytest.raises(OntoValidationError):
        g.decide(approval, approved=True)
    assert reviewer.decide(approval, approved=True, comment="checked")["status"] == "approved"
    state = ref.progress()
    assert state["next_action"] == "review"
    ref.resume(state["version"], {"approve_step": "approve_action"})
    ready = ref.run_checks(ref.progress()["version"])
    assert ready["effect"] == "execute" and ready["checks_completed"] == []
    ref.cancel(ready["version"])
    assert reviewer.review(approval)["status"] == "revoked"
    assert platform.ctx.gateway_for(w).get_object("Account/A1")["properties"]["balance"] == 1000


def test_mcp_guide_bound_to_current_grant_and_task_actor(platform, http_server):
    pytest.importorskip("mcp.server.fastmcp")
    from onto_platform.interfaces.mcp import build_server
    from tests.test_mcp import _ok, _call
    url, w = http_server
    platform.workspaces.add_member(w, "agent1", "editor", "admin")
    owner = OntoClient(url, actor="admin")
    task = start_query(owner, w, "mcp-guided")
    grant = task.handoff("agent:agent1", {"operations": ["task.read", "task.resume"], "steps": ["resolve_scope"]})
    server = build_server(platform=platform, workspace_id=w, actor="agent1", enable_write=True)
    req = {"domain": "task_guide", "action": "recommend", "payload": {"intent": "查看车辆"}}
    assert _ok(server, "platform_read", req)["data"]["candidates"] == ["query_objects"]
    bad = dict(req, payload={**req["payload"], "actor": "admin"})
    assert _call(server, "platform_read", bad)[1]
    progress = _ok(server, "platform_read", {"domain": "tasks", "action": "get_progress",
                   "payload": {"task_id": "mcp-guided", "grant_ref": grant}})["data"]
    assert progress["can_run_checks"]
    manage = {"domain": "tasks", "action": "run_checks", "payload": {
        "task_id": "mcp-guided", "grant_ref": grant, "checkpoint_version": progress["version"]}}
    assert _call(server, "platform_read", manage)[1]
    assert _call(server, "platform_manage", manage)[1]
    manage.update(confirm=True, idempotency_key="execute-check-1")
    result = _ok(server, "platform_manage", manage)["data"]
    assert result["next_action"] == "return_to_owner" and result["checks_completed"] == ["resolve_scope"]
    assert _ok(server, "platform_manage", manage)["data"] == result
    task.revoke(grant)
    assert _call(server, "platform_manage", manage)[1]
    assert task.get()["checkpoint_version"] == result["version"]
    completed = task.run_checks(result["version"])
    save = {"domain": "task_guide", "action": "save_query", "payload": {
        "task_id": "mcp-guided", "checkpoint_version": completed["version"]},
        "confirm": True, "idempotency_key": "save-query"}
    assert _call(server, "platform_manage", save)[1]
    admin = build_server(platform=platform, workspace_id=w, actor="admin", enable_write=True)
    first = _ok(admin, "platform_manage", save)["data"]
    assert _ok(admin, "platform_manage", save)["data"] == first
    assert task.save_query(completed["version"])["query_ref"] == first["query_ref"]


def test_typescript_receives_python_task_then_creates_task_for_python(platform, http_server):
    node = shutil.which("node")
    if not node or not (ROOT / "sdk/typescript/dist/index.js").is_file():
        pytest.skip("build the TypeScript SDK before running the cross-client suite")
    url, w = http_server
    owner = OntoClient(url, actor="admin")
    platform.workspaces.add_member(w, "agent2", "editor", "admin")
    ref = start_query(owner, w, "from-python")
    grant = ref.handoff("agent:agent2", {"operations": ["task.read", "task.resume", "evidence.read"],
                                        "steps": ["resolve_scope", "interpret_intent"]})
    script = """
      import {OntoClient} from './sdk/typescript/dist/index.js';
      import assert from 'node:assert/strict';
      const wid = process.env.W_ID;
      const client = new OntoClient({baseUrl:process.env.URL, actor:'agent2'});
      const g = client.guide(wid);
      const [grant] = (await g.grants()).items;
      const ref = client.task(wid, grant.task_id);
      const state = await ref.progress(grant.grant_ref);
      const allowed = await ref.runChecks(state.version,grant.grant_ref);
      assert.equal(allowed.next_action, 'return_to_owner');
      assert.equal((await ref.evidence(grant.grant_ref)).evidence.length, 2);
      assert.equal((await g.catalog()).templates.length, 10);
      assert.equal((await g.options("objects")).items.length, 2);
      const choice = await g.recommend('查询车辆');
      const inputs = choice.suggested_inputs;
      const preview = await g.validate(choice.candidates[0],inputs);
      const run = await g.begin('from-ts',choice.candidates[0],inputs,preview.preview_digest);
      const other = client.task(wid,run.id);
      const savedRun = await g.begin("for-dashboard",choice.candidates[0],inputs,preview.preview_digest);
      const own = client.task(wid,savedRun.id);
      const done = await own.runChecks(savedRun.checkpoint_version);
      const source = await own.saveQuery(done.version);
      assert.equal(source.query_ref,(await own.saveQuery(done.version)).query_ref);
      assert.equal(source.object_type,"Vehicle");
      assert.equal(source.count,2);
      const attempt = await g.startPractice((await g.practice()).attempts);
      const q = await g.recordPractice(attempt.practice_id,attempt.practice_version,"select","Vehicle");
      const qref = client.task(wid,q.task_id);
      await qref.runChecks((await qref.get()).checkpoint_version);
      const page = await qref.result();
      const answer = await g.recordPractice(q.practice_id,q.practice_version,"answer",page.rows[0].id);
      assert.equal(answer.status,"completed");
      assert.equal((await g.practice()).first.status,"completed");
      const back = await other.handoff('user:admin',{operations:['task.read','task.resume']});
      console.log(JSON.stringify({back, allowed}));
    """
    res = subprocess.run([node, "--input-type=module", "-e", script], cwd=ROOT, check=True, timeout=45,
                         capture_output=True, text=True, env={**os.environ, "URL": url, "W_ID": w})
    response = json.loads(res.stdout)
    assert response["allowed"]["checks_completed"] == ["resolve_scope", "interpret_intent"]
    assert response["allowed"]["delegation"]["grant_ref"] == grant
    assert ref.run_checks(response["allowed"]["version"])["status"] == "succeeded"
    assert ref.result()["kind"] == "objects"
    agent = owner.task(w, "from-ts")
    back = response["back"]
    assert agent.run_checks(agent.progress(back)["version"], back)["status"] == "succeeded"
    with pytest.raises(OntoAccessDeniedError):
        agent.result()
    assert OntoClient(url, actor="agent2").task(w, "from-ts").result()["kind"] == "objects"


@pytest.mark.parametrize("body", [b"", b"null", b"{}", b"[]", b'{"task_id":', b'{"status":"succeeded"}'])
def test_sdk_interrupted_write_never_suggests_retry(body):
    from io import BytesIO
    from onto_sdk import OntoConnectionError
    requests = []

    def open_once(request, **kwargs):
        requests.append(request.full_url)
        return BytesIO(body)

    client = OntoClient("http://example.invalid", opener=open_once, token="isolated")
    with pytest.raises(OntoConnectionError) as exc:
        client.task("w", "case?3").resume(4)
    assert exc.value.code == "invalid_response" and exc.value.retryable is False
    assert requests == ["http://example.invalid/api/workspaces/w/task/case%3F3/resume"]


def test_sdk_timeout_asks_for_checkpoint_before_retry():
    from onto_sdk import OntoTimeoutError

    def timeout(*args, **kwargs):
        raise TimeoutError()

    task = OntoClient("http://example.invalid", opener=timeout).task("w", "task")
    with pytest.raises(OntoTimeoutError) as exc:
        task.run_checks(4)
    assert not exc.value.retryable
    with pytest.raises(OntoTimeoutError) as exc:
        task.progress()
    assert exc.value.retryable


def test_typescript_invalid_task_receipt_is_not_success():
    node = shutil.which("node")
    if not node or not (ROOT / "sdk/typescript/dist/index.js").is_file():
        pytest.skip("compile the TypeScript SDK first")
    script = """
      import {OntoClient} from './sdk/typescript/dist/index.js';
      import assert from 'node:assert/strict';
      for (const body of ["","{}", "null", "[]", '{"status":"succeeded"}', '{"task_id":']) {
        let calls=0;
        const client = new OntoClient({baseUrl:"http://example.invalid",token:"isolated",fetchImpl:async url=>{
          calls++;
          assert.equal(url,"http://example.invalid/api/workspaces/w/task/case%3F3/resume");
          return new Response(body);
        }});
        await assert.rejects(client.task("w","case?3").resume(4),{code:"invalid_response",retryable:false});
        assert.equal(calls,1);
      }
    """
    subprocess.run([node,"--input-type=module","-e",script],cwd=ROOT,check=True,timeout=15)



def test_practice_sdk_preserves_progress(http_server):
    url, w = http_server
    client = OntoClient(url, actor="admin")
    guide = client.guide(w)
    s = guide.start_practice(guide.practice()["attempts"])
    q = guide.record_practice(s["practice_id"], s["practice_version"], "select", "Vehicle")
    ref = client.task(w, q["task_id"])
    ref.run_checks(ref.get()["checkpoint_version"])
    answer = ref.result()["rows"][0]["id"]
    done = guide.record_practice(q["practice_id"], q["practice_version"], "answer", answer)
    assert done["status"] == "completed" and guide.practice()["first"] == done
