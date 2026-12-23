"""Boundary cases for mixed ordinary, converted and combo activity."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from polywitness.http import RemoteError, Response
from polywitness.wallet.client import CursorRefused
from polywitness.wallet.collector import collect, directory, file_for, snapshot, valid_progress
from polywitness.wallet.forensics import FEE_ERA, audit
from polywitness.wallet.report import markdown, render
from polywitness.wallet.verify import metadata, verify

from .fakev2 import ADDRESS, CID, Venue, position
from .test_invariants import MARKETS, buy, combo_case, converted_case, event, redeem_combo


def sale(n, label="Sun"):
    return event("TRADE", n, n * 0.4, label, side="SELL", price=0.4)


def shared(flagged=False):
    data = combo_case(status="RESOLVED_WIN")
    data["activity"][0].update(condition_id=CID, is_combo=flagged)
    for name in ("combo_positions", "combo_activity"):
        data[name][0]["combo_condition_id"] = CID
    return data


def populate(data, *, mirror=False, quotes=True):
    venue = Venue()
    entries = [dict(row, proxy_wallet=ADDRESS) for row in data["activity"]]
    venue.add(*entries)
    if mirror:
        venue.add(*(row for row in entries if row["type"] == "TRADE"), route="trades")
    for source in venue.combos:
        venue.combos[source] = [dict(row, proxy_wallet=ADDRESS) for row in data.get(source, [])]
    for i, row in enumerate(data.get("positions", [])):
        venue.put(dict({"token_id": str(i)}, **row, proxy_wallet=ADDRESS))
    venue.events = data.get("events", {})
    venue.markets = {CID: dict(conditionId=CID, **MARKETS[CID])} if quotes else {}
    venue.markets.update({key: dict(conditionId=key) for key in "abc"})
    return venue


def mixed_conversion():
    data = converted_case(1)
    combo = shared()
    combo["activity"][0].update(condition_id="a")
    data["activity"].extend(combo["activity"])
    for key in ("combo_activity", "combo_positions"):
        data[key] = combo[key]
        data[key][0]["combo_condition_id"] = "a"
    data["certified"] |= combo["certified"]
    data["activity_end"] = combo["activity_end"]
    return data


class Routing(unittest.TestCase):
    def test_flagged_count(self):
        data = mixed_conversion()
        data["activity"][1].update(is_combo=True, token_id="unmatched")
        fees = audit(**data)["implied_trade_fees"]
        self.assertEqual(fees["covered"], 1)
        self.assertEqual(fees["uncomputable"], 0)
        self.assertNotIn("excluded_trades", fees)

    def test_flagged_conversion(self):
        for change in (
            {"size": "10", "usdc_size": "5"},
            {"timestamp": "bad", "size": "10", "usdc_size": "5"},
            {"size": -10, "usdc_size": -5},
            {},
        ):
            for ready in (True, False):
                with self.subTest(change=change, ready=ready):
                    data = mixed_conversion() if ready else converted_case(1)
                    data["activity"][1].update(is_combo=True, token_id="ordinary", **change)
                    result = audit(**data)
                    self.assertEqual(result["converted_events"], [])
                    errors = [
                        r for r in result["reasons"] if r["reason"] == "conversion_unverified"
                    ]
                    self.assertEqual(len(errors), 1)
                    self.assertIn("C9", [c["check"] for c in errors[0]["checks"]])
                    self.assertEqual(result["buys"], 4 if ready else 0)
                    self.assertNotIn("combo_excluded", [r["reason"] for r in result["reasons"]])
                    fees = result["implied_trade_fees"]
                    self.assertEqual(fees["uncomputable"], 0)
                    self.assertEqual(fees.get("excluded_trades", 0), 0)
                    self.assertEqual(fees["covered"], int(ready))
        ordinary = mixed_conversion()
        ordinary["activity"][1]["token_id"] = "ordinary"
        good = audit(**ordinary)
        self.assertEqual(len(good["converted_events"]), 1)
        self.assertEqual(good["implied_trade_fees"]["covered"], 2)
        self.assertEqual(good["reasons"], [])

    def test_partial_large_payout(self):
        for n, dust in ((10**10, 0.000001), (10**11, 0.000005)):
            rows = [buy(n), buy(dust), event("REDEEM", n + 1, n + 1, timestamp=FEE_ERA + 1)]
            result = audit(rows)
            self.assertEqual(result["ledger"][0]["residual"], 0)
            self.assertEqual(result["unpriced"], dict(count=0, shares=0))
            self.assertEqual([w["reason"] for w in result["reasons"]], ["unplaced_redeem"])
            self.assertEqual(result["reasons"][0]["shares"], 1 - dust)

    def test_tiny_excess_cash(self):
        rows = [buy(0.000001, 0), event("REDEEM", 0.0000019, 100, timestamp=FEE_ERA + 1)]
        result = audit(rows)
        self.assertEqual(result["payouts"], 100)
        remainder = [r for r in result["reasons"] if r["reason"] == "unplaced_redeem"]
        self.assertEqual(len(remainder), 1)
        self.assertEqual(remainder[0]["shares"], 0.0000009)
        self.assertAlmostEqual(remainder[0]["amount"], 100 * 9 / 19)
        self.assertAlmostEqual(result["realized"] + remainder[0]["amount"], 100)
        result = audit([buy(1), event("REDEEM", 1.0000009, 0.70000063, timestamp=FEE_ERA + 1)])
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["ledger"][0]["proceeds"], 0.70000063)

    def test_unpriced_total(self):
        result = audit([buy(0.1, condition_id="m1"), buy(0.2, condition_id="m2")])
        self.assertEqual(result["unpriced"], dict(count=2, shares=0.3))
        data = converted_case(1)
        data["positions"][0].update(current_price=None, current_size=10.1)
        data["activity"].append(buy(0.2, condition_id="m2"))
        result = audit(**data)
        self.assertEqual(result["unpriced"], dict(count=2, shares=10.3))

    def test_text_quantity(self):
        rows = [
            dict(buy(1), size="10000000000.000001"),
            event("REDEEM", 10**10, 10**10, timestamp=FEE_ERA + 1),
        ]
        result = audit(rows)
        self.assertEqual(result["ledger"][0]["residual"], 0.000001)
        self.assertEqual(result["unpriced"], dict(count=1, shares=0.000001))

    def test_conversion_boundaries(self):
        for release, valid in (
            (1.01, True),
            (0.99, True),
            (1.010001, False),
            (0.989999, False),
        ):
            data = converted_case(2)
            for row in data["activity"]:
                row["size"] /= 10
                row["usdc_size"] /= 10
            data["positions"][0]["current_size"] = 1
            data["activity"][0]["usdc_size"] = release
            result = audit(**data)
            self.assertEqual(bool(result["converted_events"]), valid)
        for size, valid in (
            ("1.2", True),
            ("1.200001", False),
            ("0.8", True),
            ("0.799999", False),
        ):
            data = converted_case(2)
            data["positions"][0]["current_size"] = size
            for row in data["activity"]:
                row["size"] = "1"
            data["activity"][0]["usdc_size"] = 1
            result = audit(**data)
            self.assertEqual(bool(result["converted_events"]), valid)


class FeedIdentity(unittest.TestCase):
    def test_orphan_without_condition(self):
        data = redeem_combo(shared())
        for row in data["combo_activity"]:
            row.pop("combo_condition_id")
        data["activity"] = [
            buy(10, token_id="ordinary"),
            dict(data["activity"][1], token_id="", outcome=""),
        ]
        venue = populate(data)
        venue.markets[CID]["outcomePrices"] = [1, 0]
        with tempfile.TemporaryDirectory() as home:
            self.assertTrue(collect(home, ADDRESS, venue.client)["complete"])
            result = verify(home, ADDRESS)
        self.assertEqual(result["payouts"], 10)
        self.assertEqual(result["combo_summary"]["inferred_redeems"], 0)
        self.assertEqual(result["reasons"][0]["failures"][0]["failure"], "main_missing")

    def test_excluded_claim(self):
        for name in ("combo", "conversion", "unsupported"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as home:
                if name == "combo":
                    data = shared()
                    data["combo_positions"][0].update(current_size=8)
                    expected = "combo_excluded"
                elif name == "unsupported":
                    data = dict(activity=[buy(10), event("MIGRATION", 0, 0)])
                    expected = "unsupported_activity_type"
                else:
                    data = converted_case(1)
                    data["activity"].append(
                        buy(12, name="Yes", condition_id="a", outcome_index=0, token_id="stray")
                    )
                    expected = "conversion_unverified"
                venue = populate(data)
                self.assertTrue(collect(home, ADDRESS, venue.client)["complete"])
                result = verify(home, ADDRESS, 107)
                self.assertTrue(result["complete"])
                self.assertTrue(result["mark_incomplete"])
                self.assertEqual([r["reason"] for r in result["reasons"]], [expected])
                self.assertEqual(
                    result["reconstructed_minus_claim"]["mark_to_market_net"], -107
                )
                self.assertNotIn("The marked estimate differs", markdown(result))

    def test_orphan_payout(self):
        for tx, expected in (("win", 0), ("other", 10), (None, 0)):
            data = redeem_combo(shared())
            data["activity"][1].update(token_id="", outcome="", transaction_hash=tx)
            data["combo_activity"][1]["combo_position_id"] = " "
            data["activity"].append(buy(10, token_id="ordinary"))
            result = audit(**data, markets={CID: {"outcomePrices": {"Sun": 1}}})
            self.assertEqual(result["payouts"], expected)
            self.assertEqual(result["mark_value"], 10 - expected)
            self.assertEqual(result["reasons"][0]["failures"][0]["failure"], "missing_token")

    def test_invalid_combo_rows(self):
        for source in ("combo_activity", "combo_positions"):
            for rows in ([None], "bad", {"bad": 1}):
                data = shared()
                data[source] = rows
                try:
                    result = audit(**data)
                except AttributeError as exc:
                    self.fail(str(exc))
                self.assertTrue(result["incomplete_walk_warning"])
                self.assertIn(
                    "invalid_row", [f["failure"] for f in result["reasons"][0]["failures"]]
                )
                markdown(result)

    def test_proportional_combo(self):
        for held, expected in (
            ("999999999999000", 1),
            ("999999999999000.000001", 1),
            ("999998999999999.999999", 0),
            ("999999000000000", 1),
            ("999999000000000.000001", 1),
        ):
            data = combo_case()
            data["activity"][0].update(size="1000000000000000", usdc_size=2)
            data["combo_positions"][0]["current_size"] = held
            self.assertEqual(audit(**data)["combo_summary"]["accounted"], expected, held)

    def test_combo_snapshot_integrity(self):
        for source in ("combo_activity", "combo_positions"):
            for fail in (True, False):
                with (
                    self.subTest(source=source, fail=fail),
                    tempfile.TemporaryDirectory() as home,
                ):
                    data = shared(True)
                    data["activity"].append(buy(5, token_id="ordinary"))
                    venue = populate(data)
                    if fail:
                        venue.faults[source, 1] = 403
                        with self.assertRaises(RemoteError):
                            collect(home, ADDRESS, venue.client)
                    else:
                        self.assertTrue(collect(home, ADDRESS, venue.client)["complete"])
                        self.assertEqual(verify(home, ADDRESS)["combo_summary"]["accounted"], 1)
                        file_for(directory(home, ADDRESS), source).write_text("[]")
                    result = verify(home, ADDRESS)
                    self.assertFalse(result["complete"])
                    self.assertFalse(result["coverage"][source]["complete"])
                    self.assertTrue(result["incomplete_walk_warning"])
                    self.assertFalse(result.get("combo_summary"))

    def test_separate_snapshot(self):
        data = redeem_combo(shared())
        data["activity"][1].update(token_id="", outcome="", transaction_hash="other")
        data["activity"].append(buy(10, token_id="ordinary"))
        del data["combo_activity"][1]["combo_condition_id"]
        venue = populate(data)
        venue.markets[CID]["outcomePrices"] = {"Sun": 1}
        with tempfile.TemporaryDirectory() as home:
            self.assertTrue(collect(home, ADDRESS, venue.client)["complete"])
            result = verify(home, ADDRESS)
            self.assertEqual(result["payouts"], 20)
            self.assertEqual(result["combo_summary"]["inferred_redeems"], 1)
            self.assertEqual(result["reasons"], [])

    def test_blank_payout_quote(self):
        for tx, expected in ((" WIN ", True), ("other", False), ("", True)):
            with self.subTest(tx=tx), tempfile.TemporaryDirectory() as home:
                data = redeem_combo(shared())
                data["activity"][1].update(token_id="", transaction_hash=tx)
                del data["combo_activity"][1]["combo_condition_id"]
                venue = populate(data, quotes=False)
                meta = collect(home, ADDRESS, venue.client)
                self.assertEqual(bool(venue.queries("markets")), not expected)
                self.assertEqual(meta["complete"], expected)
                if expected:
                    result = verify(home, ADDRESS)
                    self.assertEqual(result["payouts"], 0)
                    self.assertEqual(
                        result["reasons"][0]["failures"][0]["failure"], "missing_token"
                    )

    def test_absent_transaction(self):
        for tx in (None, "", "  "):
            data = redeem_combo(shared())
            data["activity"][1].update(token_id="", transaction_hash=tx, outcome="")
            data["activity"].append(buy(10, token_id="ordinary"))
            result = audit(**data, markets={CID: {"outcomePrices": {"Sun": 1}}})
            self.assertEqual(result["payouts"], 0)
            self.assertEqual(result["mark_value"], 10)
            self.assertTrue(result["incomplete_walk_warning"])
            self.assertEqual(result["reasons"][0]["failures"][0]["failure"], "missing_token")

    def test_position_link(self):
        for source in ("positions", "closed_positions"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as home:
                data = shared()
                data["activity"] = [buy(10, token_id="ordinary")]
                for key in ("combo_activity", "combo_positions"):
                    del data[key][0]["combo_condition_id"]
                venue = populate(data)
                venue.put(
                    position("first", is_combo=True, current_size=10),
                    status="OPEN" if source == "positions" else "CLOSED",
                )
                meta = collect(home, ADDRESS, venue.client)
                result = verify(home, ADDRESS)
                self.assertEqual(meta["markets"]["count"], 1)
                self.assertEqual(result["buys"], 4)
                self.assertEqual(result["mark_value"], 7)
                self.assertEqual(result["reasons"][0]["failures"][0]["failure"], "main_missing")

    def test_conflicting_link(self):
        data = redeem_combo(shared())
        data["activity"][1].update(token_id="", outcome="")
        data["activity"][0].update(condition_id="different")
        del data["combo_activity"][1]["combo_condition_id"]
        data["activity"].append(buy(10, token_id="ordinary"))
        result = audit(**data, markets={CID: {"outcomePrices": {"Sun": 1}}})
        self.assertEqual(result["payouts"], 0)
        self.assertEqual(result["mark_value"], 10)
        self.assertTrue(result["incomplete_walk_warning"])

    def test_token_whitespace(self):
        for source in ("activity", "combo_activity", "combo_positions"):
            data = shared()
            data[source][0]["token_id" if source == "activity" else "combo_position_id"] = (
                " first "
            )
            result = audit(**data)
            self.assertEqual(result["reasons"], [])
            self.assertEqual(result["combo_summary"]["accounted"], 1)
        for source in ("combo_activity", "combo_positions"):
            with tempfile.TemporaryDirectory() as home:
                data = shared()
                data[source][0]["combo_position_id"] = " "
                venue = populate(data)
                meta = collect(home, ADDRESS, venue.client)
                self.assertFalse(meta["complete"])
                self.assertEqual(meta[source]["reason"], "invalid_snapshot_row")

    def test_unknown_missing_condition(self):
        data = shared()
        data["combo_activity"] = [
            dict(combo_position_id="", combo_condition_id=c) for c in (CID, None)
        ]
        data["combo_positions"] = []
        result = audit(**data)
        issue = next(r for r in result["reasons"] if r["reason"] == "combo_excluded")
        self.assertEqual(issue["conditions"], [CID])
        self.assertEqual(len(issue["failures"]), 2)
        self.assertNotIn("", [x.get("condition_id") for x in issue["failures"]])

    def test_uncertified_combo(self):
        data = shared()
        data["activity"].append(dict(sale(10), token_id="first"))
        data["certified"] = {"activity"}
        result = audit(**data)
        self.assertTrue(result["incomplete_walk_warning"])
        self.assertIn("uncertified_combo_feeds", [r["reason"] for r in result["reasons"]])
        self.assertEqual(result["buys"], 4)

    def test_first_page_progress(self):
        for empty in (True, False):
            with self.subTest(empty=empty), tempfile.TemporaryDirectory() as home:
                venue = Venue()
                client = Mock(wraps=venue.client)

                def page(endpoint, *args, **kwargs):
                    if endpoint == "activity":
                        if empty:
                            return [], "next"
                        raise CursorRefused(Response(400, b"", {}))
                    return venue.client.page(endpoint, *args, **kwargs)

                client.page.side_effect = page
                meta = collect(home, ADDRESS, client, max_pages=1)
                self.assertTrue(valid_progress(meta["activity"], "activity"))
                self.assertEqual(meta["activity"].get("reason"), "history_shifted")
                self.assertTrue(collect(home, ADDRESS, venue.client)["complete"])

    def test_head_retry(self):
        venue = Venue()
        client = Mock(wraps=venue.client)
        attempts = []

        def page(endpoint, *args, **kwargs):
            if endpoint == "activity":
                attempts.append(endpoint)
                if len(attempts) == 2:
                    raise CursorRefused(Response(400, b"", {}))
            return venue.client.page(endpoint, *args, **kwargs)

        client.page.side_effect = page
        with tempfile.TemporaryDirectory() as home:
            self.assertTrue(collect(home, ADDRESS, client)["complete"])
        self.assertEqual(len(attempts), 3)

    def test_cent_boundary(self):
        for payout, expected in (
            (3.015, False),
            (3.015001, True),
            (2.985, False),
            (2.984999, True),
        ):
            result = audit(
                [buy(3), event("REDEEM", 3, payout, timestamp=FEE_ERA + 1)],
                {CID: {"outcomePrices": {"Sun": 1}}},
            )
            self.assertEqual(
                "redeem_price_conflict" in [r["reason"] for r in result["reasons"]], expected
            )
        venue = populate(
            dict(
                activity=[
                    buy(10.02, 0),
                    event("REDEEM", 10.02, 10.02, "Sun", timestamp=FEE_ERA + 1),
                ]
            )
        )
        with tempfile.TemporaryDirectory() as home:
            self.assertTrue(collect(home, ADDRESS, venue.client)["complete"])
            for claim, expected in (
                (10.01, False),
                (10.03, False),
                (10.009999, True),
                (10.030001, True),
            ):
                result = verify(home, ADDRESS, claim)
                if not expected:
                    self.assertEqual(
                        abs(result["reconstructed_minus_claim"]["mark_to_market_net"]), 0.01
                    )
                self.assertEqual(
                    "claim_difference" in [r["reason"] for r in result["reasons"]], expected
                )
        for extra, expected in ((0.01, False), (0.010001, True)):
            result = audit(
                [
                    buy(10, 0),
                    event("REDEEM", 10, 10.01, timestamp=FEE_ERA + 1),
                    event("REDEEM", extra, extra, timestamp=FEE_ERA + 2),
                ]
            )
            self.assertEqual(
                "net_disagreement" in [r["reason"] for r in result["reasons"]], expected
            )


class Precision(unittest.TestCase):
    def test_decimal_fills(self):
        short = audit([buy(0.1), buy(0.2), sale(0.300001)], MARKETS)
        self.assertIn("unmatched_shares", [r["reason"] for r in short["reasons"]])
        self.assertEqual(short["ledger"][0]["residual"], -0.000001)
        dust = [buy(0.300001), sale(0.1), sale(0.2)]
        self.assertEqual(audit(dust)["unpriced"], dict(count=1, shares=0.000001))
        paid = audit(dust + [event("REDEEM", 0.000001, 0.000001, timestamp=FEE_ERA + 1)])
        self.assertEqual(paid["reasons"], [])
        self.assertEqual(paid["ledger"][0]["residual"], 0)
        self.assertEqual(paid["winners"], [(CID, "Sun")])

    def test_many_fills(self):
        rows = [buy(100.1, name="Fog")] * 30000 + [sale(1001, "Fog")] * 3000
        rows.extend([buy(100), event("REDEEM", 100, 50, timestamp=FEE_ERA + 1)])
        result = audit(rows, {CID: {"outcomePrices": {"Sun": 0.5, "Fog": 0.5}}})
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["winners"], [(CID, "Sun")])
        self.assertEqual([lot["residual"] for lot in result["ledger"]], [0, 0])

    def test_small_ordinary_cash(self):
        data = converted_case(2)
        for row in data["activity"]:
            row["size"] *= 100000
            row["usdc_size"] *= 100000
        data["positions"][0]["current_size"] *= 100000
        data["activity"].append(event("REDEEM", 0.01, 0.01))
        result = audit(**data)
        self.assertEqual(result["ordinary_reconciliation"]["cash_flow_net"], 0.01)
        self.assertNotIn("net_disagreement", [r["reason"] for r in result["reasons"]])

    def test_inclusive_combo_limits(self):
        for paid, valid in [(1.01, True), (1.010001, False), (0.99, True), (0.989999, False)]:
            data = redeem_combo(combo_case())
            data["activity"][1]["usdc_size"] = 1
            data["combo_activity"][1]["payout_usdc"] = paid
            receipt = json.loads(render(audit(**data)))
            self.assertEqual(receipt["combo_summary"]["accounted"], int(valid), paid)
        for size, valid in [(4.8, True), (5.2, True), (4.799999, False), (5.200001, False)]:
            data = combo_case()
            data["activity"][0].update(size=5, usdc_size=2)
            data["combo_positions"][0]["current_size"] = size
            self.assertEqual(audit(**data)["combo_summary"]["accounted"], int(valid), size)


class Classification(unittest.TestCase):
    def test_token_only_market(self):
        venue = populate(shared(), quotes=False)
        with tempfile.TemporaryDirectory() as home:
            meta = collect(home, ADDRESS, venue.client)
            self.assertTrue(meta["complete"])
            self.assertEqual(venue.queries("markets"), [])
            self.assertEqual(verify(home, ADDRESS)["cash_flow_net"], 6)

    def test_shared_market(self):
        for mirror in (True, False):
            data = shared(True)
            data["activity"].append(buy(5, token_id="ordinary"))
            venue = populate(data, mirror=mirror)
            with tempfile.TemporaryDirectory() as home:
                meta = collect(home, ADDRESS, venue.client)
                self.assertTrue(meta["complete"])
                self.assertEqual(meta["markets"]["count"], 1)
                result = verify(home, ADDRESS)
                self.assertEqual(result["reasons"], [])
                self.assertEqual(result["buys"], 6)
                self.assertEqual(result["mark_value"], 13.5)
                self.assertEqual(result["cash_flow_net"], 7.5)

    def test_ambiguous_redemption(self):
        for mirror in (True, False):
            data = redeem_combo(shared(True))
            data["activity"][1].update(token_id="", is_combo=False, outcome="")
            data["activity"].append(buy(10, token_id="ordinary"))
            venue = populate(data, mirror=mirror)
            with tempfile.TemporaryDirectory() as home:
                collect(home, ADDRESS, venue.client)
                result = verify(home, ADDRESS)
                self.assertTrue(result["complete"])
                self.assertEqual(result["payouts"], 0)
                self.assertEqual(result["buys"], 4)
                self.assertEqual(
                    result["reasons"][0]["failures"][0]["failure"], "missing_token"
                )
                self.assertEqual(result["combo_summary"]["inferred_redeems"], 0)

    def test_partial_payout_identity(self):
        for missing, flagged, tx in (
            ("payout", False, "Win"),
            ("both", False, "Win"),
            ("both", True, "Win"),
            ("neither", False, " WIN "),
        ):
            with self.subTest(missing=missing, flagged=flagged, tx=tx):
                data = redeem_combo(shared(flagged))
                data["activity"][1].update(token_id="", is_combo=False, outcome="")
                data["activity"].append(buy(10, token_id="ordinary"))
                feed = data["combo_activity"]
                feed[1]["transaction_hash"] = tx
                if missing != "neither":
                    del feed[1]["combo_condition_id"]
                if missing == "both":
                    del feed[0]["combo_condition_id"]
                # A price of 1 makes both allocations look valid if counted twice.
                venue = populate(data, mirror=True)
                venue.markets[CID]["outcomePrices"] = [1, 0]
                with tempfile.TemporaryDirectory() as home:
                    meta = collect(home, ADDRESS, venue.client)
                    result = verify(home, ADDRESS)
                    self.assertEqual(result["payouts"], 0)
                    self.assertEqual(meta["markets"]["count"], 1)
                    self.assertEqual(result["buys"], 4)
                    self.assertEqual(result["mark_value"], 10)
                    self.assertEqual(result["combo_summary"]["inferred_redeems"], 0)
                    self.assertEqual(
                        result["reasons"][0]["failures"][0]["failure"], "missing_token"
                    )

    def test_separate_payout_is_not_ambiguous(self):
        for cid, tx in ((CID, "other"), ("unrelated", "win")):
            with self.subTest(cid=cid, tx=tx):
                data = redeem_combo(shared(False))
                data["activity"][1].update(
                    token_id="",
                    is_combo=False,
                    outcome="",
                    condition_id=cid,
                    transaction_hash=tx,
                )
                data["activity"].append(buy(10, token_id="ordinary", condition_id=cid))
                del data["combo_activity"][1]["combo_condition_id"]
                result = audit(**data, markets={cid: {"outcomePrices": {"Sun": 1}}})
                self.assertEqual(result["payouts"], 20)
                self.assertEqual(result["combo_summary"]["inferred_redeems"], 1)
                self.assertEqual(result["reasons"], [])

    def test_position_isolation(self):
        data = shared()
        data["activity"].append(buy(5, token_id="ordinary"))
        ordinary = position("ordinary", outcome="Sun", current_price=0.7)
        combo = position("first", outcome="Sun", current_price=1)
        for positions in ([ordinary, combo], [combo, ordinary]):
            self.assertEqual(audit(**data, positions=positions)["mark_value"], 13.5)
        for source in ("positions", "closed_positions"):
            data = converted_case(1)
            mix = shared()
            mix["activity"][0].update(condition_id="a", outcome="Yes", outcome_index=0)
            data["activity"].extend(mix["activity"])
            for name in ("combo_activity", "combo_positions"):
                mix[name][0]["combo_condition_id"] = "a"
                data[name] = mix[name]
            data["activity_end"] = mix["activity_end"]
            data["certified"] |= mix["certified"]
            data.setdefault(source, []).append(
                dict(combo, condition_id="a", outcome_index=0, current_size=10)
            )
            result = audit(**data)
            self.assertEqual(result["reasons"], [])
            self.assertEqual(result["converted_events"][0]["mark"], 10)
            self.assertEqual(result["combo_summary"]["accounted"], 1)

    def test_changed_combo_snapshot(self):
        data = converted_case(1)
        data["activity"].append(
            buy(12, name="Yes", condition_id="a", outcome_index=0, token_id="stray")
        )
        venue = populate(data)
        with tempfile.TemporaryDirectory() as home:
            self.assertTrue(collect(home, ADDRESS, venue.client)["complete"])
            before = verify(home, ADDRESS)
            file_for(directory(home, ADDRESS), "combo_positions").write_text(
                json.dumps(
                    [dict(combo_position_id="stray", combo_condition_id="a", current_size=12)]
                ),
                encoding="utf8",
            )
            after = verify(home, ADDRESS)
            self.assertFalse(after["complete"])
            self.assertIn("generation_changed", [r["reason"] for r in after["reasons"]])
            for result in (before, after):
                self.assertEqual(result["converted_events"], [])
                warning = next(
                    r for r in result["reasons"] if r["reason"] == "conversion_unverified"
                )
                self.assertEqual({c["check"] for c in warning["checks"]}, {"C4", "C5"})

    def test_blank_token_report(self):
        data = combo_case()
        data["activity"][0]["token_id"] = ""
        data["combo_positions"].clear()
        data["combo_activity"].clear()
        self.assertIn("Unidentified token", markdown(audit(**data)))


class Coverage(unittest.TestCase):
    def test_snapshot_cycle(self):
        with tempfile.TemporaryDirectory() as home:
            client = Mock()
            client.page.side_effect = [
                ([position(i, i)], cursor) for i, cursor in enumerate(("x", "y", "x", None), 1)
            ]
            meta = {"positions": {"pages": 0, "complete": False}}
            snapshot(Path(home), "positions", ADDRESS, client, 1, meta)
            self.assertEqual(client.page.call_count, 3)
            self.assertEqual(meta["positions"]["reason"], "snapshot_shifted")
            self.assertFalse(meta["positions"]["complete"])

    def test_missing_cash(self):
        row = event("MIGRATION", 1, 1)
        del row["usdc_size"]
        result = audit([row, buy()])
        self.assertIsNone(result["reasons"][0]["usdc"])
        self.assertEqual(result["implied_trade_fees"].get("excluded_trades"), 1)
        self.assertIn("1 from excluded conditions", markdown(result))

    def test_claim_difference(self):
        venue = populate(converted_case(2))
        with tempfile.TemporaryDirectory() as home:
            self.assertTrue(collect(home, ADDRESS, venue.client)["complete"])
            ok = verify(home, ADDRESS, 7)
            self.assertEqual(ok["reasons"], [])
            self.assertIn("can differ materially", ok["totals_scope"])
            result = verify(home, ADDRESS, 107)
            self.assertTrue(result["complete"])
            self.assertIs(result["claim_differs"], True)
            self.assertIs(result["incomplete_walk_warning"], False)
            self.assertEqual(result["reasons"][0]["reason"], "claim_difference")
            self.assertEqual(result["reasons"][0]["difference"], -100)
            self.assertIn("Compare time windows", markdown(result))

    def test_missing_event(self):
        venue = populate(converted_case(1))
        venue.events.clear()
        with tempfile.TemporaryDirectory() as home:
            self.assertFalse(collect(home, ADDRESS, venue.client)["complete"])
            result = verify(home, ADDRESS)
            self.assertTrue(result["mark_incomplete"])
            self.assertIn("Missing event records for \x60final\x60.", markdown(result))


class ReceiptIntegrity(unittest.TestCase):
    def snapshot(self, home):
        meta = collect(home, ADDRESS, populate(dict(activity=[buy(10)])).client)
        self.assertTrue(meta["complete"])
        return directory(home, ADDRESS), meta

    def test_legacy_events(self):
        for value in (1, "some-slug", [None]):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as home:
                root, meta = self.snapshot(home)
                meta.update(
                    walk=4, events=dict(complete=False, pages=1, count=0, missing=value)
                )
                file_for(root, "meta").write_text(json.dumps(meta))
                result = verify(home, ADDRESS)
                self.assertNotIn("Missing event records for", markdown(result))
                self.assertFalse(result["complete"])

    def test_partial_read(self):
        with tempfile.TemporaryDirectory() as home:
            root, meta = self.snapshot(home)
            meta.update(complete=False, activity=dict(complete=False, pages=1, count=1))
            file_for(root, "meta").write_text(json.dumps(meta))
            path = file_for(root, "activity")
            path.write_bytes(path.read_bytes() + b"{")
            result = verify(home, ADDRESS)
            self.assertEqual(result["buys"], 0)
            self.assertIn(
                ("activity", "unreadable_file"),
                [(r.get("endpoint"), r["reason"]) for r in result["reasons"]],
            )

    def test_transient_history(self):
        from polywitness.wallet.verify import fingerprint

        with tempfile.TemporaryDirectory() as home:
            root, meta = self.snapshot(home)
            meta.update(complete=False, activity=dict(complete=False, pages=1, count=1))
            file_for(root, "meta").write_text(json.dumps(meta))
            failures = [True]

            def read(path, *args, **kwargs):
                if failures and path == file_for(root, "activity"):
                    failures.pop()
                    raise PermissionError()
                return fingerprint(path, *args, **kwargs)

            with patch("polywitness.wallet.verify.fingerprint", side_effect=read):
                result = verify(home, ADDRESS)
            self.assertEqual(result["buys"], 4)
            self.assertFalse(result["complete"])

    def test_recovery_gap(self):
        with tempfile.TemporaryDirectory() as home:
            root, _ = self.snapshot(home)
            good = metadata(root)
            for sequence, expected in (
                ([good, {}, {}, good, good], True),
                ([good, {}, {}, {}], False),
            ):
                with patch("polywitness.wallet.verify.metadata", side_effect=sequence):
                    try:
                        result = verify(home, ADDRESS)
                    except ValueError as error:
                        self.fail(str(error))
                self.assertEqual(result["complete"], expected)
                if not expected:
                    self.assertIn(
                        "generation_changed", [r["reason"] for r in result["reasons"]]
                    )

    def test_malformed_closed(self):
        with tempfile.TemporaryDirectory() as home:
            root, _ = self.snapshot(home)
            file_for(root, "closed_positions").write_text("[null]")
            try:
                result = verify(home, ADDRESS)
            except AttributeError as error:
                self.fail(str(error))
            self.assertIn(
                ("closed_positions", "unreadable_file"),
                [(r.get("endpoint"), r["reason"]) for r in result["reasons"]],
            )

    def test_separate_fees(self):
        result = audit([event("FEE", 0, 2), event("REBATE", 0, 1), event("REWARD", 0, 10)])
        self.assertEqual(result["floor_net"], 0)
        result["implied_trade_fees"].update(excluded_trades=3, uncomputable=3)
        result["reasons"].append(dict(reason="partial_walk", missing_events=["ev-1"]))
        report = markdown(result)
        for key in ("fees", "rebates", "rewards"):
            self.assertIn(f"| {key} (outside the nets) |", report)
        self.assertIn(
            "3 uncomputable).\n\nUncomputable trades include 3 from excluded conditions.\n\nNets use",
            report,
        )
        self.assertIn(".\n\n", report.split("Missing event records for ")[1][:17])

    def test_malformed_preview(self):
        for val in ("NaN", "bad", True, "inf"):
            venue = Venue()
            venue.put(position(1, current_value=1, unrealized_pnl=2))

            def change(envelope):
                envelope["data"][0]["current_value"] = val
                return envelope

            venue.rewrite["positions", 1] = change
            try:
                stats = venue.client.summary(ADDRESS)["stats"]
            except ValueError as exc:
                self.fail(str(exc))
            self.assertIsNone(stats["open_positions_preview_value"])
            self.assertEqual(stats["open_unrealized_preview"], 2)
            json.dumps(stats, allow_nan=False)

    def test_preview_profile(self):
        venue = Venue()
        venue.profile = [None]
        venue.summary["leaderboard"]["rank_pnl"] = "0"
        try:
            result = venue.client.summary(ADDRESS)
        except AttributeError as error:
            self.fail(str(error))
        self.assertIsNone(result["windows"]["all"]["pnl_rank"])
        self.assertEqual(result["windows"]["all"]["volume_rank"], 8)
        self.assertIsNone(result["profile"]["name"])

    def test_case_markets(self):
        venue = Venue()
        self.assertIn(CID, venue.client.markets([CID.upper()]))
        self.assertEqual(len(venue.queries("markets")), 1)
