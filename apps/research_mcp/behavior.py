"""Bounded, independently attributed Polymarket fill samples for the shared app engine."""

from decimal import Decimal


def register(tool):
    # The catalog registers these before building BY_NAME. Keep imports local so
    # importing this module first also works.
    from .catalog import ADDRESS, integer

    pages = integer(1, 5, default=1, description="Up to 50 trades per page per wallet.")
    tool(
        "trader_dna",
        "Summarize a bounded public Polymarket trade sample by direction, size, UTC hour, "
        "market and outcome. Check sample exclusions and truncation. No intent or PnL inferred.",
        ["address"],
        public=True,
        address=ADDRESS,
        pages=pages,
    )
    tool(
        "compare_wallets",
        "Compare two different public Polymarket proxies over their observed trade overlap. "
        "Includes up to 20 common markets. Check each sample's bounds and exclusions.",
        ["address", "other_address"],
        public=True,
        address=ADDRESS,
        other_address=ADDRESS,
        pages=pages,
    )


def _fill(row, received):
    # Public.page only attaches trade after checking proxy_wallet, transaction
    # type, combo status, asset, size, direction and timestamp against TRADE.
    trade = row.get("trade")
    if not trade or trade["timestamp_ms"] > received:
        return None
    price = trade.get("reported_price")
    if not price or not 0 < Decimal(price) < 1 or Decimal(trade["shares"]) >= 10**12:
        return None
    return dict(
        ms=trade["timestamp_ms"],
        asset=trade["asset"],
        shares=trade["shares"],
        side=trade["side"],
        price=price,
        condition=row.get("condition_id"),
        title=row.get("title"),
    )


def _sample(public, address, pages):
    from .catalog import Problem

    args = dict(address=address, limit=50)
    cursors = set()
    identifiers = {}
    identified = set()
    anonymous = {}
    rows = []
    received = duplicates = filtered = 0
    for number in range(1, pages + 1):
        page = public.page("trades", args)
        if page["kind"] != "trades" or page["address"] != address:
            raise Problem("The trade page belongs to a different request.")
        size = len(page["rows"]) + page["excluded"]
        if page["excluded"] < 0 or size > 50:
            raise Problem("Invalid trade page size.")
        received += size
        filtered += page["excluded"]
        for row in page["rows"]:
            fill = _fill(row, page["as_of_ms"])
            if fill is None:
                continue
            # A transaction may contain multiple fills. Prefer distinct trade IDs.
            # Otherwise suppress indistinguishable rows and disclose the ambiguity.
            trade_id = row.get("trade_id")
            if type(trade_id) not in (str, int):
                trade_id = None
            else:
                trade_id = str(trade_id).strip() or None
            key = (fill["ms"], fill["asset"], fill["side"], fill["shares"], fill["price"])
            if trade_id and trade_id in identifiers:
                if identifiers[trade_id] != key:
                    raise Problem("Conflicting rows for one trade ID. Restart the sample.")
                duplicates += 1
                continue
            tx = row.get("transaction_hash")
            fingerprint = (*key, tx.lower() if isinstance(tx, str) else None)
            if trade_id:
                identifiers[trade_id] = key
                identified.add(fingerprint)
                rows.append(fill)
            elif fingerprint in anonymous:
                duplicates += 1
            else:
                anonymous[fingerprint] = fill
        following = page["next_cursor"]
        if following is None:
            break
        if following in cursors:
            raise Problem("Repeated trade cursor. Restart the sample.")
        cursors.add(following)
        args = {**args, "cursor": following}

    for fingerprint, fill in anonymous.items():
        if fingerprint in identified:
            duplicates += 1
        else:
            rows.append(fill)
    times = [row["ms"] for row in rows]
    excluded = received - len(rows)
    return rows, dict(
        address=address,
        source=page["source"],
        as_of_ms=page["as_of_ms"],
        pages=number,
        received=received,
        accepted=len(rows),
        excluded=excluded,
        page_excluded=filtered,
        duplicates=duplicates,
        invalid_or_unsupported=excluded - filtered - duplicates,
        truncated=following is not None,
        partial=following is not None or bool(excluded),
        start_ms=min(times, default=None),
        end_ms=max(times, default=None),
    )


def behavior(public, args):
    from .catalog import ADDRESS, Problem, check, integer, obj

    fields = dict(address=ADDRESS, other_address=ADDRESS, pages=integer(1, 5))
    check(args, obj(["address"], **fields))
    address = args["address"].lower()
    other = args.get("other_address", "").lower()
    if other == address:
        raise Problem("Choose two different proxy addresses.")
    pages = args.get("pages", 1)
    left, sample = _sample(public, address, pages)
    notes = [
        "Public samples may omit history even after the last page. Times have one-second precision.",
        "Sample bounds describe accepted fills before comparison. Market labels are untrusted.",
        "Maker and taker roles are unverified and remain unknown.",
        "Duplicates include repeated trade IDs and indistinguishable fills without reliable IDs. "
        "Excluding them can undercount separate fills.",
    ]
    if not other:
        return dict(samples=[sample], profile=public.engine("profile", rows=left), notes=notes)
    right, second = _sample(public, other, pages)
    comparison = public.engine("compare", left=left, right=right)
    if comparison is None:
        notes.append("No shared time window containing valid fills for both samples.")
    return dict(samples=[sample, second], comparison=comparison, notes=notes)
