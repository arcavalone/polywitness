import os
import time
import unittest
from unittest.mock import patch

from polywitness.http import Offline, RemoteError, guard, request_deadline
from polywitness.wallet.client import DATA, PROFILE, CursorRefused, PaginationError
from tests.wallet.fakev2 import (
    ADDRESS,
    CID,
    SIBLING,
    Venue,
    market,
    position,
    refused,
    reply,
    reward,
)


class Client(unittest.TestCase):
    def setUp(self):
        self.venue = Venue()
        self.client = self.venue.client

    def test_combo_routes(self):
        for endpoint, route, cap, params in (
            ("combo_activity", "activity/combos", 500, {}),
            (
                "combo_positions",
                "positions/combos",
                100,
                dict(updated_after=0, sort_by="UPDATED", sort_direction="ASC"),
            ),
        ):
            with patch.object(self.client, "get") as get:
                get.return_value = dict(
                    data=[], pagination=dict(has_more=False, next_cursor=None)
                )
                self.assertEqual(
                    self.client.page(
                        endpoint, ADDRESS, 1000, "page", end=1, activity_type="TRADE"
                    ),
                    ([], None),
                )
                get.assert_called_once_with(
                    DATA + "/" + route, user=ADDRESS, limit=cap, cursor="page", **params
                )
                get.return_value["data"] = [{}] * (cap + 1)
                with self.assertRaises(PaginationError):
                    self.client.page(endpoint, ADDRESS, 1000)
                get.return_value["data"] = []
                self.client.page(endpoint, ADDRESS, 3)
                get.assert_called_with(DATA + "/" + route, user=ADDRESS, limit=3, **params)

    def test_events(self):
        question = dict(conditionId="ABC", outcomes='["Yes","No"]', extra=5)
        event = dict(slug="final", markets=[question])
        with patch.object(self.client, "get", return_value=[]) as get:
            self.assertIsNone(self.client.events("final"))
            get.assert_called_once_with("https://gamma-api.polymarket.com/events", slug="final")
            get.return_value = [event]
            self.assertEqual(
                self.client.events("final"),
                dict(
                    slug="final",
                    negRiskAugmented=None,
                    negRiskMarketID=None,
                    markets=[
                        dict(
                            conditionId="abc",
                            active=None,
                            outcomes=["Yes", "No"],
                            negRiskMarketID=None,
                        )
                    ],
                ),
            )
            for malformed in (
                None,
                {},
                [None],
                [event, event],
                [dict(event, slug="semi")],
                [dict(event, markets={})],
                *[
                    [dict(event, markets=[m])]
                    for m in [
                        None,
                        dict(question, conditionId=1),
                        dict(question, outcomes="bad"),
                        dict(question, outcomes=[1]),
                        dict(question, outcomes={}),
                    ]
                ],
            ):
                get.return_value = malformed
                with (
                    self.subTest(malformed=malformed),
                    self.assertRaisesRegex(ValueError, "^invalid event response$"),
                ):
                    self.client.events("final")

    def test_public_tools_guard(self):
        from polywitness.mcp.tools import TOOLS
        from polywitness.wallet.client import ENDPOINTS

        self.assertEqual(ENDPOINTS, ("activity", "trades", "positions", "closed_positions"))
        self.assertEqual(
            [tool["name"] for tool in TOOLS],
            [
                "get_wallet_summary",
                "get_activity",
                "get_trades",
                "get_positions",
                "get_closed_positions",
                "audit_wallet",
                "get_tape_health",
                "get_book",
                "get_book_at",
                "list_markets",
                "analyze_recording",
                "get_saved_ledger",
            ],
        )

    def test_history(self):
        for route in ("activity", "trades"):
            now = self.venue.now
            self.venue.add(reward(now - 5), reward(now - 6), reward(1), route=route)
            cursor = None
            times = []
            for _ in range(3):
                rows, cursor = self.client.page(route, ADDRESS, 1, cursor, end=now - 1)
                times.extend(r["timestamp"] for r in rows)
            self.assertEqual(times, [now - 5, now - 6, 1])
            self.assertIsNone(cursor)
            for i, q in enumerate(self.venue.queries(route)):
                expected = dict(user=ADDRESS, start="1", end=str(now - 1), limit="1")
                if i:
                    expected["cursor"] = q["cursor"]
                if route == "activity":
                    expected.update(
                        exclude_deposits_withdrawals="false",
                        sort_by="TIMESTAMP",
                        sort_direction="DESC",
                    )
                else:
                    expected.update(taker_only="false")
                self.assertEqual(q, expected)

    def test_filters(self):
        self.venue.add(reward(1, type="DEPOSIT"), reward(2, type="WITHDRAWAL"))
        self.venue.add(reward(1), route="trades", taker=False)
        self.assertEqual(len(self.client.page("activity", ADDRESS)[0]), 2)
        self.assertEqual(len(self.client.page("trades", ADDRESS)[0]), 1)
        self.assertEqual(
            self.client.page("activity", ADDRESS, activity_type="DEPOSIT")[0],
            [reward(1, type="DEPOSIT")],
        )

    def test_positions(self):
        self.venue.put(position(1), position(2, 1, archived=True))
        self.venue.put(position(3), status="CLOSED")
        for route, status, tokens in (
            ("positions", "OPEN", ["2", "1"]),
            ("closed_positions", "CLOSED", ["3"]),
        ):
            rows, cursor = self.client.page(route, ADDRESS)
            self.assertEqual([r["token_id"] for r in rows], tokens)
            self.assertIsNone(cursor)
            expected = dict(
                user=ADDRESS,
                limit="50",
                sort_by="TIMESTAMP",
                sort_direction="ASC",
                status=status,
            )
            if status == "OPEN":
                expected["include_archived"] = "true"
            self.assertEqual(self.venue.queries(route), [expected])

    def test_cap(self):
        self.venue.add(reward(1), reward(2))
        rows, cursor = self.client.page("activity", ADDRESS, 1)
        self.assertEqual(rows, [reward(2)])
        self.assertIsNotNone(cursor)
        self.assertEqual(self.client.page("activity", ADDRESS, 1, cursor), ([reward(1)], None))
        self.assertEqual(len(self.client.page("activity", ADDRESS, 1000)[0]), 2)
        for size in [0, True, 1001]:
            with self.assertRaises(ValueError):
                self.client.page("activity", ADDRESS, size)

    def test_envelope(self):
        good = dict(has_more=False, next_cursor=None)
        for i, data in enumerate(
            [
                [],
                {},
                dict(data=[]),
                dict(data=None, pagination=good),
                dict(data=[1], pagination=good),
                dict(data=[], pagination=[]),
                dict(data=[], pagination={"has_more": False}),
                dict(data=[], pagination={"next_cursor": None}),
                *[
                    dict(data=[{}], pagination=dict(has_more=more, next_cursor=token))
                    for more, token in [
                        (True, None),
                        (False, "next"),
                        (0, None),
                        (1, "next"),
                        (True, ""),
                        (True, 2),
                        (True, "same"),
                    ]
                ],
                dict(data=[], pagination=dict(has_more=True, next_cursor="next")),
            ],
            1,
        ):
            with self.subTest(data=data):
                self.venue.faults["activity", i] = reply(data)
                with self.assertRaises(PaginationError):
                    self.client.page("activity", ADDRESS, cursor="same")

    def test_page_rejects_oversized_reply(self):
        for more in (False, True):
            with self.subTest(more=more):
                rows = [reward(3), reward(2), reward(1)]
                cursor = "next" if more else None
                pagination = dict(has_more=more, next_cursor=cursor)
                request = self.venue.counts["activity"] + 1
                self.venue.faults["activity", request] = reply(
                    dict(data=rows, pagination=pagination)
                )
                self.venue.faults["activity", request + 1] = reply(
                    dict(data=rows[:2], pagination=pagination)
                )
                with self.assertRaisesRegex(PaginationError, "invalid page response"):
                    self.client.page("activity", ADDRESS, limit=2)
                self.assertEqual(
                    self.client.page("activity", ADDRESS, limit=2), (rows[:2], cursor)
                )

    def test_summary_rejects_oversized_preview(self):
        rows = [position(i, current_value=2) for i in range(26)]
        self.venue.faults["positions", 1] = reply(
            dict(data=rows, pagination=dict(has_more=False, next_cursor=None))
        )
        with self.assertRaisesRegex(PaginationError, "invalid page response"):
            self.client.summary(ADDRESS)

    def test_malformed_market_reply(self):
        for data in ({}, [None], [{}], [{"conditionId": None}], [{"conditionId": 27}]):
            with self.subTest(data=data):
                venue = Venue()
                venue.faults["markets", 1] = reply(data)
                with self.assertRaises(Exception) as caught:
                    venue.client.markets([CID])
                self.assertIs(type(caught.exception), ValueError)
                self.assertEqual(str(caught.exception), "invalid market response")

        market = dict(conditionId=CID.upper())
        self.venue.faults["markets", 1] = reply([])
        self.venue.faults["markets", 2] = reply([market])
        self.assertEqual(self.client.markets([CID]), {CID: market})

    def test_conflicting_market_replies(self):
        other = CID[:-1] + "d"
        original = market(0.4)
        for first, changed in (
            (original, market(0.6, CID.upper())),
            (dict(original, closed=True), dict(original, closed=1)),
        ):
            for separate in (False, True):
                with self.subTest(changed=changed, separate=separate):
                    venue = Venue()
                    venue.faults["markets", 1] = reply(
                        [first] if separate else [first, changed]
                    )
                    if separate:
                        venue.faults["markets", 2] = reply([changed, market(0.5, other)])
                    with self.assertRaisesRegex(ValueError, "^invalid market response$"):
                        venue.client.markets([CID, other])

        same = dict(reversed(list(original.items())))
        second = market(0.5, other)
        self.venue.faults["markets", 1] = reply([original, same])
        self.venue.faults["markets", 2] = reply([same, second])
        self.assertEqual(self.client.markets([CID, other]), {CID: original, other: second})

    def test_refused(self):
        self.venue.add(reward(1), reward(2))
        _, token = self.client.page("activity", ADDRESS, 1)
        for wallet in (SIBLING, ADDRESS):
            with self.assertRaises(CursorRefused):
                self.client.page("activity", wallet, 1, token)
            self.venue.revoke()
        for cursor, response in [
            (None, refused()),
            ("x", reply({"error": "bad query"}, 400)),
            ("x", reply({"error": "invalid cursor"}, 403)),
        ]:
            self.venue.faults["activity", self.venue.counts["activity"] + 1] = response
            with self.assertRaises(RemoteError) as caught:
                self.client.page("activity", ADDRESS, cursor=cursor)
            self.assertIs(type(caught.exception), RemoteError)

    def test_errors(self):
        for status in (403, 429, 500, 503):
            venue = Venue()
            venue.faults.update({("activity", i): status for i in range(1, 4)})
            with self.assertRaisesRegex(RemoteError, "upstream message") as caught:
                venue.client.get(DATA + "/activity", user=ADDRESS)
            self.assertEqual(caught.exception.status, status)
            self.assertEqual(venue.counts["activity"], 1 if status == 403 else 3)
            if status == 429:
                venue.sleep.assert_called_with(3)

    def test_retry(self):
        for error in [ConnectionResetError(), TimeoutError()]:
            for deadline in [False, True]:
                venue = Venue()
                venue.faults["activity", 1] = error
                token = request_deadline.set(time.monotonic() + 5 if deadline else None)
                try:
                    if deadline:
                        with self.assertRaises(type(error)):
                            venue.client.page("activity", ADDRESS)
                        venue.sleep.assert_not_called()
                    else:
                        try:
                            self.assertEqual(venue.client.page("activity", ADDRESS), ([], None))
                        except OSError:
                            self.fail("did not retry")
                        venue.sleep.assert_called_once_with(1)
                finally:
                    request_deadline.reset(token)
        with patch.dict(os.environ, POLYWITNESS_OFFLINE="1"):
            with self.assertRaises(Offline):
                guard(DATA)
        self.venue.faults["activity", 1] = Offline()
        with self.assertRaises(Offline):
            self.client.page("activity", ADDRESS)
        self.venue.sleep.assert_not_called()

    def test_summary(self):
        self.venue.put(position(1, current_value=2, unrealized_pnl=0.5))
        summary = self.client.summary(ADDRESS)
        self.assertEqual(len(self.venue.calls), 10)
        self.assertEqual(summary["profile"]["joined"], "2025")
        self.assertEqual(
            summary["stats"],
            dict(
                markets_traded=4,
                largest_win=7,
                views=3,
                portfolio_value=6,
                all_time_pnl=10,
                open_positions_preview_value=2,
                open_unrealized_preview=0.5,
            ),
        )
        self.assertEqual(
            self.venue.queries("positions"),
            [dict(user=ADDRESS, limit="25", sort_by="CURRENT_VALUE", sort_direction="DESC")],
        )
        self.assertEqual(summary["sources"], {"official": [DATA, PROFILE]})
        periods = ["day", "week", "month", "all"]
        self.assertEqual(
            self.venue.queries("leaderboard"),
            [dict(user=ADDRESS, time_period=p) for p in periods],
        )
        self.assertEqual(
            summary["windows"],
            {p: dict(pnl=11, volume=100, pnl_rank=None, volume_rank=8) for p in periods},
        )
        self.assertEqual(
            self.venue.queries("user-pnl"),
            [dict(user=ADDRESS, interval=i, fidelity="1d") for i in ("all", "1m")],
        )
        for key in ("pnl_series", "pnl_series_1m"):
            self.assertEqual(summary[key], [dict(timestamp=1, realized=3)])
        self.venue.profile["createdAt"] = "2024"
        self.venue.summary["user-stats"] = None
        self.venue.summary["value"] = None
        self.venue.summary["user-pnl"] = None
        summary = self.client.summary(ADDRESS)
        self.assertEqual(summary["profile"]["joined"], "2024")
        for name in (
            "markets_traded",
            "largest_win",
            "views",
            "portfolio_value",
            "all_time_pnl",
        ):
            self.assertIsNone(summary["stats"][name])
        self.assertIsNone(summary["pnl_series"])

    def test_summary_filters_position_wallets(self):
        owned = [
            position(1, current_value=2, unrealized_pnl=0.5),
            position(
                2, proxy_wallet=f" {ADDRESS.upper()} ", current_value=3, unrealized_pnl=-0.25
            ),
        ]
        excluded = [
            position(3, proxy_wallet=SIBLING, current_value=40, unrealized_pnl=20),
            position(4, proxy_wallet="unknown"),
            position(5, proxy_wallet=1),
            position(6),
        ]
        del excluded[-1]["proxy_wallet"]
        for request, (rows, expected) in enumerate(
            (
                (owned + excluded, (5, 0.25, 4)),
                (excluded, (0, 0, 4)),
                (owned, (5, 0.25, 0)),
                ([], (0, 0, 0)),
            ),
            1,
        ):
            with self.subTest(request=request):
                self.venue.faults["positions", request] = reply(
                    dict(data=rows, pagination=dict(has_more=False, next_cursor=None))
                )
                summary = self.client.summary(ADDRESS)
                stats = summary["stats"]
                self.assertEqual(
                    (
                        stats["open_positions_preview_value"],
                        stats["open_unrealized_preview"],
                        summary.get("open_positions_preview_excluded"),
                    ),
                    expected,
                )

    def test_summary_page_envelope(self):
        rows = [position("1", current_value=2)]
        for i, invalid in enumerate(
            [
                dict(data=rows),
                dict(data=rows, pagination=dict(has_more=True, next_cursor=None)),
                dict(data=rows, pagination=dict(has_more=False, next_cursor="next")),
                dict(data=rows, pagination=dict(has_more=1, next_cursor="next")),
                dict(data=[], pagination=dict(has_more=True, next_cursor="next")),
            ],
            1,
        ):
            with self.subTest(invalid=invalid):
                self.venue.faults["positions", i] = reply(invalid)
                with self.assertRaisesRegex(PaginationError, "invalid page response"):
                    self.client.summary(ADDRESS)

        self.assertEqual(
            self.client.summary(ADDRESS)["stats"]["open_positions_preview_value"], 0
        )
        self.venue.put(*(position(i, current_value=2) for i in range(26)))
        self.assertEqual(
            self.client.summary(ADDRESS)["stats"]["open_positions_preview_value"], 50
        )
        self.assertEqual(len(self.venue.queries("positions")), 7)
        self.assertNotIn("cursor", self.venue.queries("positions")[-1])
