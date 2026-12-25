"""B0 capability inventory and coverage diff (next-ai M01.1).

This is a source-level inventory, not a runtime permission model.  It records
what is discoverable/callable today, where each entry point lives, and which
entry points still need a canonical business mapping.  Nothing here grants
access: every title is descriptive evidence for the catalogue work.
"""

from __future__ import annotations

import ast
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import inspect
import json
from pathlib import Path
import re
from typing import Any, Iterable

from ..errors import ValidationError
from .common import ApplicationContext

INVENTORY_SCHEMA = "onto.capability-inventory/1"
REPO_ROOT = Path(__file__).resolve().parents[3]

# Legacy MCP names are compatibility aliases.  They must not appear as a
# second business capability in the inventory.
MCP_ALIASES = {
    "workspace_describe": "ontology_describe",
    "workspace_find": "objects_query",
    "workspace_get": "object_get",
    "workspace_related": "object_related",
    "workspace_ask": "ask",
}
ASSISTANT_TOOL_ALIASES = {
    "describe_ontology": "ontology_describe",
    "describe_object": "object_type_describe",
    "find": "objects_query",
    "get": "object_get",
    "related": "object_related",
    "invoke_capability": "capability_invoke",
    "named_query": "app_query_run",
}
# A few callable service objects are not MCP admin actions but are the
# implementation behind an existing tool.  Keep their route surface on the
# same business entry instead of dropping it into the gap bucket.
ROUTE_SERVICE_ALIASES = {
    "unified_objects": "objects_query",
}
_HTTP_HANDLERS = {
    "_get": ("GET", ()), "_post": ("POST", ()),
    "_delete": ("DELETE", ()), "_put": ("PUT", ()), "_patch": ("PATCH", ()),
    "_get_p2": ("GET", ()), "_post_p2": ("POST", ()),
    "_delete_p2": ("DELETE", ()),
    "_get_security": ("GET", ("security",)),
    "_post_security": ("POST", ("security",)),
    "_get_standards": ("GET", ("standards",)),
    "_workflow_get": ("GET", ("ontology", "workflow")),
    "_workflow_post": ("POST", ("ontology", "workflow")),
    "_workflow_delete": ("DELETE", ("ontology", "workflow")),
}


def inventory_contract() -> dict:
    """Describe the report shape and its deliberate limits."""
    return {
        "schema": INVENTORY_SCHEMA,
        "channels": ["usecase", "assistant_tool", "route", "ui_button", "sdk"],
        "kinds": ["read", "write", "internal"],
        "status_fields": [
            "discoverable", "callable", "completable", "verified",
            "controlled_alternative",
        ],
        "diff": "inventory.diff(base, revision) accepts two scanned snapshots; "
                "entries[] contains added/removed/changed business ids and "
                "gaps[] contains added/resolved gaps. Source locations survive.",
        "permission": "workspace.read (viewer); the report itself is read-only",
        "response": {
            "entries": "array of capability entries (one per business_id)",
            "gaps": "array of unmapped/missing source records",
            "entries[].surfaces": "array of {channel, identifier, source, line?, read_only}",
            "entries[].status": "booleans discoverable/callable/completable/verified",
        },
        "example": {
            "entries": [{
                "business_id": "objects_query",
                "aliases": ["workspace_find"],
                "kind": "read",
                "surfaces": [{"channel": "assistant_tool", "identifier": "objects_query",
                              "source": "src/onto_platform/interfaces/mcp.py"}],
            }],
            "gaps": [{"kind": "unmapped_ui_button", "channel": "ui_button",
                      "identifier": "新增操作", "source": "frontend/src/views/New.tsx", "line": 1}],
        },
        "errors": [
            {"code": "validation", "when": "base/revision is not a snapshot or schema mismatches"},
            {"code": "access_denied", "when": "actor is not a workspace viewer"},
        ],
        "constraints": "Business ids are deduplicated; aliases resolve to one "
                       "entry; unmapped source records are retained in gaps.",
    }


def _rel(path: str | Path, root: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(root.resolve()))
    except (ValueError, OSError):
        return str(path)


def _safe_source(obj: Any, root: Path) -> tuple[str | None, int | None]:
    try:
        if not inspect.isfunction(obj) and not inspect.ismethod(obj):
            obj = getattr(obj, "__call__", obj)
        path = inspect.getsourcefile(obj)
        line = inspect.getsourcelines(obj)[1] if path else None
        return (_rel(path, root), line) if path else (None, None)
    except (OSError, TypeError, IndexError):
        return None, None


def _entry(capabilities: dict[str, dict], business_id: str, *,
           kind: str | None = None, name: str | None = None) -> dict:
    row = capabilities.setdefault(business_id, {
        "business_id": business_id,
        "name": name or business_id,
        "kind": kind or "read",
        "aliases": [],
        "surfaces": [],
        "discoverable": False,
        "callable": False,
        "completable": False,
        "verified": False,
        "controlled_alternative": None,
    })
    if kind == "write":
        row["kind"] = "write"
        row["controlled_alternative"] = (
            row.get("controlled_alternative")
            or "platform_manage(confirm=true, idempotency_key=...) / 独立审批")
    if name and row["name"] == row["business_id"]:
        row["name"] = name
    return row


def _add_surface(row: dict, *, channel: str, identifier: str,
                 source: str | None, read_only: bool,
                 line: int | None = None, **extra: Any) -> None:
    surface = {"channel": channel, "identifier": identifier,
               "source": source, "read_only": read_only}
    if line is not None:
        surface["line"] = line
    surface.update({key: value for key, value in extra.items() if value is not None})
    if surface not in row["surfaces"]:
        row["surfaces"].append(surface)
    row["discoverable"] = True
    row["callable"] = True
    if channel == "sdk":
        row.setdefault("sdk", True)


def _read_admin_actions(platform: Any, root: Path,
                        capabilities: dict[str, dict]) -> None:
    # Import lazily: mcp.py imports bootstrap, which must be fully loaded first.
    from ..interfaces import mcp as adapter
    domains = adapter._ADMIN_DOMAINS
    blocked = adapter._BLOCKED_ADMIN_ACTIONS
    blocked_params = adapter._BLOCKED_ADMIN_PARAMETERS
    prefixes = adapter._READ_ACTION_PREFIXES
    for domain in domains:
        service = getattr(platform, domain, None)
        if service is None:
            continue
        for action in sorted(dir(service)):
            if action.startswith("_") \
                    or (domain, action) in blocked \
                    or action in blocked_params:
                continue
            value = getattr(service, action)
            if not callable(value) or isinstance(value, type):
                continue
            try:
                inspect.signature(value)
            except (TypeError, ValueError):
                continue
            read_only = action.startswith(prefixes)
            business_id = f"{domain}.{action}"
            source, line = _safe_source(value, root)
            row = _entry(capabilities, business_id,
                         kind=None if read_only else "write",
                         name=None)
            _add_surface(row, channel="usecase", identifier=business_id,
                         source=source, line=line, read_only=read_only)
            # The same use case is deliberately discoverable through the
            # generic MCP admin surface, but not a separate business entry.
            _add_surface(row, channel="assistant_tool",
                         identifier="platform_manage" if not read_only else "platform_read",
                         source=_rel(Path(__file__).resolve().parents[1] / "interfaces/mcp.py", root),
                         line=None, read_only=read_only,
                         domain=domain, action=action)


def _scan_mcp_tools(root: Path, capabilities: dict[str, dict]) -> set[str]:
    from ..interfaces import mcp as adapter
    path = Path(__file__).resolve().parents[1] / "interfaces" / "mcp.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    decorated: dict[str, int] = {}
    docstrings: dict[str, str] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute) \
                    and decorator.func.attr == "tool":
                decorated[node.name] = node.lineno
                docstrings[node.name] = (ast.get_docstring(node) or "").split("\n")[0]
                break
    read_tools = set(getattr(adapter, "_READ_TOOLS", ()))
    write_tools = set(getattr(adapter, "_WRITE_TOOLS", ()))
    known_tools = read_tools | write_tools
    seen = set()
    for tool in sorted(decorated):
        canonical = MCP_ALIASES.get(tool, tool)
        read_only = tool in read_tools
        if tool not in known_tools:
            continue
        row = _entry(capabilities, canonical,
                     kind=None if read_only else "write",
                     name=docstrings.get(tool) or canonical)
        _add_surface(row, channel="assistant_tool", identifier=tool,
                     source="src/onto_platform/interfaces/mcp.py",
                     line=decorated[tool], read_only=read_only,
                     alias_of=canonical if canonical != tool else None)
        if canonical != tool:
            row["aliases"].append(tool)
            if tool == "workspace_find":
                row["aliases"] = sorted(set(row["aliases"]) | {"workspace_find"})
        seen.add(tool)
    return seen


def _scan_assistant_tools(root: Path, capabilities: dict[str, dict]) -> set[str]:
    path = root / "src/onto_platform/application/agent_runner.py"
    if not path.exists():
        return set()
    text = path.read_text(encoding="utf-8")
    names = set(re.findall(r'\btool\s*==\s*["\']([^"\']+)["\']', text))
    for name in sorted(names):
        canonical = ASSISTANT_TOOL_ALIASES.get(name)
        if canonical is None:
            continue
        row = capabilities.get(canonical)
        if row is None:
            continue
        line = text[:text.find(f'tool == "{name}"')].count("\n") + 1
        _add_surface(row, channel="assistant_tool", identifier=name,
                     source="src/onto_platform/application/agent_runner.py",
                     line=line, read_only=True, alias_of=canonical if canonical != name else None)
        if canonical != name and name not in row["aliases"]:
            row["aliases"].append(name)
    return names


def _platform_calls(node: ast.AST) -> list[str]:
    found: list[str] = []
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        func = child.func
        parts: list[str] = []
        current: ast.AST = func
        while isinstance(current, ast.Attribute):
            parts.append(current.attr)
            current = current.value
        if isinstance(current, ast.Name) and current.id == "platform":
            parts.reverse()
            if parts:
                found.append(".".join(parts))
    return found


def _route_list(node: ast.AST) -> list[str] | None:
    if not isinstance(node, ast.Compare) or len(node.ops) != 1:
        return None
    if not isinstance(node.ops[0], ast.Eq) or not isinstance(node.left, ast.Name):
        return None
    if node.left.id not in ("rest", "parts"):
        return None
    other = node.comparators[0]
    if not isinstance(other, ast.List):
        return None
    values = []
    for item in other.elts:
        if not isinstance(item, ast.Constant) or not isinstance(item.value, str):
            return None
        values.append(item.value)
    return values


def _scan_routes(root: Path, capabilities: dict[str, dict]) -> list[dict]:
    path = root / "src/onto_platform/interfaces/api.py"
    if not path.exists():
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    gaps: list[dict] = []
    for fn in [node for node in ast.walk(tree)
               if isinstance(node, ast.FunctionDef) and node.name in _HTTP_HANDLERS]:
        method, prefix = _HTTP_HANDLERS[fn.name]
        for test in ast.walk(fn):
            if not isinstance(test, ast.If):
                continue
            values = _route_list(test.test)
            if values is None:
                continue
            calls = _platform_calls(test)
            if not calls:
                continue
            # Only exact known use case ids can safely claim a route mapping.
            mapped = False
            for call in calls:
                row = capabilities.get(ROUTE_SERVICE_ALIASES.get(call, call))
                if row is None:
                    continue
                if fn.name.startswith("do_"):
                    route_parts = values
                else:
                    route_parts = list(prefix) + values
                route = "/api/workspaces/{wid}/" + "/".join(route_parts) if route_parts \
                    else "/api/workspaces/{wid}"
                _add_surface(row, channel="route", identifier=f"{method} {route}",
                             source="src/onto_platform/interfaces/api.py",
                             line=test.lineno, read_only=row.get("kind") == "read")
                mapped = True
            if not mapped:
                gaps.append({
                    "kind": "unmapped_route", "channel": "route",
                    "identifier": f"{method} /api/workspaces/{{wid}}/" + "/".join(values),
                    "source": "src/onto_platform/interfaces/api.py",
                    "line": test.lineno,
                    "detail": "route has no matching registered use case in inventory",
                })
    return gaps


def _jsx_open_end(text: str, start: int) -> int:
    """Index just after a JSX opening tag's closing ``>`` (brace aware)."""
    depth = 0
    quote: str | None = None
    i = start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote and text[i - 1] != "\\":
                quote = None
        elif ch in ('"', "'", "`"):
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif ch == ">" and depth == 0:
            return i + 1
        i += 1
    return len(text)


def _jsx_label(children: str) -> str:
    text = re.sub(r"<[^>]+>", " ", children)
    text = re.sub(r"\{[^{}]*\}", " ", text)
    text = re.sub(r"\s+", " ", text).strip("| \t\r\n:：·")
    return text


def _scan_buttons(root: Path, capabilities: dict[str, dict]) -> list[dict]:
    front = root / "frontend/src"
    if not front.exists():
        return []
    gaps: list[dict] = []
    files = sorted(path for path in front.rglob("*.tsx")
                   if ".test." not in path.name and path.name != "ui.tsx")
    for file in files:
        text = file.read_text(encoding="utf-8")
        for match in re.finditer(r"<(button|Btn)\b", text):
            tag = match.group(1)
            open_end = _jsx_open_end(text, match.start())
            opening = text[match.start():open_end]
            self_close = opening.rstrip().endswith("/>")
            close = re.search(rf"</{re.escape(tag)}>", text[open_end:])
            children = "" if self_close or close is None else text[open_end:open_end + close.start()]
            label = (_jsx_label(children) or
                     (re.search(r'aria-label\s*=\s*"([^"]+)"', opening) or [None, ""])[1]
                     or (re.search(r'title\s*=\s*"([^"]+)"', opening) or [None, ""])[1])
            cap_match = re.search(r'data-capability\s*=\s*["\']([^"\']+)["\']', opening)
            cap = cap_match.group(1) if cap_match else None
            line = text[:match.start()].count("\n") + 1
            rel = _rel(file, root)
            if cap and cap in capabilities:
                _add_surface(capabilities[cap], channel="ui_button",
                             identifier=label or f"button:{line}",
                             source=rel, line=line,
                             read_only=capabilities[cap].get("kind") == "read",
                             tag=tag)
            elif cap:
                gaps.append({"kind": "unknown_ui_capability", "channel": "ui_button",
                             "identifier": label or f"button:{line}", "source": rel,
                             "line": line, "capability_id": cap,
                             "detail": "data-capability points to an unregistered business id"})
            else:
                gaps.append({"kind": "unmapped_ui_button", "channel": "ui_button",
                             "identifier": label or f"button:{line}", "source": rel,
                             "line": line, "tag": tag,
                             "detail": "button has no data-capability annotation"})
    return gaps


def _scan_sdk(root: Path) -> list[dict]:
    sdk = root / "sdk"
    if sdk.exists() and any(sdk.rglob("*")):
        return []
    return [{
        "kind": "missing_channel", "channel": "sdk", "identifier": "sdk",
        "source": "sdk/", "detail": "Python/TypeScript SDK is not implemented yet (M03.2)",
    }]


def scan_capability_inventory(platform: Any, root: str | Path | None = None) -> dict:
    base = Path(root or REPO_ROOT).resolve()
    capabilities: dict[str, dict] = {}
    _read_admin_actions(platform, base, capabilities)
    _scan_mcp_tools(base, capabilities)
    _scan_assistant_tools(base, capabilities)
    gaps = _scan_routes(base, capabilities)
    gaps.extend(_scan_buttons(base, capabilities))
    gaps.extend(_scan_sdk(base))
    entries = []
    for row in sorted(capabilities.values(), key=lambda item: item["business_id"]):
        row["aliases"] = sorted(set(row.get("aliases", [])))
        row["surfaces"] = sorted(row["surfaces"], key=lambda item: (
            item.get("channel", ""), item.get("identifier", ""),
            item.get("source", ""), item.get("line") or 0))
        entries.append(row)
    for gap in gaps:
        gap["workspace_scoped"] = False
    payload = {"entries": entries, "gaps": gaps}
    revision = "sha256:" + hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    counts = {
        "entries": len(entries),
        "surfaces": sum(len(row["surfaces"]) for row in entries),
        "gaps": len(gaps),
        "read": sum(1 for row in entries if row["kind"] == "read"),
        "write": sum(1 for row in entries if row["kind"] == "write"),
        "internal": sum(1 for row in entries if row["kind"] == "internal"),
        "by_channel": {},
    }
    for row in entries:
        for surface in row["surfaces"]:
            channel = surface["channel"]
            counts["by_channel"][channel] = counts["by_channel"].get(channel, 0) + 1
    return {
        "schema": INVENTORY_SCHEMA,
        "revision": revision,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": str(base),
        "counts": counts,
        "entries": entries,
        "gaps": gaps,
    }


def _gap_key(gap: dict) -> tuple:
    return (gap.get("kind"), gap.get("channel"), gap.get("identifier"),
            gap.get("source"), gap.get("line"), gap.get("capability_id"))


def diff_inventory(base: dict, revision: dict) -> dict:
    """Diff two scanned snapshots by business id and stable gap location."""
    if not isinstance(base, dict) or not isinstance(revision, dict):
        raise ValidationError("base and revision must be inventory snapshots")
    if base.get("schema") not in (None, INVENTORY_SCHEMA) \
            or revision.get("schema") not in (None, INVENTORY_SCHEMA):
        raise ValidationError("base and revision must use onto.capability-inventory/1")
    base_entries = {row["business_id"]: row for row in base.get("entries", [])}
    new_entries = {row["business_id"]: row for row in revision.get("entries", [])}
    changes = []
    for business_id in sorted(set(base_entries) | set(new_entries)):
        before = base_entries.get(business_id)
        after = new_entries.get(business_id)
        if before is None:
            changes.append({"business_id": business_id, "change": "added",
                            "after": deepcopy(after)})
        elif after is None:
            changes.append({"business_id": business_id, "change": "removed",
                            "before": deepcopy(before)})
        elif before != after:
            changes.append({"business_id": business_id, "change": "changed",
                            "before": deepcopy(before), "after": deepcopy(after)})
    base_gaps = {_gap_key(gap): gap for gap in base.get("gaps", [])}
    new_gaps = {_gap_key(gap): gap for gap in revision.get("gaps", [])}
    gap_changes = []
    for key in sorted(set(base_gaps) | set(new_gaps), key=lambda k: tuple(str(x) for x in k)):
        if key not in base_gaps:
            gap_changes.append({"change": "added", **deepcopy(new_gaps[key])})
        elif key not in new_gaps:
            gap_changes.append({"change": "resolved", **deepcopy(base_gaps[key])})
    return {
        "schema": INVENTORY_SCHEMA,
        "base_revision": base.get("revision"),
        "revision": revision.get("revision"),
        "entries": changes,
        "gaps": gap_changes,
        "counts": {
            "entries_added": sum(1 for row in changes if row["change"] == "added"),
            "entries_removed": sum(1 for row in changes if row["change"] == "removed"),
            "entries_changed": sum(1 for row in changes if row["change"] == "changed"),
            "gaps_added": sum(1 for row in gap_changes if row["change"] == "added"),
            "gaps_resolved": sum(1 for row in gap_changes if row["change"] == "resolved"),
        },
    }


class CapabilityInventory:
    """Application facade for source inventory and coverage diff."""

    def __init__(self, ctx: ApplicationContext, platform: Any) -> None:
        self._ctx = ctx
        self._platform = platform

    def scan(self, workspace_id: str, actor: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        return scan_capability_inventory(self._platform)

    def diff(self, workspace_id: str, actor: str, base: dict, revision: dict) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        return diff_inventory(base, revision)
