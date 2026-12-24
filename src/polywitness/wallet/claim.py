"""Compare a claimed result with an audit, and say so when the data cannot settle it."""

from decimal import Decimal

from .breakdown import NET_LINES
from .comparison import MAX_CLOCK, valid_clock
from .normalize import INVALID, numeric

ROUNDING = Decimal("0.0000005")
UNSETTLED = {
    "invalid_claim": "The claimed amount is not a number the audit can use.",
    "incomplete_history": "The saved history is incomplete, or the audit left something out.",
    "missing_prices": "Some open shares have no usable price.",
    "no_time": "The claim has no time.",
    "missing_source": "Some shares left the wallet without a recorded source.",
    "balances_differ": (
        "The venue's balance for some shares differs from what the recorded activity leaves."
    ),
    "later_balances": (
        "The balances of some converted positions have no usable time, or changed after the claim."
    ),
    "unknown_clocks": "Some saved activity has no usable time.",
    "after_snapshot": "The claim is later than the snapshot. Collect the wallet again, then compare.",
    "later_activity": "The wallet was active between the claim and the end of the snapshot.",
    "open_prices": (
        "The claim is possible, but it depends on what the open shares were worth at that time. "
        "Those prices were not saved."
    ),
}


def exact(value):
    return Decimal(str(value))


def beyond(result, claim):
    """Is the marked net further from the claim than the audit tolerance?"""
    # The totals are sums of floats. Do not let their last digits decide.
    gap = abs(exact(result["mark_to_market_net"]) - exact(claim))
    return gap > exact(result["tolerance"]) + ROUNDING


def limits(result, when):
    """Return the lowest and highest result that any share prices could give."""
    low = high = exact(result["floor_net"])
    for market in result["cash_by_market"]["markets"]:
        settled = market["settled_at"]
        if settled is not None and settled <= when:
            low += exact(market["open_value"])
            high += exact(market["open_value"])
        else:
            # A share pays between nothing and one USDC.
            high += exact(market["open_shares"])
    return low, high


def obstacle(result, when):
    """Name the first reason why the audit and the claim cannot be compared."""
    if (
        not result["complete"]
        or not result["cash_by_market"]["agrees"]
        or any(r["reason"] != "claim_difference" for r in result["reasons"])
    ):
        return "incomplete_history"
    if result["cash_by_market"]["uncovered"]:
        return "missing_source"
    if result["cash_by_market"]["balances_differ"]:
        return "balances_differ"
    if result["mark_incomplete"] or any(
        m["unpriced"] for m in result["cash_by_market"]["markets"]
    ):
        return "missing_prices"
    if when is None:
        return "no_time"
    clock = result["venue_estimate"]["timing"]
    seen = clock["activity"]
    if clock["activity_end"] is None or seen["unknown"]:
        return "unknown_clocks"
    if when > clock["activity_end"]:
        return "after_snapshot"
    # Equal cutoffs, or a quiet period between them, cover the same cash and shares.
    if seen["after_end"] or (seen["latest"] or 0) > when:
        return "later_activity"
    if any(
        m["kind"] == "converted" and (m["held_since"] is None or m["held_since"] > when)
        for m in result["cash_by_market"]["markets"]
    ):
        return "later_balances"
    return None


def check(result, claimed, when=None):
    """Answer consistent, different or cannot_tell. Never guess a missing price."""
    if when is not None and not valid_clock(when):
        raise ValueError(f"the claim time must be Unix seconds from 1 through {MAX_CLOCK}")
    answer = dict(
        verdict="cannot_tell",
        reason=None,
        claimed_pnl=None,
        claim_timestamp=when,
        activity_end=result["venue_estimate"]["timing"]["activity_end"],
        marked_net=result["mark_to_market_net"],
        difference=None,
        lowest=None,
        highest=None,
        notes=[],
    )
    try:
        claim = numeric(claimed, signed=True, exact=True)
        answer["claimed_pnl"] = float(claim)
        answer["reason"] = obstacle(result, when)
    except INVALID:
        answer["reason"] = "invalid_claim"
    if answer["reason"] is None:
        low, high = limits(result, when)
        tolerance = exact(result["tolerance"]) + ROUNDING
        difference = exact(result["mark_to_market_net"]) - claim
        answer.update(lowest=float(low), highest=float(high), difference=float(difference))
        if not beyond(result, claim):
            answer["verdict"] = "consistent"
        elif low - tolerance <= claim <= high + tolerance:
            answer["reason"] = "open_prices"
        else:
            answer["verdict"] = "different"
    if answer["verdict"] == "consistent":
        text = "The claim matches the marked net within the audit tolerance."
    elif answer["verdict"] == "different":
        text = "No share price could make the cash floor and holdings match the claim."
    else:
        text = UNSETTLED[answer["reason"]]
    answer["message"] = text
    if answer["verdict"] == "consistent" and low != high:
        answer["notes"].append(
            "Open shares are valued at the prices saved when the wallet was collected. The match "
            "does not show what they were worth at the time of the claim."
        )
    if any(line not in NET_LINES for line in result["cash_by_market"]["lines"]):
        answer["notes"].append(
            "Rewards, rebates, separate fees, deposits and similar cash are not part of this "
            "comparison. A claim that includes them may not match."
        )
    if result["converted_events"]:
        answer["notes"].append(
            "This wallet converted positions. The venue's own profit figure can count them "
            "differently from recorded cash."
        )
    return answer
