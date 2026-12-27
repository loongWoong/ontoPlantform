"""Re-read resource bindings for completed design tasks. Do not re-run any writes."""
from __future__ import annotations

from ..errors import ConcurrencyConflictError, ValidationError
from .ontology_mapping import _draft_digest
from .releases import DEPLOYMENT_ID
from .source_discovery import SNAPSHOT_KIND
from .template_domains import verified_ontology
from .template_execution import release_snapshot


def _table(title, rows, ref):
    return {"title": title, "rows": rows, "total": len(rows), "evidence_ref": ref}


def design_result(p, wid, actor, task):
    results, inputs, template = task["results"], task["inputs"], task["template_id"]
    p.ctx.require(actor, wid, "editor")
    tables = []
    if template == "connect_data":
        summary = results["confirm_ingest"]
        ref = summary["snapshot_ref"]
        snap = p.ctx.must_get(SNAPSHOT_KIND, wid, ref)
        asset = next((r for r in snap["assets"] if r["name"] == inputs["dataset"]), None)
        if (not asset or snap["connection_ref"] != (inputs.get("connection") or inputs["source"])
                or asset["sample_count"] != summary["sample_count"]
                or [c["name"] for c in asset["columns"]] != results["probe_schema"]["columns"]):
            raise ConcurrencyConflictError("快照与接入时的表结构不一致，请重新检查。")
        rows = [{"字段": c["name"], "类型": c["type"], "允许空值": c.get("nullable"),
                 "源主键": c["name"] in asset.get("keys", [])} for c in asset["columns"]]
        tables.append(_table(f'{asset["name"]} · 接入快照（样本 {asset["sample_count"]} 条）', rows, ref))
    elif template == "create_ontology":
        current = verified_ontology(p, wid, actor, inputs, results)
        ref = current["id"]
        rows = [{"对象": name, "属性": key, "类型": prop["type"],
                 "主键": key in (obj.get("identity") or []), "必填": prop.get("required", False)}
                for name, obj in current["objects"].items() for key, prop in obj["properties"].items()]
        tables.append(_table(f'{current["name"]} · 对象与属性', rows, ref))
        if current.get("relations"):
            rows = [{"关系": name, "起点": rel["source"], "终点": rel["target"], "基数": rel.get("cardinality")}
                    for name, rel in current["relations"].items()]
            tables.append(_table("关系定义", rows, ref))
    elif template == "configure_mapping":
        summary = results["save_mapping"]
        ref = summary["draft_ref"]
        spec = p.mapping.get(wid, actor, ref)
        report = p.mapping._current_report(wid, summary["report_ref"], ref, _draft_digest(p.mapping._draft(wid, ref)))
        if (spec["version"] != report["mapping_version"] or spec["snapshot_ref"] != report["snapshot_ref"]
                or not report["valid"] or not report["coverage"]["full_scope"]
                or report["coverage"] != summary["coverage"]):
            raise ConcurrencyConflictError("映射、检查范围或草稿已变化，请重新验证。")
        rows = [{"源字段": f["source_field"], "目标属性": f["target_property"],
                 "主键": f["target_property"] in report["confirmed_key_fields"],
                 "转换": f.get("transform") or "原值", "空值策略": f["null_policy"]} for f in spec["fields"]]
        tables.append(_table(f'{spec["asset"]} · 保存时全量核验', rows, report["report_ref"]))
    elif template == "publish_ontology":
        summary = results["verify_health"]
        target = summary["release_id"]
        snap = release_snapshot(p.ctx, wid, target)
        deployment = p.ctx.repo.get("deployment", wid, DEPLOYMENT_ID) or {}
        if (snap["baseline"] != target or deployment.get("status") != "active"
                or deployment.get("fingerprint") != snap["fingerprint"]
                or snap["fingerprint"] != summary["fingerprint"]):
            raise ConcurrencyConflictError("当前生效版本已改变，请核对发布记录。")
        runtime = p.ontologies.describe_runtime(wid, actor)
        rows = [{"当前版本": target, "对象类型数": len(runtime.get("objects", [])),
                 "关系类型数": len(runtime.get("relations", [])), "状态": "已生效"}]
        tables.append(_table("当前运行环境", rows, snap["fingerprint"]))
    else:
        raise ValidationError("该任务没有可复验的标准结果。")
    return {"kind": "inventory", "tables": tables}

