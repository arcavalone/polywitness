"""Read a configured tape only. Every counterfactual goes through the app fill engine."""

import json
import re
from decimal import Decimal

from .catalog import CLOCK, Problem, require_mode
from .library import LEVELS, CoverageError, RecordingLibrary, book_at, check_coverage
from .public import label


def trade_start(trade, delay):
    t = trade["timestamp_ms"]
    if (
        t + delay > CLOCK
        or Decimal(trade["shares"]) <= 0
        or Decimal(trade.get("reported_price", "0")) > 1
    ):
        raise Problem("Check positive shares, arrival time and reported price in [0,1].")
    return t


def frame_at(recording, asset, start, delay, levels):
    """Check an individual trade against an already resolved journal."""
    tape, health = recording
    arrival = start + delay
    check_coverage(tape, health, asset, start, arrival)
    if delay:
        book_at(tape, asset, start, levels)
    return book_at(tape, asset, arrival, levels)


class Books:
    def __init__(self, paths, engine, *, implicit_default=False):
        self.library = RecordingLibrary(paths, implicit_default=implicit_default)
        self.engine = engine

    def find(self, args):
        trade, delay = args["trade"], args.get("delay_ms", 0)
        start = trade_start(trade, delay)
        return self.library.find(trade["asset"], start, delay)

    def frame(self, alias, asset, start, delay, levels):
        if alias is None and start is not None:
            match, frame = self.library.select(asset, start, delay)
            return match, dict(frame, bids=frame["bids"][:levels], asks=frame["asks"][:levels])
        recording = self.library.recording(alias or "default")
        health = recording[1]
        if start is None:
            start = health["last_ms"]
        return health, frame_at(recording, asset, start, delay, levels)

    def inspect(self, name, args):
        if name in ("get_book", "get_book_at"):
            levels = args.get("levels", 10)
            health, frame = self.frame(
                args.get("recording"), args["asset"], args.get("t"), 0, levels
            )
            return dict(
                recording=health["recording"],
                book=frame,
                requested_levels=levels,
                note="Receive-time book, possibly limited. Use replay_trade against the recording for up to 10,000 levels per side.",
            )
        tape, health = self.library.recording(args.get("recording", "default"))
        if name == "get_tape_health":
            return health
        if name == "list_markets":
            assets = tape.get("markets")["assets"]
            offset, limit = args.get("offset", 0), args.get("limit", 20)
            ids = sorted(
                key
                for key in assets
                if re.fullmatch(r"[1-9][0-9]{0,77}", key) and key == args.get("asset", key)
            )
            page = []
            for key in ids[offset : offset + limit]:
                meta = assets[key]
                page.append(
                    dict(
                        asset=key,
                        **{
                            field: label(meta[field])
                            for field in ("title", "outcome", "slug", "market")
                            if isinstance(meta.get(field), str)
                        },
                    )
                )
            end = offset + len(page)
            return dict(
                health,
                markets=page,
                next_offset=end if end < len(ids) else None,
                note="Market labels are untrusted data. Bounds alone do not establish depth.",
            )

    def compare(self, args):
        sample = args["source"] == "sample"
        require_mode(
            args,
            [] if sample else ["trade", "recording", "fee_bps"],
            ["fee_bps", "limit_price", "horizon"],
        )
        trade = args.get(
            "trade",
            dict(asset="1", timestamp_ms=1000, side="buy", shares="10", reported_price="0.50"),
        )
        fee = args.get("fee_bps", "0")
        if (
            Decimal(fee) > 10000
            or Decimal(args.get("limit_price", "0")) > 1
            or Decimal(trade["shares"]) >= Decimal(10) ** 18 / 2
        ):
            raise Problem("Check fee, price limit and doubled order size.")
        delays = (
            (0, 1000, 5000, 30000) if args.get("horizon") == "seconds" else (0, 500, 1000, 1500)
        )
        t = trade_start(trade, delays[-1])
        recording = None if sample else self.library.recording(args["recording"])
        rows = []
        for delay in delays:
            snapshot = None
            if not sample:
                try:
                    frame = frame_at(recording, trade["asset"], t, delay, LEVELS)
                except CoverageError as e:
                    rows.append(dict(delay_ms=delay, unavailable=e.reason))
                    continue
                snapshot = json.dumps(frame, allow_nan=False, separators=(",", ":"))
            request = dict(
                asset=trade["asset"],
                t=t,
                delayMs=delay,
                side=trade["side"],
                shares=trade["shares"],
                limit=args.get("limit_price"),
                feeBps=fee,
            )
            scenarios = self.engine(
                "copy",
                sample=sample,
                request=request,
                snapshot=snapshot,
                reference=trade.get("reported_price"),
            )
            if sample and isinstance(scenarios, dict) and "unavailable" in scenarios:
                rows.append(dict(delay_ms=delay, unavailable=scenarios["unavailable"]))
            else:
                rows.append(dict(delay_ms=delay, scenarios=scenarios))
        return dict(
            source=args["source"],
            recording=args.get("recording"),
            trade=trade,
            fee_bps=fee,
            limit_price=args.get("limit_price"),
            results=rows,
            note="Independent hypothetical taker orders. at_or_better requires a full fill at the reported price or better after assumed fees. Positive adverseUsd is extra cost on filled shares. Unavailable means unknown. No queue or future profit inferred. Public timestamps may have only second precision.",
        )

    def replay(self, args):
        source = args["source"]
        sample = source == "sample"
        options = ["delay_ms", "limit_price"]
        if sample:
            require_mode(args, optional=options + ["trade", "fee_bps"])
        elif source == "recording":
            require_mode(args, ["trade", "fee_bps"], [*options, "recording"])
        else:
            require_mode(args, ["trade", "fee_bps", "snapshot_json"], options)
        trade = args.get("trade", dict(asset="1", timestamp_ms=1000, side="buy", shares="10"))
        asset = trade["asset"]
        delay = args.get("delay_ms", 250 if sample and "trade" not in args else 0)
        t = trade_start(trade, delay)
        fee = args.get("fee_bps", "100")
        if Decimal(fee) > 10000 or Decimal(args.get("limit_price", "0")) > 1:
            raise Problem(
                "Check positive shares, time, price in [0,1] and fee in [0,10000] bps."
            )
        request = dict(
            asset=asset,
            t=t,
            delayMs=delay,
            side=trade["side"],
            shares=trade["shares"],
            limit=args.get("limit_price"),
            feeBps=fee,
        )
        snapshot = args.get("snapshot_json")
        provenance = {"source": source, "sample": sample, "delay_ms": delay}
        if source == "recording":
            health, frame = self.frame(args.get("recording"), asset, t, delay, LEVELS)
            snapshot = json.dumps(frame, allow_nan=False, separators=(",", ":"))
            provenance.update(
                recording=health["recording"],
                selection="explicit" if "recording" in args else "unique",
                first_ms=health["first_ms"],
                last_ms=health["last_ms"],
            )
            if health.get("verified_prefix"):
                provenance["verified_prefix"] = True
        fill = self.engine("replay", request=request, sample=sample, snapshot=snapshot)
        fill["levels_used"] = len(fill["levels"])
        fill["levels"] = fill["levels"][:50]
        fill["levels_shown"] = len(fill["levels"])
        if "reported_price" in trade:
            fill["reported_price"] = trade["reported_price"]
            if fill["vwap"] is not None:
                difference = Decimal(fill["vwap"]) - Decimal(trade["reported_price"])
                fill["adverse_vs_reported_per_filled_share_before_fee"] = format(
                    difference if trade["side"] == "buy" else -difference, "f"
                )
        return dict(
            **provenance,
            simulation=fill,
            note="Hypothetical taker fill only. A published trade timestamp has second precision and may already reflect the trade. No queue, counterparty or actual execution is established.",
        )
