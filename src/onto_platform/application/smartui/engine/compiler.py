"""Emit only registered components and platform-authorized mutations."""
import json
import re
from time import perf_counter
from types import SimpleNamespace

from onto_platform.errors import ValidationError
from onto_platform.application.smartui.catalog import PERSPECTIVES
from onto_platform.application.smartui.views.spatial import SPATIAL_VIEW_TYPES
from .models import derive_capabilities, extract_program_tool_names
from .planner import PERSPECTIVE_VIEW
from .rules import digest

COMPONENTS = dict(zip(PERSPECTIVES, (
    "ObjectCard", "RelationGraph", "EventTimeline", "GeoMap", "StatisticChart",
    "StatePanel", "AnalysisPanel", "ActionPanel")))
SPATIAL = {"gis": "GISMap", "scene25d": "Scene25D", "twin3d": "Twin3D"}
DEFAULTS = {"int": 0, "integer": 0, "float": 0, "double": 0, "number": 0,
            "decimal": 0, "bool": False, "boolean": False}


def quote(value):
    return json.dumps(str(value), ensure_ascii=False)


def identifier(key):
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", key):
        raise ValidationError(f"无效的动作参数名 {key!r}")
    return key


def compile_blueprint(blueprint, ontology, roles, *, base_diagnostics=(), permission_context=None):
    started = perf_counter()
    context = blueprint["context"]
    obj = ontology.object(context["object"])
    if not obj or not obj.is_query_root:
        raise ValidationError("视图对象不是当前本体的查询根")
    caps = {cap.perspective: cap for cap in derive_capabilities(ontology, obj.name)}
    focus = (context.get("focus") or {}).get("value") or ""
    lines = [f"$plate = {quote(focus)}", "$selected = null"]
    tools, decisions, buttons, views = [], [], [], []
    allowed, denied = [], []
    layout = ["header"]
    title = blueprint.get("displayName") or obj.display_name
    lines.append(f'header = SectionHeader({quote(title)}, {quote(focus)}, {quote(obj.display_name)})')

    def tool(name, kind, description, parameters=()):
        properties = {"plate": {"type": "string"}}
        for param in parameters:
            default = DEFAULTS.get(param.type.lower(), "")
            kind_name = "boolean" if isinstance(default, bool) else "number" if default == 0 else "string"
            properties[param.name] = {"type": kind_name, "title": param.display_name}
        tools.append(dict(name=name, kind=kind, description=description,
                          inputSchema=dict(type="object", required=list(properties), properties=properties)))

    requested = blueprint.get("actions") or []
    for index, action in enumerate(ontology.actions):
        key = action.action_id
        permitted = bool(action.enabled and set(roles).intersection(action.roles))
        parameters = [dict(name=p.name, type=p.type, displayName=p.display_name,
                           required=p.required) for p in action.parameters]
        decisions.append(dict(actionId=key, displayName=action.display_name, roles=list(action.roles),
                              allowed=permitted, parameters=parameters,
                              reason="" if permitted else "当前角色无执行权限"))
        if not permitted:
            denied.append(key)
            continue
        if key not in requested or not any(v["perspective"] == "action" for v in blueprint["views"]):
            continue
        allowed.append(key)
        args = ["plate: $plate"]
        for param in action.parameters:
            default = json.dumps(DEFAULTS.get(param.type.lower(), ""))
            args.append(f"{identifier(param.name)}: {default}")
        tool(key, "mutation", action.description, action.parameters)
        lines.append(f'm_{index} = Mutation({quote(key)}, {{ {", ".join(args)} }})')
        lines.append(f'b_{index} = ActionButton({quote(action.display_name)}, {quote(action.description)}, '
                     f'@Run(m_{index}), "primary", {quote(key)}, {quote(" / ".join(action.roles))})')
        buttons.append(f"b_{index}")

    for view in blueprint["views"]:
        p = view["perspective"]
        if p not in caps or f"v_{p}" in layout:
            raise ValidationError(f"不支持或重复的视角 {p!r}")
        options = view.get("options") or {}
        display = options.get("display")
        component, kind = COMPONENTS[p], PERSPECTIVE_VIEW[p]
        if p == "location" and display in SPATIAL:
            component, kind = SPATIAL[display], SPATIAL_VIEW_TYPES[display]
        if p == "statistics" and (display == "table" or options.get("chartType") == "table"):
            component, kind = "DataTable", "table"
        label = view.get("title") or caps[p].title
        views.append(dict(perspective=p, component=component, type=kind, title=label,
                          evidence=caps[p].evidence, options=options))
        tool("view_" + p, "query", label)
        lines.append(f'q_{p} = Query("view_{p}", {{ plate: $plate }}, {{ rows: [] }})')
        args = [quote(label), f"q_{p}.rows"]
        if p in ("relationship", "timeline", "location"):
            args.append("$selected")
        if p == "action":
            args.insert(1, "[" + ", ".join(buttons) + "]")
            args.append(quote(f"当前角色可执行 {len(buttons)} 个动作"))
        lines.append(f'v_{p} = {component}({", ".join(args)})')
        layout.append("v_" + p)
    if not views:
        raise ValidationError("规则未选出当前对象支持的视角")
    lines.append(f'root = Stack([{", ".join(layout)}], "dashboard")')
    program = "\n".join(lines) + "\n"
    names = extract_program_tool_names(program)
    if names != {t["name"] for t in tools} or len(names) != len(tools):
        raise ValidationError("查询与动作名称不唯一或未声明")
    payload = dict(blueprint=blueprint, program=program, tools=tools, viewMap=views,
                   permissions=dict(callerRoles=list(roles), decisions=decisions,
                                    allowed=allowed, denied=denied),
                   diagnostics=[d.to_dict() for d in base_diagnostics],
                   toolsInProgram=sorted(names), programHash=digest(program),
                   compileMs=round((perf_counter() - started) * 1000, 3))
    return SimpleNamespace(program=program, tools=[SimpleNamespace(**t) for t in tools],
                           errors=(), diagnostics=base_diagnostics, to_dict=payload.copy)
