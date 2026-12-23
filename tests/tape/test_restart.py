import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from polywitness.config import load
from polywitness.tape import app, recorder, replay
from polywitness.tape.analyze import analyze
from polywitness.tape.client import Recording
from polywitness.tape.core import Tape
from polywitness.tape.recorder import HOUR, Recorder, archive_old, gap, gap_path, read, segment
from polywitness.tape.replay import Replay

from .helpers import Capture, change, snapshot

LAST_TRADE = {"event_type": "last_trade_price", "asset_id": "1", "price": 0.5}


class Restart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rows = Capture()
        self.cfg = load(env={})["tape"]
        self.writer = Recorder(self.root, self.cfg, free=lambda _: 10**12)
        self.addCleanup(self.writer.close)
        self.reader = Replay(self.root)

    def start(self, t, session, slot=0, *, other=False):
        tape = Tape(self.cfg, self.rows)
        tape.up(t, slot, session, ["1"])
        tape.frame(t + 10, slot, session, json.dumps(snapshot(hash=session)))
        if other:
            tape.up(t + 5000, 1, "other", ["2"])
        tape.checkpoint(t + 10000)
        tape.tick(t + 20000)
        return tape

    def flush(self):
        self.writer.flush(self.rows)
        self.rows.clear()
        self.assertIsNone(self.writer.error)

    def assert_gap(self, *times):
        for t in times:
            with self.subTest(t=t):
                answer = self.reader.at("1", t)
                self.assertEqual(answer["state"], "unavailable", answer)
                self.assertEqual(answer.get("reason"), "recording_gap")
                self.assertNotIn("bids", answer)

    def test_same_hour(self):
        self.start(0, "a")
        self.flush()
        self.assertEqual(self.reader.at("1", 20000)["hash"], "a")
        self.assertEqual(self.reader.at("1", 20001).get("reason"), "beyond_recording")
        self.start(620000, "b")
        self.flush()
        self.assert_gap(20001, 100000, 400000, 619999)
        answer = Recording(self.root).get("book_at", {"asset": "1", "t": 400000})
        self.assertEqual(answer.get("reason"), "recording_gap")
        self.assertEqual(self.reader.at("1", 20000)["hash"], "a")
        self.assertEqual(self.reader.at("1", 620000)["state"], "unsynced")
        self.assertEqual(self.reader.at("1", 620010)["hash"], "b")

    def test_report(self):
        self.start(0, "a", other=True)
        second = self.start(620000, "b")
        second.down(650000, 0, "b", 1013)
        self.flush()
        report = analyze(self.root)
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["reason"], "recording_gap")
        self.assertEqual(report["gap_ms"]["recording_gap"], 600000)
        self.assertEqual(report["uptime_ms"], {"0": 50000, "1": 15000})
        self.assertEqual(report["closes_1013_per_connection_hour"], HOUR / 65000)

    def test_next_hour_and_archive(self):
        self.start(HOUR - 30000, "a")
        self.start(HOUR + 40000, "b")
        self.flush()
        for archived in (False, True):
            if archived:
                archive_old(self.root, 2 * HOUR, 0)
                index = gap_path(segment(self.root / "archive", HOUR))
                self.assertEqual(json.loads(index.read_bytes())["gaps"], [])
            self.assertEqual(self.reader.at("1", HOUR - 1)["state"], "unavailable")
            self.assert_gap(HOUR, HOUR + 39999)
            self.assertEqual(self.reader.at("1", HOUR + 40010)["hash"], "b")
            self.assertEqual(analyze(self.root)["gap_ms"], {"recording_gap": 50000})

    def test_fast_restarts(self):
        self.start(0, "a").checkpoint(20000)
        self.start(20100, "b").checkpoint(40100)
        self.start(40200, "c")
        self.flush()
        self.assert_gap(20001, 40199)
        self.assertEqual(self.reader.at("1", 20110)["hash"], "b")
        self.assertEqual(analyze(self.root)["gap_ms"], {"recording_gap": 200})

    def test_reused_slot_with_different_subscriptions(self):
        self.start(0, "a")
        new = Tape(self.cfg, self.rows)
        new.up(20100, 0, "b", ["2"])
        new.tick(21000)
        self.flush()
        self.assert_gap(20001, 21000)

    def test_reassigned_asset(self):
        self.start(0, "a").checkpoint(20000)
        self.start(20100, "b", slot=1)
        self.flush()
        self.assert_gap(20099)
        report = analyze(self.root)
        self.assertEqual(report["gap_ms"], {"recording_gap": 100})
        self.assertEqual(report["uptime_ms"], {"0": 20000, "1": 20000})

    def old_session(self, end):
        tape = Tape(self.cfg, self.rows)
        tape.up(end - 10000, 0, "a", ["1", "2"])
        for asset in ("1", "2"):
            tape.frame(end - 9000, 0, "a", json.dumps(snapshot(asset, hash="a")))
        tape.checkpoint(end)
        return tape

    def discover(self, t, assets):
        new = Tape(self.cfg, self.rows)
        new.tick(t)
        new.tick(t + 200)
        for i, asset in enumerate(assets):
            new.track(t + 250 + i, asset, {"market": "demo-market"})
        new.up(t + 300, 0, "b", assets)
        new.frame(t + 310, 0, "b", json.dumps(snapshot(assets[-1], hash="b")))
        new.tick(t + 500)

    def check_legacy(self, end, delay, assets):
        self.old_session(end)
        t = end + delay
        self.discover(t, assets)
        self.flush()
        proof = t + (250 + assets.index("1") if "1" in assets else 300)
        for archived in (False, True):
            if archived:
                archive_old(self.root, 2 * HOUR, 0)
            with self.subTest(archived=archived):
                reader = Recording(self.root)
                self.assertEqual(self.reader.at("1", end).get("hash"), "a")
                self.assert_gap(end + 1, t - 1, t, t + 249)
                for when in (end + 1, t + 200, t + 500):
                    answer = reader.get("book_at", {"asset": "2", "t": when})
                    self.assertEqual(answer.get("reason"), "recording_gap", answer)
                self.assert_gap(t + 299, t + 309)
                self.assertEqual(self.reader.at(assets[-1], t + 310).get("hash"), "b")
                report = analyze(self.root)
                self.assertEqual(report["status"], "incomplete")
                self.assertEqual(report["gap_ms"], {"recording_gap": proof - end})
                self.assertEqual(report["uptime_ms"], {"0": 10200})

    def test_legacy_ticks(self):
        self.check_legacy(20000, 1600, ["1"])

    def test_legacy_slow_discovery(self):
        self.check_legacy(20000, 25000, ["3", "4", "1"])

    def test_legacy_new_assets(self):
        self.check_legacy(20000, 1600, ["3", "4", "5"])

    def test_legacy_next_hour(self):
        self.check_legacy(HOUR - 1830, 1600, ["1"])

    def test_metadata_before_track(self):
        for tick in (False, True):
            with self.subTest(tick=tick):
                root = self.root / str(tick)
                self.old_session(HOUR - 1000)
                new = Tape(self.cfg, self.rows)
                new.track(HOUR - 10, "3")
                if tick:
                    new.tick(HOUR)
                new.track(HOUR + 1, "3", {"market": "demo"})
                new.track(HOUR + 2, "1")
                new.up(HOUR + 10, 0, "b", ["1"])
                new.frame(HOUR + 20, 0, "b", json.dumps(snapshot(hash="b")))
                Recorder(root, self.cfg, free=lambda _: 10**12).flush(self.rows)
                self.rows.clear()
                reader = Replay(root)
                self.assertEqual(reader.at("1", HOUR + 5).get("reason"), "recording_gap")
                self.assertEqual(reader.at("1", HOUR + 20).get("hash"), "b")

    def test_legacy_slot_next_hour(self):
        self.check_legacy(HOUR - 1830, 1600, ["3"])

    def test_next_hour_before_online(self):
        end = HOUR - 1830
        self.old_session(end)
        new = Tape(self.cfg, self.rows)
        new.tick(HOUR - 230)
        new.tick(HOUR - 30)
        new.track(HOUR + 20, "1")
        self.flush()
        self.assert_gap(end + 1)
        archive_old(self.root, 2 * HOUR, 0)
        self.assert_gap(end + 1)

    def before_slot_reuse(self):
        end = HOUR - 1830
        self.old_session(end)
        new = Tape(self.cfg, self.rows)
        new.tick(HOUR - 230)
        new.tick(HOUR - 30)
        new.track(HOUR + 20, "3")
        self.flush()
        new.up(HOUR + 70, 0, "b", ["3"])
        return end + 1

    def test_late_proof(self):
        when = self.before_slot_reuse()
        self.assertEqual(self.reader.at("1", when).get("hash"), "a")
        self.flush()
        self.assert_gap(when)

    def test_proof_during_following_scan(self):
        when = self.before_slot_reuse()
        following = segment(self.root, HOUR)

        def growing(path, **kwargs):
            yield from read(path, **kwargs)
            if path == following and self.rows:
                self.flush()

        with patch.object(replay, "read", growing):
            # The proof arrives after the scanned prefix of the following hour.
            self.assertEqual(self.reader.at("1", when).get("hash"), "a")
        self.assert_gap(when)

    def test_ambiguous_tail(self):
        tape = self.old_session(20000)
        tape.tick(20200)
        tape.frame(20300, 0, "a", json.dumps(snapshot(hash="confirmed")))
        tape.tick(20400)
        self.discover(22000, ["1"])
        self.flush()
        self.assertEqual(self.reader.at("1", 20300).get("hash"), "confirmed")
        self.assert_gap(20301, 20400, 22250)
        self.assertEqual(analyze(self.root)["gap_ms"], {"recording_gap": 1950})

    def test_archive_full_read_first(self):
        end = HOUR - 1830
        self.old_session(end)
        self.discover(HOUR - 230, ["3"])
        self.flush()
        archive_old(self.root, 2 * HOUR, 0)
        self.assertEqual(Replay(self.root).at("3", HOUR + 80).get("hash"), "b")
        self.assert_gap(end + 1, end + 2)

    def test_healthy_move(self):
        end = HOUR - 1830
        tape = self.old_session(end)
        tape.up(end + 100, 1, "b", ["3"])
        tape.tick(HOUR - 230)
        tape.move(HOUR + 100, "1", {"kind": "retire"})
        tape.subscribe(HOUR + 200, 1, "b", ["1"])
        tape.frame(HOUR + 250, 1, "b", json.dumps(snapshot(hash="b")))
        tape.checkpoint(HOUR + 300)
        self.flush()
        self.assertEqual(self.reader.at("1", end + 101).get("hash"), "a")
        self.assertEqual(self.reader.at("1", HOUR + 250).get("hash"), "b")
        self.assertEqual(analyze(self.root)["gap_ms"], {})

    def test_clean_stop(self):
        tape = self.old_session(20000)
        tape.tick(20500)
        tape.down(21000, 0, "a")
        self.discover(21600, ["1"])
        self.flush()
        self.assertEqual(self.reader.at("1", 20499).get("hash"), "a")
        self.assertEqual(self.reader.at("1", 21500)["state"], "stale_conn")
        self.assertEqual(analyze(self.root)["gap_ms"], {"disconnect": 900})

    def test_start_before_discovery(self):
        self.start(0, "a")
        new = Tape(self.cfg, self.rows)
        new.write(20200, "start")
        new.tick(20400)
        self.flush()
        self.assertEqual(self.reader.at("1", 20000).get("hash"), "a")
        self.assert_gap(20001, 20399)
        self.assertEqual(analyze(self.root)["gap_ms"], {"recording_gap": 200})

    def check_dropped_start(self, reason, *, recovery=24000, prior_pause=None, end=20000):
        old = self.old_session(end)
        self.flush()
        if prior_pause:
            self.writer.free = lambda _: 0
            old.tick(end + 50)
            self.writer.flush(self.rows)
            self.rows.clear()
            if prior_pause == "recovered":
                self.writer.free = lambda _: 10**12
                old.tick(end + 100)
                self.flush()
                end += 100

        restart = end + 500
        self.writer.close()
        self.writer = Recorder(self.root, self.cfg, free=lambda _: 10**12)
        self.addCleanup(self.writer.close)
        new = Tape(self.cfg, self.rows)
        marker = new.write(restart, "start")
        new.tick(restart)
        if reason == "disk_floor":
            self.writer.free = lambda _: 0
            self.writer.flush(self.rows)
        else:
            with patch.object(recorder, "append", side_effect=OSError("synthetic")):
                self.writer.flush(self.rows)
        self.rows.clear()
        self.assertEqual(self.writer.paused["reason"], reason)

        self.writer.free = lambda _: 10**12
        new.up(recovery, 0, "b", ["1"])
        new.frame(recovery + 10, 0, "b", json.dumps(snapshot(hash="b")))
        new.checkpoint(recovery + 11)
        self.flush()

        self.assert_gap(end + 1, restart - 1)
        self.assertEqual(self.reader.at("1", recovery + 11).get("hash"), "b")
        report = analyze(self.root)
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["reason"], "recording_gap")
        self.assertEqual(report["gap_ms"]["recording_gap"], restart - end)
        self.assertEqual(
            report["gap_ms"][reason],
            recovery - restart + (50 if prior_pause == "recovered" else 0),
        )

        hours = sorted({end // HOUR, restart // HOUR, recovery // HOUR})
        rows = [r for hour in hours for r in read(segment(self.root, hour * HOUR))]
        self.assertEqual([r for r in rows if r["type"] == "start"], [marker])
        loss, online = rows[rows.index(marker) + 1 :][:2]
        self.assertEqual((loss["type"], loss["reason"], loss["dropped"]), ("gap", reason, 1))
        self.assertEqual((online["type"], online["session"]), ("online", "b"))

    def test_disk_floor_drops_first_batch(self):
        self.check_dropped_start("disk_floor")

    def test_write_error_drops_first_batch(self):
        self.check_dropped_start("write_error")

    def test_disk_full_before_stop_and_after_restart(self):
        self.check_dropped_start("disk_floor", prior_pause="ongoing")

    def test_restart_after_recovered_disk_pause(self):
        self.check_dropped_start("disk_floor", prior_pause="recovered")

    def test_write_resumes_hours_after_start(self):
        self.check_dropped_start("disk_floor", recovery=3 * HOUR + 100)

    def test_start_in_following_hour(self):
        self.check_dropped_start("disk_floor", end=HOUR - 300, recovery=3 * HOUR + 100)
        archive_old(self.root, 4 * HOUR, 0)
        self.assert_gap(HOUR - 299, HOUR - 1)

    def test_start_after_watermark_in_following_hour(self):
        self.old_session(HOUR - 300).tick(HOUR + 100)
        Tape(self.cfg, self.rows).write(HOUR + 200, "start")
        self.flush()
        self.assertEqual(self.reader.at("1", HOUR - 1).get("reason"), "beyond_recording")
        self.assert_gap(HOUR + 101)

    def test_in_process_disk_pause(self):
        Tape(self.cfg, self.rows).write(0, "start")
        tape = self.start(0, "a")
        self.flush()
        self.writer.free = lambda _: 0
        tape.tick(20200)
        self.writer.flush(self.rows)
        self.rows.clear()
        self.writer.free = lambda _: 10**12
        tape.tick(60000)
        tape.tick(60005)
        tape.checkpoint(60010)
        self.flush()

        self.assertEqual(self.reader.at("1", 20000).get("hash"), "a")
        self.assertEqual(self.reader.at("1", 25000).get("reason"), "disk_floor")
        self.assertEqual(self.reader.at("1", 60005).get("reason"), "disk_floor")
        self.assertEqual(self.reader.at("1", 60010).get("hash"), "a")
        rows = list(read(segment(self.root, 0)))
        self.assertEqual([r["t"] for r in rows if r["type"] == "start"], [0])
        report = analyze(self.root)
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["gap_ms"], {"disk_floor": 39800})
        self.assertEqual(report["uptime_ms"], {"0": 60010})

    def check_interrupted_book(self, frame, state):
        tape = self.start(0, "a")
        tape.frame(21000, 0, "a", json.dumps(frame))
        tape.tick(21500)
        new = Tape(self.cfg, self.rows)
        new.write(24000, "start")
        new.up(25000, 0, "b", ["1"])
        new.frame(25010, 0, "b", json.dumps(snapshot(hash="b")))
        self.flush()

        self.assertEqual(self.reader.at("1", 21500)["state"], state)
        self.assert_gap(21501, 24000, 24999)
        self.assertEqual(self.reader.at("1", 25010)["hash"], "b")

    def test_pending_during_recording_gap(self):
        self.check_interrupted_book(LAST_TRADE, "pending")

    def test_dirty_during_recording_gap(self):
        self.check_interrupted_book(change(price=0.7), "dirty")

    def test_pending_and_dirty_without_interruption(self):
        tape = self.start(0, "a")
        tape.frame(21000, 0, "a", json.dumps(LAST_TRADE))
        tape.frame(22000, 0, "a", json.dumps(change(price=0.7)))
        self.flush()

        self.assertEqual(self.reader.at("1", 21500)["state"], "pending")
        answer = self.reader.at("1", 22000)
        self.assertEqual(answer["state"], "dirty")
        self.assertEqual(answer["reasons"], ["crossed"])

    def test_start_marker(self):
        with (
            patch.object(app, "guard"),
            patch.object(app, "Server"),
            patch.object(app, "Recorder", return_value=self.writer),
            patch.object(self.writer, "start", side_effect=InterruptedError),
            self.assertRaises(InterruptedError),
        ):
            asyncio.run(app.serve(self.cfg, self.root))
        self.assertEqual(self.writer.queue.qsize(), 1)
        self.assertEqual(self.writer.queue.get_nowait()[0]["type"], "start")

    def test_silence_boundary(self):
        tape = self.start(0, "a")
        tape.tick(50000)
        tape.tick(80001)
        self.flush()
        self.assertEqual(self.reader.at("1", 49999)["hash"], "a")
        self.assert_gap(50001, 80001)
        self.assertEqual(analyze(self.root)["gap_ms"], {"recording_gap": 30001})

    def test_initial_watermarks(self):
        self.start(0, "a")
        new = Tape(self.cfg, self.rows)
        new.tick(620000)
        new.tick(620200)
        self.start(621000, "b", slot=1)
        self.flush()
        self.assert_gap(20001, 620000, 620500)
        self.assertEqual(analyze(self.root)["gap_ms"], {"recording_gap": 600000})

    def test_quiet_shards_and_reconnect(self):
        tape = self.start(0, "a")
        tape.up(21000, 1, "b", ["2"])
        tape.down(22000, 1, "b")
        tape.up(23000, 1, "c", ["2"])
        for t in range(23200, 120001, 200):
            tape.tick(t)
            if t % 10000 == 0:
                tape.checkpoint(t)
        # One late disk batch retains all the original receive stamps.
        self.flush()
        archive_old(self.root, HOUR, 0)
        self.assertEqual(self.reader.at("1", 89999)["hash"], "a")
        report = analyze(self.root)
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["gap_ms"], {"disconnect": 1000})
        self.assertEqual(report["uptime_ms"], {"0": 120000, "1": 98000})

    def test_known_losses(self):
        tape = self.start(0, "a")
        for t, reason in [(21000, "disk_floor"), (92000, "recorder_overflow")]:
            self.rows.append(gap(t, t + 60000, 50, reason))
            tape.checkpoint(t + 60001)
            tape.tick(t + 70000)
            self.flush()
            self.assertEqual(self.reader.at("1", t + 50000).get("reason"), reason)
            self.assertEqual(self.reader.at("1", t + 60002)["hash"], "a")
        report = analyze(self.root)
        self.assertEqual(report["gap_ms"], {"disk_floor": 60000, "recorder_overflow": 60000})

    def test_restart_after_loss(self):
        for reason in ("disk_floor", "recorder_overflow", "write_error"):
            for stop in ("forced", "clean", "none"):
                with self.subTest(reason=reason, stop=stop):
                    root = self.root / reason / stop
                    tape = Tape(self.cfg, self.rows)
                    tape.up(0, 0, "a", ["1"])
                    tape.frame(10, 0, "a", json.dumps(snapshot()))
                    tape.checkpoint(20000)
                    self.rows.append(gap(20000, 21000, 5, reason))
                    tape.tick(25000)
                    expected = {reason: 1000}
                    if stop == "none":
                        tape.checkpoint(30000)
                        tape.tick(45000)
                    else:
                        if stop == "clean":
                            tape.down(25000, 0, "a")
                            expected["disconnect"] = 20000
                        else:
                            expected["recording_gap"] = 20000
                        tape.write(45000, "start")
                        self.start(45000, "b")
                    Recorder(root, self.cfg, free=lambda _: 10**12).flush(self.rows)
                    self.rows.clear()
                    report = analyze(root)
                    self.assertEqual(report["gap_ms"], expected)
                    self.assertEqual(report["uptime_ms"], {"0": 45000})
                    if stop == "forced":
                        self.assertEqual(report["status"], "incomplete")
                        self.assertEqual(report["reason"], "recording_gap")
                        self.assertEqual(Replay(root).at("1", 40000)["state"], "unavailable")
                    elif reason == "write_error":
                        self.assertEqual(report["status"], "incomplete")
                        self.assertEqual(report["reason"], "write_error")
                    else:
                        self.assertEqual(report["status"], "complete")
