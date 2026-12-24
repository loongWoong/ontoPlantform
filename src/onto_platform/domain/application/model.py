"""Application: the top product abstraction for end users (design.txt §21-§23).

用户创建的是"应用"，而不是 Workflow / Function / Tool。
内部组成 (Views / Queries / Capabilities) 对用户默认隐藏。

    View   = Ontology -> UI 的投影 (Object->Card, Relation->Table, ...)
    Query  = 命名的语义查询 (find + optional relation expansion)
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

VIEW_KINDS = ("table", "card", "chart", "map")


@dataclass(slots=True)
class View:
    """Ontology -> UI projection."""

    alias: str
    title: str
    kind: str = "table"        # table | card | chart | map
    object_type: str = ""
    properties: list[str] = field(default_factory=list)
    query_alias: str = ""      # optional: drive the view from a named query
    # chart/map rendering mapping (property names on the object type):
    #   chart -> {"x": label property, "y": numeric value property}
    #   map   -> {"lat": numeric latitude, "lng": numeric longitude}
    config: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "alias": self.alias,
            "title": self.title,
            "kind": self.kind,
            "object_type": self.object_type,
            "properties": list(self.properties),
            "query_alias": self.query_alias,
            "config": dict(self.config),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "View":
        return cls(
            alias=data["alias"],
            title=data.get("title", data.get("alias", "")),
            kind=data.get("kind", "table"),
            object_type=data.get("object_type", ""),
            properties=list(data.get("properties", [])),
            query_alias=data.get("query_alias", ""),
            config=dict(data.get("config") or {}),
        )


@dataclass(slots=True)
class QuerySpec:
    """A named semantic query over one object type."""

    alias: str
    title: str = ""
    object_type: str = ""
    filters: dict = field(default_factory=dict)
    expand: list[dict] = field(default_factory=list)  # [{relation, direction}]

    @staticmethod
    def coerce_expand(expand) -> list[dict]:
        """Accept the convenient shapes clients actually send.

        "passes" / ["passes"] -> [{"relation": "passes", "direction": "out"}];
        dicts are normalized to exactly relation+direction so to_dict can
        never crash on a stray string (a plain dict("passes") raises).
        """
        normalized: list[dict] = []
        for entry in expand or []:
            if isinstance(entry, str):
                if entry.strip():
                    normalized.append(
                        {"relation": entry.strip(), "direction": "out"}
                    )
            elif isinstance(entry, dict) and str(entry.get("relation", "")).strip():
                normalized.append({
                    "relation": str(entry["relation"]).strip(),
                    "direction": str(entry.get("direction", "out")) or "out",
                })
        return normalized

    def to_dict(self) -> dict:
        return {
            "alias": self.alias,
            "title": self.title,
            "object_type": self.object_type,
            "filters": dict(self.filters),
            "expand": [dict(e) for e in self.expand],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "QuerySpec":
        return cls(
            alias=data["alias"],
            title=data.get("title", ""),
            object_type=data.get("object_type", ""),
            filters=dict(data.get("filters", {})),
            expand=cls.coerce_expand(data.get("expand", [])),
        )


@dataclass(slots=True)
class Application:
    id: str
    workspace_id: str
    name: str
    description: str = ""
    # Stable family id shared by clone/rollback branches.  Publication
    # snapshots are deduplicated by this id, so rolling back a published
    # branch still shows the whole application history.  Old rows fall back
    # to their own id when loaded.
    lineage_id: str = ""
    views: dict[str, View] = field(default_factory=dict)
    queries: dict[str, QuerySpec] = field(default_factory=dict)
    capabilities: list[str] = field(default_factory=list)  # capability ids
    # agent entry points (design.txt §50: Application = View/Query/Agent;
    # one Agent domain lives in Intelligence - the application only
    # references it, never duplicates it)
    agents: list[dict] = field(default_factory=list)
    # operation surfaces declared on the app (P1 ViewSpec/InteractionSpec):
    #   [{id, kind, title, capability_id, config, permissions, approval}]
    # A list of plain dicts keeps old application rows loadable and lets the
    # domain spec (domain/application/spec.py) own the rich contract.
    interactions: list[dict] = field(default_factory=list)
    # business objective (plan-v2 2.1): {metric,target,band,window,direction,samples}
    objective: dict = field(default_factory=dict)
    # generated smart-UI snapshot (Studio publish): {generation_id, draft_id,
    # version, program_hash, published_at, published_by}.  The presentation
    # lives in the artifact; declarative views/queries stay untouched.
    ui_artifact: dict = field(default_factory=dict)
    # F06 multi-page contract: pages share typed runtime parameters, bind
    # filters to views and can carry values to another page.  Old rows load
    # with an empty list.
    pages: list[dict] = field(default_factory=list)
    lifecycle: str = "draft"
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "workspace_id": self.workspace_id,
            "name": self.name,
            "description": self.description,
            "lineage_id": self.lineage_id or self.id,
            "views": {k: v.to_dict() for k, v in self.views.items()},
            "queries": {k: q.to_dict() for k, q in self.queries.items()},
            "capabilities": list(self.capabilities),
            "agents": [dict(a) for a in self.agents],
            "interactions": [dict(i) for i in self.interactions],
            "objective": dict(self.objective),
            "ui_artifact": dict(self.ui_artifact),
            "pages": copy.deepcopy(self.pages),
            "lifecycle": self.lifecycle,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Application":
        return cls(
            id=data["id"],
            workspace_id=data["workspace_id"],
            name=data["name"],
            description=data.get("description", ""),
            lineage_id=data.get("lineage_id") or data["id"],
            views={k: View.from_dict(v) for k, v in data.get("views", {}).items()},
            queries={k: QuerySpec.from_dict(q) for k, q in data.get("queries", {}).items()},
            capabilities=list(data.get("capabilities", [])),
            agents=[dict(a) for a in data.get("agents", [])],
            # P1 field: old application rows have no interactions -> empty list
            interactions=[dict(i) for i in data.get("interactions", [])],
            objective=dict(data.get("objective") or {}),
            ui_artifact=dict(data.get("ui_artifact") or {}),
            pages=copy.deepcopy(list(data.get("pages") or [])),
            lifecycle=data.get("lifecycle", "draft"),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
        )
