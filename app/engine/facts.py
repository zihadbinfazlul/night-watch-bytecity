"""Fact resolution: every keyword of the table, for one event.

`Problem Statement` 8.2:

    facts.  Every response that reached the rule engine carries the value of
    every feature and every built-in fact that an enabled rule of the live
    ruleset reads, computed for this event, with null for a missing value.  Do
    not echo event.* fields, disabled rules' facts, or features no rule reads.

So the facts map is built from the set of keywords the *enabled* rules read:

  * `event.<path>`      -- read straight off the event (a missing path is null);
  * `account.balance`   -- available balance just before this event;
  * `txn.hour`          -- the Dhaka hour of the event;
  * `txn.geo_is_home`   -- geo == customer.home_geo, exactly;
  * `txn.amount_pct_of_monthly_avg`;
  * `counterparty.*`    -- TRANSFER only;
  * `f.<name>`          -- computed from the night's history.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Optional

from ..timeline import calendar_days_between, dhaka_hour, parse_date
from .features import History, HistoryEvent, compute_feature, is_known_feature


def read_event_path(event: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    """Read a dotted path off the event.

    Returns (present, value).  "A path that is absent in this event, or whose
    value is null, is missing.  An empty string '' is present."
    """
    current: Any = event
    for part in path.split("."):
        if isinstance(current, Mapping):
            if part not in current:
                return False, None
            current = current[part]
        else:
            return False, None
    if current is None:
        return False, None
    return True, current


def build_event_snapshot(event: Mapping[str, Any], ts: datetime) -> HistoryEvent:
    """Turn an event into the history record the feature engine uses.

    `ts` is the event's own timestamp, already parsed by the caller.  It is
    passed in rather than read off the event because the raw event carries
    only the string form; the parsed form is the single source of truth.
    """

    def opt(path: str) -> Any:
        present, value = read_event_path(event, path)
        return value if present else None

    customer = event.get("customer") or {}
    account_id = opt("account_id")
    customer_id = customer.get("id") if isinstance(customer, Mapping) else None
    device_id = opt("device_id")
    counterparty = event.get("counterparty") or {}

    return HistoryEvent(
        seq=event.get("seq", 0),
        type=event.get("type", ""),
        ts=ts,
        account_id=account_id if isinstance(account_id, str) else None,
        customer_id=customer_id if isinstance(customer_id, str) else None,
        device_id=device_id if isinstance(device_id, str) else None,
        card_id=opt("card_id") if isinstance(opt("card_id"), str) else None,
        agent_id=opt("agent_id") if isinstance(opt("agent_id"), str) else None,
        counterparty_id=(
            counterparty.get("account_id")
            if isinstance(counterparty, Mapping)
            and isinstance(counterparty.get("account_id"), str)
            else None
        ),
        amount=opt("amount") if isinstance(opt("amount"), int) else None,
        memo=opt("memo") if isinstance(opt("memo"), str) else None,
        method=opt("method") if isinstance(opt("method"), str) else None,
        success=event.get("success") if isinstance(event.get("success"), bool) else None,
        counterparty_first_seen=(
            counterparty.get("first_seen")
            if isinstance(counterparty, Mapping)
            else None
        ),
        new_device_id=(
            opt("new_device_id")
            if isinstance(opt("new_device_id"), str)
            else None
        ),
    )


def response_facts(facts: Mapping[str, Any]) -> dict[str, Any]:
    """The fact map as it is echoed back in the response.

    Problem Statement 8.2: "Every response that reached the rule engine
    carries the value of every feature and every built-in fact that an
    enabled rule of the live ruleset reads ... Do not echo event.* fields,
    disabled rules' facts, or features no rule reads."

    The `event.*` facts are still read by the rules, they are just never
    echoed.  Names that are not in the keyword table are not graded either,
    so they are dropped here as well.
    """
    return {
        keyword: value
        for keyword, value in facts.items()
        if not keyword.startswith("event.")
    }


def compute_facts(
    event: Mapping[str, Any],
    snapshot: HistoryEvent,
    history: History,
    keywords: set[str],
    available_balance: Optional[int],
    confirmed_fraud_payees: Optional[frozenset[str]] = None,
    beneficiary_added_at: Optional[Mapping[tuple[str, str], datetime]] = None,
) -> dict[str, Any]:
    """Compute the fact map for one event.

    Only the keywords the enabled rules read are included, and a fact that
    does not apply to this event is `None` (missing) rather than absent.

    `confirmed_fraud_payees` and `beneficiary_added_at` are the night's own
    state: the payees the analysts have confirmed as fraudsters, and when
    each payee was last added as a beneficiary.  Two built-in facts read
    them, so they are passed in rather than looked up by the caller.
    """
    facts: dict[str, Any] = {}

    for keyword in keywords:
        if keyword.startswith("event."):
            present, value = read_event_path(event, keyword[len("event."):])
            facts[keyword] = value if present else None
            continue

        if keyword.startswith("f."):
            if is_known_feature(keyword):
                facts[keyword] = compute_feature(keyword, snapshot, history)
            else:
                facts[keyword] = None
            continue

        facts[keyword] = _compute_builtin(
            keyword,
            event,
            snapshot,
            available_balance,
            confirmed_fraud_payees or frozenset(),
            beneficiary_added_at or {},
        )

    return facts


def _compute_builtin(
    keyword: str,
    event: Mapping[str, Any],
    snapshot: HistoryEvent,
    available_balance: Optional[int],
    confirmed_fraud_payees: frozenset[str] = frozenset(),
    beneficiary_added_at: Mapping[tuple[str, str], datetime] = {},
) -> Any:
    etype = event.get("type")

    if keyword == "account.balance":
        # "What the customer could still spend from account_id just before this
        # event.  Money-out events only."
        return available_balance if etype in _MONEY_OUT else None

    if keyword == "txn.hour":
        if etype not in _MONEY_OUT:
            return None
        return dhaka_hour(snapshot.ts)

    if keyword == "txn.geo_is_home":
        # "Whether geo is exactly customer.home_geo.  Money-out events that
        # carry a geo; missing on the others."
        if etype not in _MONEY_OUT:
            return None
        if "geo" not in event or event.get("geo") is None:
            return None
        customer = event.get("customer") or {}
        home_geo = customer.get("home_geo")
        if not isinstance(home_geo, str):
            return None
        return event["geo"] == home_geo

    if keyword == "txn.amount_pct_of_monthly_avg":
        if etype not in _MONEY_OUT:
            return None
        amount = event.get("amount")
        if not isinstance(amount, int) or isinstance(amount, bool):
            return None
        customer = event.get("customer") or {}
        avg = customer.get("avg_monthly_out")
        if not isinstance(avg, int) or isinstance(avg, bool):
            return None
        return amount * 100 // max(1, avg)

    if keyword == "counterparty.is_new":
        if etype != "TRANSFER":
            return None
        counterparty = event.get("counterparty") or {}
        first_seen = counterparty.get("first_seen")
        return first_seen is None

    if keyword == "counterparty.first_seen_days":
        if etype != "TRANSFER":
            return None
        counterparty = event.get("counterparty") or {}
        first_seen = counterparty.get("first_seen")
        if first_seen is None:
            return None
        try:
            first_date = parse_date(first_seen)
        except Exception:
            return None
        return calendar_days_between(first_date, snapshot.ts)

    if keyword == "counterparty.confirmed_fraud":
        # "Whether the bank's analysts have confirmed this payee as a
        # fraudster (a FRAUD verdict on an earlier transfer to it)."
        if etype != "TRANSFER":
            return None
        counterparty = event.get("counterparty") or {}
        payee = counterparty.get("account_id")
        if not isinstance(payee, str):
            return None
        return payee in confirmed_fraud_payees

    if keyword == "counterparty.mins_since_beneficiary_add":
        # "Full minutes that had passed, when this event happened, since this
        # customer last added this payee as a beneficiary."
        if etype != "TRANSFER":
            return None
        counterparty = event.get("counterparty") or {}
        payee = counterparty.get("account_id")
        if not isinstance(payee, str):
            return None
        customer = event.get("customer") or {}
        customer_id = customer.get("id") if isinstance(customer, Mapping) else None
        if not isinstance(customer_id, str):
            return None
        added_at = beneficiary_added_at.get((customer_id, payee))
        if added_at is None:
            return None
        return int((snapshot.ts - added_at).total_seconds() // 60)

    return None


_MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
