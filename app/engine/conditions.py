"""Condition evaluation for the rule language (Rule Language 1.3 - 1.4).

A condition is one of:

    {"fact": f, "op": o, "value": v}
    {"all": [c, ...]}
    {"any": [c, ...]}
    {"not": c}

Types are strict (Rule Language 1.4): JSON has strings, numbers and booleans,
and booleans are not numbers.  For every operator except `is_missing`, the leaf
is false if the fact is missing, null, or of a type the operator or value does
not accept.  This includes `neq` and `not_in`.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Mapping


def _normalise(text: str) -> str:
    return unicodedata.normalize("NFC", text).lower()


def _same_json_type(a: Any, b: Any) -> bool:
    """JSON type identity: bool is not a number; int/float are both numbers."""
    a_is_bool = isinstance(a, bool)
    b_is_bool = isinstance(b, bool)
    if a_is_bool != b_is_bool:
        return False
    if a_is_bool:
        return True
    a_is_num = isinstance(a, (int, float))
    b_is_num = isinstance(b, (int, float))
    if a_is_num != b_is_num:
        return False
    if a_is_num:
        return True
    return type(a) is type(b)


def _numeric(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def evaluate(condition: Mapping[str, Any], facts: Mapping[str, Any]) -> bool:
    """Evaluate a compiled condition against a fact map."""
    if "all" in condition:
        # "An empty all is true."
        return all(evaluate(child, facts) for child in condition["all"])
    if "any" in condition:
        # "An empty any is false."
        return any(evaluate(child, facts) for child in condition["any"])
    if "not" in condition:
        return not evaluate(condition["not"], facts)

    fact_name = condition.get("fact")
    op = condition.get("op")
    expected = condition.get("value")

    actual = facts.get(fact_name)
    missing = fact_name not in facts or actual is None

    if op == "is_missing":
        return missing

    if missing:
        # Every other operator is false on a missing fact.
        return False

    if op in ("eq", "neq"):
        if not _same_json_type(actual, expected):
            equal = False
        else:
            equal = actual == expected
        return equal if op == "eq" else not equal

    if op in ("gt", "gte", "lt", "lte"):
        if not _numeric(actual) or not _numeric(expected):
            return False
        if op == "gt":
            return actual > expected
        if op == "gte":
            return actual >= expected
        if op == "lt":
            return actual < expected
        return actual <= expected

    if op in ("in", "not_in"):
        if not isinstance(expected, list):
            return False
        hit = any(
            _same_json_type(actual, element) and actual == element
            for element in expected
        )
        return hit if op == "in" else not hit

    if op == "contains_any":
        if not isinstance(expected, list):
            return False
        if not isinstance(actual, str):
            return False  # "contains_any on a fact that is not a string is false"
        needle_source = _normalise(actual)
        for element in expected:
            if not isinstance(element, str):
                continue
            if _normalise(element) in needle_source:
                return True
        return False

    return False


def collect_facts(condition: Mapping[str, Any], into: set[str] | None = None) -> set[str]:
    """Every fact keyword a condition reads."""
    if into is None:
        into = set()
    if "all" in condition:
        for child in condition["all"]:
            collect_facts(child, into)
    elif "any" in condition:
        for child in condition["any"]:
            collect_facts(child, into)
    elif "not" in condition:
        collect_facts(condition["not"], into)
    elif "fact" in condition:
        into.add(condition["fact"])
    return into
