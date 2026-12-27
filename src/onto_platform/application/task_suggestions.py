"""Local suggestions grounded in the caller's published ontology.

A literal must be tied to one visible property. No sample rows, external model
calls or mutations are needed. Unsupported clauses are never silently dropped.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import math
import re
import unicodedata

from .smartui.bridge import PROPERTY_LABELS
from .smartui.engine.question import _OP_WORDS

_OPS = {**dict(_OP_WORDS), "至少": "gte", "不超过": "lte", "至多": "lte",
        "≥": "gte", "≤": "lte", "≠": "ne", "包含": "contains"}
_OPERATOR = re.compile("|".join(map(re.escape, sorted(_OPS, key=len, reverse=True))))
_COUNT = re.compile(r"(?:最多(?:返回|显示)?|只取|只显示|前|返回前|取前)\s*(\d+)\s*(?:条|个|行|辆|座|台|项)")
_NUMERIC = re.compile(r"([+-]?(?:\d+(?:\.\d+)?|\.\d+))(?![.\d%a-zA-Z万亿千百])")
_QUOTED = re.compile(r"""(?:“([^”]+)”|"([^"]+)"|'([^']+)'|「([^」]+)」)""")
_UNSUPPORTED = re.compile(r"或者|或|任一|任意|并非|排除|除去|不要|不含|不是|并不|不满足|至少一个|\|\||\bOR\b", re.I)
_REST = re.compile(r"^(?:$|的|且|并|和|以及|同时|就|则|时|[,。，、;；!?！？])")
_NUMBER_HINTS = re.compile(r"\d{1,3}(?:,\d{3})+|\d+\s*(?:[~至到%]|[-+*/]\s*\d)")
_NUMERALS = "零一二三四五六七八九"


def _terms(ontology, name, hidden):
    props = ontology["objects"][name]["properties"]
    vocabulary = list((ontology.get("vocabulary") or {}).values())
    aliases = {}
    for key, prop in props.items():
        terms = [key, prop.get("description"), PROPERTY_LABELS.get(key.lower())]
        for item in vocabulary:
            if item.get("kind") == "property" and item.get("concept") in (key, f"{name}.{key}"):
                terms.extend([item.get("term"), *(item.get("aliases") or [])])
        for term in terms:
            if isinstance(term, str) and term.strip() and len(term) <= 64:
                normalized = unicodedata.normalize("NFKC", term.strip()).casefold()
                aliases.setdefault(normalized, set()).add(None if key in hidden else key)
    return props, aliases


def _chinese_int(text):
    # Only unambiguous integer forms, such as 十二、两百 and 一百零三.
    digits = "一二三四五六七八九"
    text = text.replace("两", "二")
    if text in _NUMERALS and len(text) == 1:
        return _NUMERALS.index(text)
    if not text or not re.fullmatch(f"(?:[{digits}]百(?:零[{digits}])?)?(?:[{digits}]?十[{digits}]?)?", text):
        return None
    if "零" in text and "十" in text:
        return None
    if "百" in text and "十" in text and text[2] == "十":
        return None
    total = 0
    if "百" in text:
        total = _NUMERALS.index(text[0]) * 100
        text = text[2:].lstrip("零")
    if "十" in text:
        high, text = text.split("十")
        total += (_NUMERALS.index(high) if high else 1) * 10
    return total + (_NUMERALS.index(text) if text else 0)


def _literal(text, kind, op):
    if kind in ("integer", "number") and op != "contains":
        literal = _NUMERIC.match(text)
        if literal:
            try:
                value = Decimal(literal[0])
                number = float(value)
            except (InvalidOperation, ValueError, OverflowError):
                return None
            if not math.isfinite(number) or Decimal(str(number)) != value or abs(number) > 2**53 - 1:
                return None
            if kind == "integer" and not number.is_integer():
                return None
            return (int(number) if number.is_integer() else number), literal.end()
        if word := re.match(r"[零一二两三四五六七八九十百]+", text):
            return _chinese_int(word[0]), word.end()
    if kind == "string" and op in ("eq", "ne", "contains") and (m := _QUOTED.match(text)):
        return next(s for s in m.groups() if s is not None), m.end()
    if kind == "boolean" and op in ("eq","ne") and (m := re.match("true|false|真|假", text, re.I)):
        return m[0].lower() in ("true", "真"), m.end()
    return None


def _clauses(text, props, aliases):
    # Keep quoted fragments intact when interpreting punctuation and operators.
    surface = _QUOTED.sub(lambda m: " " * len(m[0]), text)
    if _UNSUPPORTED.search(surface) or _NUMBER_HINTS.search(surface):
        raise ValueError
    clauses = []
    for match in _OPERATOR.finditer(surface):
        left = surface[:match.start()].rstrip().casefold()
        term = max((a for a in aliases if left.endswith(a)), key=len, default="")
        if not term and match[0] in ("是","为") and not re.match(r'\s*[-+\d“"「]', text[match.end():]):
            continue
        if not term or len(aliases[term]) != 1:
            raise ValueError
        key = next(iter(aliases[term]))
        if not key or "__" in key:
            raise ValueError
        op = _OPS[match[0]]
        tail = text[match.end():].lstrip()
        value = _literal(tail, props[key]["type"], op)
        if not value or value[0] is None:
            raise ValueError
        suffix = tail[value[1]:].lstrip()
        unit = props[key].get("unit")
        if not unit and PROPERTY_LABELS.get(key.lower()) in ("余额", "金额", "价格", "通行费", "费用"):
            unit = "元"
        if unit and suffix.startswith(unit):
            suffix = suffix[len(unit):].lstrip()
        if not _REST.match(suffix):
            raise ValueError
        if len(clauses) >= 32 or any(c["field"] == key and c["op"] == op for c in clauses):
            raise ValueError
        clauses.append({"field": key, "op": op, "value": value[0]})
    return clauses


def suggest(selection, intent, ontology, hidden):
    inputs = dict(selection["suggested_inputs"])
    name = inputs.get("object_type")
    if not name or selection["candidates"] not in (["query_objects"], ["create_rule"]):
        return selection
    query = selection["candidates"] == ["query_objects"]
    text = unicodedata.normalize("NFKC", intent)
    notes = []
    if query:
        limits = _COUNT.findall(_QUOTED.sub("", text))
        if len(limits) == 1 and 1 <= int(limits[0]) <= 500:
            inputs["limit"] = int(limits[0])
        elif limits:
            notes.append({"field": "limit", "message": "请指定一个 1 至 500 之间的返回条数。"})
    props, aliases = _terms(ontology, name, hidden)
    try:
        rows = _clauses(text, props, aliases)
    except ValueError:
        rows = []
        notes.append({"field": "filters" if query else "condition",
                      "message": "条件未能完整识别，请手动核对属性、比较方式和值。"})
    if notes:
        # Never present a partial interpretation as a ready-to-validate query.
        inputs.pop("limit", None)
        rows = []
    if rows and query:
        inputs["filters"] = {c["field"] + ("" if c["op"] == "eq" else "__" + c["op"]): c["value"] for c in rows}
    elif rows:
        inputs["condition"] = rows[0] if len(rows) == 1 else {"all": rows}
    return {**selection, "suggested_inputs": inputs, **({"clarifications": notes} if notes else {})}

