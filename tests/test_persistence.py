"""Persistence: memory vs sqlite repositories, code store, audit log。"""

from __future__ import annotations

from onto_platform.bootstrap import PlatformConfig, build_platform
from onto_platform.infrastructure.persistence.file_code_store import FileCodeStore
from onto_platform.infrastructure.persistence.memory_repo import (
    InMemoryAuditLog,
    InMemoryRepository,
)
from onto_platform.infrastructure.persistence.sqlite_repo import (
    SqliteAuditLog,
    SqliteRepository,
)


def test_memory_repository_roundtrip():
    repo = InMemoryRepository()
    repo.put("ontology", "w1", "o1", {"name": "traffic"})
    assert repo.get("ontology", "w1", "o1") == {"name": "traffic"}
    assert repo.list("ontology", "w1") == [{"name": "traffic"}]
    assert repo.list("ontology", "w2") == []
    repo.put("ontology", "w1", "o1", {"name": "traffic2"})
    assert repo.get("ontology", "w1", "o1") == {"name": "traffic2"}
    assert repo.delete("ontology", "w1", "o1") is True
    assert repo.delete("ontology", "w1", "o1") is False


def test_sqlite_repository_roundtrip(tmp_path, request):
    repo = SqliteRepository(str(tmp_path / "p.db"))
    request.addfinalizer(repo.close)
    repo.put("ontology", "w1", "o1", {"name": "交通", "objects": {"A": {}}})
    assert repo.get("ontology", "w1", "o1") == {"name": "交通", "objects": {"A": {}}}
    assert repo.list("ontology", "w1") == [{"name": "交通", "objects": {"A": {}}}]


def test_sqlite_and_memory_repositories_agree(tmp_path, request):
    docs = [{"kind": "ontology", "id": "o1", "data": {"name": "a"}},
            {"kind": "ontology", "id": "o2", "data": {"name": "b"}}]
    persistent = SqliteRepository(str(tmp_path / "q.db"))
    request.addfinalizer(persistent.close)
    for repo in (InMemoryRepository(), persistent):
        for doc in docs:
            repo.put(doc["kind"], "w1", doc["id"], doc["data"])
        assert {d["name"] for d in repo.list("ontology", "w1")} == {"a", "b"}


def test_audit_logs(tmp_path, request):
    persistent = SqliteAuditLog(str(tmp_path / "a.db"))
    request.addfinalizer(persistent.close)
    for log in (InMemoryAuditLog(), persistent):
        log.append({"ts": "t1", "actor": "admin", "workspace_id": "w1",
                    "action": "x", "target": "y", "detail": {"k": 1}})
        log.append({"ts": "t2", "actor": "bob", "workspace_id": "w2",
                    "action": "z", "target": "w", "detail": {}})
        assert len(log.list("w1")) == 1
        assert len(log.list()) == 2
        assert log.list(limit=1)[0]["action"] == "z"  # newest first


def test_file_code_store(tmp_path):
    store = FileCodeStore(tmp_path / "code")
    path = store.put("ws1/Vehicle.recharge", "def execute(ctx):\n    return 1\n")
    assert path.endswith(".py")
    assert "def execute" in open(path, encoding="utf-8").read()


def test_sqlite_platform_end_to_end(tmp_path):
    """The whole platform works over sqlite persistence."""
    db = str(tmp_path / "platform.db")
    platform = build_platform(PlatformConfig(store="sqlite", db_path=db))
    ws = platform.workspaces.create("制造运营", actor="admin")
    platform.ontologies.create(ws["id"], "manufacturing", actor="admin")
    platform.ontologies.upsert_object(
        ws["id"], "admin", "Equipment",
        properties=[{"name": "code", "type": "string"}])
    platform.ontologies.publish(ws["id"], "admin")
    platform.close()
    # a second platform instance over the same db sees the same world
    platform2 = build_platform(PlatformConfig(store="sqlite", db_path=db))
    ontology = platform2.ontologies.get(ws["id"], "admin")
    assert ontology["objects"]["Equipment"]["properties"]["code"]["type"] == "string"
    assert platform2.ontologies.describe_runtime(ws["id"], "admin")["objects"]
    platform2.close()


def test_sqlite_audit_joins_the_repository_transaction(tmp_path):
    """Audit rows in a repository transaction must not deadlock the file."""
    db = str(tmp_path / "audit.db")
    platform = build_platform(PlatformConfig(store="sqlite", db_path=db))
    workspace_id = platform.workspaces.create("审计", actor="admin")["id"]
    with platform.ctx.transaction():
        platform.ctx.save("marker", {"id": "m1",
                                     "workspace_id": workspace_id,
                                     "value": 1})
        platform.ctx.audit_event("admin", workspace_id, "marker.created",
                                 "m1", {"value": 1})
    rows = platform.ctx.audit.list(workspace_id)
    assert rows and rows[0]["action"] == "marker.created"
    assert rows[0]["detail"] == {"value": 1}
    platform.close()
    # the closed handle can be reopened and still shows the committed pair
    reopened = build_platform(PlatformConfig(store="sqlite", db_path=db))
    assert reopened.ctx.repo.get("marker", workspace_id, "m1") == {
        "id": "m1", "workspace_id": workspace_id, "value": 1}
    assert reopened.ctx.audit.list(workspace_id)[0]["action"] == "marker.created"
    reopened.close()


def test_platform_shutdown_closes_both_runtime_rings_without_deleting_state(tmp_path):
    from contextlib import closing
    from concurrent.futures import ThreadPoolExecutor
    import sqlite3
    import pytest
    from onto_platform.errors import ValidationError
    from conftest import seed_workspace

    config = PlatformConfig(store="sqlite", db_path=str(tmp_path / "platform.db"),
                            runtime_data_dir=str(tmp_path / "runtime"))
    with closing(build_platform(config)) as p:
        w = seed_workspace(p)
        provider = p.ctx.gateways
        live = p.ctx.gateway_for(w)
        with ThreadPoolExecutor(max_workers=6) as workers:
            copies = list(workers.map(lambda _: provider.for_workspace(w, {}, ring="canary"), range(12)))
        assert len({id(g) for g in copies}) == 1
        assert live is not copies[0]
        handles = [g._store._conn for g in (live, copies[0])]
    p.close()
    for conn in handles:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
    with pytest.raises(ValidationError, match="closed"):
        provider.for_workspace(w, {})
    with closing(build_platform(config)) as reopened:
        restored = reopened.ctx.gateway_for(w)
        assert restored.get_object("Vehicle/V001")["properties"]["balance"] == 100

