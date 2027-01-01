"""No external receipts or personal data needed."""

import unittest
from decimal import Decimal

from research_mcp.reconcile import audit_bridge, components, frozen_receipt


def receipt():
    return dict(
        activity_dollars=dict(BUY=50, SELL="52.01", MERGE=2, SPLIT=5, CONVERSION=3, REDEEM=1),
        counts=dict(TRADE=2, MERGE=1, SPLIT=1, CONVERSION=1, REDEEM=1),
        rows=6,
        complete=True,
        holes=[],
        position_check=dict(OPEN=1, CLOSED=3, overlap_or_closed_duplicate=1),
        start="2026-08-09T18:00:00Z",
        end="2026-08-09T18:20:00Z",
        asof="2026-08-09T18:19:59Z",
        cash="3.01",
        marked="5.01",
        open_mark=2,
        venue="55.01",
        dedup_position_sum=55,
        marked_gap=-50,
        dedup_gap="-.01",
        raw_trade_delta=0,
        missing_positions=0,
        orphan_count=0,
    )


class AccountingTests(unittest.TestCase):
    def test_no_silent_truncation_past_microseconds(self):
        for field in ("start", "end", "asof"):
            for fraction in (".0000001", ",000000900", ".1234567"):
                with self.subTest(field=field, fraction=fraction):
                    data = receipt()
                    data[field] = "2026-08-09T18:20:00" + fraction + "Z"
                    with self.assertRaisesRegex(ValueError, "microsecond"):
                        frozen_receipt(data)

    def test_subsecond_clock_gaps_never_look_aligned(self):
        for clock, gap in (("59.999999", "-0.000001"), ("59.5", "-0.5")):
            row = frozen_receipt(dict(receipt(), asof=f"2026-08-09T18:19:{clock}Z"))
            self.assertEqual(row["cutoff_seconds"], Decimal(gap))
            self.assertFalse(row["same_cutoff"])
        aligned = frozen_receipt(dict(receipt(), asof="2026-08-09T19:20:00+01:00"))
        self.assertTrue(aligned["same_cutoff"])

    def test_net_and_signed_cash(self):
        r = frozen_receipt(receipt())
        self.assertFalse(r["material"])
        self.assertEqual(r["cash"], Decimal("3.01"))
        self.assertEqual(r["cutoff_seconds"], -1)
        self.assertTrue(r["overlap"])
        self.assertTrue(r["conversions"])
        above = frozen_receipt(
            dict(receipt(), venue="55.010001", marked_gap="-50.000001", dedup_gap="-.010001")
        )
        self.assertTrue(above["material"])
        self.assertFalse(above["position_material"])

    def test_unsafe_inputs(self):
        for change in [
            dict(holes=[[1, 2]]),
            dict(counts={}),
            dict(complete=1),
            dict(rows=7),
            dict(start="2026-08-09"),
            dict(asof="yesterday"),
            dict(open_mark="NaN"),
            dict(marked=8),
            dict(cash=0),
            dict(activity_dollars={"ignored": 3}),
            dict(venue=True),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                frozen_receipt(dict(receipt(), **change))

    def test_refunds_are_already_net(self):
        r = components(
            dict(
                position_pnl="3.0000005",
                realized_pnl=5,
                unrealized_pnl="-2",
                fees_paid="0.2",
                fees_refunded="1.2",
                economic_pnl=6,
                wallet_income=3,
            )
        )
        self.assertEqual(r["net_fee_debit_usd"], "-0.200000")
        self.assertEqual(r["position_less_components_usd"], "0.000001")
        self.assertEqual(r["economic_less_position_and_income_usd"], "-0.000001")
        self.assertIsNone(components(dict(position_pnl=1))["position_less_components_usd"])

    def test_verifier_vetoes_take_precedence(self):
        result = dict(
            venue_estimate=dict(timing=dict(status="same_cutoff"), position_pnl=8),
            complete=True,
            reasons=[],
            incomplete_walk_warning=False,
            mark_incomplete=False,
            floor_net=2,
            mark_value=3,
            mark_to_market_net=5,
            claimed_pnl=7,
            cash_flow_net=5,
            share_weighted_net=None,
            ordinary_reconciliation=dict(cash_flow_net=1, share_weighted_net=1),
        )
        bridge = audit_bridge(result)
        self.assertEqual(bridge["ordinary_less_share_method_usd"], "0.000000")
        self.assertEqual(bridge["marked_less_claim_usd"], "-2.000000")
        self.assertEqual(bridge["positions_less_claim_usd"], "1.000000")
        for change in [
            dict(mark_incomplete=True),
            dict(complete=False),
            dict(incomplete_walk_warning=True),
            dict(venue_estimate=dict(timing=dict(status="late_events"))),
        ]:
            b = audit_bridge(dict(result, **change))
            self.assertFalse(b["eligible_for_comparison"])
            self.assertIsNone(b["marked_less_claim_usd"])
