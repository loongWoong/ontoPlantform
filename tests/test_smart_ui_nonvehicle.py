"""V05: non-vehicle industry views, missing capabilities and empty results."""

import pytest

from examples.finance_lease.scenario import seed_finance_lease
from onto_platform.bootstrap import PlatformConfig, build_platform
from onto_platform.errors import ValidationError
from onto_platform.interfaces.smart_ui import compile_smart_ui, smart_ui_meta
from onto_platform.ports.runtime import ObjectUpsert, SemanticDelta


def _product_workspace(platform):
    wid = platform.workspaces.create("产品目录", actor="admin")["id"]
    platform.ontologies.create(wid, "商品", actor="admin")
    platform.ontologies.upsert_object(
        wid, "admin", "Product",
        properties=[
            {"name": "name", "type": "string"},
            {"name": "price", "type": "number"},
            {"name": "category", "type": "string"},
            {"name": "stock", "type": "integer"},
        ],
        description="产品",
    )
    platform.ontologies.publish(wid, "admin")
    platform.ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=(
        ObjectUpsert(type="Product", id="P1", properties={
            "name": "咖啡豆", "price": 50, "category": "食品", "stock": 10}),
        ObjectUpsert(type="Product", id="P2", properties={
            "name": "茶叶", "price": 120, "category": "食品", "stock": 5}),
        ObjectUpsert(type="Product", id="P3", properties={
            "name": "杯子", "price": 30, "category": "家居", "stock": 0}),
    )))
    return wid


def test_finance_lease_uses_nonvehicle_identity_without_geo_views():
    platform = build_platform(PlatformConfig(store="memory"))
    wid = seed_finance_lease(platform)
    meta = smart_ui_meta(platform, wid, "admin")
    result = compile_smart_ui(
        platform, wid, "admin", meta["defaultQuestion"], ["owner"])
    compiled = result["compiled"]
    perspectives = {view["perspective"] for view in compiled["viewMap"]}
    assert "location" not in perspectives
    assert not any(component in compiled["program"]
                   for component in ("GeoMap(", "GISMap(", "Scene25D(", "Twin3D("))
    assert result["bundle"]["identity"]["objectType"] == "LeaseContract"
    assert result["bundle"]["identity"]["facts"][0]["label"] == "合同编号"
    assert "车牌" not in compiled["program"] and "车辆" not in compiled["program"]


def test_nonvehicle_without_time_location_or_actions_is_honest(platform):
    wid = _product_workspace(platform)
    meta = smart_ui_meta(platform, wid, "admin")
    result = compile_smart_ui(
        platform, wid, "admin", meta["defaultQuestion"], ["owner"])
    compiled = result["compiled"]
    perspectives = [view["perspective"] for view in compiled["viewMap"]]
    assert perspectives[:2] == ["identity", "statistics"]
    for absent in ("timeline", "location", "action"):
        assert absent not in perspectives
    for component in ("EventTimeline(", "GeoMap(", "GISMap(", "ActionPanel(",
                      "Scene25D(", "Twin3D("):
        assert component not in compiled["program"]
    assert "Mutation(" not in compiled["program"]
    assert compiled["permissions"]["allowed"] == []
    assert result["bundle"]["identity"]["objectLabel"] == "产品"
    assert {fact["label"] for fact in result["bundle"]["identity"]["facts"]} >= {
        "名称", "价格", "分类"}
    for legacy in ("车牌", "车辆", "通行", "收费站"):
        assert legacy not in compiled["program"]
    assert "产品" in compiled["program"]


def test_nonvehicle_empty_filter_result_is_zero_rows_not_fabricated(platform):
    wid = _product_workspace(platform)
    result = compile_smart_ui(
        platform, wid, "admin", "价格低于 1 的产品，用表格展示", ["viewer"])
    compiled = result["compiled"]
    query = compiled["artifacts"]["questionQuery"]
    assert query["applied"] is True
    assert query["component"] == "DataTable"
    assert query["options"]["filters"] == [
        {"field": "price", "op": "lt", "value": 1.0}]
    table = result["bundle"]["viewPayloads"]["view_statistics"]["rows"][0]["table"]
    assert table["total"] == 0
    assert table["rows"] == []
    assert table["columns"] == ["name", "price", "category", "stock"]


def test_empty_nonvehicle_ontology_guides_instead_of_fabricating(platform):
    wid = platform.workspaces.create("空产品目录", actor="admin")["id"]
    platform.ontologies.create(wid, "商品", actor="admin")
    platform.ontologies.upsert_object(
        wid, "admin", "Product",
        properties=[{"name": "name", "type": "string"},
                    {"name": "price", "type": "number"}],
        description="产品",
    )
    platform.ontologies.publish(wid, "admin")
    meta = smart_ui_meta(platform, wid, "admin")
    assert meta["ready"] is False
    assert meta["bridge"]["focusObject"] is None
    assert "数据源" in meta["reason"] or "投影" in meta["reason"]
    assert meta["guidance"]
    with pytest.raises(ValidationError):
        compile_smart_ui(platform, wid, "admin", "查看产品", ["viewer"])
