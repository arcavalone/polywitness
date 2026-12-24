"""Reconcile cash against an independently accumulated average-cost share ledger."""

import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from itertools import chain

from . import combos as combo_accounting
from . import conversion
from .breakdown import Trace
from .normalize import INVALID, SHARE_INCREMENT, combo_condition, condition, normalize, numeric

FEE_ERA = 1777377600
SPORTS_CHANGE = 1783641600  # 2026-07-10 00:00 UTC
FEE_CHANGE = 1795219140  # 2026-11-20 23:59 UTC
# Gamma returns a snapshot. Only reconstruct recognized historical families.
# See docs/ARCHITECTURE.md for coverage, sources and per-market exceptions.
HISTORICAL_RATES = {
    "politics_fees": Decimal(".04"),
    "politics_elections_fees": Decimal(".04"),
    "finance_prices_fees": Decimal(".04"),
    "tech_fees": Decimal(".04"),
    "culture_fees": Decimal(".05"),
    "economics_fees": Decimal(".05"),
    "crypto_fees_v2": Decimal(".07"),
}
QUANTUM = Decimal("0.00001")
# Maximum absolute difference from the payout in USDC per share.
PAYOUT_TOLERANCE = Decimal("0.005")
FEE_ERRORS = (KeyError, ValueError, DecimalException, TypeError, OverflowError)
ORDER_RANKS = {"SPLIT": 0, "BUY": 1, "SELL": 2, "MERGE": 3, "REDEEM": 4}
ORDER_JSON = json.JSONEncoder(sort_keys=True, default=str)


SEPARATE_CASH = {
    "YIELD": "yield_income",
    "REFERRAL_REWARD": "referral_rewards",
    "TIP": "tips_received",
    "DEPOSIT": "deposits",
    "WITHDRAWAL": "withdrawals",
}
CASH_LINES = {
    "REWARD": "rewards",
    "FEE": "fees",
    "REBATE": "rebates",
    "TAKER_REBATE": "rebates",
    "MAKER_REBATE": "rebates",
    **SEPARATE_CASH,
}


def decimal_shares(value):
    return value if type(value) is Decimal else Decimal(str(value))


def implied_fee(row, *, notional=None):
    if notional is None:
        price = Decimal(str(row["price"]))
        if not price.is_finite() or not 0 <= price <= 1:
            raise ValueError("price")
        notional = price * decimal_shares(row["size"])
    cash = Decimal(str(row["usdc_size"]))
    if row["side"] == "BUY":
        return cash - notional
    if row["side"] == "SELL":
        return notional - cash
    raise ValueError("side")


@dataclass
class ImpliedFees:
    estimate: Decimal = Decimal(0)
    covered: int = 0

    def add(self, row, delta=None):
        try:
            if delta is None:
                delta = implied_fee(row)
            if not delta.is_finite():
                return
            estimate = self.estimate + delta
            if math.isfinite(float(estimate)):
                self.estimate = estimate
                self.covered += 1
        except FEE_ERRORS:
            pass


def coefficient(value):
    rate = Decimal(str(value))
    if not rate.is_finite() or not 0 <= rate <= 1:
        raise ValueError
    return rate


def fee_rates(info, timestamp, default):
    """Return possible coefficients and their provenance, never a cash adjustment."""
    if not isinstance(info, dict):
        raise ValueError
    enabled = info.get("feesEnabled", True)
    if not isinstance(enabled, bool):
        raise ValueError
    flat = {coefficient(info[k]) for k in ("fee_rate", "feeRate") if info.get(k) is not None}
    if len(flat) > 1:
        raise ValueError
    if "feeSchedule" not in info:
        if flat:
            rate = flat.pop()
            if rate and not enabled:
                raise ValueError
            return (rate,), "explicit"
        if not enabled:
            return (Decimal(0),), "disabled"
        if info.get("feeType") or default is None:
            raise ValueError
        return (coefficient(default),), "default"
    schedule = info["feeSchedule"]
    if not isinstance(schedule, dict) or schedule.get("takerOnly", True) is not True:
        raise ValueError
    if Decimal(str(schedule.get("exponent", 1))) != 1:
        raise ValueError
    rate = coefficient(schedule["rate"])
    if (flat and rate not in flat) or (rate and not enabled):
        raise ValueError
    if timestamp >= FEE_CHANGE or not rate:
        return (rate,), "snapshot"
    family = info.get("feeType")
    if family in ("sports_fees_v2", "sports_fees_v3"):
        if timestamp < SPORTS_CHANGE:
            return (Decimal(".03"),), "historical"
        # Some v2 markets still charged .03 after the general move to .05.
        if family == "sports_fees_v2":
            return (Decimal(".03"), Decimal(".05")), "historical"
        return (Decimal(".05"),), "historical"
    return (HISTORICAL_RATES[family],), "historical"


def visible(rate, scheduled):
    return rate > 0 and scheduled >= 10 * QUANTUM


def posture(rows, markets, default_fee_rate=None, *, implied=None):
    counts = Counter()
    dollars = Counter()
    sources = Counter()
    schedules = {}
    for row in rows:
        if row.get("type") != "TRADE":
            continue
        delta = None
        try:
            timestamp = int(row["timestamp"])
            if timestamp < FEE_ERA:
                counts["pre_era"] += 1
                continue
            cid = row["condition_id"]
            key = cid, timestamp >= SPORTS_CHANGE, timestamp >= FEE_CHANGE
            if key not in schedules:
                # Reuse rejected schedules as well as valid ones within each fee period.
                schedules[key] = None
                schedules[key] = fee_rates(markets.get(cid, {}), timestamp, default_fee_rate)
            terms = schedules[key]
            if terms is None:
                counts["unclassifiable"] += 1
                continue
            rates, source = terms
            price = Decimal(str(row["price"]))
            size = decimal_shares(row["size"])
            if not (0 <= price <= 1 and size.is_finite() and size > 0):
                raise ValueError
            notional = price * size
            delta = implied_fee(row, notional=notional)
            if not delta.is_finite():
                raise ValueError
            sources[source] += 1
            basis = price * (1 - price) * size
            if source in ("historical", "snapshot", "disabled"):
                # A material charge must agree with a candidate to within rounding.
                # Without a charge, all candidates must agree on visibility.
                if delta >= QUANTUM:
                    rates = tuple(r for r in rates if r and abs(delta - r * basis) <= QUANTUM)
                if (
                    delta <= -QUANTUM
                    or not rates
                    or (len(rates) > 1 and len({visible(r, r * basis) for r in rates}) != 1)
                ):
                    counts["schedule_conflicts"] += 1
                    counts["unclassifiable"] += 1
                    continue
            rate = rates[0]
            scheduled = rate * basis
            if not visible(rate, scheduled):
                counts["fee_blind"] += 1
                continue
            label = "taker" if delta >= QUANTUM else "maker"
            counts[label] += 1
            dollars[label] += float(notional)
        except FEE_ERRORS:
            counts["unclassifiable"] += 1
        finally:
            if implied is not None:
                # Cash and price can imply a fee even when the role is unknown.
                implied.add(row, delta)
    total = counts["maker"] + counts["taker"]
    answer = {k: counts[k] for k in ("pre_era", "fee_blind", "unclassifiable")}
    answer["rate_sources"] = dict(sources)
    answer["schedule_conflicts"] = counts["schedule_conflicts"]
    for label in ("maker", "taker"):
        answer[label] = dict(
            count=counts[label],
            dollars=dollars[label],
            count_share=counts[label] / total if total else None,
            dollar_share=dollars[label] / dollars.total() if dollars.total() else None,
        )
    return answer


def array(value):
    if value is None:
        return []
    return json.loads(value) if isinstance(value, str) else value


def catalog(markets, positions, reasons, *, combos=()):
    metadata = {}
    labels = defaultdict(set)
    prices = {}
    if isinstance(markets, list):
        items = (
            (m.get("conditionId", m.get("condition_id")), m)
            if isinstance(m, dict)
            else (None, m)
            for m in markets
        )
    elif isinstance(markets, dict):
        items = markets.items()
    else:
        items = ()
        reasons.append(dict(reason="invalid_value", source="markets"))
    for key, market in items:
        cid = ""
        try:
            cid = condition(key)
            if cid in combos:
                continue
            if not cid or not isinstance(market, dict):
                raise ValueError
            metadata[cid] = market
            names = array(market.get("outcomes"))
            if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
                raise ValueError
            labels[cid].update(names)
            marks = array(market.get("outcomePrices"))
            if isinstance(marks, dict):
                if not all(isinstance(n, str) for n in marks):
                    raise ValueError
                labels[cid].update(marks)
                pairs = marks.items()
            elif isinstance(marks, list) and (not marks or len(names) == len(marks)):
                pairs = zip(names, marks)
            else:
                raise ValueError
            prices.update(
                {(cid, name): numeric(value, 1) for name, value in pairs if value is not None}
            )
            rate = market.get("fee_rate", market.get("feeRate"))
            if rate is not None:
                numeric(rate, 1)
        except INVALID:
            reasons.append(dict(reason="invalid_value", source="markets", condition_id=cid))
    for raw in records(positions):
        try:
            if not isinstance(raw, dict):
                raise ValueError
            row = normalize(raw)
            cid, name = row["condition_id"], row["outcome"]
            if cid in combos or combo_condition(row) is not None:
                continue
            if not cid or not name:
                raise ValueError
            labels[cid].add(name)
            current = (
                numeric(row["current_value"]) if row.get("current_value") is not None else None
            )
            price = (
                numeric(row["current_price"], 1)
                if row.get("current_price") is not None
                else None
            )
            if row.get("redeemable") is True and current == 0:
                prices[cid, name] = 0.0
            elif price is not None:
                prices[cid, name] = price
        except INVALID:
            reasons.append(dict(reason="invalid_value", source="positions"))
    return metadata, labels, prices


def records(values):
    if isinstance(values, (dict, str, bytes)):
        return (None,)
    try:
        return iter(values)
    except TypeError:
        return (None,)


def index_legs(rows, labels):
    # Capture all outcomes before applying operations with blank labels.
    orders = {}
    for row in rows:
        if row["outcome"]:
            labels[row["condition_id"]].add(row["outcome"])
        if row["type"] == "MERGE":
            orders[id(row)] = labels[row["condition_id"]]
    return orders


@dataclass
class Lot:
    bought: Decimal = Decimal(0)
    split_credited: Decimal = Decimal(0)
    sold: Decimal = Decimal(0)
    merged: Decimal = Decimal(0)
    redeemed: Decimal = Decimal(0)
    cost: float = 0
    proceeds: float = 0
    basis: float = 0
    realized: float = 0
    last_fill: float | None = None
    uncovered: Decimal = Decimal(0)

    def __post_init__(self):
        # Also accept an initial holding from callers that construct a lot directly.
        for name in ("bought", "sold", "split_credited", "merged", "redeemed"):
            setattr(self, name, Decimal(str(getattr(self, name))))

    @property
    def available(self):
        return self.bought + self.split_credited - self.sold - self.merged - self.redeemed

    def credit(self, field, shares, cash):
        setattr(self, field, getattr(self, field) + decimal_shares(shares))
        self.cost += cash
        self.basis += cash

    def debit(self, field, shares, cash):
        shares = decimal_shares(shares)
        held = max(Decimal(0), self.available)
        matched = min(held, shares)
        # Shares that left without a recorded source. Later purchases do not explain them.
        self.uncovered += shares - matched
        basis = self.basis * float(matched / held) if held else 0
        self.basis -= basis
        self.realized += (cash * float(matched / shares) if shares else 0) - basis
        self.proceeds += cash
        setattr(self, field, getattr(self, field) + shares)


def ledger_key(row):
    return row["condition_id"], row["outcome"]


def allocate(cid, label, size, amount, lots, prices):
    unit = Decimal(str(amount)) / Decimal(str(size))
    if not math.isfinite(unit):
        raise OverflowError("payout per share")

    def conflict(name, price):
        return [("", size, amount)], dict(
            reason="redeem_price_conflict",
            outcome=name,
            venue_price=price,
            payout_per_share=unit,
        )

    def place(name):
        lot = lots.get((cid, name))
        held = max(0, lot.available) if lot else 0
        requested = Decimal(str(size))
        taken = min(requested, held)
        remaining = requested - taken
        # Keep exact debits. Assign a normal sub-microshare rounding remainder
        # to the matched leg, but never bury cash at an implausible unit price.
        split = reportable_shares(remaining) or (remaining and (not taken or unit > 1))
        parts = []
        if taken:
            value = amount * float(taken / requested) if split else amount
            parts.append((name, taken, value))
        if split:
            parts.append(("", remaining, amount * float(remaining / requested)))
        return parts, {"outcome": name} if label else {}

    if label:
        if amount == 0:
            return place(label)
        if prices.get((cid, label)) == 0 and unit > PAYOUT_TOLERANCE:
            return conflict(label, 0)
        return [(label, size, amount)], {}
    residual = [
        name
        for (market, name), lot in lots.items()
        if market == cid and reportable_shares(lot.available)
    ]

    # Evaluate eligibility once, before a partial debit can leave a sole leg.
    if len(residual) == 1:
        name = residual[0]
        price = prices.get((cid, name))
        if price is not None and abs(Decimal(str(price)) - unit) > PAYOUT_TOLERANCE:
            return conflict(name, price)
    if len(residual) > 1:
        residual = [
            name
            for name in residual
            if (cid, name) in prices
            and abs(Decimal(str(prices[cid, name])) - unit) <= PAYOUT_TOLERANCE
        ]
        if len(residual) >= 2:
            return [("", size, amount)], dict(matching_legs=sorted(residual))

    if not residual:
        return [("", size, amount)], {}
    return place(residual[0])


def order(row):
    return (
        int(row.get("timestamp") or 0),
        ORDER_RANKS.get(str(row.get("side") or row["type"]), 5),
        ORDER_JSON.encode({k: v for k, v in row.items() if k != "token_id"}),
    )


def finite_result(result):
    """Last line of defense for all totals, nested diagnostics and claim deltas."""
    overflow = False

    def clean(value):
        nonlocal overflow
        if isinstance(value, Decimal):
            value = float(value)
        if isinstance(value, float) and not math.isfinite(value):
            overflow = True
            return None
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, tuple):
            return tuple(clean(v) for v in value)
        return value

    result = clean(result)
    if overflow:
        result["reasons"].append(dict(reason="overflow"))
        result["incomplete_walk_warning"] = True
    return result


def cash_line(row):
    kind = row["type"]
    return CASH_LINES.get(kind) if kind != "TIP" or row.get("side") == "IN" else None


def signed_delta(left, right):
    """Compare the reported decimal values without binary subtraction drift."""
    if not (math.isfinite(left) and math.isfinite(right)):
        return left - right  # The final finite-result pass diagnoses overflow.
    return float(Decimal(str(left)) - Decimal(str(right)))


def reportable_shares(residue):
    return Decimal(str(residue)) >= SHARE_INCREMENT


def combo_exclusion(rows, conditions):
    directions = dict(
        BUY="paid",
        SPLIT="paid",
        SELL="received",
        MERGE="received",
        REDEEM="received",
        CONVERSION="received",
    )
    cash = dict(paid=0, received=0)
    for row in rows:
        kind = row["type"]
        direction = directions.get(str(row.get("side")) if kind == "TRADE" else kind)
        try:
            amount = numeric(row.get("usdc_size"))
        except INVALID:
            amount = None
        for key in (direction,) if direction else cash:
            if amount is None or (direction is None and amount):
                cash[key] = None
            elif cash[key] is not None:
                cash[key] += amount
    return dict(
        reason="combo_excluded", conditions=sorted(conditions), excluded_rows=len(rows), **cash
    )


def audit(
    activity,
    markets=None,
    positions=(),
    default_fee_rate=None,
    *,
    combo_ids=(),
    closed_positions=(),
    events=None,
    combo_activity=(),
    combo_positions=(),
    certified=frozenset(),
    activity_end=None,
    trace=None,
):
    trace = Trace() if trace is None else trace
    activity = tuple(records(activity))
    positions = tuple(records(positions))
    combo_activity = tuple(records(combo_activity))
    combo_positions = tuple(records(combo_positions))
    combo_ready = {"activity", "combo_activity", "combo_positions"} <= certified and type(
        activity_end
    ) is int
    closed_positions = tuple(records(closed_positions))
    links = chain(
        (link for row in activity if (link := combo_accounting.activity_link(row))),
        (
            link
            for row in chain(positions, closed_positions)
            if (link := combo_accounting.token_link(row))
        ),
    )
    feed = (
        combo_accounting.FeedIndex(combo_activity, combo_positions, links)
        if combo_ready
        else combo_accounting.FeedIndex()
    )
    has_combo_token = feed.matches
    combos = {cid for cid in combo_ids if feed.exclusive(cid)}
    combos.update(
        cid
        for row in chain(activity, positions)
        if isinstance(row, dict) and (cid := combo_condition(row)) and feed.exclusive(cid)
    )
    ordinary_positions = tuple(row for row in positions if not feed.position(row))
    combo_rows = []
    rows = []
    reasons = []
    metadata, labels, prices = catalog(
        {} if markets is None else markets, ordinary_positions, reasons, combos=combos
    )
    if default_fee_rate is not None:
        try:
            numeric(default_fee_rate, 1)
        except INVALID:
            reasons.append(dict(reason="invalid_value", source="default_fee_rate"))
            default_fee_rate = None
    trades = 0
    accepted = []
    sort_keys = {}
    invalid = Counter()
    conversion_rows = []
    rejected = []
    missing_condition = set()
    unknown = defaultdict(set)
    for raw in activity:
        trace.counted.append(None)
        if not isinstance(raw, dict):
            reasons.append(dict(reason="malformed_activity"))
            continue
        try:
            row = normalize(raw)
            row["type"] = str(row.get("type", "")).upper()
            trace.see(row)
        except INVALID:
            reasons.append(dict(reason="invalid_value", source="activity"))
            continue
        cid, kind = row["condition_id"], row["type"]
        is_combo = (
            kind != "CONVERSION"
            and (cid in combos or combo_condition(row) is not None or has_combo_token(row))
            and not cash_line(row)
        )
        if is_combo:
            combo_rows.append(row)
            if not combo_ready:
                continue
        elif kind == "TRADE":
            trades += 1
        elif (
            kind == "CONVERSION"
            or (kind == "TIP" and row.get("side") != "IN")
            or (kind not in CASH_LINES and kind not in ("SPLIT", "MERGE", "REDEEM"))
        ):
            if not cid:
                try:
                    amount = numeric(row.get("usdc_size"))
                except INVALID:
                    amount = None
                reason = (
                    "unsupported_conversion"
                    if kind == "CONVERSION"
                    else "unsupported_activity_type"
                )
                warning = dict(reason=reason, type=kind, amount=amount)
                if kind == "CONVERSION":
                    missing_condition.add(conversion.slug_of(row))
                    warning["why"] = "no_condition"
                reasons.append(warning)
                continue
            if kind == "CONVERSION":
                conversion_rows.append(row)
            else:
                unknown[cid].add(kind)
        try:
            timestamp = numeric(
                row.get("timestamp", None if kind == "TRADE" or is_combo else 0)
            )
            if not timestamp.is_integer():
                raise ValueError
            row["timestamp"] = int(timestamp)
            if kind == "TRADE" and (
                not isinstance(raw.get("condition_id"), str)
                or not cid.strip()
                or (not is_combo and not isinstance(raw.get("outcome"), str))
            ):
                raise ValueError
            for field in ("size", "usdc_size"):
                if field in row:
                    row[field] = numeric(row[field], exact=field == "size")
            if kind == "REDEEM" and "usdc_size" not in row:
                raise ValueError
            if "price" in row:
                # Recorded cash remains evidence if the fee price is unusable.
                try:
                    numeric(row["price"], 1)
                except TypeError, ValueError, OverflowError:
                    reasons.append(
                        dict(reason="invalid_value", condition_id=cid, type=kind, field="price")
                    )
            sort_keys[id(row)] = order(row)
        except INVALID as exc:
            if not is_combo and not cash_line(row):
                invalid[cid] += 1
                rejected.append(row)
            reason = "overflow" if isinstance(exc, OverflowError) else "invalid_value"
            if kind == "REDEEM" and isinstance(exc, ValueError):
                reason = "malformed_activity"
            reasons.append(
                dict(reason=reason, condition_id=cid, outcome=row["outcome"], type=kind)
            )
            continue
        if not is_combo:
            rows.append(row)
    converted = conversion.reconcile(
        conversion_rows,
        events or {},
        (
            r
            for r in chain(rows, rejected, combo_rows)
            if r["type"] != "CONVERSION" and not cash_line(r) and not has_combo_token(r)
        ),
        chain(ordinary_positions, (r for r in closed_positions if not feed.position(r))),
        # A flagged row without a verified token can conflict with a
        # conversion, but cannot supply a validated ordinary trade. Route it
        # to C9, including rows skipped before numeric validation.
        {id(r) for r in chain(rejected, combo_rows)},
        {"activity", "positions", "closed_positions", "events"} <= certified,
        combos,
        missing_condition,
    )
    conversions = set(converted.unknown)
    for warning, excluded_rows, ids in converted.failures:
        conversions.update(ids)
        details = combo_exclusion(excluded_rows, ())
        warning.update({k: details[k] for k in ("excluded_rows", "paid", "received")})
        reasons.append(warning)
    combo_rows = [
        row
        for row in combo_rows
        if has_combo_token(row) or row["condition_id"] not in converted.excluded
    ]
    combo_summary = None
    accounted = {}
    if combo_ready:
        accounted, excluded, conditions, failures = combo_accounting.reconcile(
            combo_rows,
            combo_activity,
            combo_positions,
            activity_end,
            sort_keys,
            lambda item: sort_keys[id(item)] if id(item) in sort_keys else order(item),
        )
        if failures:
            reasons.append(dict(combo_exclusion(excluded, conditions), failures=failures))
        combo_summary = dict(
            accounted=len(accounted),
            excluded=len(failures),
            inferred_redeems=sum(token.inferred for token in accounted.values()),
            unpriced=0,
            open_entry_cost=0.0,
        )
    elif combos - converted.excluded or combo_rows:
        conditions = (combos - converted.excluded) | {
            row["condition_id"] for row in combo_rows if row["condition_id"]
        }
        reasons.append(combo_exclusion(combo_rows, conditions))
    elif combo_activity or combo_positions:
        reasons.append(dict(reason="uncertified_combo_feeds"))
    combo_omitted = any(
        r["reason"] in ("combo_excluded", "uncertified_combo_feeds") for r in reasons
    )
    orders = index_legs(rows, labels)
    unsupported = (
        {r["condition_id"] for r in conversion_rows} | unknown.keys() | converted.excluded
    )
    cash = Counter()
    lots = defaultdict(Lot)
    winners = set()
    for cid in sorted(converted.unknown.keys() | (unknown.keys() - converted.excluded)):
        excluded = [r for r in rows if r["condition_id"] == cid and not cash_line(r)]
        excluded_cash = (
            None
            if invalid[cid] or any("usdc_size" not in r for r in excluded)
            else sum(r["usdc_size"] for r in excluded)
        )
        details = dict(
            condition_id=cid, excluded_rows=len(excluded) + invalid[cid], usdc=excluded_cash
        )
        if cid in converted.unknown:
            reasons.insert(
                0, dict(reason="unsupported_conversion", why=converted.unknown[cid], **details)
            )
        if cid in unknown:
            reasons.insert(
                0,
                dict(reason="unsupported_activity_type", types=sorted(unknown[cid]), **details),
            )
    excluded_trades = sum(
        r["type"] == "TRADE" and r["condition_id"] in unsupported for r in chain(rows, rejected)
    ) - len(converted.trades)
    for row in sorted(rows, key=lambda item: sort_keys[id(item)]):
        cid, label = ledger_key(row)
        kind = row["type"]
        try:
            if line := cash_line(row):
                posted = row["usdc_size"]
                cash[line] += posted
                trace.book(row, line, posted)
                continue
            if cid in unsupported:
                continue
            size = row["size"]
            amount = row["usdc_size"]
            if not size or not cid:
                raise ValueError
            if kind == "TRADE" and label and row.get("side") in ("BUY", "SELL"):
                lot = lots[cid, label]
                lot.last_fill = row.get("price")
                if row["side"] == "BUY":
                    cash["buys"] += amount
                    trace.book(row, "buys", amount, market=cid)
                    lot.credit("bought", size, amount)
                else:
                    cash["sells"] += amount
                    trace.book(row, "sells", amount, market=cid)
                    lot.debit("sold", size, amount)
                accepted.append(row)
            elif kind in ("SPLIT", "MERGE"):
                names = sorted(orders[id(row)] if kind == "MERGE" else labels[cid])
                if len(names) < 2:
                    reasons.append(
                        dict(
                            reason="missing_legs", condition_id=cid, amount=amount, shares=size
                        )
                    )
                if kind == "SPLIT":
                    cash["splits"] += amount
                    trace.book(row, "splits", amount, market=cid)
                    for name in names:
                        lots[cid, name].credit("split_credited", size, amount / len(names))
                else:
                    cash["merges"] += amount
                    trace.book(row, "merges", amount, market=cid)
                    for name in names:
                        lots[cid, name].debit("merged", size, amount / len(names))
            elif kind == "REDEEM":
                parts, details = allocate(cid, label, size, amount, lots, prices)
                cash["payouts"] += amount
                trace.book(row, "payouts", amount, market=cid)
                for name, n, value in parts:
                    if not name:
                        if "reason" in details or value or reportable_shares(n):
                            reasons.append(
                                dict(
                                    reason="unplaced_redeem",
                                    condition_id=cid,
                                    shares=n,
                                    amount=value,
                                )
                                | details
                            )
                        continue
                    lots[cid, name].debit("redeemed", n, value)
                    if value > 0:
                        winners.add((cid, name))
            else:
                raise ValueError
        except (KeyError, *INVALID) as exc:
            reasons.append(
                dict(
                    reason="overflow"
                    if isinstance(exc, ArithmeticError)
                    else "invalid_or_unsupported_row",
                    condition_id=cid,
                    outcome=label,
                    type=kind,
                    amount=row.get("usdc_size"),
                    shares=row.get("size"),
                )
            )
    accepted.extend(converted.trades)
    winners.update(converted.winners)
    implied = ImpliedFees()
    fee_posture = posture(accepted, metadata, default_fee_rate, implied=implied)
    combo_keys = set()
    for identifier, token in accounted.items():
        cid = token.main[0]["condition_id"]
        key = cid, identifier
        combo_keys.add(key)
        prices[key] = token.price
        lot = lots[key]
        for kind, shares, value, row in token.operations:
            if kind == "REDEEM":
                cash["payouts"] += value
                trace.book(row, "payouts", value, market=cid)
                lot.debit("redeemed", shares, value)
                if value:
                    winners.add(key)
            else:
                implied.add(row)
                trades += 1
                if kind == "BUY":
                    cash["buys"] += value
                    trace.book(row, "buys", value, market=cid)
                    lot.credit("bought", shares, value)
                else:
                    cash["sells"] += value
                    trace.book(row, "sells", value, market=cid)
                    lot.debit("sold", shares, value)
    unpriced = dict(count=0, shares=Decimal(0))
    ledger = []
    mark = realized = unrealized = 0.0
    for (cid, name), lot in sorted(lots.items()):
        shares = lot.available
        if reportable_shares(lot.uncovered):
            trace.uncovered += 1
        credited = lot.bought + lot.split_credited
        removed = lot.sold + lot.redeemed + lot.merged
        if reportable_shares(-shares):
            reasons.append(
                dict(
                    reason="unmatched_shares",
                    condition_id=cid,
                    outcome=name,
                    credited=credited,
                    removed=removed,
                    short=-shares,
                )
            )
        price = prices.get((cid, name))
        if price is None and shares > 0:
            unpriced["count"] += reportable_shares(shares)
            unpriced["shares"] += shares
            if (cid, name) in combo_keys and reportable_shares(shares):
                combo_summary["unpriced"] += 1
                combo_summary["open_entry_cost"] += lot.basis
        value = max(0, float(shares)) * (price or 0)
        mark += value
        realized += lot.realized
        unrealized += value - lot.basis
        ledger.append(
            dict(
                condition_id=cid,
                outcome=name,
                residual=shares,
                **({"combo": True} if (cid, name) in combo_keys else {}),
                price=price,
                mark=value,
                **{k: v for k, v in vars(lot).items() if k not in ("last_fill", "uncovered")},
            )
        )
    volume_lines = ("buys", "sells", "payouts", "splits", "merges")
    ordinary_tolerance = max(0.01, 1e-6 * sum(cash[k] for k in volume_lines))
    # Take this subtotal before mixing in any converted cash. Subtracting two
    # wallet-scale balances can change the comparison at the one-cent boundary.
    ordinary_net = (
        cash["payouts"] + cash["sells"] + cash["merges"] - cash["buys"] - cash["splits"] + mark
    )
    cash.update(converted.cash)
    for row, line, cid, slug in converted.booked:
        # A conversion moves shares between questions, so its cash has no single market.
        trace.book(row, line, row["usdc_size"], market=cid, event=slug if cid is None else None)
    floor = cash["payouts"] + cash["sells"] + cash["merges"] - cash["buys"] - cash["splits"]
    floor += cash["conversion_releases"]
    for e in converted.accounted:
        mark += e["mark"]
        for token in e["tokens"]:
            if token["price"] is None and token["held"] > 0:
                unpriced["count"] += reportable_shares(token["held"])
                unpriced["shares"] += token["held"]
    net = floor + mark
    weighted = realized + unrealized
    volume = sum(cash[k] for k in volume_lines)
    tolerance = max(0.01, 1e-6 * volume)
    if abs(signed_delta(ordinary_net, weighted)) > ordinary_tolerance:
        reasons.append(
            dict(
                reason="net_disagreement",
                cash=ordinary_net,
                shares=weighted,
                difference=signed_delta(ordinary_net, weighted),
            )
        )
    result = dict(
        floor_net=floor,
        mark_to_market_net=net,
        mark_value=mark,
        cash_flow_net=net,
        share_weighted_net=weighted,
        realized=realized,
        unrealized=unrealized,
        gross_volume=volume,
        implied_trade_fees=dict(
            estimate=float(implied.estimate),
            basis="price and cash",
            covered=implied.covered,
            uncomputable=trades - implied.covered,
        ),
        tolerance=tolerance,
        **{
            k: cash[k]
            for k in (
                "buys",
                "sells",
                "splits",
                "merges",
                "payouts",
                "rewards",
                "rebates",
                "fees",
                *SEPARATE_CASH.values(),
            )
        },
        winners=sorted(winners),
        winner_count=len(winners),
        ledger=ledger,
        unpriced=unpriced,
        converted_events=converted.accounted,
        conversion_releases=cash["conversion_releases"],
        mark_incomplete=bool(
            conversions or missing_condition or unknown or combo_omitted or unpriced["count"]
        ),
        unsupported_conversion=sorted(conversions),
        incomplete_walk_warning=bool(reasons),
        reasons=reasons,
        posture=fee_posture,
    )
    if excluded_trades:
        # Retain the historical uncomputable count and expose its excluded subset.
        result["implied_trade_fees"]["excluded_trades"] = excluded_trades
    if combo_summary is not None:
        result["combo_summary"] = combo_summary
    scope = []
    if converted.failures:
        scope.append(
            f"Totals exclude {len(converted.failures)} converted event(s) that failed the conservation checks; their rows and cash are in the warnings."
        )
    if converted.accounted:
        result["ordinary_reconciliation"] = dict(
            cash_flow_net=ordinary_net,
            share_weighted_net=weighted,
            realized=realized,
            unrealized=unrealized,
            converted_events_excluded=len(converted.accounted),
            tolerance=ordinary_tolerance,
        )
        result.update(realized=None, unrealized=None, share_weighted_net=None)
        scope.append(
            f"The marked estimate includes {len(converted.accounted)} converted event(s). "
            "It uses recorded cash and current holdings and can differ materially from "
            "the venue's position PnL. The checks verify aggregate share and cash flows. "
            "The realized and unrealized split is unavailable for this wallet."
        )
    if converted.unknown or missing_condition:
        result["totals_scope"] = (
            "The audit cannot model conversions. The reconstructed totals are unusable for this wallet."
        )
    elif scope:
        result["totals_scope"] = " ".join(scope)
    return finite_result(result)
