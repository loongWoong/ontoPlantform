"""Deterministic interpretation of a business question (V01).

The parser never calls a model and never invents a target.  It extracts only
phrases backed by the current ontology, runtime records, vocabulary and
business metric definitions.  When more than one object/instance/field could
match, it returns an explicit clarification request instead of choosing one.
"""

from __future__ import annotations

import re

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_TIME_UNITS = {
    "分钟": ("minute", 60), "分": ("minute", 60),
    "小时": ("hour", 3600), "时": ("hour", 3600),
    "天": ("day", 86400), "日": ("day", 86400),
    "周": ("week", 604800), "星期": ("week", 604800),
    "个月": ("month", 2592000), "月": ("month", 2592000),
}
_OP_WORDS = (
    ("大于等于", "gte"), ("小于等于", "lte"), ("不等于", "ne"),
    ("不小于", "gte"), ("不大于", "lte"), ("不低于", "gte"),
    ("不高于", "lte"), ("超过", "gt"), ("高于", "gt"),
    ("低于", "lt"), ("不足", "lt"), ("大于", "gt"), ("小于", "lt"),
    ("等于", "eq"), ("为", "eq"), ("是", "eq"), (">=", "gte"),
    ("<=", "lte"), ("!=", "ne"), ("==", "eq"), (">", "gt"),
    ("<", "lt"), ("=", "eq"),
)
_AGG_WORDS = (
    ("平均", "avg"), ("均值", "avg"), ("最大", "max"), ("最高", "max"),
    ("最小", "min"), ("最低", "min"), ("合计", "sum"), ("总额", "sum"),
    ("总计", "sum"), ("总和", "sum"), ("求和", "sum"),
)
_COMPARE_WORDS = ("对比", "比较", "相比", "对照", "差异")
_PATH_WORDS = ("到", "至", "→", "->", "经过", "通过", "关联", "关系", "之间")
_METRIC_HINT_WORDS = ("收入", "金额", "费用", "成本", "利润", "余额", "数量", "温度")
_SORT_DIRECTIONS = (
    ("从高到低", "desc"), ("从低到高", "asc"), ("从大到小", "desc"),
    ("从小到大", "asc"), ("降序", "desc"), ("升序", "asc"),
    ("倒序", "desc"), ("正序", "asc"),
)
_TABLE_WORDS = ("表格", "列表", "明细", "清单", "列出来", "列出")


def _cn_number(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    if not text or any(ch not in _CN_DIGITS and ch != "十" for ch in text):
        return None
    if "十" in text:
        tens, _, ones = text.partition("十")
        high = _CN_DIGITS.get(tens, 1) if tens else 1
        low = _CN_DIGITS.get(ones, 0) if ones else 0
        return high * 10 + low
    if len(text) == 1:
        return _CN_DIGITS.get(text)
    return None


def _vocabulary_terms(vocabulary: dict | None) -> list[dict]:
    terms = []
    for value in (vocabulary or {}).values():
        if not isinstance(value, dict):
            continue
        names = [value.get("term"), *(value.get("aliases") or [])]
        for name in names:
            if isinstance(name, str) and name.strip():
                terms.append({"term": name.strip(), "concept": value.get("concept"),
                              "kind": value.get("kind")})
    return terms


def _object_terms(ontology, vocabulary: dict | None) -> dict[str, set[str]]:
    vocab = _vocabulary_terms(vocabulary)
    result: dict[str, set[str]] = {}
    for obj in ontology.objects:
        terms = {obj.name, obj.display_name}
        if obj.description and len(obj.description) <= 16:
            terms.add(obj.description)
        for item in vocab:
            if item["kind"] in ("object", "", None) and item["concept"] == obj.name:
                terms.add(item["term"])
        label = str(obj.display_name or "")
        # Chinese business users often drop the modifier ("两站" from 收费站,
        # "单车" from 车辆). Only add a one-character alias when it is unique
        # across object labels, so it cannot silently pick among several types.
        if len(label) == 2:
            terms.add(label[0])
        if len(label) >= 3 and label[-1] in "站场区点线":
            terms.add(label[-1])
        result[obj.name] = {term.lower() for term in terms if term}
    # Never let an alias that also belongs to another object type stay single-character.
    for name, terms in list(result.items()):
        for other, other_terms in result.items():
            if other != name:
                terms.difference_update({t for t in terms if len(t) == 1 and t in other_terms})
    return result


def _find_objects(question: str, ontology, vocabulary: dict | None) -> list[dict]:
    lowered = question.lower()
    terms = _object_terms(ontology, vocabulary)
    matches = []
    for obj in ontology.objects:
        found = [(lowered.find(term), term) for term in terms.get(obj.name, ())
                 if term and term in lowered]
        if found:
            index, term = min(found, key=lambda item: (item[0], -len(item[1])))
            matches.append({"object": obj.name, "term": term, "index": index})
    return sorted(matches, key=lambda item: item["index"])


def _prop_terms(obj, vocabulary: dict | None) -> dict[str, set[str]]:
    vocab = _vocabulary_terms(vocabulary)
    result = {}
    for prop in obj.properties:
        terms = {prop.name, prop.display_name}
        for item in vocab:
            if item["kind"] == "property" and item["concept"] in (
                    f"{obj.name}.{prop.name}", prop.name):
                terms.add(item["term"])
        result[prop.name] = {term.lower() for term in terms if term}
    return result


def _numeric_prop_hits(question: str, ontology, vocabulary: dict | None) -> list[dict]:
    lowered = question.lower()
    hits = []
    for obj in ontology.objects:
        for prop in obj.properties:
            if str(prop.data_type).lower() not in ("number", "integer", "decimal", "float", "double"):
                continue
            for term in _prop_terms(obj, vocabulary).get(prop.name, ()):
                if term and term in lowered:
                    hits.append({"object": obj.name, "field": prop.name,
                                 "term": term, "index": lowered.find(term)})
    return sorted(hits, key=lambda item: (item["index"], -len(item["term"])))


def _instance_fields(record: dict) -> list[tuple[str, str]]:
    props = record.get("properties") or {}
    values = []
    rid = record.get("id")
    if isinstance(rid, (str, int)) and len(str(rid).strip()) >= 2:
        values.append(("id", str(rid)))
    for name, value in props.items():
        lowered = str(name).lower()
        if not isinstance(value, str) or len(value.strip()) < 2:
            continue
        if (any(token in lowered for token in
                ("id", "code", "no", "plate", "name", "编号", "名称", "标识"))
                or lowered in {"plate", "site_code"}):
            values.append((str(name), value))
    return values


def _find_instances(question: str, records_by_type: dict[str, list[dict]]) -> list[dict]:
    lowered = question.lower()
    direct_ids = []
    property_hits = []

    def token_present(value: str) -> bool:
        # An identifier is a token, not a prefix: HT2025-003 in the question
        # must not match HT2025-003-P01, and a contract_id copied onto child
        # records must not turn one contract into many ambiguous instances.
        return re.search(
            r"(?<![a-z0-9_-])" + re.escape(value.lower()) + r"(?![a-z0-9_-])",
            lowered,
        ) is not None

    for object_type, records in records_by_type.items():
        for record in records:
            rid = record.get("id")
            if isinstance(rid, (str, int)) and len(str(rid)) >= 2 \
                    and token_present(str(rid)):
                direct_ids.append({
                    "object": object_type, "record": record,
                    "key": "id", "value": str(rid), "index": lowered.find(str(rid).lower()),
                })
            matched = [(key, value) for key, value in _instance_fields(record)
                       if key != "id" and len(value) >= 2 and token_present(value)]
            if not matched:
                continue
            key, value = max(matched, key=lambda pair: len(pair[1]))
            property_hits.append({"object": object_type, "record": record,
                                  "key": key, "value": value,
                                  "index": lowered.find(value.lower())})
    # A record whose own id is the exact token is the strongest identity
    # evidence. Foreign-key copies of that value on child records are only
    # fallback evidence when no record owns the token.
    found = direct_ids or property_hits
    # If a record has both a code and a display name, keep only its best match.
    unique = {}
    for item in found:
        ref = f"{item['object']}/{item['record'].get('id')}"
        if ref not in unique or len(item["value"]) > len(unique[ref]["value"]):
            unique[ref] = item
    return sorted(unique.values(), key=lambda item: (-len(item["value"]), item["index"]))


def _parse_time(question: str) -> dict | None:
    dates = re.findall(r"\b\d{4}-\d{1,2}-\d{1,2}\b", question)
    normalized = []
    for raw in dates:
        parts = raw.split("-")
        normalized.append(f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}")
    if len(normalized) >= 2:
        return {"kind": "range", "start": normalized[0], "end": normalized[1],
                "text": f"{normalized[0]} 至 {normalized[1]}"}
    if len(normalized) == 1:
        return {"kind": "date", "date": normalized[0], "text": normalized[0]}
    if "今天" in question:
        return {"kind": "rolling", "amount": 1, "unit": "day",
                "seconds": 86400, "text": "今天"}
    pattern = re.compile(r"(?:最近|近|过去)\s*([0-9]+|[零一二两三四五六七八九十]+)\s*(个月|分钟|小时|天|日|周|星期|月)")
    match = pattern.search(question)
    if not match:
        return None
    amount = _cn_number(match.group(1))
    if not amount:
        return None
    unit, seconds = _TIME_UNITS[match.group(2)]
    return {"kind": "rolling", "amount": amount, "unit": unit,
            "seconds": amount * seconds, "text": match.group(0)}


def _temporal_fields(obj) -> list:
    return [prop for prop in obj.properties
            if getattr(prop, "is_temporal", False)
            or str(prop.data_type).lower() in
            ("date", "datetime", "timestamp", "time")]


def _group_dimension(question: str, target, vocabulary: dict | None) -> str | None:
    if target is None:
        return None
    for prop in target.properties:
        for term in _prop_terms(target, vocabulary).get(prop.name, ()):
            if not term:
                continue
            pattern = re.compile(
                r"(?:按|按照|分|各|每个)\s*" + re.escape(term), re.IGNORECASE)
            for match in pattern.finditer(question):
                tail = question[match.end():match.end() + 16]
                if any(tail.lstrip().startswith(word)
                       for word, _ in _SORT_DIRECTIONS) or tail.lstrip().startswith(
                           ("排序", "排列")):
                    continue
                return prop.name
    return None


def _parse_sort(question: str, target, vocabulary: dict | None) -> dict | None:
    if target is None:
        return None
    direction_words = "|".join(re.escape(word) for word, _ in _SORT_DIRECTIONS)
    for prop in target.properties:
        for term in _prop_terms(target, vocabulary).get(prop.name, ()):
            if not term:
                continue
            match = re.search(
                r"(?:按\s*" + re.escape(term) + r"|" + re.escape(term)
                + r")\s*(" + direction_words + r")", question, re.IGNORECASE)
            if match:
                return {"field": prop.name,
                        "direction": dict(_SORT_DIRECTIONS)[match.group(1)]}
    return None


def _parse_limit(question: str) -> int | None:
    match = re.search(r"(?:前|最多|至多|取|只取|显示)\s*(\d+)\s*(?:条|个|行|项|名)?", question)
    if not match:
        return None
    value = int(match.group(1))
    return value if 1 <= value <= 200 else None


def _parse_display(question: str) -> str | None:
    return "table" if any(word in question for word in _TABLE_WORDS) else None


def _property_operator(question: str, obj, vocabulary: dict | None) -> list[dict]:
    found = []
    for prop in obj.properties:
        for term in _prop_terms(obj, vocabulary).get(prop.name, ()):
            if not term:
                continue
            escaped = re.escape(term)
            op_alternation = "|".join(re.escape(word) for word, _ in _OP_WORDS)
            pattern = re.compile(
                escaped + r"\s*(" + op_alternation + r")\s*"
                r"(?:\"([^\"]+)\"|'([^']+)'|(-?\d+(?:\.\d+)?)|([^\s，,。；;、]+))",
                re.IGNORECASE)
            match = pattern.search(question)
            if not match:
                continue
            operator = dict(_OP_WORDS)[match.group(1)]
            raw = next(group for group in match.groups()[1:] if group is not None)
            raw = re.split(r"的", raw, maxsplit=1)[0].strip()
            if str(prop.data_type).lower() in ("number", "integer", "decimal", "float", "double"):
                try:
                    value = int(raw) if str(prop.data_type).lower() == "integer" else float(raw)
                except ValueError:
                    continue
            elif str(prop.data_type).lower() in ("bool", "boolean"):
                if raw in ("true", "真", "是"):
                    value = True
                elif raw in ("false", "假", "否"):
                    value = False
                else:
                    continue
            else:
                value = raw
            found.append({"object": obj.name, "field": prop.name,
                          "op": operator, "value": value, "text": match.group(0)})
            break
    return found


def _metric_choice(question: str, target, ontology, metrics: list[dict],
                   numeric_hits: list[dict], filters: list[dict] | None = None
                   ) -> tuple[dict | None, list[dict]]:
    lowered = question.lower()
    matched_metrics = []
    for metric in metrics or []:
        if target is not None and metric.get("object_type") != target.name:
            continue
        if any(isinstance(term, str) and term and term.lower() in lowered
               for term in (metric.get("name"), metric.get("key"))):
            matched_metrics.append(metric)
    if len(matched_metrics) > 1:
        return None, [{"kind": "metric",
                       "question": "问题匹配多个业务指标，请明确其中一个",
                       "options": [{"id": m.get("key"), "label": m.get("name")}
                                   for m in matched_metrics]}]
    if matched_metrics:
        metric = matched_metrics[0]
        return {"key": metric.get("key"), "name": metric.get("name"),
                "field": metric.get("field"), "aggregation": metric.get("aggregation"),
                "unit": metric.get("unit", ""), "source": "metric_definition"}, []
    if target is not None:
        numeric_hits = [hit for hit in numeric_hits if hit["object"] == target.name]
    had_numeric_mention = bool(numeric_hits)
    filtered = {item["field"] for item in (filters or [])}
    has_metric_cue = any(word in question for word, _ in _AGG_WORDS) or any(
        word in question for word in ("趋势", "走势", "变化", "多少", "总额"))
    # "余额低于 50 的车辆" is a filter, not a request to aggregate balance.
    # Keep the same field as a metric only when the wording asks for a measure.
    numeric_hits = [hit for hit in numeric_hits
                    if hit["field"] not in filtered or has_metric_cue]
    fields = []
    seen = set()
    for hit in numeric_hits:
        if hit["field"] in seen:
            continue
        seen.add(hit["field"])
        fields.append(hit)
    if len(fields) > 1:
        return None, [{"kind": "metric",
                       "question": "问题同时提到多个数值属性，请明确要计算哪一个",
                       "options": [{"id": f["field"], "label": f["field"]}
                                   for f in fields]}]
    if fields:
        aggregation = next((agg for word, agg in _AGG_WORDS
                            if word in question), None)
        if aggregation is None and any(word in question for word in
                                       ("多少", "数量", "几个", "个数")):
            aggregation = "count"
        if aggregation is None:
            aggregation = "sum"
        return {"key": None, "name": fields[0]["field"], "field": fields[0]["field"],
                "aggregation": aggregation, "unit": "", "source": "numeric_property"}, []
    hinted = next((word for word in _METRIC_HINT_WORDS if word in question), None)
    if hinted and target is not None and not had_numeric_mention:
        return None, [{"kind": "metric",
                       "question": f"问题提到「{hinted}」，但当前对象没有对应的数值属性；请补充指标字段或先定义业务指标",
                       "options": [{"id": p.name, "label": p.display_name}
                                   for p in target.properties
                                   if str(p.data_type).lower() in ("number", "integer")]}]
    return None, []


def _comparison(question: str, target, records_by_type: dict[str, list[dict]],
                ontology, vocabulary: dict | None) -> tuple[dict | None, list[dict]]:
    if not any(word in question for word in _COMPARE_WORDS):
        return None, []
    dimension = None
    if target is not None:
        for prop in target.properties:
            for term in _prop_terms(target, vocabulary).get(prop.name, ()):
                if re.search(r"(?:按|按照|分|各)\s*" + re.escape(term), question, re.IGNORECASE):
                    dimension = prop.name
                    break
            if dimension:
                break
    if target is None:
        return {"kind": "group", "dimension": dimension}, []
    refs = [f"{target.name}/{record.get('id')}"
            for record in records_by_type.get(target.name, [])]
    if dimension:
        return {"kind": "group", "dimension": dimension}, []
    if len(refs) == 2:
        return {"kind": "records", "refs": refs}, []
    return None, [{"kind": "comparison",
                   "question": "请说明要对比的两个对象或分组维度",
                   "options": [{"id": ref, "label": ref} for ref in refs]}]


def annotate_time(interpretation: dict, target, ontology,
                  vocabulary: dict | None = None) -> None:
    """Resolve an already parsed time phrase to a concrete temporal field.

    Called again by the bridge when the previous parse had no explicit target
    and the workspace focus supplied the object type.
    """
    time_condition = interpretation.get("time")
    if not isinstance(time_condition, dict) or target is None:
        return
    if time_condition.get("field") or time_condition.get("unapplied"):
        return
    temporal = _temporal_fields(target)
    if len(temporal) == 1:
        time_condition["field"] = temporal[0].name
    elif len(temporal) > 1:
        mention = interpretation.get("question", "").lower()
        mentioned = [
            prop for prop in temporal
            if any(term in mention for term in
                   _prop_terms(target, vocabulary).get(prop.name, ()))
        ]
        if len(mentioned) == 1:
            time_condition["field"] = mentioned[0].name
        else:
            time_condition["unapplied"] = "目标对象有多个时间属性，请用属性名限定"
            time_condition["candidates"] = [prop.name for prop in temporal]
    else:
        time_condition["unapplied"] = "目标对象没有时间属性"
    if not time_condition.get("unapplied"):
        return
    clarifications = interpretation.setdefault("clarifications", [])
    if any(item.get("kind") == "time" for item in clarifications):
        return
    multiple = bool(time_condition.get("candidates"))
    clarifications.append({
        "kind": "time",
        "question": ("目标对象有多个时间属性，请用属性名限定时间范围" if multiple else
                     "目标对象没有时间属性，无法应用时间范围；请更换对象或补充时间字段"),
        "options": [{"id": name, "label": name}
                    for name in (time_condition.get("candidates") or [])],
    })


def interpret_question(question: str, ontology, records_by_type: dict[str, list[dict]],
                       *, vocabulary: dict | None = None,
                       business_metrics: list[dict] | None = None) -> dict:
    """Return the parsed intent plus explicit clarification requests."""
    question = str(question or "").strip()
    lowered = question.lower()
    clarifications: list[dict] = []
    object_hits = _find_objects(question, ontology, vocabulary)
    instances = _find_instances(question, records_by_type)
    relation_defs = list(ontology.links)
    relation_matches = []
    rel_terms = {}
    for link in relation_defs:
        terms = {link.name, link.display_name}
        for item in _vocabulary_terms(vocabulary):
            if item["kind"] == "relation" and item["concept"] == link.name:
                terms.add(item["term"])
        rel_terms[link.name] = {term.lower() for term in terms if term}
        for term in rel_terms[link.name]:
            if term and term in lowered:
                relation_matches.append({"name": link.name, "source": link.source_type,
                                         "target": link.target_type,
                                         "index": lowered.find(term)})
                break

    # A matching record disambiguates its object type and selects its instance.
    chosen_instance = None
    target_name = None
    target_source = None
    if instances:
        by_object = {item["object"] for item in instances}
        if len(by_object) > 1 and len(object_hits) == 1:
            only = object_hits[0]["object"]
            instances = [item for item in instances if item["object"] == only]
            by_object = {only}
        if len(instances) > 1:
            clarifications.append({
                "kind": "instance",
                "question": "问题匹配多个对象实例，请明确要看哪一个",
                "options": [{"id": f"{item['object']}/{item['record'].get('id')}",
                             "label": f"{item['object']}/{item['record'].get('id')}"}
                            for item in instances],
            })
        elif len(instances) == 1:
            chosen_instance = instances[0]
            target_name = chosen_instance["object"]
            target_source = "instance"
    if target_name is None and object_hits:
        object_names = [item["object"] for item in object_hits]
        if len(object_names) > 1:
            # A path phrase plus exactly one link between two mentioned objects
            # is a relation question, not an ambiguous target choice.
            if any(word in question for word in _PATH_WORDS):
                first = object_names[0]
                others = set(object_names[1:])
                links = [link for link in relation_defs
                         if {link.source_type, link.target_type} & {first}
                         and ({link.source_type, link.target_type} - {first}) <= set(object_names)]
                if links:
                    target_name, target_source = first, "relation_path"
            if target_name is None:
                clarifications.append({
                    "kind": "object",
                    "question": "问题匹配多个对象类型，请明确要以哪个对象为主视图",
                    "options": [{"id": item["object"], "label": item["object"]}
                                for item in object_hits],
                })
        else:
            target_name, target_source = object_names[0], "object"
    numeric_hits = _numeric_prop_hits(question, ontology, vocabulary)
    if target_name is None and not clarifications:
        # A single numeric property mention ("余额趋势") can identify its owner.
        owners = []
        for hit in numeric_hits:
            if hit["object"] not in owners:
                owners.append(hit["object"])
        if len(owners) == 1:
            target_name, target_source = owners[0], "metric"
    target = ontology.object(target_name) if target_name else None

    if target_name and chosen_instance is None:
        # Filters and numeric fields may narrow a property known to one type.
        filter_hits = []
        for obj in ontology.objects:
            filter_hits.extend(_property_operator(question, obj, vocabulary))
        owners = {hit["object"] for hit in filter_hits}
        if target_name not in owners and len(owners) == 1:
            target_name = next(iter(owners))
            target = ontology.object(target_name)
            target_source = "filter"

    filters = _property_operator(question, target, vocabulary) if target else []
    metric, metric_clarifications = _metric_choice(
        question, target, ontology, business_metrics or [], numeric_hits, filters)
    clarifications.extend(metric_clarifications)
    if target is None and metric and metric.get("source") == "numeric_property":
        hit = next((h for h in numeric_hits if h["field"] == metric["field"]), None)
        if hit:
            target = ontology.object(hit["object"])
            target_name, target_source = hit["object"], "metric"

    relations = list(relation_matches)
    if not relations and target_name and object_hits:
        other_names = {item["object"] for item in object_hits} - {target_name}
        if other_names and any(word in question for word in _PATH_WORDS):
            relations = [{"name": link.name, "source": link.source_type,
                          "target": link.target_type}
                         for link in relation_defs
                         if link.source_type in ({target_name} | other_names)
                         and link.target_type in ({target_name} | other_names)]
    deduped = {}
    for item in relations:
        deduped.setdefault(item["name"], {"name": item["name"],
                                          "source": item["source"],
                                          "target": item["target"]})

    comparison, comparison_clarifications = _comparison(
        question, target, records_by_type, ontology, vocabulary)
    clarifications.extend(comparison_clarifications)
    group_by = _group_dimension(question, target, vocabulary)
    if group_by is None and comparison and comparison.get("kind") == "group":
        group_by = comparison.get("dimension")
    sort = _parse_sort(question, target, vocabulary)
    limit = _parse_limit(question)
    display = _parse_display(question)
    time_condition = _parse_time(question)
    result = {
        "question": question,
        "target": {
            "object": target_name,
            "instance": ({"key": chosen_instance["key"],
                          "value": chosen_instance["value"],
                          "ref": f"{chosen_instance['object']}/{chosen_instance['record'].get('id')}"}
                         if chosen_instance else None),
            "source": target_source,
        },
        "relations": list(deduped.values()),
        "time": time_condition,
        "metric": metric,
        "filters": filters,
        "comparison": comparison,
        "group_by": group_by,
        "sort": sort,
        "limit": limit,
        "display": display,
        "clarifications": clarifications,
    }
    annotate_time(result, target, ontology, vocabulary)
    return result
