"""高速清分结算 —— OntoPlatform 完整业务实例。

     python examples/highway_settlement/demo.py                 # 写入 .onto/platform.db
     python examples/highway_settlement/demo.py --memory        # 内存平台（不落盘，跑完即释放）
     python examples/highway_settlement/demo.py --db /tmp/hs.db # 指定库

一条命令跑通七个领域：

    workspace -> ontology -> publish -> data -> projection
              -> capability -> application -> intelligence -> governance

业务主线：车辆经过多个收费路段（门架），产生通行费；清分把通行费按
「里程 × 费率」拆给各路段所属的运营单位；结算按运营单位汇总结算单，
由结算能力写回净额与状态。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from onto_platform.bootstrap import PlatformConfig, build_platform  # noqa: E402

# ---------------------------------------------------------------------------
# 能力源码
# ---------------------------------------------------------------------------

# 「结算」：对一张结算单计算净额 = 应付 - 应收，并写回状态。
# 这是平台唯一的有界变更——只写已存在对象、已在本体声明的属性。
SETTLE_SOURCE = """
def execute(ctx):
    settlement = ctx.object()
    payable = settlement.get("payable") or 0
    receivable = settlement.get("receivable") or 0
    net = payable - receivable
    ctx.set(settlement.ref, "net_amount", net)
    ctx.set(settlement.ref, "status", "settled")
    return {"success": True, "settlement": settlement.ref,
            "net": net, "status": "settled"}
"""

# 「结算扫描」（无代码编排）：对运营单位反查其结算单，计数并写一份报告。
SETTLEMENT_SCAN = {
    "kind": "workflow",
    "steps": [
        {"kind": "related", "ref": "{{target}}", "relation": "settles",
         "direction": "in", "as": "settlements"},
        {"kind": "count", "list": "{{steps.settlements}}", "as": "n"},
        {"kind": "get", "ref": "{{target}}", "as": "op"},
        {"kind": "set", "name": "last_report",
         "value": "{{steps.op.properties.name}} 共有 {{steps.n}} 张结算单",
         "as": "output"},
    ],
}

# ---------------------------------------------------------------------------
# 业务数据（固定、可复现；清分按 里程×费率 预生成，保证 sum(split)=fee）
# ---------------------------------------------------------------------------

OPERATORS = [
    {"oid": "OP-SD", "name": "山东高速集团有限公司", "region": "山东省济南市"},
    {"oid": "OP-JT", "name": "山东交通投资集团有限公司", "region": "山东省济南市"},
    {"oid": "OP-QD", "name": "青岛高速集团有限公司", "region": "山东省青岛市"},
]

SECTIONS = [
    {"sid": "SEC-A", "name": "济青高速北段", "operator_id": "OP-SD", "length_km": 30, "rate_per_km": 0.50},
    {"sid": "SEC-B", "name": "济南绕城高速西线", "operator_id": "OP-SD", "length_km": 25, "rate_per_km": 0.60},
    {"sid": "SEC-C", "name": "济青高速南段", "operator_id": "OP-JT", "length_km": 40, "rate_per_km": 0.45},
    {"sid": "SEC-D", "name": "青岛环湾高速", "operator_id": "OP-QD", "length_km": 20, "rate_per_km": 0.55},
    {"sid": "SEC-E", "name": "胶州湾连接线", "operator_id": "OP-JT", "length_km": 15, "rate_per_km": 0.70},
]

GANTRY = [
    {"gid": "G-A1", "name": "济青高速北段入口门架", "section_id": "SEC-A"},
    {"gid": "G-A2", "name": "济青高速北段出口门架", "section_id": "SEC-A"},
    {"gid": "G-B1", "name": "济南绕城高速西线入口门架", "section_id": "SEC-B"},
    {"gid": "G-B2", "name": "济南绕城高速西线出口门架", "section_id": "SEC-B"},
    {"gid": "G-C1", "name": "济青高速南段入口门架", "section_id": "SEC-C"},
    {"gid": "G-C2", "name": "济青高速南段出口门架", "section_id": "SEC-C"},
    {"gid": "G-D1", "name": "青岛环湾高速北段门架", "section_id": "SEC-D"},
    {"gid": "G-D2", "name": "青岛环湾高速南段门架", "section_id": "SEC-D"},
    {"gid": "G-E1", "name": "胶州湾连接线西向东门架", "section_id": "SEC-E"},
    {"gid": "G-E2", "name": "胶州湾连接线东向西门架", "section_id": "SEC-E"},
]

VEHICLES = [
    {"plate": "鲁A12345", "type": "客车", "owner_type": "个人"},
    {"plate": "鲁B67890", "type": "货车", "owner_type": "企业"},
    {"plate": "鲁C7N216", "type": "客车", "owner_type": "个人"},
    {"plate": "鲁A9K365", "type": "货车", "owner_type": "企业"},
    {"plate": "鲁B6T381", "type": "客车", "owner_type": "个人"},
]

# 每条通行记录经过的路段序列（决定清分去向）
ROUTES = [
    {"pid": "P001", "plate": "鲁A12345", "entry": "G-A1", "exit": "G-E2",
     "sections": ["SEC-A", "SEC-C", "SEC-E"], "ts": "2026-11-01T07:48:23"},
    {"pid": "P002", "plate": "鲁B67890", "entry": "G-B1", "exit": "G-D2",
     "sections": ["SEC-B", "SEC-C", "SEC-D"], "ts": "2026-11-01T09:12:47"},
    {"pid": "P003", "plate": "鲁C7N216", "entry": "G-A1", "exit": "G-A2",
     "sections": ["SEC-A"], "ts": "2026-11-02T10:26:08"},
    {"pid": "P004", "plate": "鲁A9K365", "entry": "G-C1", "exit": "G-E2",
     "sections": ["SEC-C", "SEC-E"], "ts": "2026-11-02T11:53:41"},
    {"pid": "P005", "plate": "鲁B6T381", "entry": "G-D1", "exit": "G-D2",
     "sections": ["SEC-D"], "ts": "2026-11-03T07:32:16"},
    {"pid": "P006", "plate": "鲁A12345", "entry": "G-A1", "exit": "G-C2",
     "sections": ["SEC-A", "SEC-B", "SEC-C"], "ts": "2026-11-03T12:18:52"},
    {"pid": "P007", "plate": "鲁B67890", "entry": "G-E1", "exit": "G-E2",
     "sections": ["SEC-E"], "ts": "2026-11-04T15:06:37"},
    {"pid": "P008", "plate": "鲁C7N216", "entry": "G-B1", "exit": "G-D2",
     "sections": ["SEC-B", "SEC-C", "SEC-D"], "ts": "2026-11-04T16:41:19"},
]

TERMS = [
    ("运营单位", "Operator", "object"),
    ("路段", "Section", "object"),
    ("收费路段", "Section", "object"),
    ("门架", "Gantry", "object"),
    ("车辆", "Vehicle", "object"),
    ("通行记录", "PassRecord", "object"),
    ("清分", "SplitResult", "object"),
    ("清分结果", "SplitResult", "object"),
    ("结算单", "Settlement", "object"),
    ("通行费", "PassRecord.fee", "property"),
    ("清分金额", "SplitResult.amount", "property"),
    ("待结算", "Settlement.status", "property"),
    ("结算状态", "Settlement.status", "property"),
]


def build_data():
    """由路段/路由推导通行费、清分结果、结算单，保证账实一致。"""
    section_by_id = {s["sid"]: s for s in SECTIONS}
    passes, splits = [], []
    for route in ROUTES:
        fee = round(sum(
            section_by_id[sid]["length_km"] * section_by_id[sid]["rate_per_km"]
            for sid in route["sections"]), 2)
        passes.append({
            "pid": route["pid"], "plate": route["plate"],
            "entry_gantry": route["entry"], "exit_gantry": route["exit"],
            "fee": fee, "ts": route["ts"],
        })
        for sid in route["sections"]:
            sec = section_by_id[sid]
            splits.append({
                "id": f"SPL-{route['pid']}-{sid}",
                "pass_id": route["pid"],
                "section_id": sid,
                "operator_id": sec["operator_id"],
                "amount": round(sec["length_km"] * sec["rate_per_km"], 2),
                "basis": "里程×费率",
            })
    settlements = []
    for op in OPERATORS:
        payable = round(sum(sp["amount"] for sp in splits
                            if sp["operator_id"] == op["oid"]), 2)
        settlements.append({
            "id": f"SET-{op['oid']}-2026-11",
            "operator_id": op["oid"],
            "period": "2026-11",
            "payable": payable,
            "receivable": 0,
            "net_amount": 0,      # 由「结算」能力写回
            "status": "pending",
        })
    return passes, splits, settlements


ASSETS = [
    {"name": "operators", "config": {"rows": OPERATORS}},
    {"name": "sections", "config": {"rows": SECTIONS}},
    {"name": "gantries", "config": {"rows": GANTRY}},
    {"name": "vehicles", "config": {"rows": VEHICLES}},
    {"name": "passes", "config": {"rows": None}},       # 运行期填充
    {"name": "splits", "config": {"rows": None}},
    {"name": "settlements", "config": {"rows": None}},
]

OBJECT_MAPPINGS = [
    {"asset": "operators", "object_type": "Operator", "id_field": "oid",
     "fields": [{"source_field": "name", "property": "name"},
                {"source_field": "region", "property": "region"}]},
    {"asset": "sections", "object_type": "Section", "id_field": "sid",
     "fields": [{"source_field": "name", "property": "name"},
                {"source_field": "operator_id", "property": "operator_id"},
                {"source_field": "length_km", "property": "length_km",
                 "unit": "公里"},
                {"source_field": "rate_per_km", "property": "rate_per_km",
                 "unit": "元/车公里"}]},
    {"asset": "gantries", "object_type": "Gantry", "id_field": "gid",
     "fields": [{"source_field": "name", "property": "name"},
                {"source_field": "section_id", "property": "section_id"}]},
    {"asset": "vehicles", "object_type": "Vehicle", "id_field": "plate",
     "fields": [{"source_field": "plate", "property": "plate"},
                {"source_field": "type", "property": "type"},
                {"source_field": "owner_type", "property": "owner_type"}]},
    {"asset": "passes", "object_type": "PassRecord", "id_field": "pid",
     "fields": [{"source_field": "plate", "property": "plate"},
                {"source_field": "entry_gantry", "property": "entry_gantry"},
                {"source_field": "exit_gantry", "property": "exit_gantry"},
                {"source_field": "fee", "property": "fee", "unit": "元"},
                {"source_field": "ts", "property": "ts"}]},
    {"asset": "splits", "object_type": "SplitResult", "id_field": "id",
     "fields": [{"source_field": "pass_id", "property": "pass_id"},
                {"source_field": "section_id", "property": "section_id"},
                {"source_field": "operator_id", "property": "operator_id"},
                {"source_field": "amount", "property": "amount", "unit": "元"},
                {"source_field": "basis", "property": "basis"}]},
    {"asset": "settlements", "object_type": "Settlement", "id_field": "id",
     "fields": [{"source_field": "operator_id", "property": "operator_id"},
                {"source_field": "period", "property": "period"},
                {"source_field": "payable", "property": "payable", "unit": "元"},
                {"source_field": "receivable", "property": "receivable",
                 "unit": "元"},
                {"source_field": "net_amount", "property": "net_amount",
                 "unit": "元"},
                {"source_field": "status", "property": "status"}]},
]

RELATION_MAPPINGS = [
    # 运营单位辖路段
    {"asset": "sections", "relation": "has_section",
     "source_field": "operator_id", "target_field": "sid"},
    # 路段含门架
    {"asset": "gantries", "relation": "has_gantry",
     "source_field": "section_id", "target_field": "gid"},
    # 通行记录 -> 入口 / 出口门架
    {"asset": "passes", "relation": "enters",
     "source_field": "pid", "target_field": "entry_gantry"},
    {"asset": "passes", "relation": "exits",
     "source_field": "pid", "target_field": "exit_gantry"},
    # 清分结果 -> 通行记录
    {"asset": "splits", "relation": "split_of",
     "source_field": "id", "target_field": "pass_id"},
    # 结算单 -> 运营单位
    {"asset": "settlements", "relation": "settles",
     "source_field": "id", "target_field": "operator_id"},
]


def banner(title: str) -> None:
    print(f"\n{'=' * 66}\n  {title}\n{'=' * 66}")


def publish_schema(platform, wid):
    # ---------------------------------------------------------- 2 ontology
    banner("Step 1 · 本体：清分结算的概念模型")
    platform.ontologies.create(wid, "highway_settlement", actor="admin",
                               description="高速清分结算本体")
    objects = [
        ("Operator", "运营单位", [
            {"name": "name", "type": "string",
             "description": "运营单位全称（工商登记名称）"},
            {"name": "region", "type": "string",
             "description": "注册地（省、市）"},
            {"name": "last_report", "type": "string",
             "description": "最近一次结算扫描生成的报告"}]),
        ("Section", "收费路段", [
            {"name": "name", "type": "string", "description": "收费路段名称"},
            {"name": "operator_id", "type": "string",
             "description": "所属运营单位编号"},
            {"name": "length_km", "type": "number",
             "description": "路段里程（公里）", "unit": "公里", "minimum": 0},
            {"name": "rate_per_km", "type": "number",
             "description": "差异化收费标准（元/车公里）",
             "unit": "元/车公里", "minimum": 0}]),
        ("Gantry", "ETC 门架", [
            {"name": "name", "type": "string", "description": "ETC 门架名称"},
            {"name": "section_id", "type": "string",
             "description": "所属收费路段编号"}]),
        ("Vehicle", "车辆", [
            {"name": "plate", "type": "string",
             "description": "号牌号码（不含间隔点）", "required": True},
            {"name": "type", "type": "string",
             "description": "车辆类型：客车/货车", "enum": ["客车", "货车"]},
            {"name": "owner_type", "type": "string",
             "description": "所有人类型：个人/企业", "enum": ["个人", "企业"]}]),
        ("PassRecord", "通行记录", [
            {"name": "plate", "type": "string",
             "description": "车牌号（对应 Vehicle 的号牌号码）"},
            {"name": "entry_gantry", "type": "string",
             "description": "入口门架编号"},
            {"name": "exit_gantry", "type": "string",
             "description": "出口门架编号"},
            {"name": "fee", "type": "number", "description": "本次通行费",
             "unit": "元", "minimum": 0},
            {"name": "ts", "type": "datetime",
             "description": "通行时间（含时分的本地时间）"}]),
        ("SplitResult", "清分结果", [
            {"name": "pass_id", "type": "string",
             "description": "来源通行记录编号"},
            {"name": "section_id", "type": "string",
             "description": "清分路段编号"},
            {"name": "operator_id", "type": "string",
             "description": "收款运营单位编号"},
            {"name": "amount", "type": "number", "description": "清分金额",
             "unit": "元", "minimum": 0},
            {"name": "basis", "type": "string",
             "description": "清分依据（里程×费率）"}]),
        ("Settlement", "结算单", [
            {"name": "operator_id", "type": "string",
             "description": "结算运营单位编号"},
            {"name": "period", "type": "string",
             "description": "结算账期（YYYY-MM）"},
            {"name": "payable", "type": "number", "description": "应付金额",
             "unit": "元", "minimum": 0},
            {"name": "receivable", "type": "number", "description": "应收金额",
             "unit": "元", "minimum": 0},
            {"name": "net_amount", "type": "number",
             "description": "应付减应收后的净额", "unit": "元"},
            {"name": "status", "type": "string",
             "description": "结算状态：pending/settled",
             "enum": ["pending", "settled"]}]),
    ]
    for name, desc, props in objects:
        platform.ontologies.upsert_object(wid, "admin", name, properties=props,
                                          description=desc)
    relations = [
        ("has_section", "Operator", "Section", "运营单位辖路段"),
        ("has_gantry", "Section", "Gantry", "路段含门架"),
        ("enters", "PassRecord", "Gantry", "通行记录入口门架"),
        ("exits", "PassRecord", "Gantry", "通行记录出口门架"),
        ("split_of", "SplitResult", "PassRecord", "清分结果来自通行记录"),
        ("settles", "Settlement", "Operator", "结算单归属运营单位"),
    ]
    for name, source, target_type, desc in relations:
        platform.ontologies.upsert_relation(wid, "admin", name, source, target_type,
                                            description=desc)
    for term, concept, kind in TERMS:
        platform.ontologies.add_term(wid, "admin", term, concept, kind=kind)
    problems = platform.ontologies.validate(wid, "admin")
    print(f"对象 {len(objects)} / 关系 {len(relations)} / 术语 {len(TERMS)}，"
          f"校验：{'通过' if not problems else problems}")
    platform.ontologies.publish(wid, "admin")
    print("已发布 → Kernel Schema")
    return objects


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="高速清分结算业务实例")
    parser.add_argument("--db", default=".onto/platform.db",
                        help="SQLite 库路径（默认 .onto/platform.db，和控制台共用）")
    parser.add_argument("--memory", action="store_true",
                        help="使用内存平台（不落盘，跑完即释放）")
    args = parser.parse_args(argv)

    if args.memory:
        platform = build_platform(PlatformConfig(store="memory"))
        target = "内存平台（--memory）"
    else:
        db_path = Path(args.db)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        platform = build_platform(PlatformConfig(store="sqlite", db_path=str(db_path)))
        target = f"SQLite {db_path}"

    passes, splits, settlements = build_data()
    rows = {
        "passes": passes, "splits": splits, "settlements": settlements,
    }
    assets = []
    for asset in ASSETS:
        cfg = dict(asset["config"])
        if cfg.get("rows") is None:
            cfg["rows"] = rows[asset["name"]]
        assets.append({"name": asset["name"], "config": cfg})

    print(f"目标平台：{target}")

    # ---------------------------------------------------------- 1 workspace
    banner("Step 0 · 工作空间")
    ws = platform.workspaces.create("高速清分结算", actor="admin",
                                    description="高速通行费清分与运营单位结算")
    wid = ws["id"]
    platform.workspaces.add_member(wid, "settlement", "editor", "admin")
    platform.workspaces.add_member(wid, "auditor", "viewer", "admin")
    print(f"workspace: {ws['name']} ({wid})  成员: admin(owner) settlement(editor) auditor(viewer)")

    objects = publish_schema(platform, wid)

    # ---------------------------------------------------------- 3 data
    banner("Step 2 · 数据：通行 / 清分 / 结算装入运行时")
    source = platform.data.connect_source(wid, "admin", "清分结算库", "static",
                                          assets=assets)
    projection = platform.data.create_projection(
        wid, "admin", "清分结算投影", source["id"],
        object_mappings=OBJECT_MAPPINGS,
        relation_mappings=RELATION_MAPPINGS)
    summary = platform.data.run_projection(wid, projection["id"], "admin")
    print(f"投影完成：upserts={summary['objects_upserted']} "
          f"links={summary['links_asserted']} changes={summary['changes']}")

    # ---------------------------------------------------------- 4 capability
    banner("Step 3 · 能力：结算与扫描")
    settle = platform.capabilities.create(
        wid, "admin", key="settle", name="结算单结算", target_type="Settlement",
        description="计算净额并写回结算状态",
        implementation={"kind": "python", "source": SETTLE_SOURCE})
    scan = platform.capabilities.create(
        wid, "admin", key="settlement_scan", name="运营单位结算扫描",
        target_type="Operator", description="统计运营单位结算单并写报告",
        implementation=SETTLEMENT_SCAN)
    for cap in (settle, scan):
        platform.capabilities.publish(wid, cap["id"], "admin")
    print(f"已发布能力：{[c['name'] for c in platform.capabilities.list(wid, 'admin')]}")

    # 结一张单（OP-JT 应付 121.5）
    settled = platform.capabilities.invoke(
        wid, "admin", "Settlement.settle",
        target="Settlement/SET-OP-JT-2026-11", args={})
    print(f"调用 Settlement.settle(SET-OP-JT-2026-11) → {settled['output']}")

    # 扫描一个运营单位
    report = platform.capabilities.invoke(
        wid, "admin", "Operator.settlement_scan",
        target="Operator/OP-SD", args={})
    print(f"调用 Operator.settlement_scan(OP-SD) → {report['output']}")

    # ---------------------------------------------------------- 5 application
    banner("Step 4 · 应用：清分结算看板")
    app = platform.applications.create(wid, "admin", "清分结算看板",
                                       description="运营单位结算与清分监控")
    platform.applications.add_query(wid, app["id"], "admin", "pending_settlements",
                                    "Settlement", filters={"status": "pending"})
    platform.applications.add_query(wid, app["id"], "admin", "all_settlements",
                                    "Settlement")
    platform.applications.add_query(wid, app["id"], "admin", "jt_splits",
                                    "SplitResult", filters={"operator_id": "OP-JT"})
    platform.applications.add_view(wid, app["id"], "admin", "settlement_list",
                                   title="结算单列表", kind="table",
                                   object_type="Settlement", query_alias="all_settlements")
    platform.applications.add_view(wid, app["id"], "admin", "pending_view",
                                   title="待结算", kind="table",
                                   object_type="Settlement", query_alias="pending_settlements")
    for cap in (settle, scan):
        platform.applications.attach_capability(wid, app["id"], "admin", cap["id"])
    platform.applications.publish(wid, app["id"], "admin")
    pending = platform.applications.run_query(wid, app["id"], "admin", "pending_settlements")
    print(f"应用已发布；待结算查询返回 {len(pending['objects'])} 张："
          f"{[o['id'] for o in pending['objects']]}")

    # ---------------------------------------------------------- 6 intelligence
    banner("Step 5 · 智能：Ask 业务提问")
    for question in ("有哪些运营单位？", "待结算的结算单有哪些？"):
        answer = platform.intelligence.ask(wid, "settlement", question)
        print(f"\n[Ask] {question}\n{answer['answer']}")

    # ---------------------------------------------------------- 7 governance
    banner("Step 6 · 治理：访问 / 生命周期 / 审计")
    try:
        platform.capabilities.invoke(wid, "mallory", "Settlement.settle",
                                     target="Settlement/SET-OP-SD-2026-11", args={})
    except Exception as exc:
        print(f"外部用户 mallory 调用能力 → 拒绝: {type(exc).__name__}")
    try:
        platform.ontologies.upsert_object(wid, "admin", "Alien",
                                          properties=[{"name": "x", "type": "string"}])
    except Exception as exc:
        print(f"修改已发布本体 → 拒绝: {exc}")
    audit = platform.ctx.audit.list(wid, limit=8)
    print(f"审计最近 {len(audit)} 条: {[e['action'] for e in audit]}")

    # ---------------------------------------------------------- 汇总
    banner("完成 · 对象计数与账实核对")
    counts = {}
    for name, _, _ in objects:
        try:
            counts[name] = len(platform.ctx.gateway_for(wid).find_objects(name))
        except Exception:
            counts[name] = 0
    print("  对象计数   " + " · ".join(f"{k}={v}" for k, v in counts.items()))
    total_fee = round(sum(p["fee"] for p in passes), 2)
    total_split = round(sum(s["amount"] for s in splits), 2)
    print(f"  通行费合计 {total_fee} = 清分合计 {total_split} "
          f"{'（一致）' if total_fee == total_split else '（不一致！）'}")
    gateway = platform.ctx.gateway_for(wid)
    runtime_settlements = []
    for obj in gateway.find_objects("Settlement"):
        props = obj.get("properties") or {}
        runtime_settlements.append((str(props.get("operator_id") or obj.get("id")), props))
    print("  结算单（运行时）" + " · ".join(
        f"{op}: payable={p.get('payable')} net={p.get('net_amount')} "
        f"status={p.get('status')}"
        for op, p in sorted(runtime_settlements)))
    print(f"\n  控制台打开 http://127.0.0.1:8100/ → 选「高速清分结算」查看工作空间")
    print(f"  wid = {wid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
