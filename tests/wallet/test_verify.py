import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from polywitness.cli import main
from polywitness.demo.generate import wallet
from polywitness.wallet.collector import checkpoint_data, directory, read, save
from polywitness.wallet.report import markdown, render, write
from polywitness.wallet.verify import verify


class Receipts(unittest.TestCase):
    def test_cli_still_renders_nonfinite_as_null(self):
        from unittest.mock import patch

        from .fakev2 import ADDRESS

        output = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("polywitness.cli.home", return_value=Path(tmp)),
            patch(
                "polywitness.wallet.client.PolymarketClient.summary",
                return_value={"position_pnl": float("inf")},
            ),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(main(["wallet", "summary", ADDRESS]), 0)
        self.assertEqual(json.loads(output.getvalue()), {"position_pnl": None})

    def test_converted_receipts(self):
        from polywitness.wallet.collector import collect, file_for

        from .fakev2 import ADDRESS, Venue
        from .test_invariants import converted_case

        with tempfile.TemporaryDirectory() as tmp:
            source = Venue()
            data = converted_case(2)
            source.events = data["events"]
            source.add(*(dict(r, proxy_wallet=ADDRESS) for r in data["activity"]))
            source.put(
                *(
                    dict(r, token_id=str(i), proxy_wallet=ADDRESS)
                    for i, r in enumerate(data["positions"])
                )
            )
            source.markets = {c: dict(conditionId=c) for c in "abc"}
            meta = collect(tmp, ADDRESS, source.client)
            path = directory(tmp, ADDRESS)
            result = verify(tmp, ADDRESS)
            self.assertTrue(result["complete"])
            self.assertEqual(result["converted_events"][0]["net"], 7)
            for name in ("activity", "closed_positions", "markets"):
                progress = dict(
                    meta[name],
                    complete=False,
                    reason="snapshot_page_limit" if name != "activity" else "history_shifted",
                )
                save(path, "meta", dict(meta, complete=False, **{name: progress}))
                self.assertEqual(
                    bool(verify(tmp, ADDRESS)["converted_events"]), name == "markets"
                )
            save(path, "meta", dict(meta, walk=4))
            self.assertEqual(verify(tmp, ADDRESS)["converted_events"], [])
            save(path, "meta", meta)
            file = file_for(path, "events")
            file.write_bytes(file.read_bytes() + b" ")
            self.assertEqual(verify(tmp, ADDRESS)["converted_events"], [])

    def test_combo_receipts(self):
        from polywitness.wallet.collector import collect, file_for

        from .fakev2 import ADDRESS, Venue
        from .test_invariants import combo_case

        with tempfile.TemporaryDirectory() as tmp:
            source = Venue()
            data = combo_case()
            source.add(dict(data["activity"][0], proxy_wallet=ADDRESS))
            for name in source.combos:
                source.combos[name] = [dict(r, proxy_wallet=ADDRESS) for r in data[name]]
            meta = collect(tmp, ADDRESS, source.client)
            path = directory(tmp, ADDRESS)
            self.assertTrue(meta["complete"])
            self.assertEqual(verify(tmp, ADDRESS)["combo_summary"]["accounted"], 1)
            save(
                path,
                "meta",
                dict(
                    meta,
                    complete=False,
                    combo_activity=dict(
                        meta["combo_activity"], complete=False, reason="snapshot_page_limit"
                    ),
                ),
            )
            self.assertEqual(verify(tmp, ADDRESS)["buys"], 0)
            save(path, "meta", meta)
            file = file_for(path, "combo_positions")
            file.write_bytes(file.read_bytes() + b" ")
            self.assertEqual(verify(tmp, ADDRESS)["buys"], 0)

    def test_accounting_markdown(self):
        from polywitness.wallet.forensics import audit
        from polywitness.wallet.report import markdown

        from .test_invariants import combo_case, converted_case, redeem_combo

        data = converted_case(2)
        text = markdown(audit(**data))
        for expected in (
            "## Converted events",
            "| `final` | 1 | 10.00000000 | 10.00000000 | 3 / 1 | 2.00000000 | 5.00000000 |",
            "| conversion_releases | 10.00000000 |",
            "| realized | unknown |",
            "average-cost total are not computed",
            "agree within",
            "ordinary_reconciliation",
            "converted_events",
        ):
            self.assertIn(expected, text)
        data["positions"][0].update(current_size=12)
        self.assertIn("Excluded `final`. Failed checks C4", markdown(audit(**data)))
        data["events"].clear()
        self.assertIn(
            "The audit cannot model conversions. The reconstructed totals are unusable for this wallet.",
            markdown(audit(**data)),
        )
        text = markdown(audit(**combo_case()))
        self.assertIn("1 accounted, 0 inferred redemptions, 1 unpriced, 0 excluded", text)
        self.assertIn("combo_summary.open_entry_cost (outside the nets) | 4.00000000", text)
        self.assertIn(
            "1 inferred redemption", markdown(audit(**redeem_combo(combo_case(), False)))
        )
        data = combo_case()
        data["combo_activity"].clear()
        text = markdown(audit(**data))
        self.assertIn("Combo positions excluded", text)
        self.assertIn("Token `first` failed `feed_missing`", text)

    def test_repeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            address = wallet(root)
            path = directory(root, address)
            meta = read(path, "meta")
            progress = meta["activity"]
            progress.update(
                complete=False,
                limit=1000,
                cursor=None,
                seek=progress["end"],
                last_ts=read(path, "activity")[-1]["timestamp"],
                refresh=False,
                draft_sha256=progress.pop("sha256"),
            )
            save(path, "meta", meta)
            for folder in ["a", "b"]:
                write(verify(root, address, 2.5), root / folder)
            for name in ["audit.md", "audit.json"]:
                a, b = [(root / folder / name).read_bytes() for folder in ("a", "b")]
                self.assertEqual(a, b)
                self.assertIn(b"partial_walk", a)
                self.assertIn(b"floor_net", a)
                self.assertIn(b"mark_to_market_net", a)
            data = json.loads((root / "a" / "audit.json").read_text())
            self.assertTrue(data["incomplete_walk_warning"])
            self.assertIs(data.get("claim_differs"), False)
            for key in ("floor_net", "mark_to_market_net"):
                self.assertAlmostEqual(data["reconstructed_minus_claim"][key], data[key] - 2.5)
            self.assertEqual(render(0.5), "0.5000000000")

    def test_claim_difference(self):
        with tempfile.TemporaryDirectory() as tmp:
            address = wallet(tmp)
            default = verify(tmp, address)
            self.assertNotIn("claim_differs", default)

            result = verify(tmp, address, 0)
            self.assertTrue(result["complete"])
            self.assertFalse(result["incomplete_walk_warning"])
            self.assertIs(result.get("claim_differs"), True)
            self.assertEqual([r["reason"] for r in result["reasons"]], ["claim_difference"])
            self.assertIn("differs from the claim beyond the audit tolerance", markdown(result))

            match = verify(tmp, address, default["mark_to_market_net"])
            self.assertIs(match.get("claim_differs"), False)
            self.assertFalse(match["incomplete_walk_warning"])
            self.assertEqual(match["reasons"], [])

            invalid = verify(tmp, address, "invalid")
            self.assertIs(invalid.get("claim_differs"), False)
            self.assertTrue(invalid["incomplete_walk_warning"])
            self.assertEqual(
                invalid["reasons"], [dict(reason="invalid_value", field="claimed_pnl")]
            )

    def test_cli(self):
        for command in ["collect", "summary", "verify"]:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["wallet", command, "--demo"]), 0)
            self.assertIsInstance(json.loads(out.getvalue()), dict)
            if command == "verify":
                self.assertTrue(json.loads(out.getvalue())["complete"])

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["wallet", "verify", "--demo", "--claimed-pnl", "0"]), 0)
        result = json.loads(out.getvalue())
        self.assertIs(result.get("claim_differs"), True)
        self.assertFalse(result["incomplete_walk_warning"])
        self.assertIn("claim_difference", [r["reason"] for r in result["reasons"]])

    def test_walk_version_requires_integer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            address = wallet(root)
            path = directory(root, address)
            meta = read(path, "meta")
            for value in (5.0, "5", 4.0, "4", False, None):
                with self.subTest(value=value):
                    save(path, "meta", dict(meta, walk=value))
                    self.assertIsNone(checkpoint_data(path))
                    receipt = verify(root, address)
                    self.assertFalse(receipt["complete"])
                    self.assertIsNone(receipt["generation"])
                    self.assertEqual(
                        {r["reason"] for r in receipt["reasons"] if "endpoint" in r},
                        {"unreadable_file"},
                    )
            save(path, "meta", dict(meta, walk=3))
            legacy = verify(root, address)
            self.assertFalse(legacy["complete"])
            self.assertIn("legacy_receipt", [r["reason"] for r in legacy["reasons"]])
            save(path, "meta", meta)
            self.assertTrue(verify(root, address)["complete"])

    def test_zero_value_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            address = wallet(root)
            path = directory(root, address)
            activity = read(path, "activity")
            positions = read(path, "positions")
            positions[1].update(redeemable=True, current_value=0)
            position_signature = save(path, "positions", positions)
            meta = read(path, "meta")
            meta["positions"].update(position_signature)
            save(path, "meta", meta)
            before = verify(root, address)
            for size in (3, 7):
                activity.append(
                    dict(
                        condition_id=activity[0]["condition_id"],
                        type="REDEEM",
                        timestamp=activity[0]["timestamp"] + 1,
                        size=size,
                        usdc_size=0,
                        outcome="Dry",
                    )
                )
            save(path, "activity", activity)
            from polywitness.wallet.collector import file_for, fingerprint

            meta["activity"].update(fingerprint(file_for(path, "activity")))
            save(path, "meta", meta)
            result = verify(root, address)
            write(result, root)
            data = json.loads((root / "audit.json").read_text())
            self.assertNotIn("skipped_zero_redeems", data)
            self.assertIn("Zero-value REDEEM", (root / "audit.md").read_text())
            self.assertEqual(data["ledger"][0]["redeemed"], 10)
            self.assertAlmostEqual(result["realized"], before["realized"] - 5.1)
            self.assertAlmostEqual(result["unrealized"], before["unrealized"] + 5.1)
            self.assertFalse(result["incomplete_walk_warning"])
            for key in (
                "payouts",
                "winners",
                "cash_flow_net",
                "share_weighted_net",
                "reasons",
            ):
                if key == "share_weighted_net":
                    self.assertAlmostEqual(result[key], before[key])
                else:
                    self.assertEqual(result[key], before[key])

    def test_damaged_wallet_command(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            address = wallet(root)
            path = directory(root, address)
            (path / "activity.jsonl").write_bytes((path / "activity.jsonl").read_bytes()[:-3])
            out = io.StringIO()
            with (
                patch("polywitness.cli.home", return_value=root),
                contextlib.redirect_stdout(out),
            ):
                self.assertEqual(main(["wallet", "verify", address]), 0)
            result = json.loads(out.getvalue())
            self.assertEqual(json.loads((path / "audit.json").read_bytes()), result)
            self.assertFalse(result["complete"])
            self.assertIsNone(result["generation"])
            self.assertIn("activity rows read (4)", result["totals_scope"])
