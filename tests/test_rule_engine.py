"""TASK 4 -- rule engine validation.

Three levels:

  1. The compiled shape of a rule text (Rule Language 1.1 - 1.2).
  2. The operator semantics of a condition (Rule Language 1.3 - 1.4).
  3. The behaviour of a live ruleset inside a night (Problem Statement 10.2).

Rule Language 1.2 says the grader's rulesets are always well-formed, so
COMPILATION_FAILED is about a text the engine cannot read, not about a
malformed ruleset.  These tests therefore check that readable texts compile
into the documented shape, and that unreadable ones are refused.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.engine.compiler import CompilationError, compile_rule_text
from app.engine.conditions import evaluate

from audit_helpers import (
    CUSTOMER,
    envelope,
    login_event,
    session_start,
    start_night,
    transfer_event,
)


def compile_text(text: str):
    """Compile one rule text, or fail the test."""
    return compile_rule_text("R-TEST", text)


# ---------------------------------------------------------------------------
# 1. Compiling a rule text into the documented shape
# ---------------------------------------------------------------------------


def test_a_numeric_condition_compiles_to_a_leaf() -> None:
    """Rule Language 1.3: {"fact": f, "op": o, "value": v}."""
    rule = compile_text(
        "If the amount is 50000 Taka or more, then decline it as an account "
        "takeover, and don't check any further rules."
    )

    assert rule.when == {"fact": "event.amount", "op": "gte", "value": 50000}
    assert rule.then["decision"] == "DECLINE"
    assert rule.then["reason"] == "ACCOUNT_TAKEOVER"
    assert rule.stop is True


def test_the_outcome_is_read_from_the_words() -> None:
    """Rule Language 1.7: approve it / hold it / decline it."""
    approve = compile_text(
        "If the amount is 100 Taka or more, then approve it with no fraud "
        "reason, and keep checking the rest."
    )
    hold = compile_text(
        "If the amount is 100 Taka or more, then hold it for the analysts as "
        "an account takeover, and keep checking the rest."
    )
    decline = compile_text(
        "If the amount is 100 Taka or more, then decline it as mule activity, "
        "and don't check any further rules."
    )

    assert approve.then["decision"] == "APPROVE"
    assert approve.then["reason"] == "NONE"
    assert hold.then["decision"] == "HOLD"
    assert hold.then["reason"] == "ACCOUNT_TAKEOVER"
    assert decline.then["decision"] == "DECLINE"
    assert decline.then["reason"] == "MULE_ACTIVITY"


def test_freeze_is_only_present_when_it_is_said() -> None:
    """Rule Language 1.2: "then.freeze boolean -- Only on DECLINE rules.
    Not said means false." """
    without = compile_text(
        "If the amount is 100 Taka or more, then decline it as an account "
        "takeover, and don't check any further rules."
    )
    with_freeze = compile_text(
        "If the amount is 100 Taka or more, then decline it as an account "
        "takeover, freeze the account, and don't check any further rules."
    )

    assert "freeze" not in without.then
    assert with_freeze.then["freeze"] is True


def test_the_stop_flag_is_always_read() -> None:
    """Rule Language 1.2: "stop boolean ... Always said." """
    stops = compile_text(
        "If the amount is 100 Taka or more, then decline it as an account "
        "takeover, and don't check any further rules."
    )
    keeps = compile_text(
        "If the amount is 100 Taka or more, then decline it as an account "
        "takeover, and keep checking the rest."
    )

    assert stops.stop is True
    assert keeps.stop is False


def test_several_conditions_become_an_all_group() -> None:
    """Rule Language 1.7: "both ... and ..." is an all group."""
    rule = compile_text(
        "If both the amount is 50000 Taka or more and the customer's SIM was "
        "swapped 60 minutes ago or less, then decline it as an account "
        "takeover, and don't check any further rules."
    )

    assert "all" in rule.when
    assert len(rule.when["all"]) == 2


def test_either_or_becomes_an_any_group() -> None:
    """Rule Language 1.7: "either ... or ..." is an any group."""
    rule = compile_text(
        "If either the amount is 50000 Taka or more or the amount is 7000 "
        "Taka or less, then decline it as an account takeover, and don't "
        "check any further rules."
    )

    assert "any" in rule.when
    assert len(rule.when["any"]) == 2


def test_nested_groups_keep_their_shape() -> None:
    """Rule Language 1.1: all / any nest inside each other."""
    rule = compile_text(
        "If the customer's SIM was swapped 60 minutes ago or less, and it's a "
        "transfer to a payee they have never paid before, and on top of both "
        "of those either the amount is 50000 Taka or more or the account has "
        "already sent 1 or more outgoing payments (transfers, MFS cash-outs, "
        "card payments or bill payments) in the 10 minutes before this one, "
        "then decline it as an account takeover, freeze the account, and "
        "don't check any further rules."
    )

    when = rule.when
    assert "all" in when
    # The last child is the nested any group.
    assert "any" in when["all"][-1]
    assert len(when["all"][-1]["any"]) == 2


def test_a_boolean_comparison_compiles() -> None:
    """Rule Language 1.7: booleans are true / false."""
    rule = compile_text(
        "If whether the payee is new equals true, then decline it as an "
        "account takeover, and don't check any further rules."
    )

    assert rule.when["fact"] == "counterparty.is_new"
    assert rule.when["op"] == "eq"
    assert rule.when["value"] is True


def test_a_string_comparison_compiles() -> None:
    """Rule Language 1.7: open text values are in double quotes."""
    rule = compile_text(
        'If the memo is equal to "invest bonus", then decline it as a social '
        "engineering scam, and don't check any further rules."
    )

    assert rule.when["value"] == "invest bonus"


def test_a_list_comparison_compiles() -> None:
    """Rule Language 1.7: "is one of" and "is none of"."""
    rule = compile_text(
        'If the rail is one of "NPSB", "BEFTN", then decline it as an account '
        "takeover, and don't check any further rules."
    )

    assert rule.when["op"] == "in"
    assert rule.when["value"] == ["NPSB", "BEFTN"]


def test_is_missing_compiles() -> None:
    """Rule Language 1.7: "is missing or null"."""
    rule = compile_text(
        "If the merchant's category is missing or null, then decline it as "
        "card testing, and don't check any further rules."
    )

    assert rule.when["op"] == "is_missing"


def test_neq_compiles() -> None:
    """Rule Language 1.7: "is not equal to" is neq."""
    rule = compile_text(
        'If the rail is not equal to "NPSB", then decline it as an account '
        "takeover, and don't check any further rules."
    )

    assert rule.when["op"] == "neq"


def test_a_not_group_compiles() -> None:
    """Rule Language 1.7: "it is not the case that ..."."""
    rule = compile_text(
        "If it is not the case that the amount is 50000 Taka or more, then "
        "decline it as an account takeover, and don't check any further rules."
    )

    assert "not" in rule.when


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "Something entirely unrelated to any known condition.",
        "Blah blah blah.",
        "If the amount is 50000 Taka or more, then it is fine.",
    ],
)
def test_an_unreadable_text_is_refused(text: str) -> None:
    """Rule Language 1.8: a text the engine cannot read is a 422."""
    with pytest.raises(CompilationError):
        compile_text(text)


def test_an_unsupported_keyword_reads_as_missing_not_an_error() -> None:
    """Rule Language 1.5: "A rule may, on purpose, mention something the
    keyword table does not define."  It compiles; the fact is simply missing.
    """
    rule = compile_text(
        "If the customer's risk score is more than 70, then decline it as an "
        "account takeover, and don't check any further rules."
    )

    assert rule.when["op"] == "gt"
    assert rule.when["value"] == 70

    # The name is not in the keyword table, so the fact cannot resolve.
    # Rule Language 1.4: a missing fact is false, so the rule never fires.
    assert rule.when["fact"].startswith("event.")
    assert not evaluate(rule.when, {"event.amount": 60000})
    assert not evaluate(rule.when, {})


def test_an_unsupported_keyword_is_not_reported_as_an_error() -> None:
    """An undefined keyword must not turn into a 422 compilation failure."""
    rule = compile_text(
        "If the customer's risk score is more than 70, then decline it as an "
        "account takeover, and don't check any further rules."
    )

    assert rule is not None
    assert rule.then["decision"] == "DECLINE"
    assert rule.then["reason"] == "ACCOUNT_TAKEOVER"


# ---------------------------------------------------------------------------
# 2. Operator semantics (Rule Language 1.4)
# ---------------------------------------------------------------------------


def test_operators_on_a_present_fact() -> None:
    """Every operator on a present fact of the right type."""
    facts = {"n": 10, "s": "abc", "b": True}

    assert evaluate({"fact": "n", "op": "eq", "value": 10}, facts)
    assert not evaluate({"fact": "n", "op": "eq", "value": 11}, facts)
    assert evaluate({"fact": "n", "op": "neq", "value": 11}, facts)
    assert evaluate({"fact": "n", "op": "gt", "value": 9}, facts)
    assert not evaluate({"fact": "n", "op": "gt", "value": 10}, facts)
    assert evaluate({"fact": "n", "op": "gte", "value": 10}, facts)
    assert evaluate({"fact": "n", "op": "lt", "value": 11}, facts)
    assert evaluate({"fact": "n", "op": "lte", "value": 10}, facts)
    assert evaluate({"fact": "s", "op": "eq", "value": "abc"}, facts)
    assert evaluate({"fact": "b", "op": "eq", "value": True}, facts)
    assert evaluate({"fact": "n", "op": "in", "value": [9, 10]}, facts)
    assert evaluate({"fact": "n", "op": "not_in", "value": [9, 11]}, facts)
    assert evaluate({"fact": "s", "op": "contains_any", "value": ["AB"]}, facts)


def test_a_missing_fact_is_false_for_every_operator_but_is_missing() -> None:
    """Rule Language 1.4: "the leaf is false if the fact is missing"."""
    facts: dict[str, object] = {}

    for op in ("eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any"):
        assert not evaluate({"fact": "n", "op": op, "value": 1}, facts), op
    assert evaluate({"fact": "n", "op": "is_missing", "value": None}, facts)


def test_a_null_fact_is_missing() -> None:
    """Rule Language 1.4: a null fact is missing."""
    facts = {"n": None}

    assert evaluate({"fact": "n", "op": "is_missing", "value": None}, facts)
    assert not evaluate({"fact": "n", "op": "neq", "value": 1}, facts)


def test_a_boolean_is_not_a_number() -> None:
    """Rule Language 1.4: "booleans are not numbers"."""
    facts = {"b": True}

    assert not evaluate({"fact": "b", "op": "eq", "value": 1}, facts)
    assert not evaluate({"fact": "b", "op": "gte", "value": 0}, facts)


def test_a_number_is_not_a_boolean() -> None:
    """The same the other way round."""
    facts = {"n": 1}

    assert not evaluate({"fact": "n", "op": "eq", "value": True}, facts)


def test_eq_needs_the_same_json_type() -> None:
    """Rule Language 1.4: eq compares values of the same JSON type."""
    facts = {"n": 1, "s": "1"}

    assert not evaluate({"fact": "n", "op": "eq", "value": "1"}, facts)
    assert not evaluate({"fact": "s", "op": "eq", "value": 1}, facts)


def test_string_comparison_is_case_sensitive_and_untrimmed() -> None:
    """Rule Language 1.4: "compared exactly: case-sensitive, no trimming"."""
    facts = {"s": "abc"}

    assert not evaluate({"fact": "s", "op": "eq", "value": "ABC"}, facts)
    assert not evaluate({"fact": "s", "op": "eq", "value": " abc"}, facts)


def test_an_empty_in_list_is_false_and_an_empty_not_in_is_true() -> None:
    """Rule Language 1.4: "An empty array: in is false, not_in is true"."""
    facts = {"n": 1}

    assert not evaluate({"fact": "n", "op": "in", "value": []}, facts)
    assert evaluate({"fact": "n", "op": "not_in", "value": []}, facts)


def test_an_empty_all_is_true_and_an_empty_any_is_false() -> None:
    """Rule Language 1.3: "An empty all is true" / "An empty any is false"."""
    assert evaluate({"all": []}, {})
    assert not evaluate({"any": []}, {})


def test_a_not_turns_a_false_leaf_into_true() -> None:
    """Rule Language 1.4: "A surrounding not then turns that false into true,
    and that is intended." """
    facts: dict[str, object] = {}

    assert evaluate({"not": {"fact": "n", "op": "eq", "value": 1}}, facts)


def test_contains_any_ignores_case_and_matches_substrings() -> None:
    """Rule Language 1.4: "After Unicode NFC normalization and lower-casing of
    both sides"."""
    facts = {"s": "GROCERY Store"}

    assert evaluate({"fact": "s", "op": "contains_any", "value": ["grocery"]}, facts)
    assert evaluate({"fact": "s", "op": "contains_any", "value": ["ocery st"]}, facts)
    assert not evaluate({"fact": "s", "op": "contains_any", "value": ["fuel"]}, facts)


def test_contains_any_on_a_non_string_is_false() -> None:
    """Rule Language 1.4: "contains_any on a fact that is not a string is
    false"."""
    facts = {"n": 10}

    assert not evaluate({"fact": "n", "op": "contains_any", "value": ["1"]}, facts)


def test_contains_any_with_an_empty_string_element_matches() -> None:
    """Rule Language 1.4: "an empty-string element matches any present
    string"."""
    facts = {"s": "anything"}

    assert evaluate({"fact": "s", "op": "contains_any", "value": [""]}, facts)


def test_an_unknown_operator_is_false() -> None:
    """A condition never raises; an unusable operator is simply false."""
    facts = {"n": 1}

    assert not evaluate({"fact": "n", "op": "matches", "value": 1}, facts)


def test_numeric_comparison_works_on_large_numbers() -> None:
    """Rule Language 1.4: "Every number in a ruleset and every numeric fact
    is a whole number and may exceed 32 bits." """
    facts = {"n": 9007199254740993}

    assert evaluate({"fact": "n", "op": "gte", "value": 9007199254740993}, facts)
    assert evaluate({"fact": "n", "op": "gt", "value": 4294967295}, facts)


# ---------------------------------------------------------------------------
# 3. A live ruleset in a night
# ---------------------------------------------------------------------------


def test_rules_are_ordered_by_priority_then_id(client: TestClient) -> None:
    """Rule Language 1.2: "Lower is evaluated first.  Ties are broken by id
    in ascending code-point order." """
    rules = [
        {
            "id": "R-B",
            "priority": 20,
            "enabled": True,
            "text": (
                "If the amount is 100 Taka or more, then decline it as mule "
                "activity, and don't check any further rules."
            ),
        },
        {
            "id": "R-A",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the amount is 100 Taka or more, then decline it as an "
                "account takeover, and don't check any further rules."
            ),
        },
    ]
    start_night(client, rules=rules)

    from app.main import store

    session = store.get("S-AUDIT")
    assert session is not None
    assert session.ruleset is not None
    assert [rule.id for rule in session.ruleset.ordered_rules()] == ["R-A", "R-B"]


def test_the_first_matching_rule_decides(client: TestClient) -> None:
    """Problem Statement 10.2 step 4: the rule engine evaluates in order."""
    rules = [
        {
            "id": "R-FIRST",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the amount is 100 Taka or more, then decline it as an "
                "account takeover, and don't check any further rules."
            ),
        },
        {
            "id": "R-SECOND",
            "priority": 20,
            "enabled": True,
            "text": (
                "If the amount is 100 Taka or more, then hold it for the "
                "analysts as mule activity, and keep checking the rest."
            ),
        },
    ]
    start_night(client, rules=rules)

    body = client.post("/decide", json=transfer_event(seq=2, amount=15000)).json()

    assert body["decision"] == "DECLINE"
    assert body["matched_rules"] == ["R-FIRST"]


def test_a_stop_rule_ends_the_evaluation(client: TestClient) -> None:
    """Rule Language 1.2: "If this rule matches, no later rule is evaluated." """
    rules = [
        {
            "id": "R-STOP",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the amount is 100 Taka or more, then decline it as an "
                "account takeover, and don't check any further rules."
            ),
        },
        {
            "id": "R-LATER",
            "priority": 20,
            "enabled": True,
            "text": (
                "If the amount is 100 Taka or more, then hold it for the "
                "analysts as mule activity, and keep checking the rest."
            ),
        },
    ]
    start_night(client, rules=rules)

    body = client.post("/decide", json=transfer_event(seq=2, amount=15000)).json()

    assert body["matched_rules"] == ["R-STOP"]


def test_a_non_stop_rule_lets_the_others_run(client: TestClient) -> None:
    """A rule that says "keep checking the rest" does not end the run."""
    rules = [
        {
            "id": "R-FIRST",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the amount is 100 Taka or more, then hold it for the "
                "analysts as an account takeover, and keep checking the rest."
            ),
        },
        {
            "id": "R-SECOND",
            "priority": 20,
            "enabled": True,
            "text": (
                "If the amount is 100 Taka or more, then decline it as mule "
                "activity, and don't check any further rules."
            ),
        },
    ]
    start_night(client, rules=rules)

    body = client.post("/decide", json=transfer_event(seq=2, amount=15000)).json()

    assert body["matched_rules"] == ["R-FIRST", "R-SECOND"]
    assert body["decision"] == "HOLD"


def test_a_disabled_rule_is_skipped_completely(client: TestClient) -> None:
    """Rule Language 1.2: "false: the rule is skipped completely." """
    rules = [
        {
            "id": "R-OFF",
            "priority": 10,
            "enabled": False,
            "text": (
                "If the amount is 100 Taka or more, then decline it as an "
                "account takeover, and don't check any further rules."
            ),
        },
        {
            "id": "R-ON",
            "priority": 20,
            "enabled": True,
            "text": (
                "If the amount is 100 Taka or more, then hold it for the "
                "analysts as mule activity, and keep checking the rest."
            ),
        },
    ]
    start_night(client, rules=rules)

    body = client.post("/decide", json=transfer_event(seq=2, amount=15000)).json()

    assert body["matched_rules"] == ["R-ON"]
    assert body["decision"] == "HOLD"


def test_a_disabled_rule_contributes_no_facts(client: TestClient) -> None:
    """Problem Statement 8.2: "Do not echo ... disabled rules' facts"."""
    rules = [
        {
            "id": "R-OFF",
            "priority": 10,
            "enabled": False,
            "text": (
                "If the number of outgoing payments (transfers, MFS cash-outs, "
                "card payments or bill payments) from the same account in the "
                "10 minutes before this one is 5 or more, then decline it as "
                "an account takeover, and don't check any further rules."
            ),
        },
    ]
    start_night(client, rules=rules)

    body = client.post("/decide", json=transfer_event(seq=2)).json()

    assert "f.out_count_10m" not in body["facts"]


def test_the_default_applies_when_nothing_matches(client: TestClient) -> None:
    """Problem Statement 10.2 step 4: the ruleset's default is used."""
    rules = [
        {
            "id": "R-NEVER",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the amount is 999999 Taka or more, then decline it as an "
                "account takeover, and don't check any further rules."
            ),
        }
    ]
    start_night(client, rules=rules)

    body = client.post("/decide", json=transfer_event(seq=2, amount=15000)).json()

    assert body["decision"] == "APPROVE"
    assert body["reason_codes"] == ["NONE"]
    assert body["matched_rules"] == []


def test_and_requires_every_child(client: TestClient) -> None:
    """A rule with two conditions fires only when both hold."""
    rules = [
        {
            "id": "R-AND",
            "priority": 10,
            "enabled": True,
            "text": (
                "If both the amount is 50000 Taka or more and the memo is "
                'equal to "invest bonus", then decline it as an account '
                "takeover, and don't check any further rules."
            ),
        }
    ]
    start_night(client, rules=rules)

    both = client.post(
        "/decide",
        json=transfer_event(seq=2, amount=60000, memo="invest bonus"),
    ).json()
    one = client.post("/decide", json=transfer_event(seq=3, amount=60000)).json()

    assert both["decision"] == "DECLINE"
    assert one["decision"] == "APPROVE"


def test_or_needs_only_one_child(client: TestClient) -> None:
    """A rule with an either/or fires when one side holds."""
    rules = [
        {
            "id": "R-OR",
            "priority": 10,
            "enabled": True,
            "text": (
                "If either the amount is 50000 Taka or more or the amount is "
                "100 Taka or less, then decline it as an account takeover, "
                "and don't check any further rules."
            ),
        }
    ]
    start_night(client, rules=rules)

    high = client.post("/decide", json=transfer_event(seq=2, amount=60000)).json()
    low = client.post("/decide", json=transfer_event(seq=3, amount=50)).json()
    middle = client.post("/decide", json=transfer_event(seq=4, amount=5000)).json()

    assert high["decision"] == "DECLINE"
    assert low["decision"] == "DECLINE"
    assert middle["decision"] == "APPROVE"


def test_a_rule_reading_a_missing_fact_does_not_match(client: TestClient) -> None:
    """Rule Language 1.4: a fact that does not apply is missing, so the leaf
    is false and the rule does not match."""
    rules = [
        {
            "id": "R-MISSING",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the merchant's category is equal to \"FUEL\", then decline "
                "it as card testing, and don't check any further rules."
            ),
        }
    ]
    start_night(client, rules=rules)

    # A TRANSFER has no merchant, so the fact is missing.
    body = client.post("/decide", json=transfer_event(seq=2)).json()

    assert body["decision"] == "APPROVE"
    assert body["matched_rules"] == []


def test_a_new_ruleset_replaces_the_old_one(client: TestClient) -> None:
    """Problem Statement 9: a RULES_UPDATE is a complete replacement."""
    rules = [
        {
            "id": "R-OLD",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the amount is 100 Taka or more, then decline it as an "
                "account takeover, and don't check any further rules."
            ),
        }
    ]
    start_night(client, rules=rules)

    update = envelope(
        2,
        "RULES_UPDATE",
        rules={
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-NEW",
                    "priority": 10,
                    "enabled": True,
                    "text": (
                        "If the amount is 999999 Taka or more, then decline "
                        "it as mule activity, and don't check any further "
                        "rules."
                    ),
                }
            ],
        },
    )
    assert client.post("/decide", json=update).status_code == 200

    body = client.post("/decide", json=transfer_event(seq=3, amount=15000)).json()

    assert body["matched_rules"] == []
    assert body["decision"] == "APPROVE"


def test_a_new_ruleset_sees_the_earlier_history(client: TestClient) -> None:
    """Rule Language 1.6 item 2: "a feature a new rule reads must see
    everything that already happened tonight"."""
    rules = [
        {
            "id": "R-OLD",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the amount is 100 Taka or more, then decline it as an "
                "account takeover, and don't check any further rules."
            ),
        }
    ]
    start_night(client, rules=rules)

    # One failed login before the rules change.
    client.post("/decide", json=login_event(seq=2, ts="2026-12-10T22:40:00+06:00"))

    update = envelope(
        3,
        "RULES_UPDATE",
        ts="2026-12-10T22:45:00+06:00",
        received_at="2026-12-10T22:45:00+06:00",
        rules={
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-NEW",
                    "priority": 10,
                    "enabled": True,
                    "text": (
                        "If the customer has failed to log in 1 or more times "
                        "in the 45 minutes before this event, then decline it "
                        "as an account takeover, and don't check any further "
                        "rules."
                    ),
                }
            ],
        },
    )
    assert client.post("/decide", json=update).status_code == 200

    body = client.post(
        "/decide",
        json=transfer_event(
            seq=4,
            ts="2026-12-10T22:50:00+06:00",
            received_at="2026-12-10T22:50:03+06:00",
        ),
    ).json()

    assert body["matched_rules"] == ["R-NEW"]
    assert body["decision"] == "DECLINE"


def test_the_facts_map_holds_what_the_live_rules_read(client: TestClient) -> None:
    """Problem Statement 8.2: the facts are the ones the enabled rules read.

    The rule reads `event.amount`, but the response does not echo
    `event.*` fields, so the map is empty for this ruleset.
    """
    rules = [
        {
            "id": "R-ONE",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the amount is 50000 Taka or more, then decline it as an "
                "account takeover, and don't check any further rules."
            ),
        }
    ]
    start_night(client, rules=rules)

    body = client.post("/decide", json=transfer_event(seq=2)).json()

    # The rule did read event.amount, but 8.2 says "Do not echo event.*
    # fields", so nothing is echoed for this ruleset.
    assert body["facts"] == {}


def test_a_feature_the_rule_reads_is_echoed(client: TestClient) -> None:
    """A feature is not an event.* field, so it is echoed."""
    rules = [
        {
            "id": "R-FEATURE",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the number of outgoing payments (transfers, MFS cash-outs, "
                "card payments or bill payments) from the same account in the "
                "10 minutes before this one is 5 or more, then decline it as "
                "an account takeover, and don't check any further rules."
            ),
        }
    ]
    start_night(client, rules=rules)

    body = client.post("/decide", json=transfer_event(seq=2)).json()

    assert "f.out_count_10m" in body["facts"]
    assert body["facts"]["f.out_count_10m"] == 0


def test_the_facts_map_is_empty_when_no_rule_reads_anything(
    client: TestClient,
) -> None:
    """A ruleset with no rules reads no facts."""
    start_night(client, rules=[])

    body = client.post("/decide", json=transfer_event(seq=2)).json()

    assert body["facts"] == {}
