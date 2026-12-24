"""Check full receipts and trade order while removing repeated work in verify."""

import hashlib
import json
import tempfile
import unittest
from base64 import b64encode
from decimal import Decimal
from unittest.mock import patch

from polywitness.demo.generate import wallet
from polywitness.wallet import forensics
from polywitness.wallet.collector import HISTORIES, directory, file_for, fingerprint, read, save
from polywitness.wallet.forensics import FEE_CHANGE, FEE_ERA, SPORTS_CHANGE
from polywitness.wallet.verify import verify

from .fakev2 import CID
from .test_historical_fees import gamma
from .test_invariants import buy, combo_case, converted_case, event, redeem_combo

CUTOFF = FEE_CHANGE + 60


def mixed_wallet(home):
    address = wallet(home)
    root = directory(home, address)
    meta = read(root, "meta")
    data = converted_case(2)
    combo = redeem_combo(combo_case())
    for row in data["activity"]:
        row["token_id"] = row["condition_id"]
    tied = dict(
        buy(4, 0.5, timestamp=SPORTS_CHANGE, token_id="tie-z"),
        size="4.000000",
        usdc_size="2.05",
    )
    activity = [
        *data["activity"],
        *combo["activity"],
        buy(2, 0.5, timestamp=FEE_ERA - 1, token_id="pre-fee"),
        dict(
            buy(4, 0.5, timestamp=SPORTS_CHANGE - 1, token_id="early-sports"),
            usdc_size="2.03",
        ),
        tied,
        dict(tied, token_id="tie-a"),
        buy(1, timestamp=SPORTS_CHANGE, token_id="first-buy"),
        event(
            "TRADE",
            1,
            0.5,
            "Sun",
            timestamp=SPORTS_CHANGE,
            token_id="sale",
            side="SELL",
            price=0.5,
        ),
        event("SPLIT", 1, 1, timestamp=SPORTS_CHANGE, token_id="split"),
        event("MERGE", 1, 1, timestamp=SPORTS_CHANGE, token_id="merge"),
        dict(buy(4, 0.5, timestamp=FEE_CHANGE, token_id="snapshot"), usdc_size="2.01"),
        buy(1, condition_id="bad-fee", timestamp=FEE_CHANGE, token_id="no-rate"),
        dict(
            buy(1, condition_id="bad-fee", timestamp=FEE_CHANGE + 1, token_id="no-price"),
            price="invalid",
        ),
        event("REWARD", 0, 0.01, timestamp=FEE_CHANGE + 2, token_id="reward"),
    ]
    activity.sort(key=lambda row: row["timestamp"], reverse=True)
    positions = [dict(row, token_id="held") for row in data["positions"]]
    snapshots = dict(
        activity=activity,
        trades=[row for row in activity if row["type"] == "TRADE"],
        positions=positions,
        combo_activity=combo["combo_activity"],
        events=data["events"],
        markets={CID: gamma(".01", "sports_fees_v2"), "bad-fee": dict(gamma(), feeSchedule={})},
    )
    for name, rows in snapshots.items():
        measured = save(root, name, rows)
        if name in HISTORIES:
            measured = dict(fingerprint(file_for(root, name)), end=CUTOFF)
        meta[name].update(measured, pages=1)
    meta["positions"]["zero_clock"] = 0
    save(root, "meta", dict(meta, generation="mixed-fixture"))
    return address


class VerifyPerformance(unittest.TestCase):
    def test_small_mixed_receipt_and_order(self):
        with tempfile.TemporaryDirectory() as home:
            address = mixed_wallet(home)
            with patch.object(forensics, "ledger_key", wraps=forensics.ledger_key) as posted:
                result = verify(home, address, 4.25, claim_timestamp=CUTOFF)
        self.assertTrue(result["complete"])
        self.assertEqual(len(result["converted_events"]), 1)
        self.assertEqual(result["combo_summary"]["accounted"], 1)
        self.assertEqual(
            [entry.args[0]["token_id"] for entry in posted.call_args_list],
            [
                "pre-fee",
                "a",
                "b",
                "risk",
                "early-sports",
                "split",
                "first-buy",
                "tie-z",
                "tie-a",
                "sale",
                "merge",
                "snapshot",
                "no-rate",
                "no-price",
                "reward",
            ],
        )
        # The rest of the receipt must not move when these explanations change.
        self.assertTrue(result.pop("cash_by_market")["agrees"])
        self.assertEqual(result.pop("claim_check")["reason"], "incomplete_history")
        # JSON's shortest round-trip representation also distinguishes signed zero.
        payload = json.dumps(result, sort_keys=True, allow_nan=False).encode()
        self.assertEqual(
            b64encode(hashlib.sha256(payload).digest()).decode("ascii"),
            "IdLt+sYzgvBbtpDoToEt/z++9BaMO5iNIvYjqtcvKOk=",
        )

    def test_reuses_fee_work(self):
        with tempfile.TemporaryDirectory() as home:
            address = mixed_wallet(home)
            with (
                patch.object(forensics, "fee_rates", wraps=forensics.fee_rates) as rates,
                patch.object(forensics, "implied_fee", wraps=forensics.implied_fee) as fees,
            ):
                verify(home, address)
        self.assertEqual(
            [entry.args[0]["token_id"] for entry in fees.call_args_list],
            [
                "pre-fee",
                "early-sports",
                "first-buy",
                "tie-z",
                "tie-a",
                "sale",
                "snapshot",
                "no-rate",
                "no-price",
                "a",
                "b",
                "first",
            ],
        )
        self.assertEqual(rates.call_count, 6)
        self.assertEqual(sum("notional" in entry.kwargs for entry in fees.call_args_list), 6)

    def test_order_reuses_json_encoder(self):
        with patch.object(forensics.json, "dumps", wraps=json.dumps) as dumps:
            forensics.order(buy())
        dumps.assert_not_called()

    def test_share_arithmetic_reuses_decimals(self):
        shares = Decimal("10000000000.000001")
        self.assertIs(forensics.decimal_shares(shares), shares)
        self.assertEqual(forensics.decimal_shares(str(shares)), shares)
