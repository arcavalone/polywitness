"""Market prices either side of a reported trade. This never reconstructs book depth."""

from decimal import Decimal, localcontext

from polywitness.wallet.client import page_envelope

from .catalog import Problem
from .public import PRICES, amount, millis


def trade_context(public, args):
    trade = args["trade"]
    stamp = trade["timestamp_ms"]
    span = args.get("minutes_each_side", 60) * 60
    second = stamp // 1000
    now = public.clock()
    start, end = second - span, min(second + span + 1, now // 1000 + 1)
    if stamp > now or not millis(second) or stamp % 1000 or Decimal(trade["shares"]) <= 0:
        raise Problem(
            "Pass a reported trade with whole-second UTC time expressed in milliseconds."
        )
    price = trade.get("reported_price")
    if price is not None and not 0 <= Decimal(price) <= 1:
        raise Problem("Expected a reported price in [0,1].")
    result = public.client.get(
        PRICES, token_id=trade["asset"], start=start, end=end, limit=3000
    )
    rows, cursor = page_envelope(result, 3000)
    if cursor:
        raise Problem(
            "Price window has more pages. Reduce minutes_each_side to avoid a partial comparison."
        )
    before, overlap, after = [], [], []
    previous = 0
    for row in rows:
        t = row.get("timestamp")
        size = row.get("resolution_seconds")
        value = amount(row.get("price"))
        if (
            type(t) is not int
            or t < previous
            or type(size) is not int
            or not 0 <= size <= 86400
            or value is None
            or not 0 <= Decimal(value) <= 1
            or row.get("token_id", trade["asset"]) != trade["asset"]
        ):
            raise Problem(
                "Unusable price point or inconsistent order. No comparison was inferred."
            )
        previous = t
        # Ignore partial buckets straddling a requested edge. Exact ticks take one second
        # for classification so a fill and a tick in the same second remain unordered.
        stop = t + max(1, size)
        if t < start or stop > end:
            continue
        point = dict(timestamp_ms=t * 1000, resolution_seconds=size, price=value)
        if price is not None:
            with localcontext() as ctx:
                ctx.prec = 64
                move = Decimal(value) - Decimal(price)
                point["observed_minus_reported_per_share"] = format(move, "f")
        if stop <= second:
            before.append(point)
        elif t > second:
            after.append(point)
        else:
            overlap.append(point)
    observed = before + overlap + after
    return dict(
        source=PRICES,
        token_id=trade["asset"],
        reported_trade=trade,
        requested_minutes_each_side=args.get("minutes_each_side", 60),
        received_ms=now,
        start_ms=start * 1000,
        end_exclusive_ms=end * 1000,
        after_window_elapsed=end == second + span + 1,
        received=len(rows),
        edge_points_excluded=len(rows) - len(observed),
        before_count=len(before),
        after_count=len(after),
        overlap_count=len(overlap),
        first_before=before[0] if before else None,
        nearest_before=before[-1] if before else None,
        nearest_after=after[0] if after else None,
        last_after=after[-1] if after else None,
        surrounding_points=before[-8:] + overlap[:2] + after[:8],
        note="Price observations only. A nonzero resolution spans [timestamp, timestamp + resolution). Same-second or overlapping observations cannot be ordered against this trade. Prices can be sparse or include settlement. They do not establish spread, depth, execution or the trader's return.",
    )
