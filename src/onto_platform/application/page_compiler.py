"""Page draft compilation, diagnostics, engine binding and safe preview (M08.2)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from ..errors import NotFoundError, ValidationError
from .common import ApplicationContext
from .page_planner import DRAFT_KIND, PAGE_PLAN_SCHEMA

VIEW_COMPILE_SCHEMA = "onto.view-compile/1"
ENGINE_KIND = "view_engine"
ARTIFACT_KIND = "view_artifact"
ATTEMPT_KIND = "view_compile_attempt"
DEFAULT_ENGINE_VERSION = "0.1.0"
DEFAULT_COMPONENTS = ["trend", "ranking", "table", "bar", "summary"]
DEFAULT_DEPS = ["query_runtime", "chart_runtime", "evidence_runtime"]
DEFAULT_CONFIG_LOCATIONS = [
    "workspace settings → Views → Engine",
    "environment: ONTO_UI_ENGINE_SRC",
    "engine record: view_engine/engine:<version>",
]


def view_compile_contract() -> dict:
    return {
        "schema": VIEW_COMPILE_SCHEMA,
        "compile": "view.compile(draft_ref, engine_version) -> artifact_ref, diagnostics[]",
        "engine": "exact engine version/source/dependencies/installed state; missing engine returns config locations and leaves tool panel available",
        "draft": "unresolved bindings block compilation; components whitelist, query/evidence bindings and layout bounds/overlap are diagnostics",
        "artifact": "artifact bound to draft digest + engine version/source digest; previous usable artifact preserved on failure",
        "retry": "view.retry re-compiles current draft/engine state; view.edit_draft creates a new manually edited draft",
        "preview": "view.preview returns an interactive preview bound to the artifact",
        "permission": "editor compile/edit/install; viewer artifact/preview",
        "errors": ["validation", "not_found", "access_denied"],
    }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def _diag(code: str, message: str, *, path: str = "", severity: str = "error", **extra) -> dict:
    return {"code": code, "severity": severity, "path": path,
            "message": message, **extra}


class PageCompilerService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return view_compile_contract()

    # ---- engine registry -------------------------------------------------
    def _default_engine(self, workspace_id: str, version: str) -> dict:
        row = {"id": f"engine:{version}", "engine_id": f"engine:{version}",
               "workspace_id": workspace_id, "version": version,
               "source": "bundled", "installed": True,
               "dependencies": list(DEFAULT_DEPS),
               "available_dependencies": list(DEFAULT_DEPS),
               "component_whitelist": list(DEFAULT_COMPONENTS),
               "config_locations": list(DEFAULT_CONFIG_LOCATIONS),
               "tool_panel": {"available": True,
                              "items": ["component_library", "layout_tools",
                                        "bindings_inspector"]},
               "created_at": self._ctx.clock()}
        row["engine_digest"] = _digest({key: row.get(key) for key in
            ("version", "source", "dependencies", "available_dependencies",
             "component_whitelist")})
        return row

    def install_engine(self, workspace_id: str, actor: str, version: str | None = None,
                       *, source: str = "bundled", dependencies: list[str] | None = None,
                       available_dependencies: list[str] | None = None,
                       component_whitelist: list[str] | None = None,
                       config_locations: list[str] | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        version = str(version or DEFAULT_ENGINE_VERSION)
        existing = self._ctx.repo.get(ENGINE_KIND, workspace_id, f"engine:{version}")
        row = deepcopy(existing) if existing else self._default_engine(workspace_id, version)
        row.update({"source": str(source or row.get("source") or "bundled"),
                    "installed": True, "uninstalled_at": None,
                    "dependencies": list(dependencies if dependencies is not None
                                         else row.get("dependencies") or DEFAULT_DEPS),
                    "component_whitelist": list(component_whitelist if component_whitelist is not None
                                                else row.get("component_whitelist") or DEFAULT_COMPONENTS),
                    "config_locations": list(config_locations if config_locations is not None
                                             else row.get("config_locations") or DEFAULT_CONFIG_LOCATIONS),
                    "tool_panel": {"available": True,
                                   "items": ["component_library", "layout_tools",
                                             "bindings_inspector"]},
                    "updated_at": self._ctx.clock(), "updated_by": actor})
        if available_dependencies is not None:
            row["available_dependencies"] = list(available_dependencies)
        elif existing is None:
            row["available_dependencies"] = list(row["dependencies"])
        row["engine_digest"] = _digest({key: row.get(key) for key in
            ("version", "source", "dependencies", "available_dependencies",
             "component_whitelist")})
        self._ctx.repo.put(ENGINE_KIND, workspace_id, row["engine_id"], row)
        return row

    def restore_engine(self, workspace_id: str, actor: str, version: str | None = None) -> dict:
        version = str(version or DEFAULT_ENGINE_VERSION)
        existing = self._ctx.repo.get(ENGINE_KIND, workspace_id, f"engine:{version}")
        kwargs = {}
        if existing:
            kwargs = {"source": existing.get("source") or "bundled",
                      "dependencies": existing.get("dependencies"),
                      "available_dependencies": existing.get("available_dependencies"),
                      "component_whitelist": existing.get("component_whitelist"),
                      "config_locations": existing.get("config_locations")}
        return self.install_engine(workspace_id, actor, version, **kwargs)

    def uninstall_engine(self, workspace_id: str, actor: str,
                         version: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        version = str(version or DEFAULT_ENGINE_VERSION)
        row = self._ctx.repo.get(ENGINE_KIND, workspace_id, f"engine:{version}")
        if row is None:
            row = self._default_engine(workspace_id, version)
        row = deepcopy(row)
        row["installed"] = False
        row["uninstalled_at"] = self._ctx.clock()
        row["updated_at"] = self._ctx.clock()
        row["tool_panel"] = {"available": True,
                             "items": ["component_library", "layout_tools",
                                       "bindings_inspector"]}
        self._ctx.repo.put(ENGINE_KIND, workspace_id, row["engine_id"], row)
        return row

    def list_engines(self, workspace_id: str, actor: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = self._ctx.repo.list(ENGINE_KIND, workspace_id)
        # A fresh workspace exposes the bundled engine as available.
        if not any(row.get("version") == DEFAULT_ENGINE_VERSION for row in rows):
            rows.append(self._default_engine(workspace_id, DEFAULT_ENGINE_VERSION))
        return sorted(rows, key=lambda row: row.get("version") or "")

    def _engine(self, workspace_id: str, version: str) -> dict | None:
        row = self._ctx.repo.get(ENGINE_KIND, workspace_id, f"engine:{version}")
        if row is None and version == DEFAULT_ENGINE_VERSION:
            row = self._default_engine(workspace_id, DEFAULT_ENGINE_VERSION)
            self._ctx.repo.put(ENGINE_KIND, workspace_id, row["engine_id"], row)
        return row

    # ---- compile ---------------------------------------------------------
    def _diagnostics(self, workspace_id: str, actor: str, draft: dict,
                     engine_version: str, engine: dict | None) -> tuple[list[dict], dict | None]:
        diagnostics: list[dict] = []
        tool_panel = {"available": True,
                      "items": ["component_library", "layout_tools",
                                "bindings_inspector"]}
        if engine is None:
            diagnostics.append(_diag(
                "engine_unavailable",
                "指定版本的视图引擎未配置；可在配置位置安装/选择引擎，工具面板仍可使用。",
                path="engine_version", engine_version=engine_version,
                config_locations=list(DEFAULT_CONFIG_LOCATIONS),
                tool_panel=tool_panel, tool_panel_available=True))
            return diagnostics, None
        tool_panel = engine.get("tool_panel") or tool_panel
        if not engine.get("installed", True):
            diagnostics.append(_diag(
                "engine_uninstalled",
                "视图引擎已被移除；可在配置位置重新安装/恢复引擎，工具面板仍可使用。",
                path="engine_version", engine_version=engine_version,
                config_locations=list(engine.get("config_locations") or DEFAULT_CONFIG_LOCATIONS),
                tool_panel=tool_panel, tool_panel_available=True))
        if not str(engine.get("source") or "").strip():
            diagnostics.append(_diag("engine_source_missing", "引擎来源缺失，无法确认编译器来源。",
                                     path="engine.source",
                                     config_locations=list(engine.get("config_locations") or DEFAULT_CONFIG_LOCATIONS)))
        dependencies = list(engine.get("dependencies") or [])
        available = list(engine.get("available_dependencies")
                         if engine.get("available_dependencies") is not None else dependencies)
        missing_deps = [dep for dep in dependencies if dep not in available]
        if missing_deps:
            diagnostics.append(_diag("engine_dependency_missing",
                                     "引擎依赖缺失：" + ", ".join(missing_deps),
                                     path="engine.dependencies", missing=missing_deps,
                                     config_locations=list(engine.get("config_locations") or DEFAULT_CONFIG_LOCATIONS)))
        for index, item in enumerate(draft.get("unresolved") or []):
            diagnostics.append(_diag("unresolved_binding",
                                     str(item.get("question") or item.get("message") or "页面仍有未解析项"),
                                     path=f"unresolved[{index}]", detail=item))
        components = draft.get("components") or []
        if not components:
            diagnostics.append(_diag("no_components", "页面草稿没有可编译组件。",
                                     path="components"))
        whitelist = set(engine.get("component_whitelist") or DEFAULT_COMPONENTS)
        seen_ids = set()
        layouts = []
        query_refs = set(draft.get("query_refs") or [])
        for index, component in enumerate(components):
            path = f"components[{index}]"
            cid = component.get("component_id")
            if not cid:
                diagnostics.append(_diag("component_id_missing", "组件缺少稳定 component_id。",
                                         path=path))
            elif cid in seen_ids:
                diagnostics.append(_diag("component_id_duplicate", f"组件 ID 重复: {cid!r}",
                                         path=path))
            seen_ids.add(cid)
            ctype = component.get("type")
            if ctype not in whitelist:
                diagnostics.append(_diag("component_not_allowed",
                                         f"组件类型 {ctype!r} 不在引擎白名单中。",
                                         path=f"{path}.type", allowed=sorted(whitelist)))
            qref = component.get("query_ref")
            if not qref or qref not in query_refs:
                diagnostics.append(_diag("binding_query_missing",
                                         "组件缺少草稿内的查询引用。",
                                         path=f"{path}.query_ref", query_ref=qref))
            binding = component.get("binding") or {}
            if binding.get("query_ref") != qref:
                diagnostics.append(_diag("binding_mismatch",
                                         "组件 binding.query_ref 与 component.query_ref 不一致。",
                                         path=f"{path}.binding.query_ref"))
            if binding.get("value_field") != "value":
                diagnostics.append(_diag("binding_value_field_invalid",
                                         "绑定 value_field 必须为 'value'。",
                                         path=f"{path}.binding.value_field"))
            if not isinstance(binding.get("unit"), str):
                diagnostics.append(_diag("binding_unit_missing", "组件绑定缺少 unit。",
                                         path=f"{path}.binding.unit"))
            if not binding.get("evidence_ref") and not binding.get("result_ref"):
                diagnostics.append(_diag("evidence_binding_missing",
                                         "组件缺少 evidence_ref/result_ref，数值无法回查。",
                                         path=f"{path}.binding"))
            elif not (component.get("evidence_entry") or {}).get("enabled"):
                diagnostics.append(_diag("evidence_entry_missing",
                                         "组件缺少启用的 evidence_entry。",
                                         path=f"{path}.evidence_entry"))
            states = component.get("states") or {}
            if not isinstance(states.get("empty"), dict) or not states.get("error"):
                diagnostics.append(_diag("state_binding_missing",
                                         "组件必须声明 empty 和 error 状态。",
                                         path=f"{path}.states"))
            elif states.get("empty", {}).get("text") != "无匹配" or \
                    not states.get("error", {}).get("show_reason"):
                diagnostics.append(_diag("state_policy_invalid",
                                         "空态应为'无匹配'，错误态必须显示原因。",
                                         path=f"{path}.states"))
            layout = component.get("layout")
            if not isinstance(layout, dict):
                diagnostics.append(_diag("layout_missing", "组件缺少布局。",
                                         path=f"{path}.layout"))
            else:
                try:
                    x, y, w, h = int(layout.get("x")), int(layout.get("y")), int(layout.get("w")), int(layout.get("h"))
                    if x < 0 or y < 0 or w <= 0 or h <= 0 or w > 12 or x + w > 12:
                        raise ValueError
                    layouts.append((index, cid or str(index), x, y, w, h))
                except (TypeError, ValueError):
                    diagnostics.append(_diag("layout_invalid",
                                             "布局必须在 12 列网格内且宽高为正。",
                                             path=f"{path}.layout"))
            if ctype == "trend" and not binding.get("x_field"):
                diagnostics.append(_diag("trend_axis_missing", "趋势组件缺少 x_field。",
                                         path=f"{path}.binding.x_field"))
        for i in range(len(layouts)):
            for j in range(i + 1, len(layouts)):
                _, id1, x1, y1, w1, h1 = layouts[i]
                _, id2, x2, y2, w2, h2 = layouts[j]
                if x1 < x2 + w2 and x2 < x1 + w1 and y1 < y2 + h2 and y2 < y1 + h1:
                    diagnostics.append(_diag("layout_overlap",
                                             f"组件 {id1!r} 与 {id2!r} 布局重叠。",
                                             path="components", components=[id1, id2]))
        for ref in draft.get("query_refs") or []:
            try:
                self._platform.query.get(workspace_id, actor, ref)
            except Exception:
                diagnostics.append(_diag("query_ref_missing",
                                         f"查询引用 {ref!r} 不存在或不可读。",
                                         path="query_refs", query_ref=ref))
        return diagnostics, tool_panel

    def _previous(self, workspace_id: str, draft_ref: str) -> dict | None:
        rows = [row for row in self._ctx.repo.list(ARTIFACT_KIND, workspace_id)
                if row.get("draft_ref") == draft_ref and row.get("status") == "ready"]
        if not rows:
            return None
        return sorted(rows, key=lambda row: (str(row.get("created_at") or ""),
                                             str(row.get("artifact_ref") or "")))[-1]

    def compile(self, workspace_id: str, actor: str, draft_ref: str,
                engine_version: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        draft = self._ctx.repo.get(DRAFT_KIND, workspace_id, draft_ref)
        if draft is None:
            raise NotFoundError(f"page draft not found: {draft_ref!r}")
        version = str(engine_version or DEFAULT_ENGINE_VERSION)
        previous = self._previous(workspace_id, draft_ref)
        engine = self._engine(workspace_id, version)
        diagnostics, tool_panel = self._diagnostics(
            workspace_id, actor, draft, version, engine)
        failed = any(item.get("severity") == "error" for item in diagnostics)
        if failed:
            attempt_ref = "view_attempt_" + self._ctx.id_factory()
            attempt = {"id": attempt_ref, "attempt_ref": attempt_ref,
                       "workspace_id": workspace_id, "draft_ref": draft_ref,
                       "draft_digest": draft.get("page_draft_digest"),
                       "engine_version": version, "status": "failed",
                       "diagnostics": diagnostics, "tool_panel": tool_panel,
                       "previous_artifact_ref": previous.get("artifact_ref") if previous else None,
                       "created_at": self._ctx.clock(), "actor": actor}
            self._ctx.repo.put(ATTEMPT_KIND, workspace_id, attempt_ref, attempt)
            self._ctx.audit_event(actor, workspace_id, "view.compile.failed",
                                  attempt_ref, {"draft_ref": draft_ref,
                                                "engine_version": version,
                                                "diagnostics": len(diagnostics)})
            return {"schema": VIEW_COMPILE_SCHEMA, "status": "failed",
                    "artifact_ref": previous.get("artifact_ref") if previous else None,
                    "new_artifact_ref": None,
                    "previous_artifact_ref": previous.get("artifact_ref") if previous else None,
                    "attempt_ref": attempt_ref, "diagnostics": diagnostics,
                    "tool_panel": tool_panel, "tool_panel_available": bool(
                        (tool_panel or {}).get("available")),
                    "engine_version": version, "draft_ref": draft_ref,
                    "draft_digest": draft.get("page_draft_digest"),
                    "compiled": False, "retryable": True}
        artifact_seed = {"draft_ref": draft_ref,
                         "draft_digest": draft.get("page_draft_digest"),
                         "engine_version": version,
                         "engine_digest": engine.get("engine_digest") or _digest(engine),
                         "components": draft.get("components") or [],
                         "query_refs": draft.get("query_refs") or []}
        artifact_ref = "view_artifact_" + _digest(artifact_seed)[:24]
        artifact = {"id": artifact_ref, "artifact_ref": artifact_ref,
                    "schema": VIEW_COMPILE_SCHEMA, "workspace_id": workspace_id,
                    "status": "ready", "draft_ref": draft_ref,
                    "draft_digest": draft.get("page_draft_digest"),
                    "engine_version": version,
                    "engine_source": engine.get("source"),
                    "engine_digest": engine.get("engine_digest") or _digest(engine),
                    "components": deepcopy(draft.get("components") or []),
                    "query_refs": list(draft.get("query_refs") or []),
                    "diagnostics": diagnostics,
                    "preview": {"interactive": True,
                                "query_refs": list(draft.get("query_refs") or []),
                                "component_ids": [c.get("component_id") for c in draft.get("components") or []],
                                "tool_panel": tool_panel,
                                "source_draft_digest": draft.get("page_draft_digest"),
                                "engine_version": version},
                    "created_at": self._ctx.clock(), "actor": actor,
                    "previous_artifact_ref": previous.get("artifact_ref") if previous else None}
        self._ctx.repo.put(ARTIFACT_KIND, workspace_id, artifact_ref, artifact)
        self._ctx.audit_event(actor, workspace_id, "view.compiled", artifact_ref,
                              {"draft_ref": draft_ref, "engine_version": version,
                               "components": len(artifact["components"])})
        return {"schema": VIEW_COMPILE_SCHEMA, "status": "compiled",
                "artifact_ref": artifact_ref, "new_artifact_ref": artifact_ref,
                "previous_artifact_ref": previous.get("artifact_ref") if previous else None,
                "diagnostics": diagnostics, "tool_panel": tool_panel,
                "tool_panel_available": bool((tool_panel or {}).get("available")),
                "engine_version": version, "draft_ref": draft_ref,
                "draft_digest": draft.get("page_draft_digest"),
                "compiled": True, "artifact": deepcopy(artifact),
                "preview": deepcopy(artifact["preview"])}

    def retry(self, workspace_id: str, actor: str, draft_ref: str,
              engine_version: str | None = None) -> dict:
        return self.compile(workspace_id, actor, draft_ref, engine_version)

    def edit_draft(self, workspace_id: str, actor: str, draft_ref: str,
                   patch: dict) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(patch, dict):
            raise ValidationError("patch must be an object")
        draft = self._ctx.repo.get(DRAFT_KIND, workspace_id, draft_ref)
        if draft is None:
            raise NotFoundError(f"page draft not found: {draft_ref!r}")
        new = deepcopy(draft)
        allowed = {"title", "audience", "question", "components", "query_refs",
                   "time", "dimensions", "metrics", "unresolved", "component_patches"}
        for key, value in patch.items():
            if key not in allowed:
                raise ValidationError(f"manual edit field {key!r} is not allowed")
            new[key] = deepcopy(value)
        if "components" not in patch and "component_patches" in patch:
            new["components"] = deepcopy(patch["component_patches"])
        new_ref = "page_draft_" + self._ctx.id_factory()
        new["id"] = new_ref
        new["page_draft_ref"] = new_ref
        new["draft_ref"] = new_ref
        new["parent_draft_ref"] = draft_ref
        new["components"] = new.get("components") or []
        new["unresolved"] = new.get("unresolved") or []
        new["status"] = "ready" if new["components"] and not new["unresolved"] else "needs_clarification"
        new["compilable"] = new["status"] == "ready"
        new["page_draft_digest"] = _digest({"components": new["components"],
                                            "query_refs": new.get("query_refs") or [],
                                            "unresolved": new["unresolved"]})
        new["updated_at"] = self._ctx.clock()
        new["updated_by"] = actor
        self._ctx.repo.put(DRAFT_KIND, workspace_id, new_ref, new)
        return {"page_draft_ref": new_ref, "page_draft": new,
                "previous_draft_ref": draft_ref, "manual_edit": True}

    def get_artifact(self, workspace_id: str, actor: str, artifact_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(ARTIFACT_KIND, workspace_id, artifact_ref)
        if row is None:
            raise NotFoundError(f"view artifact not found: {artifact_ref!r}")
        return row

    def preview(self, workspace_id: str, actor: str, artifact_ref: str) -> dict:
        artifact = self.get_artifact(workspace_id, actor, artifact_ref)
        preview = deepcopy(artifact.get("preview") or {})
        preview.update({"interactive": True, "mounted": True,
                        "artifact_ref": artifact_ref,
                        "read_only": True})
        return {"artifact_ref": artifact_ref, "preview": preview,
                "interactive": True, "components": artifact.get("components") or [],
                "query_refs": artifact.get("query_refs") or []}


__all__ = ["PageCompilerService", "view_compile_contract", "VIEW_COMPILE_SCHEMA",
           "ENGINE_KIND", "ARTIFACT_KIND", "ATTEMPT_KIND",
           "DEFAULT_ENGINE_VERSION", "DEFAULT_COMPONENTS"]
