import json
from contextlib import closing
import sqlite3
import sys
import types

import pytest

from conftest import http_post
from examples.highway_settlement.zero_etl import PARAMS, setup, reconcile
from onto_platform.errors import (
    AccessDeniedError,
    ConnectorError,
    QueryBindingChangedError,
    QueryFieldMismatchError,
    QueryNotConfiguredError,
    QuerySourceTimeoutError,
    ValidationError,
    classify,
)
from onto_platform.infrastructure.llm.echo import EchoLLMProvider


@pytest.fixture
def trace(platform, tmp_path):
    wid, aid, spec = setup(platform, tmp_path)
    return wid, aid, spec


def run(platform, trace, params=PARAMS, actor="admin", **kw):
    return platform.applications.run_query(*trace[:2], actor, "trace_pass", params, **kw)


def publish(platform, trace):
    return platform.applications.read_plans.configure(*trace[:2], "admin", "trace_pass", trace[2])


def test_live_batch(platform, trace, tmp_path):
    gateway = platform.ctx.gateway_for(trace[0])
    assert not gateway.find_objects("PassRecord")
    data = run(platform, trace)
    assert [s["rows"] for s in data["meta"]["steps"]] == [2, 6]
    assert dict(reconcile(data, closed_batch=True)) == {"P001": "一致", "P006": "一致"}
    with closing(sqlite3.connect(tmp_path / "splits.db")) as db, db:
        db.execute("UPDATE splits SET amount=14.99 WHERE id='SPL-P001-SEC-A'")
    assert dict(reconcile(run(platform, trace), closed_batch=True))["P001"] == "差额 0.01"
    assert not gateway.find_objects("PassRecord")
    assert not gateway.find_objects("SplitResult")
    assert not platform.ctx.repo.list("projection", trace[0])
    events = [e for e in platform.ctx.audit.list(trace[0]) if e["action"] == "query.external"]
    assert len(events) == 2 and PARAMS["plate"] not in str(events)


def test_limits(platform, trace):
    trace[2].update(limit=1, max_related=2)
    publish(platform, trace)
    data = run(platform, trace)
    assert not data["meta"]["complete"]
    assert dict(reconcile(data, closed_batch=True)) == {"P001": "无法核对"}
    assert len(data["expand"][0]["objects"]) == 2
    next_page = run(platform, trace, cursor=data["meta"]["next_cursor"])
    assert next_page["objects"][0]["id"] == "P006"
    assert not next_page["meta"]["complete"]
    assert run(platform, trace, dict(PARAMS, plate="' OR 1=1 --"))["objects"] == []


def test_permissions(platform, trace):
    wid, aid, spec = trace
    platform.workspaces.add_member(wid, "reader", "viewer", "admin")
    with pytest.raises(AccessDeniedError):
        run(platform, trace, actor="reader")
    with pytest.raises(AccessDeniedError):
        platform.applications.read_plans.configure(wid, aid, "reader", "trace_pass", None)
    spec["readers"].append("reader")
    with pytest.raises(AccessDeniedError):
        run(platform, trace, actor="reader")
    publish(platform, trace)
    assert run(platform, trace, actor="reader")["objects"]
    with pytest.raises(AccessDeniedError):
        run(platform, trace, agent=True)


def test_agent(platform, trace):
    trace[2]["allow_agent"] = True
    publish(platform, trace)
    args = dict(alias="trace_pass", app_id=trace[1], params=PARAMS)
    platform.configure_llm(EchoLLMProvider([
        json.dumps({"think": "trace", "action": {"tool": "named_query", "args": args}}),
        '{"think":"done","answer":"ok"}']))
    platform.applications.add_agent(*trace[:2], "admin", "bot", goal="check")
    result = platform.applications.run_agent(*trace[:2], "admin", "bot")
    assert "P001" in str(result["steps"])


@pytest.mark.parametrize("params", [{}, dict(PARAMS, limit=5000), dict(PARAMS, plate=12)])
def test_parameters(platform, trace, params):
    with pytest.raises(ValidationError):
        run(platform, trace, params)


def test_source_change_and_unbind(platform, trace):
    wid, aid, spec = trace
    platform.data.update_source(wid, "admin", spec["root"]["source_id"], name="changed")
    with pytest.raises(ValidationError, match="republish"):
        run(platform, trace)
    publish(platform, trace)
    assert run(platform, trace)["objects"]
    platform.applications.read_plans.configure(wid, aid, "admin", "trace_pass", None)
    assert run(platform, trace, {})["objects"] == []


def test_schema_drift(platform, trace, tmp_path):
    path = tmp_path / "passes.db"
    path.rename(tmp_path / "offline.db")
    assert run(platform, trace, explain=True)["meta"]["steps"][1]["operation"] == "batch_lookup"
    with pytest.raises(ConnectorError):
        run(platform, trace)
    assert not path.exists()
    (tmp_path / "offline.db").rename(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("ALTER TABLE passes RENAME COLUMN fee TO missing")
    with pytest.raises(ValidationError, match="drift"):
        run(platform, trace)


def test_bad_plan_preserves_previous(platform, trace):
    trace[2]["root"]["id_field"] = 'pid"; DROP TABLE passes;--'
    with pytest.raises(ValidationError):
        publish(platform, trace)
    assert run(platform, trace)["objects"]


def test_http_static(http_server, platform):
    base, wid = http_server
    apps = platform.applications
    aid = apps.create(wid, "admin", "external")["id"]
    apps.add_query(wid, aid, "admin", "vehicles", "Vehicle")
    sid = platform.ctx.repo.list("datasource", wid)[0]["id"]
    path = f"/api/workspaces/{wid}/applications/{aid}"
    spec = {"root": {"source_id": sid, "asset": "vehicles", "id_field": "vid",
                     "object_type": "Vehicle", "filter": {"vid": "V001"},
                     "fields": [{"property": "plate", "source_field": "plate"}]},
            "readers": ["admin"]}
    status, body = http_post(base, path + "/read-plan", {"alias": "vehicles", "spec": spec})
    assert status == 200, body
    status, body = http_post(base, path + "/query", {"alias": "vehicles"})
    assert status == 200 and len(body["objects"]) == 1
    assert body["objects"][0]["properties"] == {"plate": "鲁A12345"}
    platform.applications.read_plans.configure(
        wid, aid, "admin", "vehicles", None)
    status, body = http_post(
        base, path + "/query", {"alias": "vehicles", "params": {"plate": "x"}})
    assert status == 409 and body["code"] == "query_not_configured"
    assert body["retryable"] is True


def test_cache_version_and_window(platform, trace, tmp_path):
    trace[2]["cache_seconds"] = 30
    publish(platform, trace)
    first = run(platform, trace)
    assert not first["meta"]["steps"][0]["cache_hit"]
    with closing(sqlite3.connect(tmp_path / "passes.db")) as db, db:
        db.execute("UPDATE passes SET fee=41 WHERE pid='P001'")
    assert run(platform, trace)["meta"]["steps"][0]["cache_hit"]
    publish(platform, trace)
    assert run(platform, trace)["objects"][0]["properties"]["fee"] == 41
    with pytest.raises(ValidationError):
        run(platform, trace, dict(PARAMS, end="2027-11-05"))


def test_masked_expansion_is_blocked(platform, trace, monkeypatch):
    original = platform.ctx.security.filter_objects

    def mask(*args, **kwargs):
        rows = original(*args, **kwargs)
        if kwargs["resource_type"] == "SplitResult":
            for row in rows:
                row["properties"]["pass_id"] = "***"
        return rows

    monkeypatch.setattr(platform.ctx.security, "filter_objects", mask)
    with pytest.raises(ValidationError, match="masked"):
        run(platform, trace)


@pytest.mark.parametrize("kind", ["mysql", "trino", "elasticsearch"])
def test_remote_profiles(platform, trace, monkeypatch, kind):
    from onto_platform.infrastructure.datasource import remote
    from unittest.mock import MagicMock

    wid, aid, spec = trace
    settings = {"workspace_id": wid, "kind": kind, "connection": {}}
    monkeypatch.setenv("ONTO_QUERY_PROFILES", json.dumps({"abc": settings}))
    with pytest.raises(ValidationError):
        remote.ProfileConnector(kind, {"profile": "abc"}, "wrong-workspace")
    captured = []
    if kind == "elasticsearch":
        def search(config, table, body, timeout):
            captured.append(body)
            return []
        monkeypatch.setattr(remote, "search", search)
    else:
        db = MagicMock()
        db.cursor.return_value.execute.side_effect = lambda sql, args: captured.append((sql, args))
        db.cursor.return_value.fetchall.return_value = []
        monkeypatch.setattr(remote, "connect", lambda *args: db)
    sid = platform.data.connect_source(
        wid, "admin", kind, kind, config={"profile": "abc"}, test_connection=False,
        assets=[{"name": "passes", "config": {"table": "passes"}}])["id"]
    spec["root"]["source_id"] = sid
    publish(platform, trace)
    assert run(platform, trace)["objects"] == []
    if kind == "elasticsearch":
        assert captured[-1]["size"] == 51
        assert {"term": {"plate": PARAMS["plate"]}} in captured[-1]["query"]["bool"]["filter"]
    else:
        sql, args = captured[-1]
        assert "ORDER BY" in sql and "LIMIT" in sql and PARAMS["plate"] not in sql
        assert args[-1] == 51 and PARAMS["plate"] in args


def test_rest_contract(monkeypatch):
    from unittest.mock import MagicMock
    from onto_platform.infrastructure.datasource.query import RestReader
    from onto_platform.ports.query import Scan
    reader = RestReader({"base_url": "https://example.invalid"},
                        {"path": "/passes", "protocol": "scan-v1"})
    opener = MagicMock()
    monkeypatch.setattr("urllib.request.build_opener", lambda *_: opener)
    response = opener.open.return_value.__enter__.return_value
    scan = Scan(("pid", "plate"), (("plate", "eq", "A"),), "pid", 10, 1)
    response.read.return_value = b'{"complete":true,"rows":[{"pid":"1","plate":"A"}]}'
    assert reader.scan(scan)[0]["pid"] == "1"
    response.read.return_value = b'{"complete":true,"rows":[{"pid":"1","plate":"B"}]}'
    with pytest.raises(ConnectorError):
        reader.scan(scan)
    response.read.return_value = b'{"complete":false,"rows":[]}'
    with pytest.raises(ConnectorError):
        reader.scan(scan)


def test_frontend_contract_uses_published_schema_and_hides_credentials(platform, trace):
    wid, aid, _ = trace
    plans = platform.applications.read_plans
    info = plans.catalog(wid, "admin")
    assert "PassRecord" in info["objects"]
    assert info["relations"]["split_of"]["target"] == "PassRecord"
    entry, = info["plans"]
    assert entry["app_id"] == aid and entry["targets"] == ["SplitResult"]
    assert {p["name"]: p["type"] for p in entry["inputs"]} == {
        "plate": "string", "start": "date", "end": "date"}
    assert not {"root", "source_id", "readers", "filter"} & entry.keys()
    platform.workspaces.add_member(wid, "guest", "viewer", "admin")
    denied, = plans.catalog(wid, "guest")["plans"]
    assert not denied["allowed"] and not denied["inputs"] and not denied["targets"]
    with pytest.raises(AccessDeniedError):
        plans.catalog(wid, "outsider")
    plans.configure(wid, aid, "admin", "trace_pass", None)
    assert not plans.catalog(wid, "admin")["plans"]


def compile_trace(platform, trace, actor="admin", **options):
    from onto_platform.application.smartui.bridge import compile_smart_ui
    wid, aid, _ = trace
    plan, = platform.applications.read_plans.catalog(wid, "admin")["plans"]
    query = dict(app_id=aid, alias="trace_pass", params=PARAMS, revision=plan["revision"])
    query.update(options)
    return compile_smart_ui(platform, wid, actor, "通行记录概览", ["viewer"],
                            external_query=query)


def test_external_smart_view_without_projection(platform, trace, tmp_path):
    wid = trace[0]
    data = compile_trace(platform, trace)
    assert data["compiled"]["ok"]
    assert data["compiled"]["bridge"]["dataSource"] == "external"
    assert "Mutation(" not in data["compiled"]["program"]
    assert not data["bundle"]["actionMeta"]
    identity = data["bundle"]["identity"]
    assert identity["objectType"] == "PassRecord"
    assert identity["passId"] in {"P001", "P006"}
    assert len(data["query"]["objects"]) == 2
    assert len(data["query"]["expand"][0]["objects"]) == 6
    assert len([n for n in data["bundle"]["relationship"]["nodes"]
                if n.get("type") == "SplitResult"]) == 3
    assert len([e for e in platform.ctx.audit.list(wid) if e["action"] == "query.external"]) == 1
    with closing(sqlite3.connect(tmp_path / "splits.db")) as db, db:
        db.execute("UPDATE splits SET amount=14.99 WHERE id='SPL-P001-SEC-A'")
    updated = compile_trace(platform, trace)
    assert dict(reconcile(updated["query"], closed_batch=True))["P001"] == "差额 0.01"
    assert not platform.ctx.gateway_for(wid).find_objects("PassRecord")
    assert not platform.ctx.repo.list("projection", wid)


def test_external_smart_view_boundaries(platform, trace):
    platform.workspaces.add_member(trace[0], "reader", "viewer", "admin")
    with pytest.raises(AccessDeniedError):
        compile_trace(platform, trace, actor="reader")
    with pytest.raises(ValidationError):
        compile_trace(platform, trace, revision="obsolete")
    empty = compile_trace(platform, trace, params=dict(PARAMS, plate="missing"))
    assert empty["compiled"] is None and empty["query"]["objects"] == []
    trace[2].update(limit=1, cache_seconds=30)
    publish(platform, trace)
    first = compile_trace(platform, trace)["query"]
    second = compile_trace(platform, trace, cursor=first["meta"]["next_cursor"])["query"]
    assert first["objects"][0]["id"] != second["objects"][0]["id"]
    assert compile_trace(platform, trace)["query"]["meta"]["steps"][0]["cache_hit"]
    trace[2]["readers"] = ["reader"]
    publish(platform, trace)
    with pytest.raises(AccessDeniedError):
        compile_trace(platform, trace)


def test_live_rule_evidence(platform, trace, tmp_path):
    from onto_platform.application.rule_usecases import RuleUseCases

    rules = RuleUseCases(platform.ctx)
    wid = trace[0]
    rule = rules.create(wid, "admin", "通行费阈值", "PassRecord", message="通行费高于阈值",
                        condition={"field": "fee", "op": "gt", "value": 40})
    assert not compile_trace(platform, trace)["bundle"]["rule"]["evaluations"]
    published = rules.publish(wid, "admin", rule["id"])
    for amount, hit in [(45, True), (20, False)]:
        with closing(sqlite3.connect(tmp_path / "passes.db")) as db, db:
            db.execute("UPDATE passes SET fee=?", (amount,))
        result = compile_trace(platform, trace)
        item, = result["bundle"]["rule"]["evaluations"]
        assert item["hit"] is hit
        assert item["version"] == published["version"]
        assert item["inputs"] == {"fee": amount}
        assert item["objectRef"] == "PassRecord/" + result["bundle"]["identity"]["passId"]
        assert not result["bundle"]["state"]["recommendations"]


def test_bound_multi_hop_query(platform, trace):
    from examples.highway_settlement.zero_etl import bind_route
    wid, aid, spec = trace
    plan = bind_route(platform, wid, aid, spec)
    gate = plan["joins"]["enters"]
    section = gate["joins"]["has_gantry"]
    result = platform.applications.run_query(wid, aid, "admin", "route", PARAMS)
    assert [s["rows"] for s in result["meta"]["steps"]] == [2, 1, 1]
    first, second = result["expand"]
    assert len(first["objects"]) == 2
    assert second["path"] == ["enters", "has_gantry"]
    assert second["objects"][0]["from"] == "Gantry/G-A1"
    assert second["objects"][0]["object"]["id"] == "SEC-A"
    section["joins"] = {"has_gantry": dict(direction="out", local="$id", remote="section_id",
                                           target=gate["target"])}
    with pytest.raises(ValidationError, match="cyclic"):
        platform.applications.read_plans.configure(wid, aid, "admin", "route", plan)


def test_cache_isolation_and_reauthorization(platform, trace, tmp_path, monkeypatch):
    wid = trace[0]
    platform.workspaces.add_member(wid, "reader", "viewer", "admin")
    trace[2].update(cache_seconds=60, readers=["admin", "reader"])
    publish(platform, trace)
    assert not run(platform, trace)["meta"]["steps"][0]["cache_hit"]
    assert run(platform, trace)["meta"]["steps"][0]["cache_hit"]
    assert not run(platform, trace, actor="reader")["meta"]["steps"][0]["cache_hit"]
    assert not run(platform, trace, dict(PARAMS, plate="unknown"))["meta"]["steps"][0]["cache_hit"]
    other = tmp_path / "other"
    other.mkdir()
    another = setup(platform, other)
    another[2]["cache_seconds"] = 60
    publish(platform, another)
    assert not run(platform, another)["meta"]["steps"][0]["cache_hit"]
    original = platform.ctx.security.filter_objects

    def revoked(workspace, actor, rows, **kwargs):
        if actor == "reader" and rows:
            raise AccessDeniedError("revoked")
        return original(workspace, actor, rows, **kwargs)

    monkeypatch.setattr(platform.ctx.security, "filter_objects", revoked)
    with pytest.raises(AccessDeniedError, match="revoked"):
        compile_trace(platform, trace, actor="reader")


def test_read_outcomes_distinguish_empty_and_explain(platform, trace):
    data = run(platform, trace)
    assert data["objects"] and data["meta"]["outcome"] == "ok"
    assert data["meta"]["complete"] is True
    empty = run(platform, trace, dict(PARAMS, plate="not-present"))
    assert empty["objects"] == []
    assert all(edge["objects"] == [] for edge in empty["expand"])
    assert empty["meta"]["outcome"] == "empty"
    assert empty["meta"]["complete"] is True
    plan = run(platform, trace, explain=True)
    assert plan["objects"] == [] and plan["meta"]["outcome"] == "explain"
    assert all("rows" not in step for step in plan["meta"]["steps"])
    events = [e for e in platform.ctx.audit.list(trace[0])
              if e["action"] == "query.external"]
    assert [event["detail"]["status"] for event in events] == ["ok", "ok", "ok"]


def test_read_failure_codes_and_audit_do_not_echo_predicates(platform, trace):
    wid, aid, spec = trace
    platform.workspaces.add_member(wid, "reader", "viewer", "admin")
    with pytest.raises(AccessDeniedError) as denied:
        run(platform, trace, actor="reader")
    assert classify(denied.value)["code"] == "access_denied"

    platform.applications.read_plans.configure(wid, aid, "admin", "trace_pass", None)
    with pytest.raises(QueryNotConfiguredError) as missing:
        run(platform, trace, {"plate": "PRIVATE-PLATE-VALUE"})
    assert classify(missing.value)["code"] == "query_not_configured"
    assert classify(missing.value)["retryable"] is True

    publish(platform, trace)
    platform.data.update_source(wid, "admin", spec["root"]["source_id"], name="changed")
    with pytest.raises(QueryBindingChangedError) as changed:
        run(platform, trace)
    assert classify(changed.value)["code"] == "query_binding_changed"
    assert "republish" in str(changed.value)

    events = [e for e in platform.ctx.audit.list(wid)
              if e["action"] == "query.external"]
    failures = [e["detail"] for e in events if e["detail"].get("status") == "failed"]
    assert [item["error_code"] for item in failures] == [
        "access_denied", "query_binding_changed"]
    assert all("PRIVATE-PLATE-VALUE" not in str(item) for item in failures)


def test_source_timeout_is_a_typed_retryable_failure(platform, trace, monkeypatch):
    from onto_platform.infrastructure.datasource.query import SQLiteReader

    def timeout(self, request):
        raise TimeoutError("simulated driver timeout PRIVATE-PLATE-VALUE")

    monkeypatch.setattr(SQLiteReader, "scan", timeout)
    with pytest.raises(QuerySourceTimeoutError) as failed:
        run(platform, trace)
    details = classify(failed.value)
    assert details["code"] == "query_source_timeout"
    assert details["http_status"] == 504 and details["retryable"] is True
    assert "PRIVATE-PLATE-VALUE" not in str(failed.value)
    event, = [e for e in platform.ctx.audit.list(trace[0])
              if e["action"] == "query.external"]
    assert event["detail"]["status"] == "failed"
    assert event["detail"]["error_code"] == "query_source_timeout"
    assert "PRIVATE-PLATE-VALUE" not in str(event)


def test_source_field_drift_has_its_own_error(platform, trace, tmp_path):
    path = tmp_path / "passes.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("ALTER TABLE passes RENAME COLUMN fee TO missing")
    with pytest.raises(QueryFieldMismatchError, match="missing") as failed:
        run(platform, trace)
    assert classify(failed.value)["code"] == "query_field_mismatch"
    assert classify(failed.value)["retryable"] is False
    event, = [e for e in platform.ctx.audit.list(trace[0])
              if e["action"] == "query.external"]
    assert event["detail"]["error_code"] == "query_field_mismatch"


def test_remote_timeouts_do_not_become_generic_connector_errors(monkeypatch):
    from onto_platform.infrastructure.datasource import remote

    fake = types.ModuleType("pymysql")

    def connect(**kwargs):
        raise TimeoutError("read timeout while connecting")

    fake.connect = connect
    monkeypatch.setitem(sys.modules, "pymysql", fake)
    with pytest.raises(QuerySourceTimeoutError):
        remote.connect("mysql", {"host": "fixture"}, 1)

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, limit):
            return b'{"timed_out":true,"_shards":{"failed":0},"hits":{"hits":[]}}'

    class Opener:
        def open(self, *args, **kwargs):
            return Response()

    monkeypatch.setattr("urllib.request.build_opener", lambda *_: Opener())
    with pytest.raises(QuerySourceTimeoutError):
        remote.search({"base_url": "https://example.invalid"}, "passes",
                      {"size": 1}, 1)
