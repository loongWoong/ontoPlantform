"""Read-only checks for guided tasks. Validation never invokes an action or a model."""
from __future__ import annotations

from dataclasses import fields
import hashlib
import json
import math

from ..domain.ontology.model import Ontology, ObjectTypeSpec, PropertySpec, RelationSpec, TYPE_KINDS
from ..domain.ontology.validation import validate_ontology
from ..domain.rule.model import RuleSpec, validate_rule_definition
from ..errors import AccessDeniedError, PlatformError, ValidationError
from .common import published_ontology_row
from .ontology_mapping import TRANSFORMS, NULL_POLICIES
from .rule_trace import _normalize_window, _parse_time
from .task_contract import KINDS, TASK_GUIDE_SCHEMA, fields_for
from .task_templates import TEMPLATE_BY_ID
from .template_execution import release_snapshot
from .unified_objects import _FILTER_OPS


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _strings(values):
    return (isinstance(values, list) and 0 < len(values) <= 500 and all(map(_text, values))
            and len(values) == len(set(values)))


def _value_type(value, kind):
    if kind in ("string", "datetime"):
        return isinstance(value, str)
    if kind == "integer":
        return type(value) is int
    if kind == "number":
        return type(value) in (float, int) and math.isfinite(value)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "array":
        return isinstance(value, list)
    if kind == "object":
        return isinstance(value, dict)
    return False


def _check_keys(row, cls):
    unexpected = set(row) - {field.name for field in fields(cls)}
    if unexpected:
        raise ValidationError("请移除未定义的字段 " + "、".join(sorted(unexpected)))
    if not isinstance(row.get("description", ""), str):
        raise ValidationError("说明应为文本。")


def _validate_structure(inputs: dict) -> None:
    # Construct domain objects in memory so the preview has no persistence effects.
    ontology = Ontology(id="preview", workspace_id="preview", name=inputs["name"])
    for obj in inputs["objects"]:
        if not isinstance(obj, dict) or not _text(obj.get("name")):
            raise ValidationError("每个对象都要有名称。")
        _check_keys(obj, ObjectTypeSpec)
        if obj["name"] in ontology.objects:
            raise ValidationError("对象名称重复，请使用不同名称。")
        props = obj.get("properties")
        props = list(props.values()) if isinstance(props, dict) else props
        if not isinstance(props, list) or not props:
            raise ValidationError("每个对象至少需要一个属性。")
        seen = set()
        for prop in props:
            if (not isinstance(prop, dict) or not _text(prop.get("name"))
                    or prop.get("type", "string") not in TYPE_KINDS
                    or type(prop.get("required", False)) is not bool):
                raise ValidationError("请检查属性的名称、类型和必填设置。")
            _check_keys(prop, PropertySpec)
            if type(prop.get("unique", False)) is not bool or not isinstance(prop.get("enum", []), list):
                raise ValidationError("唯一性应为布尔值，枚举值应为列表。")
            if prop["name"] in seen:
                raise ValidationError("同一对象中存在重名属性。")
            seen.add(prop["name"])
        if obj.get("identity") and not _strings(obj["identity"]):
            raise ValidationError("主键必须是互不重复的属性名称列表。")
        ontology.upsert_object(ObjectTypeSpec.from_dict(obj))
    for relation in inputs.get("relations", []):
        if not isinstance(relation, dict) or not all(
                _text(relation.get(k)) for k in ("name", "source", "target")):
            raise ValidationError("关系需要名称、起点对象和终点对象。")
        _check_keys(relation, RelationSpec)
        if relation["name"] in ontology.relations:
            raise ValidationError("存在重名关系。")
        ontology.upsert_relation(RelationSpec.from_dict(relation))
    errors = validate_ontology(ontology)
    if errors:
        raise ValidationError("；".join(errors[:4]))


def _validate_mapping(inputs, props):
    fields = inputs["mappings"]
    if isinstance(fields, dict):
        fields = [{"source_field": k, "target_property": v} for k, v in fields.items()]
    seen = set()
    for row in fields:
        if not isinstance(row, dict) or not _text(row.get("source_field")):
            raise ValidationError("映射需要指定源字段。")
        name = row.get("target_property")
        if not _text(name) or name not in props or name in seen:
            raise ValidationError("目标属性必须存在且不能重复映射。")
        if (row.get("transform", "raw") not in TRANSFORMS
                or row.get("null_policy", "error") not in NULL_POLICIES):
            raise ValidationError("请选择有效的转换方式和空值策略。")
        seen.add(name)
    required = {k for k, prop in props.items() if prop.get("required")}
    if not required.issubset(seen):
        raise ValidationError("请映射全部必填属性，缺少 " + "、".join(sorted(required - seen)))
    if not set(inputs["key_fields"]).issubset(seen):
        raise ValidationError("主键必须从已经映射的目标属性中选择。")


def _validate_filters(values, props):
    if len(values) > 32:
        raise ValidationError("筛选条件最多 32 项。")
    for key, value in values.items():
        field, _, op = key.partition("__")
        if field not in props and field != "$id":
            raise ValidationError(f"找不到筛选属性 {field}。")
        if op and op not in _FILTER_OPS:
            raise ValidationError(f"不支持条件 {op}。")
        kind = "string" if field == "$id" else props[field]["type"]
        if op == "in" and (not isinstance(value, list) or not value):
            raise ValidationError("多值筛选需要非空列表。")
        if op == "contains":
            if kind not in ("array", "string"):
                raise ValidationError("包含条件仅支持文本或列表。")
            if kind == "array":
                continue
        if op in ("gt", "gte", "lt", "lte") and kind not in ("number", "integer", "string", "datetime"):
            raise ValidationError("该属性不支持大小比较。")
        if not all(_value_type(v, kind) for v in (value if op == "in" else [value])):
            raise ValidationError(f"{field} 的条件值应符合 {kind} 类型。")


def _resource_checks(platform, wid, actor, template_id, args, add):
    ctx = platform.ctx
    resources = {}
    ontology = published_ontology_row(ctx, wid) or {}
    objects = ontology.get("objects") or {}
    obj = args.get("object_type")
    resources["ontology"] = [ontology.get("id"), ontology.get("version"), ontology.get("schema_fingerprint")]
    if template_id == "create_ontology":
        if ctx.repo.list("ontology", wid):
            add("name", "already_exists", "该空间已有本体。可在本体页修订，或在空工作空间新建。")
        _validate_structure(args)
        return resources
    if template_id in ("connect_data", "configure_mapping"):
        source = ctx.repo.get("datasource", wid, args["source"])
        if not source:
            add("source", "unavailable", "数据源不可用，请先在数据页配置连接。")
            return resources
        field = "dataset" if template_id == "connect_data" else "asset"
        asset = args[field]
        from .mapping_scan import asset_options
        options = {item["id"]: item["columns"] for item in asset_options(source)}
        if asset not in options:
            add(field, "unavailable", "在此数据源中找不到这张表，请刷新后重新选择。")
        resources["source"] = fingerprint([source, options.get(asset)])
        if template_id == "configure_mapping":
            draft = platform.ontology_edit.get(wid, actor, args["draft_ref"])
            objects = draft["objects"]
            resources["draft"] = fingerprint(draft)
            spec = platform.mapping._spec(wid, args["draft_ref"])
            resources["mapping"] = (spec or {}).get("version")
    if obj and obj not in objects:
        add("object_type", "unavailable", "找不到该对象类型，请检查目标草稿或当前生效的本体。")
        return resources
    if template_id == "configure_mapping":
        _validate_mapping(args, objects[obj]["properties"])
        fields = args["mappings"]
        columns = set(options.get(asset, []))
        names = list(fields) if isinstance(fields, dict) else [r["source_field"] for r in fields]
        if columns and not set(names).issubset(columns):
            add("mappings", "unknown_column", "源字段不存在，请检查数据表的列名。")
    if template_id == "publish_ontology":
        ctx.require_action(actor, wid, "release.deploy")
        resources["candidate"] = release_snapshot(ctx, wid, args["version"])
    if template_id == "query_objects":
        from .task_sources import validate_paths
        _validate_filters(args.get("filters", {}), objects[obj]["properties"])
        hidden = platform.objects._masked_fields(wid, actor, obj)
        if any(k.split("__")[0] in hidden for k in args.get("filters", {})):
            raise AccessDeniedError("无权按受限属性筛选。")
        try:
            validate_paths(platform, wid, actor, obj, args.get("paths"))
        except ValidationError as exc:
            add("paths", "invalid_path", str(exc))
    if template_id in ("create_rule", "analyze_anomaly"):
        refs = args["object_refs"]
        for ref in refs:
            if not ref.startswith(obj + "/") or len(ref) <= len(obj) + 1:
                add("object_refs", "wrong_type", "样本对象必须属于当前选定的对象类型。")
                break
            platform.action._target_visible(wid, actor, ref)
        if template_id == "create_rule":
            hidden = platform.objects._masked_fields(wid, actor, obj)
            if hidden:
                def references_hidden(node):
                    if isinstance(node, dict):
                        return (isinstance(node.get("field"), str) and node["field"] in hidden or
                                any(references_hidden(v) for v in node.values()))
                    return isinstance(node, list) and any(references_hidden(v) for v in node)
                if references_hidden(args["condition"]):
                    raise AccessDeniedError("无权使用受限属性创建规则。")
            problems = validate_rule_definition(RuleSpec(
                name=args["name"], object_type=obj, condition=args["condition"],
                severity=args.get("severity", "error"), message=args["name"]), objects[obj])
            if problems:
                add("condition", "invalid_rule", "；".join(problems[:4]))
    if template_id in ("analyze_anomaly", "diagnose_repair"):
        row = platform.rule._resolve_rule(wid, args["rule_version"])
        expected = obj or args["object_ref"].split("/", 1)[0]
        if row["object_type"] != expected or row["lifecycle"] != "published":
            add("rule_version", "wrong_rule", "请选择与目标对象类型匹配的已发布规则。")
        resources["rule"] = fingerprint(row)
        if "time_range" in args:
            period = args["time_range"]
            try:
                if set(period) != {"start", "end"}:
                    raise ValidationError("请同时指定开始和结束时间。")
                window = _normalize_window({**period, "mode": "compare_endpoints"})
                if row.get("kind") == "aggregate":
                    raise ValidationError("聚合规则仅支持当前状态试算。")
                entries = ctx.gateway_for(wid).observe_changes(0)
                if not entries or window["start"] < _parse_time(entries[0]["ts"]):
                    raise ValidationError("开始时间超出可用的对象变更历史。")
                if window["end"] > _parse_time(ctx.clock()):
                    raise ValidationError("结束时间不能晚于当前时间。")
                resources["time_range"] = window
            except ValidationError as exc:
                add("time_range", "invalid_range", str(exc))
    if template_id in ("execute_action", "diagnose_repair"):
        definition = platform.action.get(wid, actor, args.get("capability_id") or args.get("action_ref"))
        target = args.get("target") or args.get("object_ref")
        actual = platform.action._target_visible(wid, actor, target)
        if actual["type"] != definition["target_type"]:
            add("target" if "target" in args else "object_ref", "wrong_type", "业务动作与目标类型不匹配。")
        platform.action._validate_params(definition, args.get("args", {}))
        resources["action"] = definition["action_digest"]
        resources["target"] = fingerprint(actual)
    if template_id == "build_dashboard":
        resources["queries"] = []
        for ref in args["query_refs"]:
            meta, issue = platform.page_plan._query_meta(wid, actor, ref)
            if issue:
                add("query_refs", "missing_binding", "查询不可用或没有执行证据，请先保存查询。")
            else:
                evidence = platform.query.get_evidence(wid, actor, meta["evidence_ref"])
                if evidence.get("query_ref") != ref:
                    add("query_refs", "mismatch", "查询与证据编号不匹配，请重新保存。")
                resources["queries"].append(fingerprint([meta, evidence["input_digest"]]))
    return resources


def validate_inputs(platform, workspace_id, actor, template_id, inputs):
    ctx = platform.ctx
    ctx.require(actor, workspace_id, "editor")
    if not isinstance(template_id, str) or template_id not in TEMPLATE_BY_ID:
        raise ValidationError("请从任务目录中选择任务。")
    if not isinstance(inputs, dict):
        raise ValidationError("任务输入必须是对象。")
    template = TEMPLATE_BY_ID[template_id]
    spec = KINDS[template_id]
    issues = []
    resources = {}

    def add(key, code, message):
        issues.append({"field": key, "code": code, "message": message})

    for key in inputs:
        if key not in spec.fields:
            add(key, "unknown_field", "该任务不接受此字段，请移除。")
    for field in fields_for(template):
        key = field["key"]
        value = inputs.get(key)
        if key not in inputs or value is None or value == "" or value == [] or value == {}:
            if field["required"]:
                add(key, "required", "请填写" + field["label"] + "。")
            elif key in inputs and value is None:
                add(key, "invalid_type", "未设置的可选字段请省略。")
            elif key not in inputs:
                continue
            if field["required"] or value is None:
                continue
        kind = field["kind"]
        if kind in ("choice", "text"):
            valid = _text(value)
        elif kind == "multi":
            valid = _strings(value)
        elif kind == "integer":
            valid = type(value) is int and 1 <= value <= 500
        elif kind in ("objects", "relations", "paths"):
            valid = isinstance(value, list) and all(isinstance(v, dict) for v in value)
        elif kind == "mapping":
            valid = isinstance(value, (dict, list))
        else:
            valid = isinstance(value, dict)
        if not valid:
            add(key, "invalid_type", "最多返回条数应为 1 到 500 之间的整数。" if kind == "integer"
                else "请检查" + field["label"] + "的类型和取值。")
    digest = None
    if not issues:
        try:
            resources = _resource_checks(platform, workspace_id, actor, template_id, inputs, add)
            if not issues:
                digest = fingerprint([workspace_id, actor, template_id, inputs, resources])
        except AccessDeniedError:
            raise
        except PlatformError as exc:
            add({"create_ontology": "objects", "configure_mapping": "mappings", "query_objects": "filters",
                 "execute_action": "args", "diagnose_repair": "action_ref", "publish_ontology": "version",
                 "analyze_anomaly": "rule_version", "create_rule": "condition"}.get(template_id, ""),
                "invalid_resource", str(exc))
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            add("", "invalid_type", "请检查嵌套字段的名称、类型和取值。")
    return {"schema": TASK_GUIDE_SCHEMA, "template_id": template_id,
            "valid": not issues, "issues": issues, "preview_digest": digest,
            "risk": spec.risk, "impact": spec.impact, "executed": False}

