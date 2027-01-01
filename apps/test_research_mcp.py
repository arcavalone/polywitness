"""Offline tests for the optional research server. No live wallet, market or profile."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from research_mcp.catalog import DAY, TOOLS, Problem
from research_mcp.engine import Engine
from research_mcp.public import Public, PublicReads
from research_mcp.service import Research

from polywitness.demo.generate import recording, wallet
from polywitness.http import Response
from polywitness.wallet.client import PolymarketClient

NODE = shutil.which("node")
HERE = Path(__file__).resolve().parent
A = "0x" + "a" * 40
B = "0x" + "b" * 40
NOW = 18000 * DAY + 5000 * DAY
SEC = NOW // 1000
ASSET = "8" * 77
TRADE = dict(
    asset=ASSET, timestamp_ms=NOW - 600000, side="buy", shares="3", reported_price="0.57"
)
FRAME = dict(
    asset=ASSET,
    t=TRADE["timestamp_ms"],
    state="ok",
    bids=[["0.48", "3"]],
    asks=[["0.5", "2"], ["0.55", "5"]],
)


def page(rows, more=None):
    return dict(data=rows, pagination=dict(has_more=bool(more), next_cursor=more))


def point(t=SEC, v="10.000002", **fields):
    return dict(timestamp=t, position_pnl=v, **fields)


def stats(**kwargs):
    return dict(data=dict(proxy_wallet=A, all_time_pnl=point(**kwargs), trades=14))


def activity(t=SEC, wallet=A, **kw):
    return dict(
        dict(
            proxy_wallet=wallet,
            timestamp=t,
            type="TRADE",
            token_id=ASSET,
            side="BUY",
            size=3,
            price="0.57",
            title="Synthetic",
            usdc_size="1.71",
        ),
        **kw,
    )


def receipt(t=NOW, v="10", **extra):
    return dict(address=A, as_of_ms=t, position_pnl=v, **extra)


def history(rows):
    return dict(
        data=dict(
            proxy_wallet=A, source_fidelity="1d", fidelity="1d", interval="all", points=rows
        )
    )


def inventory(root):
    return [
        (p.relative_to(root), p.read_bytes() if p.is_file() else None)
        for p in sorted(root.rglob("*"))
    ]


class Harness(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name)
        self.requests = []
        self.replies = []

        def request(url, **options):
            self.requests.append((urlsplit(url).path, parse_qs(urlsplit(url).query), options))
            data = self.replies.pop(0)
            if isinstance(data, Response):
                return data
            return Response(200, json.dumps(data).encode(), {})

        # Keep all transport checks, including byte caps, URL construction and exact parsing.
        mock = patch("research_mcp.public.Urllib.request", side_effect=request)
        mock.start()
        self.addCleanup(mock.stop)
        self.engine = Engine(NODE) if NODE else None
        client = PolymarketClient(transport=PublicReads(), bucket=Mock(), retries=0)
        self.tools = Research(
            self.home, self.engine, public=Public(self.engine, client, lambda: NOW)
        )

    def run_tool(self, name, **args):
        reply = self.tools.call(name, args)
        self.assertFalse(reply["isError"], reply)
        self.assertEqual(json.loads(reply["content"][0]["text"]), reply["structuredContent"])
        return reply["structuredContent"]

    def reject(self, name, expected="", **args):
        reply = self.tools.call(name, args)
        self.assertTrue(reply["isError"], reply)
        message = reply["content"][0]["text"]
        self.assertIn(expected, message)
        self.assertNotIn("PRIVATE", message)
        self.assertNotIn(self.home.name, message)
        return message


class PublicReadsTests(Harness):
    def test_f1_price_precision_at_mcp_boundary(self):
        prices = ["0.4985714285714286", "0.5000000000005", "0.5000000000004999999"]
        self.assertEqual(float(prices[1]), float(prices[2]))  # Same float, different rounding.
        self.replies = [page([activity(price=p) for p in prices])]
        rows = self.run_tool("get_trades", address=A)["rows"]
        self.assertEqual([r["price"] for r in rows], prices)
        self.assertEqual(
            [r.get("trade", {}).get("reported_price") for r in rows],
            ["0.498571428571", "0.500000000001", "0.5"],
        )

    def test_f8_position_pages_request_and_explain_their_sort(self):
        for tool, column in [
            ("get_positions", "CURRENT_VALUE"),
            ("get_closed_positions", "TIMESTAMP"),
        ]:
            self.replies = [page([dict(proxy_wallet=A, status="CLOSED")], "next"), page([])]
            for args in [{}, {"cursor": "next"}]:
                result = self.run_tool(tool, address=A, **args)
                sent = self.requests[-1][1]
                self.assertEqual(
                    (sent["sort_by"], sent["sort_direction"]), ([column], ["DESC"])
                )
                self.assertEqual(result["order"], column + " DESC")
                self.assertIn("descending", " ".join(result["notes"]))

    @unittest.skipUnless(NODE, "Node.js required")
    def test_f9_leaderboard_reports_units_and_never_supplies_combo_volume(self):
        for period, category, volume in [
            ("week", "overall", {"volume": "30"}),
            ("all", "sports", {"volume": "30"}),
            ("day", "combos", {"volume": "30"}),
            ("month", "combos", {}),
        ]:
            with self.subTest(period=period, category=category):
                self.replies = [
                    dict(
                        data=[dict(user_id=A, user_name="Cedar", pnl="9.12", rank=1, **volume)],
                        pagination=dict(limit=10, offset=0, has_more=False, next_cursor=None),
                    )
                ]
                board = self.run_tool("get_leaderboard", period=period, category=category)
                self.assertEqual(board.get("pnl_unit"), "USDC")
                self.assertEqual(
                    board["pnl_basis"],
                    "realized" if period == "all" else "marked, adjusted for transfers",
                )
                self.assertEqual(len(board["rows"]), 1)
                if category == "combos":
                    self.assertNotIn("volume", board["rows"][0])
                    self.assertNotIn("volume_unit", board)
                else:
                    self.assertEqual(board["volume_unit"], "shares")
                    self.assertIn("both sides", board["volume_basis"])
                    self.assertEqual(board["rows"][0]["volume"], 30)

    @unittest.skipUnless(NODE, "Node.js required")
    def test_c6_market_labels_drop_invisible_tags(self):
        self.replies = [
            [
                dict(
                    active=True,
                    closed=False,
                    question="R\U000e0000\U000e0061ain?",
                    conditionId="0x" + "a" * 64,
                    outcomes=["Y\u2060es", "No"],
                    outcomePrices=["0.6", "0.4"],
                )
            ]
        ]
        result = self.run_tool("market_board", source="public")
        self.assertEqual(result["rows"][0]["title"], "Rain?")
        self.assertEqual(result["rows"][0]["outcome"], "Yes")
        self.assertIn("untrusted", result["scope"])

    def test_c7_invalid_cursor_restart_and_private_body(self):
        self.replies = [
            Response(400, b'{"error":"invalid cursor","extra":"PRIVATE"}', {}),
            Response(400, b'{"error":"PRIVATE"}', {}),
        ]
        self.reject("get_activity", "Restart from the first page", address=A, cursor="bad")
        self.reject("get_activity", "HTTP 400", address=A, cursor="bad")

    @unittest.skipUnless(NODE, "Node.js required")
    def test_c7_deadline_does_not_blame_the_runtime(self):
        with patch("research_mcp.engine.time_left", side_effect=TimeoutError):
            self.reject("market_board", "Time budget expired", source="sample")
        with patch(
            "research_mcp.engine.subprocess.run",
            side_effect=subprocess.TimeoutExpired("PRIVATE", 8),
        ):
            self.reject("market_board", "Time budget expired", source="sample")

    def test_no_profile_is_not_a_zero(self):
        self.replies = [dict(data=None)]
        self.reject("get_wallet_summary", "get_activity", address=A)

    @unittest.skipUnless(NODE, "Node.js required")
    def test_profiles_are_reachable_and_compared_only_in_overlapping_windows(self):
        a = page([activity(SEC - 10)])
        b = page([activity(SEC - 10, B)])
        self.replies = [a, a, b, a, page([activity(SEC - 20, B)])]
        self.assertEqual(self.run_tool("trader_dna", address=A)["profile"]["count"], 1)
        pair = dict(address=A, other_address=B)
        same = self.run_tool("compare_wallets", **pair)["comparison"]
        self.assertEqual(same["left"]["count"], 1)
        self.assertIsNone(self.run_tool("compare_wallets", **pair)["comparison"])
        self.reject("trader_dna", **pair)
        self.reject("compare_wallets", address=A)
        self.assertEqual(len(self.requests), 5)

    def test_closed_local_catalog(self):
        status = self.run_tool("research_status")
        self.assertEqual(status["recordings"], [])
        self.assertFalse(status["saved_wallet_directory_present"])
        self.assertEqual(len(TOOLS), len({t["name"] for t in TOOLS}))
        for t in TOOLS:
            self.assertTrue(t["annotations"]["readOnlyHint"])
            self.assertFalse(t["annotations"]["destructiveHint"])
            self.assertFalse(t["inputSchema"]["additionalProperties"])
            self.reject(t["name"], url="https://localhost")
        self.reject("collect")
        self.assertFalse(self.requests)
        self.assertFalse(inventory(self.home))

    def test_inspect_portable_history(self):
        data = self.run_tool("historical_coverage", source="sample")
        self.assertEqual(data["clean"], 4)
        self.assertEqual(data["gaps"], {"stale": 1})
        self.reject("historical_coverage", source="sample", history_json="{}")
        self.reject("historical_coverage", source="export", history_json="{}")
        self.assertFalse(self.requests)

    def test_candidate_not_an_automatic_match(self):
        self.replies = [
            dict(
                profiles=[
                    dict(proxyWallet=B, name="Cedar_2"),
                    dict(
                        proxyWallet=A,
                        name="Cedar",
                        pseudonym="sample\u202e",
                        bio="PRIVATE",
                        verifiedBadge=True,
                    ),
                    dict(proxyWallet=A, name="duplicate"),
                    dict(proxyWallet="no"),
                ]
            )
        ]
        result = self.run_tool(
            "find_profile", query="https://polymarket.com/@cedar?tab=PRIVATE#other"
        )
        self.assertEqual([c["address"] for c in result["candidates"]], [A, B])
        self.assertTrue(result["candidates"][0]["exact_label"])
        self.assertEqual(result["candidates"][0]["pseudonym"], "sample")
        self.assertNotIn("PRIVATE", str(result))
        self.assertEqual(result["excluded"], 2)
        self.assertEqual(self.requests[0][0], "/public-search")
        self.assertEqual(self.requests[0][1]["q"], ["cedar"])
        self.assertNotIn("PRIVATE", str(self.requests))
        self.assertEqual(self.requests[0][2]["limit"], 4000000)

    def test_profile_address_and_handle(self):
        self.replies = [dict(proxyWallet=B, name="Other"), dict(profiles=[])]
        result = self.run_tool("find_profile", query="polymarket.com/profile/" + A)
        self.assertFalse(result["address_matches"])
        self.assertEqual(self.requests[0][0], "/public-profile")
        self.assertEqual(self.requests[0][1], {"address": [A]})
        self.run_tool("find_profile", query="@0xReader")
        self.assertEqual(self.requests[1][1]["q"], ["0xReader"])

    def test_profile_rejects_nonprofiles_and_arbitrary_urls(self):
        for q in [
            "http://polymarket.com/@x",
            "https://localhost/@name",
            "https://polymarket.com/event/x",
            "https://other@polymarket.com/@handle",
            "https://polymarket.com/@x%2Fbad",
            "0x" + "a" * 64,
            "f" * 64,
            "0xinvalid",
            "@",
            "a\nb",
            "../file",
        ]:
            self.reject("find_profile", query=q)
        with self.assertRaises(Problem):
            PublicReads().request("https://localhost/positions")
        self.assertFalse(self.requests)

    def test_stats_binding_observed_clock_and_missing_values(self):
        self.replies = [
            stats(
                t=SEC - 30,
                fees_paid=-1.3,
                realized_pnl=None,
                unrealized_pnl=0,
                fees_refunded="0.25",
            )
        ]
        result = self.run_tool("get_wallet_summary", address="0x" + "A" * 40)
        self.assertEqual(result["observation_age_ms"], 30000)
        self.assertEqual(result["reading"]["address"], A)
        self.assertIn("former wallets", result["scope"])
        self.assertIn("realized_pnl", result["missing"])
        self.assertEqual(result["reading"]["unrealized_pnl"], "0")
        self.assertEqual(result["reading"]["fees_paid"], "-1.3")
        self.assertEqual(result["reconciliation"]["net_fee_debit_usd"], "1.300000")
        self.assertEqual(self.requests[0][0], "/v2/user-stats")

    def test_preserve_decimal_tokens_before_math(self):
        data = json.dumps(stats(v="exact")).replace('"exact"', "0.1234567890123456789")
        self.replies = [Response(200, data.encode(), {})]
        self.assertEqual(
            self.run_tool("get_wallet_summary", address=A)["reading"]["position_pnl"],
            "0.1234567890123456789",
        )

    def test_invalid_stats_and_private_response_never_echo(self):
        self.replies = [
            dict(data=None),
            dict(data={"all_time_pnl": point()}),
            dict(data=dict(proxy_wallet=B, all_time_pnl=point())),
            stats(t=SEC + 1),
            stats(t=None),
            stats(v=False),
            stats(v=None),
            stats(v="nan"),
            stats(v="1e99"),
            Response(429, b"PRIVATE", {}),
            Response(200, b"PRIVATE", {}),
        ]
        for _ in range(len(self.replies)):
            self.reject("get_wallet_summary", address=A)
        self.assertFalse(self.replies)

    def test_rows_are_bound_to_one_proxy_and_keep_the_cursor(self):
        self.replies = [
            page(
                [
                    activity(SEC - 600),
                    activity(wallet=B),
                    activity(wallet=""),
                    activity(t=None),
                ],
                "next",
            ),
            page([activity(side="SELL")]),
        ]
        result = self.run_tool("get_activity", address=A, type="TRADE")
        self.assertEqual(result["excluded"], 3)
        self.assertEqual(result["rows"][0]["trade"], TRADE)
        self.assertEqual(result["next_cursor"], "next")
        self.assertNotIn(B, str(result))
        self.assertEqual(self.requests[0][1]["exclude_deposits_withdrawals"], ["false"])
        self.run_tool("get_activity", address=A, type="TRADE", cursor="next")
        self.assertEqual(self.requests[1][1]["cursor"], ["next"])

    def test_trades_include_makers_and_skip_unusable_replay_inputs(self):
        valid = activity(SEC - 600)
        del valid["type"]
        self.replies = [
            page(
                [
                    valid,
                    activity(token_id=0),
                    activity(size=False),
                    activity(size=0),
                    activity(is_combo=True),
                    activity(type="REDEEM"),
                    activity(side=""),
                ]
            )
        ]
        rows = self.run_tool("get_trades", address=A)["rows"]
        self.assertEqual(rows[0]["trade"], TRADE)
        self.assertTrue(all("trade" not in r for r in rows[1:]))
        self.assertEqual(self.requests[0][1]["taker_only"], ["false"])

    def test_open_includes_redeemable_but_never_closed_or_siblings(self):
        rows = [
            dict(proxy_wallet=A, status=status, current_size=3, total_size=8)
            for status in ["OPEN", "REDEEMABLE", "CLOSED"]
        ]
        rows.append(dict(proxy_wallet=B, status="CLOSED"))
        self.replies = [page(rows), page(rows)]
        opened = self.run_tool("get_positions", address=A)
        closed = self.run_tool("get_closed_positions", address=A)
        self.assertEqual([r["status"] for r in opened["rows"]], ["OPEN", "REDEEMABLE"])
        self.assertEqual(opened["rows"][0]["current_size"], 3)
        self.assertEqual(closed["count"], 1)
        self.assertEqual(self.requests[1][1]["status"], ["CLOSED"])

    def test_bad_filters_or_pages(self):
        for change in [
            {"limit": True},
            {"limit": 51},
            {"cursor": ""},
            {"cursor": "\n"},
            {"type": "sell&bad=yes"},
            {"offset": 0},
        ]:
            self.reject("get_activity", address=A, **change)
        self.assertFalse(self.requests)
        self.replies = [
            page([activity()], "again"),
            page([], "again"),
            page([activity()], "a" * 2049),
        ]
        for _ in range(3):
            self.reject("get_activity", address=A, cursor="again")

    def test_timeline_distinguishes_same_second_and_aggregates(self):
        t = TRADE["timestamp_ms"] // 1000
        values = [
            dict(timestamp=t + d, price=p, resolution_seconds=s)
            for d, p, s in [
                (-60, "0.41", 60),
                (-5, "0.55", 60),
                (0, "0.51", 0),
                (100, "0.58", 0),
                (200, "0.6", 60),
            ]
        ]
        self.replies = [page(values)]
        result = self.run_tool("get_trade_context", trade=TRADE)
        self.assertEqual(result["nearest_before"]["price"], "0.41")
        self.assertEqual(result["nearest_after"]["observed_minus_reported_per_share"], "0.01")
        self.assertEqual(result["overlap_count"], 2)
        self.assertFalse(result["after_window_elapsed"])
        self.assertEqual(self.requests[0][1]["token_id"], [ASSET])
        self.assertNotIn("user", self.requests[0][1])

    def test_price_history_does_not_fake_observations(self):
        valid = dict(timestamp=SEC - 700, price="0.4", resolution_seconds=0)
        self.replies = [
            page([]),
            page([valid], "more"),
            page([dict(valid, price="1.1")]),
            page([dict(valid, resolution_seconds=None)]),
            page([dict(valid, token_id="1")]),
            page([valid, dict(valid, timestamp=SEC - 800)]),
        ]
        result = self.run_tool("get_trade_context", trade=TRADE)
        self.assertIsNone(result["nearest_before"])
        self.assertIsNone(result["nearest_after"])
        for _ in range(5):
            self.reject("get_trade_context", trade=TRADE)

    @unittest.skipUnless(NODE, "Node is needed for the app calculations")
    def test_market_board(self):
        series = self.run_tool("market_board", source="sample", sort="end")
        self.assertEqual(series["received"], 4)
        self.assertTrue(series["sample"])
        self.assertFalse(self.requests)
        self.replies = [
            [
                dict(
                    active=True,
                    closed=False,
                    question="Q",
                    conditionId="0x" + "a" * 64,
                    outcomes=["A", "B"],
                    outcomePrices=["0.55", "0.45"],
                    volume24hr="200",
                )
            ]
        ]
        result = self.run_tool("market_board", source="public", sort="volume")
        self.assertEqual(result["rows"][0]["volume"], 200)
        self.assertEqual(len(self.requests), 1)
        self.reject("market_board", source="public", sort="x")

    @unittest.skipUnless(NODE, "Node is needed for the app calculations")
    def test_market_signals_show_their_denominators(self):
        result = self.run_tool("market_board", source="sample", signal="overlap")
        self.assertEqual((result["screened"], result["filtered"]), (4, 2))
        self.assertTrue(all(r["signals"]["overlap"] for r in result["rows"]))
        self.assertEqual(len(result["rows"]), 2)
        counts = {x["key"]: (x["matched"], x["known"]) for x in result["checks"]}
        self.assertEqual(counts["overlap"], (2, 3))
        self.assertEqual(counts["pace"], (1, 3))
        self.assertEqual(counts["turn"], (1, 3))
        result = self.run_tool(
            "market_board", source="sample", signal="price", target_cents=31, direction="below"
        )
        self.assertEqual([r["price"] for r in result["rows"]], [0.31])
        self.assertTrue(result["rows"][0]["signals"]["price"])
        for args in [
            dict(signal="price"),
            dict(signal="price", target_cents=31),
            dict(signal="price", target_cents=0, direction="below"),
            dict(signal="price", target_cents=100, direction="above"),
            dict(signal="price", target_cents=True, direction="above"),
            dict(signal="price", target_cents=20, direction="other"),
            dict(signal="wide", direction="above"),
            dict(target_cents=20),
            dict(signal="score"),
        ]:
            self.reject("market_board", source="public", **args)
        self.assertFalse(self.requests)

    @unittest.skipUnless(NODE, "Node is needed for the app calculations")
    def test_market_signals_single_read_with_unknown_inputs(self):
        self.replies = [
            [
                dict(
                    active=True,
                    closed=False,
                    question="Rain?",
                    conditionId="0x" + format(n, "064x"),
                    outcomes=["Rain", "Dry"],
                    outcomePrices=["0.55", "0.45"] if n else None,
                    oneHourPriceChange="-0.04",
                    oneDayPriceChange="0.01",
                )
                for n in range(50)
            ]
        ]
        result = self.run_tool("market_board", source="public", signal="turn")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual((result["screened"], result["filtered"]), (50, 1))
        self.assertEqual(len(result["rows"]), 49)
        self.assertIsNone(result["rows"][0]["signals"]["overlap"])
        self.assertTrue(result["rows"][0]["signals"]["turn"])

    @unittest.skipUnless(NODE, "Node is needed for the app calculations")
    def test_leaderboard(self):
        self.replies = [
            dict(
                data=[dict(user_id=A, user_name="Cedar", pnl="9.12", volume="30", rank=1)],
                pagination=dict(limit=10, offset=0, has_more=False, next_cursor=None),
            )
        ]
        board = self.run_tool("get_leaderboard")
        self.assertEqual(board["rows"][0]["address"], A)
        self.reject("get_leaderboard", category="combos", sort="volume")
        self.assertEqual(len(self.requests), 1)


@unittest.skipUnless(NODE, "Node is needed for the app calculations")
class ChangeTests(Harness):
    def test_from_profile_to_change_to_reported_trade_to_price_context_and_fill(self):
        self.replies = [
            {"profiles": [{"name": "Cedar", "proxyWallet": A}]},
            history(
                [
                    point(SEC - 86400, "141", realized_pnl="118", unrealized_pnl="23"),
                    point(SEC, "164", realized_pnl="130", unrealized_pnl="34"),
                ]
            ),
            page([activity(SEC - 600), activity(SEC - 500, wallet=B)]),
            page(
                [
                    dict(timestamp=SEC - 601, price="0.52", resolution_seconds=0),
                    dict(timestamp=SEC - 599, price="0.61", resolution_seconds=0),
                ]
            ),
        ]
        candidate = self.run_tool("find_profile", query="@Cedar")["candidates"][0]
        self.assertEqual(candidate["address"], A)
        change = self.run_tool(
            "what_changed", source="history", address=A, window="day", activity_limit=5
        )
        self.assertEqual(change["delta_usd"], 23)
        self.assertEqual(change["unexplained_usd"], 0)
        self.assertEqual(len(change["events"]), 1)
        trade = change["events"][0]["trade"]
        context = self.run_tool("get_trade_context", trade=trade)
        self.assertEqual(context["nearest_after"]["price"], "0.61")
        simulated = self.run_tool(
            "replay_trade",
            source="snapshot",
            trade=trade,
            fee_bps="0",
            snapshot_json=json.dumps(FRAME),
        )
        self.assertEqual(simulated["simulation"]["filled"], "3")
        self.assertEqual(simulated["simulation"]["reported_price"], "0.57")
        self.assertEqual(simulated["simulation"]["notional"], "1.55")
        self.assertEqual(len(self.requests), 4)
        self.assertFalse(inventory(self.home))

    def test_cedar(self):
        delta = self.run_tool("what_changed", source="sample")
        self.assertTrue(delta["sample"])
        self.assertEqual(delta["delta_usd"], 23)
        self.assertEqual([r["delta"] for r in delta["components"][:3]], [12, 11, 1.15])
        self.assertEqual(delta["unexplained_usd"], 0)
        self.assertFalse(self.requests)

    def test_portable_readings_use_decimal_units_and_report_unknowns(self):
        before = receipt(NOW - DAY, "3.11111149", realized_pnl="1", fees_paid="-4")
        after = receipt(NOW, "3.11111150", realized_pnl="1", fees_paid="-5.23")
        delta = self.run_tool("what_changed", source="readings", before=before, after=after)
        self.assertEqual(delta["delta_usd"], 0.000001)
        self.assertIsNone(delta["unexplained_usd"])
        self.assertEqual(delta["component_coverage"], "partial")
        self.assertEqual(delta["components"][2]["delta"], 1.23)
        self.assertFalse(self.requests)

    def test_nonzero_residual_is_visible_and_unrelated_transfers_stay_separate(self):
        old = receipt(NOW - DAY, "20", realized_pnl="15", unrealized_pnl="5", deposits="3")
        fresh = receipt(NOW, "27", realized_pnl="20", unrealized_pnl="4", deposits="103")
        result = self.run_tool("what_changed", source="readings", before=old, after=fresh)
        self.assertEqual(result["delta_usd"], 7)
        self.assertEqual(result["unexplained_usd"], 3)
        self.assertEqual(result["context_changes_usdc"]["deposits"], "100")

    def test_incompatible_times_identities_and_modes(self):
        old = receipt(NOW - DAY)
        for change in [
            {"address": B},
            {"as_of_ms": NOW - DAY},
            {"as_of_ms": SEC},
            {"position_pnl": 0},
            {"position_pnl": "NaN"},
            {"unit": "BTC"},
            {"demo": True},
        ]:
            self.reject(
                "what_changed", source="readings", before=old, after=dict(receipt(), **change)
            )
        self.reject("what_changed", source="sample", address=A)
        self.reject("what_changed", source="history", address=A, before=old)
        self.reject(
            "what_changed", source="readings", before=old, after=receipt(), activity_limit=1
        )
        self.reject("what_changed", source="refresh", before=old, address=B)
        self.assertFalse(self.requests)

    def test_history_breakdown_uses_real_venue_times_and_partial_day(self):
        self.tools.public.clock = lambda: NOW + 1800000
        self.replies = [
            history(
                [
                    point(
                        SEC - 86400,
                        "22",
                        realized_pnl="11",
                        unrealized_pnl="11",
                        fees_paid="-3",
                    ),
                    point(SEC, "24"),
                    point(
                        SEC + 1500,
                        "25",
                        realized_pnl="16",
                        unrealized_pnl="9",
                        fees_paid="-3.10",
                    ),
                ]
            )
        ]
        result = self.run_tool("what_changed", source="history", address=A, window="day")
        self.assertEqual(result["to_ms"], NOW + 1500000)
        self.assertEqual(result["delta_usd"], 3)
        self.assertEqual(result["unexplained_usd"], 0)
        self.assertEqual([row["delta"] for row in result["components"][:3]], [5, -2, 0.1])
        self.assertEqual(self.requests[0][0], "/v2/user-pnl")
        self.assertEqual(len(self.requests), 1)

    def test_incomplete_daily_history_rejected(self):
        days = [point(SEC - i * 86400, str(20 - i)) for i in reversed(range(8))]
        cases = [
            days[1:],
            days[:2] + days[3:],
            days + [days[-1]],
            days + [point(SEC + 1)],
            days[:-1] + [point(SEC, None)],
            days[:2] + [point(SEC - 5 * 86400 + 1)] + days[3:],
            days[:1],
            days[:-1],
        ]
        self.replies = [history(case) for case in cases]
        for i, _ in enumerate(cases):
            with self.subTest(case=i):
                self.reject("what_changed", source="history", address=A)
        self.assertFalse(self.replies)

    def test_refresh_without_new_public_observation(self):
        self.replies = [stats(t=SEC - 1)]
        self.reject(
            "what_changed",
            "newer observation",
            address=A,
            source="refresh",
            before=receipt(NOW - 1000),
        )

    def test_activity_strict_after_through_upper_bound_excludes_other_wallets(self):
        self.replies = [
            stats(t=SEC - 1, v="13"),
            page(
                [
                    activity(),
                    activity(SEC - 1),
                    activity(SEC - 2, wallet=B),
                    activity(SEC - 3),
                    activity(SEC - 4),
                ],
                "next",
            ),
        ]
        result = self.run_tool(
            "what_changed",
            address=A,
            source="refresh",
            before=receipt(NOW - 3000),
            activity_limit=5,
        )
        self.assertEqual(result["delta_usd"], 3)
        self.assertEqual([e["timestamp_ms"] for e in result["events"]], [NOW - 1000])
        self.assertEqual(result["activity_page"]["excluded"], 1)
        self.assertEqual(result["activity_page"]["next_cursor"], "next")
        self.assertEqual(result["events"][0]["trade"]["asset"], ASSET)


@unittest.skipUnless(NODE, "Node is needed for the app calculations")
class ReplayTests(Harness):
    @unittest.skipUnless(NODE, "Node is needed for research")
    def test_f10_invalid_alias_is_a_source_error_even_in_batches(self):
        order = dict(side="buy", timestamp_ms=3000, asset="1", shares="50")
        options = dict(
            cash="20",
            size="10",
            sizing="fixed",
            marketCap="10",
            orderCap="5",
            fees="bps",
            bps="0",
            delayMs=250,
        )
        args = dict(source="recording", recording="missing", trades=[order], options=options)
        with self.subTest(tool="portfolio"):
            self.reject("portfolio_replay", "No such local recording", **args)
        with self.subTest(tool="compare"):
            self.reject(
                "compare_execution",
                "No such local recording",
                source="recording",
                recording="missing",
                trade=order,
                fee_bps="0",
            )

    @unittest.skipUnless(NODE, "Node is needed for research")
    def test_f10_both_delays_use_one_source_and_retain_individual_gaps(self):
        recording(self.home / "tape")
        order = dict(side="buy", timestamp_ms=3000, asset="1", shares="50")
        options = dict(
            cash="20",
            size="10",
            sizing="fixed",
            marketCap="10",
            orderCap="5",
            fees="bps",
            bps="0",
            delayMs=250,
        )
        library = self.tools.books.library
        with patch.object(library, "recording", wraps=library.recording) as resolve:
            result = self.run_tool(
                "portfolio_replay",
                source="recording",
                recording="default",
                trades=[order, dict(order, asset="9")],
                options=options,
                compare="delays",
                other_delay_ms=0,
            )
        self.assertEqual((result["covered"], result["missing"]), (1, 1))
        self.assertEqual(result["delayTrial"]["bothKnown"], 1)
        resolve.assert_called_once_with("default")

    def test_documented_snapshot(self):
        guide = (HERE / "research_mcp" / "README.md").read_text(encoding="utf-8")
        example = json.loads(guide.split("```json")[1].split("```")[0])
        simulation = self.run_tool("replay_trade", **example)["simulation"]
        self.assertEqual(simulation["notional"], "3.04")
        self.assertEqual(simulation["cash"], "-3.0476")

    def test_sample_fee_delay_limit_gap_and_depth(self):
        def sample(**options):
            return self.run_tool("replay_trade", source="sample", **options)["simulation"]

        fill = sample()
        self.assertEqual((fill["arrivalMs"], fill["bookMs"]), (1250, 1000))
        self.assertEqual(
            [fill[k] for k in ["vwap", "fee", "cash", "slippage"]],
            ["0.506", "0.0506", "-5.1106", "0.006"],
        )
        restricted = sample(limit_price="0.50")
        self.assertEqual(
            (restricted["status"], restricted["reason"], restricted["filled"]),
            ("partial", "limit", "4"),
        )
        self.assertEqual(sample(limit_price="0.30")["status"], "none")
        self.reject("replay_trade", "gap", source="sample", delay_ms=1000)
        self.assertEqual(sample(delay_ms=500)["best"], "0.52")
        self.assertFalse(self.requests)

    @unittest.skipUnless(NODE, "Node is needed for research")
    def test_offline_portfolio_inputs_and_recording(self):
        result = self.run_tool("portfolio_replay", source="sample")
        self.assertEqual(result["endingCash"], "100.57748")
        comparison = self.run_tool("portfolio_replay", source="sample", compare="sizes")
        self.assertEqual(
            [trial["size"] for trial in comparison["sizeTrials"]], ["5", "10", "20"]
        )
        self.assertEqual(comparison["sizeTrials"][1]["endingCash"], result["endingCash"])
        pair = self.run_tool("portfolio_replay", source="sample", compare="delays")[
            "delayTrial"
        ]
        self.assertEqual((pair["equalFills"], pair["extraCost"]), (2, "0.20128"))
        self.reject("portfolio_replay", source="sample", compare="delays", other_delay_ms=75)
        self.reject("portfolio_replay", source="sample", compare="arbitrary")
        self.assertEqual(result["missing"], 1)
        recording(self.home / "tape")
        order = dict(side="buy", timestamp_ms=3000, asset="1", shares="50")
        options = dict(
            cash="20",
            size="10",
            sizing="fixed",
            marketCap="10",
            orderCap="5",
            fees="bps",
            bps="0",
            delayMs=250,
        )
        args = dict(
            source="recording",
            recording="default",
            trades=[order, dict(order, asset="9")],
            options=options,
        )
        before = inventory(self.home)
        trial = self.run_tool("portfolio_replay", **args)
        self.assertEqual(trial["orders"], 2)
        self.assertEqual(trial["covered"], 1)
        self.assertEqual(trial["missing"], 1)
        first = trial["lines"][0]
        self.assertEqual((first["state"], first["reason"]), ("partial", "capital limit"))
        self.assertEqual(first["filled"], "8.771929824561")
        self.assertEqual(first["cost"], "4.99999999999977")
        pair = self.run_tool("portfolio_replay", **args, compare="delays", other_delay_ms=0)[
            "delayTrial"
        ]
        self.assertEqual([pair["first"]["delayMs"], pair["second"]["delayMs"]], [250, 0])
        self.assertEqual(pair["bothKnown"], 1)
        full = self.run_tool(
            "portfolio_replay", **(args | {"options": dict(options, orderCap="6")})
        )
        self.assertEqual(full["lines"][0]["state"], "filled")
        self.assertEqual(inventory(self.home), before)
        for bad in [
            dict(trades=[order, order]),
            dict(trades=[order] * 17),
            dict(trades=[]),
            dict(trades=[dict(order, url="x")]),
            dict(options=dict(options, fees="recorded")),
            dict(source="export"),
            dict(source="sample"),
            dict(compare="delays"),
            dict(compare="delays", other_delay_ms=250),
            dict(compare="sizes", other_delay_ms=30),
            dict(other_history_json="{}"),
            dict(offset=-1),
        ]:
            self.reject("portfolio_replay", **(args | bad))
        self.assertFalse(self.requests)

    def test_actual_journal_path_with_synthetic_books(self):
        recording(self.home / "tape")
        before = inventory(self.home)
        self.assertEqual(self.run_tool("research_status")["recordings"], ["default"])
        self.assertEqual(self.run_tool("get_tape_health")["replay_index"]["mode"], "manual")
        market = self.run_tool("list_markets", limit=1)
        self.assertEqual(market["next_offset"], 1)
        self.assertEqual(market["markets"][0]["asset"], "1")
        self.assertEqual(self.run_tool("get_book_at", asset="1", t=3250)["book"]["t"], 3250)
        self.assertEqual(self.run_tool("get_book", asset="1")["book"]["t"], 10000)
        order = dict(side="buy", timestamp_ms=3000, asset="1", shares="50")
        result = self.run_tool(
            "replay_trade", source="recording", trade=order, fee_bps="0", delay_ms=250
        )
        sim = result["simulation"]
        self.assertEqual((sim["bookMs"], sim["filled"], sim["vwap"]), (3250, "50", "0.5714"))
        self.assertFalse(result["sample"])
        self.assertEqual(inventory(self.home), before)
        self.assertFalse(self.requests)

    def test_outside_dirty_asset_or_missing_never_substitutes_a_sample(self):
        self.reject(
            "replay_trade", "No such local", source="recording", trade=TRADE, fee_bps="0"
        )
        recording(self.home / "tape")
        for t, asset, delay in [
            (4500, "1", 0),
            (3900, "1", 500),
            (9999, "2", 2),
            (2000, "9", 0),
        ]:
            self.reject(
                "replay_trade",
                source="recording",
                trade=dict(TRADE, timestamp_ms=t, asset=asset),
                fee_bps="0",
                delay_ms=delay,
            )
        self.reject("get_tape_health", recording="../")
        self.assertFalse(self.requests)

    def test_snapshot_buy_sell_partial_and_signed_comparison(self):
        def fill(trade):
            return self.run_tool(
                "replay_trade",
                source="snapshot",
                trade=trade,
                fee_bps="50",
                snapshot_json=json.dumps(FRAME),
            )["simulation"]

        result = fill(dict(TRADE, shares="5"))
        self.assertEqual(result["notional"], "2.65")
        self.assertEqual(result["cash"], "-2.66325")
        self.assertEqual(result["adverse_vs_reported_per_filled_share_before_fee"], "-0.04")
        result = fill(dict(TRADE, shares="5", side="sell"))
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["reason"], "depth")
        self.assertEqual(result["remaining"], "2")
        self.assertEqual(result["cash"], "1.4328")
        self.assertEqual(result["adverse_vs_reported_per_filled_share_before_fee"], "0.09")

    def test_clean_book_at_arrival_only(self):
        for bad in [
            dict(asset="1"),
            dict(t=FRAME["t"] + 1),
            dict(t=FRAME["t"] - 1),
            dict(state="dirty"),
            dict(reason="missing"),
            dict(reasons=["stale_conn"]),
            dict(bids=[["0.5", 1]]),
            dict(asks=[["0.6", 1], ["0.5", 1]]),
            dict(asks=[[0.5, 0]]),
        ]:
            self.reject(
                "replay_trade",
                source="snapshot",
                trade=TRADE,
                fee_bps="0",
                snapshot_json=json.dumps(dict(FRAME, **bad)),
            )
        self.reject(
            "replay_trade",
            "Duplicate field",
            source="snapshot",
            trade=TRADE,
            fee_bps="0",
            snapshot_json='{"t":2,' + json.dumps(FRAME)[1:],
        )
        self.reject(
            "replay_trade",
            source="snapshot",
            trade=TRADE,
            fee_bps="0",
            delay_ms=1,
            snapshot_json=json.dumps(FRAME),
        )
        self.assertFalse(self.requests)

    def test_trade_arguments_and_explicit_fee(self):
        for bad in [
            dict(shares=3),
            dict(timestamp_ms=True),
            dict(shares="-1"),
            dict(side="BUY"),
            dict(shares="0"),
            dict(asset="1.5"),
            dict(reported_price="1.01"),
        ]:
            self.reject(
                "replay_trade", source="recording", trade=dict(TRADE, **bad), fee_bps="0"
            )
        for change in [
            dict(fee_bps="10001"),
            dict(fee_bps="-1"),
            dict(delay_ms=1.1),
            dict(limit_price="1.3"),
            dict(snapshot_json="{}"),
            dict(recording="default"),
            dict(fee_bps=True),
        ]:
            self.reject("replay_trade", source="sample", **change)
        self.reject("replay_trade", "fee_bps", source="recording", trade=TRADE)
        self.reject(
            "replay_trade",
            "fee_bps",
            source="snapshot",
            trade=TRADE,
            snapshot_json=json.dumps(FRAME),
        )

    def test_more_than_fifty_levels_are_walked_before_display_limit(self):
        frame = dict(FRAME, bids=[], asks=[[f"0.{n:03d}", 1] for n in range(1, 103)])
        result = self.run_tool(
            "replay_trade",
            source="snapshot",
            fee_bps="0",
            trade=dict(TRADE, shares="101"),
            snapshot_json=json.dumps(frame),
        )
        sim = result["simulation"]
        self.assertEqual(
            (sim["filled"], sim["levels_used"], sim["levels_shown"]), ("101", 101, 50)
        )
        self.assertEqual(sim["vwap"], "0.051")


class SavedTests(Harness):
    def test_c6_local_titles_filtered_and_labeled_as_untrusted(self):
        title = "A\u202e\U000e0061B"
        tape = Mock()
        tape.get.return_value = {"assets": {"1": {"title": title, "outcome": "\u200dYes"}}}
        with patch.object(self.tools.books.library, "recording", return_value=(tape, {})):
            markets = self.run_tool("list_markets")
        self.assertEqual(markets["markets"][0], dict(asset="1", title="AB", outcome="Yes"))
        self.assertIn("untrusted", markets["note"])
        address = wallet(self.home)
        raw = self.tools.base.invoke("audit_wallet", dict(address=address))
        raw["example"] = [dict(title=title)]
        with patch.object(self.tools.base, "invoke", return_value=raw):
            audit = self.run_tool("audit_wallet", address=address)
        self.assertEqual(audit["example"][0]["title"], "AB")
        self.assertIn("untrusted", audit["scope_note"])
        ledger = dict(rows=[dict(title=title)])
        with patch.object(self.tools.base, "invoke", return_value=ledger):
            saved = self.run_tool("get_saved_ledger", address=address)
        self.assertEqual(saved["rows"][0]["title"], "AB")
        self.assertIn("untrusted", saved["note"])

    def test_missing_snapshot_never_triggers_collection(self):
        self.reject("audit_wallet", "No local", address=A)
        self.reject("get_saved_ledger", "No local", address=A)
        self.assertFalse(inventory(self.home))
        self.assertFalse(self.requests)

    def test_saved_pages_keep_snapshot_and_trade_reference(self):
        address = wallet(self.home)
        before = inventory(self.home)
        audit = self.run_tool("audit_wallet", address=address)
        self.assertTrue(audit["complete"])
        self.assertIsNone(audit["reconciliation"]["marked_less_claim_usd"])
        self.assertFalse(audit["reconciliation"]["eligible_for_comparison"])
        self.assertIn("coverage", audit)
        one = self.run_tool("get_saved_ledger", address=address, limit=1)
        self.assertEqual(one["rows"][0]["trade"]["side"], "sell")
        self.assertEqual(one["rows"][0]["trade"]["asset"], "2")
        self.reject("get_saved_ledger", "ledger", address=address, offset=1)
        self.reject("get_saved_ledger", "offset", address=address, offset=1, ledger="wrong")
        two = self.run_tool(
            "get_saved_ledger", address=address, offset=one["next_offset"], ledger=one["ledger"]
        )
        self.assertEqual(two["ledger"], one["ledger"])
        self.assertNotEqual(one["rows"][0]["row"], two["rows"][0]["row"])
        self.assertEqual(before, inventory(self.home))
        self.assertFalse(self.requests)


@unittest.skipUnless(NODE, "Node is needed for the app calculations")
class StdioTests(unittest.TestCase):
    def session(self, cwd, actions):
        requests = [
            dict(
                id=1,
                method="initialize",
                params=dict(
                    protocolVersion="2025-06-18",
                    capabilities={},
                    clientInfo=dict(name="offline-test", version="1"),
                ),
            ),
            dict(method="notifications/initialized"),
            dict(id=2, method="tools/list"),
        ]
        requests.extend(
            dict(id=i, method="tools/call", params=dict(name=name, arguments=args))
            for i, (name, args) in enumerate(actions, start=3)
        )
        stream = b"".join(
            json.dumps(dict(jsonrpc="2.0", **row)).encode() + b"\n" for row in requests
        )
        env = {
            k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if k in os.environ
        }
        env.update(
            POLYWITNESS_OFFLINE="1", PYTHONPATH="missing", NODE_OPTIONS="--not-a-real-option"
        )
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-S",
                "-u",
                str(HERE / "research_mcp" / "launch.py"),
                "--node",
                NODE,
                "--home",
                str(cwd / "empty home"),
                "--recording",
                "rain=" + str(cwd / "rain"),
            ],
            input=stream,
            capture_output=True,
            timeout=30,
            check=True,
            cwd=cwd,
            env=env,
        )
        self.assertEqual(proc.stderr, b"")
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([row["id"] for row in replies], list(range(1, len(requests))))
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "polywitness")
        self.assertEqual(replies[1]["result"]["tools"], json.loads(json.dumps(TOOLS)))
        return [row["result"] for row in replies[2:]]

    def test_two_unrelated_processes_and_an_explicit_recording(self):
        with tempfile.TemporaryDirectory(prefix="MCP client ") as d:
            cwd = Path(d)
            recording(cwd / "rain")
            before = inventory(cwd)
            tools = self.session(
                cwd,
                [
                    ("research_status", {}),
                    ("get_wallet_summary", {"address": A}),
                    ("what_changed", dict(source="sample")),
                    ("replay_trade", dict(source="sample")),
                    ("get_book_at", dict(recording="rain", asset="1", t=3250)),
                    (
                        "what_changed",
                        dict(
                            source="readings", before=receipt(NOW - DAY, "5"), after=receipt()
                        ),
                    ),
                ],
            )
            self.assertEqual(tools[0]["structuredContent"]["recordings"], ["rain"])
            self.assertTrue(tools[1]["isError"])
            self.assertIn("offline", tools[1]["content"][0]["text"].lower())
            self.assertEqual(tools[2]["structuredContent"]["delta_usd"], 23)
            self.assertEqual(tools[3]["structuredContent"]["simulation"]["cash"], "-5.1106")
            self.assertEqual(tools[4]["structuredContent"]["book"]["t"], 3250)
            portable = tools[5]["structuredContent"]["after"]
            next_session = self.session(
                cwd,
                [
                    (
                        "what_changed",
                        dict(source="readings", before=portable, after=receipt(NOW + DAY, "4")),
                    )
                ],
            )
            self.assertEqual(next_session[0]["structuredContent"]["delta_usd"], -6)
            self.assertEqual(inventory(cwd), before)

    def test_offline_research_walkthrough(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            before = inventory(folder)
            change, comparison = self.session(
                folder,
                [
                    ("what_changed", dict(source="sample")),
                    (
                        "compare_execution",
                        dict(source="sample", horizon="seconds", fee_bps="100"),
                    ),
                ],
            )
            self.assertEqual(change["structuredContent"]["delta_usd"], 23)
            rows = comparison["structuredContent"]["results"]
            self.assertEqual(rows[0]["scenarios"][0]["match"], "worse")
            self.assertEqual(rows[0]["scenarios"][0]["adverseUsd"], "0.1106")
            self.assertEqual(
                [r["delay_ms"] for r in rows if "unavailable" in r], [1000, 5000, 30000]
            )
            self.assertEqual(inventory(folder), before)
