"""The night orchestrator: ordering, idempotency, validation and dispatch.

This is the module that turns a delivered event into exactly one response,
applying (Problem Statement 6, 7, 8 and 10):

  * validation errors (400 / 409) -- an invalid event changes no state, is not
    stored, and does not take its seq's turn;
  * duplicates -- "Answer a duplicate with exactly the response you gave that
    seq the first time, even if the rules have changed since";
  * out-of-order delivery -- the night is put back in seq order;
  * the pipeline, for money events;
  * analyst verdicts, which resolve holds and confirm fraudsters.

Out-of-order design
-------------------
The grader delivers an out-of-order wave as a group of events whose seqs
belong *before* the current turn, staggered by at most 100 ms, and expects an
HTTP 200 for each of them.  A future event therefore cannot be answered
before the earlier ones it depends on are known.

We handle this by:

  1. buffering the event under its seq;
  2. waiting for the gap to fill, bounded by the night's `gap_timeout_ms`;
  3. when the gap fills, the buffered event is processed in its turn and the
     stored response is returned;
  4. when the gap does not fill in time, the missing seqs are given up (the
     night moves past them) and the buffered event is processed on its own.

Step 4 is what stops the night from stalling forever on a lost event
("never wait forever for an event that is lost").
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from datetime import datetime
from typing import Any, Mapping, Optional

from .constants import (
    MONEY_IN_TYPES,
    MONEY_OUT_TYPES,
    RULES_UPDATE,
    SESSION_END,
    SESSION_START,
)
from .engine.compiler import CompilationError
from .engine.facts import build_event_snapshot
from .engine.ruleset import compile_ruleset
from .pipeline import ack_body, run_money_event, run_money_in_event
from .session import Hold, Session, StoredResponse
from .timeline import MalformedTimestamp, parse_timestamp
from .validation import (
    ApiError,
    validate_envelope,
    validate_type,
    validate_type_fields,
)


def fingerprint(payload: Any) -> str:
    """A stable fingerprint of an event payload, for PAYLOAD_MISMATCH."""
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def _stored(status: int, body: dict[str, Any], event: Any) -> StoredResponse:
    return StoredResponse(
        status=status, body=body, payload_fingerprint=fingerprint(event)
    )


class SessionStore:
    """All the nights this process is running, each fully isolated."""

    def __init__(self, max_sessions: Optional[int] = None) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = threading.RLock()
        if max_sessions is None:
            raw = os.getenv("NIGHT_WATCH_MAX_SESSIONS", "5000")
            try:
                max_sessions = max(1, int(raw))
            except ValueError:
                max_sessions = 5000
        self._max_sessions = max(1, max_sessions)

    def get(self, session_id: str) -> Optional[Session]:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                session.last_activity = time.monotonic()
            return session

    def create(self, session_id: str) -> Session:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                if len(self._sessions) >= self._max_sessions:
                    self._evict_one_locked()
                session = Session(session_id=session_id)
                self._sessions[session_id] = session
            else:
                session.last_activity = time.monotonic()
            return session

    def _evict_one_locked(self) -> None:
        """Evict the oldest ended session, or the oldest idle session."""
        if not self._sessions:
            return
        victim_id = min(
            self._sessions.keys(),
            key=lambda sid: (
                0 if self._sessions[sid].ended else 1,
                self._sessions[sid].last_activity,
            ),
        )
        self._sessions.pop(victim_id, None)

    def remove(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)

    def all_sessions(self) -> list[Session]:
        with self._lock:
            return list(self._sessions.values())


class NightOrchestrator:
    """Decides one event."""

    def __init__(self, store: SessionStore) -> None:
        self.store = store

    # ------------------------------------------------------------------
    def decide(self, event: Any) -> tuple[int, dict[str, Any]]:
        """Handle one delivered event and return (status, body)."""
        if not isinstance(event, Mapping):
            return 400, {"error": "MALFORMED_JSON"}

        try:
            validate_envelope(event)
        except ApiError as exc:
            return exc.status, {"error": exc.code}

        session_id = event["session_id"]
        seq = event["seq"]
        etype = event["type"]

        # The event type is checked before the session exists: an unknown
        # type is UNKNOWN_TYPE whatever the session, and the statement
        # expects the first problem in a fixed order (see validation.py).
        try:
            validate_type(event)
        except ApiError as exc:
            return exc.status, {"error": exc.code}

        if etype == SESSION_START:
            return self._handle_session_start(event)

        session = self.store.get(session_id)
        if session is None:
            # "UNKNOWN_SESSION -- The session_id has had no SESSION_START."
            return 400, {"error": "UNKNOWN_SESSION"}

        # --- Parse the timestamp ----------------------------------------
        try:
            ts = parse_timestamp(event["ts"])
        except MalformedTimestamp:
            return 400, {"error": "INVALID_FIELD"}

        # An event that is not this session's turn may have to wait for a
        # missing earlier event.  That wait must happen without the session
        # lock held, otherwise the earlier event could never be admitted and
        # the night would deadlock.  The lock is therefore taken per step
        # rather than around the whole handling.
        with session.lock:
            if seq == session.next_expected_seq:
                return self._handle_in_session(session, event, seq, etype, ts)

        return self._handle_out_of_order(session, event, seq, ts)

    # ------------------------------------------------------------------
    def _handle_session_start(
        self, event: Mapping[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        session_id = event["session_id"]
        seq = event["seq"]

        try:
            validate_type(event)
            validate_type_fields(event)
        except ApiError as exc:
            return exc.status, {"error": exc.code}

        session = self.store.create(session_id)
        with session.lock:
            existing = session.responses.get(seq)
            if existing is not None:
                if existing.payload_fingerprint == fingerprint(event):
                    return existing.status, existing.body
                return 409, {"error": "PAYLOAD_MISMATCH"}

            session.apply_config(event["config"])
            compiled = self._install_ruleset(session, event["config"].get("rules"))

            # "History is every valid, non-duplicate event already processed
            # in this night, in seq order, whatever decision it got."
            # SESSION_START is such an event; it carries no customer, account
            # or device, so it never counts towards a keyed feature.
            self._record_history(session, event, parse_timestamp(event["ts"]))

            if not compiled:
                # Rule Language 1.8: "If you cannot compile a ruleset, answer
                # 422 {"error":"COMPILATION_FAILED"}.  The event still takes
                # its seq's turn, and a duplicate of it gets the same 422.
                # After a failed SESSION_START the night exists with its
                # config and accounts but no rules."
                error_body = {"error": "COMPILATION_FAILED"}
                session.responses[seq] = _stored(422, error_body, event)
                session.next_expected_seq = seq + 1
                self._drain(session)
                return 422, error_body

            body = ack_body()
            session.responses[seq] = _stored(200, body, event)
            session.next_expected_seq = seq + 1
            self._drain(session)
            return 200, body

    # ------------------------------------------------------------------
    def _install_ruleset(
        self, session: Session, ruleset_data: Any, keep_previous: bool = False
    ) -> bool:
        """Compile and install a ruleset.  Returns False when it fails.

        Rule Language 1.8: after a failed SESSION_START the night exists with
        its config and accounts but no rules; after a failed RULES_UPDATE the
        previous ruleset stays in force.  `keep_previous` tells the two
        apart: a RULES_UPDATE keeps what is already in force, a
        SESSION_START leaves the night without any rules.
        """
        raw = ruleset_data if isinstance(ruleset_data, dict) else {}
        default = raw.get("default") or {}
        if not isinstance(default, dict):
            default = {}
        try:
            compiled = compile_ruleset(ruleset_data)
        except CompilationError:
            if not keep_previous:
                session.ruleset = None
                session.rules_compiled = False
                session.ruleset_version = raw.get("version", "")
            session.default_decision = default.get("decision", "APPROVE")
            session.default_reason = default.get("reason", "NONE")
            return False
        session.ruleset = compiled
        session.rules_compiled = True
        session.ruleset_version = compiled.version
        session.default_decision = compiled.default_decision
        session.default_reason = compiled.default_reason
        return True

    # ------------------------------------------------------------------
    def _handle_in_session(
        self,
        session: Session,
        event: Mapping[str, Any],
        seq: int,
        etype: str,
        ts: datetime,
    ) -> tuple[int, dict[str, Any]]:
        # --- A seq we already answered: duplicate or mismatch ----------
        existing = session.responses.get(seq)
        if existing is not None:
            if existing.payload_fingerprint == fingerprint(event):
                # "Answer a duplicate with exactly the response you gave that
                # seq the first time, even if the rules have changed since."
                return existing.status, existing.body
            return 409, {"error": "PAYLOAD_MISMATCH"}

        # --- Validation -------------------------------------------------
        # "An invalid event (400) changes no state, is not stored, and does not
        # take its seq's turn."
        try:
            validate_type(event)
            validate_type_fields(event)
        except ApiError as exc:
            return exc.status, {"error": exc.code}

        # --- A seq the night has already moved past --------------------
        if seq in session.given_up:
            return 409, {"error": "STALE_SEQ"}

        # --- An account we do not know ---------------------------------
        if etype in (MONEY_OUT_TYPES | MONEY_IN_TYPES):
            if event["account_id"] not in session.accounts:
                return 400, {"error": "UNKNOWN_ACCOUNT"}
        if etype == "TRANSFER" and event.get("rail") == "INTERNAL":
            counterparty = event.get("counterparty") or {}
            payee = counterparty.get("account_id")
            if isinstance(payee, str) and payee not in session.accounts:
                # "the counterparty.account_id of an INTERNAL transfer, is not
                # in config.accounts"
                return 400, {"error": "UNKNOWN_ACCOUNT"}

        # --- Out of order ------------------------------------------------
        # decide() only calls this when it is this seq's turn, so that the
        # wait for a missing earlier event happens without the session lock
        # held.  See _handle_out_of_order.
        if seq != session.next_expected_seq:
            return self._handle_out_of_order(session, event, seq, ts)

        # --- Our turn ---------------------------------------------------
        status, body = self._process(session, event, ts)
        session.responses[seq] = _stored(status, body, event)
        session.next_expected_seq = seq + 1
        self._drain(session)
        return status, body

    # ------------------------------------------------------------------
    def _handle_out_of_order(
        self, session: Session, event: Mapping[str, Any], seq: int, ts: datetime
    ) -> tuple[int, dict[str, Any]]:
        """An event that is not next in line yet."""
        # Buffer the event so that whoever fills the gap can process it.
        with session.lock:
            # "Answer a duplicate with exactly the response you gave that
            # seq the first time."  A seq we already have but with a
            # different payload is a mismatch, not a duplicate.
            if seq in session.responses:
                stored = session.responses[seq]
                if stored.payload_fingerprint != fingerprint(event):
                    return 409, {"error": "PAYLOAD_MISMATCH"}
                return stored.status, stored.body
            # "STALE_SEQ -- An event arrives after the night has already
            # moved past its seq without it."  A seq is only stale once it
            # has been given up; merely arriving early means it has to
            # wait for the event before it.
            if seq in session.given_up:
                return 409, {"error": "STALE_SEQ"}
            session.pending[seq] = (event, ts)
            # A late copy of an earlier event may have filled the gap
            # already, in which case this event is processed right now.
            self._drain(session)
            if seq in session.responses:
                stored = session.responses[seq]
                return stored.status, stored.body

        # Wait for the missing earlier event, up to the gap timeout (capped so
        # a caller-provided gap_timeout_ms cannot block a worker thread past the
        # 8 s request budget).  The session lock is NOT held here: the earlier
        # event has to be able to arrive and be processed while this one waits,
        # which is exactly what happens inside an out-of-order wave.
        effective_ms = min(session.gap_timeout_ms, 7000)
        deadline = time.monotonic() + (effective_ms / 1000.0)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.005, remaining))
            with session.lock:
                self._drain(session)
                if seq in session.responses:
                    stored = session.responses[seq]
                    return stored.status, stored.body
                if seq in session.given_up:
                    break

        # The gap is still open.  Give the missing seqs up so the night does
        # not stall forever on a lost event.
        with session.lock:
            self._skip_missing(session, seq)
            self._drain(session)

            if seq in session.responses:
                stored = session.responses[seq]
                return stored.status, stored.body

            return self._force_process(session, event, seq, ts)

    # ------------------------------------------------------------------
    def _force_process(
        self, session: Session, event: Mapping[str, Any], seq: int, ts: datetime
    ) -> tuple[int, dict[str, Any]]:
        """Process an event whose earlier siblings never arrived."""
        status, body = self._process(session, event, ts)
        session.responses[seq] = _stored(status, body, event)
        session.next_expected_seq = max(session.next_expected_seq, seq + 1)
        self._drain(session)
        return status, body

    # ------------------------------------------------------------------
    def _skip_missing(self, session: Session, upto: int) -> None:
        """Give up on the seqs between the next expected one and `upto`."""
        if session.next_expected_seq < upto:
            session.given_up.add_range(session.next_expected_seq, upto)
            session.next_expected_seq = upto

    # ------------------------------------------------------------------
    def _drain(self, session: Session) -> None:
        """Process any buffered events that are now next in line."""
        while True:
            nxt = session.next_expected_seq
            entry = session.pending.pop(nxt, None)
            if entry is None:
                break
            event, ts = entry
            status, body = self._process(session, event, ts)
            session.responses[nxt] = _stored(status, body, event)
            session.next_expected_seq = nxt + 1

    # ------------------------------------------------------------------
    def _process(
        self, session: Session, event: Mapping[str, Any], ts: datetime
    ) -> tuple[int, dict[str, Any]]:
        etype = event["type"]
        seq = event["seq"]

        if etype == RULES_UPDATE:
            # "After a failed RULES_UPDATE the previous ruleset stays in
            # force."
            ok = self._install_ruleset(session, event.get("rules"), keep_previous=True)
            if not ok:
                # "The event still takes its seq's turn, and a duplicate of it
                # gets the same 422.  After a failed RULES_UPDATE the previous
                # ruleset stays in force."
                return 422, {"error": "COMPILATION_FAILED"}
            self._record_history(session, event, ts)
            return 200, ack_body()

        if etype == SESSION_END:
            session.ended = True
            self._record_history(session, event, ts)
            return 200, ack_body()

        if etype == "ANALYST_VERDICT":
            self._apply_verdict(session, event, ts)
            self._record_history(session, event, ts)
            return 200, ack_body()

        if etype in MONEY_IN_TYPES:
            result = run_money_in_event(session, event)
            self._record_history(session, event, ts)
            return result.status, result.body

        if etype in MONEY_OUT_TYPES:
            snapshot = build_event_snapshot(event, ts)
            available = session.balance_of(event["account_id"])
            result = run_money_event(session, event, snapshot, available)
            self._record_history(session, event, ts)
            return result.status, result.body

        # Every other event is a non-money event: plain ACK.
        self._record_history(session, event, ts)
        return 200, ack_body()

    # ------------------------------------------------------------------
    def _record_history(
        self, session: Session, event: Mapping[str, Any], ts: datetime
    ) -> None:
        """Add the event to the night's history (Rule Language 1.6, item 1).

        "History is every valid, non-duplicate event already processed in this
        night, in seq order, whatever decision it got."
        """
        snapshot = build_event_snapshot(event, ts)
        if event.get("type") == "BENEFICIARY_ADD":
            beneficiary = event.get("beneficiary") or {}
            account_id = beneficiary.get("account_id")
            customer_id = (event.get("customer") or {}).get("id")
            if isinstance(account_id, str) and isinstance(customer_id, str):
                session.beneficiary_added_at[(customer_id, account_id)] = ts
        session.record_history(snapshot)

    # ------------------------------------------------------------------
    def _apply_verdict(
        self, session: Session, event: Mapping[str, Any], ts: datetime
    ) -> None:
        """Problem Statement 10.4 -- analyst verdicts."""
        ref_seq = event["ref_seq"]
        verdict = event["verdict"]

        hold = session.holds.get(ref_seq)
        if hold is not None and not hold.resolved:
            if verdict == "FRAUD":
                # "FRAUD returns the reserved amount to the sender (released)."
                account = session.account(hold.account_id)
                if account is not None:
                    account.balance += hold.amount
                hold.resolved = True
            else:  # LEGIT
                # "LEGIT turns the reservation into a final debit (captured),
                # and on an INTERNAL transfer credits the receiving account."
                if hold.credit_account_id is not None:
                    receiver = session.account(hold.credit_account_id)
                    if receiver is not None:
                        receiver.balance += hold.amount
                hold.resolved = True

        # "A FRAUD verdict on a TRANSFER also tells you that its payee is a
        # fraudster, whatever you decided about that transfer.  From then on,
        # counterparty.confirmed_fraud is true for every transfer to that
        # payee.  A repeated verdict changes nothing more."
        if verdict == "FRAUD":
            referenced = session.history_lookup(ref_seq)
            if referenced is not None and referenced.type == "TRANSFER":
                if referenced.counterparty_id:
                    session.confirmed_fraud_payees.add(referenced.counterparty_id)
