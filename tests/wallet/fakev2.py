"""Synthetic venue. Every page goes through the client's HTTP boundary."""

import json
import time
from collections import Counter
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from polywitness.http import Response
from polywitness.wallet.client import PolymarketClient

ADDRESS = "0x" + "0" * 39 + "a"
SIBLING = "0x" + "0" * 39 + "c"
CID = "0x" + "0" * 63 + "b"
TYPES = set(
    "TRADE SPLIT MERGE REDEEM CONVERSION MIGRATION REWARD YIELD MAKER_REBATE "
    "TAKER_REBATE REFERRAL_REWARD DEPOSIT WITHDRAWAL DIRECTIONAL_SPLIT "
    "DIRECTIONAL_MERGE THRESHOLD_COMPOSE THRESHOLD_DECOMPOSE TIP".split()
)


def reply(data, status=200, **headers):
    return Response(status, json.dumps(data).encode(), headers)


def refused():
    return reply(dict(error="invalid cursor", code="invalid_request", retryable=False), 400)


def reward(timestamp, **fields):
    return dict(
        dict(timestamp=timestamp, type="REWARD", usdc_size=1, proxy_wallet=ADDRESS), **fields
    )


def position(token, clock=None, **fields):
    return dict(
        dict(
            token_id=str(token),
            proxy_wallet=ADDRESS,
            condition_id=CID,
            outcome="Up",
            size=1,
            current_price=0.4,
            current_value=0.4,
            last_event_at=clock,
        ),
        **fields,
    )


class Venue:
    def __init__(self, now=None, *, history_page_limit=1000):
        self.history_page_limit = history_page_limit
        self.now = int(time.time()) if now is None else now
        self.history = {"activity": {}, "trades": {}}
        self.books = {"OPEN": {}, "CLOSED": {}}
        self.markets = {CID: dict(conditionId=CID)}
        self.combos = {"combo_positions": [], "combo_activity": []}
        self.events = {}
        self.profile = {}
        self.summary = {
            "user-stats": dict(
                trades=4, biggest_win=7, views=3, join_date="2025", all_time_pnl=10
            ),
            "value": dict(value=6),
            "leaderboard": dict(pnl=11, volume=100, rank_pnl=0, rank_volume=8),
            "user-pnl": dict(points=[dict(timestamp=1, realized=3)]),
        }
        self.sequence = 0
        self.cursors = {}
        self.serial = 0
        self.zero_first = False
        self.accounts = {}
        self.hooks = {}
        self.faults = {}
        self.rewrite = {}
        self.calls = []
        self.counts = Counter()
        self.sleep = Mock()
        self.client = PolymarketClient(self, Mock(), sleep=self.sleep)

    def add(self, *rows, route="activity", taker=True):
        for row in rows:
            self.sequence += 1
            self.history[route][self.sequence] = (row, taker)

    def put(self, *rows, status="OPEN"):
        for row in rows:
            self.books[status][row.get("proxy_wallet"), row.get("token_id")] = row

    def revoke(self):
        self.cursors.clear()

    def queries(self, endpoint):
        return [q for name, q in self.calls if name == endpoint]

    def request(self, url, body=None, timeout=10):
        parts = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
        route = parts.path.removeprefix("/v2/").lstrip("/")
        if route.endswith("/combos"):
            route = "combo_" + route.split("/")[0]
        status = q.get("status", "OPEN") if route == "positions" else None
        endpoint = "closed_positions" if status == "CLOSED" else route
        self.calls.append((endpoint, q))
        self.counts[endpoint] += 1
        key = endpoint, self.counts[endpoint]
        if key in self.hooks:
            self.hooks[key]()
        if key in self.faults:
            error = self.faults[key]
            if isinstance(error, BaseException):
                raise error
            if isinstance(error, int):
                return reply(
                    "upstream message", error, **({"Retry-After": "3"} if error == 429 else {})
                )
            return error
        if parts.netloc == "gamma-api.polymarket.com" and parts.path == "/events":
            return reply([self.events[q["slug"]]] if q["slug"] in self.events else [])
        if parts.netloc == "gamma-api.polymarket.com" and parts.path == "/markets":
            ids = parse_qs(parts.query)["condition_ids"]
            return reply(
                [
                    self.markets[c]
                    for c in ids
                    if c in self.markets
                    and self.markets[c].get("closed", False) == (q["closed"] == "true")
                ]
            )
        if parts.netloc == "polymarket.com" and parts.path == "/api/profile/userData":
            return reply(self.profile)
        if parts.netloc != "data-api.polymarket.com" or not parts.path.startswith("/v2/"):
            return reply("retired", 410)
        user = q.get("user")
        limit = int(q.get("limit", 100))
        sort = q.get("sort_by", "CURRENT_VALUE" if status else "TIMESTAMP")
        direction = q.get("sort_direction", "DESC")
        types = set(q["type"].split(",")) if "type" in q else set()
        if (
            not user
            or "offset" in q
            or limit > 1000
            or types - TYPES
            or (route == "activity" and sort != "TIMESTAMP")
            or (status == "CLOSED" and "include_archived" in q)
        ):
            return reply(dict(error="bad query"), 400)
        if route in self.summary:
            return reply(dict(data=self.summary[route]))
        if route not in self.history and route not in self.combos and route != "positions":
            return reply("retired", 410)

        if route in self.history:
            limit = min(limit, self.history_page_limit)
        binding = route, user, status, sort, direction
        anchor = None
        if "cursor" in q:
            saved = self.cursors.get(q["cursor"])
            if not saved or saved[0] != binding:
                return refused()
            _, width, anchor = saved
            if route != "activity":
                limit = width

        wallets = {user}
        if status != "OPEN":
            wallets.update(self.accounts.get(user, ()))
        rows = []
        if route in self.combos:
            for sequence, row in enumerate(self.combos[route]):
                if row.get("proxy_wallet") not in wallets:
                    continue
                if route == "combo_activity":
                    clock = (row["block_number"], int(row["id"].rsplit("-", 1)[1]))
                else:
                    clock = row["updated_at_micros"]
                rows.append(((clock, sequence), row))
        elif status:
            for row in self.books[status].values():
                if row.get("proxy_wallet") not in wallets:
                    continue
                clock = row.get("last_event_at") or 0
                if ("start" in q or "end" in q) and not clock:
                    continue
                if status == "OPEN" and (
                    float(row.get("size", 1)) < 0.1
                    or (row.get("archived") and q.get("include_archived") != "true")
                ):
                    continue
                value = (
                    (clock or (0 if self.zero_first else float("inf")))
                    if sort == "TIMESTAMP"
                    else float(row.get("current_value", 0))
                )
                rows.append(((value, row.get("token_id", ""), row["proxy_wallet"]), row))
        else:
            start = int(q.get("start", 0)) or self.now - 3 * 365 * 86400
            end = int(q.get("end", 0)) or self.now + 86400
            for sequence, (row, taker) in self.history[route].items():
                if (
                    row["proxy_wallet"].lower() not in wallets
                    or not start <= row["timestamp"] <= end
                ):
                    continue
                if route == "activity":
                    if types and row["type"] not in types:
                        continue
                    if (
                        row["type"] in ("DEPOSIT", "WITHDRAWAL")
                        and q.get("exclude_deposits_withdrawals") != "false"
                    ):
                        continue
                elif (not taker and q.get("taker_only") != "false") or float(
                    row.get("size", 1)
                ) < 0.01:
                    continue
                rows.append(((row["timestamp"], sequence), row))
        descending = direction == "DESC"
        rows.sort(reverse=descending)
        if anchor is not None:
            rows = [(k, r) for k, r in rows if (k < anchor if descending else k > anchor)]
        following = None
        if len(rows) > limit:
            self.serial += 1
            following = f"page+{self.serial}="
            self.cursors[following] = binding, limit, rows[limit - 1][0]
        envelope = dict(
            data=[r.copy() for _, r in rows[:limit]],
            pagination=dict(
                has_more=following is not None, next_cursor=following, limit=limit, offset=0
            ),
        )
        if key in self.rewrite:
            envelope = self.rewrite[key](envelope)
        return reply(envelope)


def buy(k, cid=CID, **fields):
    return (
        reward(
            1000 + k,
            type="TRADE",
            size=1,
            price=0.1,
            usdc_size=0.1,
            side="BUY",
            token_id=str(k + 1),
            condition_id=cid,
            outcome="Up",
        )
        | fields
    )


def market(price, cid=CID):
    return dict(conditionId=cid, outcomes=["Up", "Down"], outcomePrices=[price, 1 - price])


def account(
    n=1, price=0.2, *, conditions=(CID,), hidden=False, trades=None, quotes=1, closed=0
):
    venue = Venue()
    for route, count in (("activity", n), ("trades", n if trades is None else trades)):
        venue.add(*(buy(k, conditions[k % len(conditions)]) for k in range(count)), route=route)
    venue.markets = {c: market(price, c) for c in conditions}
    for status, num in (("OPEN", 0 if hidden else quotes), ("CLOSED", closed)):
        venue.put(
            *(
                position(
                    i,
                    i + 1,
                    current_price=price,
                    outcome=("Up", "Down", "Left", "Right")[i % 4],
                )
                for i in range(num)
            ),
            status=status,
        )
    return venue.client


def interrupt(client, endpoint, message="interrupted", *, at=1, error=OSError):
    for i in range(3):
        client.transport.faults[endpoint, at + i] = error(message)


def shift(client, *routes):
    """Add a late row after the page at the head has been served."""
    venue = client.transport
    for route in routes:
        venue.hooks[route, venue.counts[route] + 2] = lambda r=route: venue.add(
            buy(100), route=r
        )
