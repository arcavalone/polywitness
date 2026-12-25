import hashlib
import http.client
import json
import tempfile
import threading
import time
import unittest
from collections import Counter
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from polywitness.http import (
    Budget,
    Busy,
    Full,
    Offline,
    ReplyTooLarge,
    Response,
    Urllib,
    request_deadline,
)
from polywitness.tape.api import Server
from polywitness.wallet import hyperliquid, pumpfun
from polywitness.wallet.client import CursorRefused
from polywitness.wallet.hyperliquid import HyperliquidClient
from polywitness.wallet.pumpfun import SolanaClient, decode, encode
from polywitness.web.server import Dashboard, Page
from tests.wallet.fakev2 import ADDRESS, reply

SECURE = "https:" + "//"
INFO = SECURE + "api.hyperliquid.xyz/info"
NODE = SECURE + "api.mainnet-beta.solana.com/"
CURVE, AMM = pumpfun.CURVE, pumpfun.AMM
NATIVE, WRAPPED = "1" * 32, "So" + "1" * 40 + "2"


def name(text, size=32):
    """A made-up address or transaction id."""
    return encode(text.encode().ljust(size, b"~"))


WALLET, COIN, OTHER, POOL = name("wallet"), name("coin"), name("other"), name("pool")
USD = name("dollar")


class Clock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, delay):
        self.slept.append(delay)
        self.now += delay


class Wire:
    """Answer each read by its type or method, and remember what was sent."""

    def __init__(self, **answers):
        self.answers = answers
        self.sent = []

    def request(self, url, body=None, timeout=10, *, limit=None):
        body = json.loads(body)
        self.sent.append((url, body))
        self.timeout, self.limit = timeout, limit
        answer = self.answers.get(body.get("method", body.get("type")))
        if callable(answer):
            answer = answer(body)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Response):
            return answer
        if "method" in body:
            answer = dict(jsonrpc="2.0", id=1, result=answer)
        return reply(answer)

    def kinds(self):
        return [body.get("method", body.get("type")) for _, body in self.sent]


def outcome(act, *args, **kwargs):
    """The result, or the kind of error. A test then fails on it instead of stopping."""
    try:
        return act(*args, **kwargs)
    except Exception as exc:
        return type(exc)


def deadline(case, left):
    case.addCleanup(request_deadline.reset, request_deadline.set(time.monotonic() + left))


def loose():
    return Budget(1e9, 1e9)


# --- Hyperliquid


def portfolio():
    def part(value, volume, *points):
        return dict(
            accountValueHistory=[[points[0][0], "1.0"], [points[-1][0], value]],
            pnlHistory=[list(point) for point in points],
            vlm=volume,
        )

    return [
        ["day", part("812.837497", "10.5", (5_000_000, "0.0"), (9_000_999, "-1.25"))],
        ["week", part("9", "20.5", (4_000_000, "0.0"), (9_000_000, "2.5"))],
        ["month", part("9", "30.5", (3_000_000, "0.0"), (9_000_000, "3.5"))],
        [
            "allTime",
            part("9", "40.5", (1_000_000, "0.0"), (2_000_000, None), (9_000_000, "-19.099103")),
        ],
        ["perpDay", part("77", "7", (1, "0.0"), (2, "77"))],
        ["perpAllTime", part("77", "7", (1, "0.0"), (2, "77"))],
    ]


def state(coin="BTC", **fields):
    row = dict(
        coin=coin,
        szi="0.02025",
        leverage=dict(type="isolated", value=10, rawUsd="-901.2"),
        entryPx="49381.0",
        positionValue="999.945",
        unrealizedPnl="-0.02025",
        liquidationPx="45068.6533770902",
        cumFunding=dict(allTime="16.25", sinceOpen="1.5", sinceChange="0.25"),
    )
    value = dict(accountValue="185.4", totalNtlPos="1970.7")
    return dict(
        marginSummary=value,
        assetPositions=[dict(type="oneWay", position=dict(row, **fields))],
        time=9_000_000,
    )


def fill(ms, **fields):
    return dict(
        dict(
            coin="BTC",
            px="49381.0",
            sz="0.00896",
            side="B",
            time=ms,
            dir="Open Long",
            closedPnl="0.0",
            fee="0.575189",
            builderFee="0.376085",
            tid=ms,
            feeToken="USDC",
        ),
        **fields,
    )


def order(ms, **fields):
    return dict(
        dict(
            coin="ONDO",
            side="A",
            limitPx="0.2123",
            sz="6147.0",
            timestamp=ms,
            isTrigger=True,
            triggerPx="0.23589",
            reduceOnly=True,
            orderType="Take Profit Market",
        ),
        **fields,
    )


def spot():
    row = dict(coin="USDC", token=0, total="1195.920897", hold="185.492311", entryNtl="0.0")
    return dict(balances=[row])


def hyper(**answers):
    wire = Wire(
        **dict(
            dict(
                portfolio=portfolio(),
                clearinghouseState=lambda body: state(body.get("dex", "BTC")),
                spotClearinghouseState=spot(),
                userAbstraction="unifiedAccount",
                userFills=[fill(9000)],
                frontendOpenOrders=[order(9000)],
                perpDexs=[None, dict(name="xyz", fullName="XYZ"), dict(name="flx")],
            ),
            **answers,
        )
    )
    return HyperliquidClient(wire, loose()), wire


class Transport(unittest.TestCase):
    def test_posts(self):
        reached = OSError("reached")
        books = SECURE + "clob.polymarket.com/books"
        refused = [
            INFO + "?a=1",
            INFO + "/",
            INFO + "#a",
            INFO.replace("/info", "/exchange"),
            INFO.replace("/info", ":443/info"),
            INFO.replace("api.", "guest@api."),
            INFO.replace("api.", "a.api."),
            INFO.replace("https", "http"),
            INFO.replace("/info", "/books"),
            NODE + "info",
            NODE.removesuffix("/"),
            SECURE + "data-api.polymarket.com/books",
            "http:" + "//127.0.0.1/books",
        ]
        with patch("polywitness.http.resolve", side_effect=reached) as resolve:
            for url in (books, INFO, NODE):
                self.assertEqual(outcome(Urllib().request, url, b"{}"), OSError, url)
            self.assertEqual(resolve.call_count, 3)
            for url in refused:
                with self.subTest(url=url):
                    self.assertEqual(outcome(Urllib().request, url, b"{}"), ValueError)
            self.assertEqual(resolve.call_count, 3)

    def test_method_on_the_wire(self):
        with (
            patch("polywitness.http.resolve") as resolve,
            patch("polywitness.http.socket.socket"),
            patch("http.client.HTTPSConnection") as connection,
        ):
            resolve.return_value = [(0, 0, 0, "", ())], unittest.mock.Mock()
            answer = connection.return_value.getresponse.return_value.__enter__.return_value
            answer.status, answer.headers, answer.length = 200, {}, 0
            Urllib().request(INFO, b"{}")
            Urllib().request(INFO)
        sent = [call.args[:3] for call in connection.return_value.request.call_args_list]
        self.assertEqual(sent, [("POST", "/info", b"{}"), ("GET", "/info", None)])

    def test_only_listed_reads(self):
        client, wire = hyper()
        for kind in ("order", "cancel", "userRole", "exchange", "", None, "PORTFOLIO"):
            self.assertEqual(outcome(client.read, kind, ADDRESS), ValueError, kind)
        self.assertEqual(wire.sent, [])
        hyperliquid.overview(client, ADDRESS)
        for kind in ("fills", "orders"):
            hyperliquid.rows(client, ADDRESS, kind, None)
        hyperliquid.rows(client, ADDRESS, "positions", None, "xyz")
        user = dict(user=ADDRESS)
        self.assertEqual(
            wire.sent,
            [
                (INFO, dict(type="portfolio", **user)),
                (INFO, dict(type="clearinghouseState", **user)),
                (INFO, dict(type="spotClearinghouseState", **user)),
                (INFO, dict(type="userAbstraction", **user)),
                (INFO, dict(type="userFills", **user)),
                (INFO, dict(type="frontendOpenOrders", **user)),
                (INFO, dict(type="perpDexs")),
                (INFO, dict(type="clearinghouseState", dex="xyz", **user)),
            ],
        )
        self.assertEqual(wire.limit, 16 << 20)

    def test_only_listed_methods(self):
        client, wire = solana()
        for method in ("sendTransaction", "simulateTransaction", "requestAirdrop", "", None):
            self.assertEqual(outcome(client.call, method, WALLET), ValueError, method)
        self.assertEqual(wire.sent, [])
        pumpfun.overview(client, WALLET)
        pumpfun.rows(client, WALLET, "trades", None)
        self.assertEqual({url for url, _ in wire.sent}, {NODE})
        # One transaction is refused long before it is slow to decode.
        self.assertEqual(wire.limit, 512 << 10)
        client.call("getSignaturesForAddress", WALLET, dict(limit=100))
        self.assertEqual(wire.sent.pop()[1]["method"], "getSignaturesForAddress")
        self.assertEqual(wire.limit, 16 << 20)
        common = dict(jsonrpc="2.0", id=1)
        parsed = dict(encoding="jsonParsed")
        self.assertEqual(
            [body for _, body in wire.sent],
            [
                dict(common, method="getBalance", params=[WALLET]),
                *(
                    dict(
                        common,
                        method="getTokenAccountsByOwner",
                        params=[WALLET, dict(programId=program), parsed],
                    )
                    for program in pumpfun.TOKEN_PROGRAMS
                ),
                dict(
                    common, method="getSignaturesForAddress", params=[WALLET, dict(limit=100)]
                ),
                dict(
                    common,
                    method="getTransaction",
                    params=[
                        name("tx0", 64),
                        dict(parsed, maxSupportedTransactionVersion=1),
                    ],
                ),
            ],
        )


class Limits(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()

    def timed(self, client, *names):
        for item in names:
            budget = getattr(client, item)
            budget.clock, budget.sleep, budget.last = self.clock, self.clock.sleep, 0
        return client

    def test_weights(self):
        rows = [fill(i) for i in range(41)]
        client = self.timed(HyperliquidClient(hyper(userFills=rows)[1]), "budget")
        self.assertEqual(client.budget.credit, 200)
        for kind, weight in (
            ("portfolio", 20),
            ("clearinghouseState", 2),
            ("spotClearinghouseState", 2),
            ("userAbstraction", 20),
            ("frontendOpenOrders", 20),
            ("perpDexs", 20),
            # 20 for the call and one for each 20 rows, rounded up.
            ("userFills", 23),
        ):
            before = client.budget.credit
            client.read(kind, ADDRESS)
            self.assertEqual(before - client.budget.credit, weight, kind)
        # 600 a minute.
        client.budget.credit = 0
        client.read("portfolio", ADDRESS)
        self.assertEqual(self.clock.slept, [2])

    def test_debt(self):
        rows = [fill(i) for i in range(2000)]
        client = self.timed(HyperliquidClient(hyper(userFills=rows)[1]), "budget")
        client.read("userFills", ADDRESS)
        client.read("userFills", ADDRESS)
        self.assertEqual(client.budget.credit, -40)
        self.assertEqual(self.clock.slept, [])
        client.read("clearinghouseState", ADDRESS)
        self.assertAlmostEqual(sum(self.clock.slept), 4.2)
        # Time never adds more than the capacity.
        self.clock.now += 9999
        client.budget.charge(0)
        self.assertEqual(client.budget.credit, 200)

    def test_too_many_rows(self):
        for kind, source, most in (
            ("fills", "userFills", 2000),
            ("orders", "frontendOpenOrders", 5000),
        ):
            client, _ = hyper(**{source: [{}] * most})
            view = outcome(hyperliquid.rows, client, ADDRESS, kind, None)
            self.assertEqual(len(view["rows"]), 50, kind)
            client = HyperliquidClient(hyper(**{source: [{}] * (most + 1)})[1])
            client = self.timed(client, "budget")
            self.assertEqual(
                outcome(hyperliquid.rows, client, ADDRESS, kind, None), RuntimeError, kind
            )
            # Only the call is charged, not the rows.
            self.assertEqual(client.budget.credit, 180, kind)
            self.assertEqual(len(client.pages.saved), 0)

    def test_too_many_positions(self):
        for size, wanted in ((2000, 2000), (2001, None)):
            many = dict(assetPositions=state()["assetPositions"] * size)
            client, _ = hyper(clearinghouseState=many)
            view = outcome(hyperliquid.rows, client, ADDRESS, "positions", None)
            whole = outcome(hyperliquid.overview, client, ADDRESS)
            if wanted is None:
                self.assertEqual(view, RuntimeError)
                self.assertEqual(list(whole["errors"]), ["positions"])
            else:
                self.assertEqual(len(view["rows"]), wanted)
                self.assertEqual(whole["errors"], {})

    def test_long_wait_ends_at_once(self):
        budget = Budget(1, 10, self.clock, self.clock.sleep)
        deadline(self, 5)
        budget.spend(10)
        self.assertEqual(self.clock.slept, [])
        self.assertEqual(outcome(budget.spend, 6), Full)
        self.assertIsNone(outcome(budget.spend, 4))
        self.assertEqual(self.clock.slept, [4])

    def test_solana_spacing(self):
        client = self.timed(SolanaClient(solana()[1]), "reads", "others")
        for _ in range(3):
            client.call("getTransaction", name("tx0", 64))
        self.assertEqual(self.clock.slept, [2, 2])
        self.clock.slept.clear()
        self.clock.now += 99
        for method in ("getBalance", "getSignaturesForAddress", "getTokenAccountsByOwner"):
            client.call(method, WALLET, dict(programId=None))
        self.assertEqual(self.clock.slept, [0.5, 0.5])

    def test_busy_replies(self):
        full = dict(jsonrpc="2.0", id=1, error=dict(code=429, message="secret"))
        for answer in (reply("secret", 429), reply(full), reply(full, 429)):
            client, wire = solana(getBalance=answer)
            self.assertEqual(outcome(client.call, "getBalance", WALLET), Busy)
            self.assertEqual(outcome(pumpfun.overview, client, WALLET), Busy)
            # No second try.
            self.assertEqual(wire.kinds(), ["getBalance"] * 2)
        client, wire = hyper(clearinghouseState=reply("secret", 429))
        self.assertEqual(outcome(hyperliquid.overview, client, ADDRESS), Busy)
        self.assertEqual(wire.kinds(), ["portfolio", "clearinghouseState"])


class HyperliquidShapes(unittest.TestCase):
    def view(self, **answers):
        self.client, self.wire = hyper(**answers)
        view = outcome(hyperliquid.overview, self.client, ADDRESS)
        self.assertIsInstance(view, dict)
        json.dumps(view, allow_nan=False)
        return view

    def rows(self, kind, cursor=None, exchange=None, **answers):
        if answers or not hasattr(self, "client"):
            self.client, self.wire = hyper(**answers)
        return outcome(hyperliquid.rows, self.client, ADDRESS, kind, cursor, exchange)

    def test_overview(self):
        self.assertEqual(
            self.view(),
            dict(
                site="hyperliquid",
                address=ADDRESS,
                value=812.837497,
                periods=dict(
                    day=dict(pnl=-1.25, volume=10.5, since=5000),
                    week=dict(pnl=2.5, volume=20.5, since=4000),
                    month=dict(pnl=3.5, volume=30.5, since=3000),
                    all=dict(pnl=-19.099103, volume=40.5, since=1000),
                ),
                series=dict(
                    day=dict(points=[(5000, 0.0), (9000, -1.25)], skipped=0),
                    week=dict(points=[(4000, 0.0), (9000, 2.5)], skipped=0),
                    month=dict(points=[(3000, 0.0), (9000, 3.5)], skipped=0),
                    all=dict(points=[(1000, 0.0), (9000, -19.099103)], skipped=1),
                ),
                positions=[
                    dict(
                        coin="BTC",
                        side="long",
                        size=0.02025,
                        entry=49381.0,
                        value=999.945,
                        unrealized=-0.02025,
                        leverage=10.0,
                        liquidation=45068.6533770902,
                        funding=1.5,
                    )
                ],
                balances=[dict(coin="USDC", total=1195.920897, hold=185.492311)],
                mode="unifiedAccount",
                positions_exchange="default",
                errors={},
            ),
        )

    def test_unknown_values(self):
        for bad in (None, "", "N/A", True, [1], {}, "NaN", "Infinity"):
            with self.subTest(bad=bad):
                empty = dict(accountValueHistory=[[1000, bad]], pnlHistory=[[1000, bad]])
                broken = dict.fromkeys(
                    ("szi", "entryPx", "positionValue", "liquidationPx"), bad
                )
                broken |= dict(unrealizedPnl=bad, cumFunding=dict(sinceOpen=bad))
                broken |= dict(leverage=dict(value=bad))
                view = self.view(
                    portfolio=[[p, dict(empty, vlm=bad)] for p in ("day", "week", "allTime")],
                    clearinghouseState=state(**broken),
                    spotClearinghouseState=dict(balances=[dict(coin="A", total=bad, hold=bad)]),
                    userAbstraction=bad,
                )
                self.assertEqual(list(view["errors"]), ["mode"])
                self.assertIsNone(view["value"])
                unknown = dict(pnl=None, volume=None, since=1)
                self.assertEqual(view["periods"]["day"], unknown)
                self.assertEqual(view["periods"]["month"], dict(unknown, since=None))
                nothing = dict(points=[], skipped=1)
                empty = dict(nothing, skipped=0)
                self.assertEqual(
                    view["series"], dict(day=nothing, week=nothing, month=empty, all=nothing)
                )
                self.assertEqual(
                    view["positions"],
                    [dict(dict.fromkeys(view["positions"][0]), coin="BTC")],
                )
                self.assertEqual(view["balances"], [dict(coin="A", total=None, hold=None)])
                self.assertIsNone(view["mode"])

    def test_period_series(self):
        """Every period draws its own combined history, and ends at its own figure."""
        names = dict(day="day", week="week", month="month", all="allTime")
        found = []
        for i, name in enumerate(names.values()):
            points = [[1000, "0"], [2000, None], [3000, str(i)], [4000, str(i + 0.5)]]
            found.append([name, dict(pnlHistory=points)])
            found.append(["perp" + name[0].upper() + name[1:], dict(pnlHistory=[[1, "9"]])])
        view = self.view(portfolio=found)
        for i, name in enumerate(names):
            wanted = dict(points=[(1, 0.0), (3, float(i)), (4, i + 0.5)], skipped=1)
            self.assertEqual(view["series"][name], wanted)
            self.assertEqual(view["periods"][name]["pnl"], i + 0.5)
        found[0][1]["pnlHistory"] = [[1000, "0"], [2000, "5"], [3000, "?"]]
        view = self.view(portfolio=found)
        self.assertIsNone(view["periods"]["day"]["pnl"])
        self.assertEqual(view["series"]["day"], dict(points=[], skipped=3))
        for size, errors in ((2000, []), (2001, ["portfolio"])):
            found[2][1]["pnlHistory"] = [[i, "1"] for i in range(size)]
            self.assertEqual(list(self.view(portfolio=found)["errors"]), errors)

    def test_undated_point(self):
        points = [[None, "5"], [2000, "7"]]
        part = dict(accountValueHistory=points, pnlHistory=points, vlm="1")
        view = self.view(portfolio=[["day", part], ["allTime", part]])
        # The point without a date could be the newest.
        self.assertIsNone(view["value"])
        self.assertEqual(view["periods"]["day"], dict(pnl=None, volume=1.0, since=None))
        # Without the figure of the period, a chart would end at some other one.
        self.assertEqual(view["series"]["day"], dict(points=[], skipped=2))

    def test_history_order(self):
        points = [[3000, "1"], [2000, "50"], [2000, "-10"]]
        part = dict(accountValueHistory=points, pnlHistory=points, vlm="1")
        view = self.view(portfolio=[["day", part], ["allTime", part]])
        self.assertEqual(view["series"]["all"]["points"], [(2, 50.0), (2, -10.0), (3, 1.0)])
        self.assertEqual((view["value"], view["periods"]["day"]["pnl"]), (1.0, 1.0))
        self.assertEqual(view["periods"]["day"]["since"], 2)

    def test_short_position(self):
        received = dict(allTime="16", sinceOpen="-0.132418", sinceChange="1")
        short = state(szi="-2.5", cumFunding=received, liquidationPx=None)
        [row] = self.view(clearinghouseState=short)["positions"]
        self.assertEqual((row["side"], row["size"]), ("short", 2.5))
        self.assertEqual((row["funding"], row["liquidation"]), (-0.132418, None))

    def test_partial_failure(self):
        parts = dict(
            portfolio="portfolio",
            positions="clearinghouseState",
            balances="spotClearinghouseState",
            mode="userAbstraction",
        )
        message = "Hyperliquid did not return this part."
        whole = self.view()
        for part, kind in parts.items():
            for broken in (reply("secret", 500), OSError("secret"), Response(200, b"<x>", {})):
                view = self.view(**{kind: broken})
                self.assertEqual(view["errors"], {part: message})
                if part == "portfolio":
                    self.assertEqual((view["value"], view["series"]), (None, None))
                    unknown = dict(pnl=None, volume=None, since=None)
                    names = ("day", "week", "month", "all")
                    self.assertEqual(view["periods"], dict.fromkeys(names, unknown))
                    self.assertEqual(view["positions"], whole["positions"])
                else:
                    self.assertIsNone(view[part])
                    self.assertEqual(view["value"], whole["value"])
        for shape in ([1], dict(assetPositions=None), dict(assetPositions=[1])):
            view = self.view(clearinghouseState=shape)
            self.assertEqual((list(view["errors"]), view["positions"]), (["positions"], None))
        self.assertEqual(self.view(userAbstraction="new")["errors"], {"mode": message})
        # A portfolio without a single figure is a missing part.
        for shape in ([], {}, [["day", {}]], [["perpDay", dict(vlm="1")]]):
            self.assertEqual(self.view(portfolio=shape)["errors"], {"portfolio": message})
        for nothing in (OSError("secret"), Response(200, b"null", {})):
            client, _ = hyper(**dict.fromkeys(parts.values(), nothing))
            self.assertEqual(outcome(hyperliquid.overview, client, ADDRESS), RuntimeError)
        for error in (TimeoutError("late"), Offline("offline")):
            client, _ = hyper(userAbstraction=error)
            self.assertEqual(outcome(hyperliquid.overview, client, ADDRESS), type(error))

    def test_fills(self):
        view = self.rows("fills", userFills=[fill(9999, closedPnl="-3.5", side="A")])
        self.assertEqual(
            view,
            dict(
                rows=[
                    dict(
                        time=9,
                        coin="BTC",
                        side="sell",
                        direction="Open Long",
                        price=49381.0,
                        size=0.00896,
                        closed_pnl=-3.5,
                        fee=0.575189,
                        fee_token="USDC",
                    )
                ],
                next=None,
                capped=False,
            ),
        )
        # Newest first, and rows of one moment stay in the order they came in.
        found = [fill(1000, coin="a"), fill(9000, coin="b"), fill(9000, coin="c")]
        view = self.rows("fills", userFills=found)
        self.assertEqual([row["coin"] for row in view["rows"]], ["b", "c", "a"])
        view = self.rows("fills", userFills=[dict(time=None)])
        self.assertEqual(set(view["rows"][0].values()), {None})
        for broken in ({}, None, [1], "x"):
            self.assertEqual(self.rows("fills", userFills=broken), RuntimeError)
        # They cover every exchange, so one cannot be chosen.
        for exchange in ("xyz", "default", "abc"):
            self.rows("fills", userFills=[])
            self.assertEqual(self.rows("fills", None, exchange), ValueError)
            self.assertEqual(self.rows("fills", "guess.50", exchange), ValueError)
            self.assertEqual(len(self.wire.sent), 1)

    def test_fill_pages(self):
        found = [fill(i * 1000) for i in range(2000, 0, -1)]
        view = self.rows("fills", userFills=found)
        self.assertTrue(view["capped"])
        times, cursors = [], []
        for _ in range(41):
            self.assertLessEqual(len(view["rows"]), 50)
            times += [row["time"] for row in view["rows"]]
            if view["next"] is None:
                break
            cursors.append(view["next"])
            self.assertNotIn(ADDRESS, view["next"])
            view = self.rows("fills", view["next"])
            self.assertTrue(view["capped"])
        self.assertEqual(times, list(range(2000, 0, -1)))
        self.assertEqual(len(self.wire.sent), 1)
        # The same page can be asked for again after a lost reply.
        self.assertEqual(self.rows("fills", cursors[0])["rows"][0]["time"], 1950)
        view = self.rows("fills", userFills=found[1:])
        self.assertFalse(view["capped"])

    def test_cursors(self):
        now = Clock()
        client, wire = hyper(userFills=[fill(i) for i in range(120)])
        client.pages.clock = now

        def ask(cursor, address=ADDRESS, kind="fills"):
            return outcome(hyperliquid.rows, client, address, kind, cursor)

        cursor = ask(None)["next"]
        token = cursor.partition(".")[0]
        self.assertGreater(len(token), 40)
        other = "0x" + "0" * 39 + "c"
        self.assertEqual(ask(cursor, other), CursorRefused)
        self.assertEqual(ask(cursor, kind="orders"), CursorRefused)
        for bad in ("guess", "guess.50", token, token + ".150", token + ".-50", token + ".7"):
            self.assertEqual(ask(bad), CursorRefused, bad)
        now.now = 599
        self.assertEqual(len(ask(cursor)["rows"]), 50)
        now.now = 600
        self.assertEqual(ask(cursor), CursorRefused)
        # At most eight lists are kept.
        kept = [ask(None)["next"] for _ in range(9)]
        self.assertEqual(len(client.pages.saved), 8)
        self.assertEqual(ask(kept[0]), CursorRefused)
        self.assertIsInstance(ask(kept[1]), dict)
        self.assertEqual(len(wire.sent), 10)
        # A list that fits on one page takes no place.
        for size in (0, 1, 50):
            wire.answers["frontendOpenOrders"] = [order(i) for i in range(size)]
            view = ask(None, kind="orders")
            self.assertEqual((len(view["rows"]), view["next"]), (size, None))
        self.assertIsInstance(ask(kept[1]), dict)
        wire.answers["frontendOpenOrders"] = [order(i) for i in range(51)]
        self.assertEqual(len(ask(ask(None, kind="orders")["next"], kind="orders")["rows"]), 1)

    def test_orders(self):
        plain = order(2000, isTrigger=False, triggerPx="0.0", side="B", reduceOnly=None)
        view = self.rows("orders", frontendOpenOrders=[plain, order(9000)])
        first = dict(
            time=9,
            coin="ONDO",
            side="sell",
            type="Take Profit Market",
            price=0.2123,
            size=6147.0,
            trigger=0.23589,
            reduce_only=True,
        )
        second = dict(first, time=2, side="buy", trigger=None, reduce_only=None)
        self.assertEqual(view, dict(rows=[first, second], next=None, exchange="default"))
        self.assertEqual(self.wire.kinds(), ["frontendOpenOrders"])

    def test_orders_of_other_exchanges(self):
        many = [order(i) for i in range(51)]
        view = self.rows("orders", None, "xyz", frontendOpenOrders=many)
        self.assertEqual((view["exchange"], len(view["rows"])), ("xyz", 50))
        sent = dict(type="frontendOpenOrders", user=ADDRESS, dex="xyz")
        self.assertEqual(self.wire.sent, [(INFO, dict(type="perpDexs")), (INFO, sent)])
        later = self.rows("orders", view["next"], "xyz")
        self.assertEqual((later["exchange"], len(later["rows"])), ("xyz", 1))
        # One exchange's cursor is not used for another.
        for other in (None, "default", "flx"):
            self.assertEqual(self.rows("orders", view["next"], other), CursorRefused)
        self.assertEqual(self.rows("orders", None, "abc"), ValueError)
        self.assertEqual(len(self.wire.sent), 2)
        self.rows("orders", None, "default")
        del sent["dex"]
        self.assertEqual(self.wire.sent[2:], [(INFO, sent)])

    def test_other_exchanges(self):
        view = self.rows("positions")
        names = ["xyz", "flx"]
        self.assertEqual([row["coin"] for row in view.pop("rows")], ["BTC"])
        self.assertEqual(view, dict(next=None, exchange="default", exchanges=names))
        self.assertEqual(self.rows("positions", None, "default")["exchange"], "default")
        self.wire.sent.clear()
        self.client.listed = (), 0
        view = self.rows("positions", None, "xyz")
        self.assertEqual(view["rows"][0]["coin"], "xyz")
        self.assertEqual((view["exchange"], view["exchanges"]), ("xyz", names))
        self.assertEqual(self.wire.kinds(), ["perpDexs", "clearinghouseState"])
        # A name that is not listed is never sent on.
        self.assertEqual(self.rows("positions", None, "abc"), ValueError)
        self.assertEqual(len(self.wire.sent), 2)
        now = Clock()
        self.client.clock, self.client.listed = now, (names, 3600)
        # The list is asked for once an hour, not less and not more.
        for when, lists in ((3599, 1), (3600, 2), (7199, 2), (7200, 3)):
            now.now = when
            self.rows("positions")
            self.assertEqual(self.wire.kinds().count("perpDexs"), lists, when)
        self.assertEqual(
            self.rows("positions", None, "xyz", clearinghouseState=None), RuntimeError
        )
        named = dict(name="xyz")
        for broken in ([], {}, "", None, [named], [named, None], [None, 1], dict(a=1)):
            view = self.rows("positions", None, "xyz", perpDexs=broken)
            self.assertEqual(view, RuntimeError, broken)
            # A bad list is not kept.
            self.wire.answers["perpDexs"] = [None, named]
            self.assertEqual(self.rows("positions")["exchanges"], ["xyz"])
        self.assertEqual(self.rows("positions", perpDexs=[None])["exchanges"], [])
        # The default exchange's rows do not wait for the list.
        for broken in (
            [],
            Response(500, b"secret", {}),
            Response(429, b"secret", {}),
            OSError("secret"),
            TimeoutError("late"),
        ):
            view = self.rows("positions", perpDexs=broken)
            self.assertIsInstance(view, dict, broken)
            self.assertEqual((len(view["rows"]), view["exchange"]), (1, "default"))
            self.assertIsNone(view["exchanges"])
        view = self.rows("positions", clearinghouseState=OSError("secret"))
        self.assertEqual(view, RuntimeError)
        # The fixed name stands for the first exchange only.
        listed = [None, dict(name="default"), named, dict(name="")]
        self.assertEqual(self.rows("positions", perpDexs=listed)["exchanges"], ["xyz"])

    def test_addresses(self):
        client, wire = hyper()
        typed = "0x" + "0" * 39 + "A"
        view = outcome(hyperliquid.overview, client, typed)
        self.assertEqual(view["address"], ADDRESS)
        self.assertEqual({body["user"] for _, body in wire.sent}, {ADDRESS})
        wire.sent.clear()
        for bad in ("", None, "0x1", WALLET, ADDRESS + "0"):
            self.assertEqual(outcome(hyperliquid.overview, client, bad), ValueError)
            self.assertEqual(outcome(hyperliquid.rows, client, bad, "fills", None), ValueError)
        for kind in (None, "open", "trades"):
            self.assertEqual(outcome(hyperliquid.rows, client, ADDRESS, kind, None), ValueError)
        self.assertEqual(wire.sent, [])


# --- Pump.fun. The events are written out by hand, field by field in published order.


def u64(*values):
    return b"".join(value.to_bytes(8, "little") for value in values)


def tag(program, kind):
    text = {"curve": "bddb7fd34ee661ee", "buy": "67f4521f2cf57777", "sell": "3e2f370aa503dc2a"}
    return bytes.fromhex("e445a52e51cb9a1d" + text[kind])


def curve_event(user=WALLET, buy=1, quote=NATIVE, text=b"buy", holders=0, **fields):
    f = dict(cashback=0, holder=0, transfer=0, block=0, fee=2_155_904, creator=680_812)
    f |= fields
    raw = decode(COIN) + u64(226_937_215, 3_525_827_347_420) + bytes([buy]) + decode(user)
    raw += u64(1_798_212_482, 11, 12, 13, 14) + decode(OTHER) + u64(95, f["fee"])
    raw += decode(OTHER) + u64(30, f["creator"]) + b"\0" + u64(21, 22, 23, 24)
    raw += len(text).to_bytes(4, "little") + text + b"\1" + u64(31, f["cashback"], 32, 33)
    raw += holders.to_bytes(4, "little") + (decode(OTHER) + b"\1\2") * holders
    raw += decode(quote) + u64(226_937_215, 41, 42, 43, f["holder"], 44)
    return tag(CURVE, "curve") + raw + u64(f["transfer"], f["block"])


def swap_event(kind="buy", user=WALLET, quote=25_000_000, trader=24_691_356, fees=None):
    lp, protocol, creator = fees or (4_939, 229_630, 74_075)
    raw = u64(1_798_212_312, 74_465_500_384, 1, 0, 2, 233_288_627_491_118, 59_961_999_519)
    raw += u64(quote, 2, lp, 93, protocol, 24_696_295, trader)
    raw += b"".join(map(decode, (POOL, user, name("base account"), name("quote account"))))
    raw += decode(NATIVE) * 2 + decode(OTHER) + u64(30, creator)
    return tag(AMM, kind) + raw + bytes(120)


def rest_event(user=WALLET, amount=50_000_000, after=130_000_000, **fields):
    f = dict(fee=475_000, creator=150_000, quote=NATIVE) | fields
    raw = b"".join(map(decode, (user, COIN, OTHER, f["quote"]))) + u64(1_798_212_482)
    raw += u64(16_000_000, amount, 95, f["fee"], 30, f["creator"], 237_500)
    raw += u64(206_900_000, 80_000_000, 190_900_000, after, 0)
    return bytes.fromhex("e445a52e51cb9a1d" + "6fb06d8b316cd5fb") + raw


def cursor(signature, wallet=WALLET):
    return signature + "." + hashlib.sha256(wallet.encode()).hexdigest()[:16]


BUY = bytes.fromhex("b817ee6167c5d33d")
HOP = bytes.fromhex("2b644913e9f66f94")


def call(program, raw, height=2, accounts=()):
    row = dict(programId=program, data=encode(raw), accounts=list(accounts))
    return dict(row, stackHeight=height) if height > 1 else row


def held(index, mint, amount, decimals, owner=OTHER):
    count = dict(amount=str(amount), decimals=decimals, uiAmount=1.5, uiAmountString="1.5")
    return dict(accountIndex=index, mint=mint, owner=owner, uiTokenAmount=count)


def transaction(*inner, outer=None, err=None, before=(), after=None, keys=()):
    outer = outer or call(CURVE, BUY, 1)
    after = [held(1, COIN, 5, 6), held(2, USD, 5, 2)] if after is None else after
    return dict(
        blockTime=1,
        version=0,
        slot=1,
        meta=dict(
            err=err,
            fee=5000,
            innerInstructions=[dict(index=0, instructions=list(inner))],
            # Any program can print a log line, so none is read.
            logMessages=["Program data: made up"],
            preTokenBalances=list(before),
            postTokenBalances=list(after),
        ),
        transaction=dict(
            message=dict(accountKeys=[dict(pubkey=k) for k in keys], instructions=[outer])
        ),
    )


def account(mint, amount, decimals=6, owner=WALLET):
    info = dict(mint=mint, owner=owner, state="initialized")
    info["tokenAmount"] = dict(amount=amount, decimals=decimals, uiAmount=1.0)
    data = dict(program="spl-token", parsed=dict(info=info, type="account"))
    return dict(pubkey=OTHER, account=dict(lamports=1, data=data))


def listed(*errors):
    return [
        dict(signature=name(f"tx{i}", 64), err=err, blockTime=1, slot=1)
        for i, err in enumerate(errors)
    ]


def solana(**answers):
    wire = Wire(
        **dict(
            dict(
                getBalance=dict(context={}, value=40_283_326_853),
                getTokenAccountsByOwner=lambda body: dict(
                    value=[account(COIN, "8558614656412")]
                    if body["params"][1]["programId"] == pumpfun.TOKEN_PROGRAMS[1]
                    else []
                ),
                getSignaturesForAddress=listed(None),
                getTransaction=transaction(call(CURVE, curve_event())),
            ),
            **answers,
        )
    )
    return SolanaClient(wire, loose(), loose()), wire


class PumpShapes(unittest.TestCase):
    def view(self, **answers):
        client, self.wire = solana(**answers)
        view = outcome(pumpfun.overview, client, WALLET)
        self.assertIsInstance(view, dict)
        return view

    def rows(self, cursor=None, kind="trades", **answers):
        client, self.wire = solana(**answers)
        return outcome(pumpfun.rows, client, WALLET, kind, cursor)

    def trade(self, *inner, **fields):
        view = self.rows(getTransaction=transaction(*inner, **fields))
        self.assertEqual((view["read"], view["unread"], view["failed"]), (1, 0, 0))
        self.assertLessEqual(len(view["rows"]), 1)
        return view["rows"][0] if view["rows"] else None

    def test_overview(self):
        self.assertEqual(
            self.view(),
            dict(
                site="pumpfun",
                address=WALLET,
                sol="40.283326853",
                tokens=[dict(mint=COIN, amount="8558614.656412", decimals=6)],
                tokens_total=1,
                errors={},
            ),
        )

    def test_exact_amounts(self):
        for units, decimals, text in (
            (1, 9, "0.000000001"),
            (100, 0, "100"),
            (100, 2, "1"),
            (18_446_744_073_709_551_615, 9, "18446744073.709551615"),
            (0, 9, "0"),
        ):
            self.assertEqual(pumpfun.scaled(units, decimals), text)
            self.assertEqual(Decimal(text).scaleb(decimals), units)
        self.assertIsNone(pumpfun.scaled(None, 9))
        self.assertIsNone(pumpfun.scaled(5, None))

    def test_tokens(self):
        coins = [name(f"coin{i:03}") for i in range(201)]
        found = [account(coin, "15", 1) for coin in coins]
        found += [account(name("empty"), "0"), account(coins[0], "7", 1)]
        view = self.view(getTokenAccountsByOwner=lambda body: self.half(body, found))
        self.assertEqual((len(view["tokens"]), view["tokens_total"]), (200, 201))
        amounts = {row["mint"]: row["amount"] for row in view["tokens"]}
        # Two accounts of one coin are one holding.
        self.assertEqual((amounts[coins[0]], amounts[coins[1]]), ("2.2", "1.5"))
        self.assertNotIn(name("empty"), amounts)

    @staticmethod
    def half(body, found):
        first = body["params"][1]["programId"] == pumpfun.TOKEN_PROGRAMS[0]
        return dict(value=found if first else [])

    def test_partial_failure(self):
        message = "The Solana node used for Pump.fun did not return this part."
        for broken in (
            reply("secret", 500),
            OSError("secret"),
            dict(value=-1),
            dict(value="5"),
        ):
            view = self.view(getBalance=broken)
            self.assertEqual((view["sol"], view["errors"]), (None, dict(sol=message)))
            self.assertEqual(view["tokens_total"], 1)
        for row in (
            account(COIN, "-5"),
            account(COIN, 5),
            account(COIN, "5", 256),
            account(COIN, "5", True),
            account(COIN, "5", owner=OTHER),
            account("short", "5"),
            {},
        ):
            view = self.view(getTokenAccountsByOwner=dict(value=[row]))
            self.assertEqual((view["tokens"], view["tokens_total"]), (None, None))
            self.assertEqual((view["sol"], list(view["errors"])), ("40.283326853", ["tokens"]))
        mixed = [account(COIN, "5", 6), account(COIN, "5", 7)]
        self.assertIsNone(self.view(getTokenAccountsByOwner=dict(value=mixed))["tokens"])
        client, _ = solana(getBalance=OSError(), getTokenAccountsByOwner=OSError())
        self.assertEqual(outcome(pumpfun.overview, client, WALLET), RuntimeError)

    def test_no_profit_anywhere(self):
        text = json.dumps([self.view(), self.rows()])
        for word in ("pnl", "profit", "value", "rank"):
            self.assertNotIn(word, text)

    def test_curve(self):
        want = dict(
            time=1_798_212_482,
            program="curve",
            side="buy",
            coin_mint=COIN,
            coin_amount="3525827.34742",
            quote_mint=NATIVE,
            quote_amount="0.226937215",
            # The protocol's fee and the creator's fee.
            fee="0.002836716",
            fee_mint=NATIVE,
            pump_coin=True,
            signature=name("tx0", 64),
        )
        self.assertEqual(self.trade(call(CURVE, curve_event())), want)
        self.assertEqual(self.trade(call(CURVE, curve_event(buy=0)))["side"], "sell")
        # Longer events, texts and lists move the fields behind them.
        for raw in (
            curve_event() + b"new fields",
            curve_event(text=b"buy_exact_quote_in"),
            curve_event(holders=3),
            curve_event(holder=680_812, block=1_466_992),
        ):
            self.assertEqual(self.trade(call(CURVE, raw)), want)
        # Another quote coin keeps its own name and decimals.
        row = self.trade(call(CURVE, curve_event(quote=USD)))
        self.assertEqual((row["quote_mint"], row["quote_amount"]), (USD, "2269372.15"))
        self.assertEqual((row["fee"], row["fee_mint"]), ("28367.16", USD))
        for extra in ("cashback", "transfer"):
            row = self.trade(call(CURVE, curve_event(**{extra: 1})))
            self.assertEqual((row["fee"], row["quote_amount"]), (None, "0.226937215"))
        row = self.trade(call(CURVE, curve_event()), after=[])
        self.assertEqual((row["coin_amount"], row["quote_amount"]), (None, "0.226937215"))
        mixed = [held(1, COIN, 5, 6), held(2, COIN, 5, 7)]
        self.assertIsNone(self.trade(call(CURVE, curve_event()), after=mixed)["coin_amount"])

    def test_completing_buy(self):
        def two(**fields):
            inner = call(CURVE, curve_event()), call(CURVE, rest_event(**fields))
            view = self.rows(getTransaction=transaction(*inner))
            self.assertEqual((view["read"], view["unread"]), (1, 0))
            self.assertEqual(len(view["rows"]), 1 if fields.get("user") else 2)
            return view["rows"]

        first, rest = two()
        self.assertEqual(first, self.trade(call(CURVE, curve_event())))
        want = dict(
            time=1_798_212_482,
            program="curve",
            side="buy",
            coin_mint=COIN,
            coin_amount="16",
            quote_mint=NATIVE,
            quote_amount="0.05",
            # The buyback part is already in the protocol's fee.
            fee="0.000625",
            fee_mint=NATIVE,
            pump_coin=True,
            signature=name("tx0", 64),
        )
        self.assertEqual(rest, want)
        rest = two(quote=USD)[1]
        self.assertEqual((rest["quote_amount"], rest["fee"]), ("500000", "6250"))
        self.assertEqual(rest["fee_mint"], USD)
        two(user=OTHER)
        # If the pool did not keep exactly this amount, it may contain the fees.
        rest = two(after=130_000_001)[1]
        self.assertEqual((rest["quote_amount"], rest["fee"]), (None, None))
        self.assertEqual(rest["coin_amount"], "16")
        whole = rest_event()
        for size in range(16 + 64, len(whole)):
            row = self.trade(call(CURVE, whole[:size]))
            wrong = {k: v for k, v in row.items() if v not in (None, want[k])}
            self.assertEqual(wrong, {}, size)

    def test_short_event(self):
        whole = curve_event()
        full = self.trade(call(CURVE, whole))
        start = 16 + 32 + 16 + 1
        for size in range(start, len(whole)):
            view = self.rows(getTransaction=transaction(call(CURVE, whole[:size])))
            if size < start + 32:
                # It does not say whose trade it is.
                self.assertEqual((view["rows"], view["unread"]), ([], 1), size)
                continue
            self.assertEqual(view["read"], 1, size)
            [row] = view["rows"]
            wrong = {k: v for k, v in row.items() if v not in (None, full[k])}
            self.assertEqual(wrong, {}, size)
            self.assertIsNone(row["fee"] if size < len(whole) - 8 else None, size)

    def test_swap(self):
        accounts = [POOL, WALLET, OTHER, COIN, WRAPPED, OTHER, OTHER]
        outer = call(AMM, BUY + bytes(16), 1, accounts)
        want = dict(
            time=1_798_212_312,
            program="amm",
            side="buy",
            coin_mint=COIN,
            coin_amount="74465.500384",
            quote_mint=WRAPPED,
            quote_amount="0.024691356",
            fee="0.000308644",
            fee_mint=WRAPPED,
            pump_coin=False,
            signature=name("tx0", 64),
        )
        self.assertEqual(self.trade(call(AMM, swap_event()), outer=outer), want)
        # The other buys give the two amounts the other way round.
        turned = swap_event(quote=24_691_356, trader=25_000_000)
        self.assertEqual(self.trade(call(AMM, turned), outer=outer), want)
        sold = swap_event("sell", quote=25_000_000, trader=24_691_356)
        row = self.trade(call(AMM, sold), outer=outer)
        self.assertEqual((row["side"], row["quote_amount"]), ("sell", "0.025"))
        self.assertEqual(row["fee"], "0.000308644")
        # Amounts and fees that do not agree are unknown.
        odd = swap_event(fees=(4_939, 229_630, 74_076))
        row = self.trade(call(AMM, odd), outer=outer)
        self.assertEqual((row["quote_amount"], row["fee"]), (None, None))
        self.assertEqual(row["coin_amount"], "74465.500384")
        row = self.trade(call(AMM, swap_event()[:300]), outer=outer)
        self.assertEqual(
            (row["quote_amount"], row["fee"], row["coin_mint"]), (None, None, COIN)
        )

    def test_every_swap_call_names_its_coins(self):
        accounts = [POOL, WALLET, OTHER, COIN, WRAPPED]
        for call_name in (
            "66063d1201daebea",
            "c62e1552b4d9e870",
            "c2ab1c46684d5b2f",
            "b817ee6167c5d33d",
            "33e685a4017f83ad",
            "5df6823ce7e940b2",
        ):
            outer = call(AMM, bytes.fromhex(call_name) + bytes(16), 1, accounts)
            row = self.trade(call(AMM, swap_event()), outer=outer)
            self.assertEqual((row["coin_mint"], row["quote_mint"]), (COIN, WRAPPED), call_name)

    def test_swap_with_sol_as_the_base(self):
        """The event says which way SOL went. The row says which way the coin went."""
        accounts = [POOL, WALLET, OTHER, WRAPPED, COIN]
        outer = call(AMM, BUY + bytes(16), 1, accounts)
        turned = dict(quote=24_691_356, trader=25_000_000)
        # The wallet paid the larger amount or received the smaller one, wherever it stands.
        for kind, side, amount, given in (
            ("buy", "sell", "25", {}),
            ("buy", "sell", "25", turned),
            ("sell", "buy", "24.691356", {}),
            ("sell", "buy", "24.691356", turned),
        ):
            row = self.trade(call(AMM, swap_event(kind, **given)), outer=outer)
            want = dict(
                time=1_798_212_312,
                program="amm",
                side=side,
                coin_mint=COIN,
                coin_amount=amount,
                quote_mint=WRAPPED,
                quote_amount="74.465500384",
                # The pool still takes its fee in the coin.
                fee="0.308644",
                fee_mint=COIN,
                pump_coin=False,
                signature=name("tx0", 64),
            )
            self.assertEqual(row, want)
        odd = swap_event(fees=(4_939, 229_630, 74_076))
        row = self.trade(call(AMM, odd), outer=outer)
        self.assertEqual((row["coin_amount"], row["fee"]), (None, None))
        self.assertEqual((row["side"], row["quote_amount"]), ("sell", "74.465500384"))
        outer = call(AMM, BUY + bytes(16), 1, [POOL, WALLET, OTHER, WRAPPED, WRAPPED])
        self.assertEqual(self.trade(call(AMM, swap_event()), outer=outer)["side"], "buy")

    def test_swap_without_named_coins(self):
        outer = call(AMM, HOP + bytes(16), 1, [WALLET, OTHER, OTHER, name("a"), name("b")])
        before = [
            held(0, COIN, 233_288_627_491_118, 6, POOL),
            held(1, WRAPPED, 59_961_999_519, 9, POOL),
            held(2, USD, 59_961_999_519, 2, OTHER),
        ]
        keys = [OTHER, OTHER, OTHER, name("base account"), name("quote account")]
        event = call(AMM, swap_event())

        def coins(**fields):
            row = self.trade(event, outer=outer, keys=keys, after=[], **fields)
            return row["coin_mint"], row["quote_mint"], row["coin_amount"]

        self.assertEqual(coins(before=before), (COIN, WRAPPED, "74465.500384"))
        self.assertEqual(coins(before=before[1:]), (None, WRAPPED, None))
        self.assertEqual(coins(before=[]), (None, None, None))
        # The trader's own accounts come first.
        own = [held(3, USD, 1, 2), held(4, COIN, 1, 6)]
        self.assertEqual(coins(before=before + own)[:2], (USD, COIN))
        two = [*before, held(2, USD, 233_288_627_491_118, 2, POOL)]
        self.assertIsNone(coins(before=two)[0])

    def test_only_the_programs_own_events(self):
        event = curve_event()
        wallet_call = call(OTHER, b"x", 2)
        deep = call(CURVE, event, 3)
        self.assertIsNotNone(self.trade(call(CURVE, BUY), deep, outer=call(OTHER, b"x", 1)))
        for label, inner, outer in (
            ("another caller", [call(CURVE, event)], call(OTHER, b"x", 1)),
            ("another program", [call(OTHER, event)], None),
            ("a caller below it", [wallet_call, deep], None),
            ("a sibling", [call(CURVE, BUY), call(CURVE, event)], call(OTHER, b"x", 1)),
            ("the other program's event", [call(CURVE, swap_event())], None),
            ("another event", [call(CURVE, event[:8] + bytes(8) + event[16:])], None),
            ("no event call", [call(CURVE, bytes(8) + event[8:])], None),
            ("another wallet", [call(CURVE, curve_event(OTHER))], None),
        ):
            with self.subTest(label=label):
                self.assertIsNone(self.trade(*inner, outer=outer))

    def test_every_event_counts_once(self):
        inner = [call(CURVE, curve_event()), call(CURVE, curve_event(buy=0))]
        view = self.rows(getTransaction=transaction(*inner, *inner))
        self.assertEqual([r["side"] for r in view["rows"]], ["buy", "sell"] * 2)
        self.assertEqual(view["read"], 1)

    def test_unreadable_transactions(self):
        good = transaction(call(CURVE, curve_event()))
        no_height = call(CURVE, curve_event()) | dict(stackHeight=None)
        broken = [
            None,
            [],
            {},
            dict(good, meta=None),
            dict(good, meta=dict(good["meta"], innerInstructions=None)),
            dict(good, transaction="AAAA"),
            transaction(no_height),
            transaction(call(CURVE, curve_event(), 4)),
            transaction(call(CURVE, curve_event()) | dict(data="0")),
            transaction(call(CURVE, curve_event()) | dict(data="2" * 4001)),
            transaction(call(CURVE, curve_event(buy=2))),
            transaction(*[call(OTHER, b"x")] * 1025),
            transaction(call(CURVE, curve_event()), after=[held(1, COIN, 5, -1)]),
            Response(200, b"<!doctype html>", {}),
            reply(dict(error=dict(code=-32015, message="secret"))),
            reply(dict(error=dict(code=-32009, message="secret"))),
            ReplyTooLarge(5),
        ]
        for answer in broken:
            view = self.rows(getTransaction=answer)
            want = dict(rows=[], read=0, unread=1, failed=0, next=None)
            self.assertEqual(view, want, str(answer)[:200])

    def test_pages(self):
        lists = {}

        def signatures(body):
            before = body["params"][1].get("before")
            lists[before] = body["params"][1]
            names = [row["signature"] for row in found]
            return found[names.index(before) + 1 if before else 0 :][:100]

        def answer(body):
            asked.append(body["params"][0])
            if body["params"][0] == found[4]["signature"]:
                return transaction(err=dict(made="up"))
            return transaction(call(CURVE, curve_event()))

        failed = dict(InstructionError=[0, "x"])
        found = listed(None, failed, None, None, None, None, failed)
        asked = []
        answers = dict(getSignaturesForAddress=signatures, getTransaction=answer)
        first = self.rows(**answers)
        self.assertEqual(
            {k: v for k, v in first.items() if k != "rows"},
            dict(read=3, unread=0, failed=1, next=cursor(found[3]["signature"])),
        )
        self.assertEqual([r["signature"] for r in first["rows"]], asked)
        second = self.rows(first["next"], **answers)
        before = found[3]["signature"]
        self.assertEqual(lists[before], dict(limit=100, before=before))
        self.assertEqual(
            {k: v for k, v in second.items() if k != "rows"},
            dict(read=1, unread=0, failed=2, next=None),
        )
        self.assertEqual(asked, [found[i]["signature"] for i in (0, 2, 3, 4, 5)])
        # A full list of failed transactions is not the end.
        found = listed(*[failed] * 101)
        view = self.rows(**answers)
        self.assertEqual((view["failed"], view["next"]), (100, cursor(found[99]["signature"])))
        self.assertEqual(self.rows(view["next"], **answers)["next"], None)
        found = []
        self.assertEqual(
            self.rows(**answers), dict(rows=[], read=0, unread=0, failed=0, next=None)
        )

    def test_reads_are_kept(self):
        """A stop part way returns what was read. The next page starts at the unread one."""
        good = transaction(call(CURVE, curve_event()))
        codes = (-32004, -32005, -32011, -32014, -32016, -32019, -32603)
        node = [reply(dict(error=dict(code=code, message="secret"))) for code in codes]
        failures = [reply("", 500), reply("", 503), reply("", 403), *node]
        for refusal in (reply("", 429), OSError("secret"), TimeoutError("late"), *failures):
            answers = iter([good, refusal])
            view = self.rows(
                getSignaturesForAddress=listed(None, None, None),
                getTransaction=lambda body: next(answers),
            )
            self.assertEqual(
                (view["read"], view["unread"], view["next"]), (1, 0, cursor(name("tx0", 64)))
            )
        for refusal, error in (
            (reply("", 429), Busy),
            (OSError("secret"), RuntimeError),
            *((failure, RuntimeError) for failure in failures),
            (TimeoutError("late"), TimeoutError),
            (Offline("offline"), Offline),
        ):
            self.assertEqual(self.rows(getTransaction=refusal), error)
        # Too little time for one more spaced read.
        deadline(self, 2.5)
        view = self.rows(getSignaturesForAddress=listed(None, None))
        self.assertEqual((view["read"], view["next"]), (1, cursor(name("tx0", 64))))

    def test_refused_transaction_is_passed(self):
        good = transaction(call(CURVE, curve_event()))
        for refusal in (
            reply(dict(error=dict(code=-32015, message="secret"))),
            reply(dict(error=dict(code=-32009, message="secret"))),
            ReplyTooLarge(5),
        ):
            for order in ([refusal, good, good], [good, refusal, good]):
                answers = iter(order)
                view = self.rows(
                    getSignaturesForAddress=listed(*[None] * 4),
                    getTransaction=lambda body: next(answers),
                )
                self.assertIsInstance(view, dict)
                self.assertEqual(
                    (view["read"], view["unread"], view["next"]),
                    (2, 1, cursor(name("tx2", 64))),
                )

    def test_slow_later_read(self):
        """The first read may use all the time. A later one ends half a second before it."""
        good = transaction(call(CURVE, curve_event()))
        given = []

        def answer(body):
            given.append(self.wire.timeout)
            if len(given) == 1:
                return good
            raise TimeoutError("late")

        deadline(self, 5)
        view = self.rows(getSignaturesForAddress=listed(None, None), getTransaction=answer)
        self.assertEqual((view["read"], view["next"]), (1, cursor(name("tx0", 64))))
        self.assertAlmostEqual(given[0], 5, delta=0.3)
        self.assertAlmostEqual(given[1], 4.5, delta=0.3)
        self.assertGreater(given[0] - given[1], 0.4)
        self.assertGreater(request_deadline.get() - time.monotonic(), 4.5)

    def test_bad_lists(self):
        for broken in (None, {}, [1], [dict(signature="x")], listed(*[None] * 101)):
            self.assertEqual(self.rows(getSignaturesForAddress=broken), RuntimeError)
        for bad in ("x", WALLET, name("tx", 65), "0" * 88, cursor(WALLET)):
            self.assertEqual(self.rows(bad), ValueError)
            self.assertEqual(self.wire.sent, [])
        # A cursor of another wallet would skip trades without a word.
        good = name("tx0", 64)
        for other in (cursor(good, OTHER), good, good + ".", cursor(good) + "0"):
            self.assertEqual(self.rows(other), CursorRefused, other)
            self.assertEqual(self.wire.sent, [])
        self.assertIsInstance(self.rows(cursor(good)), dict)
        self.assertEqual(self.rows(kind="fills"), ValueError)

    def test_addresses(self):
        for text in (WALLET, encode(bytes(31) + b"\1"), encode(b"\xff" * 32)):
            self.assertEqual(outcome(pumpfun.solana_address, text), text)
        for text in (
            "",
            None,
            ADDRESS,
            name("short", 31),
            name("long", 33),
            " " + WALLET,
            WALLET + "\n",
            WALLET.replace(WALLET[5], "0"),
            WALLET.replace(WALLET[5], "l"),
            "z" * 5000,
        ):
            self.assertEqual(outcome(pumpfun.solana_address, text), ValueError, text)
        for raw in (b"", b"\0\0\1", b"\0" * 32, bytes(range(64))):
            self.assertEqual(decode(encode(raw)) if raw else b"", raw)


class SiteRoutes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Dashboard(Path(tmp.name), tmp.name)
        self.wires = {}
        self.use("hyperliquid", *hyper())
        self.use("pumpfun", *solana())
        self.app.client.transport = Wire()
        self.server = Server(("127.0.0.1", 0), self.app, handler=Page)
        # As in the running dashboard.
        self.server.deadline = 8
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def use(self, site, client, wire):
        module, _, sample = self.app.sites[site]
        self.app.sites[site] = module, client, sample
        self.wires[site] = wire

    def fetch(self, path, wallet):
        client = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            client.request("GET", path, headers={"X-Wallet": wallet} if wallet else {})
            answer = client.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            client.close()

    def test_sites(self):
        status, view = self.fetch("/api/overview?site=hyperliquid", ADDRESS)
        self.assertEqual(
            (status, view["site"], view["value"]), (200, "hyperliquid", 812.837497)
        )
        self.assertIs(view["demo"], False)
        status, view = self.fetch("/api/overview?site=pumpfun", WALLET)
        self.assertEqual((status, view["site"], view["address"]), (200, "pumpfun", WALLET))
        self.assertIs(view["demo"], False)
        rows = "/api/overview/rows?site="
        for path, wallet, count in (
            ("hyperliquid&kind=fills", ADDRESS, 1),
            ("hyperliquid&kind=orders", ADDRESS, 1),
            ("hyperliquid&kind=positions&exchange=xyz", ADDRESS, 1),
            ("hyperliquid&kind=orders&exchange=xyz", ADDRESS, 1),
            ("pumpfun&kind=trades", WALLET, 1),
        ):
            status, view = self.fetch(rows + path, wallet)
            self.assertEqual((status, len(view.get("rows", ()))), (200, count), path)
            if "exchange=xyz" in path:
                self.assertEqual(view["exchange"], "xyz")

    def test_refusals(self):
        for path, wallet, status in (
            ("?site=kalshi", ADDRESS, 400),
            ("?site=Hyperliquid", ADDRESS, 400),
            ("/rows?site=other&kind=fills", ADDRESS, 400),
            ("?site=hyperliquid", WALLET, 400),
            ("?site=hyperliquid", None, 400),
            ("?site=pumpfun", ADDRESS, 400),
            ("?site=pumpfun", None, 400),
            ("/rows?site=hyperliquid&kind=trades", ADDRESS, 400),
            ("/rows?site=hyperliquid", ADDRESS, 400),
            ("/rows?site=pumpfun&kind=fills", WALLET, 400),
            ("/rows?site=pumpfun&kind=trades&cursor=x", WALLET, 400),
            ("/redeems?site=hyperliquid", ADDRESS, 404),
            ("/redeems?site=pumpfun", WALLET, 404),
            ("/picture?site=hyperliquid&t=x", ADDRESS, 404),
            ("/other?site=pumpfun", WALLET, 404),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.fetch("/api/overview" + path, wallet)[0], status)
        self.assertEqual([wire.sent for wire in self.wires.values()], [[], []])
        self.assertEqual(self.app.client.transport.sent, [])
        found = self.fetch("/api/overview?site=kalshi", ADDRESS)
        self.assertEqual(found, (400, {"error": "unknown site"}))
        path = "/api/overview/rows?site=hyperliquid&kind=fills&exchange=xyz"
        self.assertEqual(
            self.fetch(path, ADDRESS), (400, {"error": "fills cover every exchange"})
        )
        for kind in ("positions", "orders"):
            path = f"/api/overview/rows?site=hyperliquid&kind={kind}&exchange=abc"
            found = self.fetch(path, ADDRESS)
            self.assertEqual(found, (400, {"error": "unknown exchange"}))

    def test_polymarket_is_the_default(self):
        seen = []

        def answer(client, address, *rest):
            seen.append(client)
            return dict(address=address)

        with patch("polywitness.web.server.overview", answer):
            for path in ("/api/overview", "/api/overview?site=polymarket"):
                found = self.fetch(path, ADDRESS)
                self.assertEqual(found, (200, dict(address=ADDRESS, demo=False)))
        self.assertEqual(seen, [self.app.client] * 2)

    def test_errors_name_the_site(self):
        cases = (
            ("hyperliquid", hyper, "portfolio", ADDRESS, "Hyperliquid", "fills", "userFills"),
            (
                "pumpfun",
                solana,
                "getBalance",
                WALLET,
                "The Solana node used for Pump.fun",
                "trades",
                "getTransaction",
            ),
        )
        for site, make, part, wallet, title, kind, source in cases:
            path = "/api/overview?site=" + site
            rows = f"/api/overview/rows?site={site}&kind={kind}"
            busy = {"error": f"{title} is busy. Try again in a minute.", "reason": "busy"}
            with self.subTest(site=site):
                self.use(site, *make(**{part: reply("secret", 429)}))
                self.assertEqual(self.fetch(path, wallet), (503, busy))
                self.use(site, *make(**{source: reply("secret", 429)}))
                self.assertEqual(self.fetch(rows, wallet), (503, busy))
                message = f"{title} did not send usable data. Try again."
                for broken in (b"<!doctype secret>", b"\xff", b"{}", b"[1]", b"7", b'"secret"'):
                    broken = Response(200, broken, {})
                    if site == "pumpfun":
                        broken = dict(getSignaturesForAddress=broken)
                    else:
                        broken = {source: broken}
                    self.use(site, *make(**broken))
                    self.assertEqual(self.fetch(rows, wallet), (502, {"error": message}))
                self.use(site, *make(**{source: reply("secret", 500)}))
                self.assertEqual(self.fetch(rows, wallet), (502, {"error": message}))
                client, wire = make()
                wire.request = lambda *args, **kwargs: reply("secret", 500)
                self.use(site, client, wire)
                message = f"{title} returned no part of this wallet. Try again."
                self.assertEqual(self.fetch(path, wallet), (502, {"error": message}))
                self.use(site, *make(**{part: reply("secret", 500)}))
                status, view = self.fetch(path, wallet)
                self.assertEqual((status, len(view["errors"])), (200, 1))
                self.assertNotIn("secret", str(view))

    def test_deadline(self):
        self.server.deadline = 0.2
        release = threading.Event()
        self.addCleanup(release.set)
        for site, wallet, title in (
            ("hyperliquid", ADDRESS, "Hyperliquid"),
            ("pumpfun", WALLET, "The Solana node used for Pump.fun"),
        ):
            self.wires[site].request = lambda *args, **kwargs: release.wait(5) and reply({})
            message = f"{title} took too long to answer. Try again."
            self.assertEqual(
                self.fetch("/api/overview?site=" + site, wallet),
                (503, {"error": message, "reason": "deadline"}),
            )

    def test_slow_later_read(self):
        """Rows that were read reach the page when the next read uses all its time."""
        self.server.deadline = 3.6
        asked = []
        good = transaction(call(CURVE, curve_event()))

        def answer(body):
            asked.append(body["params"][0])
            if len(asked) > 1:
                time.sleep(wire.timeout)
                raise TimeoutError("late")
            return good

        client, wire = solana(
            getSignaturesForAddress=listed(None, None, None), getTransaction=answer
        )
        self.use("pumpfun", client, wire)
        status, view = self.fetch("/api/overview/rows?site=pumpfun&kind=trades", WALLET)
        self.assertEqual((status, view.get("read")), (200, 1), view)
        self.assertEqual((len(view["rows"]), view["next"]), (1, cursor(asked[0])))
        self.assertEqual(len(asked), 2)

    def test_full_limit_is_busy(self):
        client, wire = hyper()
        client.budget = Budget(10, 200)
        client.budget.charge(400)
        self.use("hyperliquid", client, wire)
        started = time.monotonic()
        status, view = self.fetch("/api/overview?site=hyperliquid", ADDRESS)
        message = "Hyperliquid was not asked, because this dashboard limits its own requests. "
        message += "Wait a few seconds and try again."
        self.assertEqual((status, view), (503, {"error": message, "reason": "busy"}))
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(wire.sent, [])

    def test_lost_cursor(self):
        path = "/api/overview/rows?site=hyperliquid&kind=fills&cursor=old.50"
        status, view = self.fetch(path, ADDRESS)
        self.assertEqual((status, view.get("reason")), (409, "cursor_refused"))
        self.assertIn("Load the wallet again", view["error"])
        path = "/api/overview/rows?site=pumpfun&kind=trades&cursor="
        status, view = self.fetch(path + cursor(name("tx0", 64), OTHER), WALLET)
        self.assertEqual((status, view.get("reason")), (409, "cursor_refused"))

    def test_demo(self):
        for demo, extra in ((True, ""), (False, "&demo=1")):
            self.app.demo = demo
            with patch.object(Urllib, "request", side_effect=AssertionError("outbound")):
                self.check_hyperliquid(extra)
                self.check_pumpfun(extra)
        self.assertEqual([wire.sent for wire in self.wires.values()], [[], []])

    def ask(self, path, extra):
        status, view = self.fetch("/api/overview" + path + extra, None)
        self.assertEqual(status, 200, view)
        return view

    def check_hyperliquid(self, extra):
        view = self.ask("?site=hyperliquid", extra)
        self.assertEqual((view["demo"], view["errors"]), (True, {}))
        rows = "/rows?site=hyperliquid&kind="
        fills = self.ask(rows + "fills", extra)["rows"]
        paid = sum(row["funding"] for row in view["positions"])
        profit = sum(row["unrealized"] for row in view["positions"]) - paid
        profit += sum(row["closed_pnl"] - row["fee"] for row in fills)
        periods, points = view["periods"], dict(view["series"]["all"]["points"])
        self.assertAlmostEqual(periods["all"]["pnl"], profit)
        last = max(points)
        self.assertAlmostEqual(view["value"] - 5000, points[last])
        for period, days in (("day", 1), ("week", 7), ("month", 13), ("all", 13)):
            since = periods[period]["since"]
            self.assertEqual(last - since, days * 86400)
            self.assertAlmostEqual(periods[period]["pnl"], points[last] - points[since])
            own = view["series"][period]["points"]
            self.assertEqual((own[0], len(own)), ([since, 0], days + 1))
            self.assertEqual(own[-1], [last, periods[period]["pnl"]])
            traded = sum(r["price"] * r["size"] for r in fills if r["time"] >= since)
            self.assertAlmostEqual(periods[period]["volume"], traded)
        sizes = Counter()
        for row in fills:
            sizes[row["coin"]] += row["size"] if row["side"] == "buy" else -row["size"]
        for row in view["positions"]:
            size = row["size"] if row["side"] == "long" else -row["size"]
            self.assertAlmostEqual(sizes[row["coin"]], size)
            change = row["value"] / row["size"] - row["entry"]
            self.assertAlmostEqual(row["unrealized"], change * size)
        self.assertEqual(len(self.ask(rows + "orders", extra)["rows"]), 1)
        self.assertEqual(self.ask(rows + "positions", extra)["exchanges"], ["demo"])
        for kind in ("positions", "orders"):
            self.assertEqual(self.ask(rows + kind + "&exchange=demo", extra)["rows"], [])

    def check_pumpfun(self, extra):
        view = self.ask("?site=pumpfun", extra)
        self.assertEqual((view["demo"], view["errors"]), (True, {}))
        first = self.ask("/rows?site=pumpfun&kind=trades", extra)
        second = self.ask("/rows?site=pumpfun&kind=trades&cursor=" + first["next"], extra)
        self.assertEqual((first["read"], first["failed"], first["unread"]), (3, 1, 0))
        self.assertEqual((second["rows"], second["read"], second["next"]), ([], 1, None))
        coins, sol = Counter(), Decimal(10)
        for row in first["rows"]:
            sign = 1 if row["side"] == "buy" else -1
            coins[row["coin_mint"]] += sign * Decimal(row["coin_amount"])
            sol -= sign * Decimal(row["quote_amount"]) + Decimal(row["fee"])
        held = {row["mint"]: Decimal(row["amount"]) for row in view["tokens"]}
        self.assertEqual((coins, Decimal(view["sol"])), (held, sol))
        self.assertEqual([row["pump_coin"] for row in first["rows"]], [False, True, True])
