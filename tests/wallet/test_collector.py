import json
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from polywitness.http import RemoteError
from polywitness.wallet import collector
from polywitness.wallet.client import PaginationError
from polywitness.wallet.collector import collect, directory, read, save
from polywitness.wallet.normalize import normalize_address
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
    reply,
    reward,
    shift,
)


class Collection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.root = directory(self.home, ADDRESS)
        self.fake = Venue()
        self.client = self.fake.client
        self.fake.add(reward(2, usdc_size=2, condition_id=CID), reward(1), reward(1))
        self.fake.markets[CID]["closed"] = True

    def walk(self, max_pages=10):
        return collect(self.home, ADDRESS, self.client, 2, max_pages)

    def test_walk_files(self):
        meta = self.walk()
        self.assertEqual(self.fake.counts["events"], 0)
        for name, empty in (("events", {}), ("combo_positions", []), ("combo_activity", [])):
            self.assertEqual(read(self.root, name), empty)
            path = collector.file_for(self.root, name)
            data = path.read_bytes()
            self.assertEqual(meta[name].get("sha256"), collector.signature(data)["sha256"])
            path.write_bytes(data + b" ")
            self.assertIn(
                dict(reason="generation_changed", endpoint=name, count=0),
                verify(self.home, ADDRESS)["reasons"],
            )
            path.write_bytes(data)

    def test_event_walk(self):
        for slug in ("z", "a", "z"):
            self.fake.add(
                reward(100, condition_id="market", type="CONVERSION", event_slug=slug, size=1)
            )
        self.fake.events["z"] = dict(slug="z", markets=None)
        with patch.object(collector, "EVENT_LIMIT", 1):
            result = self.walk()
        self.assertFalse(result["complete"])
        self.assertEqual(result["events"].get("reason"), "event_limit")
        self.assertEqual(self.fake.counts["events"], 0)
        self.assertEqual(read(self.root, "events"), {})
        collect_events = collector.collect_events

        def check_gaps(root, slugs, client, meta):
            collect_events(root, slugs, client, meta)
            self.assertFalse(meta["events"]["complete"])
            self.assertEqual(meta["events"]["missing"], ["a", "z"])

        with patch.object(collector, "collect_events", check_gaps):
            result = self.walk()
        self.assertFalse(result["complete"])
        self.assertEqual(result["events"].get("missing"), ["a", "z"])
        self.assertTrue(result["markets"]["complete"])
        prior = read(self.root, "meta")
        self.assertEqual(prior["events"], result["events"])
        self.assertEqual(prior["events"]["missing"], ["a", "z"])
        self.assertEqual(prior["events"]["sha256"], collector.signature(b"{}\n")["sha256"])
        self.fake.events = {s: dict(slug=s, markets=[]) for s in ("a", "z")}
        interrupt(self.client, "events", at=4)
        with self.assertRaises(OSError):
            self.walk()
        self.assertEqual(read(self.root, "meta"), prior)
        self.assertEqual(read(self.root, "events"), {})
        self.assertIsNotNone(collector.checkpoint_data(self.root))
        self.fake.calls.clear()
        for i in (1, 2):
            result = self.walk()
            self.assertTrue(result["complete"])
            self.assertEqual(result["events"]["count"], 2)
            self.assertEqual(result["events"]["pages"], 2)
            self.assertEqual(self.fake.queries("events"), [dict(slug="a"), dict(slug="z")] * i)
            self.assertFalse((self.root / "recovery").exists())

    def test_combo_market_coverage(self):
        combo = "0x03" + "0" * 60
        ordinary = "0x03" + "0" * 62
        for missing in (False, True):
            with self.subTest(missing=missing):
                home = self.root / str(missing)
                venue = Venue()
                venue.add(buy(0, CID), buy(1, ordinary))
                venue.combos["combo_positions"].append(
                    dict(
                        proxy_wallet=ADDRESS,
                        combo_position_id="x",
                        combo_condition_id=combo,
                        updated_at_micros=1,
                    )
                )
                venue.add(buy(0, combo), buy(1, CID, is_combo=True), route="trades")
                venue.markets = {} if missing else {ordinary: market(0.5, ordinary)}
                with patch.object(
                    venue.client, "markets", wraps=venue.client.markets
                ) as request:
                    result = collect(home, ADDRESS, venue.client)
                request.assert_called_once_with([ordinary])
                self.assertEqual(result["markets"]["missing"], [ordinary] if missing else [])
                self.assertEqual(result["markets"]["estimated"], [])
                self.assertEqual(result["complete"], not missing)
                receipt = verify(home, ADDRESS)
                self.assertEqual(receipt["buys"], 0.1)
                warning = next(
                    (r for r in receipt["reasons"] if r["reason"] == "combo_excluded"), None
                )
                self.assertEqual(
                    warning,
                    dict(
                        reason="combo_excluded",
                        conditions=sorted([combo, CID]),
                        failures=[
                            dict(token_id="1", failure="feed_missing"),
                            dict(token_id="x", failure="main_missing"),
                        ],
                        excluded_rows=1,
                        paid=0.1,
                        received=0,
                    ),
                )

    def test_combo_flag_change_at_head(self):
        for flag in (False, True):
            with self.subTest(flag=flag):
                venue = Venue()
                row = buy(0, is_combo=False)
                venue.add(row)
                venue.hooks["activity", 2] = lambda: row.update(is_combo=flag)
                result = collect(self.root / str(flag), ADDRESS, venue.client)
                self.assertEqual(result["complete"], not flag)
                self.assertEqual(
                    result["activity"].get("reason"), "history_shifted" if flag else None
                )

    def test_conversion_market_coverage(self):
        cid = "0x" + "0" * 60 + "ab00"
        for shared in (None, "trade", "position"):
            with self.subTest(shared=shared):
                home = self.root / str(shared)
                venue = Venue()
                venue.events["final"] = dict(slug="final", markets=[])
                venue.add(
                    reward(
                        1000, condition_id=cid, type="CONVERSION", size=1, event_slug="final"
                    )
                )
                if shared == "trade":
                    venue.add(buy(1, cid))
                if shared == "position":
                    venue.put(position("1", 1000, condition_id=cid))
                with patch.object(
                    venue.client, "markets", wraps=venue.client.markets
                ) as request:
                    result = collect(home, ADDRESS, venue.client)
                if shared is None:
                    request.assert_not_called()
                    self.assertTrue(result["complete"])
                    receipt = verify(home, ADDRESS)
                    self.assertTrue(receipt["complete"])
                    self.assertTrue(receipt["mark_incomplete"])
                else:
                    request.assert_called_once_with([cid])
                    self.assertEqual(result["markets"]["missing"], [cid])
                    self.assertFalse(result["complete"])

    def test_resume(self):
        interrupt(self.client, "activity", at=2)
        with self.assertRaises(OSError):
            self.walk()
        self.assertEqual(read(self.root, "meta")["activity"]["count"], 2)
        self.assertTrue(self.walk()["complete"])
        self.assertEqual(len(read(self.root, "activity")), 3)
        self.walk()
        self.assertEqual(len(read(self.root, "activity")), 3)
        self.assertEqual(len(list(self.root.iterdir())), len(collector.FILES) + 2)
        self.assertIn(CID, read(self.root, "markets"))

    def test_cap(self):
        meta = self.walk(1)
        self.assertFalse(meta["activity"]["complete"])
        self.assertFalse(meta["complete"])
        self.assertTrue(self.walk(2)["complete"])
        self.assertEqual(len(read(self.root, "activity")), 3)

    def test_cursor_checkpoint(self):
        client = account(5)
        for i in range(1, 4):
            meta = collect(self.home, ADDRESS, client, 2, 1)
            for route in collector.HISTORIES:
                p = meta[route]
                self.assertEqual(p["count"], min(2 * i, 5))
                self.assertEqual(p["pages"], i)
                self.assertEqual(p["complete"], i == 3)
                queries = client.transport.queries(route)
                self.assertEqual(len(queries), i + (i == 3))
                self.assertEqual(
                    ["cursor" in q for q in queries], [False, True, True, False][: len(queries)]
                )
                self.assertNotIn("offset", p)
                if i == 3:
                    self.assertEqual(
                        set(p),
                        {"complete", "pages", "count", "bytes", "sha256", "end", "excluded"},
                    )
        self.assertTrue(verify(self.home, ADDRESS)["complete"])

    def test_repeated_walk_positions(self):
        for route in collector.HISTORIES:
            for cursors in (("A", "B", "A"), ("A", "A")):
                for mode in ("one call", "resumed", "older checkpoint"):
                    with (
                        self.subTest(route=route, cursors=cursors, mode=mode),
                        tempfile.TemporaryDirectory() as home,
                    ):
                        venue = Venue()
                        rows = [reward(ts) for ts in range(len(cursors) + 1, 0, -1)]
                        venue.add(*rows, route=route)
                        for i, (row, cursor) in enumerate(zip(rows, (*cursors, None)), 1):
                            venue.faults[route, i] = reply(
                                dict(
                                    data=[row],
                                    pagination=dict(
                                        has_more=cursor is not None, next_cursor=cursor
                                    ),
                                )
                            )

                        limit = 10 if mode == "one call" else 1
                        for step in range(len(cursors)):
                            try:
                                result = collect(home, ADDRESS, venue.client, 1, limit)
                            except PaginationError:
                                self.fail("a repeated walk cursor must shift the history")
                            if result["complete"] or result[route].get("reason"):
                                break
                            if step == 0 and mode == "older checkpoint":
                                root = directory(home, ADDRESS)
                                meta = read(root, "meta")
                                meta[route].pop("cursor_digests", None)
                                save(root, "meta", meta)

                        self.assertEqual(result[route].get("reason"), "history_shifted")
                        self.assertFalse(result["complete"])
                        self.assertEqual(venue.counts[route], len(cursors))

    def test_restarted_walk_can_reuse_cursor(self):
        self.fake.add(reward(1), reward(1))
        first = self.walk(max_pages=1)["activity"]
        cursor = first["cursor"]
        self.fake.revoke()

        def reuse(page):
            pagination = page["pagination"]
            self.fake.cursors[cursor] = self.fake.cursors.pop(pagination["next_cursor"])
            pagination["next_cursor"] = cursor
            return page

        self.fake.rewrite["activity", 3] = reuse
        restarted = self.walk(max_pages=1)["activity"]
        self.assertEqual(restarted.get("cursor"), cursor)
        self.assertEqual(restarted.get("cursor_digests"), first.get("cursor_digests"))
        self.assertEqual(len(restarted.get("cursor_digests", [])), 1)
        self.assertTrue(self.walk()["complete"])

    def test_cursor_digest_checkpoint_validation(self):
        self.fake.add(reward(1), reward(1))
        progress = self.walk(max_pages=2)["activity"]
        meta = read(self.root, "meta")
        digests = progress.get("cursor_digests", [])
        self.assertEqual(len(digests), 2)
        for digest in digests:
            self.assertRegex(digest, r"^[0-9a-f]{24}$")
        for invalid in (
            None,
            {},
            [],
            [False],
            ["a"],
            ["g" * 24],
            digests[:-1],
            digests[-1:] * 2,
        ):
            with self.subTest(invalid=invalid):
                save(
                    self.root,
                    "meta",
                    dict(meta, activity=dict(progress, cursor_digests=invalid)),
                )
                self.assertIsNone(collector.checkpoint_data(self.root))

        meta["activity"].pop("cursor_digests")
        save(self.root, "meta", meta)
        self.assertIsNotNone(collector.checkpoint_data(self.root))
        self.assertTrue(self.walk()["complete"])

    def test_append_crash(self):
        client = account(5)

        def crash(root, name, data):
            if name == "meta" and data["activity"]["count"] == 4:
                raise OSError("crash")
            return save(root, name, data)

        with patch.object(collector, "save", crash), self.assertRaisesRegex(OSError, "crash"):
            collect(self.home, ADDRESS, client, 2)
        self.assertEqual(len(read(self.root, "activity")), 4)
        self.assertEqual(read(self.root, "meta")["activity"]["count"], 2)
        self.assertTrue(collect(self.home, ADDRESS, client, 2)["complete"])
        self.assertFalse((self.root / "recovery").exists())
        self.assertEqual(
            [r["timestamp"] for r in read(self.root, "activity")], list(range(1004, 999, -1))
        )

    def test_errors(self):
        for code in [403, 429, 500, 503]:
            self.fake.faults.update(
                {("activity", self.fake.counts["activity"] + i): code for i in (1, 2, 3)}
            )
            with self.assertRaisesRegex(RemoteError, "upstream message") as caught:
                self.walk()
            self.assertEqual(caught.exception.status, code)
            self.assertFalse(read(self.root, "meta")["activity"]["complete"])

    def test_summary_and_address(self):
        self.assertEqual(normalize_address(" " + ADDRESS.upper()), ADDRESS)
        with self.assertRaises(ValueError):
            normalize_address("../")
        summary = self.client.summary(ADDRESS)
        self.assertEqual(set(summary["windows"]), {"day", "week", "month", "all"})
        self.assertEqual(len(self.fake.calls), 10)

    def moving_walk(self, moving="activity", resume=False, at=2):
        client = account(5)
        venue = client.transport
        venue.hooks[moving, at] = lambda: venue.add(reward(1010), route=moving)
        if resume:
            self.assertFalse(collect(self.home, ADDRESS, client, 2, 1)["complete"])
        result = collect(self.home, ADDRESS, client, 2)
        if at > 1:
            self.assertFalse(result["complete"])
            self.assertEqual(result[moving].get("reason"), "history_shifted")
            report = verify(self.home, ADDRESS)
            self.assertTrue(report["incomplete_walk_warning"])
            self.assertIn(
                (moving, "history_shifted"),
                [(r.get("endpoint"), r["reason"]) for r in report["reasons"]],
            )
            result = collect(self.home, ADDRESS, client, 2)
        self.assertTrue(result["complete"])
        self.assertEqual(
            [r["timestamp"] for r in read(self.root, moving)],
            [1010, 1004, 1003, 1002, 1001, 1000],
        )

    def test_moving_history(self):
        self.moving_walk()

    def test_moving_trades(self):
        self.moving_walk("trades")

    def test_resume_after_insert(self):
        self.moving_walk(resume=True)

    def test_insert_during_short_page(self):
        self.moving_walk(at=4)

    def test_insert_before_walk(self):
        self.moving_walk(at=1)

    def test_identical_boundary(self):
        self.assertTrue(self.walk()["complete"])
        rows = read(self.root, "activity")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1], rows[2])
        self.assertTrue(collect(self.home, ADDRESS, self.client, 3)["complete"])
        self.assertEqual(read(self.root, "activity"), rows)

    def test_middle_insert(self):
        for name in collector.HISTORIES:
            for resume in (False, True):
                with (
                    self.subTest(name=name, resume=resume),
                    tempfile.TemporaryDirectory() as home,
                ):
                    venue = Venue()
                    venue.add(*(reward(t) for t in (50, 40, 30, 20, 10)), route=name)
                    venue.hooks[name, 3] = lambda: venue.add(reward(25), route=name)
                    if resume:
                        self.assertFalse(collect(home, ADDRESS, venue.client, 2, 2)["complete"])
                    result = collect(home, ADDRESS, venue.client, 2)
                    self.assertFalse(result["complete"])
                    self.assertEqual(result[name]["reason"], "history_shifted")
                    self.assertTrue(verify(home, ADDRESS)["incomplete_walk_warning"])
                    self.assertTrue(collect(home, ADDRESS, venue.client, 2)["complete"])
                    self.assertEqual(
                        [r["timestamp"] for r in read(directory(home, ADDRESS), name)],
                        [50, 40, 30, 25, 20, 10],
                    )

    def test_constant_growth(self):
        now = int(time.time())
        for i in (2, 3):
            self.fake.hooks["activity", i] = lambda: self.fake.add(reward(now))
        meta = self.walk()
        self.assertTrue(meta["complete"])
        self.assertEqual(len(read(self.root, "activity")), 3)
        self.assertEqual(
            verify(self.home, ADDRESS)["coverage"]["activity"].get("end"),
            meta["activity"]["end"],
        )

    def test_window(self):
        start = int(time.time())
        first = self.walk(1)
        end = first["activity"]["end"]
        self.assertLessEqual(start - 302, end)
        self.assertLessEqual(end, int(time.time()) - 300)
        with patch.object(collector.time, "time", return_value=start + 3600):
            last = self.walk()
            self.assertTrue(last["complete"])
            self.assertEqual(last["activity"]["end"], end)
            self.assertEqual({q.get("end") for q in self.fake.queries("activity")}, {str(end)})
            self.assertEqual(self.walk()["activity"]["end"], start + 3300)

    def test_three_page_tie(self):
        self.fake.add(*(reward(3, token_id=str(i)) for i in range(6)))

        def shuffle(page):
            rows = page["data"]
            rows[:6] = reversed(rows[:6])
            for row in rows:
                row.update(name="changed", profile_image="new")
            return page

        self.fake.rewrite["activity", 6] = shuffle
        self.assertTrue(self.walk()["complete"])
        self.assertEqual(len(read(self.root, "activity")), 9)

    def test_head_boundary(self):
        for change in ("none", "extra", "deep"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as home:
                v = Venue()
                v.add(*(reward(i) for i in range(2, 1001)))
                v.add(reward(1, token_id="1"), reward(1, token_id="2"))
                if change == "deep":
                    v.hooks["activity", 201] = lambda: v.add(reward(501, usdc_size=2))
                if change == "extra":
                    # Two slots for a tie spanning three rows. Only one copy
                    # of token 3 is present in the stored group.
                    del v.history["activity"][999]
                    v.add(reward(1, token_id="3"))
                    v.hooks["activity", 202] = lambda: v.add(reward(1, token_id="3"))
                result = collect(home, ADDRESS, v.client, 5)
                self.assertEqual(v.queries("activity")[-1]["limit"], "1000")
                self.assertEqual(result["complete"], change == "none")
                if change != "none":
                    self.assertEqual(result["activity"].get("reason"), "history_shifted")

    def test_head_checks_a_complete_second(self):
        for change in ("removed", "stable", "terminal"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as home:
                venue = Venue()
                venue.add(*(reward(10, transaction_hash=str(i)) for i in range(999)))
                venue.add(buy(0, timestamp=10))
                if change != "terminal":
                    venue.add(reward(3), reward(2))
                if change == "removed":
                    venue.hooks["activity", 3] = lambda: venue.history["activity"].pop(1000)
                result = collect(home, ADDRESS, venue.client)
                self.assertEqual(result["complete"], change != "removed")
                if change == "removed":
                    self.assertEqual(result["activity"].get("reason"), "history_shifted")
                self.assertEqual(
                    [q["limit"] for q in venue.queries("activity")][-2:], ["999", "999"]
                )

    def check_head_group(self, expected, observed):
        with tempfile.TemporaryDirectory() as home, patch.object(collector, "PAGE_MAX", 3):
            venue = Venue()
            venue.add(*(reward(20, transaction_hash=k) for k in reversed(expected)), reward(10))

            def change():
                for i, key in enumerate(reversed(observed), 1):
                    venue.history["activity"][i][0]["transaction_hash"] = key

            venue.hooks["activity", 3] = change
            result = collect(home, ADDRESS, venue.client, page_size=2)
            self.assertEqual(result["complete"], sorted(expected) == sorted(observed))
            if not result["complete"]:
                self.assertEqual(result["activity"]["reason"], "history_shifted")

    def test_multiplicity_at_overlap(self):
        for word in ("bba", "aaa", "aba", "abb", "aab"):
            with self.subTest(word=word):
                self.check_head_group("aab", word)

    def test_unchanged_anchor_is_not_group_evidence(self):
        for word in ("abc", "aac", "dbc", "bac"):
            with self.subTest(word=word):
                self.check_head_group("abc", word)

    def test_head_detects_missing_group_before_foreign_tail(self):
        with patch.object(collector, "PAGE_MAX", 3):
            venue = Venue()
            venue.accounts[ADDRESS] = [SIBLING]
            venue.add(
                reward(6), reward(5), *(reward(t, proxy_wallet=SIBLING) for t in (4, 3, 2))
            )
            venue.hooks["activity", 4] = lambda: venue.history["activity"].pop(2)
            result = collect(self.home, ADDRESS, venue.client, page_size=2)
            self.assertFalse(result["complete"])
            self.assertEqual(result["activity"].get("reason"), "history_shifted")

    def test_head_changes(self):
        for change in ("token", "deletion", "empty", "tail"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as home:
                v = Venue()
                v.add(reward(5), reward(4, token_id="2"), reward(3))

                def edit():
                    store = v.history["activity"]
                    if change == "token":
                        store[2][0]["token_id"] = "3"
                    elif change == "empty":
                        store.clear()
                    else:
                        del store[3 if change == "tail" else 2]

                v.hooks["activity", 3] = edit
                self.assertEqual(
                    collect(home, ADDRESS, v.client, 2)["activity"].get("reason"),
                    "history_shifted",
                )

    def test_empty_history_continuation(self):
        for route in collector.HISTORIES:
            for page in (2, 4):
                with (
                    self.subTest(route=route, page=page),
                    patch.object(collector, "PAGE_MAX", 3),
                ):
                    venue = Venue()
                    timestamps = (10, 9, 8, 7) if page == 2 else (10, 10, 10)
                    venue.add(*(reward(ts) for ts in timestamps), route=route)
                    if page == 4:
                        # The first confirming page contains every kept row.
                        venue.accounts[ADDRESS] = [SIBLING]
                        venue.add(reward(8, proxy_wallet=SIBLING), route=route)
                    venue.faults[route, page] = reply(
                        dict(data=[], pagination=dict(has_more=False, next_cursor=None))
                    )
                    width = 3 if page == 2 else 2
                    result = collect(
                        self.root / f"{route}-{page}", ADDRESS, venue.client, width
                    )
                    self.assertFalse(result["complete"])
                    self.assertEqual(result[route]["reason"], "history_shifted")
                    self.assertIn("cursor", venue.queries(route)[page - 1])

    def test_empty_history_start_and_sibling_continuation(self):
        venue = Venue()
        first = collect(self.home, ADDRESS, venue.client, 2)
        self.assertTrue(first["complete"])
        self.assertEqual([first[route]["count"] for route in collector.HISTORIES], [0, 0])

        venue.accounts[ADDRESS] = [SIBLING]
        venue.add(
            reward(12),
            reward(11),
            reward(10, proxy_wallet=SIBLING),
            reward(9, proxy_wallet=SIBLING),
            reward(8),
        )
        result = collect(self.home, ADDRESS, venue.client, 2)
        self.assertTrue(result["complete"])
        self.assertEqual(result["activity"]["count"], 3)
        self.assertEqual(result["activity"]["excluded"], 2)

    def test_linear_walk(self):
        for group in (1, 2):
            with self.subTest(group=group), tempfile.TemporaryDirectory() as home:
                v = Venue()
                v.add(
                    *(reward(5000 - i // group, transaction_hash=str(i)) for i in range(5000))
                )
                for _ in range(2):
                    v.calls.clear()
                    self.assertTrue(collect(home, ADDRESS, v.client, 100)["complete"])
                    calls = v.queries("activity")
                    self.assertEqual(len(calls), 51)
                    self.assertEqual(
                        [q["limit"] for q in calls if "cursor" not in q], ["100", "1000"]
                    )

    def test_order(self):
        for value in (4, 0, True, 1.5, None, "1", int(time.time()) + 10):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as home:
                v = Venue()
                v.add(reward(5), reward(3), reward(1))
                # A sibling row cannot conceal a raw order violation on resume.
                v.rewrite["activity", 2] = lambda p: dict(
                    p, data=[reward(value, proxy_wallet=SIBLING), *p["data"]]
                )
                collect(home, ADDRESS, v.client, 2, 1)
                result = collect(home, ADDRESS, v.client, 2)
                self.assertEqual(result["activity"].get("reason"), "history_shifted")

    def test_future(self):
        now = int(time.time())
        self.fake.history["activity"].clear()
        for i in (1, 2):
            self.fake.rewrite["activity", i] = lambda p: dict(p, data=[reward(now)])
        self.assertEqual(self.walk()["activity"].get("reason"), "history_shifted")

    def test_refused(self):
        for again in (False, True):
            with self.subTest(again=again), tempfile.TemporaryDirectory() as home:
                v = Venue()
                v.add(reward(10), *(reward(9, token_id=str(i)) for i in range(6)), reward(8))
                self.assertFalse(collect(home, ADDRESS, v.client, 2, 1)["complete"])
                v.revoke()
                if again:
                    v.hooks["activity", 4] = v.revoke
                result = collect(home, ADDRESS, v.client, 2)
                if again:
                    self.assertFalse(result["complete"])
                    self.assertEqual(result["activity"].get("reason"), "cursor_refused")
                    self.assertEqual(result["activity"]["count"], 1)
                    result = collect(home, ADDRESS, v.client, 2)
                self.assertTrue(result["complete"])
                rows = read(directory(home, ADDRESS), "activity")
                self.assertEqual(
                    [r.get("token_id") for r in rows],
                    [None, "5", "4", "3", "2", "1", "0", None],
                )
                self.assertEqual({q["end"] for q in v.queries("activity")[2:-1]}, {"9"})
                self.assertTrue(verify(home, ADDRESS)["complete"])

    def test_restart_requires_boundary_on_raw_page(self):
        for route in collector.HISTORIES:
            for restarted in ([], [reward(11), reward(10)], None):
                with (
                    self.subTest(route=route, restarted=restarted),
                    tempfile.TemporaryDirectory() as home,
                    patch.object(collector, "PAGE_MAX", 3),
                ):
                    venue = Venue()
                    venue.accounts[ADDRESS] = [SIBLING]
                    venue.add(
                        reward(15),
                        reward(14),
                        reward(13),
                        reward(12, proxy_wallet=SIBLING),
                        reward(11),
                        reward(10),
                        route=route,
                    )
                    first = collect(home, ADDRESS, venue.client, page_size=2, max_pages=2)
                    self.assertEqual(first[route]["last_ts"], 12)
                    venue.revoke()
                    if restarted is not None:
                        venue.faults[route, 4] = reply(
                            dict(
                                data=restarted,
                                pagination=dict(has_more=False, next_cursor=None),
                            )
                        )

                    result = collect(home, ADDRESS, venue.client, page_size=2)
                    request = venue.queries(route)[3]
                    self.assertEqual(request["end"], "12")
                    self.assertNotIn("cursor", request)
                    if restarted is None:
                        self.assertTrue(result["complete"])
                        rows = read(directory(home, ADDRESS), route)
                        self.assertEqual(
                            [row["timestamp"] for row in rows], [15, 14, 13, 11, 10]
                        )
                        self.assertEqual(result[route]["excluded"], 1)
                    else:
                        self.assertFalse(result["complete"])
                        self.assertEqual(result[route].get("reason"), "history_shifted")

    def test_reanchor_checks_entire_draft(self):
        for edit in ("kept", "discarded", "appended", "removed", "unchanged"):
            with self.subTest(edit=edit), patch.object(collector, "PAGE_MAX", 4):
                home = self.root / edit
                venue = Venue()
                venue.add(*(reward(i) for i in range(1, 11)))
                before = collect(home, ADDRESS, venue.client, page_size=4, max_pages=2)
                self.assertEqual(before["activity"]["last_ts"], 3)
                path = directory(home, ADDRESS) / "activity.jsonl"

                def edit_and_refuse():
                    venue.revoke()
                    if edit == "removed":
                        path.unlink()
                    elif edit == "appended":
                        with path.open("ab") as stream:
                            stream.write(collector.encoded(reward(2)))
                    elif edit != "unchanged":
                        timestamp = 5 if edit == "kept" else 3
                        data = path.read_bytes()
                        target = f'"timestamp": {timestamp}, "type": "REWARD", "usdc_size": 1'.encode()
                        self.assertEqual(data.count(target), 1)
                        path.write_bytes(data.replace(target, target[:-1] + b"81"))

                venue.hooks["activity", 3] = edit_and_refuse
                try:
                    receipt = collect(home, ADDRESS, venue.client, page_size=4)
                except FileNotFoundError:
                    self.fail(
                        "removing the draft during a refused request must shift the history"
                    )
                if edit == "unchanged":
                    self.assertTrue(receipt["complete"])
                    self.assertEqual(verify(home, ADDRESS)["rewards"], 10)
                else:
                    self.assertFalse(receipt["complete"])
                    self.assertEqual(receipt["activity"]["reason"], "history_shifted")
                    self.assertEqual(read(directory(home, ADDRESS), "activity"), [])

    def test_siblings_count_once_after_refused_cursors(self):
        for refusals in (1, 2):
            with self.subTest(refusals=refusals):
                home = self.root / str(refusals)
                venue = Venue()
                venue.accounts[ADDRESS] = [SIBLING]
                venue.add(
                    reward(11, proxy_wallet=SIBLING),
                    reward(11),
                    reward(10),
                    reward(10, proxy_wallet=SIBLING),
                    reward(10, proxy_wallet=SIBLING),
                    reward(10),
                    reward(9),
                )
                first = collect(home, ADDRESS, venue.client, page_size=2, max_pages=2)
                self.assertEqual(first["activity"]["excluded"], 2)
                venue.revoke()
                if refusals == 2:
                    venue.hooks["activity", 5] = venue.revoke
                result = collect(home, ADDRESS, venue.client, page_size=2)
                if refusals == 2:
                    self.assertEqual(result["activity"]["reason"], "cursor_refused")
                    self.assertEqual(result["activity"]["excluded"], 1)
                    result = collect(home, ADDRESS, venue.client, page_size=2)
                self.assertTrue(result["complete"])
                coverage = verify(home, ADDRESS)["coverage"]["activity"]
                self.assertEqual(coverage["count"], 4)
                self.assertEqual(coverage["excluded"], 3)

    def test_siblings_count_once_after_head_refusals(self):
        venue = Venue()
        venue.accounts[ADDRESS] = [SIBLING]
        venue.add(
            reward(1),
            reward(1, proxy_wallet=SIBLING),
            *(reward(2, proxy_wallet=SIBLING) for _ in range(1000)),
        )
        for i in (4, 6):
            venue.hooks["activity", i] = venue.revoke
        partial = collect(self.home, ADDRESS, venue.client)
        self.assertEqual(partial["activity"]["reason"], "cursor_refused")
        self.assertEqual(partial["activity"]["excluded"], 1000)
        result = collect(self.home, ADDRESS, venue.client)
        self.assertTrue(result["complete"])
        self.assertEqual(result["activity"]["excluded"], 1001)

    def test_old_exclusion_checkpoints(self):
        for sibling in (False, True):
            with self.subTest(sibling=sibling):
                home = self.root / str(sibling)
                venue = Venue()
                venue.accounts[ADDRESS] = [SIBLING]
                venue.add(
                    reward(3),
                    reward(2, proxy_wallet=SIBLING if sibling else ADDRESS),
                    reward(1),
                )
                collect(home, ADDRESS, venue.client, page_size=2, max_pages=1)
                root = directory(home, ADDRESS)
                meta = read(root, "meta")
                meta["walk"] = 4
                meta["activity"].pop("boundary_excluded", None)
                old = collector.file_for(root, "activity").read_bytes()
                save(root, "meta", meta)
                venue.calls.clear()
                result = collect(home, ADDRESS, venue.client, page_size=2)
                self.assertTrue(result["complete"])
                self.assertEqual(result["activity"]["excluded"], int(sibling))
                self.assertNotIn("cursor", venue.queries("activity")[0])
                self.assertEqual(result["walk"], 5)
                self.assertIn(
                    old,
                    [
                        file.read_bytes()
                        for file in (root / "recovery").glob("*/activity.jsonl")
                    ],
                )

    def test_account(self):
        other = CID[:-1] + "d"
        client = account(1, closed=1)
        v = client.transport
        v.accounts[ADDRESS] = [SIBLING]
        for route in collector.HISTORIES:
            v.add(
                *(reward(t, condition_id=other, proxy_wallet=SIBLING) for t in (1200, 1201)),
                route=route,
            )
        for name in ("positions", "closed_positions"):
            v.rewrite[name, 1] = lambda p: dict(
                p,
                data=[dict(p["data"][0], proxy_wallet=SIBLING, condition_id=other), *p["data"]],
            )
        result = collect(self.home, ADDRESS, client, 2)
        self.assertTrue(result["complete"])
        for name in collector.ENDPOINTS:
            self.assertEqual(result[name]["excluded"], 2 if name in collector.HISTORIES else 1)
            self.assertEqual([r["proxy_wallet"] for r in read(self.root, name)], [ADDRESS])
        self.assertEqual(list(read(self.root, "markets")), [CID])
        self.assertEqual(v.queries("markets")[0]["condition_ids"], CID)
        self.assertFalse(verify(self.home, ADDRESS)["incomplete_walk_warning"])

    def test_unknown_wallet(self):
        for route, n in [(r, 1) for r in collector.ENDPOINTS] + [
            ("activity", 2),
            ("trades", 2),
        ]:
            for invalid in (None, 42, "bad"):
                with (
                    self.subTest(route=route, n=n, invalid=invalid),
                    tempfile.TemporaryDirectory() as home,
                ):
                    client = account(closed=1)

                    def corrupt(page):
                        row = page["data"][0]
                        if invalid is None:
                            del row["proxy_wallet"]
                        else:
                            row["proxy_wallet"] = invalid
                        return page

                    client.transport.rewrite[route, n] = corrupt
                    meta = collect(home, ADDRESS, client)
                    self.assertFalse(meta["complete"])
                    self.assertEqual(meta[route].get("reason"), "row_wallet_unknown")
                    self.assertTrue(collect(home, ADDRESS, client)["complete"])

    def test_foreign_only(self):
        v = Venue()
        v.accounts[ADDRESS] = [SIBLING]
        for route in collector.HISTORIES:
            v.add(reward(2, proxy_wallet=SIBLING), route=route)
        result = collect(self.home, ADDRESS, v.client)
        self.assertFalse(result["complete"])
        self.assertEqual(result["activity"].get("reason"), "all_rows_excluded")
        self.assertTrue(result["trades"]["complete"])
        self.assertEqual(result["trades"]["count"], 0)
        v.add(reward(1, type="DEPOSIT", proxy_wallet=ADDRESS.upper()))
        self.assertTrue(collect(self.home, ADDRESS, v.client)["complete"])

    def test_foreign_head(self):
        v = Venue()
        v.accounts[ADDRESS] = [SIBLING]
        v.add(reward(1), *(reward(2, proxy_wallet=SIBLING) for _ in range(1000)))
        self.assertTrue(collect(self.home, ADDRESS, v.client)["complete"])
        queries = v.queries("activity")
        self.assertEqual([q["limit"] for q in queries], ["1000", "1000", "999", "999"])
        self.assertIn("cursor", queries[-1])
        self.assertEqual(len(read(self.root, "activity")), 1)

    def test_transfers_and_makers(self):
        v = Venue()
        v.add(reward(1, type="DEPOSIT"), reward(2, type="WITHDRAWAL"))
        v.add(reward(1), route="trades", taker=False)
        self.assertTrue(collect(self.home, ADDRESS, v.client)["complete"])
        self.assertEqual(
            [r["type"] for r in read(self.root, "activity")], ["WITHDRAWAL", "DEPOSIT"]
        )
        self.assertEqual(len(read(self.root, "trades")), 1)

    def test_completed_endpoint_resume(self):
        client = account(4)
        shift(client, "activity")
        changed = collect(self.home, ADDRESS, client, 2)
        self.assertEqual(changed["activity"].get("reason"), "history_shifted")
        self.assertTrue(changed["trades"]["complete"])
        v = client.transport
        v.calls.clear()
        self.assertTrue(collect(self.home, ADDRESS, client, 2)["complete"])
        self.assertEqual(v.queries("trades"), [])
        baseline = {n: read(self.root, n) for n in collector.HISTORIES}
        partial = collect(self.home, ADDRESS, client, 2, 1)
        self.assertFalse(partial["complete"])
        for name in collector.HISTORIES:
            self.assertTrue(partial[name].get("refresh"))
            self.assertEqual(read(self.root, name), baseline[name])
            self.assertEqual(len(read(self.root, name + ".pending")), 2)
        self.assertFalse(verify(self.home, ADDRESS)["complete"])
        self.assertTrue(collect(self.home, ADDRESS, client, 2)["complete"])

    def test_legacy_receipt(self):
        meta = self.walk()
        meta["walk"] = 3
        save(self.root, "meta", meta)
        self.assertIsNone(collector.checkpoint_data(self.root))
        for name in collector.FILES:
            meta[name]["offset"] = meta[name]["count"]
            meta[name].pop("end", None)
        save(self.root, "meta", meta)
        before = (self.root / "meta.json").read_bytes()
        report = verify(self.home, ADDRESS)
        self.assertTrue(report["incomplete_walk_warning"])
        self.assertFalse(report["coverage"]["activity"]["complete"])
        self.assertIn("legacy_receipt", [r["reason"] for r in report["reasons"]])
        self.assertEqual(self.walk(1).get("reason"), "recovery_pending")
        self.assertEqual((self.root / "meta.json").read_bytes(), before)
        self.assertTrue(self.walk()["complete"])
        self.assertTrue(
            any(p.read_bytes() == before for p in (self.root / "recovery").glob("*/meta.json"))
        )
        self.assertTrue(verify(self.home, ADDRESS)["complete"])

    def test_current_walk_version(self):
        self.assertEqual(self.walk()["walk"], 5)
        self.assertFalse(verify(self.home, ADDRESS)["incomplete_walk_warning"])
        self.assertTrue(self.walk()["complete"])

    def test_failed_first_walk(self):
        for interrupted in (False, True):
            with self.subTest(interrupted=interrupted), tempfile.TemporaryDirectory() as home:
                v = Venue()
                v.add(*(reward(i) for i in (30, 20, 10)))
                root = directory(home, ADDRESS)
                if interrupted:
                    self.assertFalse(collect(home, ADDRESS, v.client, 2, 1)["complete"])
                    self.assertEqual(len(read(root, "activity")), 2)
                v.rewrite["activity", 3] = lambda p: dict(
                    p, data=[dict(p["data"][0], usdc_size=2), *p["data"][1:]]
                )
                meta = collect(home, ADDRESS, v.client, 2)
                self.assertEqual(meta["activity"].get("reason"), "history_shifted")
                self.assertEqual(meta["activity"]["count"], 0)
                self.assertEqual(read(root, "activity"), [])
                report = verify(home, ADDRESS)
                self.assertEqual(report["rewards"], 0)
                self.assertTrue(report["incomplete_walk_warning"])
                self.assertTrue(collect(home, ADDRESS, v.client, 2)["complete"])
                self.assertEqual(verify(home, ADDRESS)["rewards"], 3)

    def test_failed_pending_walk(self):
        self.assertTrue(self.walk()["complete"])
        baseline = read(self.root, "activity")
        shift(self.client, "activity")
        self.assertFalse(self.walk()["complete"])
        shift(self.client, "activity")
        self.assertEqual(self.walk()["activity"].get("reason"), "history_shifted")
        self.assertEqual(read(self.root, "activity"), baseline)
        self.assertIsNone(read(self.root, "activity.pending"))

    def test_interruption_sweep(self):
        for stop in range(1, 30):
            with self.subTest(stop=stop), tempfile.TemporaryDirectory() as home:
                client = account(3, quotes=3, closed=3)
                root = directory(home, ADDRESS)
                events = []

                def pause(kind):
                    events.append(kind)
                    if len(events) == stop:
                        raise OSError("interrupted")

                def checkpoint(path, name, data):
                    if name == "meta":
                        pause("save")
                    return save(path, name, data)

                for route in collector.HISTORIES:
                    client.transport.hooks[route, 3] = lambda r=route: check_head(r)

                def check_head(route):
                    self.assertFalse(read(root, "meta")[route]["complete"])
                    pause("head")

                try:
                    with patch.object(collector, "save", checkpoint):
                        collect(home, ADDRESS, client, 2)
                except OSError:
                    if (root / "meta.json").exists():
                        self.assertFalse(verify(home, ADDRESS)["complete"])
                    self.assertTrue(collect(home, ADDRESS, client, 2)["complete"])
                    self.assertTrue(verify(home, ADDRESS)["complete"])
                else:
                    self.assertEqual(events.count("head"), 2)
                    self.assertGreaterEqual(len(events), 15)
                    break
        else:
            self.fail("checkpoint sweep did not finish")

    def test_history_promotion_checkpoint(self):
        for stop in (
            "before",
            "after",
            "after with draft",
            "damaged",
            "legacy",
            "legacy shifted",
        ):
            with self.subTest(stop=stop):
                home = self.root / stop
                root = directory(home, ADDRESS)
                venue = Venue()
                for route in collector.HISTORIES:
                    venue.add(*(reward(i) for i in range(1, 11)), route=route)
                self.assertTrue(collect(home, ADDRESS, venue.client, page_size=2)["complete"])
                for route in collector.HISTORIES:
                    venue.add(reward(11), route=route)
                for _ in range(2):
                    partial = collect(home, ADDRESS, venue.client, page_size=2, max_pages=2)
                self.assertEqual(partial["trades"]["count"], 8)
                replace = Path.replace
                check = collector.head_check

                def interrupt_replace(path, target):
                    if target == root / "activity.jsonl":
                        if stop != "before":
                            replace(path, target)
                            if stop != "after with draft":
                                (root / "activity.pending.jsonl").unlink(missing_ok=True)
                        raise OSError("history replacement interrupted")
                    return replace(path, target)

                def compare(fetch, path, address, progress):
                    if stop == "after" and path.name == "activity.pending.jsonl":
                        path.write_bytes(path.read_bytes().replace(b"\n", b" \n", 1))
                    return check(fetch, path, address, progress)

                with (
                    patch.object(Path, "replace", interrupt_replace),
                    patch.object(collector, "head_check", compare),
                    self.assertRaisesRegex(OSError, "history replacement interrupted"),
                ):
                    collect(home, ADDRESS, venue.client, page_size=2, max_pages=2)
                report = verify(home, ADDRESS)
                self.assertFalse(report["complete"])
                self.assertEqual(report["coverage"]["trades"]["count"], 8)

                if stop == "damaged":
                    baseline = root / "activity.jsonl"
                    baseline.write_bytes(
                        baseline.read_bytes().replace(b'"usdc_size": 1', b'"usdc_size": 9', 1)
                    )
                if stop.startswith("legacy"):
                    meta = read(root, "meta")
                    meta["activity"].pop("compared", None)
                    save(root, "meta", meta)
                    if stop == "legacy shifted":
                        venue.add(reward(12))

                venue.calls.clear()
                resumed = collect(home, ADDRESS, venue.client, page_size=2, max_pages=1)
                if stop == "damaged":
                    self.assertEqual(resumed.get("reason"), "recovery_pending")
                    self.assertNotIn("cursor", venue.queries("trades")[0])
                    continue
                self.assertNotIn("reason", resumed)
                self.assertEqual(resumed["trades"]["count"], 10)
                self.assertIn("cursor", venue.queries("trades")[0])
                if stop.startswith("legacy"):
                    self.assertEqual([q["limit"] for q in venue.queries("activity")], ["1000"])
                else:
                    self.assertEqual(venue.queries("activity"), [])
                if stop == "legacy shifted":
                    self.assertEqual(resumed["activity"]["reason"], "history_shifted")
                else:
                    self.assertTrue(resumed["activity"]["complete"])
                    self.assertEqual(resumed["activity"]["count"], 11)
                    self.assertTrue(
                        collect(home, ADDRESS, venue.client, page_size=2)["complete"]
                    )

    def test_refresh_draft_changes_before_replacement(self):
        for route in collector.HISTORIES:
            for change in ("body", "spacing", "removed"):
                with self.subTest(route=route, change=change):
                    home = self.root / f"{route}-{change}"
                    venue = Venue()
                    venue.add(reward(1), route=route)
                    self.assertTrue(collect(home, ADDRESS, venue.client)["complete"])
                    root = directory(home, ADDRESS)
                    baseline = root / f"{route}.jsonl"
                    pending = root / f"{route}.pending.jsonl"
                    previous = baseline.read_bytes()
                    venue.add(reward(2), route=route)

                    def edit_after_check(root, name, data):
                        result = save(root, name, data)
                        if name == "meta" and "compared" in data[route]:
                            if change == "removed":
                                pending.unlink()
                            else:
                                body = pending.read_bytes()
                                old, new = (
                                    (b'"usdc_size": 1', b'"usdc_size": 9')
                                    if change == "body"
                                    else (b"\n", b" \n")
                                )
                                pending.write_bytes(body.replace(old, new, 1))
                        return result

                    replace = Path.replace

                    def checked_only(path, target):
                        self.assertNotEqual(
                            target, baseline, "a changed draft reached promotion"
                        )
                        return replace(path, target)

                    with (
                        patch.object(collector, "save", edit_after_check),
                        patch.object(Path, "replace", checked_only),
                    ):
                        try:
                            refreshed = collect(home, ADDRESS, venue.client)
                        except FileNotFoundError:
                            self.fail("a removed checked draft must shift the history")

                    self.assertEqual(refreshed[route].get("reason"), "history_shifted")
                    self.assertEqual(baseline.read_bytes(), previous)
                    self.assertFalse(pending.exists())
                    self.assertTrue(collect(home, ADDRESS, venue.client)["complete"])
                    self.assertEqual([row["timestamp"] for row in read(root, route)], [2, 1])

    def test_refresh_replacement_uses_checked_bytes(self):
        venue = Venue()
        venue.add(reward(1))
        self.assertTrue(collect(self.home, ADDRESS, venue.client)["complete"])
        venue.add(reward(2))
        baseline = self.root / "activity.jsonl"
        pending = self.root / "activity.pending.jsonl"
        replace = Path.replace

        def edit_during_replace(path, target):
            if target == baseline:
                self.assertNotEqual(path, pending, "cannot publish the mutable draft")
                pending.write_bytes(
                    pending.read_bytes().replace(b'"usdc_size": 1', b'"usdc_size": 9', 1)
                )
            return replace(path, target)

        with patch.object(Path, "replace", edit_during_replace):
            refreshed = collect(self.home, ADDRESS, venue.client)

        self.assertTrue(refreshed["complete"])
        self.assertEqual([row["timestamp"] for row in read(self.root, "activity")], [2, 1])
        self.assertEqual(verify(self.home, ADDRESS)["rewards"], 2)

    def test_overlapping_collectors(self):
        rows = [reward(i) for i in (3, 2, 1)]
        for pause in ("activity", "positions"):
            with (
                self.subTest(pause=pause),
                tempfile.TemporaryDirectory() as home,
                ThreadPoolExecutor(2) as pool,
            ):
                root = directory(home, ADDRESS)
                waiting, release = Event(), Event()

                def pause_request():
                    waiting.set()
                    self.assertTrue(release.wait(5))

                first_venue = Venue()
                first_venue.add(*rows)
                self.fake = Venue()
                self.fake.add(*rows)
                self.client = self.fake.client
                first_venue.hooks[pause, 2 if pause == "activity" else 1] = pause_request
                if pause == "activity":
                    first_venue.hooks["activity", 3] = lambda: first_venue.add(reward(4))
                first = first_venue.client
                future = pool.submit(collect, home, ADDRESS, first, 2)
                try:
                    self.assertTrue(waiting.wait(5))
                    before = read(root, "activity")
                    with self.assertRaisesRegex(BlockingIOError, "collector"):
                        collect(home, ADDRESS, self.client, 2)
                    self.assertEqual(read(root, "activity"), before)
                    owner = json.loads((root / "collect.lock").read_bytes())
                    self.assertEqual(owner["pid"], os.getpid())
                    self.assertGreater(owner["started"], 0)
                    self.assertTrue(verify(home, ADDRESS)["incomplete_walk_warning"])
                finally:
                    release.set()
                self.assertEqual(future.result(5)["complete"], pause == "positions")
                self.assertTrue(collect(home, ADDRESS, self.client, 2)["complete"])
                result = verify(home, ADDRESS)
                self.assertEqual(result["rewards"], 3)
                self.assertFalse(result["incomplete_walk_warning"])

    def test_stale_lock_and_cleanup(self):
        lock = self.root / "collect.lock"
        self.root.mkdir(parents=True)
        lock.write_text(json.dumps(dict(pid=os.getpid(), started=1)))
        with self.assertRaises(BlockingIOError):
            self.walk()
        self.assertTrue(lock.exists())
        lock.write_text(json.dumps(dict(pid=2147483646, started=1)))
        interrupt(self.client, "activity")
        with self.assertRaisesRegex(OSError, "interrupted"):
            self.walk()
        self.assertFalse(lock.exists())
        self.assertTrue(self.walk()["complete"])
        self.assertFalse(lock.exists())

    def test_stale_lock_contenders(self):
        from polywitness.wallet import lock

        self.root.mkdir(parents=True)
        path = self.root / "collect.lock"
        path.write_text(json.dumps(dict(pid=2147483646, started=1)))
        paused, release = Event(), Event()

        def dead(pid):
            paused.set()
            self.assertTrue(release.wait(5))
            return False

        with patch.object(lock, "alive", dead), ThreadPoolExecutor(1) as pool:
            future = pool.submit(self.walk)
            try:
                self.assertTrue(paused.wait(5))
                with self.assertRaises(BlockingIOError):
                    self.walk()
            finally:
                release.set()
            self.assertTrue(future.result(5)["complete"])
        self.assertTrue(self.walk()["complete"])

    def test_stored_history_mismatch(self):
        self.fake.add(reward(3, transaction_hash="a"))
        self.assertTrue(self.walk()["complete"])
        for name in ("activity", "trades"):
            path = self.root / (name + ".jsonl")
            original = path.read_bytes()
            changes = (
                [original + b"{}\n"]
                if not original
                else [b"", original[:-2], original.replace(b'"a"', b'"d"')]
            )
            for change in changes:
                with self.subTest(name=name, length=len(change)):
                    path.write_bytes(change)
                    try:
                        report = verify(self.home, ADDRESS)
                    except ValueError as exc:
                        self.fail(str(exc))
                    self.assertFalse(report["coverage"][name]["complete"])
                    self.assertIn(
                        "stored_history_mismatch", [r["reason"] for r in report["reasons"]]
                    )
                    self.assertTrue(report["incomplete_walk_warning"])
                    self.assertEqual(path.read_bytes(), change)
            path.write_bytes(original)

    def test_edit_during_comparison(self):
        for when in ("during", "after", "published"):
            with self.subTest(when=when), tempfile.TemporaryDirectory() as home:
                path = directory(home, ADDRESS) / "activity.jsonl"

                edits = []

                def edit():
                    data = path.read_bytes()
                    edited = data.replace(b'"usdc_size": 1', b'"usdc_size": 9', 1)
                    self.assertNotEqual(edited, data)
                    self.assertEqual(len(edited), len(data))
                    path.write_bytes(edited)
                    edits.append(when)

                v = Venue()
                v.add(*(reward(t) for t in (30, 20, 10)))
                if when == "during":
                    v.hooks["activity", 3] = edit
                if when == "after":
                    v.hooks["closed_positions", 1] = edit
                self.client = v.client
                meta = collect(home, ADDRESS, self.client, 2)
                if when == "published":
                    self.assertTrue(meta["complete"])
                    edit()
                else:
                    self.assertFalse(meta["complete"])
                    self.assertEqual(meta["activity"].get("reason"), "history_shifted")
                    self.assertNotIn("sha256", meta["activity"])
                self.assertEqual(edits, [when])
                result = verify(home, ADDRESS)
                self.assertTrue(result["incomplete_walk_warning"])
                self.assertFalse(result["coverage"]["activity"]["complete"])

    def test_legacy_reasons(self):
        with self.assertRaisesRegex(ValueError, "collect"):
            verify(self.home, ADDRESS)
        save(self.root, "meta", {})
        damaged = verify(self.home, ADDRESS)
        self.assertFalse(damaged["complete"])
        self.assertTrue(damaged["incomplete_walk_warning"])
        self.assertIsNone(damaged["generation"])
        self.assertEqual({r["reason"] for r in damaged["reasons"]}, {"unreadable_file"})
        save(self.root, "activity", [])
        for reason in ("partial_walk", "history_shifted"):
            progress = dict(pages=0, count=0, complete=False)
            if reason == "history_shifted":
                progress["reason"] = reason
            save(self.root, "meta", dict(activity=progress, complete=False))
            result = verify(self.home, ADDRESS)
            self.assertIn(dict(reason=reason, endpoint="activity", count=0), result["reasons"])
            self.assertNotIn("legacy_receipt", [r["reason"] for r in result["reasons"]])

    def test_identity(self):
        row = reward(1, token_id="1")
        for name, value in (("token_id", "2"), ("proxy_wallet", SIBLING)):
            self.assertNotEqual(
                collector.identity(row), collector.identity(dict(row, **{name: value}))
            )
        for field in ("asset", "name", "profile_image", "bio"):
            self.assertEqual(
                collector.identity(row), collector.identity(dict(row, **{field: "ignored"}))
            )

    def test_checkpoint_prefix(self):
        for damage in ("count", "digest", "cursor", "last_ts", "seek", "limit", "refresh"):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory() as home:
                client = account(5)
                root = directory(home, ADDRESS)
                collect(home, ADDRESS, client, 2, 1)
                meta = read(root, "meta")
                progress = meta["activity"]
                if damage == "digest":
                    path = root / "activity.jsonl"
                    before = path.read_bytes()
                    path.write_bytes(before.replace(b"1004", b"1003"))
                    self.assertNotEqual(path.read_bytes(), before)
                else:
                    progress[damage] = {
                        "count": 1,
                        "cursor": "",
                        "last_ts": None,
                        "seek": 0,
                        "limit": 1001,
                        "refresh": 1,
                    }[damage]
                    if damage == "cursor":
                        # Older checkpoints must still validate the saved cursor itself.
                        progress.pop("cursor_digests", None)
                    save(root, "meta", meta)
                self.assertIsNone(collector.checkpoint_data(root))

    def test_head_cursor_refused(self):
        v = Venue()
        v.accounts[ADDRESS] = [SIBLING]
        v.add(reward(1), *(reward(2, proxy_wallet=SIBLING) for _ in range(1000)))
        for i in (4, 6):
            v.hooks["activity", i] = v.revoke
        first = collect(self.home, ADDRESS, v.client)
        self.assertFalse(first["complete"])
        self.assertEqual(first["activity"].get("reason"), "cursor_refused")
        self.assertTrue(collect(self.home, ADDRESS, v.client)["complete"])
        self.assertEqual(len(read(self.root, "activity")), 1)

    def test_head_reaches_wallet_after_thousand_sibling_pages(self):
        venue = Venue()
        venue.accounts[ADDRESS] = [SIBLING]
        venue.add(reward(2), reward(1), *(reward(3, proxy_wallet=SIBLING) for _ in range(2000)))

        with patch.object(collector, "PAGE_MAX", 3):
            partial = collect(self.home, ADDRESS, venue.client, page_size=3, max_pages=400)
            self.assertFalse(partial["complete"])
            self.assertEqual(partial["activity"]["pages"], 400)
            self.assertEqual(partial["activity"]["count"], 0)
            receipt = collect(self.home, ADDRESS, venue.client, page_size=3, max_pages=400)

        self.assertTrue(receipt["complete"], receipt["activity"].get("reason"))
        self.assertEqual(receipt["activity"]["excluded"], 2000)
        self.assertEqual([row["timestamp"] for row in read(self.root, "activity")], [2, 1])
        head_queries = [query for query in venue.queries("activity") if query["limit"] == "2"]
        self.assertEqual(len(head_queries), 1001)

    def test_head_reaches_wallet_through_capped_pages(self):
        venue = Venue(history_page_limit=500)
        venue.accounts[ADDRESS] = [SIBLING]
        venue.add(reward(2), reward(1), *(reward(3, proxy_wallet=SIBLING) for _ in range(5000)))

        result = collect(self.home, ADDRESS, venue.client, page_size=500)

        self.assertTrue(result["complete"], result["activity"].get("reason"))
        self.assertEqual(result["activity"]["excluded"], 5000)
        self.assertEqual([row["timestamp"] for row in read(self.root, "activity")], [2, 1])
        self.assertEqual(
            [query["limit"] for query in venue.queries("activity")],
            ["500"] * 11 + ["1000"] * 11,
        )

    def test_head_cursor_limits(self):
        for label, cursors, walk_pages, head_requests in (
            ("cycle", ("A", "B", "A", None), 2, 3),
            ("immediate", ("A", "A", None), 2, 2),
            ("cap", ("A", "B", "C", "D", None), 1, 3),
        ):
            with (
                self.subTest(cursors=cursors),
                patch.object(collector, "PAGE_MAX", 3),
            ):
                venue = Venue()
                venue.add(*(reward(1) for _ in range(3 * (walk_pages - 1) + 1)))
                for i, cursor in enumerate(cursors, walk_pages + 1):
                    row = reward(1) if cursor is None else reward(2, proxy_wallet=SIBLING)
                    venue.faults["activity", i] = reply(
                        dict(
                            data=[row],
                            pagination=dict(has_more=cursor is not None, next_cursor=cursor),
                        )
                    )
                try:
                    result = collect(self.root / label, ADDRESS, venue.client, page_size=3)
                except PaginationError:
                    self.fail("a repeated head cursor must shift the history")
                self.assertFalse(result["complete"])
                self.assertEqual(result["activity"]["reason"], "history_shifted")
                self.assertEqual(len(venue.queries("activity")) - walk_pages, head_requests)

    def test_head_can_use_last_allowed_page(self):
        venue = Venue()
        rows = [reward(10) for _ in range(8)] + [reward(9)]
        venue.add(*rows)
        # Short pages consume the one-page margin before the tie is complete.
        for offset in range(0, len(rows), 2):
            following = str(offset) if offset + 2 < len(rows) else None
            venue.faults["activity", 6 + offset // 2] = reply(
                dict(
                    data=rows[offset : offset + 2],
                    pagination=dict(has_more=following is not None, next_cursor=following),
                )
            )
        with patch.object(collector, "PAGE_MAX", 3):
            result = collect(self.home, ADDRESS, venue.client, page_size=2)
        self.assertTrue(result["complete"])
        self.assertEqual([q["limit"] for q in venue.queries("activity")], ["2"] * 5 + ["3"] * 5)

    def test_terminal_resume(self):
        interrupt(self.client, "activity", at=3)
        with self.assertRaises(OSError):
            self.walk()
        self.assertFalse(verify(self.home, ADDRESS)["coverage"]["activity"]["complete"])
        self.fake.calls.clear()
        self.assertTrue(self.walk()["complete"])
        self.assertEqual([q["limit"] for q in self.fake.queries("activity")], ["1000"])

    def test_edited_tail(self):
        v = Venue()
        v.add(*(reward(i) for i in range(1, 1002)))

        def edit():
            path = self.root / "activity.jsonl"
            data = path.read_bytes()
            path.write_bytes(data.replace(b'"timestamp": 1,', b'"timestamp": 0,'))
            self.assertNotEqual(path.read_bytes(), data)

        v.hooks["activity", 3] = edit
        meta = collect(self.home, ADDRESS, v.client)
        self.assertFalse(meta["complete"])
        self.assertEqual(meta["activity"].get("reason"), "history_shifted")
