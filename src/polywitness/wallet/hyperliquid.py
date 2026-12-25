"""Read a wallet's public figures from Hyperliquid."""

import secrets
import threading
import time
from collections import OrderedDict
from contextlib import suppress

from ..http import Budget, Response, Urllib
from .client import CursorRefused
from .normalize import normalize_address
from .overview import number, whole, words
from .sites import early, gather, post, usable

SITE = "Hyperliquid"
INFO = "https://api.hyperliquid.xyz/info"
# Every read this client can send, with its documented weight.
WEIGHTS = dict(
    portfolio=20,
    clearinghouseState=2,
    spotClearinghouseState=2,
    userAbstraction=20,
    userFills=20,
    frontendOpenOrders=20,
    perpDexs=20,
)
PERIODS = dict(day="day", week="week", month="month", all="allTime")
MODES = ("unifiedAccount", "portfolioMargin", "disabled", "default", "dexAbstraction")
SIDES = dict(B="buy", A="sell")
FILLS = 2000
# The documented size of the longest reply. A longer one is refused.
LONGEST = dict(userFills=FILLS, frontendOpenOrders=5000)
# Several times the number of coins that any exchange lists.
POSITIONS = 2000
PAGE = 50
# Many times the points of any real history. It bounds the reply to the page.
POINTS = 2000
# The first exchange has no name of its own.
DEFAULT = "default"


class HyperliquidClient:
    def __init__(self, transport=None, budget=None, clock=time.monotonic):
        self.transport = transport or Urllib()
        self.budget = budget or Budget(600 / 60, 200)
        self.clock = clock
        self.pages = Pages(clock)
        self.listed = (), 0

    def read(self, kind, user=None, dex=None):
        if kind not in WEIGHTS:
            raise ValueError("unsupported read")
        body = dict(type=kind, user=user, dex=dex)
        self.budget.spend(WEIGHTS[kind])
        reply = post(self.transport, INFO, {k: v for k, v in body.items() if v is not None})
        if isinstance(reply, list) and len(reply) > LONGEST.get(kind, len(reply)):
            raise ValueError("too many rows")
        if kind == "userFills" and isinstance(reply, list):
            # Twenty returned fills cost one more.
            self.budget.charge((len(reply) + 19) // 20)
        return reply

    def exchanges(self):
        """The names of the other perp exchanges, remembered for an hour."""
        names, expires = self.listed
        if self.clock() >= expires:
            reply = self.read("perpDexs")
            # The first entry is null and stands for the default exchange.
            if not isinstance(reply, list) or not reply or reply[0] is not None:
                raise ValueError("invalid exchange list")
            found = [words(row["name"], 60) for row in reply if row]
            names = [name for name in found if name and name != DEFAULT]
            self.listed = names, self.clock() + 3600
        return names


class Pages:
    """Keep a few lists for ten minutes, so their next page needs no request."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.saved = OrderedDict()

    def first(self, owner, rows, **extra):
        if len(rows) <= PAGE:
            # Nothing is left to ask for, so it takes no place from another list.
            return dict(rows=rows, next=None, **extra)
        token = secrets.token_urlsafe()
        with self.lock:
            self.saved[token] = owner, rows, extra, self.clock() + 600
            while len(self.saved) > 8:
                self.saved.popitem(last=False)
        return self.cut(token, 0, rows, extra)

    def later(self, owner, cursor):
        token, _, start = cursor.partition(".")
        with self.lock:
            kept, rows, extra, expires = self.saved.get(token, (None, (), {}, 0))
        starts = {str(n): n for n in range(0, len(rows), PAGE)}
        if kept != owner or self.clock() >= expires or start not in starts:
            raise CursorRefused(Response(409, b"", {}))
        return self.cut(token, starts[start], rows, extra)

    @staticmethod
    def cut(token, start, rows, extra):
        end = start + PAGE
        following = f"{token}.{end}" if end < len(rows) else None
        return dict(rows=rows[start:end], next=following, **extra)


def seconds(value):
    ms = whole(value)
    return None if ms is None else ms // 1000


def history(points):
    """Dated points in time order, or nothing if a point without a date could be an end."""
    found = [(seconds(when), number(amount)) for when, amount in points]
    if any(when is None for when, _ in found):
        return []
    return sorted(found, key=lambda point: point[0])


def account(reply):
    """Value and profit from the combined figures only. Profit is after fees and funding."""
    parts = dict(reply)
    periods, series = {}, {}
    for name, source in PERIODS.items():
        part = parts.get(source) or {}
        listed = part.get("pnlHistory") or []
        if len(listed) > POINTS:
            raise ValueError("too many points")
        points = history(listed)
        pnl = points[-1][1] if points else None
        periods[name] = dict(
            pnl=pnl,
            volume=number(part.get("vlm")),
            since=points[0][0] if points else None,
        )
        # The last point is the figure of the period. Without that figure nothing is drawn.
        kept = [point for point in points if pnl is not None and None not in point]
        series[name] = dict(points=kept, skipped=len(listed) - len(kept))
    values = history((parts.get("day") or {}).get("accountValueHistory") or [])
    return dict(
        value=values[-1][1] if values else None,
        periods=periods,
        # Each period has its own history, counted from zero at the start of that period.
        series=series,
    )


def positions(reply):
    if len(reply["assetPositions"]) > POSITIONS:
        raise ValueError("too many rows")
    shown = []
    for row in reply["assetPositions"]:
        p = row["position"]
        size = number(p.get("szi"))
        shown.append(
            dict(
                coin=words(p.get("coin"), 60),
                side=("long" if size > 0 else "short") if size else None,
                size=None if size is None else abs(size),
                entry=number(p.get("entryPx")),
                value=number(p.get("positionValue")),
                unrealized=number(p.get("unrealizedPnl")),
                leverage=number((p.get("leverage") or {}).get("value")),
                liquidation=number(p.get("liquidationPx")),
                # Positive means that the wallet paid.
                funding=number((p.get("cumFunding") or {}).get("sinceOpen")),
            )
        )
    return shown


def balances(reply):
    return [
        dict(
            coin=words(row.get("coin"), 60),
            total=number(row.get("total")),
            hold=number(row.get("hold")),
        )
        for row in reply["balances"]
    ]


def overview(client, address):
    address = normalize_address(address)

    def portfolio():
        found = account(client.read("portfolio", address))
        if found == account({}):
            raise ValueError("no figures")
        return found

    def mode():
        found = client.read("userAbstraction", address)
        if found not in MODES:
            raise ValueError("unknown account mode")
        return found

    found, errors = gather(
        SITE,
        dict(
            portfolio=portfolio,
            positions=lambda: positions(client.read("clearinghouseState", address)),
            balances=lambda: balances(client.read("spotClearinghouseState", address)),
            mode=mode,
        ),
    )
    unknown = dict(pnl=None, volume=None, since=None)
    figures = found.pop("portfolio") or dict(
        value=None, periods=dict.fromkeys(PERIODS, unknown), series=None
    )
    return dict(
        site="hyperliquid",
        address=address,
        **figures,
        **found,
        # The balances and the account figures cover more than this one exchange.
        positions_exchange=DEFAULT,
        errors=errors,
    )


def fill(row):
    return dict(
        time=seconds(row.get("time")),
        coin=words(row.get("coin"), 60),
        side=SIDES.get(row.get("side")),
        direction=words(row.get("dir"), 60),
        price=number(row.get("px")),
        size=number(row.get("sz")),
        # Before fees. The fee already contains any builder fee.
        closed_pnl=number(row.get("closedPnl")),
        fee=number(row.get("fee")),
        fee_token=words(row.get("feeToken"), 60),
    )


def order(row):
    triggered = row.get("isTrigger")
    reduces = row.get("reduceOnly")
    return dict(
        time=seconds(row.get("timestamp")),
        coin=words(row.get("coin"), 60),
        side=SIDES.get(row.get("side")),
        type=words(row.get("orderType"), 60),
        price=number(row.get("limitPx")),
        size=number(row.get("sz")),
        trigger=number(row.get("triggerPx")) if triggered is True else None,
        reduce_only=reduces if isinstance(reduces, bool) else None,
    )


def newest(reply, shape):
    if not isinstance(reply, list):
        raise ValueError("invalid reply")
    # Rows of one moment keep the order they arrived in.
    shown = [shape(row) for row in reply]
    return sorted(shown, key=lambda row: row["time"] or 0, reverse=True)


def rows(client, address, kind, cursor, exchange=None):
    address = normalize_address(address)
    if kind not in ("fills", "orders", "positions"):
        raise ValueError("unknown kind of rows")
    if kind == "fills" and exchange:
        raise ValueError("fills cover every exchange")
    exchange = exchange or DEFAULT
    owner = address, kind, exchange
    if cursor and kind != "positions":
        return client.pages.later(owner, cursor)
    if kind == "fills":
        with usable(SITE):
            reply = client.read("userFills", address)
            found = newest(reply, fill)
            return client.pages.first(owner, found, capped=len(reply) >= FILLS)
    dex = names = None
    if exchange != DEFAULT:
        with usable(SITE):
            names = list(client.exchanges())
        if exchange not in names:
            raise ValueError("unknown exchange")
        dex = exchange
    with usable(SITE):
        if kind == "orders":
            found = newest(client.read("frontendOpenOrders", address, dex), order)
            return client.pages.first(owner, found, exchange=exchange)
        shown = positions(client.read("clearinghouseState", address, dex))
    if names is None:
        # These rows do not need the list, so they are shown without it.
        with suppress(Exception), early():
            names = list(client.exchanges())
    return dict(rows=shown, next=None, exchange=exchange, exchanges=names)
