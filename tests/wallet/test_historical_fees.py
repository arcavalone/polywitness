"""Timestamped Gamma terms affect role inference, never trade cash."""

import unittest
from decimal import Decimal

from polywitness.wallet.forensics import audit, fee_rates, posture
from polywitness.wallet.report import markdown

from .test_invariants import CID, buy

NOV = 1795219140
JUL = 1783641600


def gamma(rate="0.01", family="politics_fees"):
    return dict(
        outcomes=["Sun", "Fog"],
        outcomePrices=["0.5", "0.5"],
        feesEnabled=True,
        feeType=family,
        feeSchedule=dict(rate=rate, exponent=1, takerOnly=True),
    )


def trade(t, cash, side="BUY"):
    return dict(buy(4, 0.5, timestamp=t), usdc_size=cash, side=side)


class Fees(unittest.TestCase):
    def test_boundary(self):
        rows = [trade(NOV - 1, "2.04"), trade(NOV, "1.99", "SELL")]
        result = audit(rows, {CID: gamma()})
        p = result["posture"]
        self.assertEqual(p["rate_sources"], {"historical": 1, "snapshot": 1})
        self.assertEqual(p["taker"]["count"], 2)
        self.assertEqual(p["schedule_conflicts"], 0)
        self.assertEqual(result["implied_trade_fees"]["estimate"], 0.05)
        self.assertAlmostEqual(result["mark_to_market_net"], -0.05)
        self.assertIn("historical: 1", markdown(dict(result, address="demo", coverage={})))
        other = audit(rows, {CID: dict(gamma(), feeSchedule={})})
        self.assertEqual(other["posture"]["unclassifiable"], 2)
        for key in ("implied_trade_fees", "cash_flow_net", "mark_to_market_net", "floor_net"):
            self.assertEqual(result[key], other[key])

    def test_categories(self):
        for family, rate in (
            ("politics_elections_fees", ".04"),
            ("finance_prices_fees", ".04"),
            ("tech_fees", ".04"),
            ("culture_fees", ".05"),
            ("economics_fees", ".05"),
            ("crypto_fees_v2", ".07"),
            ("sports_fees_v3", ".05"),
        ):
            with self.subTest(family=family):
                self.assertEqual(
                    fee_rates(gamma(".05", family), NOV - 1, None),
                    ((Decimal(rate),), "historical"),
                )
        self.assertEqual(
            posture([trade(NOV - 1, 2)], {CID: gamma(family="unknown")}, 0.01)[
                "unclassifiable"
            ],
            1,
        )

    def test_visibility(self):
        # Identical cash and price, scheduled fee falls from .0001 to .000025.
        rows = [buy(0.01, 0.5, timestamp=t) for t in (NOV - 1, NOV)]
        p = posture(rows, {CID: gamma()})
        self.assertEqual((p["maker"]["count"], p["fee_blind"]), (1, 1))

    def test_sports(self):
        market = {CID: gamma(".03", "sports_fees_v2")}
        rows = [
            trade(JUL - 1, "2.05"),
            trade(JUL, "2.05"),
            trade(JUL + 1, "2.03"),
            trade(JUL - 1, "2.03"),
            buy(0.01, 0.5, timestamp=JUL),
        ]
        p = posture(rows, market)
        self.assertEqual((p["taker"]["count"], p["schedule_conflicts"]), (3, 2))
        self.assertEqual(p["unclassifiable"], 2)

    def test_conflicts(self):
        rows = [trade(NOV, v) for v in ("2.01001", "2.010011", "1.99", "2.04")]
        p = posture(rows, {CID: gamma()})
        self.assertEqual((p["taker"]["count"], p["maker"]["count"]), (1, 0))
        self.assertEqual(p["schedule_conflicts"], 3)
        for market in (gamma(0), {"feesEnabled": False}):
            p = posture([trade(NOV, "2.05"), trade(NOV, 2)], {CID: market}, 0.05)
            self.assertEqual((p["fee_blind"], p["unclassifiable"]), (1, 1))

    def test_bad_metadata(self):
        bad = [
            None,
            "0.01",
            {},
            {"rate": ".01", "exponent": 2},
            {"rate": ".01", "takerOnly": False},
        ]
        bad.extend({"rate": r} for r in (-1, "NaN", "Infinity", True, 2, []))
        markets = [dict(gamma(), feeSchedule=f) for f in bad]
        markets += [
            dict(gamma(), feeRate=0.05),
            dict(gamma(), feesEnabled=False),
            dict(gamma(), feesEnabled="false"),
            dict(feeRate=0.01, fee_rate=0.05),
        ]
        for m in markets:
            with self.subTest(m=m):
                p = posture([trade(NOV, 2)], {CID: m}, 0.01)
                self.assertEqual(p["unclassifiable"], 1)
                self.assertEqual(p["maker"]["count"], 0)

    def test_fixed_inputs(self):
        for info, source in (({"feeRate": ".01"}, "explicit"), ({}, "default")):
            p = posture([trade(NOV - 1, 2)], {CID: info}, 0.05)
            self.assertEqual(p["rate_sources"], {source: 1})
            self.assertEqual(p["maker"]["count"], 1)
