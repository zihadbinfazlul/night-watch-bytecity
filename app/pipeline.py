"""The decision pipeline of Problem Statement 10.2, and the night's mechanics.

Every valid, new money event goes through these steps in this order.  The first
step that produces a response ends the pipeline, except that steps 5-7 always
follow step 4.

    1. Money coming in.  Credit the amount; respond APPROVE with ["NONE"].
    2. Frozen account.  DECLINE with ["ACCOUNT_FROZEN"].
    3. Funds.  DECLINE with ["INSUFFICIENT_FUNDS"].
    4. Rule engine.  Evaluate the live ruleset.
    5. Hold capacity.  HOLD -> APPROVE with ["HOLD_CAPACITY_EXCEEDED"].
    6. Freeze.  DECLINE + a matched DECLINE rule with freeze -> FREEZE action.
    7. Apply and store.  Apply the money effect, set balance_after, store the
       response under its seq.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Optional

from .constants import MONEY_IN_TYPES, MONEY_OUT_TYPES
from .engine.evaluator import evaluate_ruleset, facts_read_by
from .engine.facts import compute_facts, response_facts
from .session import Hold, Session


def ack_body() -> dict[str, Any]:
    """The correct response for every non-money event (Problem Statement 8.2)."""
    return {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


def _explanation(decision: str, reason: str, matched: list[str],
                  facts: Mapping[str, Any]) -> str:
    """A human-readable explanation.  Not scored, but required on money events."""
    if matched:
        head = f"{decision} by {', '.join(matched)} ({reason})"
    else:
        head = f"{decision} ({reason})"
    if facts:
        parts = ", ".join(f"{name}={_render(value)}" for name, value in facts.items())
        if parts:
            return f"{head}; facts: {parts}."
    return head + "."


def _render(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    return str(value)


class PipelineResult:
    """The outcome of running one event through the pipeline."""

    def __init__(self, status: int, body: dict[str, Any]) -> None:
        self.status = status
        self.body = body


def run_money_event(
    session: Session,
    event: Mapping[str, Any],
    snapshot,
    available_balance: int,
) -> PipelineResult:
    """Steps 1-7 of Problem Statement 10.2 for a money-out event."""
    account_id = event["account_id"]
    amount = event["amount"]
    etype = event["type"]

    # --- Step 2: frozen account -------------------------------------
    account = session.account(account_id)
    if account is not None and account.frozen:
        return PipelineResult(200, {
            "decision": "DECLINE",
            "reason_codes": ["ACCOUNT_FROZEN"],
            "matched_rules": [],
            "actions": [],
            "balance_after": account.balance,
            "facts": {},
            "explanation": "DECLINE (ACCOUNT_FROZEN).",
        })

    # --- Step 3: funds ------------------------------------------------
    if available_balance < amount:
        return PipelineResult(200, {
            "decision": "DECLINE",
            "reason_codes": ["INSUFFICIENT_FUNDS"],
            "matched_rules": [],
            "actions": [],
            "balance_after": available_balance,
            "facts": {},
            "explanation": "DECLINE (INSUFFICIENT_FUNDS).",
        })

    # --- Step 4: rule engine -----------------------------------------
    ruleset = session.ruleset
    if ruleset is None:
        # A failed SESSION_START leaves the night with its config and accounts
        # but no rules: every event that reaches the rule engine gets the
        # ruleset's default (Rule Language 1.8).
        decision = session.default_decision
        reason = session.default_reason
        matched: list[str] = []
        facts: dict[str, Any] = {}
        freeze = False
    else:
        keywords = facts_read_by(ruleset)
        facts = compute_facts(
            event,
            snapshot,
            session.history,
            keywords,
            available_balance,
            confirmed_fraud_payees=frozenset(session.confirmed_fraud_payees),
            beneficiary_added_at=session.beneficiary_added_at,
        )
        outcome = evaluate_ruleset(ruleset, facts)
        decision = outcome.decision
        reason = outcome.reason
        matched = outcome.matched_rules
        freeze = outcome.freeze

    reason_codes = [reason] if reason else ["NONE"]

    # --- Step 5: hold capacity ---------------------------------------
    if decision == "HOLD":
        hour = session.hour_of(snapshot.ts)
        if not session.take_hold_capacity(hour):
            # "the decision becomes APPROVE and reason_codes becomes
            # ["HOLD_CAPACITY_EXCEEDED"].  matched_rules does not change."
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
            hold_applied = False
        else:
            hold_applied = True
    else:
        hold_applied = False

    # --- Step 6: freeze ----------------------------------------------
    actions: list[dict[str, Any]] = []
    if decision == "DECLINE" and freeze:
        actions = [{"type": "FREEZE", "account_id": account_id}]
        if account is not None:
            account.frozen = True

    # --- Step 7: apply and store -------------------------------------
    if decision == "APPROVE":
        account.balance = available_balance - amount
        # 10.1: "An approved INTERNAL transfer credits the receiving A- account
        # immediately."  A held one is credited only if an analyst later says
        # LEGIT, which the orchestrator does.
        if etype == "TRANSFER" and event.get("rail") == "INTERNAL":
            counterparty = event.get("counterparty") or {}
            payee = counterparty.get("account_id")
            if isinstance(payee, str):
                receiver = session.account(payee)
                if receiver is not None:
                    receiver.balance += amount
    elif decision == "HOLD":
        # A HOLD reserves the amount, which lowers the available balance.
        account.balance = available_balance - amount
        credit_account = None
        if etype == "TRANSFER" and event.get("rail") == "INTERNAL":
            counterparty = event.get("counterparty") or {}
            payee = counterparty.get("account_id")
            if isinstance(payee, str) and payee in session.accounts:
                credit_account = payee
        session.holds[event["seq"]] = Hold(
            seq=event["seq"],
            account_id=account_id,
            amount=amount,
            event_type=etype,
            hour=session.hour_of(snapshot.ts),
            credit_account_id=credit_account,
            counterparty_id=(
                (event.get("counterparty") or {}).get("account_id")
                if etype == "TRANSFER" else None
            ),
        )
    # DECLINE changes nothing.

    balance_after = account.balance

    # The response echoes the facts without the event.* fields.
    echoed = response_facts(facts)

    body = {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched,
        "actions": actions,
        "balance_after": balance_after,
        "facts": echoed,
        "explanation": _explanation(decision, reason, matched, echoed),
    }
    return PipelineResult(200, body)


def run_money_in_event(
    session: Session, event: Mapping[str, Any]
) -> PipelineResult:
    """Step 1: money coming in is always credited, even into a frozen account."""
    account_id = event["account_id"]
    amount = event["amount"]
    account = session.account(account_id)
    balance_before = account.balance if account else 0
    if account is not None:
        account.balance = balance_before + amount
    return PipelineResult(200, {
        "decision": "APPROVE",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
        "balance_after": account.balance if account else balance_before,
        "facts": {},
        "explanation": "APPROVE (NONE); money in.",
    })
