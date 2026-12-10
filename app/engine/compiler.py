"""Compile a spoken English rule into the exact rule of Rule Language 1.1.

    compiled rule { "id": str,
                    "when": condition,
                    "then": { "decision": d, "reason": r, "freeze": bool },
                    "stop": bool }

The desk's wording is free, but the conventions of Rule Language 1.7 always
hold.  This module is a small, deterministic grammar over those conventions:

  * split the text into its *outcome* part and its *condition* part;
  * read the outcome: decision word, reason word, freeze flag, stop flag;
  * read the condition as a tree of all / any / not over leaves
    (fact, operator, value);
  * link every leaf to a keyword of the table, and every value to a typed
    literal.

If any part of the text cannot be understood, the whole ruleset fails to
compile and the event answers 422 COMPILATION_FAILED (Rule Language 1.8).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from . import lexicon
from .features import is_known_feature

# --------------------------------------------------------------------------
# Text normalisation
# --------------------------------------------------------------------------

_QUOTES = "\"'“”‘’"
_QUOTE_RE = re.compile(r"[\"“]([^\"”]*)[\"”]")  # straight or curly double quotes
_APOS_RE = re.compile(r"[‘’]")

# Boundary words that separate the outcome from the condition.
_OUTCOME_MARKERS = (
    "then",
    "and then",
    "when that happens",
    "in that case",
    "if that happens",
)


def normalise(text: str) -> str:
    """Lower-case, NFC-normalise, and collapse whitespace.

    Quoted values keep their case; the caller re-reads them from the original
    text when it needs the exact value (Rule Language 1.7: "Open text values ...
    in double quotes, exactly, with case, spacing and Bangla kept").
    """
    import unicodedata

    text = unicodedata.normalize("NFC", text)
    text = text.replace("’", "'").replace("‘", "'")
    text = text.replace("“", '"').replace("”", '"')
    text = text.replace("—", " ").replace("–", " ")
    text = text.lower()
    text = re.sub(r"\s+", " ", text)
    return text.strip()


# --------------------------------------------------------------------------
# Literals
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Literal:
    value: Any
    kind: str  # "number" | "string" | "boolean" | "null" | "list"


def _parse_number(token: str) -> Optional[int]:
    token = token.strip()
    if not re.fullmatch(r"-?\d+", token):
        return None
    return int(token)


def _typed_literal(token: str) -> Optional[Literal]:
    """Read a typed literal the way the desk says it (Rule Language 1.7, Types).

    "the number 1", "the string \\"7000\\"", "true", "false", "null".
    """
    token = token.strip()
    lowered = token.lower()
    if lowered in ("true", "yes"):
        return Literal(True, "boolean")
    if lowered in ("false", "no"):
        return Literal(False, "boolean")
    if lowered == "null":
        return Literal(None, "null")
    number = _parse_number(token)
    if number is not None:
        return Literal(number, "number")
    if lowered.startswith("the number "):
        inner = _parse_number(token[len("the number "):])
        if inner is not None:
            return Literal(inner, "number")
    if lowered.startswith("the string "):
        inner = token[len("the string "):].strip()
        if len(inner) >= 2 and inner[0] == '"' and inner[-1] == '"':
            return Literal(inner[1:-1], "string")
    return None


# --------------------------------------------------------------------------
# Operator detection
# --------------------------------------------------------------------------

# (op, surface forms).  Ordered: the boundary wording is fixed by 1.7.
_OP_PHRASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("is_missing", ("is missing or null", "is missing", "is null or missing")),
    ("not_in", ("is none of", "is not one of", "is none of these")),
    ("in", ("is one of", "is one of these")),
    ("contains_any", ("contains any of these, ignoring case",
                      "contains any of these ignoring case",
                      "contains any of these",
                      "contains any of")),
    ("neq", ("is not equal to", "is something other than", "is not the same as",
             "is different from", "is not")),
    ("eq", ("is equal to", "equals", "is exactly")),
    ("gte", ("or more", "at least", "or greater", "or above", "or higher")),
    ("lte", ("or less", "at most", "no more than", "or below", "or fewer",
             "or lower", "or fewer than")),
    ("gt", ("more than", "greater than", "larger than", "higher than")),
    ("lt", ("less than", "smaller than", "lower than", "fewer than")),
    # The bare "is" is the weakest comparison word there is: it is only read
    # when nothing else fits, so "the amount is at least 50000" is a gte and
    # not an eq.
    ("eq", ("is",)),
)


def _resolve_fact_exact(segment: str) -> Optional[str]:
    """The fact a leaf segment names, when the whole segment is the name.

    `_resolve_fact` finds a phrase anywhere inside the segment.  A plain
    fact is different: the desk names the fact and nothing else, so the
    whole segment has to be the name.  A feature phrase is longer than its
    keyword and the desk may put a clause in front of it ("three things
    come together: the customer's latest sim swap was ..."), so a feature
    is still found inside the segment.

    A segment that carries a feature phrase is never a plain fact name, so
    the structural matcher gets the first say here too.
    """
    from .feature_matcher import match_feature

    text = segment.strip().rstrip(",").strip()
    if not text:
        return None
    if match_feature(text, None) is not None:
        return None
    for table in (lexicon.EVENT_FIELD_PHRASES, lexicon.BUILTIN_PHRASES):
        for keyword, forms in table:
            for form in forms:
                if text == form:
                    return keyword
    return None


def _resolve_feature_fact(segment: str) -> Optional[str]:
    """The feature a leaf segment names, if it names one.

    A feature phrase may be preceded by a clause the desk adds, so the
    phrase is found inside the segment rather than as the whole of it.
    """
    from .feature_matcher import match_feature

    text = segment.strip().rstrip(",").strip()
    if not text:
        return None
    structural = match_feature(text, None)
    if structural is not None:
        return structural
    best: Optional[tuple[int, str]] = None
    for keyword, forms in lexicon.FEATURE_PHRASES:
        for form in forms:
            if form in text and (best is None or len(form) > best[0]):
                best = (len(form), keyword)
    if best is not None:
        return best[1]
    return None


def _find_operator(segment: str) -> tuple[Optional[str], str, str]:
    """Find the operator in a leaf segment.

    Returns (op, left_text, right_text).  The desk may put the comparison
    word before the value ("at least 50000") or after it ("60 minutes ago or
    less"), so both orders are recognised.
    """
    postfix = _find_postfix_operator(segment)
    if postfix is not None:
        return postfix

    # Every operator phrase that occurs in the segment, most specific first.
    candidates: list[tuple[int, int, str, str]] = []
    for op, forms in _OP_PHRASES:
        for form in forms:
            # Every occurrence counts: a fact phrase may contain the
            # comparison word itself, so the later split may be the right
            # one and the caller has to be able to see it.
            for idx in _find_all_operator_phrases(segment, form):
                # Prefer the most specific operator, then the earliest match.
                # The bare word "is" is the least specific form of all, so a
                # comparison like "at least 50000" is never read as "is".
                specificity = len(form.split())
                if form == "is":
                    specificity = 0
                # Negated so that a bigger specificity sorts first.
                candidates.append((-specificity, idx, op, form))

    if not candidates:
        return None, segment, ""

    # A fact phrase may itself contain a comparison word -- "whether the payee
    # is a confirmed fraudster" contains "is".  So a split whose left names a
    # fact exactly is preferred over one whose left merely contains a fact
    # phrase.  That preference only applies *within* one operator
    # specificity: "the amount is at least 50000" must still read "at least"
    # (the more specific operator), not the bare "is" that comes earlier.
    #
    # The sort key is (specificity, exact-ness, position), where specificity
    # is the negative of the operator's word count so that a bigger
    # specificity sorts first.
    ranked: list[tuple[int, int, int, str, str]] = []
    for neg_spec, idx, op, form in candidates:
        left = segment[:idx]
        if not left.strip():
            continue
        exact = 0 if _resolve_fact_exact(left) is not None else 1
        ranked.append((neg_spec, exact, idx, op, form))

    if not ranked:
        return None, segment, ""

    neg_spec, _exact, idx, op, form = min(ranked)
    left = segment[:idx]
    right = segment[idx + len(form):]
    return op, left, right


def _find_all_operator_phrases(segment: str, form: str) -> list[int]:
    """Every place the operator phrase starts.

    A phrase that is a single word must be word-bounded, so "is" does not
    match inside "it's" or "isn't".

    Every occurrence is returned, not just the first: a fact phrase may
    itself contain a comparison word ("whether the payee is a confirmed
    fraudster"), so the caller has to see the later split as well before it
    can decide which one names the fact.
    """
    found: list[int] = []
    if " " in form:
        idx = segment.find(form)
        while idx >= 0:
            found.append(idx)
            idx = segment.find(form, idx + 1)
        return found

    idx = segment.find(form)
    while idx >= 0:
        before_ok = idx == 0 or not segment[idx - 1].isalnum()
        after = segment[idx + len(form):idx + len(form) + 1]
        after_ok = after == "" or not after.isalnum()
        if before_ok and after_ok:
            found.append(idx)
        idx = segment.find(form, idx + 1)
    return found


# Comparison words that may follow their value ("60 minutes ago or less").
_POSTFIX_OPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("gte", ("or more", "or greater", "or higher", "or above")),
    ("lte", ("or less", "or fewer", "or lower", "or below")),
    ("gt", ("or more than", "or greater than")),
    ("lt", ("or less than", "or fewer than")),
)

# A number, optionally followed by a unit word.
_NUMBER_RE = re.compile(r"(-?\d+)\s*([a-z]*)")


def _find_postfix_operator(segment: str) -> Optional[tuple[str, str, str]]:
    """Find "60 minutes ago or less" -> ("lte", left, "60").

    The value sits immediately before the comparison word; the left side is
    what remains of the segment.  The prefix operators above would otherwise
    read "or less" as the operator and find no value at all.
    """
    best: Optional[tuple[int, int, str, str, str, str]] = None
    for op, forms in _POSTFIX_OPS:
        for form in forms:
            idx = segment.find(form)
            if idx < 0:
                continue
            head = segment[:idx].rstrip()
            # The number sits just before the comparison word; a unit word and
            # a trailing "ago" may sit between them.  Use a non-backtracking
            # character class so malformed inputs cannot trigger ReDoS.
            match = re.search(
                r"(-?\d+)[a-z\s]*$", head
            )
            if not match:
                continue
            value = match.group(1)
            left = head[: match.start()].strip()
            candidate = (idx, -len(form), op, form, value, left)
            if best is None or candidate < best:
                best = candidate
    if best is None:
        return None
    _idx, _neg_len, op, _form, value, left = best
    return op, left, value


# --------------------------------------------------------------------------
# Leaf parsing
# --------------------------------------------------------------------------


@dataclass
class Leaf:
    fact: str
    op: str
    value: Any

    def to_dict(self) -> dict[str, Any]:
        return {"fact": self.fact, "op": self.op, "value": self.value}


@dataclass
class Node:
    kind: str  # "all" | "any" | "not" | "leaf"
    children: list[Any] = field(default_factory=list)
    leaf: Optional[Leaf] = None

    def to_dict(self) -> dict[str, Any]:
        if self.kind == "leaf":
            assert self.leaf is not None
            return self.leaf.to_dict()
        if self.kind == "not":
            return {"not": self.children[0].to_dict()}
        return {self.kind: [c.to_dict() for c in self.children]}


MAX_RULE_TEXT_LENGTH = 16_384
MAX_CONDITION_DEPTH = 64


class CompilationError(Exception):
    """The rule text could not be turned into an exact rule."""


# --------------------------------------------------------------------------
# Phrase -> keyword linking
# --------------------------------------------------------------------------


def _match_phrase(segment: str, table) -> Optional[str]:
    """Link a segment of the text to a keyword of the table.

    Longest match wins, so "outgoing payments" beats "payments".
    """
    best: Optional[tuple[int, str]] = None
    for keyword, forms in table:
        for form in forms:
            idx = segment.find(form)
            if idx < 0:
                continue
            length = len(form)
            if best is None or length > best[0]:
                best = (length, keyword)
    if best is None:
        return None
    return best[1]


def _resolve_fact(segment: str) -> Optional[str]:
    """Find the fact keyword a leaf segment reads.

    The desk names a fact by its meaning.  A phrase that carries a time window
    ("in the 10 minutes before this one") is a feature, so the structural
    matcher gets the first say; only then do we fall back to the fixed
    meaning phrases.
    """
    from .feature_matcher import match_feature

    structural = match_feature(segment, None)
    if structural is not None:
        return structural

    best: Optional[tuple[int, str]] = None
    for table in (lexicon.EVENT_FIELD_PHRASES, lexicon.BUILTIN_PHRASES,
                  lexicon.FEATURE_PHRASES):
        for keyword, forms in table:
            for form in forms:
                idx = segment.find(form)
                if idx < 0:
                    continue
                length = len(form)
                if best is None or length > best[0]:
                    best = (length, keyword)
    if best is not None:
        return best[1]
    return None


# --------------------------------------------------------------------------
# Value parsing
# --------------------------------------------------------------------------


def _parse_value(raw: str, op: str, original_text: str) -> Any:
    """Turn the right-hand side of a leaf into a typed value."""
    raw = raw.strip()
    if op == "is_missing":
        return None

    # A list of values.  This comes before the single quoted value, because
    # "is one of" takes a list even when every element is quoted.
    if op in ("in", "not_in", "contains_any"):
        return _parse_list(raw)

    # A quoted string value, keeping its exact case from the original text.
    quoted = _QUOTE_RE.search(raw)
    if quoted is not None:
        return _enum_or_text(quoted.group(1))

    # An enum value said in plain words.
    enum = _match_phrase(raw, lexicon.ENUM_PHRASES)
    if enum is not None:
        return enum

    # A typed literal ("the number 1", "the string \"7000\"").
    literal = _typed_literal(raw)
    if literal is not None:
        return literal.value

    # A bare number, possibly with a unit word ("50000 Taka", "60 minutes").
    number = _parse_number(raw)
    if number is not None:
        return number
    unit = re.match(r"^(-?\d+)\s+[a-z]+\.?$", raw)
    if unit is not None:
        return int(unit.group(1))

    # For a numeric comparison, the value is the number next to the operator.
    # The rest of the clause describes the fact ("at least 1 outgoing payment
    # ... in the 10 minutes before this one"), not the value.
    if op in ("gt", "gte", "lt", "lte"):
        leading = re.match(r"^(-?\d+)\b", raw)
        if leading is not None:
            return int(leading.group(1))

    # A bare word that is an enum value.
    upper = raw.strip().upper()
    if upper in ("TRUE", "FALSE"):
        return upper == "TRUE"
    if upper == "NULL":
        return None
    if raw:
        return raw
    raise CompilationError(f"cannot read a value from {raw!r}")


def _enum_or_text(value: str) -> Any:
    """A quoted value: the published enum it names, or the text itself.

    Rule Language 1.7: a published enum value "may be said in plain words
    that fit exactly one value".  The enum itself is the value, so "NPSB"
    is the rail NPSB, not the text "NPSB" compared exactly.
    """
    enum = _match_phrase(value, lexicon.ENUM_PHRASES)
    if enum is not None:
        return enum
    return value


def _parse_list(raw: str) -> list[Any]:
    """Read a spoken list: `"BD"`, `"NPSB", "RTGS"`, or `one of an empty list`."""
    raw = raw.strip()
    if raw.startswith(":"):
        raw = raw[1:].strip()
    # Drop a trailing "ignoring case" / "values" tail.
    raw = re.sub(r"\s*,?\s*ignoring case\s*$", "", raw)
    raw = re.sub(r"\s*,?\s*values?\s*$", "", raw)

    items = _QUOTE_RE.findall(raw)
    if items:
        # A quoted value keeps its exact case, unless it names a published
        # enum value: Rule Language 1.7 says a rail may be said in plain
        # words, and the enum itself is the value.
        return [_enum_or_text(item) for item in items]

    # A list of bare words separated by commas or "or".
    raw = raw.strip()
    if not raw:
        return []
    parts = [p.strip() for p in re.split(r",|\bor\b", raw) if p.strip()]
    result: list[Any] = []
    for part in parts:
        enum = _match_phrase(part, lexicon.ENUM_PHRASES)
        if enum is not None:
            result.append(enum)
            continue
        literal = _typed_literal(part)
        if literal is not None:
            result.append(literal.value)
            continue
        number = _parse_number(part)
        if number is not None:
            result.append(number)
            continue
        result.append(part)
    return result


# --------------------------------------------------------------------------
# Condition parsing
# --------------------------------------------------------------------------

_ALL_MARKERS = (
    "all of these",
    "both ",
    "and ",
)
_ANY_MARKERS = (
    "any one of these",
    "any of these",
    "either ",
    "or ",
)

_NOT_MARKERS = (
    "it is not the case that",
    "it is not true that",
    "not the case that",
)


def _strip_group_tail(text: str) -> str:
    """Remove the "..." that ends a spoken group."""
    text = text.strip()
    # "..., which is never true" / "..., which is always true"
    text = re.sub(r",\s*which is (never|always) true\s*$", "", text)
    text = re.sub(r",\s*which is (never|always) true", "", text)
    return text.strip()


# The comparison words that begin with "or" but are part of a single
# comparison, not a group separator.  The leading space matches the " or "
# separator we are testing against.
_OR_COMPARISON_PHRASES = (
    " or more",
    " or less",
    " or fewer",
    " or lower",
    " or higher",
    " or greater",
    " or above",
    " or below",
)


def _split_top_level(text: str, separators: tuple[str, ...]) -> list[str]:
    """Split on separators that are not inside quotes or parentheses.

    A separator that is part of a comparison phrase ("or more") does not
    split: "50000 Taka or more or the account sent" is a disjunction whose
    first branch is "the amount is 50000 Taka or more".
    """
    parts: list[str] = []
    depth = 0
    in_quote = False
    buf: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == '"':
            in_quote = not in_quote
            buf.append(ch)
            i += 1
            continue
        if not in_quote:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif depth == 0:
                matched = None
                for sep in separators:
                    if not text.startswith(sep, i):
                        continue
                    if sep == " or ":
                        # Skip the comparison phrases that start with "or".
                        if any(text.startswith(p, i) for p in _OR_COMPARISON_PHRASES):
                            continue
                    if sep == "," and _is_list_separator(text, i):
                        # A comma between two quoted values belongs to the
                        # list ("is one of "NPSB", "BEFTN""), not to the
                        # grouping of conditions.
                        continue
                    # "and" / "or" must be word-bounded.
                    if sep in ("and ", "or "):
                        before_ok = i == 0 or not text[i - 1].isalnum()
                        after = text[i + len(sep):i + len(sep) + 1]
                        after_ok = after == "" or not after.isalnum()
                        if before_ok and after_ok:
                            matched = sep
                            break
                    else:
                        matched = sep
                        break
                if matched is not None:
                    parts.append("".join(buf))
                    buf = []
                    i += len(matched)
                    continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return [p for p in parts if p.strip()]


def _undefined_fact(left: str) -> Optional[str]:
    """The fact for a name the keyword table does not define.

    Rule Language 1.5: "A rule may, on purpose, mention something the
    keyword table does not define."  Such a rule still compiles, and the fact
    it reads is missing, so the leaf is false (Rule Language 1.4).  It is
    named as an `event.` path, which never resolves to a value.
    """
    text = _strip_trailing_comparison_word(left.strip())
    if not text:
        return None
    return f"event.{text}"


def _strip_trailing_comparison_word(text: str) -> str:
    """Drop a comparison word that trails the fact name.

    "the amount is at least 50000" splits at "at least", which leaves
    "the amount is" on the left.  The trailing "is" belongs to the
    comparison, not to the fact name.
    """
    for word in ("is", "are", "was", "were", "equals", "equal to"):
        if text.endswith(" " + word):
            return text[: -(len(word) + 1)].strip()
    return text


def _is_list_separator(text: str, index: int) -> bool:
    """True when the comma at `index` separates two quoted list elements.

    Rule Language 1.7: "Every element, in order: 'is one of', 'is none of'".
    The elements are quoted, so the comma between them belongs to the list
    and not to the grouping of conditions.
    """
    # Look back: the comma must follow a closing quote.
    back = index - 1
    while back >= 0 and text[back] == " ":
        back -= 1
    if back < 0 or text[back] != '"':
        return False

    # And it must be followed by an opening quote.
    forward = index + 1
    while forward < len(text) and text[forward] == " ":
        forward += 1
    if forward >= len(text) or text[forward] != '"':
        return False

    return True


def _has_group_separator(segment: str) -> bool:
    """True when the segment still joins two conditions with "and" / "or".

    Two kinds of "or" are *not* group separators:

      * the comparison words "or more", "or less" and friends;
      * anything inside parentheses -- the desk names the four outgoing kinds
        in a bracket ("(transfers, MFS cash-outs, card payments or bill
        payments)"), and that list is part of one condition.
    """
    text = segment
    # Blank out the parenthesised glosses.
    text = re.sub(r"\([^()]*\)", " ", text)
    # Blank out the comparison phrases, keeping the surrounding spaces so the
    # remaining " or " / " and " are real group separators.
    for _op, forms in _POSTFIX_OPS:
        for form in forms:
            text = text.replace(form, " ")
    for op, forms in _OP_PHRASES:
        # Every operator phrase that has an "and" or an "or" inside it: the
        # numeric boundaries, and "is missing or null".
        if op in ("gte", "lte", "gt", "lt", "is_missing"):
            for form in forms:
                text = text.replace(form, " ")

    # A bare "and" or "or" between two parts.
    for word in (" and ", " or "):
        if word in text:
            return True
    return False


def _parse_leaf(segment: str, depth: int = 0) -> Optional[Node]:
    """Parse one leaf: `<fact> <operator> <value>`.

    A leaf is a single comparison.  If the segment still carries group
    separators ("and", "or" between two comparisons) it is not a leaf and we
    refuse it, so the caller splits it into a group instead.

    Some facts are booleans and the desk states them as a plain assertion
    ("it's a transfer to a payee they have never paid before").  Such a leaf
    compares the fact with `true`.
    """
    if depth > MAX_CONDITION_DEPTH:
        raise CompilationError("condition nesting too deep")
    segment = segment.strip().rstrip(".").strip()
    if not segment:
        return None

    # "is missing or null" is an operator on its own.
    for marker in _NOT_MARKERS:
        if segment.startswith(marker):
            inner = segment[len(marker):]
            child = _parse_condition(inner, depth + 1)
            if child is None:
                return None
            return Node(kind="not", children=[child])

    if _has_group_separator(segment):
        return None

    op, left, right = _find_operator(segment)
    if op is None:
        # No operator: the fact may be a boolean stated as an assertion.
        fact = _resolve_fact(segment)
        if fact is not None and _is_boolean_fact(fact):
            return Node(kind="leaf", leaf=Leaf(fact=fact, op="eq", value=True))
        return None

    # The fact is the text on the left of the comparison.  A plain leaf names
    # the fact and nothing else, so the whole left side has to be the name.
    # A feature phrase is longer than its keyword ("the number of outgoing
    # payments ... in the 10 minutes before this one") and the comparison
    # word may sit in the middle of it, so the structural matcher reads the
    # whole segment for that case.
    # The fact is the text on the left of the comparison.  A feature phrase
    # is longer than its keyword ("the number of outgoing payments ... in the
    # 10 minutes before this one") and the comparison word may sit in the
    # middle of it, so the structural matcher reads the whole segment for
    # that case.  A plain leaf names the fact and nothing else, so the whole
    # left side has to be the name.
    from .feature_matcher import match_feature

    fact = match_feature(segment, None)
    if fact is None:
        fact = _resolve_fact_exact(_strip_trailing_comparison_word(left.strip()))
    if fact is None:
        fact = _resolve_feature_fact(left)
    if fact is None:
        fact = _resolve_feature_fact(segment)
    if fact is None:
        # Rule Language 1.5: a rule may mention something the keyword table
        # does not define.  It still compiles, and the fact is missing.
        fact = _undefined_fact(left)
    if fact is None:
        return None

    try:
        value = _parse_value(right, op, segment)
    except CompilationError:
        return None

    return Node(kind="leaf", leaf=Leaf(fact=fact, op=op, value=value))


# The facts whose value is a boolean, so the desk may state them as a plain
# assertion with no comparison word.
_BOOLEAN_FACTS = frozenset(
    {
        "event.success",
        "counterparty.is_new",
        "counterparty.confirmed_fraud",
        "txn.geo_is_home",
    }
)


def _is_boolean_fact(fact: str) -> bool:
    return fact in _BOOLEAN_FACTS


def _parse_condition(text: str, depth: int = 0) -> Optional[Node]:
    """Parse a condition fragment into a node tree."""
    if depth > MAX_CONDITION_DEPTH:
        raise CompilationError("condition nesting too deep")
    text = _strip_group_tail(text)
    text = text.strip().rstrip(".").strip()
    if not text:
        return None

    # An explicit "not" over the whole group.
    for marker in _NOT_MARKERS:
        if text.startswith(marker):
            inner = _parse_condition(text[len(marker):], depth + 1)
            if inner is None:
                return None
            return Node(kind="not", children=[inner])

    # "all of these: X, Y" -> all
    for marker in ("all of these", "all of the following", "all of these conditions"):
        if text.startswith(marker):
            rest = text[len(marker):].lstrip(": ").strip()
            rest = re.sub(r"^(conditions?|are met|is met|apply)\b", "", rest).strip()
            parts = _split_top_level(rest, (",", " and "))
            children = [_parse_condition(p, depth + 1) for p in parts]
            if children and all(c is not None for c in children):
                return Node(kind="all", children=list(children))

    # "any one of these: X, Y" -> any
    for marker in ("any one of these", "any of these", "any of the following"):
        if text.startswith(marker):
            rest = text[len(marker):].lstrip(": ").strip()
            rest = re.sub(r"^(conditions?|are met|is met|apply)\b", "", rest).strip()
            parts = _split_top_level(rest, (",", " or "))
            children = [_parse_condition(p, depth + 1) for p in parts]
            if children and all(c is not None for c in children):
                return Node(kind="any", children=list(children))

    # "one of an empty list of values, which is never true" -> any over nothing
    if "one of an empty list" in text:
        return Node(kind="any", children=[])
    # "all of an empty list of conditions are met, which is always true"
    if "all of an empty list" in text:
        return Node(kind="all", children=[])

    # A spoken list introduced by a number: "three things: X, Y, Z"
    intro = re.match(r"^(two|three|four|five|six|seven|eight|nine|ten)\s+"
                      r"(things|conditions|points|items)\s*:\s*(.+)$", text)
    if intro:
        rest = intro.group(3)
        parts = _split_top_level(rest, (",", " and "))
        children = [_parse_condition(p, depth + 1) for p in parts]
        if children and all(c is not None for c in children):
            # "either ... or ..." inside the list stays an any-group.
            return Node(kind="all", children=list(children))

    return _parse_group(text, depth + 1)


def _parse_group(text: str, depth: int = 0) -> Optional[Node]:
    """Parse a group of conditions.

    A group is a list of conjuncts joined by "and" / commas, each of which may
    itself be a disjunct ("either X or Y") or a leaf.
    """
    if depth > MAX_CONDITION_DEPTH:
        raise CompilationError("condition nesting too deep")
    # Split the group into conjuncts.  Commas and "and" both join conditions;
    # the desk says "A, and B" as often as "A and B".
    conjuncts = _split_conjuncts(text)
    if not conjuncts:
        return None

    if len(conjuncts) == 1:
        # A single conjunct: it must be a disjunction or a leaf.
        return _parse_disjunct(conjuncts[0], allow_group=False, depth=depth + 1)

    children = [_parse_disjunct(c, allow_group=False, depth=depth + 1) for c in conjuncts]
    if any(c is None for c in children):
        return None
    return Node(kind="all", children=list(children))


def _split_conjuncts(text: str) -> list[str]:
    """Split a group on "and" and on the commas that separate conditions."""
    parts = _split_top_level(text, (",", " and "))
    result = [part.strip() for part in parts]
    return [p for p in result if p]


def _parse_disjunct(text: str, allow_group: bool = True, depth: int = 0) -> Optional[Node]:
    """Parse one conjunct: a leaf, an "either/or" group, or a nested group."""
    if depth > MAX_CONDITION_DEPTH:
        raise CompilationError("condition nesting too deep")
    text = text.strip().rstrip(".").strip()
    if not text:
        return None

    # "both X and Y" -> all
    if text.startswith("both "):
        rest = text[len("both "):]
        parts = _split_top_level(rest, (" and ",))
        if len(parts) >= 2:
            children = [_parse_disjunct(p, allow_group=False, depth=depth + 1) for p in parts]
            if all(c is not None for c in children):
                return Node(kind="all", children=list(children))
        # Only one side: "both" is a lead-in word, not part of the fact
        # name, so the rest of the conjunct is parsed on its own.
        text = rest

    # "either X or Y" -> any.  The word may open the conjunct or sit inside
    # it after some context the desk adds ("on top of both of those either
    # X or Y").
    either_idx = text.find("either ")
    if either_idx >= 0:
        rest = text[either_idx + len("either "):]
        parts = _split_top_level(rest, (" or ",))
        if len(parts) >= 2:
            children = [_parse_disjunct(p, allow_group=False, depth=depth + 1) for p in parts]
            if all(c is not None for c in children):
                return Node(kind="any", children=list(children))

    leaf = _parse_leaf(text, depth + 1)
    if leaf is not None:
        return leaf

    # "X or Y" -> any
    parts = _split_top_level(text, (" or ",))
    if len(parts) >= 2:
        children = [_parse_disjunct(p, allow_group=False, depth=depth + 1) for p in parts]
        if all(c is not None for c in children):
            return Node(kind="any", children=list(children))

    # A nested group.  Only recurse when the caller allows it, so a segment
    # that cannot be broken apart does not loop forever.
    if allow_group:
        return _parse_group(text, depth + 1)
    return None


# --------------------------------------------------------------------------
# Outcome parsing
# --------------------------------------------------------------------------


@dataclass
class Outcome:
    decision: str
    reason: str
    freeze: bool
    stop: bool


def _parse_outcome(text: str, full_text: str = "") -> Outcome:
    """Read the outcome: decision, reason, freeze flag and stop flag.

    The stop flag is always said, but the desk may put it in a trailing
    sentence that sits outside the outcome clause ("Once that matches, don't
    check any further rules.").  So we look for it in the whole rule text.
    """
    decision: Optional[str] = None
    reason: Optional[str] = None
    freeze = False
    stop: Optional[bool] = None

    for value, forms in lexicon.DECISION_WORDS:
        if any(form in text for form in forms):
            decision = value
            break
    if decision is None:
        raise CompilationError("no decision word in the outcome")

    for value, forms in lexicon.REASON_WORDS:
        if any(form in text for form in forms):
            reason = value
            break
    if reason is None:
        raise CompilationError("no reason word in the outcome")

    if any(form in text for form in lexicon.FREEZE_WORDS):
        freeze = True

    # The stop flag may live in the outcome clause or in a trailing sentence.
    for scope in (text, full_text):
        if not scope:
            continue
        if any(form in scope for form in lexicon.STOP_TRUE_WORDS):
            stop = True
            break
        if any(form in scope for form in lexicon.STOP_FALSE_WORDS):
            stop = False
            break
    if stop is None:
        raise CompilationError("no stop flag in the outcome")

    return Outcome(decision=decision, reason=reason, freeze=freeze, stop=stop)


# --------------------------------------------------------------------------
# Splitting outcome from condition
# --------------------------------------------------------------------------


def _outcome_word_positions(text: str) -> list[int]:
    """Where each decision word appears in the text."""
    positions: list[int] = []
    for _decision, forms in lexicon.DECISION_WORDS:
        for form in forms:
            start = 0
            while True:
                idx = text.find(form, start)
                if idx < 0:
                    break
                positions.append(idx)
                start = idx + len(form)
    return sorted(positions)


def _split_outcome(text: str) -> tuple[str, str]:
    """Split the rule text into (condition part, outcome part).

    The outcome is always said completely, once, with the fixed outcome words
    (Rule Language 1.7).  The desk may put it first ("Decline it ... when
    three things come together: ...") or last ("If ..., then decline it ..."),
    so we locate the outcome clause by its words and treat the rest as the
    condition.
    """
    positions = _outcome_word_positions(text)
    if not positions:
        raise CompilationError("no outcome found")

    decision_index = positions[0]

    # --- Outcome first -------------------------------------------------
    # "Decline it as an account takeover and freeze the account when three
    # things come together: <condition>"
    prefix = text[:decision_index]
    if not _condition_intro_present(prefix):
        # The condition follows the outcome.  The outcome runs from the
        # decision word to the clause that introduces the condition.
        rest = text[decision_index:]
        cut = _find_condition_start(rest)
        if cut is not None:
            outcome_text, condition_text = rest[:cut].strip(), rest[cut:].strip()
            return condition_text, outcome_text

    # --- Outcome last --------------------------------------------------
    # The condition runs from the start to the decision word.
    prefix = text[:decision_index]
    condition_text = prefix
    outcome_text = text[decision_index:]

    # Trim the outcome back to the start of its clause, so the condition does
    # not keep a dangling "then".
    boundary = max(
        prefix.rfind(" and "),
        prefix.rfind(", "),
        prefix.rfind("; "),
        prefix.rfind(". "),
    )
    if boundary >= 0:
        condition_text = prefix[: boundary + 1].strip()
        outcome_text = text[boundary + 1:].strip()

    # The outcome may carry the stop flag after the decision, so we must keep
    # the whole tail, not just up to the decision word.
    return condition_text.strip(), text[decision_index:].strip()


def _condition_intro_present(prefix: str) -> bool:
    """True when the text before the outcome already introduces a condition."""
    stripped = prefix.strip().rstrip(",").strip()
    if not stripped:
        return False
    for marker in ("if ", "when ", "whenever ", "in the case where ",
                   "as soon as ", "once ", "whenever "):
        if stripped.startswith(marker):
            return True
    return False


def _find_condition_start(text: str) -> Optional[int]:
    """Where the condition clause starts in an outcome-first rule."""
    markers = (
        " when ",
        " whenever ",
        " if ",
        " in the case where ",
        " as soon as ",
        " once ",
        " when the ",
        " whenever the ",
        " if the ",
    )
    best: Optional[int] = None
    for marker in markers:
        idx = text.find(marker)
        if idx >= 0 and (best is None or idx < best):
            best = idx
    if best is None:
        return None
    # Keep the marker with the condition.
    return best + 1


def _strip_stop_sentence(text: str) -> str:
    """Remove a trailing sentence that says only whether to keep checking."""
    markers = list(lexicon.STOP_TRUE_WORDS) + list(lexicon.STOP_FALSE_WORDS)
    best: Optional[int] = None
    for marker in markers:
        idx = text.find(marker)
        if idx < 0:
            continue
        # The sentence starts at the last clause boundary before the marker.
        boundary = max(text.rfind(". ", 0, idx), text.rfind(", ", 0, idx))
        start = boundary + 1 if boundary >= 0 else 0
        if best is None or start < best:
            best = start
    if best is None:
        return text
    return text[:best].strip().rstrip(",").strip()


def _strip_condition_intro(text: str) -> str:
    """Remove the leading "if" / "when" from a condition clause."""
    text = text.strip()
    for marker in ("if ", "when ", "whenever ", "in the case where ",
                   "as soon as ", "once "):
        if text.startswith(marker):
            return text[len(marker):].strip()
    return text


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------


@dataclass
class CompiledRule:
    id: str
    when: dict[str, Any]
    then: dict[str, Any]
    stop: bool
    priority: int = 0
    facts: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "when": self.when, "then": self.then,
                "stop": self.stop}


def compile_rule_text(rule_id: str, text: str) -> CompiledRule:
    """Compile one rule text into an exact rule.

    Raises CompilationError when the text cannot be understood; the caller
    then answers 422 COMPILATION_FAILED (Rule Language 1.8).
    """
    if not isinstance(text, str) or not text.strip():
        raise CompilationError("empty rule text")
    if len(text) > MAX_RULE_TEXT_LENGTH:
        raise CompilationError("rule text exceeds maximum length")

    normalised = normalise(text)

    condition_text, outcome_text = _split_outcome(normalised)
    outcome = _parse_outcome(outcome_text, normalised)

    condition_text = _strip_condition_intro(condition_text)
    # The desk often says "if ..., then ..."; the split already removed the
    # "then", but a trailing "then" may survive.
    condition_text = re.sub(r"\bthen\b\s*$", "", condition_text).strip()
    # A trailing sentence that carries only the stop flag is not part of the
    # condition ("Once that matches, don't check any further rules.").
    condition_text = _strip_stop_sentence(condition_text)

    try:
        node = _parse_condition(condition_text)
    except RecursionError as exc:
        raise CompilationError("condition nesting too deep") from exc
    if node is None:
        raise CompilationError(
            f"cannot read the condition of {rule_id!r}: {condition_text!r}"
        )

    # Rule Language 1.2: "then.freeze boolean -- Only on DECLINE rules.  Not
    # said means false."  So the key is present only when the rule says so.
    then: dict[str, Any] = {
        "decision": outcome.decision,
        "reason": outcome.reason,
    }
    if outcome.freeze:
        then["freeze"] = True

    return CompiledRule(
        id=rule_id,
        when=node.to_dict(),
        then=then,
        stop=outcome.stop,
    )


def compile_rule_entry(rule: dict[str, Any]) -> CompiledRule:
    """Compile one JSON rule entry (id, priority, enabled, text)."""
    compiled = compile_rule_text(rule.get("id", ""), rule.get("text", ""))
    compiled.priority = rule.get("priority", 0)
    return compiled


@dataclass
class CompiledRuleset:
    version: str
    default_decision: str
    default_reason: str
    rules: list[CompiledRule]

    def facts_read(self) -> set[str]:
        """Every fact keyword any enabled rule reads."""
        from .conditions import collect_facts

        names: set[str] = set()
        for rule in self.rules:
            names |= collect_facts(rule.when)
        return names

    def ordered_rules(self) -> list[CompiledRule]:
        """Lower priority first; ties broken by id in ascending code-point order."""
        return sorted(self.rules, key=lambda r: (r.priority, r.id))


def compile_ruleset(ruleset: dict[str, Any]) -> CompiledRuleset:
    """Compile a whole ruleset.  Raises CompilationError on any failure."""
    from .ruleset import compile_ruleset as _impl

    return _impl(ruleset)
