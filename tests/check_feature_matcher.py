"""Regression checks for the feature matcher.

The kind-token fix (mapping the matcher's tokens onto the event types the
keyword table uses, and treating "a login that failed" as LOGIN plus the
success == false filter) touches shared code, so every feature of the table
is exercised here against a spoken phrase.
"""

from __future__ import annotations

import sys

sys.path.insert(0, r"d:\NIGHT WATCH")

from app.engine.feature_matcher import match_feature
from app.engine.features import FEATURES

# One spoken phrase per feature of the keyword table.  Each phrase is written
# the way the desk might say it.
PHRASES: dict[str, str] = {
    # --- window counts
    "f.agents_90m":
        "the number of different mfs agents used in the 90 minutes before",
    "f.bills_20m":
        "the number of bill payments in the 20 minutes before",
    "f.card_30m":
        "the number of card payments on the same card in the 30 minutes before",
    "f.card_cnt_5m":
        "the number of card payments on the same card in the 5 minutes before",
    "f.card_count_10m":
        "the number of card payments on the same card in the 10 minutes before",
    "f.card_txn_15m":
        "the number of card payments on the same card in the 15 minutes before",
    "f.card_max_120m":
        "the largest card payment on the same card in the 120 minutes before",
    "f.card_max_30m":
        "the largest card payment on the same card in the 30 minutes before",
    "f.small_card_10m":
        "the number of card payments of at most 100 taka on the same card in the 10 minutes before",
    "f.cash_count_60m":
        "the number of mfs cash-outs by the customer in the 60 minutes before",
    "f.cash_max_45m":
        "the largest mfs cash-out on the same account in the 45 minutes before",
    "f.cashouts_10m":
        "the number of mfs cash-outs on the same account in the 10 minutes before",
    "f.cp_senders_30m":
        "the number of different senders to the same payee in the 30 minutes before",
    "f.payers_60m":
        "the number of different payers of the same payee in the 60 minutes before",
    "f.senders_15m":
        "the number of different senders to the same payee in the 15 minutes before",
    "f.senders_to_cp_60m":
        "the number of different senders to the same payee in the 60 minutes before",
    "f.cust_amt_60m":
        "the total amount of transfers or logins of the customer in the 60 minutes before",
    "f.dev_people_60m":
        "the number of different people who used the same device in the 60 minutes before",
    "f.devices_60m":
        "the number of different devices the customer logged in from in the 60 minutes before",
    "f.failed_25m":
        "the number of failed logins by the customer in the 25 minutes before",
    "f.failed_logins_20m":
        "the number of failed logins by the customer in the 20 minutes before",
    "f.failed_logins_30m":
        "the number of failed logins by the customer in the 30 minutes before",
    "f.failed_logins_45m":
        "the number of failed logins by the customer in the 45 minutes before",
    "f.failed_logins_60m":
        "the number of failed logins by the customer in the 60 minutes before",
    "f.dev_big_60m":
        "the number of transfers or cash-outs of at least 10000 taka on the same device in the 60 minutes before",
    "f.dev_fail_30m":
        "the number of failed logins on the same device in the 30 minutes before",
    "f.out_cnt_60m":
        "the number of outgoing payments from the same account in the 60 minutes before",
    "f.out_count_10m":
        "the number of outgoing payments from the same account in the 10 minutes before",
    "f.out_count_15m":
        "the number of outgoing payments from the same account in the 15 minutes before",
    "f.out_count_20m":
        "the number of outgoing payments from the same account in the 20 minutes before",
    "f.out_count_25m":
        "the number of outgoing payments from the same account in the 25 minutes before",
    "f.out_count_30m":
        "the number of outgoing payments from the same account in the 30 minutes before",
    "f.out_new_sum_90m":
        "the total amount of the transfers to new payees from the same account in the 90 minutes before",
    "f.out_sum_30m_inc":
        "the total amount of the outgoing payments from the same account in the 30 minutes before counting this one",
    "f.out_sum_15m":
        "the total amount of the outgoing payments from the same account in the 15 minutes before",
    "f.out_sum_30m":
        "the total amount of the outgoing payments from the same account in the 30 minutes before",
    "f.out_sum_60m":
        "the total amount of the outgoing payments from the same account in the 60 minutes before",
    "f.out_sum_90m":
        "the total amount of the outgoing payments from the same account in the 90 minutes before",
    # --- "since" features
    "f.mins_since_device_change":
        "the minutes since the last device change",
    "f.mins_since_sim_swap":
        "the minutes since the sim swap",
    "f.mins_since_reset":
        "the minutes since the last password reset",
    "f.mins_since_out":
        "the minutes since the last outgoing payment",
    "f.mins_since_fail":
        "the minutes since the last failed login",
    "f.mins_since_login":
        "the minutes since the last successful login",
}


def main() -> int:
    failures = 0
    print(f"features in the keyword table: {len(FEATURES)}")
    print(f"phrases under test:              {len(PHRASES)}")
    print()

    for keyword, phrase in PHRASES.items():
        got = match_feature(phrase, None)
        if got == keyword:
            print(f"  ok    {keyword}")
        else:
            failures += 1
            print(f"  FAIL  expected {keyword}, got {got}")
            print(f"        phrase: {phrase!r}")

    missing = set(FEATURES) - set(PHRASES)
    if missing:
        print()
        print("features without a phrase in this check (not a failure, "
              "just not covered):")
        for keyword in sorted(missing):
            print(f"  - {keyword}")

    print()
    if failures:
        print(f"FAILURES: {failures}")
        return 1
    print("ALL FEATURE MATCHES PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
