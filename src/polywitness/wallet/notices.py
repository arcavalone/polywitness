"""Plain-language audit warnings. The dashboard carries the same two tables."""

from collections import Counter

SOURCES = {
    "activity": "Wallet activity",
    "trades": "Trade history",
    "positions": "Open positions",
    "closed_positions": "Closed positions",
    "markets": "Market data",
    "events": "Conversion events",
    "combo_activity": "Combo activity",
    "combo_positions": "Combo positions",
    "default_fee_rate": "Default fee rate",
    "price": "Fill prices",
    "claimed_pnl": "Claimed profit or loss",
}
REASONS = {
    "unreadable_file": ("Wallet files", "The saved file could not be read"),
    "partial_walk": ("Wallet snapshot", "Collection is incomplete"),
    "earlier_snapshot": (
        "Wallet snapshot",
        "Earlier rows kept on disk and excluded from this audit",
    ),
    "legacy_receipt": ("Wallet snapshot", "Collect again to update this older snapshot"),
    "generation_changed": ("Wallet snapshot", "The saved files changed during verification"),
    "stored_history_mismatch": (
        "Wallet history",
        "The saved rows differ from the collection receipt",
    ),
    "snapshot_in_progress": ("Wallet snapshot", "Collection is still in progress"),
    "recovery_pending": ("Wallet snapshot", "Recovery is still in progress"),
    "recovery_failed": ("Wallet snapshot", "Recovery could not finish"),
    "cursor_refused": ("Wallet history", "The venue refused to continue from the saved page"),
    "history_shifted": ("Wallet history", "The rows changed during collection"),
    "all_rows_excluded": ("Wallet history", "None of the rows could be included"),
    "snapshot_shifted": ("Wallet snapshot", "The rows changed during collection"),
    "invalid_snapshot_row": ("Wallet snapshot", "A row was invalid"),
    "row_wallet_unknown": ("Wallet history", "A row could not be linked to this wallet"),
    "snapshot_page_limit": ("Wallet snapshot", "Collection hit the page limit"),
    "event_limit": ("Conversion events", "Collection hit the event limit"),
    "invalid_value": ("Wallet activity", "A value was invalid"),
    "malformed_activity": ("Wallet activity", "A row could not be read"),
    "overflow": ("Wallet amounts", "An amount was outside the supported range"),
    "unsupported_conversion": ("Conversions", "A conversion could not be included"),
    "conversion_unverified": ("Conversions", "A conversion failed the share and cash checks"),
    "unsupported_activity_type": ("Wallet activity", "An activity type could not be included"),
    "invalid_or_unsupported_row": ("Wallet activity", "A row could not be included"),
    "redeem_price_conflict": (
        "Redemptions",
        "The recorded price disagrees with the cash paid per share",
    ),
    "unplaced_redeem": ("Redemptions", "Some redeemed shares could not be matched"),
    "missing_legs": ("Outcome inventory", "A split or merge was missing outcomes"),
    "unmatched_shares": ("Outcome inventory", "Some shares removed could not be matched"),
    "net_disagreement": ("Wallet totals", "Cash and share calculations disagree"),
    "combo_excluded": ("Combo markets", "Some combo activity was excluded from the totals"),
    "uncertified_combo_feeds": ("Combo markets", "The saved combo data could not be verified"),
    "claim_difference": (
        "Wallet totals",
        "The marked estimate differs from the claimed result",
    ),
}
UNKNOWN = "Wallet audit", "The audit flagged a problem"


def summarize(reasons):
    """Return one line per kind of warning, with a count when it repeats."""
    lines = Counter()
    for item in reasons:
        subject, description = REASONS.get(item["reason"], UNKNOWN)
        named = item.get("endpoint") or item.get("source") or item.get("field")
        lines[f"{SOURCES.get(named, subject)}: {description}"] += 1
    return [line + (f" ({n:,})" if n > 1 else "") + "." for line, n in lines.items()]


def excluded(reasons):
    """Say what each failed event or combo left out of the totals."""
    lines = []
    for item in reasons:
        if not item.get("excluded_rows"):
            continue
        subject = (
            f"Event {item['event_slug']}" if item.get("event_slug") else "Excluded activity"
        )
        cash = [
            f"{name} {item[name]:,.2f} USDC"
            if item.get(name) is not None
            else f"{name} unknown"
            for name in ("paid", "received")
        ]
        lines.append(f"{subject}: {item['excluded_rows']:,} rows left out, {', '.join(cash)}.")
    return lines
