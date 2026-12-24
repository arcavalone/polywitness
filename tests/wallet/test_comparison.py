"""Separate event-time and venue accounting checks with synthetic local data."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from polywitness.cli import main
from polywitness.mcp.tools import TOOLS, Tools
from polywitness.wallet.collector import collect
from polywitness.wallet.comparison import MAX_CLOCK, Unsupported, comparison, single_basis
from polywitness.wallet.forensics import FEE_ERA, audit
from polywitness.wallet.report import comparison_lines, markdown, render
from polywitness.wallet.verify import verify

from .fakev2 import ADDRESS, CID, position
from .test_accounting import populate
from .test_invariants import buy, combo_case, converted_case

T = FEE_ERA + 100


def ordinary(**changes):
    return dict(
        position(
            "one",
            T,
            outcome="Sun",
            outcome_index=0,
            current_size=10,
            current_value=7,
            current_price=0.7,
            total_pnl=3,
            realized_pnl=0,
            unrealized_pnl=3,
            status="OPEN",
        ),
        **changes,
    )


def study(rows=None, **kw):
    data = dict(
        activity=[buy(token_id="one")],
        positions=[ordinary()] if rows is None else rows,
        closed_positions=[],
        combo_activity=[],
        combo_positions=[],
        events={},
    )
    data.update(kw)
    return data


def evaluate(data, stamp=T, end=T, **fields):
    result = dict(
        coverage={"activity": dict(end=end)},
        claimed_pnl=10,
        complete=True,
        mark_incomplete=False,
        reasons=[],
        converted_events=[],
        ledger=[dict(condition_id=CID, outcome="Sun", residual=10)],
        address=ADDRESS,
    )
    result.update(fields)
    return comparison(result, data["activity"], data, stamp)


def converted(*counts):
    data = converted_case(*counts)
    for i in range(len(counts)):
        data["activity"][i]["timestamp"] = T - len(counts) + 1 + i
    for r in data["positions"]:
        r.update(
            status="REDEEMABLE",
            avg_price=0.1,
            token_id=r["condition_id"] + "-y",
            proxy_wallet=ADDRESS,
            current_value=0,
            realized_pnl=0,
            unrealized_pnl=-1,
            total_pnl=-1,
        )
    for r in data["activity"][len(counts) :]:
        data["positions"].append(
            dict(
                condition_id=r["condition_id"],
                outcome_index=1,
                outcome="No",
                token_id=r["condition_id"] + "-n",
                status="CLOSED",
                last_event_at=T,
                proxy_wallet=ADDRESS,
                current_size=0,
                current_price=1,
                current_value=0,
                realized_pnl=6,
                unrealized_pnl=0,
                total_pnl=6,
            )
        )
    events = audit(**data)["converted_events"]
    assert len(events) == 1
    return study(**data), events


class Comparison(unittest.TestCase):
    def test_estimate_basis(self):
        for complete, expected in ((True, 3), (False, None)):
            with self.subTest(complete=complete):
                result = evaluate(study(), complete=complete)
                self.assertEqual(result["position_pnl"], expected)
                self.assertEqual(
                    result.get("basis"),
                    "Based on the venue's reported position rows and an inferred settlement "
                    "allocation. It cannot confirm the claim.",
                )

    def collected(self, data):
        for p in data.get("positions", []):
            p.pop("proxy_wallet", None)
        venue = populate(data, mirror=True)
        with tempfile.TemporaryDirectory() as home:
            meta = collect(home, ADDRESS, venue.client)
            self.assertTrue(meta["complete"])
            end = meta["activity"]["end"]
            answers = []
            receipts = []
            for stamp in (None, end - 1, end):
                receipt = verify(home, ADDRESS, 10, claim_timestamp=stamp)
                self.assertTrue(receipt["complete"])
                answers.append(receipt.pop("venue_estimate"))
                receipt.pop("claim_check")
                receipts.append(render(receipt))
            self.assertEqual(len(set(receipts)), 1)
            self.assertEqual(
                [r["timing"]["status"] for r in answers],
                ["undated", "different_cutoffs", "same_cutoff"],
            )
            self.assertIsNone(answers[0]["minus_claim"])
            self.assertIsNone(answers[1]["minus_claim"])
            return answers[-1]

    def test_collected_mixed(self):
        data, _ = converted(1, 2)
        result = self.collected(data)
        self.assertAlmostEqual(result["settled_basis"], 4 / 3 + 2.5)
        self.assertAlmostEqual(result["position_pnl"], 10 - 4 / 3 - 2.5)
        self.assertAlmostEqual(result["minus_claim"], -4 / 3 - 2.5)

    def test_collected_foreign_outcome(self):
        data, _ = converted(1, 2)
        data["positions"].append(
            dict(
                data["positions"][2],
                outcome="Maybe",
                outcome_index=0,
                token_id="foreign",
                total_pnl=7,
                realized_pnl=7,
            )
        )
        result = self.collected(data)
        self.assertIsNone(result["position_pnl"])
        self.assertEqual(result.get("unavailable"), "position_coverage")

    def test_collected_combo(self):
        data = combo_case(status="RESOLVED_WIN")
        data["combo_positions"][0].update(
            updated_at_micros=T * 1000000, realized_payout_usdc=10, entry_cost_usdc=4
        )
        estimate = self.collected(data)
        self.assertEqual(estimate["resolved_combos"], 6)
        self.assertEqual(estimate["position_pnl"], 6)
        self.assertEqual(estimate["minus_claim"], -4)
        del data["combo_positions"][0]["entry_cost_usdc"]
        self.assertIsNone(self.collected(data)["position_pnl"])

    def test_missing_weight(self):
        data, events = converted(1)
        del data["positions"][0]["avg_price"]
        result = evaluate(data, ledger=[], converted_events=events)
        self.assertIsNone(result["position_pnl"])
        self.assertEqual(result["unavailable"], "unknown_conversion_weights")
        data["positions"][0]["avg_price"] = 0
        self.assertEqual(evaluate(data, ledger=[], converted_events=events)["settled_basis"], 2)

    def test_weight_price_upper_bound(self):
        data, events = converted(1)
        data["positions"][0]["avg_price"] = 1.1
        result = evaluate(data, ledger=[], converted_events=events)
        self.assertIsNone(result["position_pnl"])
        self.assertEqual(result["unavailable"], "unknown_conversion_weights")

        data["positions"][0]["avg_price"] = 1.0
        result = evaluate(data, ledger=[], converted_events=events)
        self.assertIsNotNone(result["position_pnl"])
        self.assertAlmostEqual(result["settled_basis"], 4 / 3)

    def test_optional_value(self):
        row = ordinary(current_value=None)
        self.assertEqual(evaluate(study([row]))["position_pnl"], 3)
        self.assertIsNone(evaluate(study([row], closed_positions=[row]))["position_pnl"])
        self.assertIsNone(evaluate(study([ordinary(current_size=None)]))["position_pnl"])

    def test_bound_message(self):
        schema = next(t for t in TOOLS if t["name"] == "audit_wallet")
        field = schema["inputSchema"]["properties"]["claim_timestamp"]
        bad = Tools(None).call(
            "audit_wallet", dict(address=ADDRESS, claimed_pnl=0, claim_timestamp=MAX_CLOCK + 1)
        )
        self.assertTrue(bad["isError"])
        self.assertIn(str(MAX_CLOCK), bad["content"][0]["text"])
        self.assertEqual(field.get("maximum"), MAX_CLOCK)

    def test_ordinary_holdings(self):
        for size in ("9.9999", "10.0001"):
            self.assertEqual(evaluate(study([ordinary(current_size=size)]))["position_pnl"], 3)
        for size in ("9.99989", "10.00011", "0"):
            self.assertEqual(
                evaluate(study([ordinary(current_size=size)])).get("unavailable"),
                "holding_mismatch",
            )

    def test_report_clock_range(self):
        result = evaluate(study(), stamp=MAX_CLOCK)
        try:
            lines = comparison_lines(result)
        except (OSError, ValueError, OverflowError) as exc:
            self.fail(f"valid UTC timestamp failed to render: {exc}")
        self.assertIn("9999-12-31T23:59:59+00:00", " ".join(lines))
        self.assertIn(
            "1970-01-01T00:00:01+00:00", " ".join(comparison_lines(evaluate(study(), stamp=1)))
        )

    def test_cutoffs(self):
        result = evaluate(study())
        self.assertEqual(result["position_pnl"], 3)
        self.assertEqual(result["minus_claim"], -7)
        self.assertEqual(result["timing"]["status"], "same_cutoff")
        for t in (None, T + 1):
            other = evaluate(study(), stamp=t)
            self.assertIsNone(other["minus_claim"])
            self.assertEqual(other["position_pnl"], 3)
        early = evaluate(study(), stamp=T - 1)
        self.assertEqual(early["timing"]["positions"]["after_claim"], 1)
        self.assertIsNone(early["position_pnl"])
        self.assertEqual(evaluate(study(), end=T - 1)["timing"]["positions"]["after_end"], 1)
        self.assertIsNone(evaluate(study(), end=T - 1)["position_pnl"])

    def test_clocks(self):
        for field in ("activity", "combo_activity", "combo_positions"):
            with self.subTest(field=field):
                row = {"timestamp": T + 1, "updated_at_micros": (T + 1) * 1_000_000}
                result = evaluate(study(**{field: [row]}))
                self.assertEqual(result["unavailable"], "late_events")
        for clock in (None, 0, False, "bad", 10**18):
            self.assertEqual(
                evaluate(study([ordinary(last_event_at=clock)]))["unavailable"],
                "unknown_clocks",
            )

    def test_duplicates(self):
        a = ordinary(status="REDEEMABLE", current_value=0)
        b = dict(a, status="CLOSED", realized_pnl=3, unrealized_pnl=0)
        test = evaluate(study([a], closed_positions=[b]))
        self.assertEqual((test["position_pnl"], test["duplicate_rows"]), (3, 1))
        for changes in (
            dict(token_id="two"),
            dict(current_size=5),
            dict(outcome="Other"),
            dict(total_pnl=4, realized_pnl=4),
            dict(status="OPEN"),
        ):
            self.assertIsNone(
                evaluate(study([a], closed_positions=[dict(b, **changes)]))["position_pnl"]
            )

    def test_no_partial_total(self):
        for changes in (
            dict(complete=False),
            dict(mark_incomplete=True),
            dict(ledger=[]),
            dict(reasons=[{"reason": "invalid_value"}]),
        ):
            self.assertIsNone(evaluate(study(), **changes)["position_pnl"])
        for changes in (
            dict(proxy_wallet="0x" + "0" * 40),
            dict(total_pnl="NaN"),
            dict(current_size=-1),
            dict(total_pnl=5),
            dict(outcome_index=True),
        ):
            self.assertIsNone(evaluate(study([ordinary(**changes)]))["position_pnl"])
        self.assertIsNone(evaluate(study([]))["position_pnl"])
        result = evaluate(study(), claimed_pnl=999, reasons=[{"reason": "claim_difference"}])
        self.assertEqual(result["position_pnl"], 3)

    def test_conversion(self):
        data, events = converted(2)
        answer = evaluate(data, ledger=[], converted_events=events)
        self.assertEqual(answer["market_rows"], 11)
        self.assertEqual(answer["settled_basis"], 2.5)
        self.assertEqual(answer["position_pnl"], 8.5)
        data["positions"][0]["status"] = "OPEN"
        answer = evaluate(data, ledger=[], converted_events=events)
        self.assertEqual(answer["position_pnl"], 11)
        self.assertEqual(answer["settled_basis"], 0)
        data["events"]["final"]["markets"][-1].pop("active")
        self.assertIsNone(evaluate(data, ledger=[], converted_events=events)["position_pnl"])

    def test_single_input(self):
        data, events = converted(1)
        answer = evaluate(data, ledger=[], converted_events=events)
        self.assertAlmostEqual(answer["settled_basis"], 4 / 3)
        self.assertAlmostEqual(answer["position_pnl"], 4 - 4 / 3)
        data["activity"][1]["timestamp"] = T
        self.assertEqual(
            evaluate(data, ledger=[], converted_events=events)["unavailable"], "ambiguous_order"
        )
        data["activity"][1]["timestamp"] = T - 1
        data["activity"][1]["size"] = 1
        self.assertIsNone(evaluate(data, ledger=[], converted_events=events)["position_pnl"])

    def test_proportional(self):
        row = buy(outcome_index=1, timestamp=T - 5)
        rows = [
            row,
            dict(row, size=5, side="SELL", usdc_size=4, timestamp=T - 4),
            dict(row, size=5, usdc_size=3, timestamp=T - 3),
        ]
        move = dict(type="CONVERSION", size=4, usdc_size=0, timestamp=T)
        self.assertEqual(single_basis(rows, [move]), 2)
        with self.assertRaises(Unsupported):
            single_basis([dict(row, type="SPLIT")], [move])

    def test_combos(self):
        combo = dict(
            combo_condition_id="cb",
            combo_position_id="a",
            updated_at_micros=T * 1000000,
            proxy_wallet=ADDRESS,
            realized_payout_usdc=10,
            entry_cost_usdc=7,
            status="RESOLVED_WIN",
        )
        data = study([], combo_positions=[combo])
        ledger = [dict(combo=True, condition_id="cb", outcome="a")]
        self.assertEqual(evaluate(data, ledger=ledger)["position_pnl"], 3)
        self.assertIsNone(evaluate(data, ledger=[])["position_pnl"])
        self.assertEqual(
            evaluate(study([]), ledger=ledger).get("unavailable"), "combo_coverage"
        )
        combo["status"] = "OPEN"
        self.assertIsNone(evaluate(data, ledger=ledger)["position_pnl"])

    def test_receipt(self):
        with tempfile.TemporaryDirectory() as home:
            data = study()
            del data["positions"][0]["proxy_wallet"]
            venue = populate(data, mirror=True)
            meta = collect(home, ADDRESS, venue.client)
            self.assertTrue(meta["complete"])
            end = meta["activity"]["end"]
            verified = verify(home, ADDRESS, 10, claim_timestamp=end)
            self.assertEqual(verified["venue_estimate"]["minus_claim"], -7)
            self.assertIn("Position estimate 3.00000000", markdown(verified))
            late = verify(home, ADDRESS, 10, claim_timestamp=T - 1)
            self.assertIn("Estimate withheld", markdown(late))
            self.assertEqual([r["reason"] for r in late["reasons"]], ["claim_difference"])
            for result in (verified, late):
                result.pop("venue_estimate")
                result.pop("claim_check")
            self.assertEqual(render(verified), render(late))
            tool = Tools(home)
            args = dict(address=ADDRESS, claimed_pnl=10, claim_timestamp=end)
            self.assertEqual(
                tool.invoke("audit_wallet", args)["venue_estimate"]["position_pnl"], 3
            )
            for invalid in (True, -1, 0, "1", 1.5, 10**12):
                self.assertTrue(
                    tool.call("audit_wallet", dict(args, claim_timestamp=invalid))["isError"]
                )
            with self.assertRaises(ValueError):
                verify(home, ADDRESS, claim_timestamp=T)
            with (
                patch("polywitness.cli.home", return_value=home),
                redirect_stdout(io.StringIO()) as out,
            ):
                self.assertEqual(
                    main(
                        [
                            "wallet",
                            "verify",
                            ADDRESS,
                            "--claimed-pnl",
                            "10",
                            "--claim-timestamp",
                            str(end),
                        ]
                    ),
                    0,
                )
            self.assertEqual(json.loads(out.getvalue())["venue_estimate"]["minus_claim"], -7)
