import json
import random
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager

from polywitness.config import load
from polywitness.tape.api import API
from polywitness.tape.book import Book, apply_event, events
from polywitness.tape.client import Recording
from polywitness.tape.core import Tape, milliseconds
from polywitness.tape.recorder import HOUR, Recorder, append, read, segment
from polywitness.tape.replay import Replay

from .helpers import Capture, Clock, change, snapshot


class History(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(20000)
        self.log = Capture()
        self.t = Tape(load()["tape"], self.log, self.clock)
        self.t.up(0, 0, "a", ["1"])
        self.send(1, snapshot())

    def send(self, t, msg, session="a"):
        self.t.frame(t, 0, session, json.dumps(msg))

    def test_random(self):
        rng = random.Random(555)
        expected = Book("1", session="a", connected=True)
        apply_event(expected, next(events(snapshot())), 1)
        answers = {}
        for i in range(2, 402):
            msg = change(price=rng.randrange(10, 50) / 100, size=rng.randint(0, 10))
            self.send(i, msg)
            apply_event(expected, next(events(msg)), i)
            answers[i] = expected.view(i)
            if i % 50 == 0:
                self.t.checkpoint(i)
        for i in rng.sample(range(2, 402), 200):
            self.assertEqual(self.t.at("1", i), answers[i])

    def test_capacity(self):
        ring = self.t.ring
        ring.cap = ring.bytes + 1
        self.t.checkpoint(2)
        self.assertLessEqual(ring.bytes, ring.cap)
        self.assertEqual(self.t.at("1", 1).get("reason"), "aged_out")
        self.assertEqual(self.t.at("1", 2)["state"], "ok")

    def test_stale_and_session(self):
        self.t.down(90, 0, "a", 1013, since=40)
        self.assertEqual(self.t.at("1", 39)["state"], "ok")
        self.assertEqual(self.t.at("1", 40)["state"], "stale_conn")
        self.t.up(100, 0, "b", ["1"])
        self.send(101, [snapshot(), {"event_type": "new_market", "market": "demo-old"}], "a")
        self.assertNotIn("demo-old", self.t.markets)
        self.assertEqual(self.t.at("1", 102)["state"], "unsynced")
        self.send(103, snapshot(), "b")
        self.t.resync(104, "1", "a")
        self.assertEqual(self.t.at("1", 105)["state"], "ok")
        self.assertEqual(self.t.at("1", 20001).get("reason"), "future")

    def test_array(self):
        self.send(2, [snapshot(), change(), {}])
        self.assertEqual(self.t.counts["unknown"], 1)
        self.assertIn(0.45, self.t.books["1"].bids)

    def test_metadata_and_resolution(self):
        self.t.track(2, "1", {"market": "demo-1"})
        self.send(3, {"event_type": "market_resolved", "market": "demo-1"})
        self.assertEqual(self.t.at("1", 2)["meta"]["market"], "demo-1")
        self.assertEqual(self.t.at("1", 3)["state"], "resolved")

    def test_malformed_resolution_ids(self):
        self.t.subscribe(2, 0, "a", ["12"])
        self.t.track(2, "12", {"market": "demo-12"})
        self.send(2, snapshot("12"))
        for t, ids in enumerate(("3312345", {"12": 1}, ["12", 12], 12, None, ""), 3):
            event = dict(event_type="market_resolved", assets_ids=ids)
            if t > 3:
                event.update(market="demo-12", asset_ids=["12"])
            self.send(t, [event, change("12")])
            self.assertEqual(self.t.at("12", t)["state"], "ok", ids)
            self.assertEqual(self.t.counts["unknown"], t - 2)
        self.assertIn(0.45, self.t.books["12"].bids)
        self.send(10, dict(event_type="market_resolved", asset_ids=["12"]))
        self.assertEqual(self.t.at("12", 10)["state"], "resolved")

    def test_order_and_backlog(self):
        self.t.submit(self.t.frame, 0, "a", json.dumps(change()))
        self.assertEqual(self.t.at("1", 100).get("reason"), "reader_backlog")
        self.clock.t = 100
        self.t.submit(self.t.checkpoint)
        self.t.submit(self.t.frame, 0, "a", "{")
        self.t.start()
        self.t.stop()
        self.assertEqual(self.t.counts["bad_msg"], 1)
        self.assertEqual(self.log[-1]["t"], 20000)
        self.assertIn(0.45, dict(self.log[-1]["book"]["bids"]))

    def test_retirement(self):
        self.t.track(2, "1", {"market": "demo-1"})
        self.t.move(3, "1", {"kind": "retire"})
        before = len(self.log)
        self.t.checkpoint(4)
        self.assertEqual(len(self.log), before)
        self.t.track(5, "1")
        self.assertNotIn("1", self.t.retired)
        self.t.move(6, "1", {"kind": "retire"})
        self.t.tick(7 + self.t.ring.window)
        self.assertFalse(self.t.books)
        self.assertFalse(self.t.markets)

    def test_worker_survives_exception(self):
        self.t.start()

        def fail(t):
            raise ValueError("synthetic")

        future = self.t.submit(fail)
        self.t.submit(self.t.frame, 0, "a", json.dumps(change()))
        self.t.stop()
        self.assertIsInstance(future.exception(), ValueError)
        self.assertIn(0.45, self.t.books["1"].bids)
        self.assertEqual(self.t.counts["worker_errors"], 1)

    def test_queued_at_lock_entry(self):
        lock = self.t.lock

        @contextmanager
        def enqueue_before_acquire():
            self.t.submit(self.t.frame, 0, "a", json.dumps(change()))
            with lock:
                yield

        self.t.lock = enqueue_before_acquire()
        self.assertEqual(self.t.at("1", self.clock()).get("reason"), "reader_backlog")
        self.t.lock = lock
        self.assertEqual(self.t.at("1", self.clock()).get("reason"), "reader_backlog")
        self.assertEqual(
            API(self.t).get("book", {"asset": "1"}).get("reason"), "reader_backlog"
        )

    def test_frame_before_and_after_read(self):
        t = self.clock()
        self.t.submit(self.t.frame, 0, "a", json.dumps(change()))
        self.t.start()
        self.t.stop()
        first = self.t.at("1", t)
        self.assertIn((0.45, 2), first["bids"])
        self.clock.step(1)
        self.t.submit(self.t.frame, 0, "a", json.dumps(change(price=0.48)))
        self.assertGreater(self.t.received, t)
        self.t.start()
        self.t.stop()
        self.assertEqual(self.t.at("1", t), first)
        self.assertIn((0.48, 2), self.t.at("1", self.clock())["bids"])

    def test_same_millisecond(self):
        for disk in (False, True):
            with self.subTest(disk=disk), tempfile.TemporaryDirectory() as root:
                log = Capture()
                tape = Tape(load()["tape"], log, self.clock)
                tape.up(0, 0, "a", ["1"])
                tape.frame(1, 0, "a", json.dumps(snapshot()))
                t = self.clock()
                tape.tick(t)
                api = API(tape, Replay(root))
                if disk:
                    tape.ring.prune(t + 9000000)
                    append(segment(root, t), log)
                    log.clear()
                params = dict(asset="1", t=t)
                first = api.get("book_at", params)
                self.assertEqual(first["state"], "ok")
                tape.submit(tape.frame, 0, "a", json.dumps(change(price=0.7, best_bid=0.7)))
                self.assertEqual(api.get("book_at", params).get("reason"), "reader_backlog")
                tape.start()
                tape.stop()
                if disk:
                    append(segment(root, t), log)
                self.assertEqual(api.get("book_at", params), first)
                self.assertGreater(tape.received, t)
                self.assertEqual(api.get("book_at", dict(params, t=t + 1))["state"], "dirty")

    def test_receive_clock_bound(self):
        tape = self.t
        tape.clock = milliseconds
        api = API(tape)
        raw = json.dumps(dict(event_type="last_trade_price", asset_id="1", price=0.4, size=1))
        tape.start()
        try:
            deadline = time.monotonic() + 5
            for _ in range(512):
                tape.submit(tape.frame, 0, "a", raw)
                while api.get("book", {"asset": "1"}).get("reason") == "reader_backlog":
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0)
                self.assertLessEqual(tape.received - milliseconds(), 5)
            self.assertEqual(len(tape.trades), 512)
            self.assertEqual(len(api.get("trades", {})), 512)
        finally:
            tape.stop()

    def test_shared_route_fence(self):
        api = API(self.t)
        params = {"asset": "1"}
        raw = json.dumps(dict(event_type="last_trade_price", asset_id="1", price=0.4))
        for route in ("trades", "states"):
            before = self.clock()
            api.get(route, params)
            self.t.submit(self.t.frame, 0, "a", raw)
            self.assertGreater(self.t.received, before)
            for name in ("book", "trades", "states"):
                self.assertEqual(api.get(name, params), api.get("book", params))
            self.t.start()
            self.t.stop()
            self.assertEqual(api.get("trades", params)[-1]["t"], before + 1)
            self.assertIn("1", api.get("states", params))
            self.clock.step(3)

    def test_frozen_clock_fence(self):
        for wall, steps in ((100, 5), (HOUR - 2, 1)):
            with self.subTest(wall=wall):
                clock = Clock(wall)
                tape = Tape(self.t.cfg, clock=clock)
                tape.up(0, 0, "a", ["1"])
                api = API(tape)
                params = {"asset": "1"}
                raw = json.dumps(dict(event_type="last_trade_price", asset_id="1", price=0.4))
                for i in range(steps):
                    self.assertEqual(api.get("book", params)["t"], wall + i)
                    tape.submit(tape.frame, 0, "a", raw)
                    tape.start()
                    tape.stop()
                self.assertEqual(api.get("book", params).get("reason"), "reader_backlog")
                self.assertEqual(tape.at("1", wall + steps).get("reason"), "reader_backlog")
                self.assertNotEqual(tape.at("1", wall).get("reason"), "reader_backlog")
                tape.submit(tape.frame, 0, "a", raw)
                tape.start()
                tape.stop()
                self.assertEqual(tape.received, wall + steps)
                self.assertLess(tape.received, HOUR)
                for route in ("trades", "states"):
                    self.assertEqual(api.get(route, params).get("reason"), "reader_backlog")
                clock.step(1 if steps > 1 else 2)
                self.assertEqual(len(api.get("trades", params)), steps + 1)
                self.assertFalse(api.get("trades", dict(params, to=wall)))
                clock.step(steps + 1)
                self.assertNotEqual(api.get("book", params).get("reason"), "reader_backlog")

    def test_submit_during_clock_read(self):
        for route in ("book", "book_at", "trades", "states"):
            ready = threading.Event()
            resume = threading.Event()
            replies = []

            def clock():
                if threading.current_thread() is query:
                    ready.set()
                    resume.wait(2)
                return milliseconds()

            tape = Tape(load()["tape"], clock=clock)
            start = milliseconds()
            tape.up(start, 0, "a", ["1"])
            tape.frame(start, 0, "a", json.dumps(snapshot()))
            api = API(tape)
            params = dict(asset="1", t=start + 100)
            query = threading.Thread(target=lambda: replies.append(api.get(route, params)))
            query.start()
            try:
                self.assertTrue(ready.wait(2))
                tape.submit(tape.frame, 0, "a", json.dumps(change(price=0.7, best_bid=0.7)))
                self.assertLessEqual(tape.received, params["t"])
                while milliseconds() <= params["t"]:
                    time.sleep(0.001)
            finally:
                resume.set()
                query.join(2)
            self.assertFalse(query.is_alive())
            self.assertEqual(replies[0].get("reason"), "reader_backlog")
            tape.start()
            tape.stop()
            result = api.get(route, params)
            if route == "trades":
                self.assertEqual(result, [])
            elif route == "states":
                self.assertEqual(result["1"][-1][1], "dirty")
            else:
                self.assertEqual(result["state"], "dirty")

    def overflow(self):
        self.t.cfg["frame_queue_cap"] = 2
        for _ in range(5):
            self.clock.step(1)
            self.t.submit(self.t.frame, 0, "a", json.dumps(change()))
        self.assertEqual(len(self.t.queue), 2)
        self.assertEqual(self.t.at("1", self.clock()).get("reason"), "reader_backlog")

    def test_reader_overflow(self):
        from polywitness.tape.analyze import analyze

        self.t.up(5, 1, "b", ["2"])
        self.t.frame(6, 1, "b", json.dumps(snapshot("2")))
        self.overflow()
        self.clock.step(1)
        fence = self.t.submit(self.t.checkpoint)
        self.t.start()
        self.t.stop()
        self.assertTrue(fence.done())
        gaps = [r for r in self.log if r["type"] == "gap" and not r.get("open")]
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["reason"], "reader_overflow")
        self.assertEqual(
            (gaps[0]["start"], gaps[0]["t"], gaps[0]["dropped"]), (20003, 20005, 3)
        )
        self.assertEqual(self.t.counts["dropped_frames"], 3)
        self.assertEqual(self.t.at("1", 20002)["state"], "ok")
        self.assertEqual(self.t.at("1", 20004)["state"], "stale_conn")
        self.assertEqual(self.t.at("2", 20004)["state"], "ok")
        self.assertEqual(self.t.at("1", 20006)["state"], "unsynced")
        self.send(self.clock.step(1), change())
        self.assertEqual(self.t.at("1", 20007)["state"], "unsynced")
        self.send(self.clock.step(1), snapshot())
        self.assertEqual(self.t.at("1", 20008)["state"], "ok")
        with tempfile.TemporaryDirectory() as root:
            append(segment(root, 0), self.log)
            report = analyze(root)
            self.assertEqual(report["status"], "complete")
            self.assertEqual(report["gap_ms"], {"reader_overflow": 2})
            self.assertFalse(report["close_codes"])
            replay = Replay(root)
            for t in range(20002, 20009):
                self.assertEqual(replay.at("1", t), self.t.at("1", t))

    def test_overflow_before_down(self):
        self.overflow()
        down = self.t.submit(self.t.down, 0, "a", 1013)
        self.t.start()
        self.t.stop()
        self.assertIsNone(down.result())
        self.assertEqual([g["reason"] for g in self.t.gaps], ["reader_overflow", "disconnect"])
        self.assertEqual(self.t.at("1", self.clock())["state"], "stale_conn")
        self.assertNotIn(0, self.t.sessions)

    def test_escaped_frame_cap(self):
        tape = self.t
        tape.cfg["frame_queue_cap"] = 1
        raw = json.dumps(dict(change(), label="Rain \u2602"))
        for _ in range(512):
            tape.submit(tape.frame, 0, "a", raw)
        self.assertEqual(len(tape.queue), 1)
        decoy = json.dumps(dict(change(), label="market_resolved")).encode()
        self.assertIs(tape.submit(tape.frame, 0, "a", decoy), False)
        tape.start()
        tape.stop()
        self.assertEqual(tape.counts["dropped_frames"], 512)
        self.send(self.clock.step(1), snapshot())
        self.assertEqual(tape.at("1", self.clock())["state"], "ok")

    def test_resolution_flood(self):
        tape = self.t
        tape.cfg["frame_queue_cap"] = 1
        tape.subscribe(2, 0, "a", ["2"])
        tape.submit(tape.frame, 0, "a", json.dumps(change()))
        raw = json.dumps([dict(event_type="market_resolved", assets_ids=["2"])])
        for _ in range(512):
            tape.submit(tape.frame, 0, "a", raw.replace("market", r"m\u0061rket"))
        self.assertEqual(len(tape.queue), 65)
        event = dict(event_type="market_resolved", assets_ids=["1"])
        self.assertIs(tape.submit(tape.frame, 0, "a", json.dumps(event)), False)
        tape.start()
        tape.stop()
        self.assertEqual(tape.gaps[-1]["dropped"], 449)
        self.assertEqual(tape.queued_frames, 0)
        self.send(self.clock.step(1), snapshot())
        self.assertEqual(tape.at("2", self.clock())["state"], "resolved")
        self.assertEqual(tape.at("1", self.clock()).get("reason"), "resolution_unknown")
        self.assertEqual(API(tape).get("resolved", {})["state"], "unavailable")
        with tempfile.TemporaryDirectory() as root:
            append(segment(root, 0), self.log)
            reply = Replay(root).at("1", self.clock())
            self.assertEqual(reply.get("reason"), "resolution_unknown")
            self.assertEqual(Recording(root).get("resolved")["state"], "unavailable")
        self.send(self.clock.step(1), event)
        self.assertEqual(API(tape).get("resolved", {}), ["1", "2"])

    def test_oversized_session_scope(self):
        tape = self.t
        tape.cfg["frame_queue_cap"] = 1
        tape.up(2, 1, "b", ["2"])
        tape.frame(3, 1, "b", json.dumps(snapshot("2")))
        tape.submit(tape.frame, 0, "a", json.dumps(change()))
        raw = json.dumps(dict(event_type="market_resolved", assets_ids=["1"]))
        self.assertIs(tape.submit(tape.frame, 0, "a", raw.ljust(65537)), False)
        tape.start()
        tape.stop()
        self.assertTrue(tape.books["1"].resolution_unknown)
        self.assertEqual(tape.at("2", self.clock())["state"], "ok")
        self.send(self.clock.step(1), json.loads(raw))
        self.assertEqual(API(tape).get("resolved", {}), ["1"])

    def test_oversized_session_changes(self):
        for when in ("before", "after"):
            tape = Tape(dict(self.t.cfg, frame_queue_cap=1), clock=self.clock)
            tape.up(1, 0, "a", ["1"])
            tape.submit(tape.frame, 0, "a", json.dumps(change()))
            if when == "before":
                tape.submit(tape.up, 0, "new", ["1"])
            self.assertIs(tape.submit(tape.frame, 0, "a", " " * 65537), False)
            if when == "after":
                tape.submit(tape.up, 0, "new", ["1"])
            tape.submit(tape.subscribe, 0, "new", ["2"])
            tape.start()
            tape.stop()
            self.assertEqual(tape.books["1"].resolution_unknown, when == "after")
            self.assertFalse(tape.books["2"].resolution_unknown)

    def test_resolution_after_drain(self):
        tape = self.t
        tape.cfg["frame_queue_cap"] = 1
        tape.track(2, "1", {"market": "demo"})
        raw = json.dumps(dict(event_type="market_resolved", market="demo"))
        tape.submit(tape.frame, 0, "a", json.dumps(change()))
        self.assertIs(tape.submit(tape.frame, 0, "a", raw.ljust(65537)), False)
        tape.start()
        tape.stop()
        self.assertEqual(API(tape).get("resolved", {})["state"], "unavailable")
        tape.submit(tape.frame, 0, "a", json.dumps(change()))
        self.assertIsNone(tape.submit(tape.frame, 0, "a", raw))
        tape.start()
        tape.stop()
        self.assertEqual(API(tape).get("resolved", {}), ["1"])

    def test_resolution_at_capacity(self):
        event = dict(event_type="market_resolved", assets_ids=["1"])
        for raw in (json.dumps(event), json.dumps([change(), event]).encode()):
            for first in (False, True):
                with self.subTest(first=first, raw=raw):
                    tape = Tape(dict(self.t.cfg, frame_queue_cap=1), clock=self.clock)
                    tape.up(1, 0, "a", ["1"])
                    tape.frame(2, 0, "a", json.dumps(snapshot()))
                    ordinary = json.dumps(change())
                    for msg in [raw, ordinary] if first else [ordinary, raw]:
                        tape.submit(tape.frame, 0, "a", msg)
                    tape.start()
                    tape.stop()
                    tape.frame(self.clock.step(1), 0, "a", json.dumps(snapshot()))
                    self.assertEqual(API(tape).get("resolved", {}), ["1"])
                    self.assertEqual(API(tape).get("book", {"asset": "1"})["state"], "resolved")

    def test_malformed_resolution_at_capacity(self):
        self.t.cfg["frame_queue_cap"] = 1
        self.t.track(2, "1", {"market": "demo-1"})
        self.t.submit(self.t.frame, 0, "a", json.dumps(change()))
        event = dict(event_type="market_resolved", assets_ids=["1", 1], market="demo-1")
        self.assertIs(self.t.submit(self.t.frame, 0, "a", json.dumps(event)), False)
        self.t.start()
        self.t.stop()
        self.assertFalse(self.t.books["1"].resolution_unknown)
        self.assertFalse(self.t.books["1"].resolved)

    def test_overflow_on_disk_before_drain(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = dict(self.t.cfg, frame_queue_cap=1, disk_floor_bytes=0)
            writer = Recorder(root, cfg)
            tape = Tape(cfg, writer, self.clock)
            tape.up(1, 0, "a", ["1"])
            tape.frame(2, 0, "a", json.dumps(snapshot()))
            tape.submit(tape.frame, 0, "a", json.dumps(change()))
            start = self.clock.step(1)
            tape.submit(tape.frame, 0, "a", json.dumps(change()))
            self.clock.step(1)
            tape.submit(tape.frame, 0, "a", json.dumps(change()))
            # Seal the recorder alone, as if the state worker never recovered.
            writer.start()
            writer.stop()
            gaps = [r for r in read(segment(root, start)) if r["type"] == "gap"]
            self.assertTrue(gaps)
            self.assertEqual(gaps[0]["start"], start)
            for t in (start, start + 1):
                self.assertEqual(Replay(root).at("1", t).get("reason"), "reader_overflow")
            writer = Recorder(root, cfg)
            tape.recorder = writer
            writer.start()
            tape.start()
            tape.stop()
            writer.stop()
            self.assertEqual(Replay(root).at("1", start)["state"], "stale_conn")

    def test_overflow_without_next_submit(self):
        self.overflow()
        finished = threading.Event()
        original = self.log.put

        def put(row):
            original(row)
            if row.get("reason") == "reader_overflow":
                finished.set()

        self.log.put = put
        self.t.start()
        try:
            self.assertTrue(finished.wait(2))
        finally:
            self.t.stop()
        self.assertFalse(self.t.books["1"].synced)

    def test_ring_age_cutoff(self):
        self.t.cfg["recorder_fallback"] = False
        self.clock.t = 1 + self.t.ring.window
        self.assertEqual(self.t.at("1", 1)["state"], "ok")
        self.clock.step(1)
        # The checkpoint is still resident during the ring's pruning margin.
        self.assertEqual(self.t.ring.at("1", 1)["state"], "ok")
        self.assertEqual(self.t.at("1", 1).get("reason"), "aged_out")
