import contextlib
import http.client
import http.server
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from polywitness.demo.kalshi import DemoKalshi
from polywitness.http import (
    Budget,
    Full,
    Offline,
    ReplyTooLarge,
    Response,
    Urllib,
    request_deadline,
)
from polywitness.kalshi import BadTicker, KalshiClient, Limited, amount, moment, plain
from polywitness.tape.api import Server
from polywitness.web.server import PHONE_PATHS, Dashboard, Page, phone_files
from tests.test_sites import Clock, outcome

LIST = "/api/kalshi/markets"
VIEW = "/api/kalshi/market?ticker=T"
BASE = "https:" + "//external-api-read.kalshi.com/trade-api/v2"
DEEP = b"[" * 200000 + b"]" * 200000


def trade(second="01", **fields):
    return dict(ticker="T", created_time=f"2027-01-01T00:00:{second}Z", **fields)


class Fake:
    def __init__(self):
        self.sent = []
        self.row = dict(
            ticker="T",
            event_ticker="Event",
            title="secret",
            status="active",
            market_type="binary",
            notional_value_dollars="1.00",
        )
        self.orders = dict(yes_dollars=[["0.4200", "2.50"]], no_dollars=[["0.5600", "1"]])
        self.answers = {
            "/markets": dict(markets=[self.row], cursor=""),
            "/markets/T": dict(market=self.row),
            "/markets/T/orderbook": dict(orderbook_fp=self.orders),
            "/markets/trades": dict(trades=[trade()], cursor=""),
        }
        self.client = KalshiClient(self, Budget(1000, 1000))

    def request(self, url, body=None, timeout=10, *, limit=None, skip_429_body=False):
        self.sent.append((url, body, timeout, limit))
        path = urlsplit(url).path.removeprefix("/trade-api/v2")
        answer = self.answers[path]
        if callable(answer):
            answer = answer()
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Response):
            return answer
        return Response(200, json.dumps(answer).encode(), {})


class Local(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Dashboard(Path(tmp.name), tmp.name)
        self.fake = Fake()
        self.client = self.fake.client
        self.app.kalshi = self.client, self.app.kalshi[1]
        self.server = Server(("127.0.0.1", 0), self.app, handler=Page)
        self.server.deadline = 8
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def fetch(self, path, method="GET", **headers):
        client = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            client.request(method, path, headers=headers)
            reply = client.getresponse()
            self.headers = reply.headers
            body = reply.read()
            if reply.headers.get_content_type() == "application/json":
                body = json.loads(body)
            return reply.status, body
        finally:
            client.close()


class Wire(Local):
    def test_only_the_four_reads(self):
        self.assertIsInstance(outcome(self.client.listing), dict)
        self.assertIsInstance(outcome(self.client.view, "T"), dict)
        self.assertIs(outcome(self.client.get, "other", "T"), ValueError)
        paths = [
            "/markets?status=open&limit=50&mve_filter=exclude",
            "/markets/T",
            "/markets/T/orderbook?depth=20",
            "/markets/trades?ticker=T&limit=50",
        ]
        self.assertEqual(
            [(url, body, timeout) for url, body, timeout, _ in self.fake.sent],
            [(BASE + path, None, 4) for path in paths],
        )

    def test_tickers(self):
        for bad in (
            "../x",
            "a/b",
            "a%2fb",
            "a?b",
            "a#b",
            "a b",
            "a\n",
            "é",
            ".",
            "..",
            "a" * 201,
            "",
        ):
            self.assertIs(outcome(self.client.view, bad), BadTicker)
            for name in ("event", "series"):
                self.assertIs(outcome(self.client.listing, **{name: bad}), BadTicker)
        self.assertEqual(self.fake.sent, [])

    def test_reserved(self):
        self.fake.answers["/markets"]["markets"] = []
        for name in ("trades", "OrderBooks", "CANDLESTICKS"):
            with self.subTest(name=name):
                self.client.budget = Budget(1, 3)
                self.fake.sent.clear()
                self.assertIs(outcome(self.client.view, name), BadTicker)
                self.assertIs(outcome(self.client.get, "market", name), BadTicker)
                self.assertEqual(self.client.budget.credit, 3)
                self.assertEqual(self.fake.sent, [])
                for key in ("event", "series"):
                    self.assertIsInstance(outcome(self.client.listing, **{key: name}), dict)

    def test_list_query(self):
        for filters in ({}, {"event": "Event"}, {"series": "a-B_1.x"}):
            self.assertIsInstance(outcome(self.client.listing, **filters), dict)
            query = parse_qs(urlsplit(self.fake.sent[-1][0]).query)
            expected = dict(status=["open"], limit=["50"], mve_filter=["exclude"])
            expected.update({key + "_ticker": [value] for key, value in filters.items()})
            self.assertEqual(query, expected)

    def test_cursor_is_returned_exactly(self):
        cursor = "+/=%&"
        self.fake.answers["/markets"]["cursor"] = cursor
        status, data = self.fetch(LIST)
        self.assertEqual((status, data.get("next")), (200, cursor))
        self.assertEqual(self.fetch(LIST + "?" + urlencode(dict(cursor=data["next"])))[0], 200)
        self.assertEqual(parse_qs(urlsplit(self.fake.sent[-1][0]).query)["cursor"], [cursor])


class Shapes(unittest.TestCase):
    def setUp(self):
        self.fake = Fake()
        self.row = self.fake.row
        self.orders = self.fake.orders
        self.page = self.fake.answers["/markets"]
        self.recent = self.fake.answers["/markets/trades"]

    def view(self):
        return outcome(self.fake.client.view, "T")

    def listing(self, **query):
        return outcome(self.fake.client.listing, **query)

    def test_exact_decimals(self):
        for value in ("0.000100", "2.50", "12345678901234.56"):
            self.assertEqual(amount(value), value)
        for bad in (1, 0.5, "1e3", "-1", "NaN", "", " 1", "١", "1.000000000", "9" * 16):
            self.assertIsNone(amount(bad))

    def test_derived_asks(self):
        self.orders["yes_dollars"] = [["0.999999", "2.50"]]
        result = self.view()
        self.assertIsInstance(result, dict)
        self.assertEqual(result["book"]["yes_ask"], "0.4400")
        self.assertEqual(result["book"]["no_ask"], "0.000001")

    def test_one_sided_book(self):
        self.orders["no_dollars"] = []
        data = self.view()["book"]
        self.assertEqual((data["yes_ask"], data["no_ask"]), ("none", "0.5800"))

    def test_empty_book(self):
        self.orders.update(yes_dollars=[], no_dollars=[])
        self.assertEqual(
            self.view()["book"], dict(yes=[], no=[], yes_ask="none", no_ask="none")
        )

    def test_best_is_highest(self):
        for prices in ("123", "231"):
            self.orders["yes_dollars"] = [["0." + p, "1"] for p in prices]
            book = self.view()["book"]
            self.assertEqual([p for p, _ in book["yes"]], ["0.3", "0.2", "0.1"])
            self.assertEqual(book["no_ask"], "0.7")

    def test_asks_only_for_dollar_binaries(self):
        for kind, unit in (("scalar", "1"), ("binary", "2"), ("binary", None)):
            self.row.update(market_type=kind, notional_value_dollars=unit)
            book = self.view()["book"]
            self.assertIsNone(book["yes_ask"])
            self.assertIsNone(book["no_ask"])

    def test_bad_books(self):
        del self.orders["yes_dollars"]
        self.assertIs(self.view(), RuntimeError)
        for bad in (
            None,
            {},
            [[f"0.{i}", "1"] for i in range(11, 32)],
            [["0.2", "2"], ["0.20", "1"]],
            [["0", "1"]],
            [["1", "1"]],
            [["0.1", "0"]],
            [["0.1"]],
            [["0.1", 1]],
        ):
            self.orders["yes_dollars"] = bad
            self.assertIs(self.view(), RuntimeError)

    def test_bad_no(self):
        self.orders["no_dollars"] = [["0.4", "0"]]
        self.assertIs(self.view(), RuntimeError)

    def test_list_empty_sides(self):
        self.row.update(last_price_dollars="0.00", volume_24h_fp="0.00")
        for price, size, want in (
            ("0.20", "0", "none"),
            ("1", "1", None),
            ("2", "1", None),
            ("0", "1", None),
            ("0.20", "1", "0.20"),
            ("bad", "0", None),
            ("0.20", None, None),
        ):
            self.row.update(
                yes_bid_dollars=price,
                yes_bid_size_fp=size,
                yes_ask_dollars=price,
                yes_ask_size_fp=size,
            )
            row = self.listing()["rows"][0]
            self.assertEqual(
                (row["yes_bid"], row["yes_ask"], row["last"], row["volume_24h"]),
                (want, want, "none", "0.00"),
            )

    def test_rows(self):
        self.row.update(status="closed", ticker="../bad")
        self.assertEqual(self.listing()["rows"][0]["status"], "closed")
        for rows in ([self.row] * 51, [1], [{}], [dict(ticker=1)], {}):
            self.page["markets"] = rows
            self.assertIs(self.listing(), RuntimeError)

    def test_rows_outside_the_event(self):
        self.assertIsInstance(self.listing(event="EVENT"), dict)
        self.assertIs(self.listing(event="other"), RuntimeError)

    def test_cursor_from_kalshi(self):
        self.assertIsNone(self.listing()["next"])
        for bad in (1, None, "a b", "a" * 2049):
            self.page["cursor"] = bad
            self.assertIs(self.listing(), RuntimeError)

    def test_market_must_match(self):
        self.row["ticker"] = "t"
        self.assertIs(self.view(), RuntimeError)

    def test_trades_of_another_market(self):
        self.recent["trades"][0]["ticker"] = "other"
        self.assertIs(self.view(), RuntimeError)

    def test_trades(self):
        self.recent.update(
            cursor="more",
            trades=[
                trade("01.1", taker_side="yes"),
                trade("01.2", taker_side="no", taker_outcome_side="yes", is_block_trade=True),
                trade("01.2", taker_outcome_side="no", trade_id="secret"),
            ],
        )
        result = self.view()["trades"]
        self.assertTrue(result["more"])
        self.assertEqual([r["taker"] for r in result["rows"]], ["yes", "no", None])
        self.assertTrue(result["rows"][0]["block"])
        self.assertNotIn("secret", str(result))
        for bad in ([trade("bad")], [trade()] * 51):
            self.recent["trades"] = bad
            self.assertIs(self.view(), RuntimeError)

    def test_fraction_order(self):
        self.recent["trades"] = [
            trade("01.123456" + tail, count_fp=str(i))
            for i, tail in enumerate(("01", "1", "10", "10001", "", "0"))
        ]
        rows = self.view()["trades"]["rows"]
        self.assertEqual([r["count"] for r in rows], ["3", "1", "2", "0", "4", "5"])

    def test_times(self):
        for bad in ("2027-01-01T00:00:00", "0001-01-01T00:00:00Z", "9999-12-31T23:00:00-02:00"):
            self.assertIsNone(outcome(moment, bad))
        self.assertEqual(moment("2027-01-01T02:00:00+02:00"), "2027-01-01 00:00:00")

    def test_hostile_text(self):
        self.assertEqual(plain("a\nb", 10), "a b")
        self.assertEqual(plain("<b>\u202e\u200b\udfff", 20), "<b>")
        self.assertIsNone(plain(1, 10))
        self.row.update(title="x" * 10000, rules_primary="a" * 10000)
        market = self.view()["market"]
        self.assertEqual(market["title"], "x" * 200)
        self.assertEqual(market["rules"], "a" * 2000)
        self.assertTrue(market["rules_cut"])


class Limits(Local):
    def test_list_cap(self):
        self.assertEqual(self.fetch(LIST)[0], 200)
        self.assertEqual([r[3] for r in self.fake.sent], [4194304])

    def test_loopback_pause(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response_only(429)
                self.send_header("Retry-After", "37")
                self.send_header("Content-Length", "5000000" if mode == "large" else "4")
                self.end_headers()
                if mode == "slow":
                    release.wait(2)
                elif mode == "normal":
                    self.wfile.write(b"body")

        self.server.RequestHandlerClass = Handler
        url = "http://127.0.0.1:" + str(self.server.server_port)
        mode = "normal"
        self.assertEqual(Urllib().request(url).body, b"body")
        with self.subTest(mode="normal"):
            reply = outcome(Urllib().request, url, skip_429_body=True)
            self.assertIsInstance(reply, Response)
            self.assertEqual(
                (reply.status, reply.body, reply.headers["Retry-After"]), (429, b"", "37")
            )
        for mode in ("large", "short", "slow", "deadline"):
            release = threading.Event()
            client = KalshiClient()
            original = http.client.HTTPConnection.getresponse

            def receive(conn):
                reply = original(conn)
                if mode == "deadline":
                    time.sleep(0.35)
                return reply

            with (
                self.subTest(mode=mode),
                patch("polywitness.kalshi.BASE", url),
                patch.object(http.client.HTTPConnection, "getresponse", receive),
            ):
                token = request_deadline.set(time.monotonic() + 0.25)
                try:
                    self.assertIs(outcome(client.listing), Limited)
                finally:
                    release.set()
                    request_deadline.reset(token)
                self.assertGreater(client.until, time.monotonic() + 35)
                self.assertIs(outcome(client.view, "T"), Limited)
                self.assertEqual(client.budget.credit, 2)

    def test_late_pause(self):
        def late():
            request_deadline.set(time.monotonic() - 1)
            return Response(429, b"", {})

        self.addCleanup(request_deadline.reset, request_deadline.set(None))
        self.fake.answers["/markets"] = late
        self.assertIs(outcome(self.client.listing), Limited)

    def test_long_pause(self):
        self.client.clock = Clock()
        for delay, expected in ((3600, 3600), (90000, 86400)):
            with self.subTest(delay=delay):
                self.client.until = 0
                self.fake.answers["/markets"] = Response(429, b"", {"Retry-After": str(delay)})
                self.assertIs(outcome(self.client.listing), Limited)
                self.assertEqual(self.client.until, expected)

    def test_reply_cap(self):
        self.assertEqual(self.fetch(VIEW)[0], 200)
        self.assertEqual([r[3] for r in self.fake.sent], [4194304] * 3)
        self.fake.answers["/markets"] = ReplyTooLarge()
        self.assertEqual(
            self.fetch(LIST), (502, {"error": "Kalshi did not send usable data. Try again."})
        )

    def test_pause_after_429(self):
        clock = self.client.clock = Clock()
        for delay, headers in ((30, {"Retry-After": "30"}), (60, {})):
            self.fake.answers["/markets"] = Response(429, DEEP, headers)
            count = len(self.fake.sent)
            for elapsed in (0, 0.25):
                clock.now += elapsed
                self.assertEqual(
                    self.fetch(LIST),
                    (
                        503,
                        dict(
                            reason="busy",
                            error="Kalshi is limiting requests from this computer. "
                            f"Try again in {delay} seconds.",
                        ),
                    ),
                )
            self.assertEqual(len(self.fake.sent), count + 1)
            clock.now += delay - 0.25
            self.assertEqual(self.fetch(VIEW)[0], 200)

    def test_pause_keeps_the_later_end(self):
        self.client.clock = Clock()

        def late():
            self.fake.answers["/markets"] = Response(429, b"", {"Retry-After": "90"})
            self.assertIs(outcome(self.client.listing), Limited)
            return Response(429, b"", {"Retry-After": "10"})

        self.fake.answers["/markets/T"] = late
        self.assertIs(outcome(self.client.view, "T"), Limited)
        self.assertEqual(self.client.until, 90)

    def test_pause_stops_a_view_in_progress(self):
        clock = self.client.clock = Clock()
        self.fake.answers["/markets"] = Response(429, b"", {})
        original = self.fake.answers["/markets/T"]

        def interrupt():
            self.assertIs(outcome(self.client.listing), Limited)
            return original

        self.fake.answers["/markets/T"] = interrupt
        budget = self.client.budget = Budget(1, 10, clock)
        self.assertIs(outcome(self.client.view, "T"), Limited)
        self.assertEqual(budget.credit, 8)
        clock.now += 61
        self.fake.answers["/markets/T"] = original

        def sleep(delay):
            clock.now += delay
            self.client.budget = Budget(1)
            interrupt()

        self.client.budget = Budget(1, 1, clock, sleep)
        self.assertIs(outcome(self.client.view, "T"), Limited)
        self.assertEqual(len(self.fake.sent), 4)

    def test_spacing(self):
        clock = Clock()
        self.client.budget = Budget(0.5, 3, clock, clock.sleep)
        self.client.view("T")
        self.client.listing()
        self.assertEqual(clock.slept, [2])
        self.addCleanup(request_deadline.reset, request_deadline.set(time.monotonic() + 0.2))
        self.assertIs(outcome(self.client.listing), Full)
        self.assertEqual(clock.slept, [2])
        client = KalshiClient(self.fake)
        client.view("T")
        self.assertIs(outcome(client.listing), Full)

    def test_full_is_not_a_deadline(self):
        self.server.deadline = 0.2
        self.client.budget = Budget(0.5, 1)
        self.assertEqual(
            self.fetch(VIEW),
            (
                503,
                dict(
                    reason="busy",
                    error="This dashboard limits its own requests to Kalshi, "
                    "so the read was not completed. "
                    "Wait a few seconds and try again.",
                ),
            ),
        )
        self.assertEqual(len(self.fake.sent), 1)


class Routes(Local):
    def test_page(self):
        status, page = self.fetch("/kalshi")
        self.assertEqual(status, 200)
        self.assertEqual(self.headers.get_content_type(), "text/html")
        self.assertEqual(self.headers["Cache-Control"], "no-store")
        policy = self.headers["Content-Security-Policy"]
        self.fetch("/overview")
        self.assertEqual(self.headers["Content-Security-Policy"], policy)
        self.assertNotIn(b'rel="manifest"', page)

        class Shell(Page):
            manifest = "/demo.webmanifest"

        self.server.RequestHandlerClass = Shell
        self.assertEqual(
            self.fetch("/kalshi")[1].count(b'rel="manifest" href="/demo.webmanifest"'), 1
        )
        for path in ("/kalshi/", "/kalshi.html"):
            self.assertEqual(self.fetch(path)[0], 404)
        for path in ("/kalshi", LIST, VIEW):
            self.assertEqual(self.fetch(path, **{"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.fake.sent, [])

    def test_parameters(self):
        for path in (LIST + "?event=A&series=B", LIST + "?ticker=", VIEW + "&event=B"):
            self.assertEqual(self.fetch(path), (400, {"error": "invalid parameters"}))
        for path in (LIST + "?event=", LIST + "?series=a%2Fb", "/api/kalshi/market"):
            status, data = self.fetch(path)
            self.assertEqual((status, data.get("reason")), (400, "bad_ticker"))
            self.assertEqual(
                data.get("error"),
                "A ticker has only letters, digits, dots, hyphens and underscores.",
            )
        for path in (LIST, VIEW):
            self.assertEqual(self.fetch(path, "POST")[0], 501)
        self.assertEqual(self.fetch("/api/kalshi/other")[0], 404)
        self.assertEqual(self.fake.sent, [])

    def test_duplicate_fields(self):
        selected = []

        class Clients(list):
            def __getitem__(self, index):
                selected.append(index)
                return super().__getitem__(index)

        self.app.kalshi = Clients(self.app.kalshi)
        for path in (
            LIST + "?event=T&event=T",
            LIST + "?series=A&series=B",
            LIST + "?cursor=A&cursor=B",
            VIEW + "&ticker=T",
            LIST + "?demo=1&demo=",
            VIEW + "&demo=0&demo=1",
            LIST + "?" + "&".join(["x"] * 17),
            VIEW + "&x" * 16,
        ):
            with self.subTest(path=path):
                self.assertEqual(self.fetch(path), (400, {"error": "invalid parameters"}))

        self.assertEqual(selected, [])

    def test_cursor_400(self):
        self.fake.answers["/markets"] = Response(400, b"secret", {})
        self.assertEqual(
            self.fetch(LIST + "?event=T&cursor=A"),
            (502, {"error": "Kalshi did not send usable data. Try again."}),
        )

    def test_cursor_refused(self):
        for bad in ("", "a b", "a\n", "a" * 2049):
            self.assertEqual(
                self.fetch(LIST + "?" + urlencode(dict(cursor=bad))),
                (
                    409,
                    dict(
                        reason="cursor_refused",
                        error="This list cannot be continued. Load it again.",
                    ),
                ),
            )
        self.assertEqual(self.fake.sent, [])

    def test_unknown_ticker(self):
        self.fake.answers["/markets/T"] = Response(404, b"secret", {})
        status, data = self.fetch(VIEW)
        self.assertEqual(
            (status, data.get("reason"), len(self.fake.sent)), (404, "unknown_ticker", 1)
        )
        self.assertEqual(
            data.get("error"),
            "Kalshi returned no market for this ticker. It may be too new or already archived.",
        )
        self.assertNotIn("secret", str(data))

    def test_refused_filter(self):
        self.fake.answers["/markets"] = Response(400, b"secret", {})
        for name in ("event", "series"):
            status, data = self.fetch(LIST + "?" + name + "=T")
            self.assertEqual((status, data.get("reason")), (404, "unknown_filter"))
            self.assertEqual(
                data.get("error"),
                "Kalshi refused this filter. Check the ticker and whether it is an event or a series.",
            )
        self.assertEqual(self.fetch(LIST)[0], 502)

    def test_errors_hide_upstream_text(self):
        for path, original in self.fake.answers.items():
            for status, body in [
                (200, b)
                for b in (
                    b"<!doctype secret>",
                    b"\xff",
                    b"{}",
                    b"[1]",
                    b'"secret"',
                    b"null",
                    DEEP,
                )
            ] + [(s, b"secret") for s in (500, 401, 302)]:
                self.fake.answers[path] = Response(status, body, {})
                self.assertEqual(
                    self.fetch(LIST if path == "/markets" else VIEW),
                    (502, {"error": "Kalshi did not send usable data. Try again."}),
                )
            self.fake.answers[path] = original

    def test_deadline(self):
        self.server.deadline = 0.2
        self.fake.answers["/markets"] = lambda: time.sleep(0.3)
        self.assertEqual(
            self.fetch(LIST),
            (503, dict(reason="deadline", error="Kalshi took too long to answer. Try again.")),
        )


class Demo(Local):
    def test_sends_nothing(self):
        with patch.object(Urllib, "request", side_effect=AssertionError) as request:
            for mode in (False, True):
                self.app.demo = mode
                for path in (LIST, "/api/kalshi/market?ticker=DEMOWX-27JAN01-T50"):
                    if not mode:
                        path += ("&" if "?" in path else "?") + "demo=1"
                    status, data = self.fetch(path)
                    self.assertEqual(status, 200)
                    self.assertIs(data.get("demo"), True)
            self.assertEqual(self.fetch(VIEW)[0], 404)
            request.assert_not_called()
        self.assertEqual(self.fake.sent, [])

    def test_fixed_time(self):
        for path in (LIST + "?demo=1", "/api/kalshi/market?ticker=DEMOWX-27JAN01-T53&demo=1"):
            with self.subTest(path=path):
                self.assertEqual(self.fetch(path)[1]["read_at"], "2027-01-01 12:00:00")

    def test_figures_agree(self):
        client = DemoKalshi()
        first = client.listing()
        self.assertEqual((len(first["rows"]), first["next"]), (50, "demo.50"))
        second = client.listing(cursor=first["next"])
        self.assertIsNone(second["next"])
        rows = first["rows"] + second["rows"]
        self.assertEqual(len({r["ticker"] for r in rows}), 60)
        self.assertEqual(client.listing(event="demowx-27jan01")["rows"], rows[:30])
        self.assertEqual(client.listing(series="DEMOBALL")["rows"], rows[30:])
        cases = set()
        for row in rows:
            data = client.view(row["ticker"])
            book = data["book"]
            trade = data["trades"]["rows"][0]
            self.assertEqual(row["last"], trade["price"])
            self.assertEqual(row["yes_bid"], book["yes"][0][0] if book["yes"] else "none")
            if book["yes_ask"] is not None:
                self.assertEqual(row["yes_ask"], book["yes_ask"])
            else:
                self.assertEqual(row["yes_ask"], "0.4400")
                cases.add("scalar")
            cases.update(
                [
                    row["status"],
                    trade["count"],
                    trade["price"],
                    trade["block"],
                    (bool(book["yes"]), bool(book["no"])),
                ]
            )
        self.assertTrue(
            {
                "scalar",
                "closed",
                "0.0001",
                "2.50",
                True,
                (True, True),
                (True, False),
                (False, False),
            }
            <= cases
        )


ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "src/polywitness/web/static/kalshi.html"


class Stays(Local):
    def exercise(self):
        for path in (
            "/kalshi",
            LIST,
            VIEW,
            LIST + "?demo=1",
            VIEW + "4&demo=1",
            "/api/kalshi/market?ticker=DEMOWX-27JAN01-T50&demo=1",
            LIST + "?bad=x",
            LIST + "?cursor=%20",
            VIEW + "/",
        ):
            self.fetch(path)
        for path, original in self.fake.answers.items():
            for failure in (
                Response(404, b"secret", {}),
                Response(400, b"secret", {}),
                Response(500, b"secret", {}),
                Response(200, b"secret", {}),
                ReplyTooLarge(),
                Offline(),
                TimeoutError(),
                Full(),
            ):
                self.fake.answers[path] = failure
                self.fetch(LIST + "?series=S" if path == "/markets" else VIEW)
            self.fake.answers[path] = original
        self.fake.answers["/markets"] = Response(429, DEEP, {})
        self.fetch(LIST)
        self.fetch(VIEW)

    def test_nothing_written(self):
        ignored = set(threading.enumerate()) - {threading.current_thread()}
        events = []
        active = False

        def observe(event, args):
            if not active or threading.current_thread() in ignored:
                return
            if event == "open":
                _, mode, flags = args
                if flags & (
                    os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
                ) or (mode and any(c in mode for c in "wax+")):
                    events.append(event)
            elif event in ("os.mkdir", "os.rename", "os.remove", "sqlite3.connect"):
                events.append(event)

        sys.addaudithook(observe)
        active = True
        try:
            with open(os.devnull, "w") as sink:
                sink.write("check")
            self.assertIn("open", events)
            events.clear()
            self.exercise()
        finally:
            active = False
        self.assertEqual(events, [])

    def test_nothing_printed(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.exercise()
        self.assertEqual(output.getvalue(), "")

    def test_nothing_kept(self):
        for path in (LIST, LIST, VIEW, VIEW):
            self.assertEqual(self.fetch(path)[0], 200)
            self.assertEqual(self.headers["Cache-Control"], "no-store")
        self.assertEqual(len(self.fake.sent), 8)

    def test_not_on_the_phone(self):
        self.assertEqual(
            PHONE_PATHS,
            {
                "/api/mode": set(),
                "/api/wallet": set(),
                "/api/ledger": {"id", "offset", "action", "q", "market", "line"},
                "/api/overview": {"site"},
                "/api/overview/extras": {"site", "part"},
                "/api/overview/rows": {"site", "kind", "cursor", "exchange"},
            },
        )
        for path in ("/kalshi", LIST, "/api/kalshi/market"):
            self.assertEqual(self.app.reply(path, {}, "", time.monotonic() + 3)[0], 404)
        for body, _ in phone_files().values():
            self.assertNotIn(b"kalshi", body.lower())

    def test_not_in_mcp_or_research(self):
        for pattern in (
            "src/polywitness/mcp/*.py",
            "src/polywitness/tape/*.py",
            "src/polywitness/wallet/*.py",
            "src/polywitness/cli.py",
            "apps/insights_api.py",
            "apps/research_mcp/*.py",
            "apps/research_space/*.py",
        ):
            for path in ROOT.glob(pattern):
                self.assertNotIn("kalshi", path.read_text(encoding="utf8").lower(), path)

    def test_page_rules(self):
        html = PAGE.read_text(encoding="utf8")
        for term in (
            "innerHTML",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "cookie",
            "history.",
            "location.",
            "Blob",
            "createObjectURL",
            "setInterval",
            "setTimeout",
            "Number(",
            "parseFloat",
            "parseInt",
            "toFixed",
            "console",
            "<img",
        ):
            self.assertNotIn(term, html)
        self.assertEqual(html.count("<svg"), 1)
        self.assertEqual(html.count("<script"), 1)
        self.assertEqual(html.count("<style"), 1)
        for path in re.findall(r"""(?:href|src)\s*=\s*["']?([^"'\s>]+)""", html, re.I):
            self.assertRegex(path, r"^/(?!/)")

    def test_script_errors(self):
        import shutil

        from tests import test_packaging as package

        if not shutil.which("node"):
            self.skipTest("Kalshi behavior checks use Node.js")
        html = PAGE.read_text(encoding="utf8")
        for start in ("<script>", "function figures(data) {", "function appendMarket(row) {"):
            broken = html.replace(start, start + 'throw new TypeError("injected");')
            with self.subTest(start), patch.object(package, "content", return_value=broken):
                self.assertIs(outcome(package.Package().test_kalshi_order), RuntimeError)

    def test_documentation(self):
        from tests.test_packaging import content

        for path in ("README.md", "CHANGELOG.md"):
            section = " ".join(
                content(path).split("### Kalshi markets")[1].split("\n#")[0].split()
            )
            for phrase in (
                "up to 50 markets per page",
                "not part of the Insights feature",
                "Insights desktop",
            ):
                with self.subTest(path=path, phrase=phrase):
                    self.assertIn(phrase, section)
        for phrase in ("primary rules", "secondary rules"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, content("README.md"))
        architecture = " ".join(content("docs/ARCHITECTURE.md").split())
        for phrase in (
            "429 headers",
            "without reading the body",
            "86,400 seconds",
            "900 seconds",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, architecture)

    def test_wording(self):
        html = " ".join(PAGE.read_text(encoding="utf8").split())
        readme = (ROOT / "README.md").read_text(encoding="utf8")
        section = " ".join(
            readme.partition("### Kalshi markets")[2].partition("\n#")[0].split()
        )
        self.assertIn(
            "Polywitness is not affiliated with or endorsed by Kalshi. Kalshi's own terms "
            "apply to its data, so read them on its website before you load markets. "
            "Nothing from Kalshi is saved, and this page cannot trade.",
            html,
        )
        self.assertIn(
            "Polywitness is not affiliated with or endorsed by Kalshi. Kalshi's own terms "
            "apply to its data, so read them on its website before you load markets.",
            section,
        )
        for text in (section, html):
            self.assertNotRegex(
                text, r"(?i)official|partner|powered by|supports Kalshi|Kalshi support"
            )
