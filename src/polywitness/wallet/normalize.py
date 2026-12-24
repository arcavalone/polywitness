import math
import re
from decimal import Decimal, DecimalException


def normalize_address(value):
    address = (value or "").strip().lower()
    if not re.fullmatch(r"0x[0-9a-f]{40}", address):
        raise ValueError("expected a 40-hex address beginning with 0x")
    return address


def condition(value):
    value = str(value or "").lower()
    return "0x" + value[2:] if value.startswith("\\x") else value


def combo_condition(row):
    """Return the normalized ID of a combo row, or None for an ordinary row."""
    cid = condition(row.get("condition_id"))
    if row.get("is_combo") is True or (len(cid) == 64 and cid.startswith("0x03")):
        return cid
    return None


def normalize(raw):
    row = dict(raw)
    for field in ("token_id", "combo_position_id"):
        if isinstance(row.get(field), str):
            row[field] = row[field].strip()
    row["condition_id"] = condition(row.get("condition_id"))
    row["outcome"] = str(row.get("outcome") or "").strip()
    return row


MAX_AMOUNT = 1e15
INVALID = (ValueError, TypeError, ArithmeticError, RecursionError)
SHARE_INCREMENT = Decimal("0.000001")


def numeric(value, maximum=MAX_AMOUNT, *, signed=False, exact=False):
    if isinstance(value, bool):
        raise ValueError("expected a number")
    if isinstance(value, str):
        try:
            n = Decimal(value)
        except DecimalException as exc:
            raise ValueError("expected a number") from exc
        finite = n.is_finite()
    else:
        n = float(value)
        finite = math.isfinite(n)
    if not finite:
        raise ValueError("nonfinite value")
    if n < -MAX_AMOUNT or n > MAX_AMOUNT:
        raise OverflowError("amount outside the supported range")
    if (not signed and n < 0) or n > maximum:
        raise ValueError("invalid value")
    # Text quantities must reach the share ledger before any binary rounding.
    if exact:
        return n if isinstance(n, Decimal) else Decimal(str(n))
    return float(n)
