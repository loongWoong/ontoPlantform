"""Deterministic operations for standard plans. Never infer success from navigation."""
from datetime import datetime, timedelta
from glob import escape
import hashlib
import json

from ..errors import AccessDeniedError, ValidationError
from . import template_domains, task_recovery
from .releases import DEPLOYMENT_ID, current_release, schema_fingerprint, missing_capability_ids, deploy_release


def release_snapshot(ctx, wid, target):
    candidate = ctx.repo.get("release", wid, target)
    if not candidate:
        raise ValidationError("release not found; supply the immutable release ID")
    if (schema_fingerprint(candidate["schema"]) != candidate["fingerprint"]
            or missing_capability_ids(ctx, wid, candidate)):
        raise ValidationError("release integrity check failed")
    current = current_release(ctx, wid) or {}
    return {"release_id": target, "fingerprint": candidate["fingerprint"],
            "baseline": current.get("id"), "previous_fingerprint": current.get("fingerprint")}


def query_result(platform, wid, actor, query):
    from .task_sources import validate_paths
    validate_paths(platform, wid, actor, query["object_type"], query.get("paths"))
    masked = platform.objects._masked_fields(wid, actor, query["object_type"])
    if any(k.split("__")[0] in masked for k in query.get("filters", {})):
        raise AccessDeniedError("无权按受限属性筛选。")
    response = platform.channel.invoke(wid, actor, "objects.query", query)
    page = response["result"]
    rows = page["records"]
    # Never persist actor-specific object details in a shared workflow.
    digest = hashlib.sha256(json.dumps(
        [row["object"] for row in rows], sort_keys=True, default=str).encode()).hexdigest()
    lineage = hashlib.sha256(json.dumps(
        [[r["paths"], r["conflicts"]] for r in rows], sort_keys=True, default=str).encode()).hexdigest()
    return page, {"count": len(rows), "object_type": query["object_type"], "result_digest": digest,
                  "lineage_digest": lineage,
                  "total": page["total"], "merged_duplicates": page["merged_duplicates"],
                  "conflict_count": page["conflict_count"], "identity_masked": page["identity_masked_fallback"]}


def _inspect_asset(platform, wid, actor, source, dataset, limit):
    row = platform.ctx.must_get("datasource", wid, source)
    if row["kind"] != "sqlite":
        return platform.data.preview_source(wid, actor, source, dataset, limit=limit)
    platform.ctx.require(actor, wid, "editor")
    discovery = platform.source_discovery
    discovery._validate_config(row)
    assets, _, _ = discovery._sqlite_assets(wid, source, row, discovery._scope([escape(dataset)]), limit)
    if not assets or assets[0]["name"] != dataset or assets[0]["read_status"] != "readable":
        raise ValidationError("无法读取选择的表。")
    asset = assets[0]
    return {"columns": [c["name"] for c in asset["columns"]], "rows": asset["sample"],
            "total": asset["row_count"]}


def execute(platform, ctx, actor, task, step):
    wid, inputs = task["workspace_id"], task["inputs"]
    sid, results = step["id"], task["results"]
    if sid in ("inspect_source", "choose_source", "probe_schema"):
        source = inputs.get("connection") or inputs["source"]
        if sid == "probe_schema":
            sample = _inspect_asset(platform, wid, actor, source, inputs["dataset"], limit=1)
            return {"columns": sample["columns"], "total": sample["total"]}
        return platform.data.test_source(wid, actor, source)
    template = task["template_id"]
    if template == "create_ontology":
        return template_domains.ontology(platform, wid, actor, sid, inputs, results)
    if template == "configure_mapping":
        return template_domains.mapping(platform, wid, actor, sid, inputs, results)
    if template in ("create_rule", "analyze_anomaly"):
        return template_domains.rules(platform, wid, actor, sid, inputs, results)
    if template == "build_dashboard":
        return template_domains.dashboard(platform, wid, actor, sid, inputs, results,
                                          task.get("context_ref"))
    if template == "connect_data":
        source = inputs.get("connection") or inputs["source"]
        if sid == "suggest_mapping":
            columns = results["probe_schema"]["columns"]
            return {"key_candidates": [k for k in columns if k.lower().endswith("id")]}
        if sid == "preview_sample":
            sample = _inspect_asset(platform, wid, actor, source, inputs["dataset"], limit=5)
            if sample["columns"] != results["probe_schema"]["columns"]:
                raise ValidationError("source columns changed")
            return {"sample_size": len(sample["rows"]), "columns": sample["columns"]}
        if sid == "confirm_ingest":
            discovered = platform.data.discover(wid, actor, source, scope=[escape(inputs["dataset"])])
            asset = next((a for a in discovered["assets"] if a["name"] == inputs["dataset"]), None)
            if (not asset or asset["read_status"] != "readable" or not discovered.get("snapshot_ref")
                    or [c["name"] for c in asset["columns"]] != results["probe_schema"]["columns"]):
                raise ValidationError("表结构已变或不可读，请重新检查连接。")
            return {"snapshot_ref": discovered["snapshot_ref"], "mode": "metadata_and_masked_sample",
                    "sample_count": asset["sample_count"], "column_count": len(asset["columns"])}
    if template == "diagnose_repair":
        if sid == "collect_evidence":
            report = platform.diagnostics(wid, actor)
            return {"generated_at": report["generated_at"], "failed": report["query"]["failed"],
                    "timeouts": report["query"]["timeout_count"]}
        target, ref = inputs["object_ref"], inputs["action_ref"]
        if sid in ("identify_cause", "verify_fix"):
            if sid == "verify_fix":
                receipt = platform.action.get_receipt(wid, actor, results["apply_fix"]["receipt_ref"])
                if (receipt["status"] != "succeeded"
                        or not receipt["verification"].get("readback_ok")
                        or receipt["verification"].get("downstream_verified") is False
                        or receipt["verification"].get("unexpected_fields")
                        or not receipt["verification"].get("affected_change_count")):
                    raise ValidationError("repair requires reconciliation: " + receipt["receipt_ref"])
            check = platform.rule.evaluate(wid, actor, inputs["rule_version"], [target])
            if (not check["complete"] or (sid == "identify_cause") != bool(check["hit_count"])
                    or (sid == "verify_fix" and check["rule_version"] != results["identify_cause"]["rule_version"])):
                raise ValidationError("repair condition not satisfied: " + check["evidence_ref"])
            return {"evidence_ref": check["evidence_ref"], "hits": check["hit_count"],
                    "rule_version": check["rule_version"]}
        if sid == "propose_fix":
            preview = platform.action._preview(wid, actor, ref, target, inputs.get("args"), workflow_id=task["id"],
                                              idempotency_key="repair:" + task["id"])
            request = platform.action._request_approval(wid, actor, preview["preview_ref"], workflow_id=task["id"])
            return {"preview_ref": preview["preview_ref"], "approval_ref": request["approval_ref"]}
        if sid == "approve_fix":
            return results["propose_fix"]
        if sid == "apply_fix":
            definition = platform.rule._resolve_rule(wid, inputs["rule_version"])
            if definition["version"] != results["identify_cause"]["rule_version"]:
                raise ValidationError("repair rule changed after preview")
            outcome = platform.action._execute(wid, actor, ref, target, **results["approve_fix"],
                                               workflow=task_recovery.binding(task, step))
            return {"receipt_ref": outcome["receipt_ref"], "status": outcome["status"]}
    if task["template_id"] == "execute_action":
        action = platform.action
        ref, target = inputs["capability_id"], inputs["target"]
        if sid == "validate_input":
            definition = action.get(wid, actor, ref)
            action._validate_params(definition, inputs.get("args", {}))
            return {"action_ref": ref, "target": target}
        if sid == "preview_impact":
            preview = action._preview(wid, actor, ref, target, inputs.get("args"), workflow_id=task["id"],
                                     idempotency_key="workflow:" + task["id"])
            return {"preview_ref": preview["preview_ref"],
                    "affected_fields": preview["impact"]["affected_fields"]}
        if sid == "explain_impact":
            preview_ref = results["preview_impact"]["preview_ref"]
            request = action._request_approval(wid, actor, preview_ref, workflow_id=task["id"])
            return {"preview_ref": preview_ref, "approval_ref": request["approval_ref"]}
        if sid == "approve_action":
            return results["explain_impact"]
        if sid == "invoke_action":
            outcome = action._execute(wid, actor, ref, target, **results["approve_action"],
                                      workflow=task_recovery.binding(task, step))
            return {"receipt_ref": outcome["receipt_ref"], "status": outcome["status"]}
        if sid == "verify_outcome":
            receipt = action.get_receipt(wid, actor, results["invoke_action"]["receipt_ref"])
            verification = receipt.get("verification") or {}
            if (receipt["status"] != "succeeded" or not verification.get("readback_ok")
                    or verification.get("downstream_verified") is False
                    or verification.get("unexpected_fields")
                    or not (verification.get("affected_change_count")
                            or (verification.get("handler_verification") or {}).get("ok") is True)):
                raise ValidationError("action not verified; reconcile " + receipt["receipt_ref"])
            return {"receipt_ref": receipt["receipt_ref"], "verified": True,
                    "change_count": verification.get("affected_change_count", 0)}
    if task["template_id"] == "query_objects":
        name = inputs["object_type"]
        if sid == "resolve_scope":
            spec = platform.channel.invoke(wid, actor, "object.type.describe",
                                           {"object_type": name})["result"]["spec"]
            if not spec:
                raise ValidationError("unknown object type")
            from .task_sources import validate_paths
            validate_paths(platform, wid, actor, name, inputs.get("paths"))
            return {"object_type": name, **({"paths": inputs["paths"]} if "paths" in inputs else {})}
        if sid == "interpret_intent":
            filters = inputs.get("filters", {})
            if not isinstance(filters, dict):
                raise ValidationError("filters must be an object")
            return {"filters": filters}
        if sid == "build_query":
            limit = inputs.get("limit", 50)
            if type(limit) is not int or not 1 <= limit <= 500:
                raise ValidationError("limit must be an integer from 1 to 500")
            return {**results["resolve_scope"], **results["interpret_intent"], "limit": limit}
        if sid in ("run_query", "verify_result"):
            _, summary = query_result(platform, wid, actor, results["build_query"])
            if sid == "verify_result" and summary != results["run_query"]:
                raise ValidationError("query results changed; refresh the query")
            return summary
    if task["template_id"] == "publish_ontology":
        target = inputs["version"]
        snap = release_snapshot(ctx, wid, target)
        if sid == "validate_ontology":
            return snap
        if sid == "verify_health":
            deployment = ctx.repo.get("deployment", wid, DEPLOYMENT_ID) or {}
            if (snap["baseline"] != target or deployment.get("status") != "active"
                    or deployment.get("fingerprint") != snap["fingerprint"]):
                raise ValidationError("deployed schema or version mismatch")
            return {"verified": True, "release_id": target, "fingerprint": snap["fingerprint"]}
        if results.get("validate_ontology") != snap:
            raise ValidationError("deployment changed; replan before publishing")
        if sid == "review_diff":
            return {**snap, "schema_changed": snap["previous_fingerprint"] != snap["fingerprint"]}
        if sid == "explain_diff":
            return {"from": snap["baseline"], "to": target,
                    "schema_changed": results["review_diff"]["schema_changed"]}
        if sid in ("approve_publish", "publish_release"):
            ctx.require_action(actor, wid, "release.deploy")
            if actor != task["owner"]:
                raise AccessDeniedError("only the plan owner may confirm and deploy")
            if sid == "approve_publish":
                return {"actor": actor, "snapshot": snap, "confirmed_at": ctx.clock()}
            approval = results["approve_publish"]
            age = datetime.fromisoformat(ctx.clock()) - datetime.fromisoformat(approval["confirmed_at"])
            if (approval["actor"] != actor or approval["snapshot"] != snap
                    or not timedelta(0) <= age < timedelta(minutes=10)):
                raise ValidationError("confirmation expired or changed; replan")
            deploy_release(ctx, wid, actor, target, workflow=task_recovery.binding(task, step),
                           expected_baseline=snap["baseline"])
            return {"release_id": target, "status": "succeeded"}
    raise ValidationError("no verified handler for this template step")
