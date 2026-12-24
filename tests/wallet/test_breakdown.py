"""Follow totals to markets and rows, compare claims, and save the result as a page."""

import io
import json
import os
import re
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stdout
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from polywitness.cli import main
from polywitness.demo.generate import wallet
from polywitness.wallet import notices
from polywitness.wallet.breakdown import (
    NET_LINES,
    Trace,
    balances_differ,
    breakdown,
    held_since,
    settled_at,
)
from polywitness.wallet.claim import check
from polywitness.wallet.collector import collect
from polywitness.wallet.forensics import audit
from polywitness.wallet.ledger import audited
from polywitness.wallet.page import page
from polywitness.wallet.report import markdown
from polywitness.wallet.verify import verified_snapshot, verify

from .fakev2 import ADDRESS, CID
from .test_accounting import populate
from .test_comparison import T, converted, ordinary, study
from .test_invariants import buy, combo_case, redeem_combo

HTML = Path(__file__).parents[2] / "src/polywitness/web/static/index.html"


def collected(data, complete=True):
    """Audit a snapshot collected from an offline venue."""
    for row in data.get("positions", []):
        row.pop("proxy_wallet", None)
    venue = populate(data, mirror=True)
    with tempfile.TemporaryDirectory() as home:
        assert collect(home, ADDRESS, venue.client)["complete"] is complete
        trace = Trace()
        result, activity = verified_snapshot(home, ADDRESS, trace=trace)
    return result, activity, trace


class Breakdown(unittest.TestCase):
    def reconcile(self, result, activity, trace):
        detail = result["cash_by_market"]
        self.assertTrue(detail["agrees"])
        parts = [m["cash"] for m in detail["markets"]] + [o["cash"] for o in detail["other"]]
        self.assertAlmostEqual(sum(parts), result["floor_net"], places=8)
        value = sum(m["open_value"] for m in detail["markets"])
        self.assertAlmostEqual(value, result["mark_value"], places=8)
        for line in NET_LINES:
            cash = detail["lines"].get(line, {"cash": 0})["cash"]
            self.assertAlmostEqual(cash, result[line], places=8, msg=line)
        # Rows on screen must add up to the amounts beside them.
        ledger = audited(result, activity, trace)[1]
        self.assertEqual(len(trace.counted), len(activity))
        for line, part in detail["lines"].items():
            self.assertEqual(len(ledger.select(line=line)), part["rows"], line)
        self.assertEqual(len(ledger.select(line="left_out")), detail["left_out_rows"])
        for market in detail["markets"]:
            rows = ledger.select(market=market["condition_id"])
            self.assertGreaterEqual(len(rows), market["rows"] + market["left_out"])
        return detail

    def test_ordinary(self):
        rows = [
            buy(token_id="one"),
            dict(buy(5, 0.5), side="SELL", token_id="one", usdc_size=2.5, timestamp=T),
            dict(type="REWARD", timestamp=T, usdc_size=3, transaction_hash="0xr"),
        ]
        detail = self.reconcile(*collected(study(activity=rows)))
        [market] = detail["markets"]
        self.assertEqual((market["paid"], market["received"]), (4, 2.5))
        self.assertEqual(market["condition_id"], CID)
        self.assertEqual(detail["lines"]["rewards"], dict(cash=3, rows=1, inferred=0))
        self.assertNotIn("rewards", [o["line"] for o in detail["other"]])

    def test_converted(self):
        data, _ = converted(1, 2)
        detail = self.reconcile(*collected(data))
        [release] = detail["other"]
        self.assertEqual(release["line"], "conversion_releases")
        self.assertTrue(release["event_slug"])
        self.assertEqual(release["rows"], 2)
        self.assertGreater(release["cash"], 0)
        self.assertEqual({m["kind"] for m in detail["markets"]}, {"converted"})

    def test_converted_holdings(self):
        data, _ = converted(1, 2)
        result, activity, trace = collected(data)
        [event] = result["converted_events"]
        for token in event["tokens"]:
            token.update(held=0, price=0, mark=0)
        event["tokens"][0].update(held=2, price=0.25, mark=0.5)
        result["mark_value"] = 0.5
        empty = dict(positions=[], closed_positions=[], markets={})
        detail = breakdown(result, trace, activity, empty)
        self.assertEqual(sum(m["open_value"] for m in detail["markets"]), 0.5)
        self.assertTrue(detail["agrees"])

    def test_combo(self):
        data = combo_case(status="RESOLVED_WIN")
        detail = self.reconcile(*collected(data))
        self.assertIn("combo", {m["kind"] for m in detail["markets"]})

    def test_inferred_payout(self):
        data = redeem_combo(combo_case(), both=False)
        detail = self.reconcile(*collected(data))
        self.assertEqual(detail["lines"]["payouts"]["rows"], 0)
        self.assertEqual(detail["lines"]["payouts"]["inferred"], 1)
        self.assertEqual(sum(m["inferred"] for m in detail["markets"]), 1)

    def test_left_out(self):
        rows = [
            buy(token_id="one"),
            dict(type="MYSTERY", condition_id="0xother", timestamp=T, size=1, usdc_size=9),
            dict(type="MYSTERY", timestamp=T, size=1, usdc_size=9),
        ]
        # The venue has no quote for the unknown market.
        detail = self.reconcile(*collected(study(activity=rows), complete=False))
        self.assertEqual(detail["left_out_rows"], 2)
        self.assertEqual(detail["unidentified_rows"], 1)
        left = {m["condition_id"]: m["left_out"] for m in detail["markets"]}
        self.assertEqual(left, {CID: 0, "0xother": 1})

    def test_disagreement(self):
        from polywitness.wallet import verify as module

        original = module.audit

        def lossy(*args, **kwargs):
            result = original(*args, **kwargs)
            kwargs["trace"].markets[CID]["paid"] += 1
            return result

        with patch.object(module, "audit", lossy):
            result, _, _ = collected(study())
        self.assertFalse(result["cash_by_market"]["agrees"])
        self.assertEqual(check(result, 3, T)["reason"], "incomplete_history")

    def test_settlement_time(self):
        market = dict(
            closed=True, closedTime="1970-01-01 00:01:40.5+00", outcomePrices='["1", "0"]'
        )
        self.assertEqual(settled_at(market), 100.5)
        self.assertEqual(settled_at(dict(market, outcomePrices=[0, 1])), 100.5)
        for value in (None, 5, "soon", "2026-01-01 00:01:40"):
            self.assertIsNone(settled_at(dict(market, closedTime=value)))
        for prices in (None, "[", '["0.6", "0.4"]', "[0, 0]", "[]", [0.5, 0.5]):
            self.assertIsNone(settled_at(dict(market, outcomePrices=prices)), prices)
        for closed in (False, None, "true"):
            self.assertIsNone(settled_at(dict(market, closed=closed)))
        self.assertIsNone(settled_at({}))

    def test_settled_market(self):
        markets = {
            CID: dict(
                closed=True,
                closedTime="1970-01-01 00:01:40+00",
                outcomes=["Sun", "Rain"],
                outcomePrices=[1, 0],
            )
        }

        def closing(rows, combo=False, **snapshots):
            trace = Trace()
            result = audit(rows, markets, trace=trace, **snapshots)
            if combo:
                result["ledger"][0]["combo"] = True
            empty = dict(positions=[], closed_positions=[], markets=markets)
            return breakdown(result, trace, rows, empty)["markets"][0]["settled_at"]

        self.assertEqual(closing([buy()]), 100)
        self.assertIsNone(closing([buy()], combo=True))
        markets[CID]["closed"] = False
        self.assertIsNone(closing([buy()]))

    def test_every_line_is_checked(self):
        def agrees(change):
            trace = Trace()
            rows = [buy(), dict(type="REWARD", timestamp=T, usdc_size=3)]
            result = audit(rows, trace=trace)
            change(trace)
            empty = dict(positions=[], closed_positions=[], markets={})
            return breakdown(result, trace, rows, empty)["agrees"]

        self.assertTrue(agrees(lambda trace: None))
        self.assertFalse(agrees(lambda trace: trace.lines["rewards"].update(received=1)))
        self.assertFalse(agrees(lambda trace: trace.counted.__setitem__(0, "sells")))
        self.assertFalse(agrees(lambda trace: trace.counted.__setitem__(1, None)))

        def balanced(trace):
            for line, side in (("buys", "paid"), ("sells", "received")):
                trace.lines[line][side] += 5
                trace.markets[CID][side] += 5

        self.assertFalse(agrees(balanced))

    def test_uncovered_shares(self):
        # Buying ten later does not explain where the first ten came from.
        sale = dict(buy(10, 0.0005), side="SELL", usdc_size=0.005, timestamp=T - 1)
        rows = [buy(), sale]
        rows[0]["timestamp"] = T
        for row in rows:
            row["token_id"] = "one"
        data = study(activity=rows, rows=[])
        result, _, _ = collected(data)
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["cash_by_market"]["uncovered"], 1)
        end = result["coverage"]["activity"]["end"]
        for claimed in (-3.995, 100):
            self.assertEqual(check(result, claimed, end)["reason"], "missing_source")

    def test_converted_balances(self):
        data, _ = converted(1, 2)
        result, _, _ = collected(data)
        end = result["coverage"]["activity"]["end"]
        net = result["mark_to_market_net"]
        for market in result["cash_by_market"]["markets"]:
            self.assertLessEqual(market["held_since"], end)
        self.assertEqual(check(result, net, end)["verdict"], "consistent")
        for clock in (end + 1, None):
            changed = json.loads(json.dumps(result, default=float))
            changed["cash_by_market"]["markets"][0]["held_since"] = clock
            for claimed in (net, 10**6):
                found = check(changed, claimed, end)
                self.assertEqual(found["reason"], "later_balances")
        self.assertEqual(held_since([dict(last_event_at=5), dict(last_event_at=7)]), 7)
        # An empty balance needs no date, but a dated one still counts.
        empty = dict(current_size=0, last_event_at=0)
        self.assertEqual(held_since([]), 0)
        self.assertEqual(held_since([empty]), 0)
        self.assertEqual(held_since([empty, dict(current_size=0, last_event_at=9)]), 9)
        self.assertEqual(held_since([dict(current_size="0.0", last_event_at=None)]), 0)
        for size in (
            dict(current_size=1),
            dict(current_size="x"),
            dict(current_size=1, last_event_at="5"),
            {},
        ):
            self.assertIsNone(held_since([dict(last_event_at=5), size]))

    def test_burned_legs_without_a_balance(self):
        data, _ = converted(1, 2)
        kept = [r for r in data["positions"] if r["current_size"] != 0]
        self.assertLess(len(kept), len(data["positions"]))
        data["positions"] = kept
        result, _, _ = collected(data)
        self.assertEqual(result["reasons"], [])
        end = result["coverage"]["activity"]["end"]
        answer = check(result, result["mark_to_market_net"], end)
        self.assertEqual(answer["verdict"], "consistent")

    def test_balances_differ(self):
        def differ(price=0.7, held=10, end=T, extra=(), tolerance=0.01, **row):
            found = dict(condition_id=CID, outcome="Sun", last_event_at=T, **row)
            lot = dict(condition_id=CID, outcome="Sun", residual=held, price=price)
            snapshots = dict(positions=[found, *extra], closed_positions=[])
            result = dict(ledger=[lot], tolerance=tolerance)
            return balances_differ(result, snapshots, set(), end)

        self.assertEqual(differ(current_size=10), 0)
        self.assertEqual(differ(current_size=10.0001), 0)
        self.assertEqual(differ(current_size=10.0002), 1)
        self.assertEqual(differ(current_size=20), 1)
        self.assertEqual(differ(current_size=0), 1)
        self.assertEqual(differ(current_size=0, price=None), 1)
        # Worthless shares, a later change and a missing size prove nothing.
        self.assertEqual(differ(current_size=0, price=0), 0)
        self.assertEqual(differ(current_size=20, end=T - 1), 0)
        self.assertEqual(differ(), 0)
        # A small negative balance means none.
        self.assertEqual(differ(current_size=-25, held=0), 0)
        older = dict(condition_id=CID, outcome="Sun", last_event_at=T - 9, current_size=3)
        self.assertEqual(differ(current_size=10, extra=[older]), 0)
        self.assertEqual(differ(current_size="10"), 0)
        for size in ("abc", True, "nan", [10]):
            self.assertEqual(differ(current_size=size), 1, size)
            self.assertEqual(differ(current_size=size, price=0), 1, size)
        # Extra worthless shares may have cost up to one USDC each.
        self.assertEqual(differ(current_size=20, price=0), 1)
        self.assertEqual(differ(current_size=20, price=0, tolerance=None), 1)
        self.assertEqual(differ(current_size=20, price=0, tolerance=425), 0)
        # Two balances for one moment contradict each other. A row without one does not.
        same = dict(condition_id=CID, outcome="Sun", last_event_at=T)
        self.assertEqual(differ(current_size=20, extra=[dict(same, current_size=10)]), 1)
        self.assertEqual(differ(current_size=10, extra=[dict(same, current_size=10)]), 0)
        self.assertEqual(differ(current_size=20, extra=[same]), 1)
        # The venue lists shares that no recorded row explains.
        unknown = dict(condition_id=CID, outcome="Fog", last_event_at=T, current_size=20)
        self.assertEqual(differ(current_size=10, extra=[unknown]), 1)

    def test_holding_missing_from_the_venue(self):
        def differ(held, price=0.7, skipped=(), **options):
            lot = dict(condition_id=CID, outcome="Sun", residual=held, price=price)
            result = dict(ledger=[lot], tolerance=0.01)
            empty = dict(positions=[], closed_positions=[])
            return balances_differ(result, empty, set(skipped), T, **options)

        self.assertEqual(differ(10), 1)
        self.assertEqual(differ(10, listed=False), 0)
        self.assertEqual(differ(10, skipped=[CID]), 0)
        self.assertEqual(differ(10, price=0), 0)
        # The feed leaves out holdings under 0.1 share.
        self.assertEqual(differ(0.0999), 0)
        self.assertEqual(differ(0.11), 1)
        result, _, _ = collected(study(rows=[]))
        end = result["coverage"]["activity"]["end"]
        self.assertEqual(check(result, 3, end)["reason"], "balances_differ")

    def test_unexplained_balance(self):
        data = study()
        data["positions"][0].update(current_size=20, last_event_at=T)
        result, _, _ = collected(data)
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["cash_by_market"]["balances_differ"], 1)
        end = result["coverage"]["activity"]["end"]
        for claimed in (3, 10):
            self.assertEqual(check(result, claimed, end)["reason"], "balances_differ")
        text = Tags(page(result)).text
        self.assertIn("balance for some shares differs", text)
        self.assertIn("incomplete, see the warnings", text)

    def test_redemption(self):
        redeem = dict(buy(10, 0.7, token_id="one"), type="REDEEM", timestamp=T, usdc_size=7)
        rows = [buy(token_id="one", timestamp=T - 1), redeem]
        detail = self.reconcile(*collected(study(activity=rows, rows=[])))
        self.assertEqual((detail["lines"]["payouts"]["rows"], detail["left_out_rows"]), (1, 0))

    def test_dust_needs_no_price(self):
        def unpriced(shares):
            trace = Trace()
            result = audit([buy()], trace=trace)
            result["ledger"][0].update(residual=shares, price=None)
            empty = dict(positions=[], closed_positions=[], markets={})
            return breakdown(result, trace, [buy()], empty)["markets"][0]["unpriced"]

        self.assertFalse(unpriced(5e-07))
        self.assertTrue(unpriced(2e-06))


class Claims(unittest.TestCase):
    def setUp(self):
        self.result, _, _ = collected(study())
        self.end = self.result["coverage"]["activity"]["end"]

    def answer(self, claimed, when, result=None):
        found = check(result or self.result, claimed, when)
        return found["verdict"], found["reason"]

    def test_verdicts(self):
        # Ten shares cost 4 and are marked at 7, so prices allow -4 to 6.
        self.assertEqual(self.answer(3, self.end), ("consistent", None))
        self.assertEqual(self.answer("3.005", self.end), ("consistent", None))
        self.assertEqual(self.answer(3.5, self.end), ("cannot_tell", "open_prices"))
        self.assertEqual(self.answer(-4, self.end), ("cannot_tell", "open_prices"))
        self.assertEqual(self.answer(-4.02, self.end), ("different", None))
        self.assertEqual(self.answer(6.02, self.end), ("different", None))
        found = check(self.result, 7, self.end)
        self.assertEqual((found["lowest"], found["highest"], found["difference"]), (-4, 6, -4))

    def test_time(self):
        latest = self.result["venue_estimate"]["timing"]["activity"]["latest"]
        self.assertLess(latest, self.end)
        self.assertEqual(self.answer(3, None), ("cannot_tell", "no_time"))
        self.assertEqual(self.answer(3, self.end + 1), ("cannot_tell", "after_snapshot"))
        self.assertEqual(self.answer(3, latest), ("consistent", None))
        self.assertEqual(self.answer(3, latest - 1), ("cannot_tell", "later_activity"))
        for when in (0, -1, 1.5, True, 10**12):
            with self.subTest(when=when), self.assertRaises(ValueError):
                check(self.result, 3, when)

    def test_unusable_data(self):
        def changed(**fields):
            return dict(self.result, **fields)

        timing = json.loads(json.dumps(self.result["venue_estimate"]["timing"]))
        timing["activity"]["unknown"] = 1
        late = json.loads(json.dumps(self.result["venue_estimate"]["timing"]))
        late["activity"]["after_end"] = 1
        for result, reason in (
            (changed(complete=False), "incomplete_history"),
            (changed(reasons=[dict(reason="unmatched_shares")]), "incomplete_history"),
            (changed(mark_incomplete=True), "missing_prices"),
            (changed(venue_estimate=dict(timing=timing)), "unknown_clocks"),
            (changed(venue_estimate=dict(timing=late)), "later_activity"),
        ):
            for claimed in (3, 1000):
                with self.subTest(reason=reason, claimed=claimed):
                    self.assertEqual(
                        self.answer(claimed, self.end, result), ("cannot_tell", reason)
                    )
        detail = json.loads(json.dumps(self.result["cash_by_market"], default=float))
        detail["markets"][0]["unpriced"] = True
        found = self.answer(3, self.end, changed(cash_by_market=detail))
        self.assertEqual(found, ("cannot_tell", "missing_prices"))
        reasons = [dict(reason="claim_difference")]
        self.assertEqual(self.answer(1000, self.end, changed(reasons=reasons))[0], "different")
        for claimed in ("x", None, float("nan"), "1e400", True):
            with self.subTest(claimed=claimed):
                found = check(self.result, claimed, self.end)
                self.assertEqual(found["reason"], "invalid_claim")
                self.assertIsNone(found["claimed_pnl"])

    def test_settled_market(self):
        # A settled price is certain only if the market closed before the claim.
        detail = json.loads(json.dumps(self.result["cash_by_market"]))
        detail["markets"][0].update(open_value=10, settled_at=self.end - 10)
        result = dict(self.result, cash_by_market=detail, mark_to_market_net=6)
        found = check(result, 3, self.end)
        self.assertEqual((found["lowest"], found["highest"]), (6, 6))
        self.assertEqual(found["verdict"], "different")
        detail["markets"][0]["settled_at"] = self.end + 1
        self.assertEqual(self.answer(3, self.end, result), ("cannot_tell", "open_prices"))

    def test_rounding(self):
        # 0.1 + 0.2 as floats is slightly more than 0.3. The cent boundary is inclusive.
        rows = [buy(1, 0.1, token_id="one"), buy(1, 0.2, token_id="one", timestamp=T)]
        result, _, _ = collected(study(activity=rows, rows=[ordinary(current_size=2)]))
        result = dict(result, mark_incomplete=False, reasons=[], complete=True)
        detail = json.loads(json.dumps(result["cash_by_market"], default=float))
        detail["markets"][0].update(unpriced=False, open_shares=0, open_value=0)
        result.update(cash_by_market=detail, mark_to_market_net=result["floor_net"])
        self.assertNotEqual(result["floor_net"], -0.3)
        self.assertEqual(self.answer("-0.29", self.end, result)[0], "consistent")
        self.assertEqual(self.answer("-0.2899", self.end, result)[0], "different")

    def test_notes(self):
        notes = check(self.result, 3, self.end)["notes"]
        self.assertIn("prices saved when the wallet was collected", " ".join(notes))
        self.assertEqual(len(notes), 1)
        self.assertEqual(check(self.result, 1000, self.end)["notes"], [])
        rows = [
            buy(token_id="one"),
            dict(type="REWARD", timestamp=T, usdc_size=3, transaction_hash="0xr"),
        ]
        result, _, _ = collected(study(activity=rows))
        self.assertIn("Rewards", " ".join(check(result, 3, self.end)["notes"]))
        result, _, _ = collected(converted(1, 2)[0])
        self.assertIn("converted", " ".join(check(result, 3, self.end)["notes"]))

    def test_receipts(self):
        with tempfile.TemporaryDirectory() as home:
            address = wallet(home)
            plain = verify(home, address)
            end = plain["coverage"]["activity"]["end"]
            self.assertNotIn("claim_check", plain)
            self.assertNotIn("Claim check", markdown(plain))
            result = verify(home, address, plain["mark_to_market_net"], claim_timestamp=end)
            self.assertEqual(result["claim_check"]["verdict"], "consistent")
            self.assertIn("**Consistent.**", markdown(result))
            self.assertIn("| `Rain by noon?` |", markdown(result))
            self.assertIn("prices saved when the wallet was collected", markdown(result))

    def test_one_tolerance(self):
        # Both answers in one receipt come from the same comparison.
        rows = [buy(1, 0.1, token_id="one"), buy(1, 0.2, token_id="one", timestamp=T)]
        held = ordinary(current_size=2)
        del held["proxy_wallet"]
        venue = populate(study(activity=rows, rows=[held]), mirror=True)
        with tempfile.TemporaryDirectory() as home:
            collect(home, ADDRESS, venue.client)
            plain = verify(home, ADDRESS)
            end = plain["coverage"]["activity"]["end"]
            net = Decimal(str(round(plain["mark_to_market_net"], 6)))
            for gap in ("0.009999", "0.01", "0.0100004", "0.010001", "0.02"):
                for claimed in (net + Decimal(gap), net - Decimal(gap)):
                    result = verify(home, ADDRESS, str(claimed), claim_timestamp=end)
                    same = result["claim_check"]["verdict"] == "consistent"
                    self.assertEqual(result["claim_differs"], not same, claimed)
                    self.assertEqual(same, Decimal(gap) < Decimal("0.010001"), claimed)


class Tags(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.names = Counter()
        self.attributes = Counter()
        self.text = ""
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.names[tag] += 1
        self.attributes.update(name for name, _ in attrs)

    def handle_data(self, data):
        self.text += data


class SavedPage(unittest.TestCase):
    def result(self, title="Rain by noon?"):
        rows = [buy(token_id="one", title=title)]
        return collected(study(activity=rows))[0]

    def test_contents(self):
        result = self.result()
        end = result["coverage"]["activity"]["end"]
        result["claim_check"] = check(result, 100, end)
        tags = Tags(page(result, ledger="abc123"))
        for part in (
            ADDRESS,
            "Status: complete",
            "abc123",
            "Different",
            "Claimed 100.00 USDC",
            "Rain by noon?",
            "Marked net3.00",
            "Cash floor-4.00",
            "Closed positions",
            "Not affiliated",
            "Warnings",
        ):
            self.assertIn(part, tags.text)
        self.assertNotIn("Synthetic", tags.text)
        self.assertIn("Synthetic demo data", page(result, synthetic=True))

    def test_figures(self):
        rows = [
            buy(token_id="one", timestamp=T - 2),
            dict(buy(5, 0.6, token_id="one", timestamp=T - 1), side="SELL"),
            dict(type="REWARD", timestamp=T, size=1, usdc_size=2.5),
            dict(type="MYSTERY", timestamp=T, size=1, usdc_size=9),
        ]
        result = collected(study(activity=rows, rows=[]))[0]
        result["unpriced"] = dict(result["unpriced"], count=1)
        text = Tags(page(result)).text
        for part in (
            "Sales13.00",
            "Purchases1-4.00",
            "Cash floor-1.00",
            "Not part of the total",
        ):
            self.assertIn(part, text)
        self.assertIn("2.50", text.split("Not part of the total")[1])
        self.assertIn("without a price are not included", text)
        self.assertRegex(text, r"1 (saved )?rows? ")
        self.assertNotIn("combo feed", text)

    def test_converted_figures(self):
        result = collected(converted(1, 2)[0])[0]
        [release] = result["cash_by_market"]["other"]
        text = Tags(page(result)).text
        self.assertIn(f"{release['cash']:,.2f}", text)
        self.assertRegex(text, r"(?i)conversion release")

    def test_inferred_payout(self):
        text = Tags(page(collected(redeem_combo(combo_case(), both=False))[0])).text
        self.assertIn("0 + 1 inferred", text)
        self.assertIn("comes from the combo feed", text)
        self.assertIn(" (1 inferred)", text)

    def test_claim_text(self):
        result = self.result()
        end = result["coverage"]["activity"]["end"]
        for claimed, when, said in (
            (3, end, "Claimed 3.00 USDC at 20"),
            (3, None, "Claimed 3.00 USDC. The claim has no time."),
            ("x", end, "Cannot tell The claimed amount"),
        ):
            result["claim_check"] = check(result, claimed, when)
            text = " ".join(Tags(page(result)).text.split())
            self.assertIn(said, text.replace("Cannot tellThe", "Cannot tell The"))
            self.assertEqual("The match does not show" in text, (claimed, when) == (3, end))
        result["claim_check"] = check(result, 5, end)
        self.assertIn("Possible results", Tags(page(result)).text)

    def test_unexplained_sale(self):
        result = self.result()
        result["cash_by_market"]["uncovered"] = 1
        text = Tags(page(result)).text
        self.assertIn("without a recorded source", text)
        self.assertIn("incomplete, see the warnings", text)

    def test_missing_claim(self):
        with tempfile.TemporaryDirectory() as home:
            address = wallet(home)
            self.assertIn("claim_check", verify(home, address, 5))
            self.assertNotIn("claim_check", verify(home, address))

    def test_command_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            path = str(Path(tmp) / "result.html")
            with redirect_stdout(out):
                main(["wallet", "report", "--demo", "--claimed-pnl", "5", "--out", path])
            self.assertIsNotNone(json.loads(out.getvalue())["claim_check"])

    def test_untrusted_text(self):
        title = "<script>alert(1)</script><img src=x onerror=y>\"'&\u202egnp"
        text = page(self.result(title))
        tags = Tags(text)
        self.assertIn("<script>alert(1)</script><img src=x onerror=y>\"'&gnp", tags.text)
        self.assertNotIn("\u202e", text)
        for name in ("script", "img", "link", "iframe", "a", "form"):
            self.assertEqual(tags.names[name], 0, name)
        self.assertFalse({"src", "href", "onerror", "srcset"} & tags.attributes.keys())
        self.assertIn("default-src 'none'", text)
        self.assertNotRegex(text, r"https?://|url\(|@import")

    def test_incomplete(self):
        result = self.result()
        result.update(complete=False, reasons=[dict(reason="partial_walk", endpoint="trades")])
        text = Tags(page(result)).text
        self.assertIn("incomplete, see the warnings", text)
        self.assertIn("Trade history: Collection is incomplete.", text)
        result.update(complete=True, reasons=[], mark_incomplete=True)
        self.assertIn("incomplete, see the warnings", Tags(page(result)).text)

    def test_claim_does_not_change_the_status(self):
        with tempfile.TemporaryDirectory() as home:
            address = wallet(home)
            end = verify(home, address)["coverage"]["activity"]["end"]
            result = verify(home, address, 10**6, claim_timestamp=end)
        self.assertEqual([r["reason"] for r in result["reasons"]], ["claim_difference"])
        text = Tags(page(result)).text
        self.assertIn("Status: complete", text)
        self.assertIn("WarningsNone.", text)

    def test_disagreement(self):
        result = self.result()
        result["cash_by_market"]["agrees"] = False
        text = Tags(page(result)).text
        self.assertIn("incomplete, see the warnings", text)
        self.assertIn("do not add up", text)

    def test_excluded_cash(self):
        reason = dict(
            reason="conversion_unverified",
            event_slug="race",
            excluded_rows=3,
            paid=1200,
            received=None,
        )
        result = self.result()
        result["reasons"] = [reason]
        self.assertIn(
            "Event race: 3 rows left out, paid 1,200.00 USDC, received unknown.",
            Tags(page(result)).text,
        )

    def test_damaged_values(self):
        result = self.result("half \ud83d title")
        result["coverage"]["activity"]["end"] = 10**12
        text = page(result)
        self.assertIn("half ? title", text)
        self.assertIn("up to Unknown", text)
        markdown(result).encode("utf8")

    def test_ambiguous_markets(self):
        result = self.result()
        [market] = result["cash_by_market"]["markets"]
        result["cash_by_market"]["markets"] = [
            dict(market, condition_id="0xa1", unpriced=True, open_value=2),
            dict(market, condition_id="0xa2", unpriced=True, open_value=0),
        ]
        text = Tags(page(result)).text
        self.assertIn("Rain by noon? (0xa1)", text)
        self.assertIn("2.00, some unpriced", text)
        self.assertIn("Rain by noon? (0xa2)4.000.00-4.00No price", text)

    def test_many_markets(self):
        result = self.result()
        [market] = result["cash_by_market"]["markets"]
        markets = [dict(market, condition_id=str(i), title=f"M{i}.") for i in range(203)]
        result["cash_by_market"]["markets"] = markets
        text = Tags(page(result)).text
        self.assertIn("M199.", text)
        self.assertNotIn("M200.", text)
        self.assertIn("3 other markets12.000.00-12.0021.009.00", text)

    def test_warning_text_matches_dashboard(self):
        html = HTML.read_text(encoding="utf8")
        reasons = html.split("const walletReasons = {")[1].split("};")[0]
        found = re.findall(r"(\w+): \['([^']*)', '([^']*)'\]", reasons)
        self.assertEqual({k: (a, b) for k, a, b in found}, notices.REASONS)
        sources = html.split("const walletSources = {")[1].split("};")[0]
        self.assertEqual(dict(re.findall(r"(\w+): '([^']*)'", sources)), notices.SOURCES)

    def test_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            address = wallet(Path(tmp))
            end = verify(tmp, address)["coverage"]["activity"]["end"]

            def run(*options):
                out = io.StringIO()
                with (
                    patch.dict(os.environ, POLYWITNESS_HOME=tmp, POLYWITNESS_OFFLINE="1"),
                    redirect_stdout(out),
                ):
                    self.assertEqual(main(["wallet", *options]), 0)
                return json.loads(out.getvalue())

            out = Path(tmp) / "result.html"
            claim = ("--claimed-pnl", "500", "--claim-timestamp", str(end))
            result = run("report", address, "--out", str(out), *claim)
            self.assertEqual(result["claim_check"]["verdict"], "different")
            text = out.read_text(encoding="utf8")
            self.assertIn("Different", text)
            self.assertNotIn("Synthetic", text)
            run("report", "--demo", "--out", str(out))
            text = out.read_text(encoding="utf8")
            self.assertIn("Synthetic demo data", text)
            self.assertNotIn("Claim check", text)
            table = Path(tmp) / "rows.csv"
            cid = "0x" + "0" * 63 + "2"
            found = run("ledger", address, "--market", cid, "--out", str(table))
            self.assertEqual(found["matched"], found["rows"])
            found = run("ledger", address, "--market", "0xno", "--out", str(table))
            self.assertEqual(found["matched"], 0)
