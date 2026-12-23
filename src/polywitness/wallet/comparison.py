"""Experimental position-based comparison. Never feeds the cash or share ledgers."""

from collections import defaultdict
from decimal import Decimal
from itertools import chain, groupby

from .normalize import INVALID, condition, normalize_address, numeric

MAX_CLOCK = 253402300799
ESTIMATE_BASIS = (
    "Based on the venue's reported position rows and an inferred settlement "
    "allocation. It cannot confirm the claim."
)


def valid_clock(value):
    return type(value) is int and 0 < value <= MAX_CLOCK


def timing(activity, snapshots, end, claim):
    """Check observed events. A last-event clock does not date a price mark."""

    def inspect(times):
        latest = None
        after_claim = after_end = unknown = 0
        for t in times:
            if not valid_clock(t):
                unknown += 1
                continue
            latest = max(latest or 0, t)
            after_claim += claim is not None and t > claim
            after_end += valid_clock(end) and t > end
        return dict(
            latest=latest, after_claim=after_claim, after_end=after_end, unknown=unknown
        )

    def clocks():
        for p in chain(snapshots["positions"], snapshots["closed_positions"]):
            yield p.get("last_event_at") if isinstance(p, dict) else None
        for p in snapshots["combo_positions"]:
            micros = p.get("updated_at_micros") if isinstance(p, dict) else None
            yield micros // 1000000 if type(micros) is int else None

    history = inspect(
        r.get("timestamp") if isinstance(r, dict) else None
        for r in chain(activity, snapshots["combo_activity"])
    )
    rows = inspect(clocks())
    if any(g["after_claim"] or g["after_end"] for g in (history, rows)):
        state = "late_events"
    elif not valid_clock(end) or history["unknown"] or rows["unknown"]:
        state = "unknown_clocks"
    elif claim is None:
        state = "undated"
    elif claim != end:
        state = "different_cutoffs"
    else:
        state = "same_cutoff"
    return dict(
        status=state,
        claim_timestamp=claim,
        activity_end=end if valid_clock(end) else None,
        activity=history,
        positions=rows,
    )


class Unsupported(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise Unsupported(reason)


def amount(value, *, signed=False):
    numeric(value, signed=signed)
    return Decimal(str(value))


def text_id(value):
    require(isinstance(value, str) and value.strip(), "missing_identity")
    return value.strip()


def row_totals(rows, address):
    """Collapse only agreeing token records, including settled cross-feed copies."""
    tokens = {}
    positions = {}
    count = 0
    for row in rows:
        require(normalize_address(row["proxy_wallet"]) == address, "wallet_mismatch")
        token = text_id(row["token_id"])
        key = condition(text_id(row["condition_id"])), text_id(row["outcome"])
        status = row["status"]
        require(status in ("OPEN", "CLOSED", "REDEEMABLE"), "unknown_status")
        require(
            type(row.get("outcome_index")) is int and row["outcome_index"] >= 0,
            "invalid_outcome",
        )
        total = amount(row["total_pnl"], signed=True)
        realized = amount(row["realized_pnl"], signed=True)
        unrealized = amount(row["unrealized_pnl"], signed=True)
        require(abs(total - realized - unrealized) <= Decimal(".0002"), "position_mismatch")
        info = (
            key,
            status == "OPEN",
            total,
            unrealized if status == "OPEN" else 0,
            amount(row["current_value"]) if row.get("current_value") is not None else None,
            amount(row["current_size"]),
            row["last_event_at"],
            row.get("outcome_index"),
            row.get("avg_price"),
        )
        if token in tokens:
            require(
                row.get("current_value") is not None and tokens[token] == info,
                "conflicting_duplicate",
            )
            count += 1
            continue
        require(key not in positions, "conflicting_token")
        tokens[token] = info
        positions[key] = row
    return positions, count


def combo_total(rows, expected, address):
    """Only settled, fully represented combo positions contribute to this estimate."""
    seen = set()
    net = Decimal(0)
    for row in rows:
        require(normalize_address(row["proxy_wallet"]) == address, "wallet_mismatch")
        key = condition(text_id(row["combo_condition_id"])), text_id(row["combo_position_id"])
        require(key not in seen, "conflicting_combo")
        seen.add(key)
        payout = amount(row["realized_payout_usdc"])
        require(
            row["status"] == ("RESOLVED_WIN" if payout else "RESOLVED_LOSS"),
            "unsupported_combo",
        )
        net += payout - amount(row["entry_cost_usdc"])
    require(seen == expected, "combo_coverage")
    return net


def single_basis(rows, moves):
    """Replay a uniquely identified No input, up to its last conversion."""
    last = max(r["timestamp"] for r in moves)
    history = [r for r in rows if r["timestamp"] <= last]
    require(all(r["type"] == "TRADE" for r in history), "unsupported_basis_flow")
    inputs = [r for r in history if r["outcome_index"] == 1]
    held = basis = removed = Decimal(0)
    ordered = sorted(inputs + moves, key=lambda r: r["timestamp"])
    for _, batch in groupby(ordered, key=lambda r: r["timestamp"]):
        batch = list(batch)
        require(
            len(batch) == 1
            or all(r["type"] == "TRADE" and r["side"] == batch[0]["side"] for r in batch),
            "ambiguous_order",
        )
        for row in batch:
            shares = amount(row["size"])
            value = amount(row["usdc_size"])
            if row["type"] == "TRADE" and row["side"] == "BUY":
                held += shares
                basis += value
            else:
                require(held > 0 and shares <= held + Decimal(".000001"), "insufficient_basis")
                cost = basis * min(shares, held) / held
                if row["type"] == "CONVERSION" and not value:
                    removed += cost
                held = max(held - shares, Decimal(0))
                basis -= cost
    return removed


def missing_basis(event, moves, positions, history):
    """Estimate only the missing basis on an already checked, settled event."""
    inactive = event["inactive"]
    if not inactive:
        return Decimal(0)
    multi = single = Decimal(0)
    require(len(moves) == event["conversions"], "conversion_coverage")
    for r in moves:
        size, release = amount(r["size"]), amount(r["usdc_size"])
        require(size > 0 and release % size == 0, "uncertain_conversion_size")
        if release:
            multi += size
        else:
            single += size
    loss = multi * inactive / (inactive + event["questions"])
    if not single:
        return loss
    # One No must account for every burn. Smaller/ambiguous differences are
    # unsuitable for identifying a source even if aggregate conservation passed.
    tolerance = min(Decimal(".2"), min(amount(r["size"]) for r in moves) / 100)
    sources = [
        t["condition_id"]
        for t in event["tokens"]
        if t["outcome_index"] == 1
        and abs(amount(t["burned"], signed=True) - single - multi) <= tolerance
    ]
    require(len(sources) == 1, "ambiguous_conversion_source")
    source = sources[0]
    removed = single_basis(history[source], moves)
    priced = 0
    for t in event["tokens"]:
        if t["outcome_index"] == 0 and amount(t["minted"], signed=True) >= single - tolerance:
            p = positions[(t["condition_id"], "Yes")]
            require(p.get("avg_price") is not None, "unknown_conversion_weights")
            price = amount(p["avg_price"])
            require(price <= 1, "unknown_conversion_weights")
            priced += price > 0
    require(priced > 0, "unknown_conversion_weights")
    return loss + removed * inactive / (inactive + priced)


def estimate(result, activity, snapshots):
    positions, duplicates = row_totals(
        chain(snapshots["positions"], snapshots["closed_positions"]), result["address"]
    )
    ordinary = {
        (r["condition_id"], r["outcome"]): r["residual"]
        for r in result["ledger"]
        if not r.get("combo")
    }
    combos = {(r["condition_id"], r["outcome"]) for r in result["ledger"] if r.get("combo")}
    combo = combo_total(snapshots["combo_positions"], combos, result["address"])
    require(positions or combos, "no_positions")
    events = result["converted_events"]
    converted_keys = {
        (t["condition_id"], ("Yes", "No")[t["outcome_index"]])
        for e in events
        for t in e["tokens"]
    }
    converted = {cid for cid, _ in converted_keys}
    require(
        ordinary.keys() <= positions.keys()
        and positions.keys() <= ordinary.keys() | converted_keys
        and converted <= {cid for cid, _ in positions},
        "position_coverage",
    )
    # The position feed reports shares to four decimal places.
    for key, residual in ordinary.items():
        difference = amount(positions[key]["current_size"]) - amount(residual, signed=True)
        require(abs(difference) <= Decimal(".0001"), "holding_mismatch")
    moves = defaultdict(list)
    history = defaultdict(list)
    if events:
        for r in activity:
            if r["type"] == "CONVERSION":
                moves[r["event_slug"]].append(r)
            elif r["type"] in ("TRADE", "MERGE", "SPLIT", "REDEEM"):
                cid = condition(r.get("condition_id"))
                if cid in converted:
                    history[cid].append(r)
    adjustment = Decimal(0)
    details = []
    for event in events:
        slug = event["event_slug"]
        require(
            all(type(m.get("active")) is bool for m in snapshots["events"][slug]["markets"]),
            "unknown_event_membership",
        )
        active = False
        for t in event["tokens"]:
            i = t["outcome_index"]
            key = (t["condition_id"], ("Yes", "No")[i])
            p = positions.get(key)
            if p is None:
                require(
                    not any(t[x] for x in ("held", "flow", "burned" if i else "minted")),
                    "position_coverage",
                )
                continue
            require(p.get("outcome_index") == i, "position_mismatch")
            active |= p["status"] == "OPEN"
        basis = Decimal(0) if active else missing_basis(event, moves[slug], positions, history)
        adjustment += basis
        details.append(dict(event_slug=slug, has_open_rows=active, settled_basis=basis))
    total = sum((amount(p["total_pnl"], signed=True) for p in positions.values()), Decimal(0))
    net = total - adjustment + combo
    return dict(
        position_pnl=float(amount(net, signed=True)),
        market_rows=float(total),
        settled_basis=float(adjustment),
        resolved_combos=float(combo),
        events=details,
        unique_positions=len(positions),
        duplicate_rows=duplicates,
    )


def comparison(result, activity, snapshots, claim_timestamp):
    clocks = timing(
        activity, snapshots, result["coverage"]["activity"].get("end"), claim_timestamp
    )
    answer = dict(timing=clocks, position_pnl=None, minus_claim=None, basis=ESTIMATE_BASIS)
    if (
        not result["complete"]
        or result["mark_incomplete"]
        or any(r["reason"] != "claim_difference" for r in result["reasons"])
    ):
        return dict(answer, unavailable="incomplete_audit")
    if clocks["status"] in ("late_events", "unknown_clocks"):
        return dict(answer, unavailable=clocks["status"])
    try:
        answer.update(estimate(result, activity, snapshots))
    except Unsupported as exc:
        return dict(answer, unavailable=str(exc))
    except (KeyError, AttributeError, *INVALID):
        return dict(answer, unavailable="invalid_position_data")
    if clocks["status"] == "same_cutoff":
        answer["minus_claim"] = float(
            Decimal(str(answer["position_pnl"])) - Decimal(str(result["claimed_pnl"]))
        )
    return answer
