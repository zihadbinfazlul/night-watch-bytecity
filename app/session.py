"""Per-night state: accounts, balances, freezes, holds, history, ledger.

One `Session` is one simulated night.  Nothing carries over between nights
(Problem Statement 2).  Every session is independent, so a night never sees
another night's state.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from .engine.features import History, HistoryEvent
from .timeline import dhaka_hour


@dataclass
class Account:
    account_id: str
    customer_id: str
    balance: int  # the available balance
    frozen: bool = False


@dataclass
class Hold:
    """A reserved amount awaiting an analyst verdict."""

    seq: int
    account_id: str
    amount: int
    event_type: str
    hour: int  # the Dhaka hour the held event happened in
    resolved: bool = False
    # For an INTERNAL transfer, the receiving account that gets credited if
    # the analyst says LEGIT.
    credit_account_id: Optional[str] = None
    counterparty_id: Optional[str] = None


@dataclass
class StoredResponse:
    """The response we gave for a seq, kept so duplicates can repeat it."""

    status: int
    body: dict[str, Any]
    payload_fingerprint: str


@dataclass
class Session:
    """All the state of one night."""

    session_id: str
    config: dict[str, Any] = field(default_factory=dict)
    accounts: dict[str, Account] = field(default_factory=dict)
    account_order: list[str] = field(default_factory=list)
    history: History = field(default_factory=History)
    responses: dict[int, StoredResponse] = field(default_factory=dict)
    holds: dict[int, Hold] = field(default_factory=dict)
    hold_capacity_per_hour: int = 0
    gap_timeout_ms: int = 1500
    night_start: Optional[datetime] = None
    night_end: Optional[datetime] = None
    ruleset: Any = None  # CompiledRuleset or None after a failed compile
    ruleset_version: str = ""
    default_decision: str = "APPROVE"
    default_reason: str = "NONE"
    rules_compiled: bool = True

    # --- out-of-order bookkeeping
    next_expected_seq: int = 1
    pending: dict[int, Any] = field(default_factory=dict)
    given_up: set[int] = field(default_factory=set)

    # --- night state
    confirmed_fraud_payees: set[str] = field(default_factory=set)
    beneficiary_added_at: dict[tuple[str, str], datetime] = field(default_factory=dict)
    hold_usage: dict[int, int] = field(default_factory=dict)

    lock: threading.RLock = field(default_factory=threading.RLock)

    # ------------------------------------------------------------------
    def apply_config(self, config: dict[str, Any]) -> None:
        self.config = config
        self.hold_capacity_per_hour = config.get("hold_capacity_per_hour", 0)
        self.gap_timeout_ms = config.get("gap_timeout_ms", 1500)
        from .timeline import parse_timestamp

        try:
            self.night_start = parse_timestamp(config["night_start"])
            self.night_end = parse_timestamp(config["night_end"])
        except Exception:
            self.night_start = None
            self.night_end = None

        self.accounts.clear()
        self.account_order.clear()
        for entry in config.get("accounts") or []:
            account = Account(
                account_id=entry["account_id"],
                customer_id=entry["customer_id"],
                balance=entry["balance"],
            )
            self.accounts[account.account_id] = account
            self.account_order.append(account.account_id)

    def account(self, account_id: str) -> Optional[Account]:
        return self.accounts.get(account_id)

    def balance_of(self, account_id: str) -> int:
        account = self.accounts.get(account_id)
        return account.balance if account else 0

    # ------------------------------------------------------------------
    def hour_of(self, stamp: datetime) -> int:
        return dhaka_hour(stamp)

    def take_hold_capacity(self, hour: int) -> bool:
        """Consume one hold slot for the given hour, if any is left."""
        used = self.hold_usage.get(hour, 0)
        if used >= self.hold_capacity_per_hour:
            return False
        self.hold_usage[hour] = used + 1
        return True

    def hold_capacity_left(self, hour: int) -> bool:
        return self.hold_usage.get(hour, 0) < self.hold_capacity_per_hour

    # ------------------------------------------------------------------
    def record_history(self, snapshot: HistoryEvent) -> None:
        self.history.append(snapshot)

    def history_lookup(self, seq: int) -> Optional[HistoryEvent]:
        """The processed event with this seq, if we have one."""
        for event in self.history.events:
            if event.seq == seq:
                return event
        return None

    def processed_seqs(self) -> set[int]:
        return {event.seq for event in self.history.events}
