"""Synthetic public-page fixtures. All transport and wallet data are local."""

import shutil
import unittest
from unittest.mock import Mock

from research_mcp.behavior import behavior, register
from research_mcp.catalog import Problem, check, obj
from research_mcp.engine import Engine
from research_mcp.public import Public

A = "0x" + "a" * 40
B = "0x" + "b" * 40
T = 1_800_000_000
NODE = shutil.which("node")


def fill(t=0, wallet=A, **fields):
    return dict(
        {
            "proxy_wallet": wallet,
            "timestamp": T + t,
            "token_id": "10",
            "condition_id": "0x" + "c" * 64,
            "side": "BUY",
            "price": "0.4567",
            "size": "10",
            "title": "Sample",
        },
        **fields,
    )


class BehaviorTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.public = Public(Mock(), self.client, lambda: (T + 1000) * 1000)

    def test_registration_and_validation_before_reading(self):
        schemas = {}

        def tool(name, description, required, *, public, **fields):
            self.assertTrue(public)
            schemas[name] = obj(required, **fields)

        register(tool)
        self.assertEqual(set(schemas), {"trader_dna", "compare_wallets"})
        check(dict(address=A), schemas["trader_dna"])
        check(dict(address=A, other_address=B, pages=5), schemas["compare_wallets"])
        with self.assertRaises(Problem):
            check(dict(address=A), schemas["compare_wallets"])
        with self.assertRaises(Problem):
            check(dict(address=A, other_address=B), schemas["trader_dna"])
        for args in [
            {},
            dict(address=A, other_address="0x" + "A" * 40),
            dict(address=A, other_address="bad"),
            dict(address=A, pages=True),
            dict(address=A, pages=0),
            dict(address=A, pages=6),
            dict(address=A, cursor="bad"),
        ]:
            with self.assertRaises(Problem):
                behavior(self.public, args)
        self.client.page.assert_not_called()

    def test_loop_and_misattribution_stop_before_calculation(self):
        self.client.page.side_effect = [([fill(i)], c) for i, c in enumerate("xyx")]
        with self.assertRaisesRegex(Problem, "Repeated"):
            behavior(self.public, dict(address=A, pages=3))
        self.public.page = Mock(return_value=dict(kind="trades", address=B))
        with self.assertRaisesRegex(Problem, "different"):
            behavior(self.public, dict(address=A))
        self.public.engine.assert_not_called()

    def test_unidentified_rows_do_not_collapse_distinct_ids_across_pages(self):
        a, b, anon = fill(trade_id="a"), fill(trade_id="b"), fill()
        for rows in ([anon, a, b], [a, anon, b], [b, a, anon]):
            self.client.page.side_effect = [(rows[:1], "more"), (rows[1:], None)]
            sample = behavior(self.public, dict(address=A, pages=2))["samples"][0]
            self.assertEqual((sample["accepted"], sample["duplicates"]), (2, 1))

    def test_conflicting_trade_ids_fail_closed(self):
        self.client.page.return_value = ([fill(trade_id="id"), fill(1, trade_id="id")], None)
        with self.assertRaisesRegex(Problem, "Conflicting"):
            behavior(self.public, dict(address=A))
        self.public.engine.assert_not_called()

    def test_limit_is_per_wallet_and_cursors_do_not_cross(self):
        self.client.page.side_effect = [
            ([fill(i * 50 + j, address) for j in range(50)], str(i))
            for address in [A, B]
            for i in range(5)
        ]
        response = behavior(self.public, dict(address=A, other_address=B, pages=5))
        self.assertEqual(self.client.page.call_count, 10)
        for i, call in enumerate(self.client.page.call_args_list):
            cursor = str(i % 5 - 1) if i % 5 else None
            self.assertEqual(call.args, ("trades", A if i < 5 else B, 50, cursor))
        for sample in response["samples"]:
            self.assertEqual(sample["accepted"], 250)
            self.assertTrue(sample["truncated"])
            self.assertTrue(sample["partial"])

    @unittest.skipUnless(NODE, "Node 22.18+ unavailable")
    def test_real_profile_reports_missing_rows_and_retains_distinct_fills(self):
        self.public.engine = Engine(NODE)
        trade = fill(transaction_hash="batch", trade_id="a", role="maker", is_taker=False)
        self.client.page.side_effect = [
            ([trade, fill(1), fill(2, B), fill(3, is_combo=True)], "next"),
            (
                [
                    trade,
                    fill(1),
                    dict(trade, trade_id="b"),
                    fill(2, price=None),
                    fill(3, price="1"),
                    fill(1001),
                ],
                None,
            ),
        ]
        result = behavior(self.public, dict(address=A, pages=3))
        sample = result["samples"][0]
        self.assertEqual(sample["pages"], 2)
        self.assertEqual(sample["received"], 10)
        self.assertEqual(sample["accepted"], 3)
        self.assertEqual(sample["page_excluded"], 1)
        self.assertEqual(sample["duplicates"], 2)
        self.assertEqual(sample["invalid_or_unsupported"], 4)
        self.assertEqual(sample["excluded"], 7)
        self.assertTrue(sample["partial"])
        self.assertFalse(sample["truncated"])
        p = result["profile"]
        self.assertEqual(p["unknownRole"], 3)
        self.assertEqual(p["notionalUsd"], "13.701")
        self.assertEqual(p["startMs"], T * 1000)
        self.assertEqual(p["endMs"], (T + 1) * 1000)

    @unittest.skipUnless(NODE, "Node 22.18+ unavailable")
    def test_real_comparison_returns_observed_and_shared_bounds(self):
        self.public.engine = Engine(NODE)
        self.client.page.side_effect = [
            ([fill(), fill(1), fill(2)], None),
            ([fill(1, B), fill(3, B)], None),
            ([fill()], None),
            ([fill(1, B)], None),
        ]
        args = dict(address=A, other_address="0x" + "B" * 40)
        result = behavior(self.public, args)
        self.assertEqual(result["samples"][0]["start_ms"], T * 1000)
        self.assertEqual(result["samples"][1]["end_ms"], (T + 3) * 1000)
        c = result["comparison"]
        self.assertEqual(c["startMs"], (T + 1) * 1000)
        self.assertEqual(c["endMs"], (T + 2) * 1000)
        self.assertEqual(c["commonMarketCount"], 1)
        self.assertEqual(c["left"]["count"], 2)
        self.assertEqual(c["right"]["count"], 1)
        result = behavior(self.public, args)
        self.assertIsNone(result["comparison"])
        self.assertIn("No shared", result["notes"][-1])
