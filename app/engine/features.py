"""Feature engine: every `f.*` keyword of the Rule Language keyword table.

Each feature is defined by (Rule Language 1.6):

  * what is counted or measured, and which event types count;
  * the filter, if any, and the key shared with the current event;
  * the window in minutes, and whether the current event counts;
  * the value when nothing counts.

Two kinds of feature exist:

  * window features  -- counts / sums / maxima over a time window;
  * "since" features -- whole minutes since the latest earlier matching event.

A `f.<name>` keyword is only meaningful when its window (for the `{N}` family)
or its event types are defined by the table.  A rule that mentions something the
table does not define reads a missing fact (Rule Language 1.6, item 5), so we
never invent one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Iterable, Optional

from ..timeline import minutes_between

# --------------------------------------------------------------------------
# The window families the table defines (with their allowed N).
# --------------------------------------------------------------------------

OUT_COUNT_WINDOWS = (10, 15, 20, 25, 30)
OUT_SUM_WINDOWS = (15, 30, 60, 90)
FAILED_LOGIN_WINDOWS = (20, 30, 45, 60)

# The four "outgoing payment" kinds.  The desk always names all four.
OUT_KINDS = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


@dataclass(frozen=True)
class WindowSpec:
    """A generic window feature: count / sum / max over earlier events."""

    name: str
    kinds: frozenset[str]
    key: str  # which field of the current event the history must match
    minutes: int
    aggregate: str  # "count" | "sum" | "max" | "distinct"
    include_current: bool = False
    distinct_field: str = ""
    amount_filter: Optional[tuple[str, str, Any]] = None
    success_is: Optional[bool] = None
    new_counterparty_only: bool = False


@dataclass(frozen=True)
class SinceSpec:
    """A "whole minutes since the latest earlier matching event" feature."""

    name: str
    kinds: frozenset[str]
    key: str
    value_field: str = ""
    success_is: Optional[bool] = None


@dataclass(frozen=True)
class LatestValueSpec:
    """The field of the latest earlier matching event (f.last_memo etc.)."""

    name: str
    kinds: frozenset[str]
    key: str
    value_field: str


@dataclass(frozen=True)
class StaticSpec:
    """A feature whose value does not depend on history (f.new_device uses it)."""

    name: str


# --------------------------------------------------------------------------
# The full feature table.
# --------------------------------------------------------------------------

def _specs() -> dict[str, Any]:
    table: dict[str, Any] = {}

    def add(spec: Any) -> None:
        table[spec.name] = spec

    # --- f.agents_90m : distinct event.agent_id among earlier MFS cash-outs
    add(WindowSpec("f.agents_90m", frozenset({"MFS_CASHOUT"}), "account_id", 90,
                  "distinct", include_current=True, distinct_field="agent_id"))

    # --- f.bills_20m : earlier bill payments of the same account
    add(WindowSpec("f.bills_20m", frozenset({"BILL_PAY"}), "account_id", 20, "count"))

    # --- card features, keyed on card_id
    add(WindowSpec("f.card_30m", frozenset({"CARD_TXN"}), "card_id", 30, "count"))
    add(WindowSpec("f.card_cnt_5m", frozenset({"CARD_TXN"}), "card_id", 5, "count"))
    add(WindowSpec("f.card_count_10m", frozenset({"CARD_TXN"}), "card_id", 10, "count"))
    add(WindowSpec("f.card_txn_15m", frozenset({"CARD_TXN"}), "card_id", 15, "count"))
    add(WindowSpec("f.card_max_120m", frozenset({"CARD_TXN"}), "card_id", 120, "max",
                   include_current=True))
    add(WindowSpec("f.card_max_30m", frozenset({"CARD_TXN"}), "card_id", 30, "max"))
    add(WindowSpec("f.small_card_10m", frozenset({"CARD_TXN"}), "card_id", 10, "count",
                   amount_filter=("lte", 100)))

    # --- MFS cash-out features
    add(WindowSpec("f.cash_count_60m", frozenset({"MFS_CASHOUT"}), "customer_id", 60, "count"))
    add(WindowSpec("f.cash_max_45m", frozenset({"MFS_CASHOUT"}), "account_id", 45, "max"))
    add(WindowSpec("f.cashouts_10m", frozenset({"MFS_CASHOUT"}), "account_id", 10, "count"))

    # --- counterparty (payee) features, keyed on counterparty.account_id
    add(WindowSpec("f.cp_senders_30m", frozenset({"TRANSFER"}), "counterparty_id", 30,
                   "distinct", include_current=True, distinct_field="account_id"))
    add(WindowSpec("f.payers_60m", frozenset({"TRANSFER"}), "counterparty_id", 60,
                   "distinct", distinct_field="account_id"))
    add(WindowSpec("f.senders_15m", frozenset({"TRANSFER"}), "counterparty_id", 15,
                   "distinct", include_current=True, distinct_field="account_id"))
    add(WindowSpec("f.senders_to_cp_60m", frozenset({"TRANSFER"}), "counterparty_id", 60,
                   "distinct", include_current=True, distinct_field="account_id"))

    # --- customer features
    add(WindowSpec("f.cust_amt_60m", frozenset({"TRANSFER", "LOGIN"}), "customer_id", 60, "sum"))
    add(WindowSpec("f.dev_people_60m", frozenset({"LOGIN", "TRANSFER"}), "device_id", 60,
                   "distinct", distinct_field="customer_id"))
    add(WindowSpec("f.devices_60m", frozenset({"LOGIN"}), "customer_id", 60,
                   "distinct", distinct_field="device_id"))
    add(WindowSpec("f.failed_25m", frozenset({"LOGIN"}), "customer_id", 25, "count",
                   success_is=False))
    add(WindowSpec("f.dev_fail_30m", frozenset({"LOGIN"}), "device_id", 30, "count",
                   success_is=False))
    add(WindowSpec("f.dev_big_60m", frozenset({"TRANSFER", "MFS_CASHOUT"}), "device_id", 60,
                   "count", amount_filter=("gte", 10000)))
    add(WindowSpec("f.out_cnt_60m", OUT_KINDS, "account_id", 60, "count"))
    add(WindowSpec("f.out_new_sum_90m", frozenset({"TRANSFER"}), "account_id", 90, "sum",
                   new_counterparty_only=True))
    add(WindowSpec("f.out_sum_30m_inc", OUT_KINDS, "account_id", 30, "sum",
                   include_current=True))

    for window in OUT_COUNT_WINDOWS:
        add(WindowSpec(f"f.out_count_{window}m", OUT_KINDS, "account_id", window, "count"))
    for window in OUT_SUM_WINDOWS:
        add(WindowSpec(f"f.out_sum_{window}m", OUT_KINDS, "account_id", window, "sum"))
    for window in FAILED_LOGIN_WINDOWS:
        add(WindowSpec(f"f.failed_logins_{window}m", frozenset({"LOGIN"}), "customer_id",
                       window, "count", success_is=False))

    # --- "since" features
    add(SinceSpec("f.mins_since_device_change", frozenset({"DEVICE_CHANGE"}), "customer_id"))
    add(SinceSpec("f.mins_since_sim_swap", frozenset({"SIM_SWAP"}), "customer_id"))
    add(SinceSpec("f.mins_since_reset", frozenset({"PASSWORD_RESET"}), "customer_id"))
    add(SinceSpec("f.mins_since_out", OUT_KINDS, "account_id"))
    add(SinceSpec("f.mins_since_fail", frozenset({"LOGIN"}), "customer_id",
                  success_is=False))
    add(SinceSpec("f.mins_since_login", frozenset({"LOGIN"}), "customer_id",
                  success_is=True))

    # --- latest-value features
    add(LatestValueSpec("f.last_memo", frozenset({"TRANSFER"}), "account_id", "memo"))
    add(LatestValueSpec("f.last_out_memo", OUT_KINDS, "account_id", "memo"))
    add(LatestValueSpec("f.last_reset_method", frozenset({"PASSWORD_RESET"}), "customer_id",
                        "method"))
    # "f.new_device -- The event.new_device_id of the latest earlier event
    # among the device changes (DEVICE_CHANGE) of the same customer
    # (customer.id).  Missing if there is none, or if that event has no
    # event.new_device_id."
    add(LatestValueSpec("f.new_device", frozenset({"DEVICE_CHANGE"}), "customer_id",
                        "new_device_id"))

    # --- f.tr_max_60m : largest earlier transfer amount of the account
    add(WindowSpec("f.tr_max_60m", frozenset({"TRANSFER"}), "account_id", 60, "max"))

    return table


FEATURES = _specs()


def is_known_feature(name: str) -> bool:
    return name in FEATURES


# --------------------------------------------------------------------------
# History access
# --------------------------------------------------------------------------


@dataclass
class HistoryEvent:
    """A processed event of the night, kept in seq order."""

    seq: int
    type: str
    ts: datetime
    account_id: Optional[str]
    customer_id: Optional[str]
    device_id: Optional[str]
    card_id: Optional[str]
    agent_id: Optional[str]
    counterparty_id: Optional[str]
    amount: Optional[int]
    memo: Optional[str]
    method: Optional[str]
    success: Optional[bool]
    counterparty_first_seen: Any = None
    # The device the customer moved to, for DEVICE_CHANGE events.  The
    # keyword table's f.new_device reads it from the latest earlier device
    # change of the same customer.
    new_device_id: Optional[str] = None


class History:
    """The night's processed events, in seq order (Rule Language 1.6, item 1)."""

    def __init__(self) -> None:
        self.events: list[HistoryEvent] = []

    def append(self, event: HistoryEvent) -> None:
        self.events.append(event)

    def __len__(self) -> int:
        return len(self.events)


def _key_value(spec: Any, current: HistoryEvent) -> Any:
    if spec.key == "account_id":
        return current.account_id
    if spec.key == "customer_id":
        return current.customer_id
    if spec.key == "device_id":
        return current.device_id
    if spec.key == "card_id":
        return current.card_id
    if spec.key == "counterparty_id":
        return current.counterparty_id
    raise KeyError(spec.key)


def _field_value(event: HistoryEvent, field: str) -> Any:
    return getattr(event, field, None)


def _matches(predicate: Optional[bool], event: HistoryEvent) -> bool:
    """`predicate_success` restricts to logins whose success flag equals it."""
    if predicate is None:
        return True
    return event.success is predicate


def _amount_passes(spec: Any, event: HistoryEvent) -> bool:
    rule = getattr(spec, "amount_filter", None)
    if rule is None:
        return True
    if event.amount is None:
        return False
    op, value = rule
    if op == "gte":
        return event.amount >= value
    if op == "lte":
        return event.amount <= value
    if op == "gt":
        return event.amount > value
    if op == "lt":
        return event.amount < value
    return True


def _new_counterparty_only(spec: Any, event: HistoryEvent) -> bool:
    if not getattr(spec, "new_counterparty_only", False):
        return True
    return event.counterparty_first_seen is None


def compute_feature(name: str, current: HistoryEvent, history: History) -> Any:
    """Compute one feature for the current event.

    Returns the feature value, or `None` when the fact is *missing* (the table
    says a fact that does not apply is missing, Rule Language 1.4).
    """
    spec = FEATURES.get(name)
    if spec is None:
        return None

    current_key = _key_value(spec, current)
    if current_key is None:
        # "If the current event has no value there, the feature is missing."
        return None

    if isinstance(spec, SinceSpec):
        return _compute_since(spec, current, history, current_key)
    if isinstance(spec, LatestValueSpec):
        return _compute_latest_value(spec, current, history, current_key)
    return _compute_window(spec, current, history, current_key)


def _compute_since(spec: SinceSpec, current: HistoryEvent, history: History,
                   current_key: Any) -> Optional[int]:
    latest: Optional[datetime] = None
    for event in history.events:
        if event.type not in spec.kinds:
            continue
        if _key_value(spec, event) != current_key:
            continue
        if spec.success_is is not None and event.success is not spec.success_is:
            continue
        if latest is None or event.ts > latest:
            latest = event.ts
    if latest is None:
        return None
    return minutes_between(latest, current.ts)


def _compute_latest_value(spec: LatestValueSpec, current: HistoryEvent,
                           history: History, current_key: Any) -> Any:
    latest: Optional[HistoryEvent] = None
    for event in history.events:
        if event.type not in spec.kinds:
            continue
        if _key_value(spec, event) != current_key:
            continue
        if latest is None or event.ts > latest.ts:
            latest = event
    if latest is None:
        return None
    value = _field_value(latest, spec.value_field)
    return value


def _compute_window(spec: Any, current: HistoryEvent, history: History,
                    current_key: Any) -> Any:
    window_start = current.ts.timestamp() - spec.minutes * 60
    candidates: list[HistoryEvent] = []

    for event in history.events:
        if event.type not in spec.kinds:
            continue
        if _key_value(spec, event) != current_key:
            continue
        if not _matches(getattr(spec, "success_is", None), event):
            continue
        if not _amount_passes(spec, event):
            continue
        if not _new_counterparty_only(spec, event):
            continue
        # "In the W minutes before this event (both ends of the window included)"
        # means its ts lies in [t-W, t].
        if not (window_start <= event.ts.timestamp() <= current.ts.timestamp()):
            continue
        candidates.append(event)

    if spec.include_current and current.type in spec.kinds:
        # The current event counts if it qualifies.
        if _key_value(spec, current) == current_key:
            if _matches(getattr(spec, "success_is", None), current):
                if _amount_passes(spec, current):
                    if _new_counterparty_only(spec, current):
                        if (window_start <= current.ts.timestamp()
                                <= current.ts.timestamp()):
                            candidates.append(current)

    if spec.aggregate == "count":
        return len(candidates)

    if spec.aggregate == "distinct":
        values = set()
        for event in candidates:
            raw = _field_value(event, spec.distinct_field)
            # "values of different types differ"
            values.add((type(raw).__name__, raw))
        return len(values)

    if spec.aggregate == "sum":
        total = 0
        for event in candidates:
            if event.amount is None:
                continue  # "events without event.amount are skipped"
            total += event.amount
        return total

    if spec.aggregate == "max":
        amounts = [e.amount for e in candidates if e.amount is not None]
        if not amounts:
            return None  # "Missing if none"
        return max(amounts)

    raise AssertionError(f"unknown aggregate {spec.aggregate!r}")
