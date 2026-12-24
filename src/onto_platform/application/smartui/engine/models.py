"""Immutable adapter types and schema-backed perspective discovery."""
import re
from collections import deque
from dataclasses import asdict, dataclass

from onto_platform.application.smartui.catalog import PERSPECTIVES


@dataclass(frozen=True)
class Property:
    name: str
    display_name: str
    data_type: str
    required: bool = False
    description: str = ""
    derived: bool = False

    @property
    def is_temporal(self):
        return self.data_type.lower() in {"date", "datetime", "timestamp", "time"}


@dataclass(frozen=True)
class ObjectType:
    name: str
    display_name: str
    role: str
    properties: tuple
    description: str = ""

    @property
    def is_query_root(self):
        return self.role == "aggregate_root"


@dataclass(frozen=True)
class LinkType:
    name: str
    display_name: str
    source_type: str
    target_type: str
    cardinality: str = "one-to-many"


@dataclass(frozen=True)
class ActionParameter:
    name: str
    display_name: str
    type: str
    required: bool


@dataclass(frozen=True)
class Action:
    action_id: str
    name: str
    display_name: str
    description: str
    primary_object_type: str
    roles: tuple
    parameters: tuple
    enabled: bool
    provenance: str


@dataclass(frozen=True)
class Rule:
    name: str
    display_name: str
    output_type: str
    related_fields: tuple
    business_cause: str
    business_effect: str
    causal_chain: tuple
    reason_template: str
    description: str


@dataclass(frozen=True)
class Ontology:
    version: str
    namespace: str
    objects: tuple
    links: tuple
    rules: tuple
    actions: tuple

    def object(self, name):
        return next((obj for obj in self.objects if obj.name == name), None)

    @property
    def ontology_version(self):
        return f"{self.namespace}@{self.version}"

    def to_summary(self):
        return dict(version=self.version, namespace=self.namespace,
                    ontologyVersion=self.ontology_version,
                    objects=[o.name for o in self.objects],
                    links=[link.name for link in self.links],
                    rules=[r.name for r in self.rules],
                    actions=[a.action_id for a in self.actions])


@dataclass(frozen=True)
class Intent:
    goal: str
    object: str
    focus_key: str | None
    focus_value: str | None
    source_question: str
    confidence: float

    def to_dict(self):
        return {"goal": self.goal, "object": self.object,
                "focus": {"key": self.focus_key, "value": self.focus_value},
                "sourceQuestion": self.source_question, "confidence": self.confidence}


@dataclass(frozen=True)
class Capability:
    perspective: str
    title: str
    evidence: list

    def to_dict(self):
        return asdict(self)


def resolve_query_root(ontology, name):
    queue = deque([(name, ())])
    seen = {name}
    while queue:
        current, path = queue.popleft()
        obj = ontology.object(current)
        if obj and obj.is_query_root:
            return current, path
        for link in ontology.links:
            ends = {link.source_type, link.target_type}
            if current in ends:
                for other in ends - seen:
                    seen.add(other)
                    queue.append((other, path + (link.name,)))
    return None, ()


def derive_capabilities(ontology, name):
    obj = ontology.object(name)
    if not obj:
        return ()
    links = [link for link in ontology.links if name in (link.source_type, link.target_type)]
    neighbors = {name} | {n for link in links for n in (link.source_type, link.target_type)}
    spatial = []
    for other in ontology.objects:
        if other.name in neighbors:
            keys = {p.name.lower() for p in other.properties}
            if keys & {"lng", "lon", "longitude", "long"} and keys & {"lat", "latitude"}:
                spatial.append("object:" + other.name)
    evidence = {
        "identity": ["object:" + name],
        "relationship": ["link:" + link.name for link in links],
        "timeline": ["property:" + p.name for p in obj.properties if p.is_temporal],
        "location": spatial,
        "statistics": ["object:" + name],
        "state": ["property:" + p.name for p in obj.properties if p.derived or p.name in ("status", "state", "is_abnormal")],
        "rule": ["rule:" + rule.name for rule in ontology.rules if rule.name.startswith(name + ".")],
        "action": ["action:" + a.action_id for a in ontology.actions if a.enabled and a.primary_object_type in neighbors],
    }
    labels = ("画像", "关系网络", "时间线", "地图", "统计", "状态", "异常解释", "操作")
    return tuple(Capability(p, obj.display_name + label, evidence[p])
                 for p, label in zip(PERSPECTIVES, labels) if evidence[p])


def extract_program_tool_names(program):
    return set(re.findall(r'^\w+ = (?:Query|Mutation)\("([^"]+)"', program, re.M))
