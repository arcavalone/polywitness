"""Offline coverage and ambiguity checks for the local MCP recording library."""

import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from research_mcp.catalog import CLOCK, DAY, MAX_RESPONSE, PUBLIC, TOOLS, Problem
from research_mcp.engine import Engine
from research_mcp.library import MAX_RECORDINGS
from research_mcp.service import Research

from polywitness.config import load
from polywitness.demo.generate import recording
from polywitness.http import request_deadline
from polywitness.tape.client import Recording
from polywitness.tape.core import Tape
from polywitness.tape.recorder import append, segment

NODE = shutil.which("node")
TRADE = dict(asset="1", timestamp_ms=3000, side="buy", shares="50")
REPLAY = dict(source="recording", trade=TRADE, fee_bps="0")


def journal(root, asset="1", start=2000, end=5000, asks=None):
    rows = []
    tape = Tape(load(env={})["tape"], Mock(put=rows.append))
    tape.track(start, asset, {"title": "PRIVATE"})
    tape.up(start, 0, "session", [asset])
    tape.move(
        start,
        asset,
        dict(kind="book", bids=[[0, 2]], asks=asks if asks is not None else [[0.5, 3]]),
    )
    tape.tick(end)
    append(segment(root, start), rows)
    return root


def inventory(root):
    return {
        p.relative_to(root): p.read_bytes() if p.is_file() else None for p in root.rglob("*")
    }


class RecordingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.rain = recording(self.home / "PRIVATE")
        self.public = Mock()
        self.engine = Mock(side_effect=AssertionError("Unexpected calculation"))
        self.configure(rain=self.rain)

    def configure(self, **paths):
        self.service = Research(self.home, self.engine, paths, public=self.public)

    def tearDown(self):
        self.assertFalse(self.public.mock_calls)

    def result(self, name="find_recordings", **args):
        reply = self.service.call(name, args)
        self.assertFalse(reply["isError"], reply)
        text = reply["content"][0]["text"]
        self.assertNotIn(self.home.name, text)
        self.assertNotIn("PRIVATE", text)
        self.assertLess(len(text), MAX_RESPONSE)
        self.assertEqual(json.loads(text), reply["structuredContent"])
        return reply["structuredContent"]

    def reject(self, name, contains="", **args):
        reply = self.service.call(name, args)
        self.assertTrue(reply["isError"], reply)
        self.assertIn(contains, reply["content"][0]["text"])
        self.assertNotIn("PRIVATE", str(reply))

    def test_schema_and_semantics_before_io(self):
        spec = next(t for t in TOOLS if t["name"] == "find_recordings")
        self.assertEqual(spec["inputSchema"]["required"], ["trade"])
        self.assertFalse(spec["annotations"]["openWorldHint"])
        self.assertNotIn("find_recordings", PUBLIC)
        with patch("research_mcp.library.Recording") as reader:
            for fields in [
                {},
                dict(trade=TRADE, recording="rain"),
                dict(trade=TRADE, fee_bps="0"),
                dict(trade=TRADE, delay_ms=True),
                dict(trade=TRADE, delay_ms=-1),
                dict(trade=TRADE, delay_ms=DAY + 1),
                dict(trade=dict(TRADE, asset=1)),
                dict(trade=dict(TRADE, timestamp_ms=CLOCK), delay_ms=1),
                dict(trade=dict(TRADE, shares="0")),
                dict(trade=dict(TRADE, reported_price="1.01")),
            ]:
                self.reject("find_recordings", **fields)
            reader.assert_not_called()

    def test_exact_coverage_by_alias_without_reading_unconfigured_directories(self):
        self.configure(
            rain=self.rain,
            other=journal(self.home / "other", asset="2"),
            early=journal(self.home / "early", end=3249),
            late=journal(self.home / "late", start=3001),
        )
        recording(self.home / "not-configured")
        before = inventory(self.home)
        result = self.result(trade=TRADE, delay_ms=250)
        self.assertEqual((result["selection"], result["recording"]), ("unique", "rain"))
        self.assertEqual((result["timestamp_ms"], result["arrival_ms"]), (3000, 3250))
        self.assertEqual(
            [(row["recording"], row["reason"]) for row in result["recordings"]],
            [
                ("early", "outside_bounds"),
                ("late", "outside_bounds"),
                ("other", "outcome_absent"),
                ("rain", "ok"),
            ],
        )
        match = result["recordings"][-1]
        self.assertEqual((match["first_ms"], match["last_ms"]), (0, 10000))
        self.assertEqual(match["start_book"]["t"], 3000)
        self.assertEqual(
            match["book"],
            dict(
                asset="1",
                t=3250,
                state="ok",
                bid_levels=3,
                ask_levels=3,
                best_bid=0.43,
                best_ask=0.57,
            ),
        )
        self.assertEqual(inventory(self.home), before)
        self.engine.assert_not_called()

    def test_no_recordings_and_explicitly_missing_default_are_distinct(self):
        self.configure()
        none = self.result(trade=TRADE)
        self.assertEqual((none["selection"], none["recordings"]), ("none", []))
        self.configure(default=self.home / "missing", rain=self.rain)
        result = self.result(trade=TRADE)
        self.assertIsNone(result["recording"])
        self.assertEqual(result["selection"], "incomplete")
        self.assertEqual(result["recordings"][0]["reason"], "recording_unavailable")
        self.reject("replay_trade", "verified", **REPLAY)
        self.reject("get_book_at", "verified", asset="1", t=3000)
        self.assertEqual(
            self.result("get_book_at", recording="rain", asset="1", t=3000)["book"]["t"], 3000
        )

    def test_ambiguity_includes_default_even_if_books_identical(self):
        recording(self.home / "tape")
        result = self.result(trade=TRADE)
        self.assertEqual(result["selection"], "ambiguous")
        self.assertIsNone(result["recording"])
        self.assertEqual([r["status"] for r in result["recordings"]], ["eligible", "eligible"])
        self.reject("get_book_at", "Multiple", asset="1", t=3000)
        self.reject("replay_trade", "Multiple", **REPLAY)
        self.assertEqual(self.result("get_book", asset="1")["recording"], "default")
        self.assertEqual(self.result("get_tape_health")["replay_index"]["mode"], "manual")
        self.configure(rain=self.rain, broken=self.home / "missing")
        self.assertEqual(self.result(trade=TRADE)["selection"], "ambiguous")

    def test_both_points_are_checked_at_exact_receive_times(self):
        for t, delay, reason, checked in [
            (1500, 0, "dirty", 1500),
            (4500, 700, "stale_conn", 4500),
            (3900, 500, "stale_conn", 4400),
            (9999, 2, "outside_bounds", None),
        ]:
            order = dict(TRADE, timestamp_ms=t)
            report = self.result(trade=order, delay_ms=delay)
            self.assertEqual(report["selection"], "none")
            row = report["recordings"][0]
            self.assertEqual((row["reason"], row.get("checked_ms")), (reason, checked))
            self.assertNotIn("book", row)
            self.reject("replay_trade", **dict(REPLAY, trade=order, delay_ms=delay))
            self.reject(
                "replay_trade", **dict(REPLAY, trade=order, delay_ms=delay, recording="rain")
            )
        self.assertEqual(self.result(trade=TRADE, delay_ms=7000)["arrival_ms"], 10000)

    def test_clock_must_fit_the_entire_selected_horizon(self):
        self.configure(rain=self.rain)
        for horizon, last in (("short", 1500), ("seconds", 30000)):
            with self.subTest(horizon=horizon):
                args = dict(REPLAY, recording="rain", horizon=horizon)
                args["trade"] = dict(TRADE, timestamp_ms=CLOCK - last + 1)
                self.reject("compare_execution", "arrival time", **args)
                args["trade"] = dict(TRADE, timestamp_ms=CLOCK - last)
                rows = self.result("compare_execution", **args)["results"]
                self.assertEqual(rows[-1]["delay_ms"], last)
                self.assertTrue(all(row.get("unavailable") for row in rows))

    @unittest.skipUnless(NODE, "Node.js needed for replay")
    def test_size_and_latency_grid_is_bounded_and_keeps_gaps(self):
        self.engine = Engine(NODE)
        self.configure(rain=self.rain)
        sample = self.result("compare_execution", source="sample", fee_bps="100")
        self.assertEqual(sample["results"][0]["scenarios"][0]["adverseUsd"], "0.1106")
        self.assertEqual(sample["results"][0]["scenarios"][0]["match"], "worse")
        slower = self.result("compare_execution", source="sample", horizon="seconds")
        self.assertEqual([r["delay_ms"] for r in slower["results"]], [0, 1000, 5000, 30000])
        self.assertEqual(
            [row["unavailable"] for row in slower["results"][1:]],
            ["recording_gap", "outside_bounds", "outside_bounds"],
        )
        self.reject("compare_execution", source="sample", horizon="unbounded")
        self.assertEqual(sample["results"][2]["unavailable"], "recording_gap")
        self.reject("compare_execution", **REPLAY)
        self.reject("compare_execution", source="sample", trade=TRADE)
        real = self.result("compare_execution", recording="rain", **REPLAY)
        self.assertEqual(len(real["results"]), 4)
        self.assertEqual(
            real["results"][0]["scenarios"][1]["shares"], str(int(TRADE["shares"]) * 2)
        )
        self.assertIn("unavailable", real["results"][-1])

    @unittest.skipUnless(NODE, "Node.js needed for replay")
    def test_automatic_and_explicit_replay_use_the_actual_selected_book(self):
        self.engine = Engine(NODE)
        self.configure(rain=self.rain)
        before = inventory(self.home)
        auto = self.result("replay_trade", **REPLAY, delay_ms=250)
        self.assertEqual((auto["selection"], auto["recording"]), ("unique", "rain"))
        self.assertEqual(auto["simulation"]["bookMs"], 3250)
        self.assertEqual(auto["simulation"]["vwap"], "0.5714")
        self.assertEqual(inventory(self.home), before)
        journal(self.home / "tape")
        explicit = self.result("replay_trade", **REPLAY, delay_ms=250, recording="default")
        self.assertEqual(explicit["selection"], "explicit")
        self.assertEqual(explicit["simulation"]["filled"], "3")
        self.assertEqual(explicit["simulation"]["vwap"], "0.5")
        self.reject("replay_trade", "No such local", **REPLAY, recording="absent")

    def test_one_sided_depth_and_level_limit(self):
        self.configure(one=journal(self.home / "one", asks=[]))
        meta = self.result(trade=TRADE)["recordings"][0]["book"]
        self.assertEqual((meta["best_bid"], meta["best_ask"], meta["ask_levels"]), (0, None, 0))
        levels = [[i / 1000, 1] for i in range(1, 102)]
        self.configure(deep=journal(self.home / "deep", asks=levels))
        self.assertEqual(self.result(trade=TRADE)["recordings"][0]["book"]["ask_levels"], 101)
        book = self.result("get_book_at", asset="1", t=3000, levels=2)
        self.assertEqual(book["recording"], "deep")
        self.assertEqual(book["book"]["asks"], levels[:2])

    def test_failed_and_malformed_books_block_automatic_selection(self):
        broken = self.home / "broken"
        broken.mkdir()
        self.configure(rain=self.rain, broken=broken)
        self.assertEqual(self.result(trade=TRADE)["selection"], "incomplete")
        # Give the reader valid bounds, then vary only the returned frame.
        # An empty catalogue would fail before any of these cases were exercised.
        journal(broken)
        reader, _ = self.service.books.library.recording("broken")
        get = reader.get
        frame = dict(asset="1", t=3000, state="ok", asks=[[0.5, 4]], bids=[[0.4, 5]])

        def answer(route, params=None):
            if route != "book_at":
                return get(route, params)
            self.assertEqual(params, dict(asset="1", t=3000, levels=10000))
            return dict(frame, **bad)

        with patch.object(reader, "get", side_effect=answer):
            for bad, reason in [
                (dict(t=3001), "book_mismatch"),
                (dict(asset="2"), "book_mismatch"),
                (dict(state="unavailable", reason="recorder_busy"), "recorder_busy"),
                (dict(state="unavailable", reason="PRIVATE"), "unavailable"),
                (dict(reasons=["PRIVATE"]), "invalid_book"),
                (dict(asks=None), "invalid_book"),
                (dict(asks=[[0.5, 0]]), "invalid_book"),
                (dict(asks=[[0.4, 1]]), "invalid_book"),
                (dict(asks=[[0.5, 1], [0.45, 1]]), "invalid_book"),
                (dict(asks=[[0.5, 1e-13]]), "invalid_book"),
            ]:
                result = self.result(trade=TRADE)
                self.assertEqual(result["selection"], "incomplete")
                self.assertEqual(result["recordings"][0]["status"], "unknown")
                self.assertEqual(result["recordings"][0].get("checked_ms"), 3000)
                self.assertEqual(result["recordings"][0]["reason"], reason)
                self.reject("replay_trade", "verified", **REPLAY)

    def test_f11_one_reader_even_when_growth_outpaces_deadlines(self):
        lib = self.service.books.library
        created, release = [], threading.Event()
        read = Recording._read

        def slow(tape, *args):
            if not release.wait(10):
                raise AssertionError("scan never released")
            return read(tape, *args)

        def create(*args, **kwargs):
            created.append(Recording(*args, **kwargs))
            return created[-1]

        with (
            patch("research_mcp.library.Recording", side_effect=create),
            patch.object(Recording, "_read", slow),
        ):
            try:
                for i in range(3):
                    journal(self.rain, start=20000 + i * 2000, end=21000 + i * 2000)
                    token = request_deadline.set(time.monotonic() + 0.10)
                    try:
                        with self.assertRaises(TimeoutError):
                            lib.recording("rain")
                    finally:
                        request_deadline.reset(token)
            finally:
                pending = [tape.loading for tape in created if tape.loading is not None]
                release.set()
                for scan in pending:
                    scan.result(10)
            tape, health = lib.recording("rain")
        self.assertEqual(len(created), 1)
        self.assertIs(tape, created[0])
        self.assertGreaterEqual(health["last_ms"], 24000)

    def test_f11_proven_append_keeps_historical_matches(self):
        from research_mcp.library import book_at

        path = journal(self.home / "growing")
        self.configure(growing=path)

        def growing(*args):
            frame = book_at(*args)
            journal(path, start=6000, end=8000)
            return frame

        with patch("research_mcp.library.book_at", side_effect=growing):
            result = self.result(trade=TRADE)
        self.assertEqual(result["selection"], "unique")
        self.assertEqual(result["recording"], "growing")
        self.assertEqual(
            self.result(trade=dict(TRADE, timestamp_ms=7000))["selection"], "unique"
        )

    def test_f11_growth_cannot_hide_a_changed_prefix(self):
        from research_mcp.library import book_at

        path = journal(self.home / "growing")
        self.configure(growing=path)

        def changed(*args):
            frame = book_at(*args)
            p = segment(path, 2000)
            journal(path, start=6000, end=8000)
            with p.open("r+b") as stream:
                stream.write(b"x")
            return frame

        with patch("research_mcp.library.book_at", side_effect=changed):
            result = self.result(trade=TRADE)
        self.assertEqual(result["selection"], "incomplete")
        self.assertEqual(result["recordings"][0]["reason"], "recording_changed")

    def test_f11_simultaneous_refresh_does_not_certify_old_bounds(self):
        other = journal(self.home / "other", end=2900)
        self.configure(rain=self.rain, other=other)
        library = self.service.books.library
        original = library.recording

        def overlapping(alias):
            result = original(alias)
            if alias == "other":
                journal(other, start=2950)
                original(alias)
            return result

        with patch.object(library, "recording", side_effect=overlapping):
            result = self.result(trade=TRADE)
        self.assertEqual(result["selection"], "incomplete")
        self.assertEqual(self.result(trade=TRADE)["selection"], "ambiguous")

    def test_newly_overlapping_journal_invalidates_stale_catalogue(self):
        short = journal(self.home / "short", end=2900)
        self.configure(rain=self.rain, other=short)
        self.assertEqual(self.result(trade=TRADE)["selection"], "unique")
        journal(short, start=2950)
        self.assertEqual(self.result(trade=TRADE)["selection"], "ambiguous")

    def test_prior_exclusion_cannot_stand_if_the_journal_grew_during_discovery(self):
        early = journal(self.home / "early", end=2900)
        self.configure(early=early, rain=self.rain)
        library = self.service.books.library
        original = library.recording

        def changing(alias):
            if alias == "rain":
                journal(early, start=2950)
            return original(alias)

        with patch.object(library, "recording", side_effect=changing):
            result = self.result(trade=TRADE)
        self.assertEqual(result["selection"], "incomplete")
        self.assertIsNone(result["recording"])
        self.assertEqual(result["recordings"][0]["reason"], "recording_changed")
        self.assertEqual(self.result(trade=TRADE)["selection"], "ambiguous")

    def test_alias_budget_and_schema_apply_to_configured_paths(self):
        self.configure(**{f"t{i}": self.rain for i in range(MAX_RECORDINGS - 1)})
        self.assertEqual(self.result(trade=TRADE)["selection"], "ambiguous")
        with self.assertRaises(Problem):
            self.configure(**{f"t{i}": self.rain for i in range(MAX_RECORDINGS)})
        with self.assertRaises(Problem):
            self.configure(**{"../PRIVATE": self.rain})
