"""Declarative rules. Predicates are data, never evaluated as Python."""
import hashlib
import json
import math
from copy import deepcopy
from types import SimpleNamespace


def digest(data):
    return "sha256:" + hashlib.sha256(data.encode()).hexdigest()


def items(value):
    return value if isinstance(value, list) else [value]


def validate_condition(node, depth=0):
    if not isinstance(node, dict) or depth > 12:
        raise ValueError("条件需要对象，嵌套深度不能超过 12")
    for key, value in node.items():
        if key in ("all", "any", "not"):
            if key != "not" and (not isinstance(value, list) or not value):
                raise ValueError(f"{key} 需要非空条件数组")
            for child in ([value] if key == "not" else value):
                validate_condition(child, depth + 1)
        elif key not in {"question.containsAny", "question.containsAll", "goal.in",
                         "goal.notIn", "object.in", "object.role", "capability.exists",
                         "capability.missing", "capability.allOf", "role.in", "role.anyOf",
                         "roles.anyOf"}:
            raise ValueError(f"不支持的条件 {key}")
        elif not items(value) or not all(isinstance(v, str) and v.strip() for v in items(value)):
            raise ValueError(f"{key} 需要非空字符串或字符串数组")


def validate_effect(effect):
    for key, value in effect.items():
        if key in ("reason", "clarify", "setGoal"):
            continue
        if key not in ("goalViews", "removeView", "addView", "boostView", "setViewOptions", "setTitle"):
            raise ValueError(f"不支持的规则操作 {key}")
        for spec in items(value):
            if isinstance(spec, str) and spec:
                continue
            if (key in ("goalViews", "removeView") or not isinstance(spec, dict)
                    or not isinstance(spec.get("perspective"), str) or not spec["perspective"]):
                raise ValueError(f"{key} 需要指定视角")
            weight = spec.get("weight", 0)
            if type(weight) not in (int, float) or not math.isfinite(weight):
                raise ValueError("视角权重必须是有限数字")
            if not isinstance(spec.get("options", {}), dict) or not isinstance(spec.get("title", ""), str):
                raise ValueError("视角选项需要对象，标题需要字符串")


class RulePack:
    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
            raise ValueError("规则包需要 rules 数组")
        return cls(data)

    def __init__(self, data):
        self.data = {k: deepcopy(data[k]) for k in
                     ("id", "name", "description", "version", "rules", "budget") if k in data}
        self.hash = digest(json.dumps(self.data, sort_keys=True, ensure_ascii=False))
        budget = self.data.get("budget", {}).get("maxViews", 8)
        if type(budget) is not int or not 1 <= budget <= 12:
            raise ValueError("maxViews 需要 1 至 12 的整数")
        self.rules = []
        seen = set()
        for raw in self.data["rules"]:
            key = raw["id"]
            if not isinstance(key, str) or not key.strip() or key in seen or not isinstance(raw.get("then"), dict):
                raise ValueError("规则需要唯一 id 和 then 对象")
            seen.add(key)
            when = raw.get("when", {})
            validate_condition(when)
            validate_effect(raw["then"])
            if type(raw.get("enabled", True)) is not bool:
                raise ValueError("enabled 需要布尔值")
            self.rules.append(SimpleNamespace(id=key, when=when, then=raw["then"],
                                              priority=int(raw.get("priority", 0)),
                                              enabled=raw.get("enabled", True)))

    def to_dict(self):
        return deepcopy(self.data)


def matches(node, question, goal, obj, caps, roles):
    def check(key, value):
        if key in ("all", "any", "not"):
            results = [matches(child, question, goal, obj, caps, roles) for child in items(value)]
            return not any(results) if key == "not" else (all if key == "all" else any)(results)
        values = items(value)
        if key == "question.containsAny":
            return any(str(v).lower() in question.lower() for v in values)
        if key == "question.containsAll":
            return all(str(v).lower() in question.lower() for v in values)
        if key == "goal.in":
            return goal in values
        if key == "goal.notIn":
            return goal not in values
        if key == "object.in":
            return obj.name in values
        if key == "object.role":
            return obj.role in values
        if key == "capability.exists":
            return bool(caps.intersection(values))
        if key == "capability.missing":
            return not caps.intersection(values)
        if key == "capability.allOf":
            return caps.issuperset(values)
        if key in ("role.in", "role.anyOf", "roles.anyOf"):
            return bool(set(roles).intersection(values))
        return False

    return isinstance(node, dict) and all(check(k, v) for k, v in node.items())
