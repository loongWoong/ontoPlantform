"""Safe, deterministic expressions for ontology derived properties.

Derived properties are read-time values.  The expression language is a tiny,
side-effect-free subset of Python expressions: property names, literals,
arithmetic, comparisons/boolean operators, a conditional expression and a
few pure functions.  No attribute access, subscripting, comprehensions or
user-defined calls are accepted.
"""

from __future__ import annotations

import ast
import operator
from functools import lru_cache
from typing import Any, Iterable


class DerivedExpressionError(ValueError):
    """Invalid/unevaluable derived property expression."""


_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
}
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Not: operator.not_,
}
_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
_BOOL_OPS = {ast.And: all, ast.Or: any}
_FUNCTIONS = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "len": len,
}


def _validate_node(node: ast.AST) -> set[str]:
    if isinstance(node, ast.Expression):
        return _validate_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (str, int, float, bool, type(None))):
            return set()
        raise DerivedExpressionError("only scalar literals are allowed")
    if isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Load):
            raise DerivedExpressionError("property names are read-only")
        return {node.id}
    if isinstance(node, ast.BinOp):
        if type(node.op) not in _BIN_OPS:
            raise DerivedExpressionError(
                f"operator {type(node.op).__name__} is not allowed")
        return _validate_node(node.left) | _validate_node(node.right)
    if isinstance(node, ast.UnaryOp):
        if type(node.op) not in _UNARY_OPS:
            raise DerivedExpressionError(
                f"unary operator {type(node.op).__name__} is not allowed")
        return _validate_node(node.operand)
    if isinstance(node, ast.BoolOp):
        if type(node.op) not in _BOOL_OPS:
            raise DerivedExpressionError("boolean operator is not allowed")
        names: set[str] = set()
        for value in node.values:
            names |= _validate_node(value)
        return names
    if isinstance(node, ast.Compare):
        names = _validate_node(node.left)
        for op in node.ops:
            if type(op) not in _CMP_OPS:
                raise DerivedExpressionError(
                    f"comparison {type(op).__name__} is not allowed")
        for comp in node.comparators:
            names |= _validate_node(comp)
        return names
    if isinstance(node, ast.IfExp):
        return (_validate_node(node.test) | _validate_node(node.body)
                | _validate_node(node.orelse))
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCTIONS:
            raise DerivedExpressionError(
                "only abs/round/min/max/len calls are allowed")
        names: set[str] = set()
        for arg in node.args:
            if isinstance(arg, ast.Starred):
                raise DerivedExpressionError("starred arguments are not allowed")
            names |= _validate_node(arg)
        for kw in node.keywords:
            if kw.arg is None:
                raise DerivedExpressionError("**kwargs is not allowed")
            names |= _validate_node(kw.value)
        return names
    raise DerivedExpressionError(
        f"expression syntax {type(node).__name__} is not allowed")


@lru_cache(maxsize=256)
def _compiled(expression: str) -> ast.Expression:
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise DerivedExpressionError(
            f"invalid derived expression: {exc.msg}") from None
    _validate_node(tree)
    return tree


def validate_derived_expression(expression: str,
                                property_names: Iterable[str]) -> list[str]:
    """Return human-readable problems; empty means the expression is valid."""
    expression = str(expression or "").strip()
    if not expression:
        return ["derived expression must not be empty"]
    try:
        tree = _compiled(expression)
    except DerivedExpressionError as exc:
        return [str(exc)]
    names = _validate_node(tree)
    allowed = set(property_names)
    unknown = sorted(name for name in names if name not in allowed)
    return [f"derived expression references unknown property {name!r}"
            for name in unknown]


def _eval(node: ast.AST, properties: dict) -> Any:
    if isinstance(node, ast.Expression):
        return _eval(node.body, properties)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in properties:
            raise DerivedExpressionError(
                f"property {node.id!r} is not present")
        return properties[node.id]
    if isinstance(node, ast.BinOp):
        return _BIN_OPS[type(node.op)](
            _eval(node.left, properties), _eval(node.right, properties))
    if isinstance(node, ast.UnaryOp):
        return _UNARY_OPS[type(node.op)](_eval(node.operand, properties))
    if isinstance(node, ast.BoolOp):
        values = [_eval(value, properties) for value in node.values]
        return _BOOL_OPS[type(node.op)](values)
    if isinstance(node, ast.Compare):
        left = _eval(node.left, properties)
        for op, comparator in zip(node.ops, node.comparators):
            right = _eval(comparator, properties)
            if not _CMP_OPS[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.IfExp):
        return (_eval(node.body, properties)
                if _eval(node.test, properties)
                else _eval(node.orelse, properties))
    if isinstance(node, ast.Call):
        func = _FUNCTIONS[node.func.id]
        args = [_eval(arg, properties) for arg in node.args]
        kwargs = {kw.arg: _eval(kw.value, properties)
                  for kw in node.keywords}
        return func(*args, **kwargs)
    raise DerivedExpressionError(
        f"expression syntax {type(node).__name__} is not allowed")


def evaluate_derived(expression: str, properties: dict) -> Any:
    """Evaluate a validated expression; an absent input makes it unavailable."""
    try:
        return _eval(_compiled(str(expression or "")), dict(properties or {}))
    except DerivedExpressionError:
        raise
    except (TypeError, ValueError, ZeroDivisionError, OverflowError) as exc:
        raise DerivedExpressionError(str(exc)) from exc
