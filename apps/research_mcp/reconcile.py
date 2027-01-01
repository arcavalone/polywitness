"""Recheck an accounting identity without upgrading it to proof of a return."""

import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

MICRO = Decimal("0.000001")
DEBITS = {"BUY", "SPLIT"}
CREDITS = {"SELL", "MERGE", "REDEEM", "CONVERSION"}


def usd(value):
    if type(value) not in (str, int, float, Decimal) or len(str(value)) > 90:
        raise ValueError("A numeric USD amount is required.")
    try:
        with localcontext() as ctx:
            ctx.prec = 48
            value = Decimal(str(value))
            if not value.is_finite() or abs(value) > 10**15:
                raise ValueError("Amount out of range.")
            return value.quantize(MICRO, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError("A finite USD amount is required.") from exc


def diff(total, *parts):
    if total is None or not parts or None in parts:
        return None
    return format(usd(total) - sum(map(usd, parts)), "f")


def components(reading):
    pnl = reading["position_pnl"]
    return dict(
        position_less_components_usd=diff(
            pnl, reading.get("realized_pnl"), reading.get("unrealized_pnl")
        ),
        economic_less_position_and_income_usd=diff(
            reading.get("economic_pnl"), pnl, reading.get("wallet_income")
        ),
        net_fee_debit_usd=format(-usd(reading["fees_paid"]), "f")
        if "fees_paid" in reading
        else None,
        scope="Rounded to micro-USDC. Venue fields only. A null gap means missing inputs. Fees include refunds and are never deducted again.",
    )


def audit_bridge(result):
    """Use the existing verifier and its cutoffs, tolerances and vetoes verbatim."""
    estimate = result["venue_estimate"]
    timing = estimate["timing"]["status"]
    reasons = sorted({item["reason"] for item in result["reasons"]})
    complete = result["complete"] and not (
        result["incomplete_walk_warning"] or result["mark_incomplete"]
    )
    cash = result["floor_net"]
    mark = result["mark_value"]
    marked = result["mark_to_market_net"]
    basis = result.get("ordinary_reconciliation", result)
    comparable = complete and timing == "same_cutoff"
    claim = result.get("claimed_pnl") if comparable else None
    positions = estimate.get("position_pnl")
    return dict(
        timing=timing,
        eligible_for_comparison=comparable and claim is not None,
        reasons=reasons,
        complete_inputs=complete,
        cash_plus_marks_residual_usd=diff(marked, cash, mark),
        ordinary_less_share_method_usd=diff(basis["cash_flow_net"], basis["share_weighted_net"])
        if complete
        else None,
        marked_less_claim_usd=diff(marked, claim),
        positions_less_claim_usd=diff(positions, claim),
        marked_less_positions_usd=diff(marked, positions) if complete else None,
        position_limitation=estimate.get("unavailable"),
        scope="Signed USD gaps rounded to six places. See claim_check for the verdict. Overlapping positions, conversions and fee estimates are never added to the cash total.",
    )


def frozen_receipt(data):
    """Offline comparison for pre-existing segmented activity & position summaries.

    Recompute from bucket totals, never raw claims about underlying data quality.
    The study's discrepancy threshold is a triage aid, separate from claim_check.
    """
    buckets = data["activity_dollars"]
    if not buckets or set(buckets) - DEBITS - CREDITS:
        raise ValueError("Unknown cash line.")
    counts = data["counts"]
    if (
        data["complete"] is not True
        or data["holes"] != []
        or not {"OPEN", "CLOSED"} <= data["position_check"].keys()
        or any(type(n) is not int or n < 0 for n in counts.values())
        or not counts
        or sum(counts.values()) != data["rows"]
    ):
        raise ValueError("Incomplete receipt.")
    needed = {k for k in CREDITS | DEBITS if counts.get(k, 0)}
    if needed - buckets.keys() or (
        counts.get("TRADE") and not ({"BUY", "SELL"} & buckets.keys())
    ):
        raise ValueError("Missing cash lines.")
    clocks = [data[k] for k in ("start", "end", "asof")]
    # fromisoformat silently truncates extra digits, which could hide a cutoff mismatch.
    if any(re.search(r"[.,][0-9]{7}", value) for value in clocks):
        raise ValueError("Observation clocks exceed microsecond precision.")
    start, end, venue_time = map(datetime.fromisoformat, clocks)
    if any(t.tzinfo is None for t in (start, end, venue_time)) or end < start:
        raise ValueError("Invalid observation clocks.")
    cash = sum(usd(v) * (-1 if k in DEBITS else 1) for k, v in buckets.items())
    marked = cash + usd(data["open_mark"])
    venue = usd(data["venue"])
    positions = usd(data["dedup_position_sum"])
    threshold = max(Decimal(50), abs(venue) * Decimal(".02"))
    checks = dict(
        cash=cash, marked=marked, marked_gap=marked - venue, dedup_gap=positions - venue
    )
    for key, computed in checks.items():
        if abs(usd(data[key]) - computed) > MICRO:
            raise ValueError("Receipt totals disagree.")
    delta = venue_time - end
    seconds = delta.days * 86400 + delta.seconds
    return dict(
        **checks,
        venue=venue,
        positions=positions,
        threshold=threshold,
        material=abs(marked - venue) > threshold,
        position_material=abs(positions - venue) > threshold,
        cutoff_seconds=seconds
        if not delta.microseconds
        else Decimal(seconds) + Decimal(delta.microseconds) / 1000000,
        same_cutoff=venue_time == end,
        incomplete_positions=data["missing_positions"] > 0,
        count_disagreement=data["raw_trade_delta"] != 0,
        overlap=data["position_check"]["overlap_or_closed_duplicate"] > 0,
        conversions=counts.get("CONVERSION", 0) > 0,
        orphan_payments=data["orphan_count"] > 0,
    )
