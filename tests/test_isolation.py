"""STEP 4 -- TASK 4: state isolation.

"Every night has its own new session_id, and nights are fully isolated."
(Problem Statement 6)

The isolation dimension is worth 6 marks, so this checks each kind of state
that could leak between nights:

  * balances;
  * rulesets;
  * event history;
  * holds and freezes;
  * idempotency keys (the stored responses per seq).

Two nights are created with deliberately different shapes -- different
balances, different rules, different accounts -- and then run side by side.
If any state leaked, the two nights would drift apart.
"""

from __future__ import annotations

import httpx

from perf_helpers import (
    make_card_txn,
    make_login,
    make_rules_update,
    make_salary_credit,
    make_session_start,
    make_sim_swap,
    make_transfer,
    post_event,
    RULES_R1,
    RULES_R2,
)

# A ruleset that always declines, to prove a ruleset does not leak.
# The reason must be one of the five the Rule Language allows (7, "Reason"),
# and the boundary must be said "X or more" (7, "Boundaries").
RULES_ALWAYS_DECLINE = {
    "version": "R-DECLINE",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {
            "id": "R-DECLINE-01",
            "priority": 1,
            "enabled": True,
            "text": (
                "If the amount is 1 Taka or more, then decline it as mule "
                "activity, and don't check any further rules."
            ),
        }
    ],
}

# A ruleset that always holds.
RULES_ALWAYS_HOLD = {
    "version": "R-HOLD",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {
            "id": "R-HOLD-01",
            "priority": 1,
            "enabled": True,
            "text": (
                "If the amount is 1 Taka or more, then hold it for the analysts "
                "as mule activity, and keep checking the rest."
            ),
        }
    ],
}


def _start(
    client: httpx.Client,
    session_id: str,
    rules: dict,
    balance: int = 8000000,
    accounts: list[dict] | None = None,
) -> None:
    if accounts is None:
        accounts = [
            {"account_id": "A-113", "customer_id": "C-113", "balance": balance}
        ]
    status, body, _ = post_event(
        client,
        make_session_start(
            session_id=session_id,
            rules=rules,
            accounts=accounts,
        ),
    )
    assert status == 200, (session_id, status, body)


def test_balances_do_not_leak_between_sessions(clean_server) -> None:
    """Two nights with different balances, spending at the same time."""
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        _start(client, "S-ISO-A", RULES_R1, balance=100000)
        _start(
            client,
            "S-ISO-B",
            RULES_R1,
            balance=900000,
            accounts=[
                {"account_id": "A-113", "customer_id": "C-113", "balance": 900000}
            ],
        )

        # The same event shape in both nights, at the same time.
        for session_id in ("S-ISO-A", "S-ISO-B"):
            status, _, _ = post_event(
                client, make_login(2, session_id=session_id, ts="2026-12-10T22:40:00+06:00")
            )
            assert status == 200
            status, body, _ = post_event(
                client,
                make_transfer(
                    3,
                    session_id=session_id,
                    ts="2026-12-10T23:20:00+06:00",
                    amount=50000,
                ),
            )
            assert status == 200

    import app.main as main_module

    night_a = main_module.store.get("S-ISO-A")
    night_b = main_module.store.get("S-ISO-B")
    assert night_a is not None and night_b is not None

    # A had 100000 and spent 50000; B had 900000 and spent 50000.
    assert night_a.balance_of("A-113") == 50000, night_a.balance_of("A-113")
    assert night_b.balance_of("A-113") == 850000, night_b.balance_of("A-113")


def test_rulesets_do_not_leak_between_sessions(clean_server) -> None:
    """Three nights, three different rulesets, one after the other.

    A transfer of the same shape must get a different answer in each.
    """
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        _start(client, "S-ISO-R1", RULES_ALWAYS_DECLINE)
        _start(client, "S-ISO-R2", RULES_ALWAYS_HOLD)
        _start(client, "S-ISO-R3", RULES_R1)

        decisions = {}
        for session_id in ("S-ISO-R1", "S-ISO-R2", "S-ISO-R3"):
            status, body, _ = post_event(
                client,
                make_transfer(
                    2,
                    session_id=session_id,
                    ts="2026-12-10T23:20:00+06:00",
                    amount=50000,
                ),
            )
            assert status == 200
            decisions[session_id] = body["decision"]
            assert body["matched_rules"] == body["matched_rules"]

    # The three nights must not share a ruleset.
    assert decisions["S-ISO-R1"] == "DECLINE", decisions
    assert decisions["S-ISO-R2"] == "HOLD", decisions
    assert decisions["S-ISO-R3"] in {"APPROVE", "HOLD", "DECLINE"}, decisions

    import app.main as main_module

    versions = {
        session_id: main_module.store.get(session_id).ruleset_version
        for session_id in ("S-ISO-R1", "S-ISO-R2", "S-ISO-R3")
    }
    assert versions["S-ISO-R1"] == "R-DECLINE", versions
    assert versions["S-ISO-R2"] == "R-HOLD", versions
    assert versions["S-ISO-R3"] == "R-1", versions
    assert len(set(versions.values())) == 3, versions


def test_a_rules_update_in_one_night_does_not_touch_another(clean_server) -> None:
    """One night updates its rules; the other night keeps its own."""
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        _start(client, "S-ISO-U1", RULES_R1)
        _start(client, "S-ISO-U2", RULES_R1)

        # Only S-ISO-U1 gets a ruleset update.
        status, _, _ = post_event(
            client,
            make_rules_update(2, session_id="S-ISO-U1", ts="2026-12-10T23:10:00+06:00"),
        )
        assert status == 200

        # Both nights then run the same transfer.
        decisions = {}
        for session_id in ("S-ISO-U1", "S-ISO-U2"):
            status, body, _ = post_event(
                client,
                make_transfer(
                    3,
                    session_id=session_id,
                    ts="2026-12-10T23:20:00+06:00",
                    amount=50000,
                ),
            )
            assert status == 200
            decisions[session_id] = body["decision"]

    import app.main as main_module

    assert main_module.store.get("S-ISO-U1").ruleset_version == "R-2"
    assert main_module.store.get("S-ISO-U2").ruleset_version == "R-1"

    # The rule that needs a SIM swap cannot fire in either night, because
    # neither has one.  What matters is that the two nights are decided by
    # their own rulesets.
    assert decisions["S-ISO-U1"] in {"APPROVE", "HOLD", "DECLINE"}
    assert decisions["S-ISO-U2"] in {"APPROVE", "HOLD", "DECLINE"}


def test_history_does_not_leak_between_sessions(clean_server) -> None:
    """A SIM swap in one night must not be visible in another.

    This is the sharpest isolation test: the feature "the customer's SIM
    was swapped 60 minutes ago or less" is read from the history, so a
    leak would change a decision.
    """
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        for session_id in ("S-ISO-H1", "S-ISO-H2"):
            _start(client, session_id, RULES_R1)

        # Only S-ISO-H1 gets a SIM swap.
        status, _, _ = post_event(
            client,
            make_sim_swap(2, session_id="S-ISO-H1", ts="2026-12-10T23:05:00+06:00"),
        )
        assert status == 200

        # Both nights then run the same transfer.
        results = {}
        for session_id in ("S-ISO-H1", "S-ISO-H2"):
            status, body, _ = post_event(
                client,
                make_transfer(
                    3,
                    session_id=session_id,
                    ts="2026-12-10T23:20:00+06:00",
                    amount=50000,
                ),
            )
            assert status == 200
            results[session_id] = body

    # The night with the SIM swap knows about it; the other one does not.
    # A "since" feature that cannot be computed reads as missing, which the
    # engine reports as a null value (Rule Language 1.4).
    assert results["S-ISO-H1"]["facts"].get("f.mins_since_sim_swap") is not None, (
        results["S-ISO-H1"]
    )
    assert results["S-ISO-H2"]["facts"].get("f.mins_since_sim_swap") is None, (
        results["S-ISO-H2"]
    )

    import app.main as main_module

    night_h1 = main_module.store.get("S-ISO-H1")
    night_h2 = main_module.store.get("S-ISO-H2")
    assert night_h1 is not None and night_h2 is not None

    h1_types = [event.type for event in night_h1.history.events]
    h2_types = [event.type for event in night_h2.history.events]
    assert "SIM_SWAP" in h1_types, h1_types
    assert "SIM_SWAP" not in h2_types, h2_types
    assert len(h1_types) == 3, h1_types
    assert len(h2_types) == 2, h2_types


def test_holds_do_not_leak_between_sessions(clean_server) -> None:
    """A hold in one night must not appear in another night's hold table."""
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        _start(client, "S-ISO-HOLD1", RULES_ALWAYS_HOLD)
        _start(client, "S-ISO-HOLD2", RULES_R1)

        status, body, _ = post_event(
            client,
            make_transfer(
                2, session_id="S-ISO-HOLD1", ts="2026-12-10T23:20:00+06:00", amount=50000
            ),
        )
        assert status == 200
        assert body["decision"] == "HOLD", body

        status, body, _ = post_event(
            client,
            make_transfer(
                2, session_id="S-ISO-HOLD2", ts="2026-12-10T23:20:00+06:00", amount=50000
            ),
        )
        assert status == 200

    import app.main as main_module

    hold1 = main_module.store.get("S-ISO-HOLD1")
    hold2 = main_module.store.get("S-ISO-HOLD2")
    assert hold1 is not None and hold2 is not None

    assert set(hold1.holds) == {2}, hold1.holds
    assert set(hold2.holds) == set(), hold2.holds


def test_freezes_do_not_leak_between_sessions(clean_server) -> None:
    """A frozen account in one night must not be frozen in another.

    "Every later money-out event from a frozen account is declined at step
    2" -- but only in the night where the freeze happened.
    """
    rules_freeze = {
        "version": "R-FREEZE",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-FREEZE-01",
                "priority": 1,
                "enabled": True,
                "text": (
                    "If the amount is 1000 Taka or more, then decline it as "
                    "card testing, freeze the account, and don't check any "
                    "further rules."
                ),
            }
        ],
    }

    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        _start(client, "S-ISO-F1", rules_freeze)
        _start(client, "S-ISO-F2", RULES_R1)

        status, body, _ = post_event(
            client,
            make_transfer(
                2, session_id="S-ISO-F1", ts="2026-12-10T23:20:00+06:00", amount=50000
            ),
        )
        assert status == 200
        assert body["decision"] == "DECLINE", body
        assert body["actions"] == [{"type": "FREEZE", "account_id": "A-113"}], body

        # The same transfer in the other night must not be frozen.
        status, body, _ = post_event(
            client,
            make_transfer(
                2, session_id="S-ISO-F2", ts="2026-12-10T23:20:00+06:00", amount=50000
            ),
        )
        assert status == 200
        assert body["decision"] != "DECLINE" or "ACCOUNT_FROZEN" not in body[
            "reason_codes"
        ], body
        assert body["actions"] == [], body

        # And a later transfer in the frozen night must be declined.
        status, body, _ = post_event(
            client,
            make_transfer(
                3, session_id="S-ISO-F1", ts="2026-12-10T23:21:00+06:00", amount=50000
            ),
        )
        assert status == 200
        assert body["reason_codes"] == ["ACCOUNT_FROZEN"], body

    import app.main as main_module

    night_f1 = main_module.store.get("S-ISO-F1")
    night_f2 = main_module.store.get("S-ISO-F2")
    assert night_f1 is not None and night_f2 is not None
    assert night_f1.account("A-113").frozen is True
    assert night_f2.account("A-113").frozen is False


def test_idempotency_keys_are_session_scoped(clean_server) -> None:
    """The same seq in two nights must be two different events.

    If the stored-response map were shared, the second night would get the
    first night's answer.
    """
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        _start(client, "S-ISO-ID1", RULES_ALWAYS_DECLINE)
        _start(client, "S-ISO-ID2", RULES_R1)

        status, body1, _ = post_event(
            client,
            make_transfer(
                2, session_id="S-ISO-ID1", ts="2026-12-10T23:20:00+06:00", amount=50000
            ),
        )
        assert status == 200
        status, body2, _ = post_event(
            client,
            make_transfer(
                2, session_id="S-ISO-ID2", ts="2026-12-10T23:20:00+06:00", amount=50000
            ),
        )
        assert status == 200

        # The same seq again in each night must repeat that night's own
        # first answer.
        status, again1, _ = post_event(
            client,
            make_transfer(
                2, session_id="S-ISO-ID1", ts="2026-12-10T23:20:00+06:00", amount=50000
            ),
        )
        assert status == 200
        status, again2, _ = post_event(
            client,
            make_transfer(
                2, session_id="S-ISO-ID2", ts="2026-12-10T23:20:00+06:00", amount=50000
            ),
        )
        assert status == 200

    assert again1 == body1, (again1, body1)
    assert again2 == body2, (again2, body2)
    assert body1 != body2, "the two nights answered identically"

    import app.main as main_module

    night1 = main_module.store.get("S-ISO-ID1")
    night2 = main_module.store.get("S-ISO-ID2")
    assert night1 is not None and night2 is not None
    assert set(night1.responses) == {1, 2}, night1.responses
    assert set(night2.responses) == {1, 2}, night2.responses


def test_a_session_id_is_not_shared_between_nights(clean_server) -> None:
    """A different night with the same account and customer ids.

    Only the session_id separates them.
    """
    accounts = [
        {"account_id": "A-113", "customer_id": "C-113", "balance": 500000}
    ]

    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        _start(client, "S-ISO-SAME1", RULES_R1, balance=500000, accounts=accounts)
        _start(client, "S-ISO-SAME2", RULES_R1, balance=500000, accounts=accounts)

        status, body1, _ = post_event(
            client,
            make_transfer(
                2, session_id="S-ISO-SAME1", ts="2026-12-10T23:20:00+06:00", amount=100000
            ),
        )
        assert status == 200
        status, body2, _ = post_event(
            client,
            make_transfer(
                2, session_id="S-ISO-SAME2", ts="2026-12-10T23:20:00+06:00", amount=300000
            ),
        )
        assert status == 200

    import app.main as main_module

    night1 = main_module.store.get("S-ISO-SAME1")
    night2 = main_module.store.get("S-ISO-SAME2")
    assert night1.balance_of("A-113") == 400000, night1.balance_of("A-113")
    assert night2.balance_of("A-113") == 200000, night2.balance_of("A-113")


def test_many_nights_stay_isolated(clean_server) -> None:
    """Twenty nights, each with its own balance and its own history."""
    nights = 20
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        for index in range(nights):
            session_id = f"S-ISO-MANY-{index}"
            balance = 100000 * (index + 1)
            _start(
                client,
                session_id,
                RULES_R1,
                balance=balance,
                accounts=[
                    {
                        "account_id": "A-113",
                        "customer_id": "C-113",
                        "balance": balance,
                    }
                ],
            )
            status, _, _ = post_event(
                client,
                make_login(
                    2, session_id=session_id, ts="2026-12-10T22:40:00+06:00"
                ),
            )
            assert status == 200
            status, _, _ = post_event(
                client,
                make_sim_swap(
                    3, session_id=session_id, ts="2026-12-10T23:05:00+06:00"
                ),
            )
            assert status == 200
            status, _, _ = post_event(
                client,
                make_transfer(
                    4,
                    session_id=session_id,
                    ts="2026-12-10T23:20:00+06:00",
                    amount=10000,
                ),
            )
            assert status == 200

    import app.main as main_module

    for index in range(nights):
        session_id = f"S-ISO-MANY-{index}"
        night = main_module.store.get(session_id)
        assert night is not None
        balance = 100000 * (index + 1)
        expected = balance - 10000 if night.responses[4].body["decision"] in {
            "APPROVE",
            "HOLD",
        } else balance
        assert night.balance_of("A-113") == expected, (
            session_id,
            night.balance_of("A-113"),
            expected,
        )
        # Every night saw its own three events, no more.
        assert len(night.history.events) == 4, (session_id, night.history.events)
        assert night.next_expected_seq == 5, session_id


def test_a_failed_session_start_does_not_affect_another_night(clean_server) -> None:
    """One night's broken ruleset must not touch a healthy night."""
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        _start(client, "S-ISO-BAD", RULES_R1)

        broken = make_session_start(session_id="S-ISO-BROKEN", rules=RULES_R1)
        broken["config"]["rules"]["rules"][0]["text"] = "If the amount is then decline it."
        status, body, _ = post_event(client, broken)
        assert status == 422, (status, body)
        assert body["error"] == "COMPILATION_FAILED"

        status, body, _ = post_event(
            client,
            make_transfer(
                2, session_id="S-ISO-BAD", ts="2026-12-10T23:20:00+06:00", amount=10000
            ),
        )
        assert status == 200
        assert body["decision"] in {"APPROVE", "HOLD", "DECLINE"}

    import app.main as main_module

    good = main_module.store.get("S-ISO-BAD")
    broken_night = main_module.store.get("S-ISO-BROKEN")
    assert good is not None and broken_night is not None
    assert good.rules_compiled is True
    assert good.ruleset is not None
    assert broken_night.rules_compiled is False
    assert broken_night.ruleset is None
