"""Workspace opening and stable navigation routes (next-ai M02.1)."""

from __future__ import annotations

from copy import deepcopy
from typing import Any
from urllib.parse import parse_qsl

from ..errors import AccessDeniedError, ValidationError
from .common import ApplicationContext
from .objective_usecases import ListTodos

NAVIGATION_SCHEMA = "onto.workspace-navigation/1"

ROUTE_GROUPS = {
    "workspace": "工作台",
    "data": "数据",
    "ontology": "本体",
    "explore": "探索",
    "application": "应用",
    "governance": "治理",
}
ROUTES = [
    {"id": "workbench", "label": "工作台", "group": "workspace", "action": "workspace.read"},
    {"id": "assistant", "label": "AI 助手", "group": "workspace", "action": "workspace.read"},
    {"id": "data", "label": "数据", "group": "data", "action": "workspace.read"},
    {"id": "ontology", "label": "本体", "group": "ontology", "action": "workspace.read"},
    {"id": "state", "label": "对象实例", "group": "explore", "action": "workspace.read"},
    {"id": "metrics", "label": "指标", "group": "explore", "action": "workspace.read"},
    {"id": "smartui", "label": "智能视图", "group": "explore", "action": "workspace.read"},
    {"id": "aiview", "label": "AI视图", "group": "explore", "action": "workspace.read"},
    {"id": "capability", "label": "能力", "group": "application", "action": "workspace.read"},
    {"id": "application", "label": "应用", "group": "application", "action": "workspace.read"},
    {"id": "operations", "label": "运行", "group": "governance", "action": "workspace.read"},
    {"id": "security", "label": "权限", "group": "governance", "action": "security.read"},
    {"id": "settings", "label": "设置", "group": "governance", "action": "workspace.read"},
]
ROUTE_BY_ID = {row["id"]: row for row in ROUTES}
_ROUTE_ALIASES = {
    "home": "workbench", "objects": "state", "object": "state", "runtime": "operations",
    "permissions": "security", "permission": "security", "ai": "assistant",
    "governance": "security", "analytics": "metrics", "views": "smartui",
    "queries": "application", "capabilities": "capability",
}
QUICK_ACTIONS = [
    {"id": "connect_data", "label": "接入数据", "route": "data"},
    {"id": "create_ontology", "label": "创建本体", "route": "ontology"},
    {"id": "explore_data", "label": "探索数据", "route": "state"},
    {"id": "build_application", "label": "构建应用", "route": "application"},
]


def navigation_contract() -> dict:
    return {
        "schema": NAVIGATION_SCHEMA,
        "open": "workspace.open(space_ref, route) -> allowed_routes[], tasks[]",
        "groups": ROUTE_GROUPS,
        "routes": [row["id"] for row in ROUTES],
        "deep_link": "#/w/{workspace_id}/{route_id}?tab=...&return_to=...",
        "tasks": "real open todos with status, blocking reason and next action",
        "permission": "workspace.read; security.read for security; missing access is AccessDenied",
        "errors": ["access_denied", "validation (unknown route)"],
    }


def _to_route(raw: Any, workspace_id: str) -> tuple[str, dict[str, str]]:
    params: dict[str, str] = {}
    if isinstance(raw, dict):
        route_id = str(raw.get("id") or raw.get("nav") or raw.get("route") or "workbench")
        params = {str(k): str(v) for k, v in (raw.get("params") or {}).items()}
    elif raw is None or str(raw).strip() == "":
        route_id = "workbench"
    elif isinstance(raw, str):
        text = raw.strip()
        if "?" in text:
            path, query = text.split("?", 1)
            params = dict(parse_qsl(query, keep_blank_values=True))
        else:
            path = text
        if path.startswith("#/"):
            path = path[2:]
        elif path.startswith("#"):
            path = path[1:]
        parts = [part for part in path.split("/") if part]
        if len(parts) >= 3 and parts[0] == "w":
            if parts[1] != workspace_id:
                raise AccessDeniedError("deep link belongs to another workspace")
            route_id = parts[2]
        elif not parts:
            route_id = "workbench"
        else:
            route_id = parts[0]
    else:
        raise ValidationError("route must be a route id, deep link or mapping")
    route_id = _ROUTE_ALIASES.get(route_id.lower(), route_id.lower())
    if route_id not in ROUTE_BY_ID:
        raise ValidationError(f"unknown workspace route {route_id!r}")
    return route_id, params


class OpenWorkspace:
    """Resolve permitted navigation routes and live task cards for one opening."""

    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def _action_allowed(self, actor: str, workspace_id: str, action: str) -> bool:
        if self._ctx.security is not None:
            try:
                self._ctx.security.check_action(
                    actor, workspace_id, action, record=False, record_denials=False,
                    bind_context=False)
                return True
            except AccessDeniedError:
                return False
        try:
            self._ctx.require_action(actor, workspace_id, action)
            return True
        except AccessDeniedError:
            return False

    def __call__(self, workspace_id: str, actor: str, space_ref: str | None = None,
                 route: Any = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        if space_ref is not None:
            ref = str(space_ref).strip()
            accepted = {workspace_id, f"workspace://{workspace_id}", f"workspace:{workspace_id}"}
            if ref not in accepted:
                raise AccessDeniedError("space_ref does not resolve to this workspace")
        route_id, params = _to_route(route, workspace_id)
        allowed = []
        for spec in ROUTES:
            if self._action_allowed(actor, workspace_id, spec["action"]):
                row = {**deepcopy(spec), "group_label": ROUTE_GROUPS[spec["group"]],
                       "deep_link": f"#/w/{workspace_id}/{spec['id']}",
                       "requires_workspace": True}
                allowed.append(row)
        allowed_ids = {row["id"] for row in allowed}
        if route_id not in allowed_ids:
            raise AccessDeniedError(f"route {route_id!r} is not allowed for this actor")
        selected = deepcopy(next(row for row in allowed if row["id"] == route_id))
        selected["params"] = params
        selected["deep_link"] = _deep_link(workspace_id, route_id, params)
        selected["return_to"] = params.get("return_to") or _deep_link(
            workspace_id, "workbench")
        groups = []
        for group, label in ROUTE_GROUPS.items():
            ids = [row["id"] for row in allowed if row["group"] == group]
            if ids:
                groups.append({"id": group, "label": label, "routes": ids})
        tasks = self._tasks(workspace_id, actor, allowed_ids)
        quick = []
        for action in QUICK_ACTIONS:
            quick.append({**action, "enabled": action["route"] in allowed_ids,
                          "deep_link": f"#/w/{workspace_id}/{action['route']}"})
        return {
            "schema": NAVIGATION_SCHEMA, "workspace_id": workspace_id,
            "space_ref": f"workspace://{workspace_id}",
            "allowed_routes": allowed, "groups": groups,
            "route": selected, "return_to": selected["return_to"],
            "tasks": tasks, "quick_actions": quick,
            "cache_epoch": self._ctx.id_factory(),
        }

    def _tasks(self, workspace_id: str, actor: str,
               allowed_ids: set[str]) -> list[dict]:
        rows = ListTodos(self._ctx)(workspace_id, actor, "open")
        tasks = []
        for todo in rows:
            application_id = todo.get("application_id")
            if application_id and "application" in allowed_ids:
                route = "application"
                params = {"app": str(application_id), "tab": "objective"}
                next_label = "去处理"
            elif "operations" in allowed_ids:
                route = "operations"
                params = {}
                next_label = "查看运行"
            else:
                route = "workbench"
                params = {}
                next_label = "去工作台"
            detail = todo.get("detail") or todo.get("subject") or ""
            tasks.append({
                "id": todo.get("id"), "title": todo.get("title") or todo.get("subject")
                or "待处理任务",
                "status": todo.get("status") or "open",
                "kind": todo.get("kind") or "objective",
                "blocked": todo.get("status") == "open",
                "blocker": detail or None,
                "detail": detail,
                "application_id": application_id,
                "metric": todo.get("metric"),
                "next_action": {"label": next_label, "route": route, "params": params},
                "updated_at": todo.get("updated_at") or todo.get("created_at"),
            })
        return sorted(tasks, key=lambda row: str(row.get("id") or ""))


def _deep_link(workspace_id: str, route_id: str, params: dict[str, str] | None = None) -> str:
    from urllib.parse import urlencode
    query = urlencode(params or {})
    return f"#/w/{workspace_id}/{route_id}" + (f"?{query}" if query else "")


__all__ = ["OpenWorkspace", "navigation_contract", "ROUTES", "ROUTE_GROUPS",
           "QUICK_ACTIONS", "NAVIGATION_SCHEMA"]
