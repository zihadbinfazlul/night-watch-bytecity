"""Structural matching of the desk's wording to a feature keyword.

Rule Language 1.7 says the wording is free and changes from rule to rule, so
matching a fixed list of phrases is not enough.  Instead we read the *parts* of
the phrase the desk used and rebuild the keyword from them:

  * what is counted   -- "outgoing payments", "failed logins", "card payments";
  * the scope         -- "the same account", "the same card", "the same customer",
                         "the same device", "the same payee";
  * the window        -- "in the 10 minutes before this one", "in the last 45
                         minutes";
  * the shape         -- a count, a sum, a maximum, a number of distinct
                         values, or "minutes since".

A feature is only recognised when the parts the table defines are all present:
the window must be one the table defines for that feature, and the event kinds
must be the ones the table names.  A phrase that mentions something the table
does not define stays unknown, so the rule reads a missing fact
(Rule Language 1.6, item 5).
"""

from __future__ import annotations

import re
from typing import Optional

# --------------------------------------------------------------------------
# What is counted
# --------------------------------------------------------------------------

# Each entry: (canonical kind tokens, surface forms).  A phrase matches an
# entry when one of its surface forms appears.
COUNT_KINDS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("outgoing",), (
        "outgoing payments", "outgoing payment",
        "outgoing transactions", "outgoing transaction",
        "money sent out", "payments sent out",
    )),
    (("transfer", "mfs_cashout", "card_txn", "bill_pay"), (
        "outgoing payments", "outgoing payment",
    )),
    (("card_txn",), (
        "card payments", "card payment", "card transactions",
        "payments with the card", "payments made with the card",
    )),
    (("bill_pay",), (
        "bill payments", "bill payment", "bills paid", "bills",
    )),
    (("mfs_cashout",), (
        "mfs cash-outs", "mfs cash out", "mfs cashouts", "mfs cash-out",
        "cash-outs", "cash outs", "cashouts", "cash-out",
    )),
    (("transfer",), (
        "transfers", "transfer",
    )),
    (("login",), (
        "logins", "login attempts", "login",
    )),
    (("failed_login",), (
        "failed logins", "failed login attempts", "failed logins attempts",
        "unsuccessful logins", "failed attempts to log in",
        "failed to log in", "times it failed to log in",
        "failed to sign in", "unsuccessful login attempts",
    )),
    (("sim_swap",), ("sim swaps", "sim swap")),
    (("device_change",), ("device changes", "device change")),
    (("password_reset",), ("password resets", "password reset")),
    (("beneficiary_add",), ("beneficiary adds", "beneficiary add")),
    # --- The desk counts distinct values of a field, and says so by naming
    # the field ("the number of different senders to the same payee").
    (("transfer",), (
        "transfers", "transfer",
    )),
    # "senders" and "payers" name two different features of the table:
    # f.senders_to_cp_60m counts the current event, f.payers_60m does not.
    (("transfer", "inclusive_senders"), (
        "senders to the same payee", "senders to that payee",
        "different senders", "senders of the same payee",
    )),
    (("transfer", "exclusive_payers"), (
        "payers of the same payee", "different payers", "payers",
    )),
    (("mfs_cashout",), (
        "different mfs agents", "different agents",
        "agents used on the same account",
    )),
    (("login",), (
        "different people who used the same device",
        "different customers on the same device",
        "different people on the same device",
        "different devices the customer logged in from",
        "different devices the customer used to log in",
    )),
)

# "different people who used the same device" counts logins *and* transfers,
# because the table's f.dev_people_60m covers both.
MULTI_KIND_PHRASES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("transfer", "login"), (
        "transfers or logins", "logins or transfers",
        "transfers and logins", "logins and transfers",
        "different people who used the same device",
        "different customers on the same device",
        "different people on the same device",
        "people who used the same device",
        "customers on the same device",
    )),
    (("transfer", "mfs_cashout"), (
        "transfers or cash-outs", "cash-outs or transfers",
        "transfers or mfs cash-outs", "mfs cash-outs or transfers",
        "transfers and cash-outs", "cash-outs and transfers",
    )),
    (("transfer", "card_txn"), (
        "transfers or card payments", "card payments or transfers",
    )),
    (("transfer", "bill_pay"), (
        "transfers or bill payments", "bill payments or transfers",
    )),
)

# --------------------------------------------------------------------------
# The scope
# --------------------------------------------------------------------------

SCOPES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("account_id", (
        "the same account", "from the same account", "of the same account",
        "on the same account", "the account", "the same account id",
        "this account", "the sending account",
    )),
    ("customer_id", (
        "the same customer", "by the same customer", "of the same customer",
        "from the same customer", "the customer",
    )),
    ("device_id", (
        "the same device", "on the same device", "of the same device",
        "from the same device", "the device",
    )),
    ("card_id", (
        "the same card", "on the same card", "of the same card",
        "with the same card", "the card",
    )),
    ("counterparty_id", (
        "the same payee", "to the same payee", "of the same payee",
        "the same receiver", "the payee",
    )),
)

# --------------------------------------------------------------------------
# The shape of the feature
# --------------------------------------------------------------------------

# ("count" | "sum" | "max" | "distinct" | "minutes_since", surface forms)
SHAPES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("distinct", (
        "the number of different", "the number of distinct",
        "how many different", "the count of different",
        "the number of unique", "different",
    )),
    ("sum", (
        "the total amount", "the sum of the amounts", "the sum of",
        "how much was sent", "the total", "the amount altogether",
    )),
    ("max", (
        "the largest", "the biggest", "the maximum", "the highest",
    )),
    ("minutes_since", (
        "minutes since", "how many minutes since", "the whole minutes since",
    )),
    ("count", (
        "the number of", "the count of", "how many",
        # The desk also says "has already sent 1 or more outgoing payments",
        # which counts outgoing payments.
        "or more outgoing", "or more transfer", "or more card",
        "or more bill", "or more cash-out", "or more cash out",
        "or more login", "or more failed login",
    )),
)

# A shape may also be implied by the counting verb the desk used.
_COUNT_VERBS = (
    "has already sent", "has sent", "sent", "made", "paid", "performed",
    "failed", "attempted", "tried",
)

# The window: "in the 10 minutes before this one", "in the last 45 minutes".
_WINDOW_RE = re.compile(
    r"\b(?:in|within|during)\s+(?:the\s+)?(?:last|past|previous)?\s*"
    r"(\d+)\s*(?:minutes?|mins?)\b"
)
_WINDOW_ALT_RE = re.compile(
    r"\b(\d+)\s*(?:minutes?|mins?)\s+(?:before|prior to|ahead of)\b"
)

# "in the last N days" -- not a window the table defines.
_DAYS_RE = re.compile(r"\b\d+\s*days?\b")


def _find_window(text: str) -> Optional[int]:
    match = _WINDOW_RE.search(text)
    if match:
        return int(match.group(1))
    match = _WINDOW_ALT_RE.search(text)
    if match:
        return int(match.group(1))
    return None


def _find_scope(text: str) -> Optional[str]:
    best: Optional[tuple[int, str]] = None
    for scope, forms in SCOPES:
        for form in forms:
            idx = text.find(form)
            if idx < 0:
                continue
            if best is None or len(form) > best[0]:
                best = (len(form), scope)
    return best[1] if best else None


def _find_shape(text: str) -> Optional[str]:
    best: Optional[tuple[int, str]] = None
    for shape, forms in SHAPES:
        for form in forms:
            idx = text.find(form)
            if idx < 0:
                continue
            if best is None or len(form) > best[0]:
                best = (len(form), shape)
    if best is not None:
        return best[1]
    # No explicit shape word: a counting verb with a plain event kind means
    # the desk is counting those events.
    for verb in _COUNT_VERBS:
        if verb in text:
            return "count"
    return None


def _find_kinds(text: str) -> Optional[tuple[str, ...]]:
    # A pair of kinds named together wins over a single kind.
    for kinds, forms in MULTI_KIND_PHRASES:
        for form in forms:
            if form in text:
                return kinds

    best: Optional[tuple[int, tuple[str, ...]]] = None
    for kinds, forms in COUNT_KINDS:
        for form in forms:
            idx = text.find(form)
            if idx < 0:
                continue
            if best is None or len(form) > best[0]:
                best = (len(form), kinds)
    return best[1] if best else None


# The desk says which value is counted: a distinct count ("different
# senders"), a sum ("the total amount"), a maximum ("the largest").
# These markers let us tell two features of the same table apart.

# "including this one" / "counting this one" -- the current event counts too.
_INCLUDE_CURRENT_MARKERS = (
    "including this one", "including this transfer", "counting this one",
    "this one included", "including the current one",
)

# "of at most 100 taka" / "of at least 10000 taka" -- an amount filter.
_AMOUNT_FILTER_RE = re.compile(
    r"\bof\s+(at most|no more than|less than|at least|more than)\s+(-?\d+)"
)

# "successful" / "failed" -- which logins count.
_SUCCESS_MARKERS = ("successful", "succeeded", "that worked", "which worked")
_FAILURE_MARKERS = ("failed", "unsuccessful", "that did not work")


def _mentions_include_current(text: str) -> bool:
    return any(marker in text for marker in _INCLUDE_CURRENT_MARKERS)


def _mentions_failure(text: str) -> bool:
    return any(marker in text for marker in _FAILURE_MARKERS)


def _mentions_success(text: str) -> bool:
    if _mentions_failure(text):
        return False
    return any(marker in text for marker in _SUCCESS_MARKERS)


def _amount_filter(text: str) -> Optional[tuple[str, int]]:
    """Read an amount filter the desk stated, e.g. "of at most 100 taka"."""
    match = _AMOUNT_FILTER_RE.search(text)
    if not match:
        return None
    words, number = match.group(1), int(match.group(2))
    if words in ("at most", "no more than"):
        return ("lte", number)
    if words == "less than":
        return ("lt", number)
    if words == "at least":
        return ("gte", number)
    return ("gt", number)


def match_feature(text: str, table) -> Optional[str]:
    """Rebuild a feature keyword from the parts of a spoken phrase.

    `table` maps a keyword to its WindowSpec / SinceSpec / LatestValueSpec, so
    we can check that the window and the event kinds are the ones the table
    defines for that keyword.
    """
    from .features import FEATURES, LatestValueSpec, SinceSpec, WindowSpec

    window = _find_window(text)
    scope = _find_scope(text)
    shape = _find_shape(text)
    kinds = _find_kinds(text)

    if shape is None or kinds is None:
        return None

    # The desk's token for "a login that failed" is not a distinct event kind
    # in the table: it is a LOGIN with the filter success == false.  The table
    # spells that filter as `success_is=False` on the feature.
    only_failed = kinds == ("failed_login",)

    # Some tokens only pick between two features of the same table; they are
    # not event kinds and must not reach the kind comparison.
    markers = frozenset(
        token for token in kinds if token in _KIND_MARKERS
    )
    kind_tokens = tuple(t for t in kinds if t not in _KIND_MARKERS)

    if kind_tokens == (_OUTGOING_TOKEN,):
        event_kinds = _OUTGOING_KINDS
    elif only_failed:
        event_kinds = frozenset({"LOGIN"})
    else:
        event_kinds = frozenset(
            _TOKEN_TO_EVENT_TYPE.get(token, token) for token in kind_tokens
        )

    candidates: list[str] = []
    for keyword, spec in FEATURES.items():
        if isinstance(spec, WindowSpec):
            if window is None or spec.minutes != window:
                continue
            if spec.aggregate != shape:
                continue
            if not _kinds_compatible(spec.kinds, event_kinds):
                continue
            if only_failed and getattr(spec, "success_is", None) is not False:
                continue
            if scope is not None and spec.key != scope:
                continue
            # The desk says "including this one" only when it needs to tell
            # two near-identical features apart.  When the phrase is silent,
            # the flag is whatever the table says.
            if _mentions_include_current(text) and not spec.include_current:
                continue
            # "senders" and "payers" name the two 60-minute payee features:
            # f.senders_to_cp_60m counts the current event, f.payers_60m does
            # not.
            if "inclusive_senders" in markers and not spec.include_current:
                continue
            if "exclusive_payers" in markers and spec.include_current:
                continue
            # The desk may say which logins count.
            if _mentions_failure(text) and getattr(spec, "success_is", None) is not False:
                continue
            if _mentions_success(text) and getattr(spec, "success_is", None) is not True:
                continue
            # The desk may state an amount filter.
            spoken_filter = _amount_filter(text)
            if spoken_filter is not None:
                if getattr(spec, "amount_filter", None) != spoken_filter:
                    continue
            candidates.append(keyword)
        elif isinstance(spec, SinceSpec):
            if shape != "minutes_since":
                continue
            if not _kinds_compatible(spec.kinds, event_kinds):
                continue
            if only_failed and getattr(spec, "success_is", None) is not False:
                continue
            if scope is not None and spec.key != scope:
                continue
            if _mentions_failure(text) and getattr(spec, "success_is", None) is not False:
                continue
            if _mentions_success(text) and getattr(spec, "success_is", None) is not True:
                continue
            candidates.append(keyword)

    if not candidates:
        return None

    # Two table entries can differ only in whether the current event counts
    # (f.payers_60m against f.senders_to_cp_60m, f.out_sum_30m against
    # f.out_sum_30m_inc).  The desk says "including this one" for the
    # inclusive one; when the phrase is silent, the plain reading of "in the
    # N minutes before this one" excludes the current event, so prefer the
    # exclusive feature.
    if not _mentions_include_current(text):
        exclusive = [
            k for k in candidates
            if not getattr(FEATURES[k], "include_current", False)
        ]
        if exclusive:
            candidates = exclusive

    # Prefer the most specific (the one whose table entry is narrowest).
    candidates.sort(key=lambda k: len(FEATURES[k].kinds))
    return candidates[0]


# The "outgoing payments" phrase covers four kinds at once; a phrase that
# names one kind must not satisfy a four-kind feature.
_OUTGOING_KINDS = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})

# The token that stands for all four outgoing kinds at once.
_OUTGOING_TOKEN = "outgoing"

# Tokens that only pick between two features of the same table; they are not
# event kinds.
_KIND_MARKERS = frozenset({"inclusive_senders", "exclusive_payers"})

# The matcher's tokens and the event types the keyword table uses.
_TOKEN_TO_EVENT_TYPE = {
    "login": "LOGIN",
    "failed_login": "LOGIN",
    "transfer": "TRANSFER",
    "mfs_cashout": "MFS_CASHOUT",
    "card_txn": "CARD_TXN",
    "bill_pay": "BILL_PAY",
    "sim_swap": "SIM_SWAP",
    "device_change": "DEVICE_CHANGE",
    "password_reset": "PASSWORD_RESET",
    "beneficiary_add": "BENEFICIARY_ADD",
}


def _kinds_compatible(spec_kinds, spoken_kinds) -> bool:
    spec = frozenset(spec_kinds)
    spoken = frozenset(spoken_kinds)
    if spoken == spec:
        return True
    # "outgoing payments" stands for all four kinds.
    if _OUTGOING_TOKEN in spoken:
        return spec == _OUTGOING_KINDS
    # A single kind may be spoken for a wider spec only if the spec is the
    # four-kind outgoing set and the single kind is in it.
    if spec == _OUTGOING_KINDS and len(spoken) == 1 and spoken <= spec:
        return True
    return False
