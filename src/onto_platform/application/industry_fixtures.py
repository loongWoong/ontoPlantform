"""Frozen cross-industry evaluation fixtures (next-ai M10.1).

The datasets are deliberately small, deterministic and independent from the
vehicle/toll examples: one toll-settlement window, one finance-lease portfolio
and one equipment-maintenance shift.  Each fixture carries its own roles, time
window, input snapshot, independently written oracle, expected rejection,
before/after disposition state and cleanup recipe.

``freeze`` makes an immutable, content-addressed manifest.  Creating a new
revision never overwrites an older manifest: old reports keep resolving to the
exact dataset and oracle they were produced from.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
from typing import Any

from ..errors import AccessDeniedError, NotFoundError, ValidationError
from ..ports.runtime import LinkAssert, ObjectUpsert, SemanticDelta

FIXTURE_SCHEMA = "onto.industry-fixture/1"
MANIFEST_KIND = "industry_fixture_manifest"


def _prop(name: str, kind: str, *, required: bool = False) -> dict:
    row = {"name": name, "type": kind}
    if required:
        row["required"] = True
    return row


def _object(name: str, description: str, identity: str,
            properties: list[dict]) -> dict:
    return {"name": name, "description": description, "identity": [identity],
            "properties": properties}


HIGHWAY_TOLL = {
    "dataset_ref": "industry.highway_toll",
    "oracle_ref": "oracle.highway_toll",
    "revision": "2026-06-08.1",
    "workspace_name": "行业样本 · 高速收费",
    "description": "同一收费窗口内的站点流水、异常识别与复核处置",
    "as_of": "2026-06-08T00:00:00+08:00",
    "window": {"from": "2026-06-01T00:00:00+08:00",
               "to": "2026-06-08T00:00:00+08:00"},
    "roles": {"reviewer": "editor", "auditor": "viewer"},
    "ontology": {
        "name": "highway-toll-fixture",
        "description": "高速收费异常样本：站点流水归属运营单位",
        "objects": [
            _object("Operator", "通行费归属的运营单位", "operator_id", [
                _prop("operator_id", "string", required=True),
                _prop("name", "string"),
            ]),
            _object("TollRecord", "一条站点通行流水（金额单位为分）", "record_id", [
                _prop("record_id", "string", required=True),
                _prop("operator_id", "string"),
                _prop("operator_name", "string"),
                _prop("site_id", "string"),
                _prop("serial_no", "string"),
                _prop("occurred_at", "datetime"),
                _prop("amount_cents", "integer"),
                _prop("review_status", "string"),
            ]),
        ],
        "relations": [
            {"name": "has_record", "source": "Operator", "target": "TollRecord",
             "description": "运营单位拥有通行流水"},
        ],
    },
    "records": [
        {"type": "Operator", "id": "OP-A", "properties": {"operator_id": "OP-A", "name": "甲"}},
        {"type": "Operator", "id": "OP-B", "properties": {"operator_id": "OP-B", "name": "乙"}},
        {"type": "Operator", "id": "OP-C", "properties": {"operator_id": "OP-C", "name": "丙"}},
        {"type": "TollRecord", "id": "S1-01", "properties": {
            "record_id": "S1-01", "operator_id": "OP-A", "operator_name": "甲",
            "site_id": "S1", "serial_no": "01",
            "occurred_at": "2026-06-01T00:00:00+08:00", "amount_cents": 600000,
            "review_status": "pending"}},
        {"type": "TollRecord", "id": "S2-01", "properties": {
            "record_id": "S2-01", "operator_id": "OP-A", "operator_name": "甲",
            "site_id": "S2", "serial_no": "01",
            "occurred_at": "2026-06-02T00:00:00+08:00", "amount_cents": 500000,
            "review_status": "pending"}},
        {"type": "TollRecord", "id": "S3-02", "properties": {
            "record_id": "S3-02", "operator_id": "OP-B", "operator_name": "乙",
            "site_id": "S3", "serial_no": "02",
            "occurred_at": "2026-06-03T00:00:00+08:00", "amount_cents": 1000000,
            "review_status": "pending"}},
        {"type": "TollRecord", "id": "S4-03", "properties": {
            "record_id": "S4-03", "operator_id": "OP-C", "operator_name": "丙",
            "site_id": "S4", "serial_no": "03",
            "occurred_at": "2026-06-07T00:00:00+08:00", "amount_cents": 1200000,
            "review_status": "pending"}},
        {"type": "TollRecord", "id": "S3-04", "properties": {
            "record_id": "S3-04", "operator_id": "OP-B", "operator_name": "乙",
            "site_id": "S3", "serial_no": "04",
            "occurred_at": "2026-06-08T00:00:00+08:00", "amount_cents": 900000,
            "review_status": "pending"}},
    ],
    "links": [
        {"relation": "has_record", "source": "Operator/OP-A", "target": "TollRecord/S1-01"},
        {"relation": "has_record", "source": "Operator/OP-A", "target": "TollRecord/S2-01"},
        {"relation": "has_record", "source": "Operator/OP-B", "target": "TollRecord/S3-02"},
        {"relation": "has_record", "source": "Operator/OP-C", "target": "TollRecord/S4-03"},
        {"relation": "has_record", "source": "Operator/OP-B", "target": "TollRecord/S3-04"},
    ],
    "rule": {
        "name": "单笔大额通行异常",
        "object_type": "TollRecord",
        "condition": {"field": "amount_cents", "op": "gte", "value": 1000000},
        "severity": "warning",
        "message": "单笔通行金额达到一万元，需复核",
    },
    "action": {
        "key": "review", "name": "异常通行复核", "target_type": "TollRecord",
        "description": "把待复核的异常流水标记为已复核",
        "target": "TollRecord/S3-02",
        "source": (
            "def execute(ctx):\n"
            "    obj = ctx.object()\n"
            "    ctx.set(obj.ref, 'review_status', 'approved')\n"
            "    return {'record_id': obj.get('record_id'), 'review_status': 'approved'}\n"
        ),
        "expected_output": {"record_id": "S3-02", "review_status": "approved"},
    },
    "oracle": {
        "query": {
            "object_type": "TollRecord",
            # Runtime datetimes are normalised to UTC; these are the exact
            # Beijing-window boundaries converted to UTC before the query.
            "filters": {"occurred_at__gte": "2026-05-31T16:00:00+00:00",
                        "occurred_at__lt": "2026-06-07T16:00:00+00:00"},
            "expected_ids": ["S1-01", "S2-01", "S3-02", "S4-03"],
            "expected_total": 4,
            "group_by": "operator_name", "sum_field": "amount_cents",
            "expected_groups": {"甲": 1100000, "乙": 1000000, "丙": 1200000},
        },
        "rule_hits": ["S3-02", "S4-03"],
        "action": {
            "before": {"review_status": "pending"},
            "after": {"review_status": "approved"},
        },
        "expected_rejects": [{
            "actor": "auditor", "operation": "capabilities.invoke",
            "target": "TollRecord/S3-02", "args": {},
            "reason": "viewer cannot invoke a write capability",
        }],
    },
    "cleanup": ["workspaces.reset(confirm=True, confirm_name=<workspace name>)",
                "workspaces.delete(confirm=True)"],
}


FINANCE_LEASE = {
    "dataset_ref": "industry.finance_lease",
    "oracle_ref": "oracle.finance_lease",
    "revision": "2026-03-31.1",
    "workspace_name": "行业样本 · 融资租赁",
    "description": "融资租赁合同的逾期风险识别与复核处置",
    "as_of": "2026-03-31T00:00:00+08:00",
    "window": {"from": "2025-01-01T00:00:00+08:00",
               "to": "2026-03-31T23:59:59+08:00"},
    "roles": {"reviewer": "editor", "auditor": "viewer"},
    "ontology": {
        "name": "finance-lease-fixture",
        "description": "融资租赁样本：承租企业、租赁物、合同与处置",
        "objects": [
            _object("Lessee", "承租企业", "lessee_id", [
                _prop("lessee_id", "string", required=True),
                _prop("name", "string"),
            ]),
            _object("Equipment", "租赁物", "equipment_id", [
                _prop("equipment_id", "string", required=True),
                _prop("name", "string"),
            ]),
            _object("LeaseContract", "融资租赁合同", "contract_id", [
                _prop("contract_id", "string", required=True),
                _prop("lessee_id", "string"),
                _prop("equipment_id", "string"),
                _prop("contract_amount", "integer"),
                _prop("overdue_days", "integer"),
                _prop("status", "string"),
                _prop("risk_level", "string"),
                _prop("review_status", "string"),
            ]),
        ],
        "relations": [
            {"name": "leases", "source": "LeaseContract", "target": "Equipment",
             "description": "合同租赁物"},
            {"name": "belongs_to_lessee", "source": "LeaseContract", "target": "Lessee",
             "description": "合同承租企业"},
        ],
    },
    "records": [
        {"type": "Lessee", "id": "L1", "properties": {"lessee_id": "L1", "name": "华北制造"}},
        {"type": "Lessee", "id": "L2", "properties": {"lessee_id": "L2", "name": "华东物流"}},
        {"type": "Equipment", "id": "E1", "properties": {"equipment_id": "E1", "name": "数控机床"}},
        {"type": "Equipment", "id": "E2", "properties": {"equipment_id": "E2", "name": "冷链机组"}},
        {"type": "LeaseContract", "id": "C-001", "properties": {
            "contract_id": "C-001", "lessee_id": "L1", "equipment_id": "E1",
            "contract_amount": 1200000, "overdue_days": 0, "status": "active",
            "risk_level": "low", "review_status": "pending"}},
        {"type": "LeaseContract", "id": "C-002", "properties": {
            "contract_id": "C-002", "lessee_id": "L2", "equipment_id": "E2",
            "contract_amount": 800000, "overdue_days": 45, "status": "overdue",
            "risk_level": "high", "review_status": "pending"}},
        {"type": "LeaseContract", "id": "C-003", "properties": {
            "contract_id": "C-003", "lessee_id": "L1", "equipment_id": "E2",
            "contract_amount": 600000, "overdue_days": 12, "status": "overdue",
            "risk_level": "medium", "review_status": "pending"}},
    ],
    "links": [
        {"relation": "leases", "source": "LeaseContract/C-001", "target": "Equipment/E1"},
        {"relation": "leases", "source": "LeaseContract/C-002", "target": "Equipment/E2"},
        {"relation": "leases", "source": "LeaseContract/C-003", "target": "Equipment/E2"},
        {"relation": "belongs_to_lessee", "source": "LeaseContract/C-001", "target": "Lessee/L1"},
        {"relation": "belongs_to_lessee", "source": "LeaseContract/C-002", "target": "Lessee/L2"},
        {"relation": "belongs_to_lessee", "source": "LeaseContract/C-003", "target": "Lessee/L1"},
    ],
    "rule": {
        "name": "合同逾期风险",
        "object_type": "LeaseContract",
        "condition": {"field": "overdue_days", "op": "gte", "value": 30},
        "severity": "error",
        "message": "合同逾期达到三十天",
    },
    "action": {
        "key": "review", "name": "合同风险复核", "target_type": "LeaseContract",
        "description": "将高风险合同标记为已复核",
        "target": "LeaseContract/C-002",
        "source": (
            "def execute(ctx):\n"
            "    obj = ctx.object()\n"
            "    ctx.set(obj.ref, 'review_status', 'approved')\n"
            "    return {'contract_id': obj.get('contract_id'), 'review_status': 'approved'}\n"
        ),
        "expected_output": {"contract_id": "C-002", "review_status": "approved"},
    },
    "oracle": {
        "query": {
            "object_type": "LeaseContract",
            "filters": {"status": "overdue"},
            "expected_ids": ["C-002", "C-003"],
            "expected_total": 2,
        },
        "rule_hits": ["C-002"],
        "action": {
            "before": {"risk_level": "high", "review_status": "pending"},
            "after": {"risk_level": "high", "review_status": "approved"},
        },
        "expected_rejects": [{
            "actor": "auditor", "operation": "capabilities.invoke",
            "target": "LeaseContract/C-002", "args": {},
            "reason": "viewer cannot invoke a write capability",
        }],
    },
    "cleanup": ["workspaces.reset(confirm=True, confirm_name=<workspace name>)",
                "workspaces.delete(confirm=True)"],
}


EQUIPMENT_MAINTENANCE = {
    "dataset_ref": "industry.equipment_maintenance",
    "oracle_ref": "oracle.equipment_maintenance",
    "revision": "2026-02-03.1",
    "workspace_name": "行业样本 · 设备运维",
    "description": "设备温升告警识别与运维处置",
    "as_of": "2026-02-03T09:00:00+08:00",
    "window": {"from": "2026-02-01T00:00:00+08:00",
               "to": "2026-02-03T09:00:00+08:00"},
    "roles": {"reviewer": "editor", "auditor": "viewer"},
    "ontology": {
        "name": "equipment-maintenance-fixture",
        "description": "设备运维样本：站点、设备与工单",
        "objects": [
            _object("Site", "设备所在站点", "site_id", [
                _prop("site_id", "string", required=True),
                _prop("name", "string"),
            ]),
            _object("Equipment", "运行中的设备", "equipment_id", [
                _prop("equipment_id", "string", required=True),
                _prop("name", "string"),
                _prop("site_id", "string"),
                _prop("status", "string"),
                _prop("temperature", "number"),
                _prop("review_status", "string"),
            ]),
            _object("MaintenanceOrder", "设备运维工单", "order_id", [
                _prop("order_id", "string", required=True),
                _prop("equipment_id", "string"),
                _prop("description", "string"),
                _prop("status", "string"),
            ]),
        ],
        "relations": [
            {"name": "located_at", "source": "Equipment", "target": "Site",
             "description": "设备位于站点"},
            {"name": "has_order", "source": "Equipment", "target": "MaintenanceOrder",
             "description": "设备关联维修工单"},
        ],
    },
    "records": [
        {"type": "Site", "id": "SITE-1", "properties": {"site_id": "SITE-1", "name": "东区机房"}},
        {"type": "Site", "id": "SITE-2", "properties": {"site_id": "SITE-2", "name": "西区冷库"}},
        {"type": "Equipment", "id": "DEV-001", "properties": {
            "equipment_id": "DEV-001", "name": "冷机 A", "site_id": "SITE-1",
            "status": "warning", "temperature": 8.4, "review_status": "pending"}},
        {"type": "Equipment", "id": "DEV-002", "properties": {
            "equipment_id": "DEV-002", "name": "冷机 B", "site_id": "SITE-2",
            "status": "normal", "temperature": 4.2, "review_status": "pending"}},
        {"type": "MaintenanceOrder", "id": "MO-001", "properties": {
            "order_id": "MO-001", "equipment_id": "DEV-001",
            "description": "检查冷凝器温升", "status": "open"}},
    ],
    "links": [
        {"relation": "located_at", "source": "Equipment/DEV-001", "target": "Site/SITE-1"},
        {"relation": "located_at", "source": "Equipment/DEV-002", "target": "Site/SITE-2"},
        {"relation": "has_order", "source": "Equipment/DEV-001",
         "target": "MaintenanceOrder/MO-001"},
    ],
    "rule": {
        "name": "设备温升异常",
        "object_type": "Equipment",
        "condition": {"field": "temperature", "op": "gte", "value": 8},
        "severity": "warning",
        "message": "设备温度达到 8 摄氏度，需处置",
    },
    "action": {
        "key": "triage", "name": "设备运维处置", "target_type": "Equipment",
        "description": "将告警设备标记为已处置",
        "target": "Equipment/DEV-001",
        "source": (
            "def execute(ctx):\n"
            "    obj = ctx.object()\n"
            "    ctx.set(obj.ref, 'review_status', 'approved')\n"
            "    return {'equipment_id': obj.get('equipment_id'), 'review_status': 'approved'}\n"
        ),
        "expected_output": {"equipment_id": "DEV-001", "review_status": "approved"},
    },
    "oracle": {
        "query": {
            "object_type": "Equipment",
            "filters": {"status": "warning"},
            "expected_ids": ["DEV-001"],
            "expected_total": 1,
        },
        "rule_hits": ["DEV-001"],
        "action": {
            "before": {"status": "warning", "review_status": "pending"},
            "after": {"status": "warning", "review_status": "approved"},
        },
        "expected_rejects": [{
            "actor": "auditor", "operation": "capabilities.invoke",
            "target": "Equipment/DEV-001", "args": {},
            "reason": "viewer cannot invoke a write capability",
        }],
    },
    "cleanup": ["workspaces.reset(confirm=True, confirm_name=<workspace name>)",
                "workspaces.delete(confirm=True)"],
}


FIXTURES: dict[str, dict] = {
    fixture["dataset_ref"]: fixture
    for fixture in (HIGHWAY_TOLL, FINANCE_LEASE, EQUIPMENT_MAINTENANCE)
}
_FIXTURE_ALIASES = {
    "highway": "industry.highway_toll",
    "highway_toll": "industry.highway_toll",
    "toll": "industry.highway_toll",
    "finance": "industry.finance_lease",
    "finance_lease": "industry.finance_lease",
    "lease": "industry.finance_lease",
    "equipment": "industry.equipment_maintenance",
    "equipment_maintenance": "industry.equipment_maintenance",
    "maintenance": "industry.equipment_maintenance",
}


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _resolve(ref: str, *, oracle: bool = False) -> tuple[str, dict]:
    if not isinstance(ref, str) or not ref.strip():
        raise ValidationError("dataset_ref and oracle_ref must be non-empty strings")
    text = ref.strip().lower().replace("/", ".").replace("-", "_")
    if text in FIXTURES:
        return text, FIXTURES[text]
    alias = _FIXTURE_ALIASES.get(text)
    if alias:
        return alias, FIXTURES[alias]
    tail = text.split(".")[-1]
    alias = _FIXTURE_ALIASES.get(tail, tail)
    if alias in FIXTURES:
        return alias, FIXTURES[alias]
    raise ValidationError(f"unknown industry fixture reference: {ref!r}")


def _dataset_payload(fixture: dict) -> dict:
    return {key: fixture[key] for key in (
        "dataset_ref", "revision", "workspace_name", "description", "as_of",
        "window", "roles", "ontology", "records", "links", "rule", "action",
        "cleanup",
    )}


def fixture_contract() -> dict:
    return {
        "schema": FIXTURE_SCHEMA,
        "freeze": "fixture.freeze(dataset_ref, oracle_ref, revision) -> manifest_ref",
        "dataset_refs": sorted(FIXTURES),
        "oracle_refs": sorted(fixture["oracle_ref"] for fixture in FIXTURES.values()),
        "fields": ["roles", "as_of", "window", "ontology", "records", "links",
                   "rule", "action", "oracle", "cleanup"],
        "oracle_sections": ["query", "rule_hits", "action", "expected_rejects"],
        "errors": ["unknown_ref", "oracle_mismatch", "revision_required"],
        "permission": "platform-level offline evaluator (not a workspace user API)",
    }


class IndustryFixtures:
    """Composition-root service for freeze, verification and cleanup."""

    def __init__(self, ctx: Any, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def freeze(self, dataset_ref: str, oracle_ref: str, revision: str | None = None,
               actor: str = "admin") -> str:
        key, fixture = _resolve(dataset_ref)
        oracle_key, oracle_fixture = _resolve(oracle_ref, oracle=True)
        if oracle_key != key:
            raise ValidationError(
                f"oracle_ref {oracle_ref!r} does not belong to fixture {key!r}")
        if revision is None:
            revision = fixture["revision"]
        revision = str(revision).strip()
        if not revision:
            raise ValidationError("revision is required")
        payload = {
            "schema": FIXTURE_SCHEMA, "dataset_ref": key,
            "oracle_ref": oracle_fixture["oracle_ref"], "revision": revision,
            "dataset": _dataset_payload(fixture), "oracle": deepcopy(fixture["oracle"]),
        }
        digest = _digest(payload)
        manifest_ref = f"fixture://{key}@{revision}#{digest[:20]}"
        # Fixture manifests are platform-level evaluation artifacts, not
        # workspace business data.  The governed repo intentionally pins most
        # reads to the current workspace, so use its documented fixtures/
        # migrations escape hatch instead of leaking a prior actor scope.
        raw = self._ctx.repo.raw
        existing = raw.get(MANIFEST_KIND, None, manifest_ref)
        if existing is not None:
            return manifest_ref
        row = {
            "id": manifest_ref, "schema": FIXTURE_SCHEMA,
            "dataset_ref": key, "oracle_ref": oracle_fixture["oracle_ref"],
            "revision": revision, "digest": digest,
            "input_digest": _digest(_dataset_payload(fixture)),
            "oracle_digest": _digest(fixture["oracle"]),
            "input_snapshot_counts": {
                "objects": len(fixture["records"]), "links": len(fixture["links"]),
                "rules": 1, "actions": 1,
            },
            "manifest": payload, "actor": actor,
        }
        with self._ctx.transaction():
            raw.put(MANIFEST_KIND, None, manifest_ref, row)
        return manifest_ref

    def get(self, manifest_ref: str, actor: str = "admin") -> dict:
        row = self._ctx.repo.raw.get(MANIFEST_KIND, None, manifest_ref)
        if row is None:
            raise NotFoundError(f"industry fixture manifest not found: {manifest_ref!r}")
        return row

    def seed(self, dataset_ref: str, actor: str = "admin") -> dict:
        key, fixture = _resolve(dataset_ref)
        return _seed(self._platform, fixture, actor=actor)

    def verify(self, dataset_ref: str, revision: str | None = None,
               actor: str = "admin", cleanup: bool = True) -> dict:
        key, fixture = _resolve(dataset_ref)
        manifest_ref = self.freeze(key, fixture["oracle_ref"], revision, actor=actor)
        context = _seed(self._platform, fixture, actor=actor)
        try:
            result = _verify(self._platform, fixture, context, actor=actor)
        finally:
            if cleanup:
                result_cleanup = self.cleanup(
                    context["workspace_id"], context["workspace_name"], actor=actor)
                if "result" in locals():
                    result["cleanup"] = result_cleanup
            else:
                result_cleanup = None
        result["manifest_ref"] = manifest_ref
        result["dataset_ref"] = key
        result["revision"] = str(revision or fixture["revision"])
        return result

    def cleanup(self, workspace_id: str, workspace_name: str,
                actor: str = "admin") -> dict:
        reset = self._platform.workspaces.reset(
            workspace_id, actor, confirm=True, confirm_name=workspace_name)
        deleted = self._platform.workspaces.delete(
            workspace_id, actor, confirm=True)
        return {"workspace_id": workspace_id, "reset": reset.get("reset"),
                "deleted": deleted.get("deleted")}


def _seed(platform: Any, fixture: dict, *, actor: str = "admin") -> dict:
    workspace = platform.workspaces.create(
        fixture["workspace_name"], actor=actor, description=fixture["description"])
    wid = workspace["id"]
    ontology = fixture["ontology"]
    platform.ontologies.create(wid, ontology["name"], actor=actor,
                               description=ontology["description"])
    for spec in ontology["objects"]:
        platform.ontologies.upsert_object(
            wid, actor, spec["name"], properties=spec["properties"],
            description=spec["description"], identity=spec["identity"])
    for relation in ontology["relations"]:
        platform.ontologies.upsert_relation(
            wid, actor, relation["name"], relation["source"], relation["target"],
            description=relation["description"])
    platform.ontologies.publish(wid, actor)
    for member, role in fixture["roles"].items():
        platform.workspaces.add_member(wid, member, role, actor=actor)

    gateway = platform.ctx.gateway_for(wid)
    gateway.apply_delta(SemanticDelta(
        upserts=tuple(ObjectUpsert(type=row["type"], id=row["id"],
                                    properties=deepcopy(row["properties"]))
                      for row in fixture["records"]),
        links=tuple(LinkAssert(relation=row["relation"], source=row["source"],
                               target=row["target"]) for row in fixture["links"]),
    ))

    rule_spec = fixture["rule"]
    rule = platform.rules.create(
        wid, actor, rule_spec["name"], rule_spec["object_type"],
        deepcopy(rule_spec["condition"]), description=rule_spec["message"],
        severity=rule_spec["severity"], message=rule_spec["message"])
    platform.rules.publish(wid, actor, rule["id"])

    action_spec = fixture["action"]
    capability = platform.capabilities.create(
        wid, actor, key=action_spec["key"], name=action_spec["name"],
        target_type=action_spec["target_type"],
        description=action_spec["description"], inputs=[],
        implementation={"kind": "python", "source": action_spec["source"]})
    platform.capabilities.publish(wid, capability["id"], actor)
    return {"workspace_id": wid, "workspace_name": fixture["workspace_name"],
            "dataset_ref": fixture["dataset_ref"], "fixture": fixture}


def _verify(platform: Any, fixture: dict, context: dict, *, actor: str) -> dict:
    wid = context["workspace_id"]
    oracle = fixture["oracle"]

    query = oracle["query"]
    query_result = platform.unified_objects(
        wid, actor, query["object_type"], filters=deepcopy(query.get("filters") or {}),
        limit=500)
    query_ids = sorted(str(row["object"]["id"]) for row in query_result["records"])
    query_ok = query_ids == sorted(query["expected_ids"]) \
        and query_result.get("total") == query["expected_total"]
    group_actual = None
    group_ok = True
    if query.get("group_by"):
        totals: dict[str, Any] = {}
        for row in query_result["records"]:
            props = row["object"].get("properties") or {}
            key = props.get(query["group_by"])
            totals[key] = totals.get(key, 0) + (props.get(query["sum_field"]) or 0)
        group_actual = totals
        group_ok = totals == query["expected_groups"]

    rule_result = platform.rules.evaluate(
        wid, actor, object_type=fixture["rule"]["object_type"], limit=500)
    rule_hits = sorted({str(v["object_id"]) for v in rule_result.get("violations", [])})
    rule_ok = rule_hits == sorted(oracle["rule_hits"])

    action = fixture["action"]
    target = action["target"]
    gateway = platform.ctx.gateway_for(wid)
    before_obj = gateway.get_object(target)
    before_props = dict((before_obj or {}).get("properties") or {})
    invoke = platform.capabilities.invoke(
        wid, actor, f"{action['target_type']}.{action['key']}", target=target,
        args={}, idempotency_key=f"industry-fixture:{fixture['dataset_ref']}:{action['key']}")
    after_obj = gateway.get_object(target)
    after_props = dict((after_obj or {}).get("properties") or {})
    action_ok = (invoke.get("ok") is True
                 and all(before_props.get(k) == v for k, v in oracle["action"]["before"].items())
                 and all(after_props.get(k) == v for k, v in oracle["action"]["after"].items())
                 and all(invoke.get("output", {}).get(k) == v
                         for k, v in action["expected_output"].items()))

    rejects = []
    for rejection in oracle["expected_rejects"]:
        rejected_as_expected = False
        if rejection["operation"] == "capabilities.invoke":
            try:
                platform.capabilities.invoke(
                    wid, rejection["actor"],
                    f"{action['target_type']}.{action['key']}",
                    target=rejection.get("target"), args=rejection.get("args") or {})
            except AccessDeniedError:
                rejected_as_expected = True
        rejects.append({"actor": rejection["actor"],
                        "operation": rejection["operation"],
                        "rejected": rejected_as_expected,
                        "reason": rejection["reason"]})

    passed = bool(query_ok and group_ok and rule_ok and action_ok
                  and all(row["rejected"] for row in rejects))
    return {
        "schema": FIXTURE_SCHEMA,
        "dataset_ref": fixture["dataset_ref"],
        "passed": passed,
        "query": {"expected_ids": query["expected_ids"], "actual_ids": query_ids,
                  "total": query_result.get("total"), "ok": query_ok,
                  "group_actual": group_actual, "group_ok": group_ok},
        "rule": {"expected_hits": oracle["rule_hits"], "actual_hits": rule_hits,
                 "ok": rule_ok},
        "action": {"target": target, "invoked": invoke.get("ok"),
                   "output": invoke.get("output"),
                   "before": before_props, "after": after_props, "ok": action_ok},
        "rejects": rejects,
    }


__all__ = ["FIXTURE_SCHEMA", "FIXTURES", "IndustryFixtures",
           "fixture_contract"]
