"""Conservation of binary shares and cash across a neg-risk event."""

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import chain

from .normalize import INVALID, condition, numeric


@dataclass
class ConversionAudit:
    accounted: list = field(default_factory=list)
    failures: list = field(default_factory=list)
    unknown: dict = field(default_factory=dict)
    excluded: set = field(default_factory=set)
    cash: Counter = field(default_factory=Counter)
    trades: list = field(default_factory=list)
    winners: set = field(default_factory=set)
    booked: list = field(default_factory=list)


def slug_of(row):
    slug = row.get("event_slug")
    return slug if isinstance(slug, str) and slug.strip() else None


def outcome(row):
    index = row.get("outcome_index")
    return index if type(index) is int and index in (0, 1) else None


def holdings(positions, questions, inactive):
    latest = {}
    bad = []
    touched = set()
    for row in positions:
        cid = condition(row.get("condition_id"))
        index = outcome(row)
        clock = row.get("last_event_at")
        if clock is None:
            clock = 0
        try:
            held = numeric(row.get("current_size"), exact=True)
        except INVALID:
            bad.append(cid)
            continue
        if cid in inactive:
            if held:
                touched.add(cid)
            continue
        if cid not in questions:
            continue
        if index is None or type(clock) is not int or clock < 0:
            bad.append(cid)
            continue
        key = cid, index
        if key in latest:
            prior, size, _ = latest[key]
            if clock == prior and abs(size - held) > Decimal("1e-9"):
                bad.append(cid)
            if prior >= clock:
                continue
        try:
            price = (
                0.0
                if row.get("redeemable") is True
                and row.get("current_value") is not None
                and numeric(row["current_value"]) == 0
                else numeric(row.get("current_price"), 1)
            )
        except INVALID:
            price = None
        latest[key] = (clock, held, price)
    return latest, bad, touched


def check_event(slug, event, conversions, rows, positions, conflicts, outside, invalid, unique):
    checks = []

    def check(name, passed, value, expected, tolerance=0):
        checks.append(
            dict(check=name, passed=passed, value=value, expected=expected, tolerance=tolerance)
        )

    market_id = conversions[0]["condition_id"]
    markets = event["markets"]
    questions = {condition(m["conditionId"]): m for m in markets if m.get("active") is True}
    members = {condition(m["conditionId"]) for m in markets}
    inactive = members - questions.keys()
    n = len(questions)
    ids = {r["condition_id"] for r in conversions}
    ids.update(condition(r.get("negRiskMarketID")) for r in (event, *questions.values()))
    identity = unique and ids == {market_id} and event.get("slug") == slug
    check(
        "C1", identity, dict(ids=sorted(ids), unique=unique, slug=event.get("slug")), market_id
    )
    binary = all(m.get("outcomes") == ["Yes", "No"] for m in questions.values())
    check(
        "C2",
        n >= 2 and binary and len(members) == len(markets) and "" not in members,
        dict(active=n, binary=binary, distinct=len(members)),
        "at least two active, distinct Yes/No questions",
    )

    amount = released = Decimal(0)
    for row in conversions:
        a, r = row.get("size"), row.get("usdc_size")
        if (
            id(row) in invalid
            or not a
            or r is None
            or not float(a)
            or not math.isfinite(r / float(a))
        ):
            check("C3", False, [a, r], "positive size and finite release")
            continue
        r = Decimal(str(r))
        amount += a
        released += r
        k = round(r / a) + 1
        expected = (k - 1) * a
        limit = max(Decimal("0.01"), Decimal("1e-6") * a)
        check(
            "C3",
            1 <= k <= n and abs(r - expected) <= limit,
            dict(k=k, release=r),
            dict(max_k=n, release=expected),
            limit,
        )

    latest, bad, touched = holdings(positions, questions, inactive)
    flow = Counter()
    cash = Counter(conversion_releases=float(released))
    unsupported = []
    winners = set()
    trades = []
    booked = [(r, "conversion_releases", None) for r in conversions]
    for row in rows:
        cid, kind = row["condition_id"], row["type"]
        if cid in inactive:
            touched.add(cid)
        if cid not in questions:
            continue
        if id(row) in invalid or not row.get("size") or row.get("usdc_size") is None:
            unsupported.append((cid, kind))
            continue
        size, value = row["size"], row["usdc_size"]
        if kind in ("SPLIT", "MERGE"):
            for index in (0, 1):
                flow[cid, index] += size if kind == "SPLIT" else -size
            line = "splits" if kind == "SPLIT" else "merges"
            cash[line] += value
            booked.append((row, line, cid))
        elif kind in ("TRADE", "REDEEM"):
            index = outcome(row)
            side = row.get("side")
            if index is None or (kind == "TRADE" and side not in ("BUY", "SELL")):
                bad.append(cid)
                continue
            if kind == "REDEEM":
                flow[cid, index] -= size
                cash["payouts"] += value
                booked.append((row, "payouts", cid))
                if value > 0:
                    winners.add((cid, ("Yes", "No")[index]))
            else:
                flow[cid, index] += size if side == "BUY" else -size
                line = "buys" if side == "BUY" else "sells"
                cash[line] += value
                booked.append((row, line, cid))
                trades.append(row)
        else:
            unsupported.append((cid, kind))

    t = max(Decimal("0.2"), Decimal("1e-6") * amount)
    total_limit = max(Decimal("0.5"), Decimal("1e-6") * (amount + released))
    tokens = []
    burned_total = Decimal(0)
    mark = 0.0
    for cid in sorted(questions):
        balances = []
        for i in (0, 1):
            _, held, price = latest.get((cid, i), (0, 0, None))
            shares = flow[cid, i]
            delta = shares - held if i else held - shares
            balances.append(delta)
            value = float(held) * (price or 0)
            mark += value
            token = dict(
                condition_id=cid,
                outcome_index=i,
                flow=shares,
                held=held,
                price=price,
                mark=value,
            )
            token["burned" if i else "minted"] = delta
            tokens.append(token)
        minted, burned = balances
        burned_total += burned
        check(
            "C4",
            abs(burned + minted - amount) <= t,
            dict(condition_id=cid, total=burned + minted),
            amount,
            t,
        )
        check(
            "C5",
            all(-t <= v <= amount + t for v in balances),
            dict(condition_id=cid, burned=burned, minted=minted),
            [0, amount],
            t,
        )
    release = burned_total - amount
    check("C6", abs(release - released) <= total_limit, release, released, total_limit)
    exceptions = sorted(touched | outside | conflicts)
    check("C7", not exceptions, exceptions, [])
    check("C8", not bad, bad, [])
    check("C9", not unsupported, unsupported, [])
    floor = (
        cash["payouts"]
        + cash["sells"]
        + cash["merges"]
        + float(released)
        - cash["buys"]
        - cash["splits"]
    )
    record = dict(
        event_slug=slug,
        neg_risk_market_id=market_id,
        conversions=len(conversions),
        amount=amount,
        released=released,
        released_from_balances=release,
        questions=n,
        inactive=len(inactive),
        augmented=event.get("negRiskAugmented"),
        floor=floor,
        mark=mark,
        net=floor + mark,
        checks=checks,
        tokens=tokens,
    )
    return record, cash, trades, winners, booked


def valid_event(event):
    return (
        isinstance(event, dict)
        and isinstance(event.get("markets"), list)
        and all(
            isinstance(m, dict) and isinstance(m.get("conditionId"), str)
            for m in event["markets"]
        )
    )


def reconcile(conversions, events, rows, positions, invalid, certified, combos, incomplete):
    result = ConversionAudit()
    grouped = defaultdict(list)
    owners = defaultdict(set)
    for row in conversions:
        cid = row["condition_id"]
        slug = slug_of(row)
        owners[cid].add(slug)
        if not certified:
            result.unknown[cid] = "inputs_incomplete"
        elif not slug:
            result.unknown[cid] = "no_event_slug"
        elif slug in incomplete:
            result.unknown[cid] = "no_condition"
        elif not valid_event(events.get(slug)):
            result.unknown[cid] = "no_event_record"
        else:
            grouped[slug].append(row)
    if not grouped:
        return result

    # Index once, including rows whose slug points outside the event's listed markets.
    by_condition = defaultdict(list)
    by_position = defaultdict(list)
    named = defaultdict(set)
    for row in rows:
        cid = row["condition_id"]
        by_condition[cid].append(row)
        named[slug_of(row)].add(cid)
    for row in positions:
        if isinstance(row, dict):
            cid = condition(row.get("condition_id"))
            by_position[cid].append(row)
            named[slug_of(row)].add(cid)
    scopes = {}
    counts = Counter()
    for slug in grouped:
        members = {condition(m["conditionId"]) for m in events[slug]["markets"]}
        scopes[slug] = members | named[slug]
        counts.update(scopes[slug])
    for slug, group in sorted(grouped.items()):
        scope = sorted(scopes[slug])
        ids = {r["condition_id"] for r in group}
        conflicts = {cid for cid in scope if counts[cid] > 1 or cid in owners or cid in combos}
        event = events[slug]
        outside = named[slug] - {condition(m["conditionId"]) for m in event["markets"]}
        activity = list(chain.from_iterable(by_condition[cid] for cid in scope))
        held = chain.from_iterable(by_position[cid] for cid in scope)
        record, cash, trades, winners, booked = check_event(
            slug,
            event,
            group,
            activity,
            held,
            conflicts,
            outside,
            invalid,
            all(len(owners[cid]) == 1 for cid in ids),
        )
        result.excluded.update(scope)
        failures = [c for c in record["checks"] if not c["passed"]]
        if failures:
            reason = dict(
                reason="conversion_unverified",
                event_slug=slug,
                neg_risk_market_id=record["neg_risk_market_id"],
                checks=failures,
            )
            if any(c["check"] in ("C4", "C6") for c in failures):
                reason["note"] = "possibly activity after the pinned end; rerun collect"
            result.failures.append((reason, group + activity, ids))
        else:
            result.accounted.append(record)
            result.cash.update(cash)
            result.trades.extend(trades)
            result.winners.update(winners)
            result.booked.extend((*entry, slug) for entry in booked)
    return result
