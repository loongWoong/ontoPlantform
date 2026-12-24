"""F03: derived properties and pre-publish impact/migration preview."""

from __future__ import annotations

from onto_platform.application.security.policy import default_policy_document
from onto_platform.domain.ontology.derived import (
    DerivedExpressionError,
    evaluate_derived,
)
from onto_platform.domain.ontology.model import (
    ObjectTypeSpec,
    Ontology,
    PropertySpec,
)
from onto_platform.domain.ontology.validation import validate_ontology
from tests.conftest import http_get, seed_workspace


def _object_props(platform, wid, object_name):
    obj = platform.ontologies.get(wid, "admin")["objects"][object_name]
    return obj, [dict(item) for item in obj["properties"].values()]


def _save_object(platform, wid, object_name, obj, props):
    platform.ontologies.upsert_object(
        wid, "admin", object_name, props,
        description=obj.get("description", ""),
        identity=obj.get("identity") or [],
        category=obj.get("category", "object"),
        state_machine=obj.get("state_machine"))


def test_derived_property_is_validated_compiled_and_computed_on_read(platform):
    wid = seed_workspace(platform)
    platform.ontologies.revise(wid, "admin")
    obj, props = _object_props(platform, wid, "Vehicle")
    props.append({
        "name": "doubleBalance", "type": "number",
        "derived": "balance * 2",
    })
    _save_object(platform, wid, "Vehicle", obj, props)

    impact = platform.ontologies.impact(wid, "admin")
    assert impact["compatible"] is True and impact["can_publish"] is True
    assert impact["changes"]["properties_added"] == ["Vehicle.doubleBalance"]
    assert impact["changes"]["properties_changed"] == []
    assert platform.ontologies.validate(wid, "admin") == []
    published = platform.ontologies.publish(wid, "admin")
    assert "doubleBalance" in published["ontology"]["objects"]["Vehicle"]["properties"]

    raw = platform.ctx.gateway_for(wid).get_object("Vehicle/V001")
    assert "doubleBalance" not in raw["properties"]  # computed, never stored
    visible = platform.ctx.security.filter_objects(
        wid, "admin", [raw], resource_type="Vehicle")
    assert visible[0]["properties"]["doubleBalance"] == 200
    assert evaluate_derived(
        "max(balance, 10) + 1", {"balance": 100}) == 101
    # The expression grammar is safe and only sees sibling properties.
    for bad in ("__import__('os')", "balance.__class__", "unknown + 1"):
        try:
            evaluate_derived(bad, {"balance": 1})
        except DerivedExpressionError:
            pass
        else:
            raise AssertionError(bad)


def test_derived_property_is_removed_when_input_is_field_masked(platform):
    wid = seed_workspace(platform)
    platform.ontologies.revise(wid, "admin")
    obj, props = _object_props(platform, wid, "Vehicle")
    props.append({
        "name": "doubleBalance", "type": "number",
        "derived": "balance * 2",
    })
    _save_object(platform, wid, "Vehicle", obj, props)
    platform.ontologies.validate(wid, "admin")
    platform.ontologies.publish(wid, "admin")

    platform.workspaces.add_member(wid, "bob", "viewer", "admin")
    document = default_policy_document()
    for rule in document["actionPolicies"]:
        if rule.get("action") == "object.read" and rule.get("resource") == "*":
            rule["fieldMasks"] = [{"field": "balance", "mask": "strip"}]
    platform.ctx.repo.put("membership", wid, "approver", {
        "workspace_id": wid, "user": "approver", "role": "owner"})
    created = platform.security.create_policy(
        wid, "admin", document=document)
    platform.security.validate_policy(wid, "admin", created["id"])
    platform.security.approve_policy(wid, "approver", created["id"])
    platform.security.publish_policy(wid, "approver", created["id"])

    raw = platform.ctx.gateway_for(wid).get_object("Vehicle/V001")
    visible = platform.ctx.security.filter_objects(
        wid, "bob", [raw], resource_type="Vehicle")
    assert "balance" not in visible[0]["properties"]
    assert "doubleBalance" not in visible[0]["properties"]


def test_derived_expression_validation_rejects_unsafe_and_bad_shapes():
    objects = {
        "Item": ObjectTypeSpec(
            name="Item",
            properties={
                "amount": PropertySpec(name="amount", type="number"),
                "label": PropertySpec(
                    name="label", type="string", required=True),
                "total": PropertySpec(
                    name="total", type="number", derived="amount * 2"),
            },
            identity=["label"],
        ),
    }
    ontology = Ontology(id="o", workspace_id="w", name="x", objects=objects)
    assert validate_ontology(ontology) == []

    bad = Ontology(
        id="o", workspace_id="w", name="x",
        objects={
            "Item": ObjectTypeSpec(
                name="Item", identity=["total"],
                properties={
                    "amount": PropertySpec(name="amount", type="number"),
                    "total": PropertySpec(
                        name="total", type="number",
                        derived="amount + missing"),
                }),
        },
        relations={}, vocabulary={})
    problems = validate_ontology(bad)
    assert any("unknown property 'missing'" in p for p in problems)
    assert any("derived" in p and "identity" in p for p in problems)

    unsafe = Ontology(
        id="o", workspace_id="w", name="x",
        objects={
            "Item": ObjectTypeSpec(
                name="Item",
                properties={
                    "amount": PropertySpec(name="amount", type="number"),
                    "x": PropertySpec(
                        name="x", type="number",
                        derived="__import__('os')"),
                }),
        },
        relations={}, vocabulary={})
    assert any("only abs/round/min/max/len" in p
               for p in validate_ontology(unsafe))


def test_impact_preview_shows_breaking_change_migration_without_publishing(platform):
    wid = seed_workspace(platform)
    platform.ontologies.revise(wid, "admin")
    obj, props = _object_props(platform, wid, "Vehicle")
    for prop in props:
        if prop["name"] == "balance":
            prop["maximum"] = 50
    _save_object(platform, wid, "Vehicle", obj, props)

    impact = platform.ontologies.impact(wid, "admin")
    assert impact["baseline"] is False
    assert impact["base_version"] == 1 and impact["draft_version"] == 2
    assert impact["compatible"] is False and impact["can_publish"] is False
    assert any("maximum lowered" in p for p in impact["problems"])
    assert any(item["action"] and "高于新上限" in item["action"]
               for item in impact["migration_plan"])
    assert len(impact["migration_plan"]) == len(impact["problems"])
    changed = next(item for item in impact["changes"]["properties_changed"]
                   if item["path"] == "Vehicle.balance")
    assert "maximum" in changed["fields"]
    assert changed["before"]["maximum"] is None
    assert changed["after"]["maximum"] == 50
    assert impact["runtime_impact"]["violation_count"] >= 1
    assert impact["runtime_impact"]["needs_allow_breaking"] is True
    # Preview is read-only: the revised ontology is still a draft and the
    # previous deployment remains at version 1.
    active = platform.ontologies.get(wid, "admin")
    assert active["version"] == 2 and active["lifecycle"] == "draft"
    deployment = platform.releases.list(wid, "admin")["deployment"]
    assert deployment["schema_version"] == 1


def test_impact_is_exposed_over_http(http_server):
    base, wid = http_server
    status, body = http_get(
        base, f"/api/workspaces/{wid}/ontology/impact?user=admin")
    assert status == 200
    assert body["workspace_id"] == wid
    assert body["changes"]["counts"]["objects_added"] >= 0
    assert isinstance(body["migration_plan"], list)
