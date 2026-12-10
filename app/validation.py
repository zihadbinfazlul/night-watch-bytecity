"""Request validation -> the 400 / 409 error codes of Problem Statement 8.4.

Order matters.  The statement says "Each invalid test event has exactly one
problem", so we report the *first* problem we find, scanning the request in a
fixed, documented order:

    1. envelope shape          -> MALFORMED_JSON / MISSING_FIELD / INVALID_FIELD
    2. event type              -> UNKNOWN_TYPE
    3. session existence       -> UNKNOWN_SESSION
    4. per-type required fields-> MISSING_FIELD
    5. field types / values    -> INVALID_FIELD
    6. account membership      -> UNKNOWN_ACCOUNT
"""

from __future__ import annotations

from typing import Any, Mapping

from .constants import (
    AGE_BANDS,
    ENTRY_MODES,
    ENVELOPE_FIELDS,
    EVENT_TYPES,
    OPTIONAL_FIELDS,
    RAILS,
    REQUIRED_BENEFICIARY_FIELDS,
    REQUIRED_CONFIG_FIELDS,
    REQUIRED_COUNTERPARTY_FIELDS,
    REQUIRED_CUSTOMER_FIELDS,
    REQUIRED_FIELDS_BY_TYPE,
    REQUIRED_MERCHANT_FIELDS,
    SEGMENTS,
    VERDICTS,
)
from .timeline import MalformedTimestamp, parse_timestamp


class ApiError(Exception):
    """An error response: an HTTP status plus a machine-readable code."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def _err(status: int, code: str) -> ApiError:
    return ApiError(status, code)


def _is_int(value: Any) -> bool:
    # JSON booleans are not numbers (Rule Language 1.4: "booleans are not numbers").
    return isinstance(value, int) and not isinstance(value, bool)


def _is_str(value: Any) -> bool:
    return isinstance(value, str)


def _is_nonneg_int(value: Any) -> bool:
    return _is_int(value) and value >= 0


def _missing(obj: Any, key: str) -> bool:
    """A field is absent, or present with the value null (8.4 MISSING_FIELD)."""
    return not isinstance(obj, Mapping) or key not in obj or obj[key] is None


# --------------------------------------------------------------------------
# envelope
# --------------------------------------------------------------------------


def validate_envelope(event: Mapping[str, Any]) -> None:
    for field in ENVELOPE_FIELDS:
        if _missing(event, field):
            raise _err(400, "MISSING_FIELD")

    if not _is_str(event["session_id"]) or not event["session_id"]:
        raise _err(400, "INVALID_FIELD")
    if not _is_int(event["seq"]) or event["seq"] < 1:
        raise _err(400, "INVALID_FIELD")
    if not _is_str(event["type"]):
        raise _err(400, "INVALID_FIELD")
    try:
        parse_timestamp(event["ts"])
    except MalformedTimestamp:
        raise _err(400, "INVALID_FIELD") from None
    try:
        parse_timestamp(event["received_at"])
    except MalformedTimestamp:
        raise _err(400, "INVALID_FIELD") from None

    # Problem Statement 7.2: received_at is "When the bank's server received
    # it.  Never earlier than ts".  An earlier received_at is an impossible
    # value.
    if parse_timestamp(event["received_at"]) < parse_timestamp(event["ts"]):
        raise _err(400, "INVALID_FIELD")


def validate_type(event: Mapping[str, Any]) -> None:
    if event["type"] not in EVENT_TYPES:
        raise _err(400, "UNKNOWN_TYPE")


# --------------------------------------------------------------------------
# per-type field checks
# --------------------------------------------------------------------------


def _validate_customer(customer: Any) -> None:
    if not isinstance(customer, Mapping):
        raise _err(400, "INVALID_FIELD")
    for field in REQUIRED_CUSTOMER_FIELDS:
        if _missing(customer, field):
            raise _err(400, "MISSING_FIELD")
    if not _is_str(customer["id"]) or not customer["id"]:
        raise _err(400, "INVALID_FIELD")
    if customer["segment"] not in SEGMENTS:
        raise _err(400, "INVALID_FIELD")
    if customer["age_band"] not in AGE_BANDS:
        raise _err(400, "INVALID_FIELD")
    for field in ("account_age_days", "last_active_days", "avg_monthly_out"):
        if not _is_nonneg_int(customer[field]):
            raise _err(400, "INVALID_FIELD")
    if not _is_str(customer["home_geo"]):
        raise _err(400, "INVALID_FIELD")


def _validate_counterparty(cp: Any) -> None:
    if not isinstance(cp, Mapping):
        raise _err(400, "INVALID_FIELD")
    for field in REQUIRED_COUNTERPARTY_FIELDS:
        # "first_seen is a date or null; the key itself is required."  A null
        # first_seen means "a payee this customer has never paid before", so
        # null is a legal value for that one field.
        if field not in cp:
            raise _err(400, "MISSING_FIELD")
        if field == "first_seen":
            continue
        if _missing(cp, field):
            raise _err(400, "MISSING_FIELD")
    if not _is_str(cp["account_id"]) or not cp["account_id"]:
        raise _err(400, "INVALID_FIELD")
    if not _is_str(cp["bank"]) or not _is_str(cp["name"]):
        raise _err(400, "INVALID_FIELD")
    # first_seen is a date or null; the key itself is required.
    if cp["first_seen"] is not None and not _is_str(cp["first_seen"]):
        raise _err(400, "INVALID_FIELD")
    if cp["first_seen"] is not None:
        from .timeline import parse_date

        try:
            parse_date(cp["first_seen"])
        except MalformedTimestamp:
            raise _err(400, "INVALID_FIELD") from None


def _validate_beneficiary(b: Any) -> None:
    if not isinstance(b, Mapping):
        raise _err(400, "INVALID_FIELD")
    for field in REQUIRED_BENEFICIARY_FIELDS:
        if _missing(b, field):
            raise _err(400, "MISSING_FIELD")
    for field in REQUIRED_BENEFICIARY_FIELDS:
        if not _is_str(b[field]):
            raise _err(400, "INVALID_FIELD")


def _validate_merchant(m: Any) -> None:
    if not isinstance(m, Mapping):
        raise _err(400, "INVALID_FIELD")
    for field in REQUIRED_MERCHANT_FIELDS:
        if _missing(m, field):
            raise _err(400, "MISSING_FIELD")
    for field in REQUIRED_MERCHANT_FIELDS:
        if not _is_str(m[field]):
            raise _err(400, "INVALID_FIELD")


def _validate_amount(amount: Any) -> None:
    if not _is_int(amount) or amount <= 0:
        raise _err(400, "INVALID_FIELD")


def _validate_account_id(value: Any) -> None:
    if not _is_str(value) or not value:
        raise _err(400, "INVALID_FIELD")


def validate_type_fields(event: Mapping[str, Any]) -> None:
    """Check the fields that belong to this event's type."""
    etype = event["type"]
    for field in REQUIRED_FIELDS_BY_TYPE.get(etype, ()):
        if field not in OPTIONAL_FIELDS and _missing(event, field):
            raise _err(400, "MISSING_FIELD")

    if "customer" in REQUIRED_FIELDS_BY_TYPE.get(etype, ()):
        _validate_customer(event.get("customer"))

    if etype in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY",
                 "SALARY_CREDIT", "REMITTANCE_IN"):
        _validate_amount(event.get("amount"))
    if etype in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY",
                 "SALARY_CREDIT", "REMITTANCE_IN"):
        _validate_account_id(event.get("account_id"))

    if etype == "TRANSFER":
        if event.get("rail") not in RAILS:
            raise _err(400, "INVALID_FIELD")
        for field in ("device_id", "geo"):
            if not _is_str(event.get(field)):
                raise _err(400, "INVALID_FIELD")
        _validate_counterparty(event.get("counterparty"))
        if "memo" in event and event["memo"] is not None:
            if not _is_str(event["memo"]):
                raise _err(400, "INVALID_FIELD")

    if etype == "MFS_CASHOUT":
        for field in ("agent_id", "geo"):
            if not _is_str(event.get(field)):
                raise _err(400, "INVALID_FIELD")
        if "memo" in event and event["memo"] is not None:
            if not _is_str(event["memo"]):
                raise _err(400, "INVALID_FIELD")

    if etype == "CARD_TXN":
        if not _is_str(event.get("card_id")):
            raise _err(400, "INVALID_FIELD")
        if event.get("entry_mode") not in ENTRY_MODES:
            raise _err(400, "INVALID_FIELD")
        _validate_merchant(event.get("merchant"))

    if etype == "BILL_PAY":
        if not _is_str(event.get("biller_category")):
            raise _err(400, "INVALID_FIELD")

    if etype == "SALARY_CREDIT":
        if not _is_str(event.get("source")):
            raise _err(400, "INVALID_FIELD")

    if etype == "REMITTANCE_IN":
        if not _is_str(event.get("source_country")):
            raise _err(400, "INVALID_FIELD")

    if etype == "LOGIN":
        for field in ("device_id", "geo"):
            if not _is_str(event.get(field)):
                raise _err(400, "INVALID_FIELD")
        if not isinstance(event.get("success"), bool):
            raise _err(400, "INVALID_FIELD")

    if etype == "DEVICE_CHANGE":
        for field in ("old_device_id", "new_device_id"):
            if not _is_str(event.get(field)):
                raise _err(400, "INVALID_FIELD")

    if etype == "PASSWORD_RESET":
        for field in ("device_id", "method"):
            if not _is_str(event.get(field)):
                raise _err(400, "INVALID_FIELD")

    if etype == "BENEFICIARY_ADD":
        _validate_beneficiary(event.get("beneficiary"))

    if etype == "ANALYST_VERDICT":
        if not _is_int(event.get("ref_seq")) or event["ref_seq"] < 1:
            raise _err(400, "INVALID_FIELD")
        if event.get("verdict") not in VERDICTS:
            raise _err(400, "INVALID_FIELD")

    if etype == "SESSION_START":
        _validate_config(event.get("config"))

    if etype == "RULES_UPDATE":
        _validate_ruleset(event.get("rules"))


def _validate_config(config: Any) -> None:
    if not isinstance(config, Mapping):
        raise _err(400, "INVALID_FIELD")
    for field in REQUIRED_CONFIG_FIELDS:
        if _missing(config, field):
            raise _err(400, "MISSING_FIELD")
    for field in ("night_start", "night_end"):
        try:
            parse_timestamp(config[field])
        except MalformedTimestamp:
            raise _err(400, "INVALID_FIELD") from None
    for field in ("hold_capacity_per_hour", "gap_timeout_ms"):
        if not _is_nonneg_int(config[field]):
            raise _err(400, "INVALID_FIELD")
    accounts = config["accounts"]
    if not isinstance(accounts, list):
        raise _err(400, "INVALID_FIELD")
    for account in accounts:
        if not isinstance(account, Mapping):
            raise _err(400, "INVALID_FIELD")
        for field in ("account_id", "customer_id"):
            if _missing(account, field):
                raise _err(400, "MISSING_FIELD")
            if not _is_str(account[field]):
                raise _err(400, "INVALID_FIELD")
        if _missing(account, "balance"):
            raise _err(400, "MISSING_FIELD")
        if not _is_int(account["balance"]):
            raise _err(400, "INVALID_FIELD")


def _validate_ruleset(ruleset: Any) -> None:
    """Structural sanity only.  The statement says rulesets from the grader are
    always well-formed, so we never reject a well-formed one."""
    if not isinstance(ruleset, Mapping):
        raise _err(400, "INVALID_FIELD")
    if "version" not in ruleset or "default" not in ruleset or "rules" not in ruleset:
        raise _err(400, "MISSING_FIELD")
    default = ruleset["default"]
    if not isinstance(default, Mapping):
        raise _err(400, "INVALID_FIELD")
    for field in ("decision", "reason"):
        if _missing(default, field):
            raise _err(400, "MISSING_FIELD")
    if not isinstance(ruleset["rules"], list):
        raise _err(400, "INVALID_FIELD")
    for rule in ruleset["rules"]:
        if not isinstance(rule, Mapping):
            raise _err(400, "INVALID_FIELD")
        for field in ("id", "priority", "enabled", "text"):
            if _missing(rule, field):
                raise _err(400, "MISSING_FIELD")
        if not _is_str(rule["id"]) or not _is_int(rule["priority"]):
            raise _err(400, "INVALID_FIELD")
        if not isinstance(rule["enabled"], bool) or not _is_str(rule["text"]):
            raise _err(400, "INVALID_FIELD")
