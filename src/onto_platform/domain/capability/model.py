"""Capability: the platform's world of verbs (design.txt §17-§20).

    Function   = 原子执行 (Kernel)
    Workflow   = 能力编排 (Platform)
    Capability = 业务能力 (Platform, 用户看到的)
    Tool       = Agent 接口 (协议形式)

A Capability is implemented by ONE of:
    - a single python function  (kind="python")
    - a workflow of steps       (kind="workflow")
    - an LLM agent run          (kind="agent", design.txt §19 Agent/AI+Function)

Users only ever see the capability; workflow DAGs, agent loops and
function bindings stay inside the platform (design.txt §19/§42 第二原则).
"""

from __future__ import annotations

import math
import re
from datetime import date
from dataclasses import dataclass, field

from ...errors import ValidationError
from ..values import ObjectRef

IMPLEMENTATION_KINDS = ("python", "workflow", "agent")
INPUT_TYPES = ("string", "number", "integer", "boolean", "date", "object_ref")
RISK_LEVELS = ("normal", "high")

# Workflow step kinds (v0.1): observation, invocation, tiny reductions and
# one bounded mutation primitive (set_property -> gateway.apply_delta).
# Everything a workflow does goes through the RuntimeGateway - never the
# kernel store directly (design.txt §15/§49).
STEP_KINDS = ("invoke", "find", "related", "get", "count", "set", "set_property")

_STEP_REQUIRED = {
    "invoke": ("function",),
    "find": ("object_type",),
    "related": ("ref", "relation"),
    "get": ("ref",),
    "count": ("list",),
    "set": ("name", "value"),
    "set_property": ("ref", "properties"),
}


@dataclass(frozen=True, slots=True)
class Implementation:
    """How a capability is realized."""

    kind: str
    source: str | None = None      # python: inline source code
    entrypoint: str | None = None  # python: materialized path (set at publish)
    steps: tuple[dict, ...] = ()   # workflow: ordered step specs
    goal: str = ""                 # agent: the goal the LLM pursues

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "source": self.source,
            "entrypoint": self.entrypoint,
            "steps": [dict(s) for s in self.steps],
            "goal": self.goal,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Implementation":
        return cls(
            kind=data.get("kind", "python"),
            source=data.get("source"),
            entrypoint=data.get("entrypoint"),
            steps=tuple(dict(s) for s in data.get("steps", [])),
            goal=data.get("goal", ""),
        )


@dataclass(slots=True)
class CapabilityInput:
    name: str
    type: str = "string"
    description: str = ""
    #: Required inputs must never fall back to a placeholder or an omitted key.
    required: bool = True
    #: Closed value set. Enum values use the same JSON scalar type as ``type``.
    enum: list | None = None
    #: Numeric bounds for number/integer; ISO YYYY-MM-DD bounds for date.
    minimum: object | None = None
    maximum: object | None = None
    #: Optional referenced object type for an object_ref input.
    object_type: str | None = None
    #: Human-facing unit used by the generated form/preview (e.g. 元, 分/公里).
    unit: str = ""
    #: Optional server-side default.  It is applied only when the caller did
    #: not supply a non-empty value; the source is surfaced in preview.
    default: object = None
    default_source: str = ""
    #: Other input names that cannot be supplied together with this one.
    mutually_exclusive: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        data = {
            "name": self.name, "type": self.type,
            "description": self.description, "required": self.required,
            "enum": list(self.enum) if isinstance(self.enum, list) else self.enum,
            "minimum": self.minimum, "maximum": self.maximum,
            "object_type": self.object_type,
        }
        # Keep the original wire shape byte-for-byte for old inputs.  New
        # metadata is additive and appears only when it was declared.
        if self.unit:
            data["unit"] = self.unit
        if self.default is not None or self.default_source:
            data["default"] = self.default
            data["default_source"] = self.default_source or "capability_input"
        if self.mutually_exclusive:
            data["mutually_exclusive"] = list(self.mutually_exclusive)
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "CapabilityInput":
        default = data.get("default")
        return cls(
            name=data["name"], type=data.get("type", "string"),
            description=data.get("description", ""),
            required=data.get("required", True),
            enum=data.get("enum"),
            minimum=data.get("minimum"),
            maximum=data.get("maximum"),
            object_type=data.get("object_type"),
            unit=str(data.get("unit") or ""),
            default=default,
            default_source=str(
                data.get("default_source")
                or ("capability_input" if default is not None else "")
            ),
            mutually_exclusive=list(data.get("mutually_exclusive") or []),
        )


@dataclass(slots=True)
class Capability:
    """面向业务的能力抽象，例如 '异常车辆处置'。"""

    id: str
    workspace_id: str
    key: str                 # "recharge" -> kernel function "Vehicle.recharge"
    name: str                # 业务名 "车辆充值"
    target_type: str         # ObjectType name
    description: str = ""
    inputs: list[CapabilityInput] = field(default_factory=list)
    implementation: Implementation = field(default_factory=lambda: Implementation(kind="python"))
    #: Executable contract (plan-v2 1.4): pre/postconditions, declared
    #: effects, idempotency and compensation.  The verifier judges outcomes
    #: independently of the implementation; effects make the blast radius
    #: explicit instead of implicit.
    contract: dict = field(default_factory=dict)
    #: "normal" asks once; "high" needs an explicit second confirmation.
    risk: str = "normal"
    lifecycle: str = "draft"
    created_at: str = ""
    updated_at: str = ""

    @property
    def function_name(self) -> str:
        """Kernel function name: ``{target_type}.{key}``."""
        return f"{self.target_type}.{self.key}"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "workspace_id": self.workspace_id,
            "key": self.key,
            "name": self.name,
            "target_type": self.target_type,
            "description": self.description,
            "inputs": [i.to_dict() for i in self.inputs],
            "implementation": self.implementation.to_dict(),
            "contract": dict(self.contract),
            "risk": self.risk,
            "lifecycle": self.lifecycle,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Capability":
        return cls(
            id=data["id"],
            workspace_id=data["workspace_id"],
            key=data["key"],
            name=data["name"],
            target_type=data["target_type"],
            description=data.get("description", ""),
            inputs=[CapabilityInput.from_dict(i) for i in data.get("inputs", [])],
            implementation=Implementation.from_dict(data.get("implementation", {})),
            contract=dict(data.get("contract") or {}),
            risk=data.get("risk", "normal"),
            lifecycle=data.get("lifecycle", "draft"),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
        )


# ----------------------------------------------------------------------
# validation
# ----------------------------------------------------------------------


CONTRACT_OPS = ("eq", "ne", "gte", "lte", "gt", "lt", "in",
                "changed", "unchanged", "eq_prev_plus")
COMPENSATION_KINDS = ("none", "python", "invoke", "workflow")


def validate_contract(contract: dict) -> list[str]:
    """Structural validation of an executable capability contract."""
    problems: list[str] = []
    if not isinstance(contract, dict):
        return ["contract must be an object"]
    allowed = {"preconditions", "postconditions", "effects", "idempotent",
               "compensate"}
    unknown = sorted(set(contract) - allowed)
    if unknown:
        problems.append(
            f"contract has unknown fields: {unknown}; allowed fields are "
            f"{sorted(allowed)}")
    for section in ("preconditions", "postconditions"):
        conditions = contract.get(section, [])
        if not isinstance(conditions, list):
            problems.append(f"contract.{section} must be a list")
            continue
        for i, cond in enumerate(conditions):
            where = f"contract.{section}[{i}]"
            if not isinstance(cond, dict):
                problems.append(f"{where} must be an object")
                continue
            if not isinstance(cond.get("property"), str) or not cond["property"]:
                problems.append(f"{where} needs a 'property'")
            if cond.get("op") not in CONTRACT_OPS:
                problems.append(
                    f"{where}.op {cond.get('op')!r} not in {list(CONTRACT_OPS)}")
            if cond.get("op") == "eq_prev_plus":
                value = cond.get("value")
                if not (isinstance(value, dict) and isinstance(value.get("args"), str)):
                    problems.append(f"{where}.value must be {{'args': '<input>'}}")
    effects = contract.get("effects", [])
    if not isinstance(effects, list) or any(not isinstance(e, str) for e in effects):
        problems.append("contract.effects must be a list of property paths")
    idempotent = contract.get("idempotent")
    if idempotent is not None and not isinstance(idempotent, bool):
        problems.append("contract.idempotent must be a boolean")
    compensate = contract.get("compensate")
    if compensate not in (None, ""):
        if not isinstance(compensate, dict):
            problems.append("contract.compensate must be an object")
        elif compensate.get("kind") not in COMPENSATION_KINDS:
            problems.append(
                f"contract.compensate.kind {compensate.get('kind')!r} "
                f"not in {list(COMPENSATION_KINDS)}")
        elif compensate.get("kind") == "invoke" and not compensate.get("function"):
            problems.append("contract.compensate needs a 'function'")
        elif compensate.get("kind") == "python" and not compensate.get("source"):
            problems.append("contract.compensate needs a 'source'")
    return problems


def validate_capability(capability: Capability,
                        object_types: set[str] | None = None) -> list[str]:
    problems: list[str] = []
    if not capability.key or set(capability.key) - set(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"
    ):
        problems.append(f"capability key {capability.key!r} is not an identifier")
    if capability.target_type and not capability.target_type.replace("_", "").isalnum():
        problems.append(f"target_type {capability.target_type!r} is not an object type name")
    impl = capability.implementation
    if impl.kind not in IMPLEMENTATION_KINDS:
        problems.append(
            f"implementation kind {impl.kind!r} not in {list(IMPLEMENTATION_KINDS)}"
        )
    elif impl.kind == "python" and not (impl.source or impl.entrypoint):
        problems.append("python implementation needs 'source' or 'entrypoint'")
    elif impl.kind == "workflow":
        problems.extend(validate_steps(list(impl.steps)))
    elif impl.kind == "agent" and not impl.goal.strip():
        problems.append("agent implementation needs a 'goal'")
    problems.extend(validate_contract(capability.contract or {}))
    problems.extend(validate_capability_inputs(capability.inputs))
    if object_types is not None:
        for item in capability.inputs:
            if (item.type == "object_ref" and item.object_type
                    and item.object_type not in object_types):
                problems.append(
                    f"input {item.name!r}: object_type "
                    f"{item.object_type!r} is not an object type in the ontology")
    if capability.risk not in RISK_LEVELS:
        problems.append(
            f"risk {capability.risk!r} not in {list(RISK_LEVELS)}")
    return problems


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_date(value) -> bool:
    if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_number(value) -> bool:
    return (type(value) in (int, float)
            and not isinstance(value, bool) and math.isfinite(value))


def _matches_input_type(value, kind: str) -> bool:
    if kind == "string":
        return isinstance(value, str)
    if kind == "number":
        return _is_number(value)
    if kind == "integer":
        return type(value) is int
    if kind == "boolean":
        return type(value) is bool
    if kind == "date":
        return _is_date(value)
    if kind == "object_ref":
        try:
            ObjectRef.parse(value)
        except (ValidationError, TypeError):
            return False
        return True
    return False


def validate_capability_inputs(inputs: list[CapabilityInput]) -> list[str]:
    """Validate the input contract, not just the synchronous form checks."""
    problems: list[str] = []
    seen: set[str] = set()
    for i, item in enumerate(inputs):
        where = f"input {i}"
        if not isinstance(item, CapabilityInput):
            problems.append(f"{where}: expected a CapabilityInput object")
            continue
        name = item.name.strip() if isinstance(item.name, str) else ""
        if not name:
            problems.append(f"{where}: name must not be empty")
        elif name in seen:
            problems.append(f"{where}: duplicate input name {name!r}")
        seen.add(name)
        where = f"input {name!r}"
        if item.type not in INPUT_TYPES:
            problems.append(
                f"{where}: type {item.type!r} not in {list(INPUT_TYPES)}")
            continue
        if type(item.required) is not bool:
            problems.append(f"{where}: required must be a boolean")
        if item.enum is not None:
            if not isinstance(item.enum, list) or not item.enum:
                problems.append(f"{where}: enum must be a non-empty list")
            elif any(not _matches_input_type(v, item.type) for v in item.enum):
                problems.append(
                    f"{where}: every enum value must match type {item.type}")
        if item.minimum is not None or item.maximum is not None:
            if item.type in ("number", "integer"):
                for label, value in (("minimum", item.minimum), ("maximum", item.maximum)):
                    if value is not None and not _is_number(value):
                        problems.append(f"{where}: {label} must be a finite number")
                if (_is_number(item.minimum) and _is_number(item.maximum)
                        and item.minimum > item.maximum):
                    problems.append(f"{where}: minimum must not exceed maximum")
            elif item.type == "date":
                for label, value in (("minimum", item.minimum), ("maximum", item.maximum)):
                    if value is not None and not _is_date(value):
                        problems.append(f"{where}: {label} must be YYYY-MM-DD")
                if (_is_date(item.minimum) and _is_date(item.maximum)
                        and item.minimum > item.maximum):
                    problems.append(f"{where}: minimum must not exceed maximum")
            else:
                problems.append(
                    f"{where}: minimum/maximum are supported only for number, integer and date")
        if item.object_type is not None and not isinstance(item.object_type, str):
            problems.append(f"{where}: object_type must be a string")
        if item.object_type and item.type != "object_ref":
            problems.append(f"{where}: object_type is only valid for object_ref")
        if not isinstance(item.unit, str):
            problems.append(f"{where}: unit must be a string")
        if not isinstance(item.default_source, str):
            problems.append(f"{where}: default_source must be a string")
        if item.default is not None:
            if not _matches_input_type(item.default, item.type):
                problems.append(
                    f"{where}: default must match type {item.type}")
            elif item.enum is not None and item.default not in item.enum:
                problems.append(f"{where}: default must be one of {item.enum}")
            elif item.type in ("number", "integer"):
                if item.minimum is not None and item.default < item.minimum:
                    problems.append(
                        f"{where}: default must be >= {item.minimum}")
                if item.maximum is not None and item.default > item.maximum:
                    problems.append(
                        f"{where}: default must be <= {item.maximum}")
            elif item.type == "date":
                if item.minimum is not None and item.default < item.minimum:
                    problems.append(
                        f"{where}: default must be on or after {item.minimum}")
                if item.maximum is not None and item.default > item.maximum:
                    problems.append(
                        f"{where}: default must be on or before {item.maximum}")
        if not isinstance(item.mutually_exclusive, list) \
                or any(not isinstance(other, str) or not other.strip()
                       for other in item.mutually_exclusive):
            problems.append(
                f"{where}: mutually_exclusive must be a list of input names")
        elif item.name in item.mutually_exclusive:
            problems.append(
                f"{where}: mutually_exclusive must not include itself")
    # References are checked after all names are known, so declaration order
    # never changes the verdict.
    known = {item.name for item in inputs if isinstance(item, CapabilityInput)}
    for item in inputs:
        if not isinstance(item, CapabilityInput) \
                or not isinstance(item.mutually_exclusive, list):
            continue
        for other in item.mutually_exclusive:
            if isinstance(other, str) and other and other not in known:
                problems.append(
                    f"input {item.name!r}: mutually_exclusive references "
                    f"unknown input {other!r}")
    return problems


def validate_invocation_inputs(capability: Capability,
                               args: dict | None) -> list[str]:
    """Validate typed action arguments against the published capability.

    ``False`` and ``0`` are valid values; missing and empty strings are not.
    Optional inputs may be omitted. The function is deliberately pure so the
    HTTP path, Agent runner and workflow lifecycle all get the same judgement.
    """
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return ["arguments must be an object"]
    problems: list[str] = []
    for item in capability.inputs:
        value = args.get(item.name)
        missing = item.name not in args or value is None or value == ""
        if missing:
            # A declared default (or the schema's optional neutral value filled
            # later by the caller) satisfies a missing input.
            if item.required and item.default is None:
                problems.append(f"{item.name} is required")
            continue
        if not _matches_input_type(value, item.type):
            problems.append(f"{item.name} must be {item.type}")
            continue
        if item.type == "object_ref" and item.object_type:
            ref = ObjectRef.parse(value)
            if ref.type != item.object_type:
                problems.append(
                    f"{item.name} must reference {item.object_type}, got {ref.type}")
        if item.enum is not None and value not in item.enum:
            problems.append(f"{item.name} must be one of {item.enum}")
        if item.type in ("number", "integer"):
            if item.minimum is not None and value < item.minimum:
                problems.append(f"{item.name} must be >= {item.minimum}")
            if item.maximum is not None and value > item.maximum:
                problems.append(f"{item.name} must be <= {item.maximum}")
        elif item.type == "date":
            if item.minimum is not None and value < item.minimum:
                problems.append(f"{item.name} must be on or after {item.minimum}")
            if item.maximum is not None and value > item.maximum:
                problems.append(f"{item.name} must be on or before {item.maximum}")
    # A field may declare the group on either side; report each conflicting
    # pair once, deterministically, rather than once per declaration.
    pairs: set[tuple[str, str]] = set()
    for item in capability.inputs:
        if not isinstance(item.mutually_exclusive, list):
            continue
        for other in item.mutually_exclusive:
            if not isinstance(other, str) or other == item.name:
                continue
            pair = tuple(sorted((item.name, other)))
            if pair in pairs:
                continue
            if (item.name in args and args.get(item.name) not in (None, "")
                    and other in args and args.get(other) not in (None, "")):
                problems.append(
                    f"{item.name} and {other} are mutually exclusive")
                pairs.add(pair)
    return problems


def validate_steps(steps: list[dict]) -> list[str]:
    problems: list[str] = []
    for i, step in enumerate(steps):
        kind = step.get("kind")
        if kind not in STEP_KINDS:
            problems.append(
                f"step {i}: unknown kind {kind!r}, expected one of {list(STEP_KINDS)}"
            )
            continue
        for field_name in _STEP_REQUIRED[kind]:
            if field_name not in step:
                problems.append(f"step {i} ({kind}): missing {field_name!r}")
        if "as" in step and not isinstance(step["as"], str):
            problems.append(f"step {i}: 'as' must be a string alias")
    return problems
