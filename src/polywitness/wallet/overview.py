"""Shape Polymarket's own figures for the wallet overview page."""

import secrets
import threading
import time
from collections import OrderedDict
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urlsplit

from ..http import Offline, RemoteError, time_left
from .client import DATA, PAGE_MAX, PROFILE
from .normalize import INVALID, normalize_address, numeric

FAILED = "Polymarket did not return this part."
PERIODS = ("day", "week", "month", "all")
DAYS = dict(day=1, week=7, month=30)
PAGE = 50
PAYMENT_PAGE = 500
PAYMENTS = dict(redeems="REDEEM", rewards="REWARD", maker="MAKER_REBATE", taker="TAKER_REBATE")
PICTURE_HOST = "polymarket-upload.s3.us-east-2.amazonaws.com"
PICTURE_BYTES = 2 * 1024 * 1024

# Endpoint, sort, text fields and number fields. The page shows nothing else.
KINDS = dict(
    open=(
        "positions",
        "CURRENT_VALUE",
        ("title", "event_slug", "slug", "outcome", "token_id"),
        dict(
            size="current_size",
            average="avg_price",
            price="current_price",
            value="current_value",
            pnl="unrealized_pnl",
            fees="entry_fees_usdc",
        ),
    ),
    closed=(
        "closed_positions",
        "TIMESTAMP",
        ("title", "event_slug", "slug", "outcome", "token_id"),
        dict(bought="entry_cost_usdc", average="avg_price", pnl="realized_pnl"),
    ),
    activity=(
        "activity",
        None,
        ("title", "event_slug", "slug", "outcome", "type", "side"),
        dict(cash="usdc_size", size="size"),
    ),
    trades=(
        "trades",
        None,
        ("title", "event_slug", "slug", "outcome", "side"),
        dict(price="price", size="size"),
    ),
)


def number(value):
    try:
        return numeric(value, signed=True)
    except INVALID:
        return None


def whole(value):
    n = number(value)
    return int(n) if n is not None and n >= 0 and n == int(n) else None


def words(value, limit=300):
    return (value.strip()[:limit] or None) if isinstance(value, str) else None


def cost(value):
    """Polymarket reports a fee paid as a negative amount."""
    n = number(value)
    return None if n is None else 0.0 - n


def day(value):
    try:
        if isinstance(value, str):
            return datetime.fromisoformat(value).date().isoformat()
        seconds = whole(value)
        return datetime.fromtimestamp(seconds, UTC).date().isoformat() if seconds else None
    except ValueError, OverflowError, OSError:
        return None


def owned(rows, address):
    return [row for row in rows if (words(row.get("proxy_wallet")) or "").lower() == address]


def changes(points, now, complete=True):
    """Profit since the newest point at least a day, a week or a month old.

    The leaderboard's own figures for a period can be far off for a wallet that splits.
    """
    if not points:
        return {}
    found = {}
    for name, days in DAYS.items():
        before = [point for point in points if point[0] <= now - days * 86400]
        # A shorter history starts from zero.
        since, base = before[-1] if before else (points[0][0], 0)
        # An unreadable amount at either end leaves the result unknown. So does a point
        # without a date, because it could be either end.
        ends = (points[-1][1], base) if before else (points[-1][1], points[0][1])
        known = complete and None not in ends
        found[name] = dict(pnl=points[-1][1] - base if known else None, since=since)
    return found


def overview(client, address, pictures, clock=time.time):
    address = normalize_address(address)
    errors = {}

    def part(name, read):
        try:
            return read()
        except TimeoutError, Offline:
            raise
        except Exception:
            errors[name] = FAILED

    def data(route, **params):
        payload = client.get(DATA + "/" + route, user=address, **params)["data"]
        if payload and not isinstance(payload, dict):
            raise ValueError("invalid reply")
        return payload or {}

    def profile():
        try:
            p = client.get(PROFILE, address=address)
        except RemoteError as exc:
            # A wallet without a public profile. The rest is still reported.
            if exc.status != 404:
                raise
            p = {}
        p = p[0] if isinstance(p, list) and p else p or {}
        tier = p.get("takerTierName") or p.get("takerTier")
        return dict(
            name=words(p.get("name")) or words(p.get("pseudonym")),
            bio=words(p.get("bio"), 1000),
            joined=day(p.get("createdAt")),
            tier=words(str(tier)) if type(tier) in (str, int) else None,
            picture=pictures.offer(p.get("profileImage")),
        )

    def stats():
        found = data("user-stats")
        pnl = found.get("all_time_pnl")
        pnl = pnl if isinstance(pnl, dict) else {}
        names = "fees_refunded maker_rebate taker_rebate reward_income yield_income"
        return dict(
            {name: number(pnl.get(name)) for name in (names + " referral_income").split()},
            pnl=number(pnl.get("position_pnl")),
            realized=number(pnl.get("realized_pnl")),
            unrealized=number(pnl.get("unrealized_pnl")),
            fees_paid=cost(pnl.get("fees_paid")),
            trades=whole(pnl.get("trade_count")),
            markets=whole(found.get("trades")),
            views=whole(found.get("views")),
            joined=day(found.get("join_date")),
        )

    def period(name):
        board = data("leaderboard", time_period=name)
        return dict(
            board=number(board.get("pnl")),
            volume=number(board.get("volume")),
            pnl_rank=whole(board.get("rank_pnl")) or None,
            volume_rank=whole(board.get("rank_volume")) or None,
        )

    def series():
        points = data("user-pnl", interval="all", fidelity="1d").get("points") or []
        found = [(whole(p.get("timestamp")), number(p.get("position_pnl"))) for p in points]
        dated = sorted((p for p in found if p[0] is not None), key=lambda point: point[0])
        kept = [point for point in dated if point[1] is not None]
        return dict(
            points=kept,
            skipped=len(found) - len(kept),
            changes=changes(dated, clock(), len(dated) == len(found)),
        )

    answer = dict(
        address=address,
        profile=part("profile", profile),
        stats=part("stats", stats),
        value=part("value", lambda: number(data("value").get("value"))),
        periods={name: part(name, lambda: period(name)) for name in PERIODS},
        series=part("series", series),
        errors=errors,
    )
    # A wallet may have no profile, so an empty one does not count as an answer.
    if len(errors.keys() - {"profile"}) == len(PERIODS) + 3 and not any(
        (answer["profile"] or {}).values()
    ):
        raise RuntimeError("Polymarket returned no part of this wallet. Try again.")
    return answer


def rows(client, address, kind, cursor):
    if kind not in KINDS:
        raise ValueError("unknown kind of rows")
    address = normalize_address(address)
    endpoint, sort, texts, numbers = KINDS[kind]
    found, following = client.page(endpoint, address, PAGE, cursor or None, sort=sort)
    kept = owned(found, address)
    shown = []
    for row in kept:
        item = {name: words(row.get(name)) for name in texts}
        item |= {name: number(row.get(field)) for name, field in numbers.items()}
        if sort is None:
            item["timestamp"] = whole(row.get("timestamp"))
        shown.append(item)
    return dict(rows=shown, excluded=len(found) - len(kept), next=following)


def extras(client, address, part):
    """Read one page of open positions, or of one kind of payment, and add it up."""
    if part != "open" and part not in PAYMENTS:
        raise ValueError("unknown part of the extras")
    address = normalize_address(address)
    if part == "open":
        found, following = client.page("positions", address, PAGE_MAX, sort="CURRENT_VALUE")
    else:
        found, following = client.page(
            "activity", address, PAYMENT_PAGE, activity_type=PAYMENTS[part]
        )
    kept = owned(found, address)
    excluded = len(found) - len(kept)

    def total(rows, *fields, signed=True):
        """The first field less the others. One unreadable amount leaves it unknown."""
        try:
            if excluded and not kept:
                raise ValueError("no usable row")
            sums = [
                sum(
                    (numeric(row.get(field), signed=signed, exact=True) for row in rows),
                    Decimal(),
                )
                for field in fields
            ]
        except INVALID:
            return None
        return float(sums[0] - sum(sums[1:]))

    answer = dict(
        count=len(kept), complete=following is None and not excluded, excluded=excluded
    )
    if part != "open":
        return dict(answer, total=total(kept, "usdc_size", signed=False))
    ready = [row for row in kept if row.get("redeemable")]
    value = total(ready, "current_value")
    worthless = None if value is None else sum(not number(r["current_value"]) for r in ready)
    redeemable = dict(count=len(ready), worthless=worthless, value=value)
    if (excluded and not kept) or any(type(row.get("redeemable")) is not bool for row in kept):
        redeemable = dict.fromkeys(redeemable)
    return dict(
        answer,
        fees=total(kept, "entry_fees_usdc"),
        implied=total(kept, "total_cost_usdc", "entry_cost_usdc"),
        redeemable=redeemable,
    )


class Pictures:
    """Remember listed picture addresses, so a page can only ask for one of those."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.saved = OrderedDict()

    def offer(self, url):
        try:
            parts = urlsplit(url if isinstance(url, str) else "")
        except ValueError:
            return None
        # The whole network location, so a user name or a port is refused too.
        if parts.scheme != "https" or parts.netloc != PICTURE_HOST:
            return None
        token = secrets.token_urlsafe()
        with self.lock:
            self.saved[token] = url, self.clock() + 600
            while len(self.saved) > 64:
                self.saved.popitem(last=False)
        return token

    def find(self, token):
        with self.lock:
            url, expires = self.saved.get(token, (None, 0))
            if url is not None and self.clock() >= expires:
                del self.saved[token]
                return None
            return url


def picture_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def picture(transport, url):
    """Return the bytes of a listed picture, or None for anything else."""
    if url is None:
        return None
    try:
        reply = transport.request(url, timeout=time_left(10), limit=PICTURE_BYTES)
    except Exception:
        return None
    return reply.body if reply.status == 200 and picture_type(reply.body) else None
