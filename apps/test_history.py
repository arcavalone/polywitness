"""Small local archives exercise ordering, clock, evidence and identity checks."""

import io
import json
import lzma
import sqlite3
import tarfile
import tempfile
import unittest
from pathlib import Path

from history import meridian, pmxt, pmxt_tar, rebuild, selection_rows


def book(t=1000000, **fields):
    return dict(
        dict(
            market_slug="btc",
            received_us=t,
            source_us=t - 100,
            event_type="book",
            bid_prices=[0.5],
            bid_sizes=[3],
            ask_prices=[0.55, 0.6],
            ask_sizes=[2, 3],
        ),
        **fields,
    )


def update(t, **fields):
    return book(
        t,
        **dict(
            dict(
                event_type="price_change",
                pc_side="SELL",
                pc_price=0.55,
                pc_size=0,
                best_bid=0.5,
                best_ask=0.6,
            ),
            **fields,
        ),
    )


class HistoricalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "data"

    def test_no_lookahead_and_top_mismatch_until_snapshot(self):
        rows = [
            book(),
            update(1000001),
            update(1001001, best_ask=0.7),
            update(1002001),
            book(1004000),
            book(1006000, event_type="market_resolved"),
            book(1008000),
        ]
        points = rebuild(rows, "btc", [999, 1000, 1001, 1002, 1003, 1004, 1006, 1008, 1009])[
            "points"
        ]
        self.assertEqual(points[0]["state"], "gap")
        self.assertEqual(points[1]["asks"][0], ["0.55", "2"])
        self.assertEqual(points[2]["asks"], [["0.6", "3"]])
        self.assertEqual(
            [p["state"] for p in points[3:]], ["gap", "gap", "ok", "gap", "gap", "gap"]
        )
        self.assertEqual(points[-1]["reason"], "outside")

    def test_same_timestamp_uses_file_order_and_stale_rows_expire(self):
        points = rebuild([book(), update(1000000), book(2000000)], "btc", [1000, 1500])[
            "points"
        ]
        self.assertEqual(points[0]["asks"], [["0.6", "3"]])
        self.assertEqual(points[1]["reason"], "stale")
        for rows in [[book(), book(1)], [book(market_slug="eth")], [book(bid_sizes=[])]]:
            with self.assertRaises(ValueError):
                rebuild(rows, "btc", [2000])

    def test_corrupt_clocks_and_crossed_quotes(self):
        for first, why in [
            (book(source_us=1000001), "clock"),
            (book(bid_prices=[0.56]), "crossed"),
        ]:
            p = rebuild([first, book(2000000)], "btc", [1000])["points"][0]
            self.assertEqual(p["reason"], why)

    def test_metadata_bad_clock_or_cross_requires_new_full_snapshot(self):
        for rows, why in [
            ([book(), book(2000000, event_type="tick_size_change")], "tick change"),
            ([book(), update(2000000, source_us=900000)], "clock"),
            ([book(bid_prices=[0.56]), update(2000000, best_bid=0.56)], "crossed"),
        ]:
            points = rebuild(
                [*rows, update(2001000), book(2002000)], "btc", [2000, 2001, 2002]
            )["points"]
            self.assertEqual([p.get("reason") for p in points], [why, why, None])
        for stamp in [False, -1, 1.5, 10**14]:
            with self.assertRaises(ValueError):
                rebuild([book()], "btc", [stamp])

    def test_meridian_identity_clock_and_gaps(self):
        db = sqlite3.connect(self.path)
        db.execute("create table books (slug text,t real,source real,data blob)")
        b = dict(
            market="a",
            at=1.9980001,
            asof=1.1,
            bids=[[[0.4, 5]], []],
            asks=[[[0.5, 8]], []],
            fee=0.05,
            minimum=5,
        )
        db.execute(
            "insert into books values(?,?,?,?)", ("a", b["at"], b["asof"], json.dumps(b))
        )
        db.commit()
        db.close()
        raw = self.path.read_bytes()
        fill = dict(
            token_id="1",
            outcome_index="0",
            slug="a",
            side="BUY",
            transaction_hash="0x" + "a" * 64,
            timestamp=1,
            original_size=11,
            price=".5",
        )
        first = meridian(self.path, [fill], 1000)
        self.assertEqual(first["points"][0]["reason"], "stale")
        deep = meridian(self.path, [fill], 1000, 3000)
        self.assertEqual(deep["points"][0]["receivedUs"], 1998001)
        self.assertEqual(deep["points"][0]["feeRate"], "0.05")
        self.assertEqual(meridian(self.path, [fill], 998, 3000)["points"][0]["state"], "gap")
        self.assertEqual(self.path.read_bytes(), raw)
        for invalid in [
            [fill, fill],
            [fill, dict(fill, transaction_hash="0x" + "A" * 64)],
            [dict(fill, transaction_hash="")],
            [dict(fill, timestamp="0.9999999")],
            [fill, dict(fill, token_id="2")],
            [dict(fill, outcome_index=2)],
            [dict(fill, slug="*")],
        ]:
            with self.subTest(identity=invalid), self.assertRaises(ValueError):
                meridian(self.path, invalid, 1000)
        db = sqlite3.connect(self.path)
        try:
            for stamp, expected in [(1.4999999, "stale"), (1.9980002, "clock")]:
                db.execute(
                    "update books set source=?,data=?", (stamp, json.dumps(dict(b, asof=stamp)))
                )
                db.commit()
                frame = meridian(self.path, [fill], 1000)["points"][0]
                with self.subTest(clock=expected):
                    self.assertEqual(frame.get("reason"), expected)
        finally:
            db.close()
        Path(str(self.path) + "-wal").touch()
        with self.assertRaises(ValueError):
            meridian(self.path, [fill], 1000)

    def test_selection_fields_preserve_the_same_membership(self):
        head = (
            "id,timestamp,transaction_hash,token_id,outcome_index,slug,side,price,original_size"
        )
        row = "example,1000,0x" + "a" * 64 + ",1,0,market,buy,0.3,10"
        for data in (head + "\n" + row, head + ",lag\n" + row + ",10\n" + row + ",1\n"):
            self.path.write_text(data)
            picked = selection_rows(self.path, "example")
            self.assertEqual(len(picked), 1)
            self.assertEqual(picked[0]["price"], "0.3")
        for data in (
            head + ",price\n" + row + ",0.9",
            head + ",lag\n" + row,
            head + "\n" + row + ",extra",
            head + ",lag\n" + row + ",10\n",
            head + ",lag\n" + row + ",1\n" + row + ",bad",
            head + "\n" + (row + "\n") * 257,
        ):
            self.path.write_text(data)
            with self.assertRaises(ValueError):
                selection_rows(self.path, "example")

    def test_quote_only_archives(self):
        cond = "0x" + "a" * 64
        self.path.write_text(
            json.dumps(dict(quotes={cond: [[1.0, 0.2, 0.3], [1.0, 0.8, 0.7]]}))
        )
        q = pmxt(self.path, cond)
        self.assertEqual(q["quotes"]["usable"], 1)
        self.assertFalse(q["points"])
        event = dict(m=cond, k="q", bb="0.1", ba="0.2", t="2026-07-17 10:02:00+00:00", s="U")
        rows = [event, dict(event, s="D"), dict(event, k="t")]
        data = lzma.compress(("\n".join(map(json.dumps, rows))).encode())
        with tarfile.open(self.path, "w") as tar:
            info = tarfile.TarInfo("2026-07-17T10.jsonl.xz")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        q = pmxt_tar(self.path, "2026-07-17T10", cond, "U")
        self.assertEqual((q["quotes"]["total"], q["quotes"]["prints"]), (1, 1))
        self.assertFalse(q["points"])
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
