"""The desk's vocabulary: phrase -> keyword.

Rule Language 1.7 ("How the desk speaks") fixes the conventions; this module
holds the vocabulary that turns those conventions into keyword lookups.

The desk never says a code name.  It names every fact by its meaning, and the
meaning is defined in the keyword table.  So the lexicon maps *meanings* to
keywords, and the compiler (see `compiler.py`) matches meaning-phrases against
the text.

Design notes
------------
* Every entry lists several surface forms, because "the wording is free, and it
  changes from rule to rule and from one ruleset to the next" (Rule Language 1.7).
* Order matters inside a single entry: longer, more specific phrases first, so
  that "outgoing payments" wins over "payments".
* The keyword names are exactly those of the keyword table.  Nothing here may
  introduce a keyword the table does not define: a rule that mentions something
  the table does not define reads a missing fact (Rule Language 1.6, item 5).
"""

from __future__ import annotations

# --------------------------------------------------------------------------
# Event-field facts: event.<path>
# --------------------------------------------------------------------------

# (keyword, [surface forms]).  Surface forms are matched case-insensitively
# against the normalised rule text.
EVENT_FIELD_PHRASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("event.type", ("the type of the event", "the event type")),
    ("event.amount", ("the amount", "the transaction amount", "the amount in taka")),
    ("event.account_id", ("the account", "the account id", "the sender's account",
                          "the sending account", "the customer's own account",
                          "the account of the customer")),
    ("event.customer.id", ("the customer", "the customer id", "the customer's id")),
    ("event.customer.segment", ("the customer's segment", "the segment",
                                "the customer's segment type")),
    ("event.customer.age_band", ("the customer's age band", "the age band",
                                  "the customer's age group")),
    ("event.customer.account_age_days", ("the age of the account",
                                         "the account age in days",
                                         "how old the account is in days",
                                         "the number of days since the account was opened")),
    ("event.customer.last_active_days", ("the days since the customer was last active",
                                         "the number of days since the customer was last active",
                                         "the last active days")),
    ("event.customer.avg_monthly_out", ("the average monthly outgoing amount",
                                         "the average monthly outgoing",
                                         "the customer's average monthly outgoing amount",
                                         "the monthly average outgoing amount")),
    ("event.customer.home_geo", ("the customer's home location", "the home location",
                                 "the usual city", "the customer's usual city",
                                 "the home city", "the customer's home district")),
    ("event.geo", ("the location of the transaction", "the geo", "the place",
                   "the location", "the city or district where the event was made")),
    ("event.device_id", ("the device", "the device id", "the device used")),
    ("event.rail", ("the rail", "the transfer rail", "the payment rail")),
    ("event.memo", ("the memo", "the note written by the customer",
                    "the customer's memo", "the memo written on it",
                    "the written note")),
    ("event.counterparty.account_id", ("the payee's account", "the payee account",
                                       "the receiver's account",
                                       "the counterparty account")),
    ("event.counterparty.bank", ("the payee's bank", "the payee bank")),
    ("event.counterparty.name", ("the payee's name", "the payee name")),
    ("event.counterparty.first_seen", ("the first time the customer paid the payee",
                                       "the first seen date",
                                       "the date the customer first paid the payee")),
    ("event.agent_id", ("the mfs agent", "the agent", "the agent id",
                        "the mobile financial services agent")),
    ("event.card_id", ("the card", "the card id", "the card used")),
    ("event.merchant.id", ("the merchant", "the merchant id")),
    ("event.merchant.category", ("the merchant category", "the category of the merchant",
                                 "the merchant's category",
                                 "what the merchant sells")),
    ("event.merchant.country", ("the merchant country", "the merchant's country",
                                "the country of the merchant")),
    ("event.entry_mode", ("the entry mode", "how the card was used")),
    ("event.biller_category", ("the biller category", "the kind of bill",
                               "the category of the bill")),
    ("event.source", ("the source of the salary", "the salary source",
                      "who paid the salary")),
    ("event.source_country", ("the source country", "the country the remittance came from")),
    ("event.success", ("whether the login succeeded", "whether the login was successful",
                       "if the login succeeded", "the login succeeded",
                       "whether it succeeded")),
    ("event.old_device_id", ("the old device", "the previous device",
                             "the device before the change")),
    ("event.new_device_id", ("the new device", "the device after the change")),
    ("event.method", ("the reset method", "the method of the reset",
                      "how the password was reset", "the password reset method")),
    ("event.beneficiary.account_id", ("the beneficiary account", "the saved payee's account",
                                      "the account saved as a beneficiary")),
    ("event.beneficiary.bank", ("the beneficiary's bank", "the saved payee's bank")),
    ("event.beneficiary.name", ("the beneficiary's name", "the saved payee's name")),
    ("event.ref_seq", ("the seq of the event being judged", "the referenced seq",
                       "the seq of the earlier event")),
    ("event.verdict", ("the verdict", "the analysts' verdict")),
)

# --------------------------------------------------------------------------
# Built-in facts
# --------------------------------------------------------------------------

BUILTIN_PHRASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("account.balance", ("the available balance", "the balance of the account",
                         "the account balance", "the remaining balance",
                         "the balance the customer could still spend")),
    ("txn.hour", ("the hour of the day", "the hour", "the hour of the transaction",
                  "the hour shown by the clock")),
    ("txn.geo_is_home", ("whether the location is the customer's home location",
                          "whether the event happened in the customer's home location",
                          "whether the geo is the home location",
                          "whether the location is home")),
    ("txn.amount_pct_of_monthly_avg",
     ("the amount as a percentage of the average monthly outgoing amount",
      "the amount compared to the average monthly outgoing amount",
      "the percentage of the average monthly outgoing amount")),
    ("counterparty.is_new", ("whether the payee is new",
                             "whether it is a payee the customer has never paid before",
                             "whether the payee has never been paid before",
                             "whether the payee is one the customer has never paid",
                             "whether the customer has never paid this payee",
                             "whether the payee is a new payee",
                             "whether the receiver is a new payee",
                             "a transfer to a payee they have never paid before",
                             "a transfer to a payee this customer has never paid before",
                             "a transfer to a payee the customer has never paid before",
                             "to a payee they have never paid before",
                             "to a payee this customer has never paid before",
                             "to a payee the customer has never paid before",
                             "to a payee that they have never paid before",
                             "to a payee never paid before",
                             "they have never paid before",
                             "the customer has never paid before")),
    ("counterparty.first_seen_days",
     ("how many days ago the customer first paid the payee",
      "the number of days since the customer first paid the payee",
      "the days since the customer first paid the payee",
      "the number of days ago the payee was first paid")),
    ("counterparty.confirmed_fraud",
     ("whether the payee is a confirmed fraudster",
      "whether the analysts confirmed the payee as a fraudster",
      "whether the payee has been confirmed as a fraudster",
      "whether the payee is confirmed fraud",
      "whether the payee was confirmed a fraudster")),
    ("counterparty.mins_since_beneficiary_add",
     ("how many minutes since the customer added the payee as a beneficiary",
      "the minutes since the payee was added as a beneficiary",
      "the number of minutes since the customer last added this payee as a beneficiary",
      "the minutes since the beneficiary was added")),
)

# --------------------------------------------------------------------------
# Features: f.<name>
# --------------------------------------------------------------------------

# Feature keywords are matched by their *meaning*; the desk never says the
# keyword.  Each entry: (keyword, surface forms).
FEATURE_PHRASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    # --- distinct agents
    ("f.agents_90m", ("the number of different mfs agents used in the 90 minutes before",
                      "the number of different agents in the 90 minutes before",
                      "how many different mfs agents in the 90 minutes before",
                      "the count of different mfs agents in the 90 minutes before")),
    # --- bills
    ("f.bills_20m", ("the number of bill payments in the 20 minutes before",
                     "the count of bill payments in the 20 minutes before",
                     "how many bill payments in the 20 minutes before",
                     "the number of bills paid in the 20 minutes before")),
    # --- card counts
    ("f.card_30m", ("the number of card payments on the same card in the 30 minutes before",
                    "the count of card payments in the 30 minutes before on the same card",
                    "how many card payments in the 30 minutes before on the same card")),
    ("f.card_cnt_5m", ("the number of card payments on the same card in the 5 minutes before",
                       "the count of card payments in the 5 minutes before on the same card",
                       "how many card payments in the 5 minutes before on the same card")),
    ("f.card_count_10m", ("the number of card payments on the same card in the 10 minutes before",
                          "the count of card payments in the 10 minutes before on the same card",
                          "how many card payments in the 10 minutes before on the same card")),
    ("f.card_txn_15m", ("the number of card payments on the same card in the 15 minutes before",
                        "the count of card payments in the 15 minutes before on the same card",
                        "how many card payments in the 15 minutes before on the same card")),
    # --- card maxes
    ("f.card_max_120m", ("the largest card payment on the same card in the 120 minutes before",
                         "the biggest card payment in the 120 minutes before on the same card",
                         "the maximum card payment in the 120 minutes before on the same card")),
    ("f.card_max_30m", ("the largest card payment on the same card in the 30 minutes before",
                        "the biggest card payment in the 30 minutes before on the same card",
                        "the maximum card payment in the 30 minutes before on the same card")),
    # --- small card
    ("f.small_card_10m", ("the number of card payments of at most 100 taka on the same card in the 10 minutes before",
                          "the number of small card payments on the same card in the 10 minutes before",
                          "the count of card payments of at most 100 taka on the same card in the 10 minutes before")),
    # --- cash outs
    ("f.cash_count_60m", ("the number of mfs cash-outs by the customer in the 60 minutes before",
                          "the count of mfs cash-outs in the 60 minutes before by the customer",
                          "how many mfs cash-outs in the 60 minutes before by the customer")),
    ("f.cash_max_45m", ("the largest mfs cash-out on the same account in the 45 minutes before",
                        "the biggest mfs cash-out in the 45 minutes before on the same account",
                        "the maximum mfs cash-out in the 45 minutes before on the same account")),
    ("f.cashouts_10m", ("the number of mfs cash-outs on the same account in the 10 minutes before",
                        "the count of mfs cash-outs in the 10 minutes before on the same account",
                        "how many mfs cash-outs in the 10 minutes before on the same account")),
    # --- senders to a payee
    ("f.cp_senders_30m", ("the number of different senders to the same payee in the 30 minutes before",
                           "the number of different accounts that sent to the same payee in the 30 minutes before",
                           "how many different senders to the same payee in the 30 minutes before")),
    ("f.payers_60m", ("the number of different payers of the same payee in the 60 minutes before",
                      "the number of different accounts that paid the same payee in the 60 minutes before",
                      "how many different payers of the same payee in the 60 minutes before")),
    ("f.senders_15m", ("the number of different senders to the same payee in the 15 minutes before",
                       "the number of different accounts that sent to the same payee in the 15 minutes before",
                       "how many different senders to the same payee in the 15 minutes before")),
    ("f.senders_to_cp_60m", ("the number of different senders to the same payee in the 60 minutes before",
                              "the number of different accounts that sent to the same payee in the 60 minutes before",
                              "how many different senders to the same payee in the 60 minutes before")),
    # --- customer sums / people
    ("f.cust_amt_60m", ("the total amount transferred or attempted in logins by the customer in the 60 minutes before",
                         "the sum of the amounts of the transfers and logins of the customer in the 60 minutes before",
                         "the total amount of the customer's transfers and logins in the 60 minutes before")),
    ("f.dev_people_60m", ("the number of different people who used the same device in the 60 minutes before",
                          "the number of different customers on the same device in the 60 minutes before",
                          "how many different people used the same device in the 60 minutes before")),
    ("f.devices_60m", ("the number of different devices the customer logged in from in the 60 minutes before",
                       "the number of devices the customer used to log in in the 60 minutes before",
                       "how many different devices the customer logged in from in the 60 minutes before")),
    # --- failed logins
    ("f.failed_25m", ("the number of failed logins by the customer in the 25 minutes before",
                      "the count of failed logins in the 25 minutes before by the customer",
                      "how many failed logins in the 25 minutes before by the customer")),
    ("f.failed_logins_20m", ("the number of failed logins by the customer in the 20 minutes before",
                              "the count of failed logins in the 20 minutes before by the customer",
                              "how many failed logins in the 20 minutes before by the customer")),
    ("f.failed_logins_30m", ("the number of failed logins by the customer in the 30 minutes before",
                              "the count of failed logins in the 30 minutes before by the customer",
                              "how many failed logins in the 30 minutes before by the customer")),
    ("f.failed_logins_45m", ("the number of failed logins by the customer in the 45 minutes before",
                              "the count of failed logins in the 45 minutes before by the customer",
                              "how many failed logins in the 45 minutes before by the customer",
                              "the number of failed logins in the last 45 minutes")),
    ("f.failed_logins_60m", ("the number of failed logins by the customer in the 60 minutes before",
                              "the count of failed logins in the 60 minutes before by the customer",
                              "how many failed logins in the 60 minutes before by the customer")),
    # --- device big / device fails
    ("f.dev_big_60m", ("the number of big transfers or cash-outs on the same device in the 60 minutes before",
                        "the number of transfers or cash-outs of at least 10000 taka on the same device in the 60 minutes before",
                        "how many transfers or cash-outs of at least 10000 taka on the same device in the 60 minutes before")),
    ("f.dev_fail_30m", ("the number of failed logins on the same device in the 30 minutes before",
                         "the count of failed logins in the 30 minutes before on the same device",
                         "how many failed logins in the 30 minutes before on the same device")),
    # --- outgoing counts
    ("f.out_cnt_60m", ("the number of outgoing payments from the same account in the 60 minutes before",
                        "the count of outgoing payments in the 60 minutes before from the same account",
                        "how many outgoing payments from the same account in the 60 minutes before")),
    ("f.out_count_10m", ("the number of outgoing payments from the same account in the 10 minutes before",
                          "the count of outgoing payments in the 10 minutes before from the same account",
                          "how many outgoing payments from the same account in the 10 minutes before",
                          "the number of outgoing payments in the last 10 minutes")),
    ("f.out_count_15m", ("the number of outgoing payments from the same account in the 15 minutes before",
                          "the count of outgoing payments in the 15 minutes before from the same account",
                          "how many outgoing payments from the same account in the 15 minutes before")),
    ("f.out_count_20m", ("the number of outgoing payments from the same account in the 20 minutes before",
                          "the count of outgoing payments in the 20 minutes before from the same account",
                          "how many outgoing payments from the same account in the 20 minutes before")),
    ("f.out_count_25m", ("the number of outgoing payments from the same account in the 25 minutes before",
                          "the count of outgoing payments in the 25 minutes before from the same account",
                          "how many outgoing payments from the same account in the 25 minutes before")),
    ("f.out_count_30m", ("the number of outgoing payments from the same account in the 30 minutes before",
                          "the count of outgoing payments in the 30 minutes before from the same account",
                          "how many outgoing payments from the same account in the 30 minutes before")),
    # --- outgoing sums
    ("f.out_new_sum_90m", ("the total amount of the transfers to new payees from the same account in the 90 minutes before",
                            "the sum of the amounts of the transfers to payees never paid before from the same account in the 90 minutes before",
                            "how much was sent to new payees from the same account in the 90 minutes before")),
    ("f.out_sum_30m_inc", ("the total amount of the outgoing payments from the same account in the 30 minutes before, counting this one",
                            "the sum of the amounts of the outgoing payments from the same account in the 30 minutes before including this one")),
    ("f.out_sum_15m", ("the total amount of the outgoing payments from the same account in the 15 minutes before",
                        "the sum of the amounts of the outgoing payments from the same account in the 15 minutes before",
                        "how much was sent in outgoing payments from the same account in the 15 minutes before")),
    ("f.out_sum_30m", ("the total amount of the outgoing payments from the same account in the 30 minutes before",
                        "the sum of the amounts of the outgoing payments from the same account in the 30 minutes before",
                        "how much was sent in outgoing payments from the same account in the 30 minutes before")),
    ("f.out_sum_60m", ("the total amount of the outgoing payments from the same account in the 60 minutes before",
                        "the sum of the amounts of the outgoing payments from the same account in the 60 minutes before",
                        "how much was sent in outgoing payments from the same account in the 60 minutes before")),
    ("f.out_sum_90m", ("the total amount of the outgoing payments from the same account in the 90 minutes before",
                        "the sum of the amounts of the outgoing payments from the same account in the 90 minutes before",
                        "how much was sent in outgoing payments from the same account in the 90 minutes before")),
    # --- "since" features
    ("f.mins_since_device_change", ("the minutes since the last device change",
                                     "how many minutes since the customer changed the device",
                                     "the number of minutes since the last device change",
                                     "the whole minutes since the device change")),
    ("f.mins_since_sim_swap", ("the minutes since the sim swap",
                                "how many minutes since the sim was swapped",
                                "the number of minutes since the last sim swap",
                                "the whole minutes since the sim swap",
                                "minutes since the customer's sim was swapped",
                                "minutes since the sim swap",
                                "the customer's sim was swapped",
                                "the customer's latest sim swap",
                                "the latest sim swap",
                                "the sim was swapped",
                                "their sim was swapped",
                                "their latest sim swap",
                                "the customer's sim card was swapped",
                                "the customer's sim was replaced",
                                "the sim swap")),
    ("f.mins_since_reset", ("the minutes since the last password reset",
                             "how many minutes since the password was reset",
                             "the number of minutes since the last password reset")),
    ("f.mins_since_out", ("the minutes since the last outgoing payment",
                           "how many minutes since the last outgoing payment",
                           "the number of minutes since the last outgoing payment")),
    ("f.mins_since_fail", ("the minutes since the last failed login",
                            "how many minutes since the last failed login",
                            "the number of minutes since the last failed login")),
    ("f.mins_since_login", ("the minutes since the last successful login",
                             "how many minutes since the last successful login",
                             "the number of minutes since the last successful login")),
    # --- latest-value features
    ("f.last_memo", ("the memo of the last transfer on the same account",
                      "the memo of the most recent transfer from the same account",
                      "the most recent transfer's memo on the same account")),
    ("f.last_out_memo", ("the memo of the last outgoing payment on the same account",
                          "the memo of the most recent outgoing payment from the same account",
                          "the most recent outgoing payment's memo on the same account")),
    ("f.last_reset_method", ("the method of the last password reset",
                              "the method of the most recent password reset")),
    # "f.new_device -- The event.new_device_id of the latest earlier event
    # among the device changes (DEVICE_CHANGE) of the same customer."
    ("f.new_device", ("the new device of the last device change",
                       "the new device id of the most recent device change",
                       "the device the customer changed to last",
                       "the new device from the last device change")),
    # "f.tr_max_60m -- Largest event.amount among the earlier transfers
    # (TRANSFER) of the same account (account_id), whose time is in the 60
    # minutes before this event.  Missing if none."
    ("f.tr_max_60m", ("the largest transfer on the same account in the 60 minutes before",
                      "the biggest transfer from the same account in the 60 minutes before",
                      "the maximum transfer on the same account in the 60 minutes before")),
)

# --------------------------------------------------------------------------
# Published enum values said in plain words (Rule Language 1.7).
# --------------------------------------------------------------------------

ENUM_PHRASES: tuple[tuple[Any, tuple[str, ...]], ...] = (
    ("NPSB", ("npsb",)),
    ("BEFTN", ("beftn",)),
    ("RTGS", ("rtgs",)),
    ("INTERNAL", ("internal",)),
    ("STUDENT", ("student", "students")),
    ("SALARIED", ("salaried", "salaried customers", "salary customers")),
    ("BUSINESS", ("business", "business customers")),
    ("ELDERLY", ("elderly", "elderly customers", "old customers")),
    ("EXPAT_FAMILY", ("expat family", "expatriate families", "expat families")),
    ("GENERAL", ("general", "general customers")),
    ("18-25", ("aged 18 to 25", "between 18 and 25", "18 to 25")),
    ("26-35", ("aged 26 to 35", "between 26 and 35", "26 to 35")),
    ("36-45", ("aged 36 to 45", "between 36 and 45", "36 to 45")),
    ("46-59", ("aged 46 to 59", "between 46 and 59", "46 to 59")),
    ("60+", ("aged 60 or more", "aged 60 or older", "60 or more", "60 and above",
             "60 plus")),
    ("ONLINE", ("online",)),
    ("POS", ("point of sale", "pos", "at a point of sale")),
    ("BD", ("bd", "bangladesh")),
)

# --------------------------------------------------------------------------
# Outcome vocabulary (Rule Language 1.7 "Outcome words").
# --------------------------------------------------------------------------

DECISION_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("APPROVE", ("approve it", "approve", "allow it")),
    ("HOLD", ("hold it for the analysts", "hold it", "hold")),
    ("DECLINE", ("decline it", "decline", "reject it", "block it")),
)

REASON_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ACCOUNT_TAKEOVER", ("as an account takeover", "as account takeover",
                           "for an account takeover", "as an account take-over",
                           "as an account takeover fraud")),
    ("MULE_ACTIVITY", ("as mule activity", "as a mule", "as mule activity fraud",
                       "for mule activity")),
    ("SOCIAL_ENGINEERING_SCAM", ("as a social engineering scam", "as social engineering scam",
                                  "as a social engineering scam fraud",
                                  "for a social engineering scam")),
    ("CARD_TESTING", ("as card testing", "as card testing fraud", "for card testing")),
    ("DORMANT_REACTIVATION", ("as a dormant reactivation", "as dormant reactivation",
                               "as dormant account reactivation",
                               "for a dormant reactivation")),
    ("NONE", ("with no fraud reason", "with no reason", "and no fraud reason")),
)

FREEZE_WORDS = ("freeze the account", "freeze that account", "and freeze the account")
STOP_TRUE_WORDS = ("don't check any further rules", "do not check any further rules",
                   "don't check any more rules", "do not check any more rules",
                   "don't check other rules", "don't check any further rule",
                   "stop checking rules", "don't evaluate any further rules",
                   "do not evaluate any further rules")
STOP_FALSE_WORDS = ("keep checking the rest", "keep checking the other rules",
                    "keep checking the remaining rules", "continue checking the rest",
                    "keep checking the rest of the rules")
