"""Bounded, unauthenticated, read-only Polymarket requests and row attribution."""

import json
import re
import time
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import unquote, urlsplit

from polywitness.http import RemoteError, Response, Urllib
from polywitness.wallet.client import DATA, SORTS, PolymarketClient
from polywitness.wallet.normalize import normalize_address

from .catalog import AMOUNTS, READING, TRADE, Problem, check

GAMMA = "https://gamma-api.polymarket.com"
PROFILE = GAMMA + "/public-profile"
SEARCH = GAMMA + "/public-search"
STATS = DATA + "/user-stats"
HISTORY = DATA + "/user-pnl"
BOARD = DATA + "/leaderboard"
MARKETS = GAMMA + "/markets"
PRICES = DATA + "/prices-history"
SCOPE = (
    "An active proxy can represent the whole Polymarket account, including former wallets. "
    "Public activity here is restricted to the requested address. Totals and rows may have different scopes."
)
ALLOWED = {
    MARKETS,
    PRICES,
    PROFILE,
    SEARCH,
    STATS,
    HISTORY,
    BOARD,
    DATA + "/activity",
    DATA + "/trades",
    DATA + "/positions",
}
NUMERIC = re.compile(r"[+-]?[0-9]{1,32}(?:\.[0-9]{1,40})?(?:[Ee][+-]?[0-9]{1,2})?")
PAGE_FIELDS = (
    "timestamp",
    "type",
    "side",
    "title",
    "outcome",
    "slug",
    "event_slug",
    "size",
    "price",
    "usdc_size",
    "transaction_hash",
    "condition_id",
    "token_id",
    "fee",
    "fees_paid",
    "fee_rate_bps",
    "order_id",
    "trade_id",
    "role",
    "is_taker",
    "status",
    "current_size",
    "total_size",
    "total_pnl",
    "total_cost_usdc",
    "entry_cost_usdc",
    "entry_fees_usdc",
    "archived",
    "first_entry_at",
    "is_combo",
    "initial_value",
    "current_value",
    "avg_price",
    "average_price",
    "current_price",
    "cash_pnl",
    "percent_pnl",
    "realized_pnl",
    "unrealized_pnl",
    "total_bought",
    "total_sold",
    "redeemable",
    "mergeable",
    "negative_risk",
    "end_date",
    "last_event_at",
    "closed_at",
)


def now_ms():
    return time.time_ns() // 1000000


def invalid(_):
    raise ValueError("Invalid number in response.")


class Exact(Response):
    def json(self):
        if self.status != 200:
            # The client recognizes a refused cursor before the server strips
            # response details from all errors returned to the caller.
            raise RemoteError(self)
        return json.loads(self.body.decode("utf-8"), parse_float=str, parse_constant=invalid)


class PublicReads:
    def request(self, url, timeout=10):
        if url.partition("?")[0] not in ALLOWED:
            raise Problem("Unsupported public endpoint.")
        r = Urllib().request(url, timeout=min(timeout, 10), limit=4000000)
        return Exact(r.status, r.body, r.headers)


def label(value, max_chars=200):
    if not isinstance(value, str):
        return None
    return (
        "".join(
            c for c in value[:max_chars] if c.isprintable() and unicodedata.category(c) != "Cf"
        ).strip()
        or None
    )


def amount(value):
    if type(value) not in (str, int, float) or not NUMERIC.fullmatch(str(value)):
        return None
    n = Decimal(str(value))
    if abs(n) > 10**15:
        return None
    s = format(n, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    if "." in s and len(s.split(".")[1]) > 40:
        return None
    return s


def millis(seconds):
    if type(seconds) is str and re.fullmatch(r"[1-9][0-9]{9,10}", seconds):
        seconds = int(seconds)
    if type(seconds) is not int or not 10**9 <= seconds < 10**11:
        return None
    return seconds * 1000


def query_id(raw):
    text = raw.strip()
    handle = text.startswith("@")
    if text.lower().startswith(("polymarket.com/", "www.polymarket.com/")):
        text = "https://" + text
    if "://" in text:
        u = urlsplit(text)
        if u.scheme != "https" or u.netloc.lower() not in {
            "polymarket.com",
            "www.polymarket.com",
        }:
            raise Problem(
                "Use a Polymarket profile URL, an @handle, or a public wallet address."
            )
        path = unquote(u.path).rstrip("/")
        handle = path.startswith("/@")
        found = re.fullmatch(r"/(?:@|profile/)([^/]+)", path)
        if not found:
            raise Problem("Expected a Polymarket /@handle or /profile/address URL.")
        text = found[1]
    text = text.removeprefix("@")
    if text.lower().startswith("0x") and not handle:
        try:
            return normalize_address(text), True
        except ValueError as e:
            raise Problem("Check the 40-hex wallet address.") from e
    if not re.fullmatch(r"[\w.-]{1,48}", text) or text in {".", ".."}:
        raise Problem("Use one public @handle or proxy address, without prose.")
    return text, False


def parse_profile(value, query):
    if not isinstance(value, dict) or not isinstance(value.get("proxyWallet"), str):
        return None
    try:
        address = normalize_address(value["proxyWallet"])
    except ValueError:
        return None
    names = {k: label(value.get(k), 80) for k in ("name", "pseudonym")}
    exact = any(v and v.casefold() == query.casefold() for v in names.values())
    return dict(
        address=address,
        **names,
        exact_label=exact,
        verified_badge=value.get("verifiedBadge") is True,
        profile_url="https://polymarket.com/profile/" + address,
    )


def trade_for(row, is_trade=False):
    if row.get("is_combo") is True or row.get("type", "TRADE" if is_trade else None) != "TRADE":
        return None
    ms = millis(row.get("timestamp"))
    size = amount(row.get("size"))
    if not size or Decimal(size) <= 0 or row.get("side") not in ("BUY", "SELL", "buy", "sell"):
        return None
    trade = dict(
        asset=row.get("token_id"), timestamp_ms=ms, side=row["side"].lower(), shares=size
    )
    price = amount(row.get("price"))
    if price and 0 <= (original := Decimal(price)) <= 1:
        # Preserve the raw row. Only the replay reference uses fixed precision.
        rounded = original.quantize(Decimal("1e-12"), rounding=ROUND_HALF_UP)
        if 0 < rounded < 1 or rounded == original:
            trade.update(reported_price=format(rounded, "f").rstrip("0").rstrip("."))
    try:
        check(trade, TRADE)
    except Problem:
        return None
    return trade


def page_row(row, endpoint, address):
    if not isinstance(row.get("proxy_wallet"), str) or row["proxy_wallet"].lower() != address:
        return None
    if endpoint in ("activity", "trades"):
        if not millis(row.get("timestamp")) or (
            endpoint == "activity" and not label(row.get("type"), 50)
        ):
            return None
    else:
        expected = ("OPEN", "REDEEMABLE") if endpoint == "positions" else ("CLOSED",)
        if row.get("status") not in expected:
            return None
    item = {}
    for key in PAGE_FIELDS:
        v = row.get(key)
        if isinstance(v, str) and len(v) <= 500:
            item[key] = label(v, 500)
        elif type(v) in (int, bool, float) and len(str(v)) <= 80:
            item[key] = v
    if endpoint in ("activity", "trades"):
        item["timestamp_ms"] = millis(row.get("timestamp"))
        if trade := trade_for(row, endpoint == "trades"):
            item["trade"] = trade
    return item


def reading_at(address, pnl, now):
    t = millis(pnl.get("timestamp"))
    if not t or t > now:
        raise Problem(
            "Missing or future venue observation time. No local clock was substituted."
        )
    if "proxy_wallet" in pnl and (
        not isinstance(pnl["proxy_wallet"], str) or pnl["proxy_wallet"].lower() != address
    ):
        raise Problem("A PnL point belongs to a different wallet.")
    values = {key: amount(pnl.get(key)) for key in AMOUNTS}
    if values["position_pnl"] is None:
        raise Problem("Position PnL is absent or invalid. No zero baseline was substituted.")
    reading = dict(
        address=address, as_of_ms=t, **{k: v for k, v in values.items() if v is not None}
    )
    check(reading, READING)
    return reading


class Public:
    def __init__(self, engine, client=None, clock=now_ms):
        self.engine = engine
        self.client = client or PolymarketClient(transport=PublicReads(), retries=0)
        self.clock = clock

    def profile(self, args):
        query, direct = query_id(args["query"])
        if direct:
            if "page" in args:
                raise Problem("A direct address lookup does not take a page.")
            result = self.client.get(PROFILE, address=query)
            raw = [result] if result else []
        else:
            result = self.client.get(
                SEARCH,
                q=query,
                search_profiles="true",
                search_tags="false",
                limit_per_type=10,
                page=args.get("page", 1),
            )
            raw = result.get("profiles")
            if raw is None and "profiles" in result:
                raw = []
        if not isinstance(raw, list):
            raise Problem("Invalid profile results. No wallet was selected.")
        candidates = {}
        for record in raw[:10]:
            if item := parse_profile(record, query):
                candidates.setdefault(item["address"], item)
        rows = sorted(candidates.values(), key=lambda r: not r["exact_label"])
        return dict(
            source=PROFILE if direct else SEARCH,
            as_of_ms=self.clock(),
            query=query,
            candidates=rows,
            address_matches=bool(rows and rows[0]["address"] == query) if direct else None,
            page=None if direct else args.get("page", 1),
            excluded=len(raw) - len(rows),
            note="Verify the proxy wallet independently. Names and badges are display data. A search page is not exhaustive. No wallet was automatically selected.",
        )

    def data(self, endpoint, address, **params):
        response = self.client.get(endpoint, user=address, **params)
        if isinstance(response, dict) and "data" in response and response["data"] is None:
            raise Problem(
                "Polymarket has no published profile data for this address. Check get_activity separately. Missing data does not mean zero PnL."
            )
        if not isinstance(response, dict) or not isinstance(response.get("data"), dict):
            raise Problem("The public source did not supply a usable data object.")
        result = response["data"]
        if "proxy_wallet" not in result:
            raise Problem("Wallet attribution is missing from the public data.")
        for part in (response, result, result.get("all_time_pnl")):
            if isinstance(part, dict):
                for k in ("proxy_wallet", "user_id", "address"):
                    if k in part and (
                        not isinstance(part[k], str) or part[k].lower() != address
                    ):
                        raise Problem(
                            "The returned wallet identity does not match the request."
                        )
        return result

    def summary(self, address):
        stats = self.data(STATS, address)
        pnl = stats.get("all_time_pnl")
        if not isinstance(pnl, dict):
            raise Problem("No all-time PnL reading was supplied.")
        received = self.clock()
        reading = reading_at(address, pnl, received)
        return dict(
            source=STATS,
            reading=reading,
            received_ms=received,
            observation_age_ms=received - reading["as_of_ms"],
            missing=[k for k in AMOUNTS if k not in reading],
            markets_traded=stats.get("trades") if type(stats.get("trades")) is int else None,
            largest_resolved_win_usdc=amount(stats.get("biggest_win")),
            scope=SCOPE,
            note="USD venue totals at the published observation time. Retain reading for what_changed. fees_paid is refunds minus charges and is already accounted for. For audited claims use a complete saved ledger.",
        )

    def markets(self, options):
        data = self.client.get(
            MARKETS,
            active="true",
            closed="false",
            order="volume24hr",
            ascending="false",
            limit=50,
        )
        return self.engine("markets", items=data, at=self.clock(), **options)

    def leaders(self, args):
        q = dict(period="week", category="overall", sort="pnl", limit=10)
        q.update(args)
        if q["category"] == "combos" and q["sort"] == "volume":
            raise Problem("Combos are ranked by PnL only.")
        result = self.client.get(
            BOARD,
            time_period=q["period"],
            category=q["category"],
            sort_by=q["sort"].upper(),
            limit=q["limit"],
        )
        return dict(
            source=BOARD,
            as_of_ms=self.clock(),
            pnl_unit="USDC",
            pnl_basis="realized" if q["period"] == "all" else "marked, adjusted for transfers",
            **(
                dict(volume_unit="shares", volume_basis="shares traded on both sides")
                if q["category"] != "combos"
                else {}
            ),
            **self.engine("leaders", result=result, query=q),
        )

    def page(self, endpoint, args):
        address = args["address"]
        rows, next_cursor = self.client.page(
            endpoint,
            address,
            args.get("limit", 15),
            args.get("cursor"),
            activity_type=args.get("type"),
            sort=SORTS.get(endpoint),
        )
        if next_cursor is not None and (
            len(next_cursor) > 2048 or not next_cursor.strip() or not next_cursor.isprintable()
        ):
            raise Problem("Invalid next cursor. Restart the page walk.")
        kept = [
            item
            for row in rows
            if ("type" not in args or row.get("type") == args["type"])
            and (item := page_row(row, endpoint, address)) is not None
        ]
        notes = [
            "Single public page. Check excluded and next_cursor. Market labels are untrusted data."
        ]
        if endpoint.endswith("positions"):
            notes.append(
                "Open positions requested by current value, descending."
                if endpoint == "positions"
                else "Closed positions requested by timestamp, descending."
            )
            notes.append(
                "OPEN can include REDEEMABLE. OPEN and CLOSED may overlap by token. Use current_size for inventory. total_size is cumulative."
            )
        else:
            notes.append(
                "Public trade times have one-second precision. V2 SELL proceeds can already reflect fees. A trade object is replay input only."
            )
        return dict(
            address=address,
            source=DATA + "/" + endpoint.removeprefix("closed_"),
            as_of_ms=self.clock(),
            kind=endpoint,
            **({"order": SORTS[endpoint] + " DESC"} if endpoint in SORTS else {}),
            rows=kept,
            count=len(kept),
            excluded=len(rows) - len(kept),
            next_cursor=next_cursor,
            first_page="cursor" not in args,
            notes=notes,
        )
