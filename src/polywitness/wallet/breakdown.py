"""Follow audited cash back to its markets and saved rows."""

import json
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from itertools import chain

from .comparison import MAX_CLOCK, valid_clock
from .normalize import (
    INVALID,
    SHARE_INCREMENT,
    combo_condition,
    condition,
    normalize,
    numeric,
)

# The sign of each line in the cash floor. Other lines stay outside the nets.
NET_LINES = {
    "sells": 1,
    "payouts": 1,
    "merges": 1,
    "conversion_releases": 1,
    "buys": -1,
    "splits": -1,
}


class Trace:
    """Record where the audit counted each activity row, at the moment it does."""

    def __init__(self):
        self.origin = {}
        self.counted = []
        self.markets = defaultdict(Counter)
        self.other = defaultdict(Counter)
        self.lines = defaultdict(Counter)
        self.uncovered = 0

    def see(self, row):
        """Name the normalized copy of the next activity row."""
        # Holding the row keeps its identity from being reused.
        self.origin[id(row)] = len(self.counted) - 1, row

    def book(self, row, line, amount, *, market=None, event=None):
        cash = Decimal(str(amount))
        index, _ = self.origin.get(id(row), (None, None))
        if index is not None:
            self.counted[index] = line
        groups = [self.lines[line]]
        if line in NET_LINES:
            groups.append(self.markets[market] if market else self.other[line, event])
        for group in groups:
            group["received" if NET_LINES.get(line, 1) > 0 else "paid"] += cash
            # A payout inferred from the combo feed has no saved activity row.
            group["rows" if index is not None else "inferred"] += 1


def market_of(row):
    try:
        return condition(row.get("condition_id"))
    except (AttributeError, *INVALID):
        return ""


def settled_at(market):
    """When a market paid out. None unless it closed with every outcome at 0 or 1."""
    try:
        prices = market["outcomePrices"]
        prices = json.loads(prices) if isinstance(prices, str) else prices
        if market["closed"] is not True or {numeric(p, 1) for p in prices} != {0, 1}:
            return None
        moment = datetime.fromisoformat(market["closedTime"])
        return moment.timestamp() if moment.tzinfo else None
    except (KeyError, AttributeError, *INVALID):
        return None


UNREADABLE = Decimal("1e99")


def balance(row):
    """Read the venue's number of shares. An unreadable one matches no recorded holding."""
    size = row.get("current_size")
    try:
        return None if size is None else numeric(size, signed=True, exact=True)
    except INVALID:
        return UNREADABLE


def held_since(rows):
    """When the venue last changed these balances, or None if any row has no usable time."""
    latest = 0
    for row in rows:
        clock = row.get("last_event_at")
        if valid_clock(clock):
            latest = max(latest, clock)
        elif balance(row) != 0:
            return None  # An empty balance needs no date. The conversion checks cover it.
    return latest


def balances_differ(result, snapshots, skipped, end=None, listed=True):
    """Count tokens where the venue's balance is not what the recorded rows leave.

    listed says that both position files are complete, so a missing row means no shares.
    """
    # The position feed reports shares to four decimal places.
    step = Decimal("0.0001")
    latest = {}
    named = set()
    for raw in chain(snapshots["positions"], snapshots["closed_positions"]):
        try:
            row = normalize(raw)
            if row["condition_id"] in skipped or combo_condition(row) is not None:
                continue
        except INVALID:
            continue  # The audit reports a row without a usable market.
        size = balance(row)
        key = row["condition_id"], row["outcome"]
        named.add(key)
        if size is None:
            continue
        clock = row.get("last_event_at")
        clock = clock if valid_clock(clock) else 0
        before, other = latest.get(key, (-1, size))
        if clock == before and abs(size - other) > step:
            size = UNREADABLE  # Two balances for one moment.
        if clock >= before:
            latest[key] = clock, size
    lots = {
        (lot["condition_id"], lot["outcome"]): lot
        for lot in result["ledger"]
        if lot["condition_id"] not in skipped
    }
    count = 0
    for key in latest.keys() | lots.keys():
        lot = lots.get(key, {})
        held = max(Decimal(0), Decimal(str(lot.get("residual", 0))))
        if key in latest:
            clock, size = latest[key]
            if clock > (end or MAX_CLOCK):
                continue  # A balance that changed after the snapshot proves nothing.
            extra, allowed = max(Decimal(0), size) - held, step
        elif not listed or key in named:
            continue
        else:
            # The feed leaves out holdings under 0.1 share.
            extra, allowed = -held, Decimal("0.1")
        if lot.get("price") == 0:
            # Worthless shares may be gone. Extra ones cost at most one USDC each.
            if extra <= max(step, Decimal(str(result["tolerance"] or 0))):
                continue
        count += abs(extra) > allowed
    return count


def breakdown(result, trace, activity, snapshots, end=None, listed=True):
    """Return cash and open value by market. Together they add up to the marked net."""
    left_out = Counter(
        market_of(row) for row, line in zip(activity, trace.counted) if line is None
    )
    opened = defaultdict(Counter)
    prices = defaultdict(set)
    kinds = {}
    lots = [
        (lot["condition_id"], lot["residual"], lot["price"], lot["mark"])
        for lot in result["ledger"]
    ]
    kinds.update((lot["condition_id"], "combo") for lot in result["ledger"] if "combo" in lot)
    for event in result["converted_events"]:
        for token in event["tokens"]:
            cid = token["condition_id"]
            kinds[cid] = "converted"
            lots.append((cid, token["held"], token["price"], token["mark"]))
    for cid, shares, price, mark in lots:
        shares = Decimal(str(shares or 0))
        if shares > 0:
            opened[cid]["shares"] += shares
            opened[cid]["value"] += Decimal(str(mark or 0))
            if price is not None or shares >= SHARE_INCREMENT:
                prices[cid].add(price)

    names = {}
    converted = defaultdict(list)
    for row in chain(snapshots["positions"], snapshots["closed_positions"]):
        if kinds.get(cid := market_of(row)) == "converted":
            converted[cid].append(row)
    combos = {lot["condition_id"] for lot in result["ledger"] if "combo" in lot}
    for row in chain(activity, snapshots["positions"], snapshots["closed_positions"]):
        cid = market_of(row)
        if cid and cid not in names and isinstance(title := row.get("title"), str) and title:
            names[cid] = title
    details = snapshots["markets"]
    details = details if isinstance(details, dict) else {}
    markets = []
    for cid in trace.markets.keys() | opened.keys() | (left_out.keys() - {""}):
        cash = trace.markets.get(cid, {})
        value = opened.get(cid, {})
        paid, received = cash.get("paid", Decimal(0)), cash.get("received", Decimal(0))
        info = details.get(cid)
        info = info if isinstance(info, dict) else {}
        question = info.get("question")
        # A combo can share the market of an ordinary question that closed earlier.
        final = cid in prices and prices[cid] <= {0, 1} and cid not in combos
        markets.append(
            dict(
                condition_id=cid,
                title=names.get(cid) or (question if isinstance(question, str) else None),
                kind=kinds.get(cid, "ordinary"),
                paid=paid,
                received=received,
                cash=received - paid,
                open_shares=value.get("shares", Decimal(0)),
                open_value=value.get("value", Decimal(0)),
                net=received - paid + value.get("value", Decimal(0)),
                unpriced=None in prices.get(cid, ()),
                settled_at=settled_at(info) if final else None,
                # Only converted holdings come from the venue's balances.
                held_since=held_since(converted[cid])
                if kinds.get(cid) == "converted"
                else None,
                rows=cash.get("rows", 0),
                inferred=cash.get("inferred", 0),
                left_out=left_out[cid],
            )
        )
    markets.sort(key=lambda m: (-abs(m["net"]), m["condition_id"]))
    other = [
        dict(
            line=line,
            event_slug=event,
            cash=cash.get("received", 0) - cash.get("paid", 0),
            rows=cash["rows"],
        )
        for (line, event), cash in sorted(trace.other.items(), key=lambda i: str(i[0]))
    ]
    floor = sum(item["cash"] for item in chain(markets, other))
    marked = sum(m["open_value"] for m in markets)
    # A nonfinite total is reported as an overflow elsewhere.
    booked = Counter(line for line in trace.counted if line)
    lines = trace.lines
    agrees = result["tolerance"] is not None and all(
        booked[line] == lines[line]["rows"] if line in lines else not booked[line]
        for line in lines.keys() | booked.keys()
    )
    parts = [(floor, result["floor_net"]), (marked, result["mark_value"])]
    parts += [
        (lines[line].total() - lines[line]["rows"] - lines[line]["inferred"], result[line])
        for line in lines
    ]
    agrees = agrees and all(
        total is not None
        and abs(part - Decimal(str(total))) <= Decimal(str(result["tolerance"]))
        for part, total in parts
    )
    return dict(
        markets=markets,
        other=other,
        lines={
            line: dict(
                cash=cash.get("paid", 0) + cash.get("received", 0),
                rows=cash["rows"],
                inferred=cash["inferred"],
            )
            for line, cash in sorted(trace.lines.items())
        },
        left_out_rows=left_out.total(),
        unidentified_rows=left_out[""],
        uncovered=trace.uncovered,
        balances_differ=balances_differ(result, snapshots, kinds.keys(), end, listed),
        agrees=agrees,
    )
