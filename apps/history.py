"""Extract bounded points from a frozen local study without altering its source.

The output is portable JSON, never a new authoritative recording. No API calls,
archive discovery or arbitrary paths through the app or MCP.
"""

import argparse
import csv
import hashlib
import json
import lzma
import re
import sqlite3
import tarfile
from contextlib import closing
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path

MAX_POINTS = 256
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,159}")
ASSET = re.compile(r"[1-9][0-9]{0,77}")
TRANSACTION = re.compile(r"0x[a-f0-9]{64}", re.IGNORECASE)


def number(value, bound=10**12):
    if type(value) not in (float, int, str, Decimal) or len(str(value)) > 48:
        raise ValueError("Expected a bounded decimal.")
    n = Decimal(str(value))
    if not n.is_finite() or not 0 <= n <= bound or n.as_tuple().exponent < -12:
        raise ValueError("Decimal outside supported range.")
    return n


def unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Conflicting source fields.")
    return obj


def stamp(value):
    return int((number(value) * 1000).to_integral_value(rounding=ROUND_CEILING))


def field(n):
    return format(number(n), "f")


def packet(source):
    return dict(format="pw-history/1", source=source, instruments=[], points=[], orders=[])


def gap(key, at, why):
    return dict(key=key, at=at, state="gap", reason=why)


def levels(values, reverse):
    if not isinstance(values, list) or len(values) > 10000:
        raise ValueError("Invalid book depth.")
    out = {}
    for price, size in values:
        p = number(price, 1)
        q = number(size)
        if p in out or not q or not 0 < p < 1:
            raise ValueError("Invalid or duplicate level.")
        out[p] = q
    return [[field(p), field(out[p])] for p in sorted(out, reverse=reverse)]


def point(key, at, received_us, source_us, bids, asks, age_ms=500, **terms):
    if max(received_us, source_us) > at * 1000:
        return gap(key, at, "future")
    if source_us > received_us or min(received_us, source_us) < (at - age_ms) * 1000:
        return gap(key, at, "clock" if source_us > received_us else "stale")
    if not bids and not asks:
        return gap(key, at, "empty")
    if bids and asks and Decimal(bids[0][0]) >= Decimal(asks[0][0]):
        return gap(key, at, "crossed")
    return dict(
        key=key,
        at=at,
        state="ok",
        receivedUs=received_us,
        sourceUs=source_us,
        maxAgeMs=age_ms,
        bids=bids,
        asks=asks,
        **terms,
    )


def micros(value, *, upper):
    rounding = ROUND_CEILING if upper else ROUND_FLOOR
    return int((number(value) * 1_000_000).to_integral_value(rounding=rounding))


def meridian_point(db, slug, index, key, at, age_ms):
    rows = db.execute(
        "select t,source,data from books where slug=? and t between ? and ? order by t desc limit 2",
        (slug, (at - age_ms) / 1000, at / 1000),
    ).fetchall()
    if not rows:
        return gap(key, at, "missing")
    received, source, data = rows[0]
    if len(rows) > 1 and rows[1][0] == received:
        return gap(key, at, "ambiguous")
    b = json.loads(data, parse_float=Decimal, object_pairs_hook=unique)
    if b["market"] != slug or float(b["at"]) != received or float(b["asof"]) != source:
        raise ValueError("Book identity does not match its index.")
    # Compare the original timestamps first. Never let rounding turn an
    # impossible clock into a tie or make a quote appear younger than it is.
    if number(b["asof"]) > number(b["at"]):
        return gap(key, at, "clock")
    if len(b["bids"]) != 2 or len(b["asks"]) != 2 or not 0 < number(b["minimum"]):
        raise ValueError("Expected two outcomes and a minimum size.")
    return point(
        key,
        at,
        micros(b["at"], upper=True),
        micros(b["asof"], upper=False),
        levels(b["bids"][index], True),
        levels(b["asks"][index], False),
        age_ms,
        feeRate=field(number(b["fee"], 0.25)),
        minShares=field(b["minimum"]),
    )


def meridian(file, selection, delay_ms, age_ms=500):
    """One explicit lag and at most one activity row per identity."""
    if (
        type(delay_ms) is not int
        or type(age_ms) is not int
        or not 0 <= delay_ms <= 86400000
        or not 1 <= age_ms <= 3000
        or not 1 <= len(selection) <= MAX_POINTS
    ):
        raise ValueError("Check the selection, delay and freshness window.")
    if any(Path(str(file) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("Use a frozen copy without database sidecars.")
    data = packet("Meridian")
    instruments = {}
    bindings = {}
    ids = set()
    points = set()
    with closing(
        sqlite3.connect(file.resolve(strict=True).as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        db.execute("pragma query_only=on")
        db.execute("pragma trusted_schema=off")
        if db.execute("select type from sqlite_master where name='books'").fetchone() != (
            "table",
        ):
            raise ValueError("Expected a frozen book table.")
        for row in selection:
            key = row["token_id"]
            if str(row["outcome_index"]) not in ("0", "1"):
                raise ValueError("Expected a binary outcome index.")
            index = int(row["outcome_index"])
            slug = row["slug"]
            side = row["side"].lower()
            transaction = row["transaction_hash"]
            if (
                not isinstance(transaction, str)
                or not TRANSACTION.fullmatch(transaction)
                or not ASSET.fullmatch(key)
                or not SLUG.fullmatch(slug)
                or side not in {"buy", "sell"}
            ):
                raise ValueError("Invalid trade identity.")
            inst = dict(key=key, asset=key, market=slug, outcome=str(index))
            if (
                instruments.setdefault(key, inst) != inst
                or bindings.setdefault((slug, index), key) != key
            ):
                raise ValueError("Conflicting outcome identity.")
            t = stamp(row["timestamp"])
            if not 0 < t + delay_ms <= 9007199254740 or t != number(row["timestamp"]) * 1000:
                raise ValueError("Use trade timestamps at whole millisecond precision.")
            order_id = hashlib.sha256((transaction.lower() + ":" + key).encode()).hexdigest()[
                :24
            ]
            if order_id in ids:
                raise ValueError(
                    "Repeated trade identity. Supply one unambiguous fill per transaction and token."
                )
            ids.add(order_id)
            quantity = number(row["original_size"])
            if quantity <= 0:
                raise ValueError("Positive size required.")
            at = t + delay_ms
            data["orders"].append(
                dict(
                    id=order_id,
                    key=key,
                    t=t,
                    side=side,
                    shares=field(quantity),
                    price=field(number(row["price"], 1)),
                )
            )
            if (key, at) not in points:
                points.add((key, at))
                data["points"].append(meridian_point(db, slug, index, key, at, age_ms))
    data.update(instruments=list(instruments.values()), delayMs=delay_ms)
    return data


def pmxt(path, condition):
    """The reduced hourly sports export lacks sizes and outcome IDs."""
    if not re.fullmatch("0x[a-fA-F0-9]{64}", condition):
        raise ValueError("Use an exact condition ID.")
    data = packet("PMXT quotes")
    payload = json.loads(path.read_bytes(), parse_float=Decimal, object_pairs_hook=unique)
    rows = payload["quotes"].get(condition, [])
    frames = []
    for t, bid, ask in rows:
        if bid is not None and ask is not None and 0 < number(bid, 1) < number(ask, 1) < 1:
            frames.append((stamp(t), field(bid), field(ask)))
    if not frames:
        raise ValueError("No valid two-sided quotes.")
    data["quotes"] = dict(
        market=condition,
        total=len(rows),
        usable=len(frames),
        first=min(frames)[0],
        last=max(frames)[0],
        examples=sorted(frames)[:8],
    )
    return data


def pmxt_tar(path, hour, condition, side):
    """Stream an outcome-aware hour of top quotes and prints. Never extract paths."""
    if (
        not re.fullmatch(r"0x[a-fA-F0-9]{64}", condition)
        or side not in ("U", "D")
        or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d", hour)
    ):
        raise ValueError("Choose one hour, condition and U or D.")
    start = int(datetime.strptime(hour, "%Y-%m-%dT%H").replace(tzinfo=UTC).timestamp()) * 1000
    total = usable = prints = outside = 0
    examples = []
    last = 0
    needle = condition.encode()
    with tarfile.open(path, "r:") as archive:
        matches = [m for m in archive if m.name == hour + ".jsonl.xz"]
        if len(matches) != 1 or not matches[0].isfile() or matches[0].size > 128 * 1024 * 1024:
            raise ValueError("A unique compressed hour is required.")
        with archive.extractfile(matches[0]) as stream, lzma.open(stream, "rb") as f:
            while row := f.readline(4097):
                if len(row) > 4096 or f.tell() > 8 * 1024**3:
                    raise ValueError("Hourly stream exceeds supported limits.")
                if needle not in row:
                    continue
                entry = json.loads(row, parse_float=Decimal, object_pairs_hook=unique)
                if entry.get("m") != condition or entry.get("s") != side:
                    continue
                when = datetime.fromisoformat(entry["t"])
                if when.tzinfo is None:
                    raise ValueError("Unknown quote clock.")
                ms = (int(when.timestamp()) * 1000000 + when.microsecond + 999) // 1000
                if not start <= ms < start + 3600000:
                    outside += 1
                    continue
                if entry["k"] == "t":
                    prints += 1
                    continue
                if entry["k"] != "q":
                    raise ValueError("Unknown archive row.")
                total += 1
                bid, ask = entry.get("bb"), entry.get("ba")
                if bid is None or ask is None or not 0 < number(bid, 1) < number(ask, 1) < 1:
                    continue
                usable += 1
                last = max(last, ms)
                if len(examples) < 8 or ms < examples[-1][0]:
                    examples = sorted([*examples, (ms, field(bid), field(ask))])[:8]
    if not examples:
        raise ValueError("No two-sided quotes for this condition and side.")
    data = packet("PMXT top")
    data["quotes"] = dict(
        market=condition,
        outcome=side,
        total=total,
        usable=usable,
        prints=prints,
        outside=outside,
        first=examples[0][0],
        last=last,
        examples=examples,
    )
    return data


def rebuild(rows, slug, at_ms):
    """Consume a single market in file order. Recover only at full snapshots."""
    requested = sorted(set(at_ms))
    if (
        not 1 <= len(requested) <= MAX_POINTS
        or not SLUG.fullmatch(slug)
        or any(type(t) is not int or not 0 <= t <= 9007199254740 for t in requested)
    ):
        raise ValueError("Choose one market and up to 256 times.")
    data = packet("BTC five-minute L2")
    data["instruments"] = [dict(key="book", asset=None, market=slug, outcome=None)]
    sides = {"BUY": {}, "SELL": {}}
    dirty = "no snapshot"
    last = source = high_water = None
    end = False

    def emit(t):
        if dirty or last is None:
            return gap("book", t, dirty or "missing")
        hands = []
        for side, d in sides.items():
            hands.append(
                [[field(p), field(d[p])] for p in sorted(d, reverse=side == "BUY")[:20]]
            )
        return point("book", t, last, source, *hands)

    for row in rows:
        if row["market_slug"] != slug:
            raise ValueError("Mixed markets.")
        receive = row["received_us"]
        if type(receive) is not int or receive < 0 or (last is not None and receive < last):
            raise ValueError("Receive clock moved backwards.")
        while requested and requested[0] * 1000 < receive:
            data["points"].append(emit(requested.pop(0)))
        if not requested:
            break
        last = receive
        source = row["source_us"]
        kind = row["event_type"]
        if end:
            continue
        if kind == "market_resolved":
            dirty = "closed"
            end = True
        elif (
            type(source) is not int
            or source > receive
            or source < 0
            or high_water is not None
            and source < high_water
        ):
            dirty = "clock"
            continue
        elif kind == "tick_size_change":
            # Tick metadata supplies neither a depth refresh nor a new ladder.
            dirty = "tick change"
        elif kind == "book":
            for side, prefix in (("BUY", "bid"), ("SELL", "ask")):
                book = list(zip(row[prefix + "_prices"], row[prefix + "_sizes"], strict=True))
                sides[side] = {Decimal(p): Decimal(q) for p, q in levels(book, side == "BUY")}
            dirty = None
        elif kind == "price_change" and not dirty:
            hand = sides[row["pc_side"]]
            price = number(row["pc_price"], 1)
            size = number(row["pc_size"])
            if not 0 < price < 1:
                dirty = "invalid price"
            elif size:
                hand[price] = size
            else:
                hand.pop(price, None)
            if max(sides["BUY"], default=0) != number(row["best_bid"], 1) or min(
                sides["SELL"], default=1
            ) != number(row["best_ask"], 1):
                dirty = "top mismatch"
        elif kind != "price_change":
            dirty = "unknown event"
        if not end:
            high_water = source
        if not dirty and max(sides["BUY"], default=0) >= min(sides["SELL"], default=1):
            dirty = "crossed"
    for t in requested:
        data["points"].append(emit(t) if t * 1000 == last else gap("book", t, "outside"))
    return data


def parquet(file, slug, times):
    """Optional offline adapter. DuckDB and the file are supplied locally."""
    import duckdb

    if file.suffix != ".parquet" or any(ch in str(file) for ch in "*?[]"):
        raise ValueError("Select one local Parquet file.")
    with duckdb.connect(
        config={
            "threads": 2,
            "memory_limit": "512MB",
            "temp_directory": "",
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        }
    ) as db:
        cursor = db.execute(
            """select market_slug,epoch_us(local_timestamp) as received_us,
        epoch_us(timestamp) as source_us,event_type,bid_prices,bid_sizes,ask_prices,ask_sizes,
        pc_side,pc_price,pc_size,best_bid,best_ask
        from read_parquet(?,file_row_number=true) where market_slug=? order by file_row_number""",
            [str(file.resolve(strict=True)), slug],
        )
        columns = [r[0] for r in cursor.description]

        def rows():
            while batch := cursor.fetchmany(2048):
                for values in batch:
                    yield dict(zip(columns, values, strict=True))

        return rebuild(rows(), slug, times)


def selection_rows(file, label):
    required = {
        "id",
        "timestamp",
        "transaction_hash",
        "token_id",
        "outcome_index",
        "slug",
        "side",
        "price",
        "original_size",
    }
    with file.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        fields = reader.fieldnames or []
        if (
            not label.strip()
            or len(fields) != len(set(fields))
            or not required.issubset(fields)
        ):
            raise ValueError("Missing or duplicate selection fields.")
        rows = []
        for row in reader:
            if None in row or None in row.values():
                raise ValueError("Incomplete or extra selection fields.")
            if row["id"] != label:
                continue
            lag = row.get("lag", "1")
            if not re.fullmatch(r"0|[1-9][0-9]*", lag):
                raise ValueError("Expected a whole lag in seconds.")
            if lag == "1":
                rows.append(row)
            if len(rows) > MAX_POINTS:
                raise ValueError("Use a smaller selection.")
    if not rows:
        raise ValueError("No matching selections. With a lag column, include lag 1.")
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="source", required=True)
    quotes = sub.add_parser("pmxt")
    quotes.add_argument("condition")
    top = sub.add_parser("pmxt-top")
    top.add_argument("hour")
    top.add_argument("condition")
    top.add_argument("side", choices=["U", "D"])
    study = sub.add_parser("meridian")
    study.add_argument("--selections", type=Path, required=True)
    study.add_argument("--label", required=True)
    study.add_argument("--delay-ms", type=int, required=True)
    study.add_argument("--age-ms", type=int, default=500)
    btc = sub.add_parser("btc")
    btc.add_argument("slug")
    btc.add_argument("--at-ms", nargs="+", type=int, required=True)
    for name in (quotes, top, study, btc):
        name.add_argument("--file", type=Path, required=True)
    args = p.parse_args()
    if args.source == "pmxt":
        data = pmxt(args.file, args.condition)
    elif args.source == "pmxt-top":
        data = pmxt_tar(args.file, args.hour, args.condition, args.side)
    elif args.source == "btc":
        data = parquet(args.file, args.slug, args.at_ms)
    else:
        # The study repeats every sample at two delays. Keep a single membership
        # list. Never consume the study's results, prices after arrival or status.
        rows = selection_rows(args.selections, args.label)
        data = meridian(args.file, rows, args.delay_ms, args.age_ms)
    text = json.dumps(data, separators=(",", ":"), allow_nan=False)
    if len(text) > 500000:
        raise ValueError("Use a smaller selection.")
    print(text)


if __name__ == "__main__":
    main()
