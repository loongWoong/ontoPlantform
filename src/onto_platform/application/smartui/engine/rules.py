"""Declarative rules. Predicates are data, never evaluated as Python."""
import hashlib
import json
from copy import deepcopy
from types import SimpleNamespace


def digest(data):
    return "sha256:" + hashlib.sha256(data.encode()).hexdigest()


def items(value):
    return value if isinstance(value, list) else [value]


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
        self.rules = []
        seen = set()
        for raw in self.data["rules"]:
            key = raw["id"]
            if not key or key in seen or not isinstance(raw.get("then"), dict):
                raise ValueError("规则需要唯一 id 和 then 对象")
            seen.add(key)
            when = raw.get("when", {})
            if not isinstance(when, dict):
                raise ValueError("when 必须是对象")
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
