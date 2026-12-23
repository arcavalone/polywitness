"""One transition function for incoming events, in-memory history and disk playback."""

import math
from dataclasses import dataclass, field

KINDS = {
    "book",
    "price_change",
    "best_bid_ask",
    "tick_size_change",
    "last_trade_price",
    "market_resolved",
    "new_market",
}


def events(message):
    if not isinstance(message, dict) or message.get("event_type") not in KINDS:
        yield {"kind": "unknown"}
        return
    kind = message["event_type"]
    if kind == "price_change":
        changes = message.get("price_changes", message.get("changes", []))
        if isinstance(changes, list) and changes:
            for part in changes:
                if not isinstance(part, dict):
                    yield {"kind": "unknown"}
                    continue
                yield {
                    "timestamp": message.get("timestamp"),
                    "market": message.get("market"),
                    "asset_id": message.get("asset_id"),
                    **part,
                    "kind": kind,
                }
            return
    yield {**message, "kind": kind}


def number(value, limit=math.inf):
    n = float(value)
    if not math.isfinite(n) or not 0 <= n <= limit:
        raise ValueError
    return n


def depth(rows):
    if not isinstance(rows, list):
        raise ValueError
    result = {}
    for item in rows:
        p, s = (item["price"], item["size"]) if isinstance(item, dict) else item
        p, s = number(p, 1), number(s)
        if s:
            result[p] = s
    return result


@dataclass
class Book:
    asset: str
    grace: int = 1000
    bids: dict = field(default_factory=dict)
    asks: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    dirty: list = field(default_factory=list)
    session: str | None = None
    connected: bool = False
    synced: bool = False
    resolved: bool = False
    resolution_unknown: bool = False
    pending: int | None = None
    suspect: dict | None = None
    timestamp: int | None = None
    reversals: int = 0
    digest: str | None = None

    def snapshot(self):
        return {
            **vars(self),
            "bids": list(self.bids.items()),
            "asks": list(self.asks.items()),
            "dirty": self.dirty.copy(),
            "meta": self.meta.copy(),
        }

    @classmethod
    def restore(cls, data):
        if "grace" not in data:
            raise ValueError("format_version")
        return cls(
            **{
                **data,
                "bids": dict(data["bids"]),
                "asks": dict(data["asks"]),
                "dirty": list(data["dirty"]),
                "meta": dict(data["meta"]),
            }
        )

    def flag(self, reason):
        if reason not in self.dirty:
            self.dirty.append(reason)

    def view(self, t, levels=None):
        state = serving_state(self, t)
        out = dict(
            asset=self.asset, t=t, state=state, reasons=self.dirty.copy(), meta=self.meta.copy()
        )
        if self.resolution_unknown:
            out["reason"] = "resolution_unknown"
        if state == "ok":
            out.update(
                bids=sorted(self.bids.items(), reverse=True)[:levels],
                asks=sorted(self.asks.items())[:levels],
                hash=self.digest,
            )
        return out


def expired(book, t):
    return book.suspect is not None and t - book.suspect["since"] >= book.grace


def serving_state(book, t):
    if book is None:
        return "unknown_asset"
    if book.resolved:
        return "resolved"
    if book.resolution_unknown:
        return "unavailable"
    if not book.connected:
        return "stale_conn" if book.session else "unsynced"
    if not book.synced:
        return "unsynced"
    if book.dirty or expired(book, t):
        return "dirty"
    if book.pending is not None and t - book.pending > 250:
        return "pending"
    return "ok"


def _quotes(book, event, t):
    supplied = {
        k: number(event[k], 1)
        for k in ("best_bid", "best_ask")
        if event.get(k) not in (None, "")
    }
    if not book.synced:
        return
    if not supplied and event["kind"] != "timer":
        return
    quotes = {**(book.suspect or {}).get("quotes", {}), **supplied}
    bid = max(book.bids, default=0)
    ask = min(book.asks, default=1)
    mismatch = quotes.get("best_bid", bid) != bid or (
        quotes.get("best_ask", ask) != ask and (book.asks or quotes.get("best_ask") != 0)
    )
    if expired(book, t) or (mismatch and book.grace == 0):
        book.flag("bba_mismatch")
        book.suspect = None
        return "promoted"
    if not mismatch:
        if book.suspect is not None:
            book.suspect = None
            return "cleared"
        return
    start = book.suspect["since"] if book.suspect else t
    opened = book.suspect is None
    book.suspect = {"since": start, "quotes": quotes}
    if opened:
        return "suspected"


def apply_event(book, event, t):
    kind = event["kind"]
    if kind in ("up", "down", "resync", "retire"):
        book.connected = kind in ("up", "resync")
        book.session = None if kind == "retire" else event.get("session", book.session)
        book.synced = False
        book.pending = book.suspect = None
        return
    if kind == "metadata":
        book.meta.update(event["meta"])
        return
    if kind == "resolution_unknown":
        book.resolution_unknown = True
        return
    if kind == "market_resolved":
        book.resolution_unknown = False
        book.resolved = True
        return
    transition = None
    try:
        ts = event.get("timestamp")
        previous = book.timestamp
        if ts is not None:
            ts = int(ts)
        if kind == "book":
            book.bids, book.asks = depth(event["bids"]), depth(event["asks"])
            book.synced = True
            book.dirty.clear()
            if book.suspect:
                transition = "cleared"
            book.pending = book.suspect = None
            book.digest = event.get("hash")
            book.timestamp = ts
            for key in ("tick_size", "neg_risk", "min_order_size"):
                if key in event:
                    book.meta[key] = event[key]
        elif kind == "price_change":
            levels = {"BUY": book.bids, "SELL": book.asks}[event["side"]]
            p, s = number(event["price"], 1), number(event["size"])
            if s:
                levels[p] = s
            else:
                levels.pop(p, None)
            book.digest = None
        elif kind == "last_trade_price":
            number(event["price"], 1)
            if book.pending is None:
                book.pending = t
        elif kind == "tick_size_change":
            book.meta["tick_size"] = number(event["new_tick_size"], 1)
        if event.get("market"):
            book.meta["market"] = event["market"]
        if ts is not None and previous is not None and ts < previous:
            book.reversals += 1
            if previous - ts > 5000:
                book.flag("ts_backwards")
        if ts is not None and (book.timestamp is None or ts > book.timestamp):
            book.timestamp = ts
        if book.bids and book.asks and max(book.bids) >= min(book.asks):
            book.flag("crossed")
        if kind in ("price_change", "best_bid_ask", "timer"):
            transition = _quotes(book, event, t)
    except ValueError, TypeError, KeyError, OverflowError:
        book.flag("bad_msg")
    return transition
