"""Constants drawn directly from the Night Watch problem statement and rule language.

Nothing in this module is invented: every name here appears in
`Night_Watch_Problem_Statement.pdf` or `Night_Watch_Rule_Language.pdf`.
"""

from __future__ import annotations

# ---------------------------------------------------------------- event types

EVENT_TYPES = frozenset(
    {
        "ANALYST_VERDICT",
        "BENEFICIARY_ADD",
        "BILL_PAY",
        "CARD_TXN",
        "DEVICE_CHANGE",
        "LOGIN",
        "MFS_CASHOUT",
        "PASSWORD_RESET",
        "REMITTANCE_IN",
        "RULES_UPDATE",
        "SALARY_CREDIT",
        "SESSION_END",
        "SESSION_START",
        "SIM_SWAP",
        "TRANSFER",
    }
)

# Events that bring money INTO an account (Problem Statement 10.1).
MONEY_IN_TYPES = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})

# Events that take money OUT of the customer's account (Problem Statement 10.1).
# "Every other event type that carries an amount takes money out".
MONEY_OUT_TYPES = frozenset(
    {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
)

# The four kinds the desk always names together when it says "outgoing payments".
OUTGOING_TYPES = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

# Events that carry an `amount` at all.
MONEY_TYPES = MONEY_IN_TYPES | MONEY_OUT_TYPES

# Session-control event types, named for convenience.
SESSION_START = "SESSION_START"
SESSION_END = "SESSION_END"
RULES_UPDATE = "RULES_UPDATE"
ANALYST_VERDICT = "ANALYST_VERDICT"

# Events that reach the rule engine (step 4 of Problem Statement 10.2).
# Money-out events do; money-in events do not ("No rules"); other events do not.
RULE_REACHING_TYPES = MONEY_OUT_TYPES

# ---------------------------------------------------------------- enums

RAILS = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
SEGMENTS = frozenset(
    {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
)
AGE_BANDS = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})
ENTRY_MODES = frozenset({"ONLINE", "POS"})
VERDICTS = frozenset({"FRAUD", "LEGIT"})

DECISIONS = frozenset({"APPROVE", "HOLD", "DECLINE", "ACK"})

# Problem Statement 8.3 -- fraud families.
FRAUD_REASONS = (
    "ACCOUNT_TAKEOVER",
    "MULE_ACTIVITY",
    "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING",
    "DORMANT_REACTIVATION",
)
# Problem Statement 8.3 -- system codes (set by the pipeline, never by rules).
SYSTEM_REASONS = (
    "ACCOUNT_FROZEN",
    "INSUFFICIENT_FUNDS",
    "HOLD_CAPACITY_EXCEEDED",
)
ALL_REASONS = frozenset(FRAUD_REASONS) | frozenset(SYSTEM_REASONS) | {"NONE"}

# ---------------------------------------------------------------- errors

ERROR_STATUS = {
    "MALFORMED_JSON": 400,
    "MISSING_FIELD": 400,
    "INVALID_FIELD": 400,
    "UNKNOWN_TYPE": 400,
    "UNKNOWN_SESSION": 400,
    "UNKNOWN_ACCOUNT": 400,
    "PAYLOAD_MISMATCH": 409,
    "STALE_SEQ": 409,
    "COMPILATION_FAILED": 422,
}

# ---------------------------------------------------------------- required fields

# Per-type required fields besides the envelope (Problem Statement 7.3).
REQUIRED_FIELDS_BY_TYPE: dict[str, tuple[str, ...]] = {
    "ANALYST_VERDICT": ("ref_seq", "verdict"),
    "BENEFICIARY_ADD": ("customer", "beneficiary"),
    "BILL_PAY": ("customer", "account_id", "amount", "biller_category"),
    "CARD_TXN": (
        "customer",
        "account_id",
        "amount",
        "card_id",
        "merchant",
        "entry_mode",
    ),
    "DEVICE_CHANGE": ("customer", "old_device_id", "new_device_id"),
    "LOGIN": ("customer", "device_id", "geo", "success"),
    "MFS_CASHOUT": ("customer", "account_id", "amount", "agent_id", "geo"),
    "PASSWORD_RESET": ("customer", "device_id", "method"),
    "REMITTANCE_IN": ("customer", "account_id", "amount", "source_country"),
    "RULES_UPDATE": ("rules",),
    "SALARY_CREDIT": ("customer", "account_id", "amount", "source"),
    "SESSION_END": (),
    "SESSION_START": ("config",),
    "SIM_SWAP": ("customer",),
    "TRANSFER": (
        "customer",
        "account_id",
        "amount",
        "rail",
        "device_id",
        "geo",
        "counterparty",
    ),
}

# Envelope fields required on every event (Problem Statement 7.2).
ENVELOPE_FIELDS = ("session_id", "seq", "type", "ts", "received_at")

# `memo` is the one optional field (Problem Statement 7.3).
OPTIONAL_FIELDS = frozenset({"memo"})

# Required sub-fields of the nested blocks (Problem Statement 7.5-7.6).
REQUIRED_CUSTOMER_FIELDS = (
    "id",
    "segment",
    "age_band",
    "account_age_days",
    "last_active_days",
    "avg_monthly_out",
    "home_geo",
)
REQUIRED_COUNTERPARTY_FIELDS = ("account_id", "bank", "name", "first_seen")
REQUIRED_BENEFICIARY_FIELDS = ("account_id", "bank", "name")
REQUIRED_MERCHANT_FIELDS = ("id", "category", "country")
REQUIRED_CONFIG_FIELDS = (
    "night_start",
    "night_end",
    "hold_capacity_per_hour",
    "gap_timeout_ms",
    "accounts",
    "rules",
)

# ---------------------------------------------------------------- operator table

COMPARISON_OPS = frozenset({"eq", "neq", "gt", "gte", "lt", "lte"})
SET_OPS = frozenset({"in", "not_in"})
LIST_OPS = frozenset({"contains_any"})
MISSING_OPS = frozenset({"is_missing"})
ALL_OPS = COMPARISON_OPS | SET_OPS | LIST_OPS | MISSING_OPS

# ---------------------------------------------------------------- time

# All timestamps are Bangladesh time (UTC+06:00).
BD_TZ_OFFSET_HOURS = 6
