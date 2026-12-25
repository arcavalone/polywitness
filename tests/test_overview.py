import http.client
import json
import socket
import tempfile
import threading
import time
import unittest
from importlib.resources import files
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from polywitness.http import Offline, ReplyTooLarge, Response, Urllib, request_deadline
from polywitness.tape.api import Server
from polywitness.wallet.client import DATA, PROFILE, PolymarketClient, query
from polywitness.wallet.overview import (
    PICTURE_HOST,
    Pictures,
    changes,
    extras,
    overview,
    picture,
    picture_type,
    rows,
)
from polywitness.web.server import Dashboard, Page
from tests.test_hygiene import violations
from tests.wallet.fakev2 import ADDRESS, SIBLING, Venue, refused, reply

SECURE = "https:" + "//"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20
PARTS = ("profile", "stats", "value", "day", "week", "month", "all", "series")
NO_ANSWER = "Polymarket did not return this part."


def results(**fields):
    return dict(
        dict(
            realized_pnl=1234.5,
            unrealized_pnl=9.0,
            position_pnl=1300.0,
            fees=-80.0,
            fees_refunded=14.5,
            fees_paid=-65.5,
            maker_rebate=3.25,
            taker_rebate=None,
            reward_income=12.0,
            yield_income=0.5,
            referral_income=None,
            trade_count=321,
            volume_usdc=9000.0,
        ),
        **fields,
    )


def position(token, value=1.0, **fields):
    return dict(
        dict(
            token_id=token,
            proxy_wallet=ADDRESS,
            title="Rain by noon?",
            event_slug="rain-by-noon",
            outcome="Rain",
            current_size=10.0,
            total_size=40.0,
            avg_price=0.4,
            current_price=0.55,
            current_value=value,
            entry_cost_usdc=16.0,
            entry_fees_usdc=0.2,
            total_cost_usdc=16.2,
            realized_pnl=-3.0,
            unrealized_pnl=1.5,
            redeemable=False,
            last_event_at=1000,
        ),
        **fields,
    )


def event(timestamp, **fields):
    return dict(
        dict(
            timestamp=timestamp,
            proxy_wallet=ADDRESS,
            type="TRADE",
            side="BUY",
            title="Rain by noon?",
            event_slug="rain-by-noon",
            outcome="Rain",
            size=5.0,
            usdc_size=2.0,
            price=0.4,
            token_id="1",
            transaction_hash="0xabc",
        ),
        **fields,
    )


def live_venue():
    venue = Venue()
    venue.profile = dict(
        name="Walker",
        pseudonym="Quiet-Lake",
        bio="Weather only.",
        createdAt="2024-05-06T07:08:09.123Z",
        takerTierName="Gold",
        profileImage=SECURE + PICTURE_HOST + "/walker.png",
    )
    venue.summary = {
        "user-stats": dict(trades=45, views=1200, join_date=1714979289, all_time_pnl=results()),
        "value": dict(value=88.5),
        "leaderboard": dict(pnl=-0.000008, volume=100.0, rank_pnl=7, rank_volume=9),
        "user-pnl": dict(
            points=[
                results(timestamp=1000, position_pnl=-5.0),
                results(timestamp=2000, position_pnl=None),
                results(timestamp=3000),
            ]
        ),
    }
    return venue


class Shapes(unittest.TestCase):
    def setUp(self):
        self.venue = live_venue()
        self.pictures = Pictures()

    def overview(self):
        return overview(self.venue.client, ADDRESS, self.pictures, lambda: 5000)

    def test_overview(self):
        view = self.overview()
        self.assertEqual(view["errors"], {})
        self.assertEqual(view["address"], ADDRESS)
        profile = view["profile"]
        self.assertEqual(
            self.pictures.find(profile.pop("picture")), self.venue.profile["profileImage"]
        )
        self.assertEqual(
            profile, dict(name="Walker", bio="Weather only.", joined="2024-05-06", tier="Gold")
        )
        self.assertEqual(
            view["stats"],
            dict(
                pnl=1300.0,
                realized=1234.5,
                unrealized=9.0,
                fees_paid=65.5,
                fees_refunded=14.5,
                maker_rebate=3.25,
                taker_rebate=None,
                reward_income=12.0,
                yield_income=0.5,
                referral_income=None,
                trades=321,
                markets=45,
                views=1200,
                joined="2024-05-06",
            ),
        )
        self.assertEqual(view["value"], 88.5)
        day = dict(board=-0.000008, volume=100.0, pnl_rank=7, volume_rank=9)
        self.assertEqual(view["periods"], dict.fromkeys(("day", "week", "month", "all"), day))
        change = dict(pnl=1300.0, since=1000)
        self.assertEqual(
            view["series"],
            dict(
                points=[(1000, -5.0), (3000, 1300.0)],
                skipped=1,
                changes=dict(day=change, week=change, month=change),
            ),
        )

    def test_calls(self):
        self.overview()
        calls = [(name, {k: v for k, v in q.items()}) for name, q in self.venue.calls]
        self.assertEqual(
            [name for name, _ in calls],
            ["api/profile/userData", "user-stats", "value", *["leaderboard"] * 4, "user-pnl"],
        )
        self.assertEqual(
            [q["time_period"] for name, q in calls if name == "leaderboard"],
            ["day", "week", "month", "all"],
        )
        self.assertEqual(calls[-1][1], dict(user=ADDRESS, interval="all", fidelity="1d"))
        self.assertEqual({q.get("user", q.get("address")) for _, q in calls}, {ADDRESS})

    def test_missing_values(self):
        for bad in (None, "", "N/A", True, float("nan"), float("inf"), [1], {}):
            with self.subTest(bad=bad):
                self.venue.summary = {
                    "user-stats": dict(
                        trades=bad,
                        views=bad,
                        join_date=bad,
                        all_time_pnl=dict.fromkeys(results(), bad),
                    ),
                    "value": dict(value=bad),
                    "leaderboard": dict(pnl=bad, volume=bad, rank_pnl=bad, rank_volume=bad),
                    "user-pnl": dict(points=[dict(timestamp=1000, position_pnl=bad)]),
                }
                self.venue.profile = dict.fromkeys(self.venue.profile, bad)
                view = self.overview()
                self.assertEqual(view["errors"], {})
                self.assertEqual(set(view["stats"].values()), {None})
                self.assertIsNone(view["value"])
                self.assertEqual(set(view["periods"]["day"].values()), {None})
                unknown = dict(pnl=None, since=1000)
                self.assertEqual(view["series"]["points"], [])
                self.assertEqual(view["series"]["skipped"], 1)
                self.assertEqual(
                    view["series"]["changes"], dict(day=unknown, week=unknown, month=unknown)
                )
                json.dumps(view, allow_nan=False)
        self.venue.summary["user-stats"] = dict(all_time_pnl=None)
        self.assertIsNone(self.overview()["stats"]["pnl"])

    def test_nothing_reported(self):
        # A wallet without results is not a failure.
        self.venue.summary = dict.fromkeys(self.venue.summary)
        view = self.overview()
        self.assertEqual(view["errors"], {})
        self.assertIsNone(view["stats"]["pnl"])

    def test_undated_history(self):
        now = 100 * 86400
        points = [
            dict(timestamp=None, position_pnl=100),
            dict(timestamp=now - 2 * 86400, position_pnl=120),
            dict(timestamp=now - 3600, position_pnl=150),
        ]
        self.venue.summary["user-pnl"] = dict(points=points)
        view = overview(self.venue.client, ADDRESS, self.pictures, lambda: now)
        series = view["series"]
        self.assertEqual(series["skipped"], 1)
        # The point without a date may be the oldest or the newest one.
        self.assertEqual([c["pnl"] for c in series["changes"].values()], [None] * 3)

    def test_changes(self):
        day = 86400
        points = [
            (n * day, pnl) for n, pnl in ((1, 5), (60, 10), (83, 30), (89, 70), (90, 100))
        ]
        self.assertEqual(
            changes(points, 90 * day),
            dict(
                day=dict(pnl=30, since=89 * day),
                week=dict(pnl=70, since=83 * day),
                month=dict(pnl=90, since=60 * day),
            ),
        )
        # One second short of a day uses the point before it.
        self.assertEqual(changes(points, 90 * day - 1)["day"], dict(pnl=70, since=83 * day))
        # A quiet wallet made nothing. A new one started from zero.
        self.assertEqual(changes(points, 200 * day)["month"], dict(pnl=0, since=90 * day))
        self.assertEqual(changes(points[3:], 90 * day)["month"], dict(pnl=100, since=89 * day))
        self.assertEqual(changes([], 90 * day), {})
        # An unreadable amount is unknown. It is neither zero nor a new start.
        for unread in ([(day, None), *points[4:]], [*points[:4], (90 * day, None)]):
            self.assertIsNone(changes(unread, 90 * day)["month"]["pnl"])
        unread = [(80 * day, None), *points[3:]]
        self.assertIsNone(changes(unread, 90 * day)["month"]["pnl"])
        self.assertEqual(changes(unread, 90 * day)["day"]["pnl"], 30)

    def test_history_order(self):
        # Equal times keep the order they arrived in.
        self.venue.summary["user-pnl"] = dict(
            points=[
                dict(timestamp=t, position_pnl=pnl) for t, pnl in ((3, 1), (2, 50), (2, -10))
            ]
        )
        self.assertEqual(self.overview()["series"]["points"], [(2, 50), (2, -10), (3, 1)])

    def test_other_names(self):
        self.venue.profile = dict(pseudonym="Quiet-Lake", takerTier=3)
        profile = self.overview()["profile"]
        self.assertEqual((profile["name"], profile["tier"]), ("Quiet-Lake", "3"))

    def test_no_profile(self):
        self.venue.faults["api/profile/userData", 1] = 404
        view = self.overview()
        self.assertEqual(view["errors"], {})
        self.assertEqual(set(view["profile"].values()), {None})
        self.venue.faults["api/profile/userData", 2] = 403
        self.assertEqual(self.overview()["errors"], {"profile": NO_ANSWER})

    def test_zero_rank(self):
        self.venue.summary["leaderboard"].update(rank_pnl=0, rank_volume="0")
        day = self.overview()["periods"]["day"]
        self.assertEqual((day["pnl_rank"], day["volume_rank"]), (None, None))

    def test_partial_failure(self):
        def client(broken):
            found = Mock()

            def get(url, **params):
                name = "profile" if url == PROFILE else url.removeprefix(DATA + "/")
                part = {"user-stats": "stats", "user-pnl": "series"}.get(name, name)
                part = params.get("time_period", part)
                if part in broken:
                    raise broken[part]
                return dict(name="Walker") if url == PROFILE else dict(data={})

            found.get = get
            return found

        errors = (OSError("secret"), RuntimeError("secret"), ValueError("x"), KeyError("data"))
        for name in PARTS:
            for error in errors:
                view = overview(client({name: error}), ADDRESS, self.pictures)
                self.assertEqual(view["errors"], {name: NO_ANSWER})
        for error in (TimeoutError("late"), Offline("offline")):
            for name in PARTS:
                raised = None
                try:
                    overview(client({name: error}), ADDRESS, self.pictures)
                except OSError as exc:
                    raised = exc
                self.assertIs(raised, error)
        view = overview(client(dict.fromkeys(PARTS[1:], OSError())), ADDRESS, self.pictures)
        self.assertEqual(set(view["errors"]), set(PARTS[1:]))

    def test_unusable_part(self):
        self.venue.summary["leaderboard"] = [1]
        view = self.overview()
        self.assertEqual(set(view["errors"]), {"day", "week", "month", "all"})
        self.assertEqual(view["periods"]["day"], None)

    def test_sorts(self):
        self.venue.put(*(position(str(i), i, last_event_at=99 - i) for i in range(60)))
        self.venue.put(
            *(position(str(i), 0, last_event_at=100 + i) for i in range(60)), status="CLOSED"
        )
        for kind, endpoint in (("open", "positions"), ("closed", "closed_positions")):
            with self.subTest(kind=kind):
                first = rows(self.venue.client, ADDRESS, kind, None)
                second = rows(self.venue.client, ADDRESS, kind, first["next"])
                tokens = [int(r["token_id"]) for r in first["rows"] + second["rows"]]
                self.assertEqual(tokens, list(range(59, -1, -1)))
                self.assertIsNone(second["next"])
                sent, after = self.venue.queries(endpoint)
                self.assertEqual(after.pop("cursor"), first["next"])
                self.assertEqual(sent, after)
                sort = dict(open="CURRENT_VALUE", closed="TIMESTAMP")[kind]
                expected = dict(user=ADDRESS, limit="50", sort_by=sort, sort_direction="DESC")
                expected["status"] = kind.upper()
                if kind == "open":
                    expected["include_archived"] = "true"
                self.assertEqual(sent, expected)

    def test_events(self):
        # Two real trades can share a transaction and a token.
        same = [event(1000), event(1000), event(2000, type="REDEEM", side=None)]
        self.venue.add(*same)
        self.venue.add(*same[:2], route="trades")
        found = rows(self.venue.client, ADDRESS, "activity", None)
        self.assertEqual([r["timestamp"] for r in found["rows"]], [2000, 1000, 1000])
        self.assertEqual(
            found["rows"][1],
            dict(
                title="Rain by noon?",
                event_slug="rain-by-noon",
                slug=None,
                outcome="Rain",
                type="TRADE",
                side="BUY",
                cash=2.0,
                size=5.0,
                timestamp=1000,
            ),
        )
        found = rows(self.venue.client, ADDRESS, "trades", None)
        self.assertEqual(len(found["rows"]), 2)
        self.assertEqual(
            set(found["rows"][0]),
            {"title", "event_slug", "slug", "outcome", "side", "price", "size", "timestamp"},
        )
        self.assertNotIn("sort_by", self.venue.queries("trades")[0])

    def test_position_fields(self):
        self.venue.put(position("1", 5.5, slug="rain-market"))
        self.venue.put(position("2", slug="rain-market"), status="CLOSED")
        common = dict(title="Rain by noon?", event_slug="rain-by-noon", outcome="Rain")
        common["slug"] = "rain-market"
        [found] = rows(self.venue.client, ADDRESS, "open", None)["rows"]
        self.assertEqual(
            found,
            dict(
                common,
                token_id="1",
                size=10.0,
                average=0.4,
                price=0.55,
                value=5.5,
                pnl=1.5,
                fees=0.2,
            ),
        )
        [found] = rows(self.venue.client, ADDRESS, "closed", None)["rows"]
        self.assertEqual(found, dict(common, token_id="2", bought=16.0, average=0.4, pnl=-3.0))

    def test_foreign_rows(self):
        def pages(*found):
            data = dict(data=list(found), pagination=dict(has_more=False, next_cursor=None))
            return Mock(page=lambda *a, **kw: (data["data"], None))

        found = (
            position("1", usdc_size=3),
            position("2", proxy_wallet=ADDRESS.upper().replace("X", "x"), usdc_size=4),
            position("3", proxy_wallet=SIBLING, usdc_size=50),
            position("4", proxy_wallet=None, usdc_size=60),
        )
        view = rows(pages(*found), ADDRESS, "open", None)
        self.assertEqual([r["token_id"] for r in view["rows"]], ["1", "2"])
        self.assertEqual(view["excluded"], 2)
        for part in ("redeems", "rewards", "maker", "taker"):
            view = extras(pages(*found), ADDRESS, part)
            self.assertEqual(view, dict(count=2, total=7.0, complete=False, excluded=2))
            # Nothing usable is unknown, not zero.
            view = extras(pages(*found[2:]), ADDRESS, part)
            self.assertEqual(view, dict(count=0, total=None, complete=False, excluded=2))
        view = extras(pages(*found), ADDRESS, "open")
        self.assertEqual((view["count"], view["complete"], view["fees"]), (2, False, 0.4))
        view = extras(pages(*found[2:]), ADDRESS, "open")
        nothing = dict(count=None, worthless=None, value=None)
        self.assertEqual(
            view,
            dict(count=0, complete=False, excluded=2, fees=None, implied=None)
            | dict(redeemable=nothing),
        )

    def test_payments(self):
        kinds = dict(
            redeems="REDEEM", rewards="REWARD", maker="MAKER_REBATE", taker="TAKER_REBATE"
        )
        for part, kind in kinds.items():
            with self.subTest(part=part):
                self.venue.calls.clear()
                self.venue.add(*(event(1000 + i, type=kind, usdc_size=0.1) for i in range(500)))
                self.venue.add(event(5000, usdc_size=99))
                view = extras(self.venue.client, ADDRESS, part)
                self.assertEqual(view, dict(count=500, total=50.0, complete=True, excluded=0))
                sent = self.venue.queries("activity")[-1]
                self.assertEqual((sent["type"], sent["limit"]), (kind, "500"))
                self.venue.add(event(6000, type=kind, usdc_size=1))
                view = extras(self.venue.client, ADDRESS, part)
                self.assertEqual((view["count"], view["complete"]), (500, False))
                # One upstream page each.
                self.assertEqual(len(self.venue.queries("activity")), 2)
                for bad in (None, -1, True, "N/A"):
                    self.venue.add(event(7000, type=kind, usdc_size=bad))
                    self.assertIsNone(extras(self.venue.client, ADDRESS, part)["total"])
                    self.venue.history["activity"].popitem()
        for part in (None, "", "REWARD", "fees"):
            with self.assertRaises(ValueError):
                extras(self.venue.client, ADDRESS, part)

    def test_open_extras(self):
        def read():
            return extras(self.venue.client, ADDRESS, "open")

        ready = dict(count=0, worthless=0, value=0.0)
        empty = dict(count=0, complete=True, excluded=0, fees=0.0, implied=0.0)
        self.assertEqual(read(), dict(empty, redeemable=ready))
        self.venue.put(
            position("1", 5.5, entry_fees_usdc=0.1, total_cost_usdc=1.1, entry_cost_usdc=1),
            position("2", 7.25, redeemable=True, entry_fees_usdc=0.2),
            position("3", 0, redeemable=True, entry_fees_usdc="0.3"),
            position("4", 0.001, redeemable=True, entry_fees_usdc=0),
        )
        view = read()
        # Exact sums: 0.1 + 0.2 + 0.3 has no rounding error.
        self.assertEqual((view["count"], view["fees"], view["implied"]), (4, 0.6, 0.7))
        self.assertEqual(view["redeemable"], dict(count=3, worthless=1, value=7.251))
        sent = self.venue.queries("positions")[-1]
        expected = dict(user=ADDRESS, limit="1000", sort_by="CURRENT_VALUE")
        expected.update(sort_direction="DESC", status="OPEN", include_archived="true")
        self.assertEqual(sent, expected)
        for field, name in (
            ("entry_fees_usdc", "fees"),
            ("total_cost_usdc", "implied"),
            ("entry_cost_usdc", "implied"),
        ):
            for bad in (None, "N/A", True, float("nan")):
                self.venue.put(position("5", **{field: bad}))
                view = read()
                self.assertIsNone(view[name])
                self.assertIsNotNone(view[dict(fees="implied", implied="fees")[name]])
        # A finished position without a readable value leaves only the values unknown.
        with patch.object(
            self.venue.client,
            "page",
            return_value=([position("6", None, redeemable=True)], None),
        ):
            self.assertEqual(read()["redeemable"], dict(count=1, worthless=None, value=None))
        for bad in (None, "true", 1, 0):
            self.venue.put(position("5", redeemable=bad))
            view = read()
            self.assertEqual(set(view["redeemable"].values()), {None}, bad)
            self.assertEqual(view["count"], 5)

    def test_many_open_positions(self):
        self.venue.put(*(position(str(i), i, entry_fees_usdc=1) for i in range(1001)))
        view = extras(self.venue.client, ADDRESS, "open")
        self.assertEqual((view["count"], view["complete"], view["fees"]), (1000, False, 1000))
        self.assertEqual(len(self.venue.queries("positions")), 1)

    def test_sort_allowlist(self):
        for endpoint, sort in (
            ("positions", "TIMESTAMP"),
            ("closed_positions", "CURRENT_VALUE"),
            ("activity", "TIMESTAMP"),
            ("trades", "TIMESTAMP"),
            ("combo_positions", "UPDATED"),
            ("positions", ""),
        ):
            with self.subTest(endpoint=endpoint, sort=sort), self.assertRaises(ValueError):
                query(endpoint, ADDRESS, 50, None, None, None, sort)

    def test_collector_requests_unchanged(self):
        sent = [
            urlencode(query(name, ADDRESS, 50, None, None, None)[1])
            for name in ("activity", "trades", "positions", "closed_positions")
        ]
        start = f"user={ADDRESS}&limit=50&"
        self.assertEqual(
            sent,
            [
                start + "start=1&sort_by=TIMESTAMP&sort_direction=DESC"
                "&exclude_deposits_withdrawals=false",
                start + "start=1&taker_only=false",
                start + "sort_by=TIMESTAMP&sort_direction=ASC&status=OPEN"
                "&include_archived=true",
                start + "sort_by=TIMESTAMP&sort_direction=ASC&status=CLOSED",
            ],
        )


class PictureRules(unittest.TestCase):
    def test_addresses(self):
        pictures = Pictures()
        good = SECURE + PICTURE_HOST + "/a/b.png?x=1"
        self.assertEqual(pictures.find(pictures.offer(good)), good)
        for url in (
            "http:" + "//" + PICTURE_HOST + "/a.png",
            SECURE + "guest@" + PICTURE_HOST + "/a.png",
            SECURE + PICTURE_HOST + ":443/a.png",
            SECURE + PICTURE_HOST + ":8443/a.png",
            SECURE + "a." + PICTURE_HOST + "/a.png",
            SECURE + PICTURE_HOST + ".example/a.png",
            SECURE + "127.0.0.1/a.png",
            "//" + PICTURE_HOST + "/a.png",
            SECURE + "[" + "/a.png",
            "",
            None,
            7,
        ):
            with self.subTest(url=url):
                self.assertIsNone(pictures.offer(url))
        self.assertEqual(len(pictures.saved), 1)

    def test_tokens(self):
        now = [0]
        pictures = Pictures(lambda: now[0])
        url = SECURE + PICTURE_HOST + "/a.png"
        first = pictures.offer(url)
        self.assertGreater(len(first), 40)
        now[0] = 599
        self.assertEqual(pictures.find(first), url)
        now[0] = 600
        self.assertIsNone(pictures.find(first))
        for unknown in (None, "", "guess"):
            self.assertIsNone(pictures.find(unknown))
        tokens = [pictures.offer(url) for _ in range(65)]
        self.assertEqual(len(set(tokens)), 65)
        self.assertEqual(len(pictures.saved), 64)
        self.assertIsNone(pictures.find(tokens[0]))
        self.assertEqual(pictures.find(tokens[1]), url)

    def test_types(self):
        for data, kind in (
            (PNG, "image/png"),
            (b"\xff\xd8\xff\xe0", "image/jpeg"),
            (b"GIF87a..", "image/gif"),
            (b"GIF89a..", "image/gif"),
            (b"RIFF\0\0\0\0WEBPVP8 ", "image/webp"),
            (b"RIFF\0\0\0\0WAVEfmt ", None),
            (b"<svg xmlns=''/>", None),
            (b"<!doctype html>", None),
            (b"", None),
        ):
            with self.subTest(data=data):
                self.assertEqual(picture_type(data), kind)

    def test_fetch(self):
        wire = Mock()
        wire.request.return_value = Response(200, PNG, {"Content-Type": "text/html"})
        self.assertEqual(picture(wire, "listed"), PNG)
        wire.request.assert_called_once_with("listed", timeout=10, limit=2 * 1024 * 1024)
        for answer in (
            Response(302, PNG, {"Location": "elsewhere"}),
            Response(206, PNG, {}),
            Response(404, PNG, {}),
            Response(200, b"<svg/>", {"Content-Type": "image/png"}),
        ):
            wire.request.return_value = answer
            self.assertIsNone(picture(wire, "listed"))
        for error in (
            TimeoutError("late"),
            ReplyTooLarge(5),
            OSError("down"),
            Offline("offline"),
            ValueError("bad"),
        ):
            wire.request.side_effect = error
            self.assertIsNone(picture(wire, "listed"))
        wire.request.reset_mock()
        saved = request_deadline.set(time.monotonic() + 2)
        self.addCleanup(request_deadline.reset, saved)
        picture(wire, "listed")
        self.assertLessEqual(wire.request.call_args.kwargs["timeout"], 2)
        wire.request.reset_mock()
        self.assertIsNone(picture(wire, None))
        wire.request.assert_not_called()

    def ask(self, data, limit):
        def answer():
            peer, _ = listener.accept()
            with peer:
                peer.settimeout(5)
                peer.recv(65536)
                try:
                    peer.sendall(data)
                except OSError:
                    pass

        with socket.create_server(("127.0.0.1", 0)) as listener:
            listener.settimeout(5)
            thread = threading.Thread(target=answer, daemon=True)
            thread.start()
            try:
                port = listener.getsockname()[1]
                return (
                    Urllib().request(f"http://127.0.0.1:{port}/", timeout=5, limit=limit).body
                )
            except (ReplyTooLarge, OSError) as exc:
                return type(exc)
            finally:
                thread.join(5)

    def test_size_cap(self):
        def replies(size):
            head, body = b"HTTP/1.1 200 OK\r\n", b"x" * size
            yield "length", head + b"Content-Length: %d\r\n\r\n" % size + body
            chunks = b"1\r\nx\r\n" * size + b"0\r\n\r\n"
            yield "chunked", head + b"Transfer-Encoding: chunked\r\n\r\n" + chunks
            yield "until close", head + b"Connection: close\r\n\r\n" + body

        for kind, data in replies(100):
            with self.subTest(kind=kind):
                self.assertEqual(self.ask(data, 100), b"x" * 100)
        for kind, data in replies(101):
            with self.subTest(kind=kind):
                self.assertIs(self.ask(data, 100), ReplyTooLarge)
        # The length alone is enough. No body follows here.
        head = b"HTTP/1.1 200 OK\r\nContent-Length: 101\r\n\r\n"
        self.assertIs(self.ask(head, 100), ReplyTooLarge)
        self.assertIs(self.ask(head + b"x" * 50, 200), OSError)
        self.assertEqual(
            str(ReplyTooLarge(2 << 20)), "The server's reply is larger than 2 MiB."
        )


class Routes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Dashboard(Path(tmp.name), tmp.name)
        self.venue = live_venue()
        self.app.client = self.venue.client
        self.server = Server(("127.0.0.1", 0), self.app, handler=Page)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def fetch(self, path, wallet=ADDRESS, **headers):
        client = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            if wallet is not None:
                headers["X-Wallet"] = wallet
            client.request("GET", path, headers=headers)
            answer = client.getresponse()
            return answer.status, answer.headers, answer.read()
        finally:
            client.close()

    def json(self, path, wallet=ADDRESS):
        status, _, body = self.fetch(path, wallet)
        return status, json.loads(body)

    def test_page(self):
        status, headers, body = self.fetch("/overview")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        policy = self.fetch("/")[1]["Content-Security-Policy"]
        self.assertEqual(headers["Content-Security-Policy"], policy)
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertFalse(list(violations("src/overview.html", body)))
        page = body.decode()
        self.assertIn("<title>Polywitness · Wallet overview</title>", page)
        self.assertNotRegex(page, r"0x[\da-fA-F]{40}|innerHTML|[?&]wallet=")
        self.assertNotRegex(page, r'(?:src|href)="(?!/)')
        self.assertEqual(self.fetch("/overview.html")[0], 404)
        self.assertFalse(self.venue.calls)

    def test_manifest(self):
        plain = {path: self.fetch(path)[1:] for path in ("/", "/overview", "/api/mode")}
        for headers, body in plain.values():
            self.assertNotIn("manifest", headers["Content-Security-Policy"])
            self.assertNotIn(b'rel="manifest"', body)
        folder = files("polywitness.web").joinpath("static")
        self.assertEqual(plain["/overview"][1], folder.joinpath("overview.html").read_bytes())
        self.assertEqual(plain["/"][1], folder.joinpath("index.html").read_bytes())

        class Shell(Page):
            manifest = "/app/site.webmanifest"

        self.server.RequestHandlerClass = Shell
        link = b'<link rel="manifest" href="/app/site.webmanifest">\n'
        for path, (headers, body) in plain.items():
            _, found, changed = self.fetch(path)
            policy = headers["Content-Security-Policy"] + "; manifest-src 'self'"
            self.assertEqual(found["Content-Security-Policy"], policy)
            self.assertEqual(changed.count(link), int(path != "/api/mode"))
            self.assertEqual(changed.replace(link, b""), body)

    def test_manifest_is_checked_once(self):
        """A bad path stops the server before it takes the port."""

        def start(path):
            shell = type("Shell", (Page,), dict(manifest=path))
            with Server(("127.0.0.1", 0), self.app, handler=shell) as server:
                return server.server_port

        for good in (None, "/a.webmanifest", "/app/site-1_x.json"):
            self.assertTrue(start(good))
        far = "https" + "://outside.invalid/a"
        bad = ["", "/", "a", "//host/a", far, "/a?b", "/a#b", "/../a", "/a/../b", "/a/"]
        bad += ['/a"b', "/a b", "/a>b", "/a\n", "/a\\b", "/%2e", "/\u00e9", b"/a", 1, False]
        for path in bad:
            with (
                self.subTest(path=path),
                self.assertRaisesRegex(ValueError, "manifest must be"),
            ):
                start(path)
        with patch("socketserver.TCPServer.server_bind", side_effect=AssertionError("bound")):
            self.assertRaises(ValueError, start, "a")

    def test_cross_site_link(self):
        for path, status in (
            ("/overview", 200),
            ("/overview?from=link", 200),
            ("/overview/", 403),
            ("/overview.html", 403),
            ("/api/overview", 403),
            ("/api/overview/rows?kind=open", 403),
            ("/api/overview/extras?part=open", 403),
            ("/api/overview/picture?t=x", 403),
        ):
            with self.subTest(path=path):
                found = self.fetch(path, **{"Sec-Fetch-Site": "cross-site"})[0]
                self.assertEqual(found, status)
        self.assertFalse(self.venue.calls)

    def test_answers(self):
        status, view = self.json("/api/overview")
        self.assertEqual(status, 200)
        self.assertEqual((view["stats"]["pnl"], view["demo"]), (1300.0, False))
        self.assertEqual(len(self.venue.calls), 8)
        self.venue.put(position("1"))
        status, view = self.json("/api/overview/rows?kind=open")
        self.assertEqual((status, len(view["rows"]), view["next"]), (200, 1, None))
        status, view = self.json("/api/overview/extras?part=redeems")
        self.assertEqual((status, view["count"], view["total"]), (200, 0, 0))
        status, view = self.json("/api/overview/extras?part=open")
        self.assertEqual((status, view["count"], view["fees"]), (200, 1, 0.2))
        for path in ("", "/rows?kind=open", "/extras?part=open", "/extras?part=maker"):
            self.assertEqual(self.fetch("/api/overview" + path, None)[0], 400)
        calls = len(self.venue.calls)
        for path in ("rows", "rows?kind=combos", "extras", "extras?part=fees"):
            self.assertEqual(self.fetch("/api/overview/" + path)[0], 400)
        self.assertEqual(len(self.venue.calls), calls)
        for path in (
            "/api/overview/",
            "/api/overview/other",
            "/api/overview/redeems",
            "/api/overviews",
        ):
            self.assertEqual(self.fetch(path)[0], 404)

    def test_total_failure(self):
        self.venue.request = lambda *args, **kwargs: reply("upstream words", 500)
        status, view = self.json("/api/overview")
        self.assertEqual(status, 502)
        self.assertEqual(
            view, {"error": "Polymarket returned no part of this wallet. Try again."}
        )

    def test_partial_failure_hides_upstream_text(self):
        self.venue.faults["value", 1] = 500
        status, _, body = self.fetch("/api/overview")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["errors"], {"value": NO_ANSWER})
        self.assertNotIn(b"upstream", body)

    def test_refused_cursor(self):
        self.venue.request = lambda *args, **kwargs: refused()
        status, view = self.json("/api/overview/rows?kind=trades&cursor=old")
        self.assertEqual((status, view.get("reason")), (409, "cursor_refused"))
        self.assertIn("Load the wallet again", view["error"])
        status, view = self.json("/api/overview/rows?kind=trades")
        self.assertEqual(status, 502)

    def test_unreadable_reply(self):
        for body in (b"<!doctype html>", b"\xff", b"{}", b'{"data": 1, "pagination": {}}'):
            self.venue.request = lambda *args, body=body, **kwargs: Response(200, body, {})
            for path in ("/api/overview/rows?kind=open", "/api/overview/extras?part=taker"):
                with self.subTest(body=body, path=path):
                    message = "Polymarket did not send usable data. Try again."
                    self.assertEqual(self.json(path), (502, {"error": message}))
        self.venue.request = lambda *args, **kwargs: reply("upstream words", 404)
        for path in ("/api/overview/rows?kind=open", "/api/overview/extras?part=taker"):
            self.assertEqual(self.json(path), (502, {"error": message}))
        status, view = self.json("/api/overview")
        self.assertEqual((status, list(view)), (502, ["error"]))

    def test_cursor_text(self):
        self.venue.add(*(event(1000 + i) for i in range(51)), route="trades")
        first = self.json("/api/overview/rows?kind=trades")[1]
        self.assertIn("+", first["next"])
        params = urlencode(dict(kind="trades", cursor=first["next"]))
        status, second = self.json("/api/overview/rows?" + params)
        self.assertEqual((status, len(second.get("rows", []))), (200, 1))

    def test_busy(self):
        for _ in range(8):
            self.assertTrue(self.app.workers.acquire(timeout=1))
        try:
            status, view = self.json("/api/overview")
        finally:
            self.app.workers.release(8)
        self.assertEqual((status, view), (503, {"error": "busy"}))
        self.assertFalse(self.venue.calls)

    def test_deadline(self):
        self.server.deadline = 0.2
        release = threading.Event()
        self.addCleanup(release.set)
        self.venue.request = lambda *args, **kwargs: release.wait(5) and reply({})
        status, view = self.json("/api/overview")
        message = "Polymarket took too long to answer. Try again."
        self.assertEqual((status, view), (503, {"error": message, "reason": "deadline"}))

    def test_late_part_is_not_a_partial_answer(self):
        self.venue.faults["value", 1] = TimeoutError("late")
        self.assertEqual(self.json("/api/overview")[0], 503)
        self.venue.faults["value", 2] = Offline("offline")
        self.assertEqual(self.json("/api/overview")[0], 502)

    def test_picture(self):
        token = self.json("/api/overview")[1]["profile"]["picture"]
        asked = []

        def request(url, body=None, timeout=10, *, limit=None):
            asked.append((url, limit))
            return Response(200, data, {"Content-Type": "text/html"})

        self.venue.request = request
        for data, kind in (
            (PNG, "image/png"),
            (b"\xff\xd8\xff\xe0", "image/jpeg"),
            (b"RIFF\0\0\0\0WEBPVP8 ", "image/webp"),
            (b"GIF89a..", "image/gif"),
        ):
            status, headers, body = self.fetch("/api/overview/picture?t=" + token, None)
            self.assertEqual((status, headers["Content-Type"], body), (200, kind, data))
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(set(asked), {(self.venue.profile["profileImage"], 2 << 20)})
        for data in (b"<svg/>", b"<!doctype html>"):
            status, headers, body = self.fetch("/api/overview/picture?t=" + token, None)
            self.assertEqual((status, body), (404, b"{}"))
        asked.clear()
        for path in ("/api/overview/picture", "/api/overview/picture?t=guess"):
            self.assertEqual(self.fetch(path)[0], 404)
        self.app.pictures.clock = lambda: float("inf")
        self.assertEqual(self.fetch("/api/overview/picture?t=" + token)[0], 404)
        self.assertFalse(asked)

    def test_unlisted_picture(self):
        self.venue.profile["profileImage"] = SECURE + "polymarket.com/a.png"
        view = self.json("/api/overview")[1]
        self.assertEqual(view["profile"]["name"], "Walker")
        self.assertIsNone(view["profile"]["picture"])

    def test_demo(self):
        self.app.demo = True
        self.app.client = PolymarketClient()
        with (
            patch.object(Urllib, "request", side_effect=AssertionError("outbound")),
            patch.object(self.app.client, "get", side_effect=AssertionError("outbound")),
        ):
            status, view = self.json("/api/overview", None)
            self.assertEqual((status, view.get("errors")), (200, {}))
            self.assertEqual((view["address"], view["demo"]), (self.app.example, True))
            self.assertIsNone(view["profile"]["picture"])
            self.assertNotIn(None, [view["value"], *view["stats"].values()][:-1])
            pnl = view["stats"]["pnl"]
            self.assertEqual(view["series"]["points"][-1][1], pnl)
            self.assertEqual(view["periods"]["all"]["board"], view["stats"]["realized"])
            self.assertEqual(view["stats"]["realized"] + view["stats"]["unrealized"], pnl)
            for period in ("day", "week", "month"):
                change = view["series"]["changes"][period]["pnl"]
                self.assertAlmostEqual(view["periods"][period]["board"], change)
            days = {}
            for kind in ("activity", "trades"):
                for row in self.json("/api/overview/rows?kind=" + kind)[1]["rows"]:
                    if row["side"]:
                        days.setdefault(kind, []).append((row["timestamp"], row["title"]))
            self.assertEqual(days["activity"], days["trades"])
            sizes = {}
            for kind in ("open", "closed", "activity", "trades"):
                status, found = self.json("/api/overview/rows?kind=" + kind, SIBLING)
                self.assertEqual((status, found.get("excluded")), (200, 0))
                sizes[kind] = len(found["rows"])
                # A made-up market has no page to link to.
                self.assertEqual({r["event_slug"] for r in found["rows"]}, {None})
            self.assertEqual(sizes, dict(open=2, closed=2, activity=10, trades=5))
            found = {}
            for part in ("open", "redeems", "rewards", "maker", "taker"):
                status, found[part] = self.json("/api/overview/extras?part=" + part, None)
                self.assertEqual((status, found[part].get("complete")), (200, True))
            self.assertEqual((found["redeems"]["count"], found["redeems"]["total"]), (1, 200))
            for part, name in (
                ("rewards", "reward_income"),
                ("maker", "maker_rebate"),
                ("taker", "taker_rebate"),
            ):
                self.assertEqual(found[part]["total"], view["stats"][name])
            self.assertEqual((found["open"]["fees"], found["open"]["implied"]), (0.77, 0.77))
            self.assertEqual(self.fetch("/api/overview/picture?t=x")[0], 404)
