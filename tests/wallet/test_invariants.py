import json
import random
import unittest
from decimal import Decimal

from polywitness.wallet.forensics import (
    FEE_ERA,
    Lot,
    allocate,
    audit,
    implied_fee,
    posture,
    visible,
)

from .fakev2 import CID


def event(kind, size, amount, name="", **extra):
    return dict(
        {
            "condition_id": CID,
            "outcome": name,
            "type": kind,
            "size": size,
            "usdc_size": amount,
            "timestamp": FEE_ERA,
            "outcome_index": 9,
        },
        **extra,
    )


def buy(n=10, p=0.4, name="Sun", **kwargs):
    return event("TRADE", n, round(p * n, 8), name, side="BUY", price=p, **kwargs)


MARKETS = {CID: {"outcomes": ["Sun", "Fog"], "outcomePrices": [0.7, 0.3], "fee_rate": 0.02}}


class Ledger(unittest.TestCase):
    def test_wire_names(self):
        from polywitness.wallet.normalize import normalize

        row = buy()
        row["conditionId"] = row.pop("condition_id")
        reasons = audit([row])["reasons"]
        self.assertIn("invalid_value", [r["reason"] for r in reasons])
        self.assertEqual(normalize(row)["condition_id"], "")
        raw = dict(usdcSize=1, transactionHash="example")
        self.assertEqual(normalize(raw), dict(raw, condition_id="", outcome=""))
        self.assertEqual(audit([buy(conditionId=123)])["reasons"], [])

    def test_redeem_order(self):
        from polywitness.wallet.forensics import order

        row = event("REDEEM", 1, 1, token_id="4")
        self.assertEqual(order(row), order(dict(row, token_id="5")))

    def test_composite(self):
        rows = [
            buy(token_id="1"),
            event("REDEEM", 10, 10, "Sun", condition_id="\\x" + CID[2:].upper(), token_id=""),
        ]
        expected = json.dumps(audit(rows, MARKETS), sort_keys=True)
        rng = random.Random(33)
        for i in range(24):
            for row in rows:
                row["token_id"] = str(rng.randrange(100)) if i else ""
            self.assertEqual(expected, json.dumps(audit(rows, MARKETS), sort_keys=True))
        self.assertEqual(audit(rows)["floor_net"], 6)

    def test_malformed(self):
        result = audit([buy(), event("REDEEM", 10, "unknown")], MARKETS)
        self.assertTrue(result["incomplete_walk_warning"])
        self.assertEqual(result["reasons"][0]["reason"], "malformed_activity")
        self.assertEqual(result["winner_count"], 0)

    def test_split(self):
        # Split 10, merge 4. Six shares on each side are worth 6 together.
        ans = audit([event("SPLIT", 10, 10), event("MERGE", 4, 4)], MARKETS)
        self.assertEqual([r["residual"] for r in ans["ledger"]], [6, 6])
        self.assertEqual(ans["floor_net"], -6)
        self.assertAlmostEqual(ans["cash_flow_net"], 0)
        self.assertAlmostEqual(ans["share_weighted_net"], 0)

    def test_order(self):
        rows = [
            buy(timestamp=1),
            buy(p=0.3, name="Fog", timestamp=2),
            event("MERGE", 6, 6, timestamp=3),
        ]
        expected = audit(rows)
        self.assertEqual([r["residual"] for r in expected["ledger"]], [4, 4])
        rng = random.Random(15)
        for i in range(21):
            rows.reverse() if not i else rng.shuffle(rows)
            with self.subTest(sequence=i):
                self.assertEqual(audit(rows), expected)

    def test_redeem(self):
        # A payout at 0.7 for ten shares gives 7 against cost 4.
        rows = [buy(), event("REDEEM", 10, 7)]
        result = audit(rows, MARKETS)
        self.assertEqual(result["floor_net"], 3)
        self.assertEqual(result["winner_count"], 1)
        self.assertEqual(result["mark_value"], 0)
        for count in (1, 10, 50):
            more = rows + [event("REDEEM", 1, 0, "Fog")] * count
            self.assertEqual(audit(more, MARKETS)["winner_count"], 1)
            extra = audit(more, MARKETS)
            for key in ("payouts", "winners", "ledger", "cash_flow_net", "share_weighted_net"):
                self.assertEqual(extra[key], result[key])
            self.assertEqual(len(extra["reasons"]), count)

    def test_zero_redeem_loss(self):
        rows = [buy(token_id="1")]
        market = {CID: {"outcomePrices": {"Sun": 0}, "fee_rate": 0.02}}
        before = audit(rows, market)
        rows.append(
            event("REDEEM", 10, 0, "Sun", token_id="", condition_id="\\x" + CID[2:].upper())
        )
        result = audit(rows, market)
        self.assertEqual((result["realized"], result["unrealized"]), (-4, 0))
        self.assertEqual((result["winner_count"], result["payouts"]), (0, 0))
        self.assertFalse(result["incomplete_walk_warning"])
        self.assertNotIn("skipped_zero_redeems", result)
        (lot,) = result["ledger"]
        self.assertEqual((lot["redeemed"], lot["residual"], lot["basis"]), (10, 0, 0))
        for key in (
            "floor_net",
            "cash_flow_net",
            "mark_to_market_net",
            "share_weighted_net",
            "posture",
        ):
            self.assertEqual(result[key], before[key])

    def test_zero_redeem_split_merge(self):
        rows = [event("SPLIT", 10, 10), event("MERGE", 4, 4), event("REDEEM", 6, 0)]
        market = {CID: {"outcomePrices": {"Sun": 1, "Fog": 0.005}}}
        result = audit(rows, market)
        self.assertEqual(result, audit(rows[::-1], market))
        self.assertEqual([r["residual"] for r in result["ledger"]], [0, 6])
        self.assertEqual(result["winners"], [])
        self.assertEqual((result["floor_net"], result["mark_value"]), (-6, 6))
        self.assertEqual(result["cash_flow_net"], result["share_weighted_net"])
        self.assertFalse(result["incomplete_walk_warning"])
        market[CID]["outcomePrices"]["Sun"] = 0
        ambiguous = audit(rows, market)
        self.assertTrue(ambiguous["incomplete_walk_warning"])
        self.assertEqual(ambiguous["reasons"][0]["matching_legs"], ["Fog", "Sun"])
        self.assertEqual([r["residual"] for r in ambiguous["ledger"]], [6, 6])

    def test_zero_redeem_excess(self):
        for name in ("Sun", ""):
            rows = [buy(), event("REDEEM", 4, 0, name), event("REDEEM", 8, 0, name)]
            result = audit(rows, {CID: {"outcomePrices": {"Sun": 0}}})
            self.assertTrue(result["incomplete_walk_warning"])
            self.assertEqual(result["ledger"][0]["redeemed"], 10)
            self.assertEqual(result["cash_flow_net"], result["share_weighted_net"])
            self.assertEqual(result["reasons"][0]["reason"], "unplaced_redeem")
            self.assertEqual(result["reasons"][0]["shares"], 2)

    def test_partial_blank_payout(self):
        rows = [buy(1, name="Rain"), buy(5, name="Dry"), event("REDEEM", 3, 3)]
        result = audit(rows, {CID: {"outcomePrices": {"Rain": 1, "Dry": 0}}})
        self.assertEqual(result["winners"], [(CID, "Rain")])
        self.assertEqual(result["payouts"], 3)
        self.assertEqual(result["ledger"][0]["residual"], 5)
        self.assertIn(
            dict(reason="unplaced_redeem", condition_id=CID, shares=2, amount=2),
            result["reasons"],
        )
        self.assertTrue(result["incomplete_walk_warning"])

    def test_ambiguous_blank_payout(self):
        result = audit([buy(), buy(name="Fog"), event("REDEEM", 3, 1.5)])
        self.assertEqual(result["winners"], [])
        self.assertEqual(result["payouts"], 1.5)
        self.assertIn(
            dict(reason="unplaced_redeem", condition_id=CID, shares=3, amount=1.5),
            result["reasons"],
        )
        self.assertEqual([lot["realized"] for lot in result["ledger"]], [0, 0])
        self.assertTrue(result["incomplete_walk_warning"])

    def test_sole_residual(self):
        result = audit([buy(), event("REDEEM", 10, 10)])
        self.assertEqual(result["winners"], [(CID, "Sun")])
        self.assertEqual(result["realized"], 6)
        self.assertFalse(result["incomplete_walk_warning"])

    def test_sole_leg_price_conflict(self):
        from polywitness.wallet.report import markdown

        rows = [buy(3, name="Rain"), event("REDEEM", 3, 3)]
        result = audit(rows, {CID: {"outcomePrices": {"Rain": 0}}})
        self.assertTrue(result["incomplete_walk_warning"])
        self.assertEqual(result["winners"], [])
        self.assertEqual(result["payouts"], 3)
        self.assertEqual(result["ledger"][0]["residual"], 3)
        self.assertIn(
            dict(
                reason="redeem_price_conflict",
                condition_id=CID,
                outcome="Rain",
                venue_price=0,
                payout_per_share=1,
                shares=3,
                amount=3,
            ),
            result["reasons"],
        )
        receipt = markdown(dict(result, address="demo", coverage={}))
        self.assertIn("redeem_price_conflict", receipt)
        self.assertIn("Rain", receipt)
        self.assertIn("venue price", receipt)
        named = [rows[0], dict(rows[1], outcome="Rain")]
        labelled = audit(named, {CID: {"outcomePrices": {"Rain": 0}}})
        self.assertEqual(labelled["reasons"], result["reasons"])
        for price in (None, 0.995, 1):
            valid = audit(rows, {CID: {"outcomePrices": {"Rain": price}}})
            self.assertFalse(valid["incomplete_walk_warning"])
            self.assertEqual(valid["winners"], [(CID, "Rain")])

    def test_multiple_matching_payouts(self):
        rows = [buy(name="Fog"), buy(name="Rain"), event("REDEEM", 3, 1.5)]
        result = audit(rows, {CID: {"outcomePrices": {"Rain": 0.5, "Fog": 0.5}}})
        self.assertEqual(result["winners"], [])
        self.assertEqual(result["payouts"], 1.5)
        self.assertTrue(result["incomplete_walk_warning"])
        self.assertEqual([r["redeemed"] for r in result["ledger"]], [0, 0])
        reason = result["reasons"][0]
        self.assertEqual(reason["reason"], "unplaced_redeem")
        self.assertEqual(reason.get("matching_legs"), ["Fog", "Rain"])
        self.assertEqual((reason["shares"], reason["amount"]), (3, 1.5))

    def test_payout_tolerance(self):
        rows = [buy(3, name="Rain"), buy(5, name="Dry"), event("REDEEM", 3, 3)]
        for price in (0.999, 0.995, 0.994):
            result = audit(rows, {CID: {"outcomePrices": {"Rain": price, "Dry": 0}}})
            self.assertEqual(result["winners"], [(CID, "Rain")] if price >= 0.995 else [])
            self.assertEqual(result["incomplete_walk_warning"], price < 0.995)

    def test_fractional_redemption(self):
        rows = [
            buy(0.3, name="Rain"),
            event("TRADE", 0.1, 0.04, "Rain", side="SELL"),
            event("REDEEM", 0.2, 0.2),
        ]
        result = audit(rows, {CID: {"outcomePrices": {"Rain": 1}}})
        self.assertFalse(result["incomplete_walk_warning"], result["reasons"])
        self.assertEqual(result["winners"], [(CID, "Rain")])
        self.assertAlmostEqual(result["cash_flow_net"], result["share_weighted_net"])
        rows[-1]["size"] += 1e-6
        self.assertTrue(audit(rows)["incomplete_walk_warning"])

    def test_fractional_allocation_ignores_roundoff(self):
        key = CID, "Rain"
        held = 0.3 - 0.1
        parts, _ = allocate(CID, "", 0.2, 0.2, {key: Lot(bought=held)}, {key: 1})
        self.assertEqual(parts, [("Rain", Decimal(str(held)), 0.2)])

    def test_one_microshare_shortfall(self):
        sold = event("TRADE", 2.100001, 0.84, "Sun", side="SELL", price=0.4)
        result = audit([buy(2.1), sold], MARKETS)
        self.assertIn("unmatched_shares", [reason["reason"] for reason in result["reasons"]])

    def test_many_fills_leave_only_one_redeemable_leg(self):
        rows = [buy(1.1, name="Fog")] * 10_000
        rows.extend(
            [
                # A real sub-microshare residual must also stay ineligible.
                buy(0.0000001, name="Fog"),
                event("TRADE", 11_000, 4_400, "Fog", side="SELL", price=0.4),
                buy(1),
                event("REDEEM", 1, 1),
            ]
        )
        prices = {CID: {"outcomePrices": {"Fog": 1, "Sun": 1}}}
        result = audit(rows, prices)
        self.assertEqual(result["winners"], [(CID, "Sun")])
        self.assertNotIn("unplaced_redeem", [reason["reason"] for reason in result["reasons"]])

    def test_submicroshare_diagnostics(self):
        for delta, warns in (
            (1.4e-9, False),
            (0.0000009, False),
            (0.000001, True),
            (0.000002, True),
        ):
            shares = 1 + delta
            for kind in ("shortfall", "redemption", "unpriced"):
                with self.subTest(delta=delta, kind=kind):
                    if kind == "shortfall":
                        sold = event("TRADE", shares, 0.4, "Sun", side="SELL", price=0.4)
                        result = audit([buy(1), sold], MARKETS)
                        warnings = [reason["reason"] for reason in result["reasons"]]
                        self.assertEqual("unmatched_shares" in warnings, warns)
                        self.assertEqual(result["ledger"][0]["residual"], -delta)
                        self.assertEqual(result["floor_net"], 0)
                    elif kind == "redemption":
                        payout = shares * 0.7
                        result = audit([buy(1), event("REDEEM", shares, payout)], MARKETS)
                        warnings = [reason["reason"] for reason in result["reasons"]]
                        self.assertEqual("unplaced_redeem" in warnings, warns)
                        self.assertEqual(result["ledger"][0]["redeemed"], 1)
                        self.assertEqual(result["payouts"], payout)
                    else:
                        sold = event("TRADE", 1, 0.4, "Sun", side="SELL", price=0.4)
                        result = audit([buy(shares), sold])
                        self.assertEqual(
                            result["unpriced"], dict(count=int(warns), shares=delta)
                        )
                        self.assertEqual(result["mark_incomplete"], warns)
                        self.assertEqual(result["ledger"][0]["residual"], delta)
                        marked = audit([buy(shares), sold], MARKETS)
                        self.assertEqual(marked["mark_value"], delta * 0.7)

    def test_marks(self):
        # Ten cost 4. Sell four for 2.4, remaining six at 0.7 contribute 4.2.
        rows = [buy(), event("TRADE", 4, 2.4, "Sun", side="SELL", price=0.6)]
        ans = audit(rows, MARKETS)
        self.assertAlmostEqual(ans["floor_net"], -1.6)
        self.assertAlmostEqual(ans["mark_to_market_net"], 2.6)
        self.assertAlmostEqual(ans["realized"], 0.8)
        self.assertAlmostEqual(ans["mark_to_market_net"] - ans["floor_net"], 4.2)
        rows[-1]["price"] = 0.05
        self.assertAlmostEqual(audit(rows, MARKETS)["mark_value"], 4.2)
        missing = audit(rows)
        self.assertEqual(missing["unpriced"], dict(count=1, shares=6))
        self.assertTrue(missing["mark_incomplete"])

    def test_worthless(self):
        for redeemable, value, expected in [
            (False, 0, 7),
            (True, 3, 7),
            (True, 0, 0),
            (False, 3, 7),
        ]:
            pos = dict(
                condition_id=CID,
                outcome="Sun",
                redeemable=redeemable,
                current_value=value,
                current_price=0.7,
            )
            self.assertEqual(audit([buy()], positions=[pos])["mark_value"], expected)

    def test_reconcile(self):
        for out in (
            event("REDEEM", 12, 12, "Sun"),
            event("TRADE", 12, 12, "Sun", side="SELL", price=1),
            event("MERGE", 12, 12),
        ):
            result = audit([buy(), out], MARKETS)
            self.assertTrue(result["incomplete_walk_warning"])
            self.assertEqual(
                {r["reason"] for r in result["reasons"]},
                {"unmatched_shares", "net_disagreement"},
            )
        rng = random.Random(37)
        for _ in range(80):
            n = rng.randint(1, 100)
            rows = [
                buy(n),
                buy(n, 0.3),
                event("TRADE", n, n * 0.6, "Sun", side="SELL", price=0.6),
            ]
            r = audit(rows, MARKETS)
            self.assertAlmostEqual(r["cash_flow_net"], r["share_weighted_net"])
            self.assertFalse(r["incomplete_walk_warning"])

    def test_separate_cash(self):
        rows = [
            buy(),
            event("REWARD", 0, 2),
            event("MAKER_REBATE", 0, 3),
            event("TAKER_REBATE", 0, 4),
            event("FEE", 0, 1),
        ]
        reference = audit(rows, MARKETS)
        extras = {
            "YIELD": "yield_income",
            "REFERRAL_REWARD": "referral_rewards",
            "TIP": "tips_received",
            "DEPOSIT": "deposits",
            "WITHDRAWAL": "withdrawals",
        }
        for amount, kind in enumerate(extras, 1):
            rows.extend([event(kind, 0, amount, condition_id="", side="IN")] * 2)
        result = audit(rows, MARKETS)
        for amount, key in enumerate(extras.values(), 1):
            self.assertEqual(result.get(key), amount * 2)
        for key in (
            "floor_net",
            "mark_to_market_net",
            "share_weighted_net",
            "gross_volume",
            "reasons",
            "rewards",
            "rebates",
            "fees",
            "posture",
            "ledger",
            "tolerance",
        ):
            self.assertEqual(result[key], reference[key])
        self.assertFalse(result["incomplete_walk_warning"])

    def test_combo_positions(self):
        from polywitness.wallet.report import markdown

        combo = "0x03" + "0" * 60
        flagged = "0x" + "0" * 62 + "cd"
        normal = buy()
        reference = audit([normal], MARKETS)
        self.assertEqual(reference["floor_net"], -4)
        self.assertEqual(reference["cash_flow_net"], 3)
        self.assertEqual(reference["reasons"], [])

        activity = [
            normal,
            buy(condition_id=combo),
            event("TRADE", 2, 0.7, "Sun", condition_id=combo, side="SELL", price=0.5),
            buy(condition_id=flagged),
            event("REDEEM", 1, 0.8, condition_id=flagged, is_combo=True),
        ]
        cash = [
            event("REWARD", 0, 2, condition_id=combo),
            event("DEPOSIT", 0, 3, condition_id=flagged),
        ]
        for value in (4, None, -1):
            with self.subTest(value=value):
                activity[1]["usdc_size"] = value
                expected = audit([normal, *cash], MARKETS)
                result = audit([*activity, *cash], MARKETS)
                warning = dict(
                    reason="combo_excluded",
                    conditions=sorted([combo, flagged]),
                    excluded_rows=4,
                    paid=8 if value == 4 else None,
                    received=1.5,
                )
                self.assertEqual(result.pop("reasons"), [warning])
                self.assertTrue(result.pop("incomplete_walk_warning"))
                expected.pop("reasons")
                expected.pop("incomplete_walk_warning")
                self.assertEqual(result, expected)
                self.assertIn(
                    "Combo positions excluded", markdown(result | {"reasons": [warning]})
                )

    def test_invalid_cash(self):
        for kind in ("YIELD", "REFERRAL_REWARD", "TIP", "DEPOSIT", "WITHDRAWAL"):
            for value in (None, -1, "NaN", True):
                with self.subTest(kind=kind, value=value):
                    row = event(kind, 0, value, condition_id="", side="IN")
                    if value is None:
                        row.pop("usdc_size")
                    result = audit([row])
                    self.assertTrue(result["incomplete_walk_warning"])
                    for key in (
                        "yield_income",
                        "referral_rewards",
                        "tips_received",
                        "deposits",
                        "withdrawals",
                    ):
                        self.assertEqual(result.get(key), 0)

    def test_outgoing_tip(self):
        for side in ("OUT", None, "in"):
            result = audit([event("TIP", 0, 2, condition_id="", side=side)])
            self.assertEqual(
                result["reasons"],
                [dict(reason="unsupported_activity_type", type="TIP", amount=2)],
            )
            self.assertEqual(result.get("tips_received"), 0)
            self.assertTrue(result["incomplete_walk_warning"])

    def test_cash_on_excluded_condition(self):
        for kind in ("UNKNOWN", "CONVERSION"):
            with self.subTest(kind=kind):
                rows = [buy(), event(kind, 1, 1), event("DEPOSIT", 0, 50)]
                result = audit(rows, MARKETS)
                self.assertEqual(result["deposits"], 50)
                self.assertEqual(result["buys"], 0)
                self.assertEqual(result["ledger"], [])
                warning = result["reasons"][0]
                self.assertEqual(warning["excluded_rows"], 2)
                self.assertEqual(warning["usdc"], 5)

                extra = {
                    "WITHDRAWAL": "withdrawals",
                    "YIELD": "yield_income",
                    "REFERRAL_REWARD": "referral_rewards",
                    "TIP": "tips_received",
                    "REWARD": "rewards",
                    "MAKER_REBATE": "rebates",
                    "FEE": "fees",
                }
                rows.extend(event(t, 0, n, side="IN") for n, t in enumerate(extra, 1))
                rows.append(event("DEPOSIT", 0, "invalid"))
                with_bad_cash = audit(rows, MARKETS)
                self.assertEqual(with_bad_cash["reasons"][0], warning)
                self.assertEqual(with_bad_cash["reasons"][1]["reason"], "invalid_value")
                self.assertEqual([with_bad_cash[k] for k in extra.values()], list(range(1, 8)))
                self.assertEqual(with_bad_cash["floor_net"], 0)

    def test_unsupported(self):
        for kind in (
            "DIRECTIONAL_SPLIT",
            "DIRECTIONAL_MERGE",
            "THRESHOLD_COMPOSE",
            "THRESHOLD_DECOMPOSE",
            "TIP",
            "UNKNOWN",
        ):
            rows = [
                buy(),
                event(kind, 1, 2, side="OUT"),
                event(kind, 1, 1, side="OUT"),
                event("MIGRATION", 0, 3, condition_id=""),
            ]
            rows.extend(
                event(k, 0, 4, condition_id="") for k in ("REWARD", "REBATE", "DEPOSIT")
            )
            result = audit(rows, MARKETS)
            self.assertEqual(
                result["reasons"],
                [
                    dict(
                        reason="unsupported_activity_type",
                        condition_id=CID,
                        types=[kind],
                        excluded_rows=3,
                        usdc=7,
                    ),
                    dict(reason="unsupported_activity_type", type="MIGRATION", amount=3),
                ],
            )
            self.assertTrue(result["incomplete_walk_warning"])
            self.assertEqual(result["unsupported_conversion"], [])
            self.assertEqual(result["ledger"], [])
            self.assertEqual(result["buys"], 0)
            self.assertEqual([result[k] for k in ("rewards", "rebates", "deposits")], [4, 4, 4])
        result = audit(
            [
                buy(),
                event("NEW", 1, "bad"),
                event("MIGRATION", 0, 3),
                buy(condition_id="other"),
            ],
            MARKETS,
        )
        self.assertEqual(
            result["reasons"][0],
            dict(
                reason="unsupported_activity_type",
                condition_id=CID,
                types=["MIGRATION", "NEW"],
                excluded_rows=3,
                usdc=None,
            ),
        )
        self.assertEqual(result["buys"], 4)

    def test_cash_report(self):
        from polywitness.wallet.report import markdown

        text = markdown(audit([event("YIELD", 0, 3)]))
        for key in (
            "yield_income",
            "referral_rewards",
            "tips_received",
            "deposits",
            "withdrawals",
        ):
            self.assertIn(f"| {key} (outside the nets) |", text)
        self.assertIn("yield_income (outside the nets) | 3.00000000", text)
        self.assertIn("five minutes before the walk began", text)
        self.assertIn("coverage shows the end", text)

    def test_conversion(self):
        rows = [buy(), event("CONVERSION", 3, 3)]
        result = audit(rows, MARKETS)
        self.assertEqual(result["unsupported_conversion"], [CID])
        self.assertEqual([x["reason"] for x in result["reasons"]], ["unsupported_conversion"])
        self.assertEqual(result["cash_flow_net"], 0)
        self.assertEqual(result["share_weighted_net"], 0)
        lines = audit([event(k, 0, 2) for k in ["TAKER_REBATE", "FEE", "REWARD"]])
        self.assertEqual(
            [lines[k] for k in ("rebates", "fees", "rewards", "floor_net")], [2, 2, 2, 0]
        )

    def test_conversion_totals_unusable(self):
        from polywitness.wallet.report import markdown

        result = audit([buy(), event("CONVERSION", 3, 3)], MARKETS)
        self.assertTrue(result["mark_incomplete"])
        self.assertIn("reconstructed totals are unusable", markdown(result))
        ordinary = audit([buy()], MARKETS)
        self.assertFalse(ordinary["mark_incomplete"])
        self.assertEqual(ordinary["mark_to_market_net"], 3)
        self.assertEqual(ordinary["reasons"], [])
        self.assertNotIn("unusable", markdown(ordinary))

    def test_conversion_without_condition(self):
        cash = {
            "DEPOSIT": "deposits",
            "WITHDRAWAL": "withdrawals",
            "YIELD": "yield_income",
            "REFERRAL_REWARD": "referral_rewards",
            "TIP": "tips_received",
        }
        rows = [event(kind, 0, n, condition_id="", side="IN") for n, kind in enumerate(cash, 1)]
        conversion = event("CONVERSION", 1, 2)
        conversion.pop("condition_id")
        result = audit([conversion, *rows, event("CONVERSION", 1, "bad", condition_id="")])
        self.assertEqual([result[k] for k in cash.values()], list(range(1, 6)))
        self.assertEqual(result["unsupported_conversion"], [])
        self.assertTrue(result["mark_incomplete"])
        self.assertEqual(result["floor_net"], 0)
        self.assertEqual(
            result["reasons"],
            [
                dict(
                    reason="unsupported_conversion",
                    type="CONVERSION",
                    amount=value,
                    why="no_condition",
                )
                for value in (2, None)
            ],
        )


CERTIFIED = frozenset(("activity", "events", "positions", "closed_positions"))


def converted_case(*counts):
    markets = [
        dict(
            conditionId=cid,
            active=cid != "reserve",
            outcomes=["Yes", "No"],
            negRiskMarketID="RISK",
        )
        for cid in ("a", "b", "c", "reserve")
    ]
    record = dict(slug="final", markets=markets, negRiskAugmented=True, negRiskMarketID="risk")
    rows = [
        event("CONVERSION", 10, 10 * (k - 1), condition_id="risk", event_slug="final")
        for k in counts
    ]
    positions = []
    for i, cid in enumerate("abc"):
        burned = 10 * sum(i < k for k in counts)
        if burned:
            rows.append(buy(burned, name="No", condition_id=cid, outcome_index=1))
        held = len(counts) * 10 - burned
        if held:
            positions.append(
                dict(
                    condition_id=cid,
                    outcome_index=0,
                    outcome="Yes",
                    current_size=held,
                    current_price=0.5,
                    last_event_at=1,
                )
            )
    return dict(
        activity=rows, positions=positions, events={"final": record}, certified=CERTIFIED
    )


class Conversions(unittest.TestCase):
    def test_accounted(self):
        for counts, floor, mark, release in [
            ((1,), -4, 10, 0),
            ((2,), 2, 5, 10),
            ((1, 3), 4, 10, 20),
        ]:
            with self.subTest(counts=counts):
                data = converted_case(*counts)
                data["activity"].extend(
                    [
                        event("REWARD", 0, 4, condition_id="a"),
                        event("MAKER_REBATE", 0, 3, condition_id="b"),
                    ]
                )
                result = audit(**data)
                self.assertEqual(result["reasons"], [])
                self.assertEqual(result["floor_net"], floor)
                self.assertEqual(result["mark_value"], mark)
                self.assertEqual(result["cash_flow_net"], floor + mark)
                self.assertEqual(result["conversion_releases"], release)
                self.assertEqual(result["rewards"], 4)
                self.assertEqual(result["rebates"], 3)
                self.assertEqual(result["ledger"], [])
                self.assertFalse(result["mark_incomplete"])
                self.assertEqual(result["unsupported_conversion"], [])
                self.assertEqual(result["implied_trade_fees"]["covered"], max(counts))
                item = result["converted_events"][0]
                self.assertEqual(
                    [
                        item[k]
                        for k in (
                            "questions",
                            "inactive",
                            "augmented",
                            "conversions",
                            "amount",
                            "released",
                            "released_from_balances",
                            "net",
                        )
                    ],
                    [3, 1, True, len(counts), len(counts) * 10, release, release, floor + mark],
                )
                self.assertEqual(len(item["tokens"]), 6)
                self.assertEqual(
                    {c["check"] for c in item["checks"] if c["passed"]},
                    {f"C{i}" for i in range(1, 10)},
                )

    def test_event_cash_and_ordinary(self):
        data = converted_case(1)
        ordinary = [buy()]
        data["activity"].extend(
            ordinary
            + [
                event("SPLIT", 4, 4, condition_id="a"),
                event("MERGE", 1, 1, condition_id="a"),
                event("REDEEM", 3, 3, condition_id="a", outcome_index=0),
                event("REDEEM", 3, 0, condition_id="a", outcome_index=1),
                event("REDEEM", 4, 2, condition_id="b", outcome_index=0),
                event(
                    "TRADE",
                    2,
                    1,
                    "Yes",
                    condition_id="b",
                    side="SELL",
                    outcome_index=0,
                    price=0.5,
                ),
            ]
        )
        data["positions"][0]["current_size"] = 4
        result = audit(**data, markets=MARKETS)
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["converted_events"][0]["floor"], -1)
        self.assertEqual(result["converted_events"][0]["mark"], 7)
        self.assertEqual(result["cash_flow_net"], 9)
        self.assertEqual(result["winners"], [("a", "Yes"), ("b", "Yes")])
        other = audit(ordinary, MARKETS)
        for k in ("realized", "unrealized", "share_weighted_net"):
            self.assertIsNone(result[k])
        self.assertEqual(
            result["ordinary_reconciliation"],
            dict(
                {
                    k: other[k]
                    for k in (
                        "realized",
                        "unrealized",
                        "cash_flow_net",
                        "share_weighted_net",
                        "tolerance",
                    )
                },
                converted_events_excluded=1,
            ),
        )
        data["activity"].append(event("REDEEM", 2, 2, "Fog"))
        self.assertIn(
            "net_disagreement", [r["reason"] for r in audit(**data, markets=MARKETS)["reasons"]]
        )

    def test_ordinary_check_uses_its_own_volume(self):
        from polywitness.wallet.report import markdown

        data = converted_case(2)
        for row in data["activity"]:
            row["size"] *= 100_000
            row["usdc_size"] *= 100_000
        for row in data["positions"]:
            row["current_size"] *= 100_000
        ordinary = [buy(50_000), event("REDEEM", 0.2, 0.2, "Fog")]
        reference = audit(ordinary, MARKETS)
        self.assertIn("net_disagreement", [reason["reason"] for reason in reference["reasons"]])

        data["activity"].extend(ordinary)
        result = audit(**data, markets=MARKETS)

        self.assertEqual(len(result["converted_events"]), 1)
        self.assertEqual(result["gross_volume"], 820_000.2)
        self.assertEqual(result["tolerance"], 1e-6 * result["gross_volume"])
        self.assertIn("net_disagreement", [reason["reason"] for reason in result["reasons"]])
        self.assertEqual(result["ordinary_reconciliation"]["tolerance"], reference["tolerance"])
        self.assertIn("disagree beyond the 0.02000020 USDC tolerance", markdown(result))

    def reject(self, data, check):
        result = audit(**data)
        self.assertFalse(result["converted_events"])
        self.assertEqual(result["ledger"], [])
        self.assertEqual(result["implied_trade_fees"]["covered"], 0)
        self.assertTrue(result["mark_incomplete"])
        self.assertIn("risk", result["unsupported_conversion"])
        for line in (
            "floor_net",
            "buys",
            "sells",
            "splits",
            "merges",
            "payouts",
            "conversion_releases",
            "mark_value",
        ):
            self.assertEqual(result[line], 0)
        warnings = [r for r in result["reasons"] if r["reason"] == "conversion_unverified"]
        self.assertTrue(warnings)
        warning = warnings[0]
        self.assertEqual(warning["event_slug"], "final")
        self.assertEqual(warning["excluded_rows"], len(data["activity"]))
        self.assertIn(check, [c["check"] for c in warning["checks"] if not c["passed"]])
        if check in ("C4", "C6"):
            self.assertIn("rerun collect", warning["note"])
        return warning

    def test_identity_and_questions(self):
        for field in ("event", "market", "single", "label", "duplicate"):
            with self.subTest(field=field):
                data = converted_case(1)
                record = data["events"]["final"]
                markets = record["markets"]
                if field == "event":
                    record.update(negRiskMarketID="other")
                if field == "market":
                    markets[1].update(negRiskMarketID="other")
                if field == "single":
                    markets[0]["active"] = markets[1]["active"] = False
                if field == "label":
                    markets[0].update(outcomes=["No", "Yes"])
                if field == "duplicate":
                    markets.append(markets[0])
                self.reject(data, "C1" if field in ("event", "market") else "C2")
        data = converted_case(1)
        data["activity"].append(dict(data["activity"][0], event_slug="other"))
        self.assertFalse(audit(**data)["converted_events"])

    def test_release(self):
        for size, cash in ((0, 0), (10, 0.02), (10, 30)):
            with self.subTest(size=size, cash=cash):
                data = converted_case(1)
                data["activity"][0].update(size=size, usdc_size=cash)
                failure = self.reject(data, "C3")
                self.assertEqual(failure["paid"], 4)
                self.assertEqual(failure["received"], cash)

    def test_conservation(self):
        data = converted_case(1)
        data["positions"][0].update(current_size=10.19)
        self.assertTrue(audit(**data)["converted_events"])
        data["positions"][0].update(current_size=10.3)
        self.reject(data, "C4")
        data = converted_case(1)
        data["activity"][1]["size"] = 11
        data["activity"].extend(
            [
                buy(1, name="Yes", condition_id="a", outcome_index=0),
                buy(1, condition_id="b", outcome_index=1),
            ]
        )
        data["activity"][-1].update(side="SELL")
        data["positions"][0]["current_size"] = 11
        self.reject(data, "C5")
        data = converted_case(1)
        data["activity"].append(buy(0.6, name="No", condition_id="b", outcome_index=1))
        data["positions"][0]["current_size"] = 9.4
        self.reject(data, "C6")

    def test_isolation(self):
        for cid in ("reserve", "outside"):
            data = converted_case(1)
            data["activity"].extend(
                [buy(condition_id=cid, event_slug="final"), buy(condition_id=cid)]
            )
            self.reject(data, "C7")
        data = converted_case(1)
        data["positions"].append(dict(data["positions"][0], condition_id="reserve"))
        self.reject(data, "C7")

    def test_rows(self):
        for change in (dict(outcome_index=9), dict(outcome_index=True), dict(side="other")):
            data = converted_case(1)
            data["activity"][1].update(change)
            self.reject(data, "C8")
        data = converted_case(1)
        pos = data["positions"][0]
        data["closed_positions"] = [dict(pos, current_size=9)]
        self.reject(data, "C8")
        data["closed_positions"][0].update(last_event_at=0)
        self.assertTrue(audit(**data)["converted_events"])
        data["closed_positions"][0].update(last_event_at=2, current_size=10, current_price=None)
        result = audit(**data)
        self.assertTrue(result["mark_incomplete"])
        self.assertEqual(result["unpriced"], dict(count=1, shares=10))
        data["closed_positions"][0].update(redeemable=True, current_value=0)
        self.assertFalse(audit(**data)["mark_incomplete"])
        for row in (event("MIGRATION", 1, 1, condition_id="b"), buy(-1, condition_id="b")):
            data = converted_case(1)
            data["activity"].append(row)
            self.reject(data, "C9")

    def test_scope(self):
        for missing in (*CERTIFIED, None, "slug", "record"):
            data = converted_case(1)
            if missing == "slug":
                data["activity"][0].pop("event_slug")
            elif missing == "record":
                data["events"].clear()
            elif missing:
                data["certified"] = CERTIFIED - {missing}
            else:
                data.pop("certified")
            result = audit(**data)
            self.assertIn("unusable", result["totals_scope"])
            self.assertFalse(result["converted_events"])
            self.assertEqual(
                result["reasons"][0]["why"],
                {"slug": "no_event_slug", "record": "no_event_record"}.get(
                    missing, "inputs_incomplete"
                ),
            )
        data = converted_case(1)
        data["activity"].append(event("CONVERSION", 1, 0, condition_id="other"))
        result = audit(**data)
        self.assertIn("unusable", result["totals_scope"])
        self.assertEqual(len(result["converted_events"]), 1)


def combo_case(token="first", status="OPEN"):
    main = dict(token_id=token, is_combo=True, condition_id="combined")
    feed = dict(combo_position_id=token, combo_condition_id="combined")
    return dict(
        activity=[buy(**main)],
        combo_activity=[
            dict(
                feed,
                type="SPLIT",
                timestamp=FEE_ERA,
                id="fill-1",
                block_number=1,
                amount_usdc=90,
            )
        ],
        combo_positions=[
            dict(
                feed,
                current_size=10,
                status=status,
                gross_entry_cost_usdc=90,
                updated_at_micros=1,
            )
        ],
        activity_end=FEE_ERA + 10,
        certified={"activity", "combo_activity", "combo_positions"},
    )


def redeem_combo(data, both=True):
    first = data["combo_activity"][0]
    data["combo_activity"].append(
        dict(
            first,
            type="REDEEM",
            id="win-1",
            transaction_hash="Win",
            timestamp=FEE_ERA + 1,
            payout_usdc=10,
            block_number=2,
        )
    )
    if both:
        data["activity"].append(
            dict(
                data["activity"][0],
                type="REDEEM",
                transaction_hash="win",
                side="",
                usdc_size=10,
                timestamp=FEE_ERA + 1,
            )
        )
    data["combo_positions"].clear()
    return data


class Combos(unittest.TestCase):
    def test_feed_token_leaves_other_rows_on_the_condition_ordinary(self):
        for flag in (False, True):
            with self.subTest(flag=flag):
                data = combo_case(status="RESOLVED_WIN")
                data["activity"][0].update(condition_id=CID, is_combo=flag)
                data["combo_activity"][0]["combo_condition_id"] = CID
                data["combo_positions"][0]["combo_condition_id"] = CID
                data["activity"].extend(
                    [buy(5, token_id="ordinary"), event("REWARD", 0, 2, token_id="first")]
                )

                result = audit(**data, markets=MARKETS)

                self.assertEqual(result["reasons"], [])
                self.assertEqual(result["buys"], 6)
                self.assertEqual(result["rewards"], 2)
                self.assertEqual(
                    {(lot["outcome"], lot.get("combo", False)) for lot in result["ledger"]},
                    {("Sun", False), ("first", True)},
                )

    def test_token_from_either_feed_goes_through_combo_checks(self):
        for missing in ("combo_activity", "combo_positions"):
            with self.subTest(missing=missing):
                data = combo_case()
                data["activity"][0].update(condition_id=CID, is_combo=False)
                data[missing].clear()
                data["activity"].append(buy(5, token_id="ordinary"))

                result = audit(**data, markets=MARKETS)

                self.assertEqual(result["buys"], 2)
                self.assertEqual(
                    result["reasons"],
                    [
                        dict(
                            reason="combo_excluded",
                            conditions=[CID, "combined"],
                            excluded_rows=1,
                            paid=4,
                            received=0,
                            failures=[dict(token_id="first", failure="invalid_row")],
                        )
                    ],
                )

    def test_feed_token_stays_in_combo_checks_beside_a_conversion(self):
        data = converted_case(1)
        combo = combo_case(status="RESOLVED_WIN")
        data["activity"][0]["token_id"] = "first"
        combo["activity"][0].update(condition_id="a", is_combo=False)
        data["activity"].extend(combo["activity"])
        for source in ("combo_activity", "combo_positions"):
            data[source] = combo[source]
            data[source][0]["combo_condition_id"] = "a"
        data["activity_end"] = combo["activity_end"]
        data["certified"] |= combo["certified"]

        result = audit(**data)

        self.assertEqual(len(result["converted_events"]), 1)
        self.assertEqual(result["combo_summary"]["accounted"], 1)
        self.assertEqual(result["buys"], 8)
        self.assertEqual(result["reasons"], [])

    def test_marks(self):
        for status, price in (
            ("RESOLVED_WIN", 1),
            ("RESOLVED_LOSS", 0),
            ("OPEN", None),
            ("PARTIAL", None),
            ("RESOLVED_PARTIAL", None),
            ("REDEEMABLE", None),
            ("unknown", None),
        ):
            with self.subTest(status=status):
                data = combo_case(status=status)
                data["activity"].append(event("REWARD", 0, 2, condition_id="combined"))
                result = audit(**data, default_fee_rate=0.03)
                self.assertEqual(result["reasons"], [])
                self.assertEqual(result["floor_net"], -4)
                self.assertEqual(result["rewards"], 2)
                self.assertEqual(result["mark_value"], 10 * (price or 0))
                self.assertEqual(result["mark_incomplete"], price is None)
                self.assertEqual(result["unpriced"]["count"], int(price is None))
                self.assertEqual(result["ledger"][0]["price"], price)
                self.assertTrue(result["ledger"][0]["combo"])
                self.assertEqual(
                    result["combo_summary"],
                    dict(
                        accounted=1,
                        excluded=0,
                        inferred_redeems=0,
                        unpriced=int(price is None),
                        open_entry_cost=4 if price is None else 0,
                    ),
                )
                self.assertEqual(result["cash_flow_net"], result["share_weighted_net"])
                self.assertEqual(result["implied_trade_fees"]["covered"], 1)
                self.assertEqual(result["implied_trade_fees"]["uncomputable"], 0)
                self.assertEqual(result["posture"]["maker"]["count"], 0)

    def test_sales_and_redemptions(self):
        data = combo_case()
        data["combo_positions"].clear()
        data["activity"].insert(0, dict(data["activity"][0], side="SELL", usdc_size=8))
        result = audit(**data)
        self.assertEqual(result["floor_net"], 4)
        self.assertEqual(result["realized"], 4)
        self.assertEqual(result["reasons"], [])
        for both in (True, False):
            data = redeem_combo(combo_case(), both)
            result = audit(**data)
            self.assertEqual(result["reasons"], [])
            self.assertEqual(result["combo_summary"]["inferred_redeems"], int(not both))
            self.assertEqual(result["winners"], [("combined", "first")])
            self.assertEqual(result["payouts"], 10)
            self.assertEqual(result["ledger"][0]["redeemed"], 10)
            self.assertEqual(result["cash_flow_net"], 6)
            self.assertEqual(result["share_weighted_net"], 6)
            self.assertEqual(result["realized"], 6)
            self.assertFalse(result["mark_incomplete"])

    def reject(self, data, failure):
        result = audit(**data)
        self.assertFalse(result["ledger"])
        self.assertEqual(result["buys"], 0)
        self.assertEqual(result["payouts"], 0)
        self.assertEqual(result["combo_summary"]["excluded"], 1)
        reason = next((r for r in result["reasons"] if r["reason"] == "combo_excluded"), {})
        self.assertIn(failure, [item["failure"] for item in reason.get("failures", [])])
        return reason

    def test_failure(self):
        for failure, field, changes in (
            ("unsupported_type", "activity", dict(type="MERGE")),
            ("invalid_row", "activity", dict(timestamp=True)),
            ("invalid_row", "activity", dict(size=-2)),
            ("missing_token", "activity", dict(token_id=None)),
            ("unsupported_feed_type", "combo_activity", dict(type="MERGE")),
            ("after_end", "combo_activity", dict(timestamp=FEE_ERA + 11)),
            ("invalid_row", "combo_positions", dict(current_size=-1)),
            ("invalid_row", "combo_positions", dict(combo_condition_id="other")),
            ("share_mismatch", "combo_positions", dict(current_size=10.21)),
        ):
            with self.subTest(failure=failure, changes=changes):
                data = combo_case()
                data[field][0].update(changes)
                warning = self.reject(data, failure)
                if failure == "after_end":
                    self.assertIn("rerun collect", warning["failures"][0]["note"])
        for name, failure in (("activity", "main_missing"), ("combo_activity", "feed_missing")):
            data = combo_case()
            data[name].clear()
            self.reject(data, failure)

    def test_redemption_checks(self):
        for value in (None, 0):
            data = redeem_combo(combo_case(), False)
            data["combo_activity"][1]["payout_usdc"] = value
            self.reject(data, "feed_redeem_unsized")
        data = redeem_combo(combo_case(), False)
        data["combo_positions"] = [dict(combo_position_id="first", current_size=5)]
        self.reject(data, "share_mismatch")
        data = redeem_combo(combo_case())
        data["combo_activity"][1]["payout_usdc"] = 10.02
        self.reject(data, "redeem_mismatch")
        data["combo_activity"][1]["payout_usdc"] = 5
        data["combo_activity"].append(data["combo_activity"][1])
        self.reject(data, "redeem_mismatch")
        data["combo_activity"] = data["combo_activity"][:1]
        self.reject(data, "redeem_missing_from_feed")
        data = redeem_combo(combo_case())
        data["activity"][1].update(transaction_hash="different")
        self.reject(data, "redeem_missing_from_feed")

    def test_independent_tokens(self):
        data = combo_case()
        bad = combo_case("second")
        bad["activity"][0]["usdc_size"] = 6
        bad["combo_positions"][0]["current_size"] = 15
        for key in ("activity", "combo_activity", "combo_positions"):
            data[key].extend(bad[key])
        result = audit(**data)
        self.assertEqual(result["buys"], 4)
        self.assertEqual(result["combo_summary"]["accounted"], 1)
        self.assertEqual(result["reasons"][0]["paid"], 6)
        self.assertEqual(result["reasons"][0]["failures"][0]["token_id"], "second")
        data["activity"].append(dict(data["activity"][0], token_id=""))
        result = audit(**data)
        self.assertEqual(result["buys"], 0)
        self.assertEqual(
            [f["failure"] for f in result["reasons"][0]["failures"]], ["missing_token"] * 2
        )

    def test_certification(self):
        data = combo_case()
        self.assertEqual(audit(**data)["buys"], 4)
        for remove in (*data["certified"], "end"):
            test = dict(data, certified=data["certified"] - {remove})
            if remove == "end":
                test.update(activity_end=True)
            result = audit(**test)
            self.assertEqual(result["buys"], 0)
            self.assertEqual(
                result["reasons"],
                [
                    dict(
                        reason="combo_excluded",
                        conditions=["combined"],
                        excluded_rows=1,
                        paid=4,
                        received=0,
                    )
                ],
            )


class Fees(unittest.TestCase):
    def test_rejected_trades(self):
        rows = [dict(buy(), price=2), buy(timestamp="bad"), dict(buy(), size=-1)]
        for trades in (
            rows,
            [dict(buy(timestamp="bad"), usdc_size=4.01)],
            [dict(buy(), condition_id=""), buy(name=""), dict(buy(), side="other")],
            [dict(buy(), timestamp=None), dict(buy(), size=0)],
            [buy(), event("CONVERSION", 1, 1)],
        ):
            with self.subTest(trades=trades):
                result = audit(trades, MARKETS)
                fees = result["implied_trade_fees"]
                self.assertEqual(fees["covered"], 0)
                self.assertEqual(fees["estimate"], 0)
                self.assertEqual(
                    fees["uncomputable"], sum(r["type"] == "TRADE" for r in trades)
                )

    def test_overflowing_price(self):
        from polywitness.wallet.report import render

        result = audit([dict(buy(), price="1e309")])
        fees = result["implied_trade_fees"]
        self.assertEqual((fees["covered"], fees["uncomputable"]), (0, 1))
        self.assertEqual(json.loads(render(result))["implied_trade_fees"]["estimate"], 0)
        self.assertEqual(result["floor_net"], -4)

    def test_malformed_receipts(self):
        from polywitness.wallet.report import markdown, render

        values = [
            None,
            [],
            {},
            "bad",
            "NaN",
            "1e309",
            "9e9999999",
            float("inf"),
            float("nan"),
            -1,
        ]
        for field in ("timestamp", "side", "price", "size", "usdc_size"):
            for value in values:
                with self.subTest(field=field, value=value):
                    row = dict(buy(), **{field: value})
                    try:
                        result = audit([row, buy()], MARKETS)
                        receipt = json.loads(render(result))
                        markdown(dict(result, address="demo", coverage={}))
                    except (ArithmeticError, ValueError, TypeError) as exc:
                        self.fail(f"malformed trade broke the receipt: {exc}")
                    fees = receipt["implied_trade_fees"]
                    self.assertEqual((fees["covered"], fees["uncomputable"]), (1, 1))
                    self.assertEqual(fees["estimate"], 0)

    def test_overflowing_total(self):
        from polywitness.wallet.report import render

        rows = [dict(buy(), price=0, usdc_size="1e308")] * 2
        result = audit(rows, MARKETS)
        fees = result["implied_trade_fees"]
        self.assertEqual((fees["covered"], fees["uncomputable"]), (0, 2))
        self.assertEqual(json.loads(render(result))["implied_trade_fees"]["estimate"], 0)
        huge = "1.7976931348623157e308"
        rows = [dict(buy(), side="SELL", usdc_size=huge), dict(buy(), size=huge)]
        result = audit(rows, MARKETS)
        self.assertEqual(result["implied_trade_fees"]["uncomputable"], 2)
        json.loads(render(result))

    def test_excluded_malformed_trade(self):
        from polywitness.wallet.report import render

        result = audit([dict(buy(), usdc_size="1e309"), event("CONVERSION", 1, 1)])
        self.assertEqual(result["implied_trade_fees"]["uncomputable"], 1)
        self.assertIsNone(json.loads(render(result))["reasons"][0]["usdc"])

    def test_implied_trade_fees(self):
        from polywitness.wallet.report import markdown, render

        rows = [
            dict(buy(timestamp=FEE_ERA - 1), usdc_size=4.01),
            event("TRADE", 10, 3.99, "Sun", side="SELL", price=0.4),
            event("TRADE", 2, 1, "Fog", side="BUY"),
            event("TRADE", 2, 1, "Fog", side="SELL", price="NaN"),
            event("FEE", 0, 0.5),
        ]
        result = audit(rows)
        data = json.loads(render(result))
        self.assertEqual(
            data.get("implied_trade_fees"),
            dict(estimate=0.02, covered=2, uncomputable=2, basis="price and cash"),
        )
        self.assertEqual(data["fees"], 0.5)
        for key in ("cash_flow_net", "floor_net", "mark_to_market_net", "share_weighted_net"):
            self.assertAlmostEqual(data[key], -0.02)
        receipt = markdown(dict(result, address="demo", coverage={}))
        self.assertIn("Implied trade fees", receipt)
        self.assertIn("0.02000000 USDC", receipt)
        self.assertIn("estimate derived from price and cash", receipt)
        self.assertIn("2 rows covered, 2 uncomputable", receipt)

    def test_era(self):
        result = posture([buy(timestamp=FEE_ERA + i) for i in [-1, 0]], MARKETS)
        self.assertEqual(result["pre_era"], 1)
        self.assertEqual(result["maker"]["count"], 1)

    def test_weight(self):
        taker = event("TRADE", 100, 49.99999, "Sun", side="SELL", price=0.5)
        self.assertEqual(implied_fee(taker), Decimal(".00001"))
        result = posture([buy(), buy(), taker], MARKETS)
        self.assertAlmostEqual(result["maker"]["count_share"], 2 / 3)
        self.assertAlmostEqual(result["maker"]["dollar_share"], 8 / 58)
        self.assertAlmostEqual(result["taker"]["dollar_share"], 50 / 58)

    def test_quantum(self):
        result = posture([buy(1000, 0.99)], MARKETS)
        self.assertEqual(result["maker"]["count"], 1)
        self.assertEqual(posture([buy(0.001, 0.5)], MARKETS)["fee_blind"], 1)
        self.assertTrue(visible(1, Decimal(".0001")))
        self.assertFalse(visible(0, Decimal(".0001")))
        self.assertEqual(posture([buy()], {}, 0)["fee_blind"], 1)
        self.assertEqual(posture([buy()], {})["unclassifiable"], 1)
        self.assertEqual(posture([{**buy(), "price": None}], MARKETS)["unclassifiable"], 1)


class FiniteReceipts(unittest.TestCase):
    def receipt(self, rows, markets=MARKETS, positions=(), *, invalid=True):
        from polywitness.wallet.report import markdown, render

        try:
            result = audit(rows, markets, positions)
            json.dumps(result, allow_nan=False)
            parsed = json.loads(render(result))
            json.dumps(parsed, allow_nan=False)
            markdown(dict(result, address="demo", coverage={}))
        except (ValueError, ArithmeticError, KeyError, TypeError, AttributeError) as exc:
            self.fail(f"receipt raised {exc!r}")
        if invalid:
            self.assertTrue(result["incomplete_walk_warning"])
            self.assertTrue(
                {"invalid_value", "overflow"} & {r["reason"] for r in result["reasons"]}
            )
        return result

    def test_string_precision(self):
        for price in ("1.00000000000000001", "-1e-400"):
            with self.subTest(price=price):
                result = self.receipt([buy()], {CID: {"outcomePrices": {"Sun": price}}})
                self.assertEqual(result["mark_value"], 0)
                self.assertTrue(result["mark_incomplete"])
        for cash in ("1000000000000000.01", "-1e-400", "1000000000000000.00000000000001"):
            with self.subTest(cash=cash):
                self.assertEqual(self.receipt([event("REWARD", 0, cash)])["rewards"], 0)
        self.assertEqual(audit([event("REWARD", 0, "1000000000000000.00")])["rewards"], 1e15)

    def test_cash_rows(self):
        for kind, field in (
            ("REWARD", "rewards"),
            ("REBATE", "rebates"),
            ("MAKER_REBATE", "rebates"),
            ("TAKER_REBATE", "rebates"),
            ("FEE", "fees"),
        ):
            with self.subTest(kind=kind):
                result = self.receipt([event(kind, 0, 1e308)] * 2)
                self.assertEqual(result[field], 0)
                self.assertEqual(len(result["reasons"]), 2)
        self.assertEqual(audit([event("FEE", 0, 1e15)])["fees"], 1e15)
        self.assertEqual(self.receipt([event("FEE", 0, 1e15 + 1)])["fees"], 0)

    def test_redeem_overflow(self):
        for label in ("Sun", ""):
            for size, amount in (("5e-324", 4), (1, 1e308), (1e308, 1)):
                with self.subTest(label=label, size=size, amount=amount):
                    result = self.receipt(
                        [
                            buy(),
                            event("REDEEM", size, amount, label),
                            event("REDEEM", size, amount, label),
                        ],
                        {CID: {"outcomePrices": {"Sun": 0}}},
                    )
                    self.assertEqual(result["payouts"], 0)
                    self.assertEqual(result["winner_count"], 0)
                    self.assertEqual(result["ledger"][0]["residual"], 10)

    def test_split_merge_overflow(self):
        for kind in ("SPLIT", "MERGE"):
            for size, amount in ((1e308, 1), (1, 1e308), (1e308, 1e308)):
                with self.subTest(kind=kind, size=size, amount=amount):
                    result = self.receipt([event(kind, size, amount)] * 2)
                    self.assertEqual(result["ledger"], [])
                    self.assertEqual(result["floor_net"], 0)
        result = self.receipt([dict(buy(), usdc_size=1e308), event("SPLIT", 1, 1e308)])
        self.assertEqual(result["buys"], 0)

    def test_invalid_marks(self):
        for marks in ([1e308], ["1e309"], [-1], ["x"], [True], "[bad", {"Sun": "NaN"}):
            with self.subTest(marks=marks):
                self.assertEqual(
                    self.receipt([buy()], {CID: dict(outcomes=["Sun"], outcomePrices=marks)})[
                        "mark_value"
                    ],
                    0,
                )
        for field, value in (
            ("current_price", 1e308),
            ("current_price", "1e309"),
            ("current_value", -1),
        ):
            with self.subTest(field=field, value=value):
                pos = dict(condition_id=CID, outcome="Sun", redeemable=True, **{field: value})
                self.assertEqual(self.receipt([buy()], {}, [pos])["mark_value"], 0)

    def test_claim_overflow(self):
        import tempfile

        from polywitness.demo.generate import wallet
        from polywitness.wallet.collector import directory, read, save
        from polywitness.wallet.report import markdown, render
        from polywitness.wallet.verify import verify

        with tempfile.TemporaryDirectory() as home:
            address = wallet(home)
            root = directory(home, address)
            first = read(root, "activity")[0]
            save(root, "activity", [dict(first, usdc_size=1e308)])
            result = verify(home, address, 1e308)
            self.assertIsNone(result["reconstructed_minus_claim"]["floor_net"])
            self.assertIn("invalid_value", [r["reason"] for r in result["reasons"]])
            json.loads(render(result))
            markdown(result)

    def test_final_pass(self):
        from unittest.mock import patch

        from polywitness.wallet import forensics

        with patch.object(forensics.Lot, "available", property(lambda lot: float("inf"))):
            result = self.receipt([buy()])
        self.assertIsNone(result["mark_value"])
        self.assertIsNone(result["ledger"][0]["mark"])

    def test_seeded_receipts(self):
        rng = random.Random(881)
        kinds = (
            "TRADE",
            "SPLIT",
            "MERGE",
            "REDEEM",
            "REWARD",
            "REBATE",
            "MAKER_REBATE",
            "TAKER_REBATE",
            "FEE",
            "CONVERSION",
            "UNKNOWN",
        )
        values = (
            0,
            1,
            0.5,
            5e-324,
            "1e-320",
            1e308,
            "1e309",
            -1,
            "NaN",
            float("nan"),
            float("inf"),
            None,
            True,
            "x",
            [],
            {},
        )

        def value():
            return rng.choice(values)

        for i in range(2200):
            kind = kinds[i % len(kinds)]
            row = event(
                kind,
                value(),
                value(),
                rng.choice(("", "Sun")),
                side="BUY",
                price=value(),
                timestamp=FEE_ERA if i % 3 else value(),
            )
            position = dict(
                condition_id=CID, outcome="Sun", current_price=value(), current_value=value()
            )
            self.receipt(
                [buy(), row],
                {CID: dict(outcomes=["Sun", "Fog"], outcomePrices=[value(), value()])},
                [position],
                invalid=False,
            )
