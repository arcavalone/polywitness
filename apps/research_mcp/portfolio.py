"""Bounded batch simulation. No external reads, untrusted paths or order entry."""

import json
from decimal import Decimal

from .books import frame_at, trade_start
from .catalog import Problem, require_mode
from .library import CoverageError

DEFAULTS = dict(
    cash="100", size="10", sizing="fixed", marketCap="30", orderCap="10", fees="recorded"
)


def recorded(books, args, options, other_delay):
    if options["fees"] != "bps" or "bps" not in options or "maxAgeMs" in options:
        raise Problem("Supply explicit bps for a journal. Per-quote age is unavailable.")
    delay = options.get("delayMs", 0)
    ids = set()
    orders = []
    assets = {}
    for i, trade in enumerate(args["trades"]):
        key = trade["asset"]
        start = trade_start(trade, max(delay, other_delay or 0))
        signature = (
            key,
            start,
            trade["side"],
            Decimal(trade["shares"]),
            Decimal(trade.get("reported_price", "-1")),
        )
        if signature in ids:
            raise Problem("Indistinguishable trades. Resolve the overlap first.")
        ids.add(signature)
        assets[key] = dict(key=key, market="combined", outcome=key, asset=key)
        order = dict(
            id=f"fill-{i:02}", key=key, t=start, side=trade["side"], shares=trade["shares"]
        )
        if "reported_price" in trade:
            order["price"] = trade["reported_price"]
        orders.append(order)
    # A source error invalidates both trials. Only individual gaps are unknown.
    recording = books.library.recording(args["recording"])
    first = history(recording, assets, orders, delay)
    second = None if other_delay is None else history(recording, assets, orders, other_delay)
    return first, second


def history(recording, assets, orders, delay):
    points = {}
    for order in orders:
        asset, t = order["key"], order["t"]
        arrival = t + delay
        if (asset, arrival) in points:
            continue
        point = dict(key=asset, at=arrival)
        try:
            frame = frame_at(recording, asset, t, delay, 100)

            def levels(side):
                return [[format(Decimal(str(v)), "f") for v in pair] for pair in frame[side]]

            point.update(state="ok", journal=True, bids=levels("bids"), asks=levels("asks"))
            if not point["bids"] and not point["asks"]:
                point = dict(key=asset, at=arrival, state="gap", reason="empty")
        except CoverageError:
            point.update(state="gap", reason="coverage")
        points[(asset, arrival)] = point
    return json.dumps(
        dict(
            format="pw-history/1",
            source="Local recording",
            delayMs=delay,
            instruments=list(assets.values()),
            points=list(points.values()),
            orders=orders,
        ),
        separators=(",", ":"),
    )


def replay(books, args):
    source = args["source"]
    paired = args.get("compare") == "delays"
    extra = (
        {"export": ("other_history_json",), "recording": ("other_delay_ms",)}.get(source, ())
        if paired
        else ()
    )
    require_mode(
        args,
        {
            "sample": (),
            "export": ("history_json", "options"),
            "recording": ("recording", "trades", "options"),
        }[source]
        + extra,
        ("options", "offset", "compare"),
    )
    options = args.get("options", DEFAULTS)
    if paired and source == "recording" and args["other_delay_ms"] == options.get("delayMs", 0):
        raise Problem("Choose two distinct delays.")
    if source == "recording":
        history, other = recorded(books, args, options, args.get("other_delay_ms"))
    else:
        history, other = args.get("history_json"), args.get("other_history_json")
    report = books.engine(
        "portfolio", history=history, options=options, compare=args.get("compare"), other=other
    )
    if source == "recording":
        report["scope"].append(
            "Named recording. Top 100 levels per side. All outcomes share a single cap. Journal state at arrival, individual quote ages unknown."
        )
    offset = args.get("offset", 0)
    more = False
    for key in ("lines", "positions"):
        rows = report[key]
        report[key + "_total"] = len(rows)
        report[key] = rows[offset : offset + 30]
        more |= len(rows) > offset + 30
    return dict(
        input_source=source,
        assumptions=options,
        offset=offset,
        next_offset=offset + 30 if more else None,
        **report,
    )
