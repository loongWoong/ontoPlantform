"""R03 dependency order / conflict analysis for declared rules.

Rules stay declarative: ``depends_on`` only fixes the explanation/evaluation
order and ``conflicts_with`` surfaces a human decision when two conflicting
rules both fire on one object.  No fact is written by either field.
"""

from __future__ import annotations

import heapq
from collections import defaultdict
from typing import Iterable

from .model import RuleSpec


def _key(rule: RuleSpec) -> tuple:
    return (rule.priority, str(rule.name or ""), str(rule.id or ""))


def analyze_rule_graph(rules: Iterable[RuleSpec]) -> dict:
    """Stable topological order plus explicit links, cycles and conflicts."""
    rules = list(rules)
    by_id = {rule.id: rule for rule in rules}
    dependencies = {
        rule.id: {dep for dep in rule.depends_on if dep in by_id}
        for rule in rules
    }
    missing = []
    for rule in rules:
        for field_name in ("depends_on", "conflicts_with"):
            refs = list(getattr(rule, field_name) or [])
            absent = [ref for ref in refs if ref not in by_id]
            if absent:
                missing.append({"rule_id": rule.id, "field": field_name,
                                "missing": absent})
    children: dict[str, list[str]] = defaultdict(list)
    indegree = {}
    for rule in rules:
        indegree[rule.id] = len(dependencies[rule.id])
        for dep in dependencies[rule.id]:
            children[dep].append(rule.id)
    ready = [(_key(rule), rule.id) for rule in rules
             if indegree[rule.id] == 0]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        _, rule_id = heapq.heappop(ready)
        order.append(rule_id)
        for child in sorted(children[rule_id]):
            indegree[child] -= 1
            if indegree[child] == 0:
                heapq.heappush(ready, (_key(by_id[child]), child))
    cycle_ids = [rule.id for rule in rules if rule.id not in set(order)]
    pairs: set[tuple[str, str]] = set()
    for rule in rules:
        for other in rule.conflicts_with:
            if other in by_id and other != rule.id:
                pairs.add(tuple(sorted((rule.id, other))))
    return {
        "order": order,
        "cycles": cycle_ids,
        "conflict_pairs": [
            {"rule_ids": list(pair),
             "names": [by_id[pair[0]].name, by_id[pair[1]].name]}
            for pair in sorted(pairs)
        ],
        "missing": missing,
        "rules": [
            {"id": rule.id, "name": rule.name,
             "object_type": rule.object_type, "priority": rule.priority,
             "depends_on": list(rule.depends_on),
             "conflicts_with": list(rule.conflicts_with)}
            for rule in rules
        ],
    }


def validate_rule_links(candidate: RuleSpec, all_rules: Iterable[RuleSpec]) -> list[str]:
    """Check references and cycles after adding/replacing ``candidate``."""
    rules = [rule for rule in all_rules if rule.id != candidate.id]
    rules.append(candidate)
    by_id = {rule.id: rule for rule in rules}
    problems: list[str] = []
    for field_name in ("depends_on", "conflicts_with"):
        for ref in getattr(candidate, field_name) or []:
            if ref == candidate.id:
                problems.append(f"{field_name} must not reference the rule itself")
            elif ref not in by_id:
                problems.append(f"{field_name} references unknown rule {ref!r}")
    graph = analyze_rule_graph(rules)
    if candidate.id in graph["cycles"]:
        cycle = ", ".join(graph["cycles"])
        problems.append(f"rule dependency cycle detected: {cycle}")
    return problems
