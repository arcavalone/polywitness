"""Public Kalshi market reads. Only the request budget and pause survive a read."""

import math
import re
import threading
import time
import unicodedata
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urlencode

from .http import Budget, Busy, Response, Urllib, parse_retry_after, time_left
from .wallet.client import CursorRefused
from .wallet.sites import usable

BASE = "https://external-api-read.kalshi.com/trade-api/v2"
PAGE = 50
DEPTH = 20
REPLY_BYTES = 4 * 1024 * 1024
STATUS = {
    "active": "open",
    "inactive": "paused",
    "initialized": "unopened",
    **{s: s for s in ("closed", "determined", "disputed", "amended", "finalized")},
}


class BadTicker(ValueError):
    pass


class Limited(Busy):
    def __init__(self, seconds):
        self.seconds = math.ceil(seconds)
        super().__init__(self.seconds)


def check_ticker(value, *, market=False):
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", value
    ):
        raise BadTicker
    if market and value.lower() in ("trades", "orderbooks", "candlesticks"):
        raise BadTicker


def valid_cursor(value):
    return isinstance(value, str) and re.fullmatch(r"[!-~]{1,2048}", value)


def amount(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,15}(\.[0-9]{1,8})?", value):
        return value


def quote(price, size):
    if amount(price) is None or amount(size) is None:
        return None
    if Decimal(size) == 0:
        return "none"
    return price if 0 < Decimal(price) < 1 else None


def plain(value, limit):
    if isinstance(value, str):
        spaced = " ".join(value.split())
        clean = "".join(c for c in spaced if not unicodedata.category(c).startswith("C"))
        return clean.strip()[:limit] or None


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None or stamp.year < 2000:
            return None
        return stamp.astimezone(UTC)
    except ValueError, OverflowError:
        return None


def moment(value):
    return display(timestamp(value))


def display(stamp):
    return stamp.strftime("%Y-%m-%d %H:%M:%S") if stamp else None


def common(row):
    ticker = row["ticker"]
    if not isinstance(ticker, str):
        raise ValueError
    subtitle = plain(row.get("yes_sub_title"), 200)
    title = plain(row.get("title"), 200) or subtitle or plain(ticker, 200)
    last = amount(row.get("last_price_dollars"))
    status = row.get("status")
    return dict(
        ticker=ticker,
        title=title,
        subtitle=subtitle if subtitle != title else None,
        status=STATUS.get(status) if isinstance(status, str) else None,
        closes=moment(row.get("close_time")),
        last="none" if last and Decimal(last) == 0 else last,
        volume_24h=amount(row.get("volume_24h_fp")),
    )


def summary(row, event):
    if event and row["event_ticker"].lower() != event.lower():
        raise ValueError
    return dict(
        **common(row),
        yes_bid=quote(row.get("yes_bid_dollars"), row.get("yes_bid_size_fp")),
        yes_ask=quote(row.get("yes_ask_dollars"), row.get("yes_ask_size_fp")),
    )


def details(row):
    rules = plain(row.get("rules_primary"), 2001)
    return dict(
        **common(row),
        event=plain(row.get("event_ticker"), 200),
        opens=moment(row.get("open_time")),
        volume=amount(row.get("volume_fp")),
        open_interest=amount(row.get("open_interest_fp")),
        rules=rules and rules[:2000],
        rules_cut=bool(rules and len(rules) > 2000),
    )


def levels(side):
    if not isinstance(side, list) or len(side) > DEPTH:
        raise ValueError
    seen = set()
    for pair in side:
        if not isinstance(pair, list):
            raise ValueError
        price, size = pair
        value = Decimal(amount(price))
        if not 0 < value < 1 or Decimal(amount(size)) <= 0 or value in seen:
            raise ValueError
        seen.add(value)
    return sorted(side, key=lambda pair: Decimal(pair[0]), reverse=True)


def ask(opposite):
    if not opposite:
        return "none"
    return format(Decimal(1) - Decimal(opposite[0][0]), "f")


def book(row, orders):
    yes = levels(orders["yes_dollars"])
    no = levels(orders["no_dollars"])
    unit = amount(row.get("notional_value_dollars"))
    yes_ask = no_ask = None
    if row.get("market_type") == "binary" and unit and Decimal(unit) == 1:
        yes_ask, no_ask = ask(no), ask(yes)
    return dict(yes=yes, no=no, yes_ask=yes_ask, no_ask=no_ask)


def trades(data, ticker):
    rows, cursor = data["trades"], data["cursor"]
    if not isinstance(rows, list) or len(rows) > PAGE or not isinstance(cursor, str):
        raise ValueError
    result = []
    for row in rows:
        stamp = timestamp(row["created_time"])
        if stamp is None or row["ticker"] != ticker:
            raise ValueError
        # fromisoformat truncates fractional seconds after six digits.
        fraction = re.search(r"[.,][0-9]{6}([0-9]+)", row["created_time"])
        tail = fraction[1].rstrip("0") if fraction else ""
        side = row.get("taker_outcome_side")
        result.append(
            dict(
                time=(stamp, tail),
                price=amount(row.get("yes_price_dollars")),
                count=amount(row.get("count_fp")),
                taker=side if side in ("yes", "no") else None,
                block=row.get("is_block_trade") is True,
            )
        )
    result.sort(key=lambda item: item["time"], reverse=True)
    for item in result:
        item["time"] = display(item["time"][0])
    return dict(rows=result, more=bool(cursor))


class KalshiClient:
    def __init__(self, transport=None, budget=None, clock=time.monotonic):
        self.transport = transport or Urllib()
        self.budget = budget or Budget(0.5, 3)
        self.clock = clock
        self.lock = threading.Lock()
        self.until = 0

    def check_pause(self):
        with self.lock:
            left = self.until - self.clock()
            if left > 0:
                raise Limited(left)

    def get(self, kind, ticker=None, **query):
        if kind == "markets":
            path = "/markets"
        else:
            check_ticker(ticker, market=True)
            if kind == "market":
                path = f"/markets/{ticker}"
            elif kind == "book":
                path = f"/markets/{ticker}/orderbook"
                query = dict(depth=DEPTH)
            elif kind == "trades":
                path = "/markets/trades"
                query = dict(ticker=ticker, limit=PAGE)
            else:
                raise ValueError
        url = BASE + path + ("?" + urlencode(query) if query else "")
        self.check_pause()
        self.budget.spend(1)
        self.check_pause()
        reply = self.transport.request(
            url, timeout=time_left(4), limit=REPLY_BYTES, skip_429_body=True
        )
        if reply.status == 429:
            delay = parse_retry_after(reply.headers, cap=86400) or 60
            with self.lock:
                now = self.clock()
                self.until = max(self.until, now + delay)
                raise Limited(self.until - now)
        time_left()
        if (kind == "market" and reply.status == 404) or (
            kind == "markets" and reply.status == 400 and "cursor" not in query
        ):
            return None
        data = reply.json()
        if not isinstance(data, dict):
            raise ValueError
        return data

    def read_at(self):
        return display(datetime.now(UTC))

    def listing(self, event=None, series=None, cursor=None):
        if event is not None and series is not None:
            raise ValueError("invalid parameters")
        query = dict(status="open", limit=PAGE, mve_filter="exclude")
        if event is not None:
            check_ticker(event)
            query["event_ticker"] = event
        if series is not None:
            check_ticker(series)
            query["series_ticker"] = series
        if cursor is not None:
            if not valid_cursor(cursor):
                raise CursorRefused(Response(409, b"", {}))
            query["cursor"] = cursor
        with usable("Kalshi"):
            data = self.get("markets", **query)
            if data is None and (event or series):
                return None
            rows, following = data["markets"], data["cursor"]
            if not isinstance(rows, list) or len(rows) > PAGE:
                raise ValueError
            if following != "" and not valid_cursor(following):
                raise ValueError
            return dict(
                rows=[summary(row, event) for row in rows],
                next=following or None,
                read_at=self.read_at(),
            )

    def view(self, ticker):
        check_ticker(ticker, market=True)
        with usable("Kalshi"):
            data = self.get("market", ticker)
            if data is None:
                return None
            row = data["market"]
            if row["ticker"] != ticker:
                raise ValueError
            market = details(row)
            orders = book(row, self.get("book", ticker)["orderbook_fp"])
            recent = trades(self.get("trades", ticker), ticker)
            return dict(market=market, book=orders, trades=recent, read_at=self.read_at())
