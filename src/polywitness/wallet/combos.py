"""Match each combo token across the three feeds before admitting any operations."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from .normalize import INVALID, combo_condition, condition, numeric


@dataclass
class Token:
    main: list = field(default_factory=list)
    feed: list = field(default_factory=list)
    positions: list = field(default_factory=list)
    conditions: set = field(default_factory=set)
    operations: list = field(default_factory=list)
    inferred: int = 0
    price: int | None = None


def transaction(row):
    value = row.get("transaction_hash")
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value.lower() if value else None


def identifier(value):
    if not isinstance(value, str):
        return None
    return value.strip() or None


def token_id(row):
    return identifier(row.get("token_id"))


def token_link(row):
    """Primary data can link a condition to an already certified combo token."""
    if isinstance(row, dict):
        cid = condition(row.get("condition_id"))
        token = token_id(row) or identifier(row.get("combo_position_id"))
        if cid and token:
            return cid, token
    return None


def activity_link(row):
    if isinstance(row, dict) and str(row.get("type", "")).upper() in (
        "TRADE",
        "REDEEM",
        "SPLIT",
        "MERGE",
    ):
        return token_link(row)
    return None


class FeedIndex:
    """Only complete feeds can establish token membership on a shared condition."""

    def __init__(self, activity=(), positions=(), links=()):
        by_token = defaultdict(set)
        self.tokens = set()
        self.transactions = defaultdict(set)
        self.payouts = defaultdict(set)
        self.unidentified = defaultdict(set)
        paid = set()
        for source in (activity, positions):
            for row in source:
                if not isinstance(row, dict):
                    continue
                token = identifier(row.get("combo_position_id"))
                if not token:
                    # A missing identifier cannot authorize payment, but the
                    # transaction still warns against closing an ordinary lot.
                    if row.get("type") == "REDEEM" and (
                        cid := condition(row.get("combo_condition_id"))
                    ):
                        self.unidentified[cid].add(transaction(row))
                    continue
                self.tokens.add(token)
                if cid := condition(row.get("combo_condition_id")):
                    by_token[token].add(cid)
                if row.get("type") == "REDEEM":
                    paid.add(token)
                    self.transactions[transaction(row)].add(token)
        if self.tokens:
            for cid, token in links:
                if token in self.tokens:
                    by_token[token].add(cid)
        self.conditions = {cid for ids in by_token.values() for cid in ids}
        # Keep every possible condition for a conflicted token. The index
        # blocks duplicate credit but never authorizes a payment.
        for token in paid:
            for cid in by_token[token]:
                self.payouts[cid].add(token)

    def ambiguous(self, cid, tx):
        unknown = self.unidentified.get(cid)
        if unknown and (tx is None or None in unknown or tx in unknown):
            return True
        tokens = self.payouts.get(cid)
        if not tokens:
            return False
        return (
            tx is None
            or not tokens.isdisjoint(self.transactions.get(None, ()))
            or not tokens.isdisjoint(self.transactions.get(tx, ()))
        )

    def exclusive(self, cid):
        # A dedicated combo ID is always exclusive. A trade flag on a shared
        # condition must not turn its ordinary tokens into combo tokens.
        return cid not in self.conditions or combo_condition({"condition_id": cid}) is not None

    def matches(self, row):
        token = token_id(row)
        if token:
            return token in self.tokens
        # Do not pay the same redemption from a blank main row and an inferred
        # combo payout. Route the ambiguous pair to the missing-token check.
        return row.get("type") == "REDEEM" and self.ambiguous(
            condition(row.get("condition_id")), transaction(row)
        )

    def position(self, row):
        return isinstance(row, dict) and (
            bool(row.get("combo_position_id"))
            or self.matches(row)
            or combo_condition(row) is not None
        )


def check(token, end, valid, order):
    matched = defaultdict(list)
    payouts = defaultdict(list)
    bought = sold = redeemed = Decimal(0)
    for row in token.main:
        kind = row["type"]
        side = row.get("side")
        if kind not in ("TRADE", "REDEEM") or (kind == "TRADE" and side not in ("BUY", "SELL")):
            return dict(failure="unsupported_type", type=kind, side=side)
        if (
            id(row) not in valid
            or not row.get("size")
            or row.get("usdc_size") is None
            or not row["condition_id"]
        ):
            return dict(failure="invalid_row")
        shares = row["size"]
        if kind == "REDEEM":
            tx = transaction(row)
            if not tx:
                return dict(failure="invalid_row")
            matched[tx].append(row)
            redeemed += Decimal(str(shares))
        elif side == "BUY":
            bought += Decimal(str(shares))
        else:
            sold += Decimal(str(shares))
        token.operations.append(
            (side if kind == "TRADE" else kind, shares, row["usdc_size"], row)
        )

    for row in token.feed:
        kind = row.get("type")
        if kind not in ("SPLIT", "REDEEM"):
            return dict(failure="unsupported_feed_type", type=kind)
        stamp = row.get("timestamp")
        if type(stamp) is not int or stamp < 0:
            return dict(failure="invalid_row")
        if stamp > end:
            return dict(failure="after_end", timestamp=stamp, end=end, note="rerun collect")
        if kind == "REDEEM":
            tx = transaction(row)
            if not tx:
                return dict(failure="invalid_row")
            payouts[tx].append(row)
    if not token.main:
        return dict(failure="main_missing")
    if not token.feed:
        return dict(failure="feed_missing")

    for tx in sorted(matched.keys() | payouts.keys()):
        main, feed = matched[tx], payouts[tx]
        if not feed:
            return dict(failure="redeem_missing_from_feed", transaction_hash=tx)
        try:
            amounts = [numeric(r.get("payout_usdc")) for r in feed]
        except INVALID:
            return dict(
                failure="redeem_mismatch" if main else "feed_redeem_unsized",
                transaction_hash=tx,
            )
        if main:
            paid = sum(Decimal(str(r["usdc_size"])) for r in main)
            feed_paid = sum(Decimal(str(value)) for value in amounts)
            if len(main) != len(feed) or abs(paid - feed_paid) > Decimal("0.01"):
                return dict(
                    failure="redeem_mismatch",
                    transaction_hash=tx,
                    main_count=len(main),
                    feed_count=len(feed),
                    main_paid=paid,
                    feed_paid=feed_paid,
                )
        else:
            for row, amount in zip(feed, amounts):
                if amount <= 0:
                    return dict(failure="feed_redeem_unsized", transaction_hash=tx)
                redeemed += Decimal(str(amount))
                token.inferred += 1
                token.operations.append(("REDEEM", amount, amount, row))

    held = 0
    if token.positions:
        position = token.positions[0]
        try:
            held = numeric(position.get("current_size"), exact=True)
        except INVALID:
            return dict(failure="invalid_row")
        status = position.get("status")
        if status in ("RESOLVED_WIN", "RESOLVED_LOSS"):
            token.price = int(status == "RESOLVED_WIN")
    residual = bought - sold - redeemed
    tolerance = max(Decimal("0.2"), Decimal("0.000001") * bought)
    if abs(residual - held) > tolerance:
        return dict(
            failure="share_mismatch",
            bought=bought,
            sold=sold,
            redeemed=redeemed,
            held=held,
            tolerance=tolerance,
        )
    token.operations.sort(key=lambda op: order(op[3]))
    return None


def reconcile(main, feed, positions, end, valid, order):
    tokens = defaultdict(Token)
    excluded = []
    missing = set()
    failures = []
    for source, rows in (("main", main), ("feed", feed), ("positions", positions)):
        for row in rows:
            if not isinstance(row, dict):
                failures.append(dict(token_id=None, failure="invalid_row"))
                continue
            key = identifier(row.get("token_id" if source == "main" else "combo_position_id"))
            cid = condition(
                row.get("condition_id" if source == "main" else "combo_condition_id")
            )
            if not key:
                if cid:
                    missing.add(cid)
                else:
                    failures.append(dict(token_id=None, failure="missing_token"))
                if source == "main":
                    excluded.append(row)
                continue
            token = tokens[key]
            if cid:
                token.conditions.add(cid)
            getattr(token, source).append(row)

    conditions = missing.copy()
    accepted = {}
    unmatched = missing.copy()
    for key, token in sorted(tokens.items()):
        if token.conditions & missing:
            unmatched.difference_update(token.conditions)
            failure = dict(failure="missing_token")
        elif len(token.conditions) > 1 or len(token.positions) > 1:
            failure = dict(failure="invalid_row")
        else:
            failure = check(token, end, valid, order)
        if failure:
            excluded.extend(token.main)
            conditions.update(token.conditions)
            failures.append(dict(token_id=key, **failure))
        else:
            accepted[key] = token
    for cid in sorted(unmatched):
        failures.append(dict(token_id=None, condition_id=cid, failure="missing_token"))
    return accepted, excluded, conditions, failures
