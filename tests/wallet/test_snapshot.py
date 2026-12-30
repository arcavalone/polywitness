"""Synthetic wallet refreshes and local receipt consistency."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from polywitness.wallet.collector import collect, directory, read, save
from polywitness.wallet.verify import verify

from .fakev2 import (
    ADDRESS,
    CID,
    SIBLING,
    Venue,
    account,
    buy,
    interrupt,
    market,
    position,
    refused,
    reply,
    shift,
)


class Snapshots(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = directory(self.home, ADDRESS)

    def test_combo_order(self):
        feed = dict(
            id="tx-3",
            combo_position_id="c",
            block_number=4,
            proxy_wallet=ADDRESS,
            timestamp=2**32,
        )
        pos = dict(combo_position_id="c", updated_at_micros=3, proxy_wallet=ADDRESS)
        invalid = "invalid_snapshot_row"
        shifted = "snapshot_shifted"
        for endpoint, first, changes in (
            (
                "combo_activity",
                feed,
                [
                    (dict(id="xx-1", block_number=5, proxy_wallet=SIBLING), shifted),
                    (dict(id="xx-4"), shifted),
                    ({}, shifted),
                    (dict(id="bad"), invalid),
                    (dict(id="xx-z"), invalid),
                    (dict(block_number=True), invalid),
                    (dict(combo_position_id=""), invalid),
                    (dict(id="xx-2"), None),
                ],
            ),
            (
                "combo_positions",
                pos,
                [
                    (dict(combo_position_id="new", updated_at_micros=0), shifted),
                    (dict(updated_at_micros=None), invalid),
                    ({}, shifted),
                    (dict(updated_at_micros=4), None),
                ],
            ),
        ):
            for i, (change, reason) in enumerate(changes):
                with self.subTest(endpoint=endpoint, change=change):
                    home = self.home / (endpoint + str(i))
                    venue = Venue()
                    venue.combos[endpoint] = [first, first]
                    venue.rewrite[endpoint, 2] = lambda p: dict(p, data=[dict(first, **change)])
                    meta = collect(home, ADDRESS, venue.client, 1)
                    self.assertEqual(meta["complete"], reason is None)
                    self.assertEqual(meta[endpoint].get("reason"), reason)
                    if not reason:
                        rows = read(directory(home, ADDRESS), endpoint)
                        if endpoint == "combo_activity":
                            self.assertEqual([r["id"] for r in rows], ["tx-3", "xx-2"])
                            self.assertEqual(rows[0]["timestamp"], 2**32)
                        else:
                            self.assertEqual(meta[endpoint]["repeated"], 1)
                            self.assertEqual([r["updated_at_micros"] for r in rows], [4])

    def test_combo_snapshot_scope(self):
        for endpoint in ("combo_activity", "combo_positions"):
            for failure in (
                "snapshot_page_limit",
                "cursor_refused",
                "snapshot_shifted",
                "row_wallet_unknown",
                None,
            ):
                with self.subTest(endpoint=endpoint, failure=failure):
                    home = self.home / (endpoint + str(failure))
                    venue = Venue()
                    venue.accounts[ADDRESS] = [SIBLING]
                    venue.combos[endpoint] = [
                        dict(
                            id=f"tx-{i}",
                            combo_position_id=str(i),
                            proxy_wallet=wallet,
                            updated_at_micros=i,
                            block_number=i,
                        )
                        for i, wallet in enumerate([ADDRESS, SIBLING])
                    ]
                    if failure == "cursor_refused":
                        venue.faults[endpoint, 2] = refused()
                    if failure == "snapshot_shifted":
                        venue.rewrite[endpoint, 2] = lambda p: dict(p, data=[])
                    if failure == "row_wallet_unknown":
                        venue.rewrite[endpoint, 2] = lambda p: dict(
                            p, data=[dict(p["data"][0], proxy_wallet=None)]
                        )
                    with patch(
                        "polywitness.wallet.collector.SNAPSHOT_PAGE_LIMIT",
                        1 if failure == "snapshot_page_limit" else 2,
                    ):
                        result = collect(home, ADDRESS, venue.client, 1)
                    self.assertEqual(result["complete"], not failure)
                    self.assertEqual(result[endpoint].get("reason"), failure)
                    if not failure:
                        self.assertEqual(result[endpoint]["excluded"], 1)
                        self.assertEqual(
                            [
                                r["proxy_wallet"]
                                for r in read(directory(home, ADDRESS), endpoint)
                            ],
                            [ADDRESS],
                        )
                    self.assertEqual(
                        venue.counts[endpoint], 1 if failure == "snapshot_page_limit" else 2
                    )

    def test_empty_snapshot_continuation(self):
        for endpoint, status in (("positions", "OPEN"), ("closed_positions", "CLOSED")):
            for sibling in (False, True):
                with self.subTest(status=status, sibling=sibling):
                    venue = Venue()
                    venue.put(position("1", 10), position("2", 11), status=status)
                    if sibling:
                        venue.rewrite[endpoint, 2] = lambda p: dict(
                            p, data=[dict(p["data"][0], proxy_wallet=SIBLING)]
                        )
                    else:
                        venue.faults[endpoint, 2] = reply(
                            dict(data=[], pagination=dict(has_more=False, next_cursor=None))
                        )
                    result = collect(
                        self.home / f"{status}-{sibling}", ADDRESS, venue.client, 1
                    )
                    self.assertEqual(result["complete"], sibling)
                    self.assertEqual(result[endpoint]["count"], 1)
                    if sibling:
                        self.assertEqual(result[endpoint]["excluded"], 1)
                    else:
                        self.assertEqual(result[endpoint]["reason"], "snapshot_shifted")
        empty = collect(self.home / "empty", ADDRESS, Venue().client, 1)
        self.assertTrue(empty["complete"])
        self.assertEqual([empty[k]["count"] for k in ("positions", "closed_positions")], [0, 0])

    def test_shifted_positions(self):
        self.assertTrue(collect(self.home, ADDRESS, account())["complete"])
        unstable = account(2, 0.3)
        shift(unstable, "activity", "trades")
        changed = collect(self.home, ADDRESS, unstable)
        self.assertEqual(changed["activity"].get("reason"), "history_shifted")
        fresh = account(2, 0.8)
        self.assertTrue(collect(self.home, ADDRESS, fresh)["complete"])
        receipt = verify(self.home, ADDRESS)
        control = self.home / "control"
        collect(control, ADDRESS, account(2, 0.8))
        self.assertEqual(receipt["mark_value"], verify(control, ADDRESS)["mark_value"])
        self.assertEqual(receipt["mark_value"], 1.6)
        self.assertFalse(receipt["incomplete_walk_warning"])
        for name in ("positions", "closed_positions", "markets"):
            self.assertIn(name, fresh.transport.counts)

    def test_saved_quote_after_history_shift(self):
        def purchases(n, price):
            client = account(0, price, hidden=case != "both with a position")
            for pos in client.transport.books["OPEN"].values():
                del pos["current_price"]
            for route in ("activity", "trades"):
                for k in range(1 if route == "trades" and activity_only else n):
                    client.transport.add(buy(k, size=2, price=0.25, usdc_size=0.5), route=route)
            return client

        for case in ("activity only", "both", "both with a position", "reply available"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as home:
                activity_only = case == "activity only"
                source = purchases(1, 0.75)
                root = directory(home, ADDRESS)
                self.assertTrue(collect(home, ADDRESS, source)["complete"])
                saved = (root / "markets.json").read_bytes()
                self.assertEqual(verify(home, ADDRESS)["mark_value"], 1.5)

                changed = purchases(1, 0.75)
                shift(changed, *(("activity",) if activity_only else ("activity", "trades")))
                source = purchases(2, 0.8)
                if case != "reply available":
                    source.transport.markets.clear()
                shifted = collect(home, ADDRESS, changed)
                self.assertEqual(shifted["activity"].get("reason"), "history_shifted")
                self.assertEqual(shifted["trades"]["complete"], activity_only)
                self.assertFalse(shifted["complete"])
                self.assertIsNone(shifted["generation"])
                partial = verify(home, ADDRESS)
                self.assertIsNone(partial["generation"])
                self.assertEqual((root / "markets.json").read_bytes(), saved)
                self.assertEqual(partial["mark_value"], 1.5)
                self.assertEqual(partial["coverage"]["markets"].get("estimated"), [CID])
                self.assertTrue(partial["mark_incomplete"])

                if not source.transport.markets:
                    retry = collect(home, ADDRESS, source)
                    self.assertIsNone(retry["generation"])
                    self.assertEqual(retry["markets"].get("missing"), [CID])
                    self.assertEqual(retry["markets"].get("estimated"), [CID])
                    self.assertIn(CID, read(root, "markets"))
                    report = verify(home, ADDRESS)
                    self.assertIsNone(report["generation"])
                    self.assertTrue(report["mark_incomplete"])
                    self.assertEqual(report["mark_value"], 3.0)
                    self.assertEqual(report["mark_to_market_net"], 2.0)
                    source.transport.markets[CID] = market(0.8)

                self.assertTrue(collect(home, ADDRESS, source)["complete"])
                fresh = Path(home) / "fresh"
                self.assertTrue(collect(fresh, ADDRESS, source)["complete"])
                report = verify(home, ADDRESS)
                self.assertTrue(report["complete"])
                self.assertFalse(report["mark_incomplete"])
                self.assertEqual(report["mark_value"], 3.2)
                self.assertEqual(report["mark_value"], verify(fresh, ADDRESS)["mark_value"])
                self.assertEqual(
                    read(root, "markets"), read(directory(fresh, ADDRESS), "markets")
                )

    def test_clean_resume(self):
        source = account(4)
        partial = collect(self.home, ADDRESS, source, 3, 1)
        self.assertFalse(partial["activity"]["complete"])
        for name in ("activity", "trades"):
            self.assertEqual(partial[name]["count"], 3)
        for name in ("positions", "closed_positions", "markets"):
            self.assertFalse(partial[name]["complete"])
            self.assertNotIn(name, source.transport.counts)
        source.transport.counts.clear()
        source.transport.books["OPEN"][ADDRESS, "0"]["current_price"] = 0.8
        # One additional page suffices only if both prefixes are reused.
        self.assertTrue(collect(self.home, ADDRESS, source, 3, 1)["complete"])
        for name in ("activity", "trades"):
            self.assertEqual(len(read(self.root, name)), 4)
        for name in ("positions", "closed_positions", "markets"):
            self.assertEqual(source.transport.counts[name], 1)
        self.assertEqual(verify(self.home, ADDRESS)["mark_value"], 3.2)

    def test_resumed_quotes(self):
        for stop in ("ordinary", "positions", "closed_positions", "markets", "missing"):
            with self.subTest(stop=stop), tempfile.TemporaryDirectory() as home:
                n = 5 if stop == "ordinary" else 1
                source = account(n, 0.2, closed=1)
                if stop not in ("ordinary", "missing"):
                    interrupt(source, stop, "interrupted quote")
                if stop == "ordinary":
                    self.assertFalse(collect(home, ADDRESS, source, 3, 1)["complete"])
                elif stop == "missing":
                    source.transport.markets.clear()
                    self.assertFalse(collect(home, ADDRESS, source, 3)["complete"])
                else:
                    with self.assertRaisesRegex(OSError, "interrupted quote"):
                        collect(home, ADDRESS, source, 3)
                self.assertIsNone(verify(home, ADDRESS)["generation"])

                resumed = account(n, 0.8, closed=1)
                meta = collect(home, ADDRESS, resumed, 3)
                self.assertTrue(meta["complete"])
                report = verify(home, ADDRESS)
                control = Path(home) / "fresh"
                self.assertTrue(
                    collect(control, ADDRESS, account(n, 0.8, closed=1), 3)["complete"]
                )
                self.assertEqual(report["mark_value"], 4.0 if n == 5 else 0.8)
                self.assertEqual(report["mark_value"], verify(control, ADDRESS)["mark_value"])
                self.assertFalse(report["mark_incomplete"])
                self.assertFalse(report["incomplete_walk_warning"])
                self.assertEqual(report["generation"], meta["generation"])
                for name in ("positions", "closed_positions", "markets"):
                    self.assertEqual(resumed.transport.counts[name], 1)
                    self.assertEqual(
                        read(directory(home, ADDRESS), name),
                        read(directory(control, ADDRESS), name),
                    )

    def test_resume_discards_partial_position_pages(self):
        with patch("polywitness.wallet.collector.SNAPSHOT_PAGE_LIMIT", 1, create=True):
            partial = collect(self.home, ADDRESS, account(quotes=2, closed=2), 1, 1)
        self.assertFalse(partial["complete"])
        self.assertIsNone(partial["generation"])
        reasons = verify(self.home, ADDRESS)["reasons"]
        self.assertEqual(
            {r["endpoint"] for r in reasons if r["reason"] == "snapshot_page_limit"},
            {"positions", "closed_positions"},
        )
        for endpoint in ("positions", "closed_positions"):
            self.assertEqual(partial[endpoint]["count"], 1)
            self.assertFalse(partial[endpoint]["complete"])
            self.assertEqual(partial[endpoint].get("reason"), "snapshot_page_limit")
        result = collect(self.home, ADDRESS, account(price=0.8, quotes=2, closed=2), 1, 1)
        self.assertTrue(result["complete"])
        for endpoint in ("positions", "closed_positions"):
            prices = [row["current_price"] for row in read(self.root, endpoint)]
            self.assertEqual(prices, [0.8, 0.8])
        self.assertEqual(verify(self.home, ADDRESS)["mark_value"], 0.8)

    def test_distinct_snapshot_rows(self):
        first = position(1, 1, current_price=0.875)
        for label, endpoint, second, width in (
            ("closed price", "closed_positions", dict(first, current_price=0.25), 1),
            ("closed extra field", "closed_positions", dict(first, info={"id": 1}), 1),
            ("open tokens", "positions", dict(first, token_id="2"), 1),
            ("closed same page", "closed_positions", first, 2),
            ("closed repeat", "closed_positions", first, 1),
            ("closed tokens", "closed_positions", dict(first, token_id="2"), 1),
        ):
            with self.subTest(label=label):
                home = self.home / label
                client = account(quotes=2, closed=2)

                def copies(page):
                    page["data"] = [first, second][:width]
                    return page

                client.transport.rewrite[endpoint, 1] = copies
                client.transport.rewrite[endpoint, 2] = lambda p: dict(p, data=[second])
                receipt = collect(home, ADDRESS, client, width, 1)
                repeated = (
                    endpoint == "closed_positions" and first["token_id"] == second["token_id"]
                )
                self.assertEqual(receipt["complete"], not repeated)
                count = 2 if not repeated else (0 if width == 2 else 1)
                self.assertEqual(receipt[endpoint]["count"], count)
                self.assertEqual(len(read(directory(home, ADDRESS), endpoint, [])), count)
                self.assertEqual(verify(home, ADDRESS)["complete"], not repeated)
                if repeated:
                    self.assertEqual(receipt[endpoint]["reason"], "snapshot_shifted")

    def test_closed_cross_page_shift(self):
        venue = Venue()
        first = position("1", 20, current_price=0.875)
        venue.put(first, position("2", 20), status="CLOSED")
        venue.rewrite["closed_positions", 2] = lambda p: dict(
            p, data=[dict(reversed(first.items()))]
        )
        receipt = collect(self.home, ADDRESS, venue.client, page_size=1)
        self.assertFalse(receipt["complete"])
        self.assertIsNone(receipt["generation"])
        queries = venue.queries("closed_positions")
        self.assertEqual(len(queries), 2)
        self.assertIn("cursor", queries[1])
        self.assertEqual(receipt["closed_positions"]["reason"], "snapshot_shifted")
        self.assertEqual(
            read(self.root, "meta")["closed_positions"], receipt["closed_positions"]
        )
        self.assertEqual(
            [row["token_id"] for row in read(self.root, "closed_positions")], ["1"]
        )
        self.assertFalse(venue.queries("markets"))

    def test_closed_updates_and_missing_tokens(self):
        for token in ("1", None, "", 42):
            with self.subTest(token=token):
                venue = Venue()
                venue.put(position("1", 9), position("2", 10), status="CLOSED")
                venue.rewrite["closed_positions", 2] = lambda p: dict(
                    p, data=[position("1", 10, token_id=token, current_price=0.75)]
                )
                home = self.home / str(token)
                receipt = collect(home, ADDRESS, venue.client, page_size=1)
                rows = read(directory(home, ADDRESS), "closed_positions")
                self.assertEqual(receipt["complete"], token == "1")
                self.assertEqual(receipt["closed_positions"]["count"], 1)
                self.assertEqual(len(rows), 1)
                if token == "1":
                    self.assertEqual(receipt["closed_positions"]["repeated"], 1)
                    self.assertEqual(rows[0]["current_price"], 0.75)
                else:
                    self.assertEqual(
                        receipt["closed_positions"]["reason"], "invalid_snapshot_row"
                    )

    def test_limit_before_closed_failure(self):
        source = account(quotes=3)
        interrupt(
            source, "closed_positions", "closed snapshot unavailable", error=PermissionError
        )
        with (
            patch("polywitness.wallet.collector.SNAPSHOT_PAGE_LIMIT", 2),
            self.assertRaisesRegex(PermissionError, "closed snapshot unavailable"),
        ):
            collect(self.home, ADDRESS, source, 1, 1)
        self.assertEqual(source.transport.counts["positions"], 2)
        self.assertEqual(source.transport.counts["closed_positions"], 3)
        report = verify(self.home, ADDRESS)
        self.assertFalse(report["complete"])
        self.assertIsNone(report["generation"])
        self.assertIn(
            dict(endpoint="positions", count=2, reason="snapshot_page_limit"),
            report["reasons"],
        )
        self.assertEqual(
            read(self.root, "meta")["positions"].get("reason"), "snapshot_page_limit"
        )

    def test_snapshot_page_boundary(self):
        source = account(quotes=1001, closed=1000)
        receipt = collect(self.home, ADDRESS, source, 1, 1)
        self.assertFalse(receipt["complete"])
        self.assertIsNone(receipt["generation"])
        self.assertEqual(receipt["positions"].get("reason"), "snapshot_page_limit")
        self.assertFalse(receipt["positions"]["complete"])
        self.assertTrue(receipt["closed_positions"]["complete"])
        for endpoint in ("positions", "closed_positions"):
            queries = source.transport.queries(endpoint)
            self.assertEqual(len(queries), 1000)
            self.assertNotIn("cursor", queries[0])
            self.assertEqual(len({q["cursor"] for q in queries[1:]}), 999)
            self.assertEqual(receipt[endpoint]["pages"], 1000)
            self.assertEqual(receipt[endpoint]["count"], 1000)
            self.assertEqual(
                [r["token_id"] for r in read(self.root, endpoint)],
                [str(i) for i in range(1000)],
            )
        self.assertNotIn("markets", source.transport.counts)
        self.assertIn(
            dict(reason="snapshot_page_limit", endpoint="positions", count=1000),
            verify(self.home, ADDRESS)["reasons"],
        )

    def test_capped_quotes(self):
        for endpoint, width in (("positions", 1), ("closed_positions", 1), ("positions", 3)):
            with (
                self.subTest(endpoint=endpoint, width=width),
                tempfile.TemporaryDirectory() as home,
            ):
                source = account(
                    price=0.75,
                    quotes=width + 1 if endpoint == "positions" else 0,
                    closed=width + 1 if endpoint == "closed_positions" else 0,
                )
                receipt = collect(home, ADDRESS, source, width, 1)
                self.assertTrue(receipt["complete"])
                self.assertEqual(receipt[endpoint]["count"], width + 1)
                self.assertEqual(receipt[endpoint]["pages"], 2)
                self.assertEqual(
                    ["cursor" in q for q in source.transport.queries(endpoint)], [False, True]
                )
                report = verify(home, ADDRESS)
                self.assertTrue(report["complete"])
                self.assertEqual(report["mark_value"], 0.75)
                self.assertEqual(report["generation"], receipt["generation"])

    def test_capped_histories_then_quotes(self):
        source = account(7, quotes=4, closed=4)
        for count in (3, 6):
            partial = collect(self.home, ADDRESS, source, 3, 1)
            for name in ("activity", "trades"):
                self.assertEqual(partial[name]["count"], count)
            self.assertEqual(set(source.transport.counts), {"activity", "trades"})
            self.assertIsNone(partial["generation"])
        for book in source.transport.books.values():
            for row in book.values():
                row["current_price"] = 0.75
        receipt = collect(self.home, ADDRESS, source, 3, 1)
        self.assertTrue(receipt["complete"])
        for name in ("positions", "closed_positions"):
            self.assertEqual(receipt[name]["count"], 4)
            self.assertEqual([r["current_price"] for r in read(self.root, name)], [0.75] * 4)
        self.assertEqual(source.transport.counts["markets"], 1)
        self.assertEqual(verify(self.home, ADDRESS)["mark_value"], 5.25)

    def test_partial_receipts(self):
        for count, incomplete in (
            (3, {"markets"}),
            (
                8,
                {
                    "activity",
                    "trades",
                    "positions",
                    "closed_positions",
                    "markets",
                    "events",
                    "combo_activity",
                    "combo_positions",
                },
            ),
        ):
            with self.subTest(incomplete=incomplete), tempfile.TemporaryDirectory() as home:
                source = account(count)
                if incomplete == {"markets"}:
                    source.transport.markets.clear()
                partial = collect(home, ADDRESS, source, page_size=3, max_pages=1)
                report = verify(home, ADDRESS)
                self.assertFalse(partial["complete"])
                self.assertFalse(report["complete"])
                self.assertTrue(report["incomplete_walk_warning"])
                self.assertIsNone(report["generation"])
                self.assertIsNone(partial["generation"])
                stored = read(directory(home, ADDRESS), "meta")
                self.assertTrue(stored["generation"])
                self.assertEqual(partial, dict(stored, generation=None))
                for name, coverage in report["coverage"].items():
                    self.assertEqual(coverage["complete"], name not in incomplete, name)
                    self.assertEqual(coverage["complete"], partial[name]["complete"])

                source.transport.markets[CID] = market(0.75)
                final = collect(home, ADDRESS, source, page_size=3)
                self.assertTrue(final["complete"])
                self.assertTrue(final["generation"])
                self.assertNotEqual(final["generation"], stored["generation"])
                self.assertEqual(final["generation"], verify(home, ADDRESS)["generation"])

    def test_partial_reader_retry(self):
        source = account()
        source.transport.markets.clear()
        collect(self.home, ADDRESS, source)
        markers = []

        def refresh(root, name, *args):
            value = read(root, name, *args)
            if name == "meta":
                markers.append(value.get("generation"))
                if len(markers) == 1:
                    collect(self.home, ADDRESS, source)
            return value

        with patch("polywitness.wallet.verify.read", refresh):
            report = verify(self.home, ADDRESS)
        self.assertEqual(len(markers), 4)
        self.assertTrue(markers[0])
        self.assertNotEqual(markers[0], markers[1])
        self.assertEqual(markers[1:], [markers[1]] * 3)
        self.assertIsNone(report["generation"])
        self.assertTrue(report["coverage"]["activity"]["complete"])
        self.assertFalse(report["coverage"]["markets"]["complete"])

    def test_missing_markets(self):
        for count in (1, 2):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as home:
                ids = [CID, CID[:-1] + "c"][:count]
                source = account(count, 0.25, conditions=ids, hidden=True)
                self.assertTrue(collect(home, ADDRESS, source)["complete"])
                source = account(count, 0.75, conditions=ids, hidden=True)
                del source.transport.markets[CID]
                meta = collect(home, ADDRESS, source)
                self.assertFalse(meta["complete"])
                self.assertEqual(meta["markets"]["missing"], [CID])
                self.assertEqual(meta["markets"]["count"], count - 1)
                for folder in (Path(home), Path(home) / "fresh"):
                    if folder != Path(home):
                        collect(folder, ADDRESS, source)
                    report = verify(folder, ADDRESS)
                    self.assertFalse(report["coverage"]["markets"]["complete"])
                    self.assertTrue(report["incomplete_walk_warning"])
                    self.assertIn("partial_walk", [r["reason"] for r in report["reasons"]])
                    if folder == Path(home):
                        self.assertEqual(report["mark_value"], 0.25 + 0.75 * (count - 1))
                        self.assertTrue(report["mark_incomplete"])
                        self.assertEqual(report["coverage"]["markets"]["estimated"], [CID])
                source.transport.markets[CID] = market(0.75)
                self.assertTrue(collect(home, ADDRESS, source)["complete"])
                self.assertFalse(verify(home, ADDRESS)["incomplete_walk_warning"])

    def test_mixed_reader(self):
        interrupted = account(1, 0.9)
        interrupt(interrupted, "markets", "interrupted refresh")
        collect(self.home, ADDRESS, account())
        first = True

        def refresh(root, name, *args):
            nonlocal first
            result = read(root, name, *args)
            if name == "meta" and first:
                first = False
                with self.assertRaises(OSError):
                    collect(self.home, ADDRESS, interrupted)
            return result

        with patch("polywitness.wallet.verify.read", refresh):
            result = verify(self.home, ADDRESS)
        self.assertTrue(result["incomplete_walk_warning"])
        self.assertFalse(all(item["complete"] for item in result["coverage"].values()))

    def test_completed_replacement(self):
        collect(self.home, ADDRESS, account())
        self.assertEqual(verify(self.home, ADDRESS)["mark_value"], 0.2)
        paused, resume = Event(), Event()

        def barrier(root, name, *args):
            if name == "markets":
                paused.set()
                self.assertTrue(resume.wait(10))
            return read(root, name, *args)

        with patch("polywitness.wallet.verify.read", barrier), ThreadPoolExecutor(1) as pool:
            reader = pool.submit(verify, self.home, ADDRESS)
            try:
                self.assertTrue(paused.wait(10))
                new = account(1, 0.8)
                shift(new, "activity", "trades")
                self.assertFalse(collect(self.home, ADDRESS, new)["complete"])
                self.assertTrue(collect(self.home, ADDRESS, new)["complete"])
            finally:
                resume.set()
            result = reader.result(10)
        self.assertEqual(result["mark_value"], 1.6)
        self.assertFalse(result["incomplete_walk_warning"])
        self.assertEqual(verify(self.home, ADDRESS)["mark_value"], 1.6)

    def test_generation_change(self):
        # Replace even byte-identical files after every first metadata read.
        collect(self.home, ADDRESS, account())
        reads = 0

        def refresh(root, name, *args):
            nonlocal reads
            value = read(root, name, *args)
            if name == "meta":
                reads += 1
                if reads % 2:
                    collect(self.home, ADDRESS, account())
            return value

        with patch("polywitness.wallet.verify.read", refresh):
            result = verify(self.home, ADDRESS)
        self.assertTrue(result["incomplete_walk_warning"])
        self.assertEqual(reads, 6)
        self.assertIn("generation_changed", [r["reason"] for r in result["reasons"]])
        self.assertFalse(any(p["complete"] for p in result["coverage"].values()))

    def test_snapshot_integrity(self):
        for name in ("positions", "closed_positions", "markets"):
            for kind in ("size", "digest", "missing"):
                with self.subTest(name=name, kind=kind):
                    meta = collect(self.home, ADDRESS, account())
                    path = self.root / (name + ".json")
                    data = path.read_bytes()
                    if kind == "size":
                        path.write_bytes(data + b" ")
                    elif kind == "digest":
                        path.write_bytes(
                            data.replace(b"0.2", b"0.9") if b"0.2" in data else data[:-1] + b" "
                        )
                    else:
                        path.unlink()
                    report = verify(self.home, ADDRESS)
                    self.assertFalse(report["coverage"][name]["complete"])
                    self.assertTrue(report["incomplete_walk_warning"])
                    path.write_bytes(data)
                    self.assertEqual(meta[name].get("bytes"), len(data))
        meta.pop("generation", None)
        save(self.root, "meta", meta)
        self.assertIn(
            "legacy_receipt", [r["reason"] for r in verify(self.home, ADDRESS)["reasons"]]
        )

    def test_dashboard_generation(self):
        from polywitness.web.server import Dashboard

        app = Dashboard(self.home, self.home / "sample")

        def replace():
            collect(self.home, ADDRESS, account(2, 0.8))
            collect(self.home, ADDRESS, account(2, 0.8))

        collect(self.home, ADDRESS, account())
        reads = 0

        def finish(root, name, *args):
            nonlocal reads
            value = read(root, name, *args)
            if name == "meta":
                reads += 1
                if reads == 2:
                    replace()
            return value

        with patch("polywitness.wallet.verify.read", finish):
            earlier = app.wallet(ADDRESS, False)
        self.assertEqual(reads, 2)
        self.assertEqual(earlier["audit"]["mark_value"], 0.2)
        self.assertEqual(len(earlier["activity"]), 1)
        later = app.wallet(ADDRESS, False)
        self.assertEqual(later["audit"]["mark_value"], 1.6)
        self.assertEqual(len(later["activity"]), 2)
        self.assertNotEqual(later["audit"]["generation"], earlier["audit"]["generation"])

    def test_damaged_files(self):
        import json

        from polywitness.wallet.report import markdown, render

        for name in ("meta", "markets", "positions", "closed_positions"):
            for data in (
                b"{not json",
                b"null",
                b'"bad"',
                b"[]" if name in ("meta", "markets") else b"{}",
            ):
                with self.subTest(name=name, data=data), tempfile.TemporaryDirectory() as tmp:
                    collect(tmp, ADDRESS, account())
                    path = directory(tmp, ADDRESS) / (name + ".json")
                    path.write_bytes(data)
                    try:
                        report = verify(tmp, ADDRESS)
                    except (ValueError, TypeError, AttributeError) as exc:
                        self.fail(str(exc))
                    self.assertTrue(report["incomplete_walk_warning"])
                    self.assertFalse(report.get("complete", True))
                    self.assertIn("unreadable_file", [r["reason"] for r in report["reasons"]])
                    self.assertEqual(path.read_bytes(), data)
                    self.assertIn("activity rows read", markdown(report))
                    self.assertIsInstance(json.loads(render(report)), dict)

    def test_bad_endpoint(self):
        meta = collect(self.home, ADDRESS, account())
        for malformed in ("bogus", None, [], dict(complete=True, pages=[])):
            with self.subTest(value=malformed):
                save(self.root, "meta", dict(meta, activity=malformed))
                try:
                    report = verify(self.home, ADDRESS)
                except (TypeError, AttributeError, KeyError) as exc:
                    self.fail(str(exc))
                self.assertTrue(report["incomplete_walk_warning"])
                self.assertFalse(report["coverage"]["activity"]["complete"])
                self.assertIn("unreadable_file", [r["reason"] for r in report["reasons"]])

    def test_truncated_totals(self):
        for name in ("activity", "trades"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                collect(tmp, ADDRESS, account(3))
                path = directory(tmp, ADDRESS) / (name + ".jsonl")
                path.write_bytes(path.read_bytes()[:-10])
                result = verify(tmp, ADDRESS)
                self.assertTrue(result["incomplete_walk_warning"])
                self.assertFalse(result["coverage"][name]["complete"])
                self.assertIn(
                    "stored_history_mismatch", [r["reason"] for r in result["reasons"]]
                )
                count = 2 if name == "activity" else 3
                self.assertAlmostEqual(result["buys"], 0.1 * count)
                self.assertIn(f"activity rows read ({count})", result.get("totals_scope", ""))

    def test_mixed_legacy(self):
        meta = collect(self.home, ADDRESS, account())
        meta.pop("walk", None)
        meta.pop("generation", None)
        meta["trades"].update(complete=False, reason="history_shifted")
        for overall in (False, True):
            with self.subTest(overall=overall):
                save(self.root, "meta", dict(meta, complete=overall))
                report = verify(self.home, ADDRESS)
                self.assertEqual(
                    {r["reason"] for r in report["reasons"]},
                    {"partial_walk", "history_shifted"},
                )

    def test_market_retry_refreshes_quotes(self):
        for count, stop in ((1, 0), (26, 0), (26, 1), (26, 2)):
            with self.subTest(count=count, stop=stop), tempfile.TemporaryDirectory() as home:
                ids = [CID] + ["0x" + "0" * 60 + f"{100 + i:04x}" for i in range(count - 1)]
                source = account(count, 0.2, conditions=ids)
                if stop:
                    self.assertTrue(collect(home, ADDRESS, source)["complete"])
                    source = account(count, 0.35, conditions=ids)
                    batches = []
                    original = source.markets

                    def interrupt(ids):
                        batches.append(len(ids))
                        if len(batches) == stop:
                            raise OSError("market interruption")
                        return original(ids)

                    with patch.object(source, "markets", interrupt), self.assertRaises(OSError):
                        collect(home, ADDRESS, source)
                    self.assertEqual(batches, [25, 1][:stop])
                else:
                    del source.transport.markets[ids[-1]]
                    self.assertFalse(collect(home, ADDRESS, source)["complete"])
                    source.transport.markets[CID] = market(0.75)
                partial = verify(home, ADDRESS)
                self.assertTrue(partial["incomplete_walk_warning"])
                self.assertTrue(partial["mark_incomplete"])
                self.assertFalse(partial["coverage"]["markets"]["complete"])
                source = account(count, 0.8, conditions=ids)
                self.assertTrue(collect(home, ADDRESS, source)["complete"])
                result = verify(home, ADDRESS)
                self.assertEqual(source.transport.counts["markets"], 1 if count == 1 else 2)
                self.assertEqual(source.transport.counts["positions"], 1)
                self.assertEqual(source.transport.counts["closed_positions"], 1)
                control = Path(home) / "fresh"
                self.assertTrue(collect(control, ADDRESS, source)["complete"])
                self.assertAlmostEqual(result["mark_value"], 0.8 * count)
                self.assertEqual(result["mark_value"], verify(control, ADDRESS)["mark_value"])
                self.assertFalse(result["mark_incomplete"])
                self.assertFalse(result["incomplete_walk_warning"])

    def test_interrupted_estimate(self):
        source = account(hidden=True)
        collect(self.home, ADDRESS, source)
        with (
            patch.object(source, "markets", side_effect=OSError("interrupted")),
            self.assertRaises(OSError),
        ):
            collect(self.home, ADDRESS, source)
        report = verify(self.home, ADDRESS)
        self.assertTrue(report["mark_incomplete"])
        self.assertEqual(report["coverage"]["markets"].get("estimated"), [CID])
        self.assertEqual(report["mark_value"], 0.2)
        self.assertTrue(collect(self.home, ADDRESS, source)["complete"])
        changed = account(2, hidden=True)
        shift(changed, "activity")
        self.assertEqual(
            collect(self.home, ADDRESS, changed)["activity"].get("reason"), "history_shifted"
        )
        source = account(2, 0.8, hidden=True)
        self.assertTrue(collect(self.home, ADDRESS, source)["complete"])
        self.assertEqual(verify(self.home, ADDRESS)["mark_value"], 1.6)

    def test_consume_shift_once(self):
        source = account(2, trades=7)
        self.assertTrue(collect(self.home, ADDRESS, source, 3)["complete"])
        shift(source, "trades")
        self.assertEqual(
            collect(self.home, ADDRESS, source, 3)["trades"]["reason"], "history_shifted"
        )
        source = account(2, 0.8, trades=8)
        counts = []
        for _ in range(8):
            meta = collect(self.home, ADDRESS, source, 3, 1)
            self.assertNotIn("reason", meta["trades"])
            counts.append(meta["trades"]["count"])
            if meta["complete"]:
                break
        self.assertTrue(meta["complete"], counts)
        self.assertEqual(counts, [3, 6, 8])
        self.assertEqual(source.transport.counts["positions"], 1)
        self.assertEqual(source.transport.counts["closed_positions"], 1)
        self.assertEqual(verify(self.home, ADDRESS)["mark_value"], 1.6)

    def test_compared_bytes(self):
        from polywitness.wallet import collector

        original = collector.head_check
        sizes = []

        def compare(fetch, path, address, progress):
            if path.name == "activity.jsonl" and not sizes:
                data = path.read_bytes()
                path.write_bytes(data.replace(b"\n", b" \n", 1))
                sizes.append(len(data) + 1)
            return original(fetch, path, address, progress)

        with patch.object(collector, "head_check", compare):
            meta = collect(self.home, ADDRESS, account())
        self.assertEqual(sizes, [meta["activity"].get("bytes")])
        self.assertTrue(meta["complete"])
        self.assertTrue(verify(self.home, ADDRESS)["complete"])
        for name in ("activity", "trades"):
            del meta[name]["bytes"]
            save(self.root, "meta", meta)
            self.assertFalse(verify(self.home, ADDRESS)["complete"])
            meta = collect(self.home, ADDRESS, account())
            self.assertTrue(meta["complete"])
            self.assertEqual(
                meta[name].get("bytes"), (self.root / (name + ".jsonl")).stat().st_size
            )
            self.assertTrue(verify(self.home, ADDRESS)["complete"])

    def test_endpoint_contract(self):
        for name in ("activity", "trades", "positions", "closed_positions", "markets"):
            with self.subTest(name=name):
                meta = collect(self.home, ADDRESS, account())
                progress = meta[name]
                for field, value in (
                    ("count", 42),
                    ("excluded", -1),
                    ("complete", "yes"),
                    ("bytes", True),
                    ("pages", -1),
                    ("sha256", "bad"),
                    ("refresh", True),
                ):
                    with self.subTest(field=field):
                        save(
                            self.root,
                            "meta",
                            dict(meta, **{name: dict(progress, **{field: value})}),
                        )
                        result = verify(self.home, ADDRESS)
                        self.assertFalse(result["complete"])
                        self.assertTrue(result["incomplete_walk_warning"])
                        self.assertIsNone(result.get("generation"))
                        self.assertFalse(result["coverage"][name]["complete"])
                save(self.root, "meta", meta)

    def test_damage_before_legacy(self):
        for legacy in (False, True):
            for name in ("activity", "trades", "positions", "markets", "closed_positions"):
                with (
                    self.subTest(name=name, legacy=legacy),
                    tempfile.TemporaryDirectory() as home,
                ):
                    meta = collect(home, ADDRESS, account(3))
                    root = directory(home, ADDRESS)
                    if legacy:
                        meta.pop("generation")
                        save(root, "meta", meta)
                    history = name in ("activity", "trades")
                    path = root / (name + (".jsonl" if history else ".json"))
                    path.write_bytes(path.read_bytes()[:-4] if history else b"{")
                    report = verify(home, ADDRESS)
                    self.assertIsNone(report.get("generation"))
                    reasons = {r.get("endpoint"): r["reason"] for r in report["reasons"]}
                    self.assertEqual(
                        reasons.get(name),
                        "stored_history_mismatch" if history else "unreadable_file",
                    )
                    self.assertAlmostEqual(report["buys"], 0.2 if name == "activity" else 0.3)

    def test_snapshot_edit_before_publication(self):
        from polywitness.wallet import collector

        original = collector.publish
        for name in ("positions", "closed_positions", "markets"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as home:

                def edit(root, meta, histories=None):
                    path = root / (name + ".json")
                    data = path.read_bytes()
                    path.write_bytes(
                        data.replace(b"0.2", b"0.9") if b"0.2" in data else data + b" "
                    )
                    original(root, meta, histories)

                with patch.object(collector, "publish", edit):
                    result = collect(home, ADDRESS, account())
                self.assertFalse(result["complete"])
                self.assertIsNone(result["generation"])
                self.assertFalse(result[name]["complete"])
                self.assertNotIn("sha256", result[name])
                self.assertIsNone(verify(home, ADDRESS).get("generation"))

    def test_price(self):
        for redeemed in (False, True):
            client = account(price=0.25)
            row = client.transport.books["OPEN"][ADDRESS, "0"]
            row.update(current_price=0.875, redeemable=redeemed, current_value=0)
            self.assertTrue(collect(self.home, ADDRESS, client)["complete"])
            report = verify(self.home, ADDRESS)
            self.assertEqual(report["mark_value"], 0 if redeemed else 0.875)
            self.assertTrue(report["complete"])

    def test_dust(self):
        for priced in (True, False):
            client = account(price=0.8)
            v = client.transport
            v.books["OPEN"][ADDRESS, "0"].update(size=0.05, current_price=0.9)
            v.history["activity"][1][0].update(size=0.05, usdc_size=0.005)
            if not priced:
                del v.markets[CID]["outcomePrices"]
            self.assertTrue(collect(self.home, ADDRESS, client)["complete"])
            self.assertEqual(read(self.root, "positions"), [])
            result = verify(self.home, ADDRESS)
            self.assertFalse(result["incomplete_walk_warning"])
            self.assertAlmostEqual(result["mark_value"], 0.04 if priced else 0)
            self.assertEqual(result["mark_incomplete"], not priced)
            self.assertEqual(result["unpriced"]["shares"], 0 if priced else 0.05)

    def test_moved_position(self):
        client = account(quotes=3)
        v = client.transport

        def move():
            v.books["OPEN"][ADDRESS, "0"].update(last_event_at=v.now, current_price=0.95)

        v.hooks["positions", 2] = move
        result = collect(self.home, ADDRESS, client, 2)
        self.assertTrue(result["complete"])
        self.assertEqual(result["positions"]["repeated"], 1)
        rows = read(self.root, "positions")
        self.assertEqual([r["token_id"] for r in rows], ["1", "2", "0"])
        self.assertEqual(rows[-1]["current_price"], 0.95)
        report = verify(self.home, ADDRESS)
        self.assertEqual(report["coverage"]["positions"]["repeated"], 1)
        self.assertEqual(report["mark_value"], 0.95)

    def test_large_book(self):
        client = account(quotes=5000)
        v = client.transport

        def update():
            v.books["OPEN"][ADDRESS, "0"].update(last_event_at=v.now, current_price=0.7)
            v.put(position(5000, v.now))
            v.add(buy(5000, timestamp=v.now), route="trades")

        v.hooks["positions", 17] = update
        result = collect(self.home, ADDRESS, client, 100)
        self.assertTrue(result["complete"])
        self.assertEqual(result["positions"]["pages"], 51)
        self.assertEqual(result["positions"]["count"], 5001)
        self.assertEqual(result["positions"]["repeated"], 1)
        self.assertEqual(len({r["token_id"] for r in read(self.root, "positions")}), 5001)
        self.assertTrue(verify(self.home, ADDRESS)["complete"])

    def test_snapshot_order(self):
        for route in ("positions", "closed_positions"):
            for value in (1, -1, True, "2", 1.5):
                with (
                    self.subTest(route=route, value=value),
                    tempfile.TemporaryDirectory() as home,
                ):
                    client = account(quotes=3, closed=3)

                    def lower(p):
                        p["data"][0].update(last_event_at=value, proxy_wallet=SIBLING)
                        return p

                    client.transport.rewrite[route, 2] = lower
                    result = collect(home, ADDRESS, client, 2)
                    self.assertFalse(result["complete"])
                    self.assertEqual(
                        result[route].get("reason"),
                        "snapshot_shifted"
                        if type(value) is int and value == 1
                        else "invalid_snapshot_row",
                    )

    def test_repeated_clock(self):
        for value in (None, 0, 1):
            with self.subTest(clock=value), tempfile.TemporaryDirectory() as home:
                client = account(quotes=2)

                def repeat(page):
                    page["data"][0].update(token_id="0", last_event_at=value)
                    return page

                client.transport.rewrite["positions", 2] = repeat
                result = collect(home, ADDRESS, client, 1)
                self.assertFalse(result["complete"])
                self.assertEqual(result["positions"].get("reason"), "snapshot_shifted")
                self.assertEqual(result["positions"]["count"], 1)
                self.assertEqual(len(read(directory(home, ADDRESS), "positions")), 1)
                report = verify(home, ADDRESS)
                self.assertFalse(report["complete"])
                self.assertTrue(report["mark_incomplete"])
                self.assertIn(
                    dict(endpoint="positions", reason="snapshot_shifted", count=1),
                    report["reasons"],
                )
                self.assertTrue(collect(home, ADDRESS, client, 1)["complete"])

    def test_missing_token(self):
        for value in (None, 42, ""):
            client = account()
            client.transport.books["OPEN"][ADDRESS, "0"]["token_id"] = value
            result = collect(self.home, ADDRESS, client)
            self.assertFalse(result["complete"])
            self.assertEqual(result["positions"].get("reason"), "invalid_snapshot_row")

    def test_zero_clock(self):
        for first in (True, False):
            client = account(quotes=4, closed=4)
            v = client.transport
            v.zero_first = first
            for book in v.books.values():
                del book[ADDRESS, "0"]["last_event_at"]
                book[ADDRESS, "1"]["last_event_at"] = None
                book[ADDRESS, "2"]["last_event_at"] = 0
            v.books["OPEN"][ADDRESS, "0"]["archived"] = True
            meta = collect(self.home, ADDRESS, client, 1)
            self.assertTrue(meta["complete"])
            for route in ("positions", "closed_positions"):
                self.assertEqual(meta[route]["count"], 4)
                self.assertEqual(
                    verify(self.home, ADDRESS)["coverage"][route].get("zero_clock"), 3
                )

    def test_value_sort(self):
        from polywitness.wallet.client import DATA

        for stable in (False, True):
            client = account(quotes=3)
            v = client.transport
            for i in range(3):
                v.books["OPEN"][ADDRESS, str(i)]["current_value"] = 3 - i

            def move():
                v.books["OPEN"][ADDRESS, "2"].update(current_value=4, last_event_at=v.now)

            v.hooks["positions", 2] = move
            if stable:
                result = collect(self.home, ADDRESS, client, 1)
                self.assertTrue(result["complete"])
                self.assertEqual(result["positions"]["count"], 3)
            else:
                cursor = {}
                seen = []
                while True:
                    page = client.get(
                        DATA + "/positions",
                        user=ADDRESS,
                        limit=1,
                        sort_by="CURRENT_VALUE",
                        sort_direction="DESC",
                        **cursor,
                    )
                    seen.extend(r["token_id"] for r in page["data"])
                    if not page["pagination"]["has_more"]:
                        break
                    cursor = dict(cursor=page["pagination"]["next_cursor"])
                self.assertEqual(seen, ["0", "1"])

    def test_snapshot_refused(self):
        for route in ("positions", "closed_positions"):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as home:
                client = account(quotes=2, closed=2)
                v = client.transport
                v.faults[route, 2] = refused()
                result = collect(home, ADDRESS, client, 1)
                self.assertFalse(result["complete"])
                self.assertEqual(result[route].get("reason"), "cursor_refused")
                v.calls.clear()
                self.assertTrue(collect(home, ADDRESS, client, 1)["complete"])
                for name in ("activity", "trades"):
                    self.assertTrue(result[name]["complete"])
                    self.assertEqual(v.queries(name), [])
