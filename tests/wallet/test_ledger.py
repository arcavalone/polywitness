import csv
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from polywitness.cli import main
from polywitness.demo.generate import wallet
from polywitness.wallet.collector import directory, file_for
from polywitness.wallet.ledger import COLUMNS, Ledger, newest_first
from polywitness.wallet.verify import verify


def parsed(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline="")))


class Rows(unittest.TestCase):
    def test_order(self):
        rows = [dict(timestamp=t, title=n) for n, t in zip("abcde", (1, 3, None, 3, True))]
        titles = "".join(row["title"] for row in newest_first(rows))
        self.assertEqual(titles, "bdace")

    def test_identity(self):
        rows = [dict(timestamp=2, size=1.5), dict(timestamp=1, size=2)]
        key = Ledger(rows, True).id
        self.assertRegex(key, r"\A[0-9a-f]{32}\Z")
        self.assertEqual(Ledger([dict(row, icon="x") for row in rows], True).id, key)
        for changed in (rows[::-1], rows[:1], [dict(rows[0], size=1.6), rows[1]]):
            self.assertNotEqual(Ledger(changed, True).id, key)
        self.assertNotEqual(Ledger(rows, False).id, key)

    def test_token_search(self):
        ledger = Ledger([dict(token_id=0), dict(token_id="71"), dict(size=1)], True)
        self.assertEqual(ledger.select(search="0"), [0])
        self.assertEqual(ledger.select(search="71"), [1])

    def test_damaged_values(self):
        rows = [
            dict(timestamp=True, size=float("nan"), price=float("inf"), title=["x"], side={}),
            dict(timestamp=10**30, size="5", type=7),
        ]
        page = Ledger(rows, False).page()
        self.assertEqual(
            [page["rows"][0][name] for name in ("timestamp", "size", "price", "title", "side")],
            [None] * 5,
        )
        first, second = parsed(Ledger(rows, False).csv()[1])
        self.assertEqual((first["time_utc"], first["shares"]), ("", ""))
        self.assertEqual((second["time_utc"], second["shares"]), ("", "5"))
        self.assertEqual(second["history_complete"], "no")

    def test_csv(self):
        title = 'Rain, "heavy"\nby noon? \u2614'
        row = dict(
            timestamp=1700000000,
            type="TRADE",
            side="BUY",
            title=title,
            outcome="Yes",
            size=0.1,
            price=1e-07,
            usdc_size="12.340000000000000001",
            transaction_hash="0xt",
            condition_id="0xc",
            token_id="123456789012345",
        )
        ledger = Ledger([row, dict(type="REDEEM")], True)
        matched, data = ledger.csv("BUY")
        self.assertEqual(matched, 1)
        [saved] = parsed(data)
        self.assertEqual(tuple(saved), COLUMNS)
        self.assertEqual(
            list(saved.values()),
            ["1", "2023-11-14 22:13:20", "1700000000", "TRADE", "BUY", title, "Yes", "0.1"]
            + ["1e-07", "12.340000000000000001", "0xt", "0xc", "123456789012345"]
            + [ledger.id, "yes"],
        )

    def test_csv_formulas(self):
        for text in ("=1+1", "+cmd", "-cmd", "@SUM(A1)", "\t=1+1", " =1"):
            with self.subTest(text=text):
                [saved] = parsed(Ledger([dict(title=text, size="-5")], True).csv()[1])
                self.assertEqual(saved["market"], "'" + text)
                self.assertEqual(saved["shares"], "-5")

    def test_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            address = wallet(root)

            def run(*options):
                out = io.StringIO()
                with (
                    patch.dict(os.environ, POLYWITNESS_HOME=tmp, POLYWITNESS_OFFLINE="1"),
                    redirect_stdout(out),
                ):
                    self.assertEqual(main(["wallet", "ledger", *options]), 0)
                return json.loads(out.getvalue())

            out = root / "exports" / "all.csv"
            result = run(address, "--out", str(out))
            rows = parsed(out.read_bytes())
            self.assertEqual(result["rows"], len(rows))
            self.assertEqual(result["matched"], len(rows))
            self.assertTrue(result["history_complete"])
            self.assertEqual({row["ledger"] for row in rows}, {result["ledger"]})
            self.assertNotIn(address.encode(), out.read_bytes())
            sells = run(address, "--action", "SELL", "--search", "dry", "--out", str(out))
            self.assertEqual(sells["ledger"], result["ledger"])
            rows = parsed(out.read_bytes())
            self.assertEqual({(r["side"], r["outcome"]) for r in rows}, {("SELL", "Dry")})
            self.assertEqual(sells["matched"], len(rows))

            history = file_for(directory(root, address), "activity")
            before = history.read_bytes()
            errors = io.StringIO()
            with self.assertRaises(SystemExit), redirect_stderr(errors):
                run(address, "--out", str(history))
            with self.assertRaises(SystemExit), redirect_stderr(errors):
                run("--demo", "--out", str(history))
            self.assertIn("outside the saved wallet folders", errors.getvalue())
            self.assertEqual(history.read_bytes(), before)
            history.write_bytes(history.read_bytes() + b'{"type": "REWARD"}\n')
            self.assertFalse(run(address, "--out", str(out))["history_complete"])
            self.assertEqual({r["history_complete"] for r in parsed(out.read_bytes())}, {"no"})

    def test_misplaced_wallet(self):
        with tempfile.TemporaryDirectory() as tmp:
            address = wallet(Path(tmp))
            history = file_for(directory(tmp, address), "activity")
            padded = history.read_text(encoding="utf8").replace(address, f" {address.upper()} ")
            history.write_text(padded.replace("0X", "0x"), encoding="utf8")
            self.assertEqual(verify(tmp, address)["address"], address)
            other = "0x" + "b" * 40
            directory(tmp, address).rename(directory(tmp, other))
            with self.assertRaisesRegex(ValueError, "another wallet"):
                verify(tmp, other)
