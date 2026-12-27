"""Domain steps with explicit prerequisites and persisted evidence."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from glob import escape

from ..domain.ontology.model import ObjectTypeSpec, RelationSpec
from ..errors import ValidationError


@dataclass(frozen=True)
class BlockedCheck:
    """A completed read-only validation with durable evidence and a negative verdict."""

    message: str
    evidence: dict


def verified_ontology(p, wid, actor, args, results):
    current = p.ontologies.get(wid, actor)
    objects = {obj["name"]: ObjectTypeSpec.from_dict(obj).to_dict() for obj in args["objects"]}
    relations = {r["name"]: RelationSpec.from_dict(r).to_dict() for r in args.get("relations", [])}
    if (current["id"] != results["define_objects"]["ontology_id"]
            or current["name"] != args["name"].strip() or current["description"] != args.get("description", "")
            or current["objects"] != objects or current.get("relations", {}) != relations):
        raise ValidationError("本体对象、属性或关系与原计划不一致，请检查草稿。")
    return current


def ontology(p, wid, actor, sid, args, results):
    service = p.ontologies
    if sid == "define_objects":
        from .task_preflight import _validate_structure
        _validate_structure(args)
        with p.ctx.transaction():
            draft = service.create(wid, args["name"], actor, description=args.get("description", ""))
            for spec in args["objects"]:
                service.upsert_object(wid, actor, spec["name"], spec["properties"],
                                      description=spec.get("description", ""),
                                      category=spec.get("category", "object"),
                                      state_machine=spec.get("state_machine"),
                                      identity=spec.get("identity"))
            for rel in args.get("relations", []):
                service.upsert_relation(wid, actor, rel["name"], rel["source"], rel["target"],
                                        description=rel.get("description", ""),
                                        cardinality=rel.get("cardinality", ""), inverse=rel.get("inverse", ""))
            return {"ontology_id": draft["id"]}
    current = verified_ontology(p, wid, actor, args, results)
    objects, relations = current["objects"], current.get("relations", {})
    if sid == "define_relations":
        return {"relations": sorted(relations)}
    if sid == "suggest_model":
        return {"missing_identity": [name for name, obj in current["objects"].items()
                                     if not obj.get("identity")]}
    if sid == "validate_model":
        problems = service.validate(wid, actor)
        if problems:
            raise ValidationError(str(problems))
        return {"validated": True}
    if sid == "save_draft":
        if current["lifecycle"] != "validated" or set(current["objects"]) != {
                obj["name"] for obj in args["objects"]}:
            raise ValidationError("validated draft not found")
        return {"ontology_id": current["id"], "lifecycle": current["lifecycle"],
                "object_count": len(objects), "relation_count": len(relations),
                "property_count": sum(len(obj["properties"]) for obj in objects.values())}
    raise ValidationError("unknown ontology step")


def rules(p, wid, actor, sid, args, results):
    refs = args["object_refs"]
    if not isinstance(refs, list) or not refs or any(
            not ref.startswith(args["object_type"] + "/") for ref in refs):
        raise ValidationError("select at least one object of the requested type")
    if sid in ("define_scope", "define_baseline"):
        return {"object_type": args["object_type"], "sample_size": len(refs)}
    if sid == "draft_condition":
        if args.get("actions"):
            raise ValidationError("automatic actions require separate approval")
        rule = p.rules.create(wid, actor, args["name"], args["object_type"],
                              args["condition"], message=args["name"], severity=args.get("severity", "error"))
        return {"version_ref": f"{rule['id']}@v{rule['version']}", "rule_id": rule["id"]}
    if sid in ("test_rule", "calculate_anomaly"):
        ref = (results["draft_condition"]["version_ref"] if sid == "test_rule"
               else args["rule_version"])
        period = args.get("time_range")
        report = p.rule.evaluate(wid, actor, ref, refs,
                                 {**period, "mode": "compare_endpoints"} if period else None)
        if not report["complete"] or report["rule"]["object_type"] != args["object_type"]:
            return BlockedCheck("规则评估不完整，请核对对象类型、可见范围和时间。", {
                "code": "incomplete_evaluation", "evidence_ref": report["evidence_ref"],
                "complete": report["complete"]})
        return {"evidence_ref": report["evidence_ref"], "hit_count": report["hit_count"]}
    if sid == "review_rule":
        return {**results["draft_condition"], "confirmed_at": p.ctx.clock()}
    if sid == "activate_rule":
        review = results["review_rule"]
        elapsed = datetime.fromisoformat(p.ctx.clock()) - datetime.fromisoformat(review["confirmed_at"])
        if not timedelta(0) <= elapsed < timedelta(minutes=10):
            raise ValidationError("rule confirmation expired")
        with p.ctx.transaction():
            p.rule._resolve_rule(wid, review["version_ref"])
            rule = p.rules.publish(wid, actor, review["rule_id"])
            if rule["lifecycle"] != "published":
                raise ValidationError("rule publication failed")
            return {"rule_id": rule["id"], "version": rule["version"]}
    if sid == "inspect_drivers":
        evidence = p.rule.get_evidence(wid, actor, results["calculate_anomaly"]["evidence_ref"])
        return {"rule_id": evidence["rule_id"], "hit_count": len(evidence["hits"])}
    if sid == "propose_actions":
        return {"next": "review_hits" if results["inspect_drivers"]["hit_count"] else "monitor",
                "evidence_ref": results["calculate_anomaly"]["evidence_ref"]}
    raise ValidationError("unknown rule step")


def dashboard(p, wid, actor, sid, args, results, context_ref):
    if sid == "choose_data":
        refs = args["query_refs"]
        if not isinstance(refs, list) or not refs:
            raise ValidationError("provide saved query references")
        return {"query_refs": refs}
    if sid == "compose_layout":
        plan = p.page_plan.plan(wid, actor, args, context_ref, args["query_refs"])
        if not plan["compilable"]:
            raise ValidationError(str(plan["unresolved"]))
        return {"draft_ref": plan["page_draft_ref"]}
    if sid == "preview_dashboard":
        out = p.view.compile(wid, actor, results["compose_layout"]["draft_ref"])
        if not out.get("compiled"):
            raise ValidationError(str(out["diagnostics"]))
        return {"artifact_ref": out["artifact_ref"]}
    if sid == "save_dashboard":
        ref = results["preview_dashboard"]["artifact_ref"]
        preview = p.view.preview(wid, actor, ref)
        if not preview["interactive"] or set(preview["query_refs"]) != set(args["query_refs"]):
            raise ValidationError("dashboard query binding mismatch")
        return {"artifact_ref": ref, "published": False}
    raise ValidationError("unknown dashboard step")


def mapping(p, wid, actor, sid, args, results):
    ref, keys = args["draft_ref"], args["key_fields"]
    if sid == "suggest_mapping":
        discovery = p.data.discover(wid, actor, args["source"], scope=[escape(args["asset"])])
        snapshot = discovery.get("snapshot_ref")
        if not snapshot or not any(a["name"] == args["asset"] and a["read_status"] == "readable"
                                   for a in discovery["assets"]):
            raise ValidationError("无法读取选择的数据表，请检查数据源权限和连接。")
        fields = args["mappings"]
        if isinstance(fields, dict):
            fields = [{"source_field": k, "target_property": v} for k, v in fields.items()]
        spec = p.mapping.configure(wid, actor, ref, snapshot, fields, key_fields=keys,
                                   asset=args["asset"], target_type=args["object_type"])
        return {"snapshot_ref": snapshot, "version": spec["version"]}
    snapshot = results["suggest_mapping"]["snapshot_ref"]
    if sid == "review_mapping":
        report = p.mapping.validate(wid, actor, ref, snapshot, keys, full=True)
        if report["mapping_version"] != results["suggest_mapping"]["version"]:
            raise ValidationError("mapping changed after preview")
        issues = [{key: b[key] for key in ("code", "field", "index", "count", "message") if key in b}
                  for b in report["blockers"]]
        summary = {"report_ref": report["report_ref"], "coverage": report["coverage"],
                   "blockers": issues, "draft_digest": report["draft_digest"]}
        blocking = [b for b in issues if b["code"] != "composite_key_unconfirmed"]
        if blocking:
            columns = [{key: f[key] for key in ("source_field", "target_property", "transform",
                        "null_policy", "errors", "first_error") if key in f} for f in report["fields"]]
            return BlockedCheck("映射未通过，请核对字段转换、主键和覆盖范围。", {
                **summary, "code": "mapping_blocked", "issue_count": len(blocking),
                "field_checks": columns, "mapping_version": report["mapping_version"]})
        return summary
    if sid == "save_mapping":
        with p.ctx.transaction():
            if p.mapping.get(wid, actor, ref)["version"] != results["suggest_mapping"]["version"]:
                raise ValidationError("mapping changed before confirmation")
            p.mapping.confirm_keys(wid, actor, ref, keys)
            report = p.mapping.validate(wid, actor, ref, snapshot, keys, full=True)
            if (report["coverage"] != results["review_mapping"]["coverage"]
                    or report["draft_digest"] != results["review_mapping"]["draft_digest"]):
                raise ValidationError("校验后源数据发生了变化，请重新核验。")
            if not report["valid"] or not report["coverage"]["full_scope"]:
                raise ValidationError("mapping requires complete validation: " + str(report["blockers"]))
            return {"draft_ref": ref, "report_ref": report["report_ref"], "coverage": report["coverage"]}
    raise ValidationError("unknown mapping step")
