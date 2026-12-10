"""Check the implementation against the official keyword table.

The Rule Language document, Section 2, lists every keyword a rule may read.
This script checks that the implementation knows all of them, that each one
is reachable by at least one phrase, and that the compiler can read the
documented phrasings.

It is a check script, not a pytest module, so it can be run directly:

    python tests/check_keyword_table.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.engine import lexicon as L  # noqa: E402
from app.engine.compiler import compile_rule_text  # noqa: E402


# ---------------------------------------------------------------------------
# The official keyword table (Rule Language, Section 2).
# ---------------------------------------------------------------------------

EVENT_FIELD_KEYWORDS = {
    "event.type",
    "event.amount",
    "event.account_id",
    "event.customer.id",
    "event.customer.segment",
    "event.customer.age_band",
    "event.customer.account_age_days",
    "event.customer.last_active_days",
    "event.customer.avg_monthly_out",
    "event.customer.home_geo",
    "event.geo",
    "event.device_id",
    "event.rail",
    "event.memo",
    "event.counterparty.account_id",
    "event.counterparty.bank",
    "event.counterparty.name",
    "event.counterparty.first_seen",
    "event.agent_id",
    "event.card_id",
    "event.merchant.id",
    "event.merchant.category",
    "event.merchant.country",
    "event.entry_mode",
    "event.biller_category",
    "event.source",
    "event.source_country",
    "event.success",
    "event.old_device_id",
    "event.new_device_id",
    "event.method",
    "event.beneficiary.account_id",
    "event.beneficiary.bank",
    "event.beneficiary.name",
    "event.ref_seq",
    "event.verdict",
}

BUILTIN_KEYWORDS = {
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}

FEATURE_KEYWORDS = {
    "f.agents_90m",
    "f.bills_20m",
    "f.card_30m",
    "f.card_cnt_5m",
    "f.card_count_10m",
    "f.card_max_120m",
    "f.card_max_30m",
    "f.card_txn_15m",
    "f.cash_count_60m",
    "f.cash_max_45m",
    "f.cashouts_10m",
    "f.cp_senders_30m",
    "f.cust_amt_60m",
    "f.dev_big_60m",
    "f.dev_fail_30m",
    "f.dev_people_60m",
    "f.devices_60m",
    "f.failed_25m",
    "f.last_memo",
    "f.last_out_memo",
    "f.last_reset_method",
    "f.mins_since_device_change",
    "f.mins_since_fail",
    "f.mins_since_login",
    "f.mins_since_out",
    "f.mins_since_reset",
    "f.mins_since_sim_swap",
    "f.new_device",
    "f.out_cnt_60m",
    "f.out_new_sum_90m",
    "f.out_sum_30m_inc",
    "f.payers_60m",
    "f.senders_15m",
    "f.senders_to_cp_60m",
    "f.small_card_10m",
    "f.tr_max_60m",
    # The {N} families expand to the windows the table lists.
    "f.failed_logins_20m",
    "f.failed_logins_30m",
    "f.failed_logins_45m",
    "f.failed_logins_60m",
    "f.out_count_10m",
    "f.out_count_15m",
    "f.out_count_20m",
    "f.out_count_25m",
    "f.out_count_30m",
    "f.out_sum_15m",
    "f.out_sum_30m",
    "f.out_sum_60m",
    "f.out_sum_90m",
}

ALL_KEYWORDS = EVENT_FIELD_KEYWORDS | BUILTIN_KEYWORDS | FEATURE_KEYWORDS


def known_keywords() -> set[str]:
    """Every keyword the implementation can produce."""
    found: set[str] = set()
    for phrases in (
        L.EVENT_FIELD_PHRASES,
        L.BUILTIN_PHRASES,
        L.FEATURE_PHRASES,
    ):
        for keyword, _ in phrases:
            found.add(keyword)
    return found


def main() -> int:
    failures: list[str] = []

    known = known_keywords()

    missing = sorted(ALL_KEYWORDS - known)
    if missing:
        failures.append(
            "keywords the implementation does not know: " + ", ".join(missing)
        )

    extra = sorted(known - ALL_KEYWORDS)
    if extra:
        failures.append(
            "keywords the implementation invented: " + ", ".join(extra)
        )

    # --- every keyword must be reachable by at least one phrase ----------
    phrase_counts: dict[str, int] = {}
    for phrases in (
        L.EVENT_FIELD_PHRASES,
        L.BUILTIN_PHRASES,
        L.FEATURE_PHRASES,
    ):
        for keyword, options in phrases:
            phrase_counts[keyword] = len(options)

    for keyword in sorted(ALL_KEYWORDS):
        if phrase_counts.get(keyword, 0) == 0:
            failures.append(f"{keyword} has no phrase to reach it")

    # --- the outcome words must be the documented ones -------------------
    # REASON_WORDS is a tuple of (code, phrases) pairs.
    reason_words = {code: phrases for code, phrases in L.REASON_WORDS}
    decision_words = {code: phrases for code, phrases in L.DECISION_WORDS}

    for word, expected in (
        ("as an account takeover", "ACCOUNT_TAKEOVER"),
        ("as mule activity", "MULE_ACTIVITY"),
        ("as a social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
        ("as card testing", "CARD_TESTING"),
        ("as a dormant reactivation", "DORMANT_REACTIVATION"),
    ):
        if word not in reason_words.get(expected, ()):
            failures.append(f"reason phrase {word!r} is missing for {expected}")

    for word, expected in (
        ("approve it", "APPROVE"),
        ("hold it for the analysts", "HOLD"),
        ("decline it", "DECLINE"),
    ):
        if word not in decision_words.get(expected, ()):
            failures.append(f"decision phrase {word!r} is missing for {expected}")

    # --- a rule using every keyword family must compile ----------------
    probes = [
        (
            "event fields",
            "If the amount is 1000 Taka or more, and the customer's segment is "
            "SALARIED, and the customer's age band is 26-35, and the customer's "
            "account age days is 100, and the customer's last active days is 1, "
            "and the customer's average monthly out is 30000, and the customer's "
            "usual city is Rajshahi, and the geo is Dhaka, and the device is "
            "D-1, and the rail is NPSB, and the memo is \"invest bonus\", and "
            "the counterparty account is X-1, and the counterparty bank is "
            "Eastern Bank, and the counterparty name is Rakib, and the MFS agent "
            "is AG-1, and the card is CRD-1, and the merchant is M-1, and the "
            "merchant category is GROCERY, and the merchant country is BD, and "
            "the entry mode is ONLINE, and the biller category is ELECTRICITY, "
            "and the source is ACME, and the source country is UK, and the "
            "login succeeded, and the old device is D-0, and the new device is "
            "D-2, and the reset method is SMS_OTP, and the beneficiary account "
            "is X-2, and the beneficiary bank is Eastern Bank, and the "
            "beneficiary name is Rakib, then decline it as mule activity, and "
            "don't check any further rules.",
        ),
        (
            "built-in facts",
            "If the available balance is 1000 Taka or more, and the hour is 3, "
            "and the geo is the customer's usual city, and the amount percent of "
            "the monthly average is 50 or more, and the counterparty is new, "
            "and the first seen days is 5, and the counterparty is a confirmed "
            "fraudster, and the minutes since the beneficiary add is 10, then "
            "decline it as mule activity, and don't check any further rules.",
        ),
        (
            "features",
            "If the number of agents is 1 or more, and the number of bills is 1 "
            "or more, and the number of card payments is 1 or more, and the "
            "card count is 1 or more, and the largest card amount is 100 or "
            "more, and the cash count is 1 or more, and the cash max is 100 or "
            "more, and the number of cashouts is 1 or more, and the number of "
            "senders to the payee is 1 or more, and the customer amount is 100 "
            "or more, and the number of big device payments is 1 or more, and "
            "the number of device failures is 1 or more, and the number of "
            "people on the device is 1 or more, and the number of devices is 1 "
            "or more, and the number of failed logins is 1 or more, and the "
            "last memo is \"invest bonus\", and the last outgoing memo is "
            "\"invest bonus\", and the last reset method is SMS_OTP, and the "
            "minutes since the device change is 10, and the minutes since the "
            "failed login is 10, and the minutes since the login is 10, and the "
            "minutes since the outgoing payment is 10, and the minutes since the "
            "reset is 10, and the minutes since the SIM swap is 10, and the "
            "new device is D-2, and the outgoing count is 1 or more, and the "
            "sum of the new payees is 100 or more, and the sum of the outgoing "
            "payments is 100 or more, and the largest transfer is 100 or more, "
            "and the number of small card payments is 1 or more, then decline "
            "it as mule activity, and don't check any further rules.",
        ),
    ]

    for label, text in probes:
        try:
            compile_rule_text("R-PROBE", text)
        except Exception as exc:
            failures.append(f"{label} rule did not compile: {exc}")

    if failures:
        print("FAILURES:")
        for failure in failures:
            print(f"  - {failure}")
        return 1

    print(f"keyword table OK: {len(ALL_KEYWORDS)} keywords known and reachable")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
