"""A recording that grows, moves or changes while a reader has it open."""

import gzip
import json
import os
import random
import tempfile
import threading
import time
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import Context
from pathlib import Path
from unittest.mock import patch

from polywitness.http import request_deadline
from polywitness.tape import client, recorder, replay
from polywitness.tape.client import Recording
from polywitness.tape.recorder import FORMAT_VERSION, HOUR, append, encode, segment

ROUTES = ("health", "markets", "resolved", "trades", "states")


def mark(t):
    return dict(v=FORMAT_VERSION, t=t, type="watermark")


def event(t, asset="1", kind="last_trade_price", state="ok", previous="ok", **values):
    body = dict(kind=kind, asset_id=asset, **values)
    return dict(
        v=FORMAT_VERSION,
        t=t,
        type="event",
        asset=asset,
        event=body,
        session="a",
        bba=None,
        state=state,
        previous=previous,
    )


class Follow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "recording"
        # Look again on every request, unless a test asks for the pause.
        for name, value in (("REFRESH_SECONDS", 0), ("REFRESH_SHARE", 0)):
            self.enterContext(patch.object(client, name, value))
        self.reads = []
        original = recorder.read

        def read(path, *args, **options):
            rows = 0
            self.reads.append([path.relative_to(self.root).parts[0], rows])
            here = self.reads[-1]
            for row in original(path, *args, **options):
                here[1] += 1
                yield row

        self.enterContext(patch.object(recorder, "read", read))
        self.source = Recording(self.root)
        # A refresh can still have a file open.
        self.addCleanup(self.settle)

    def answers(self, source):
        found = {}
        for route in ROUTES:
            found[route] = source.get(route)
        del found["health"]["replay_index"]
        return found

    def same(self):
        """The followed recording answers like one opened now."""
        followed = self.answers(self.source)
        self.assertEqual(followed, self.answers(Recording(self.root)))
        return followed

    def rows_read(self, action):
        self.reads.clear()
        action()
        return sum(rows for _, rows in self.reads)

    def last(self):
        return self.source.get("health")["last_ms"]

    def settle(self):
        for _ in range(1000):
            if self.source.loading is None:
                return
            time.sleep(0.005)
        self.fail("the refresh did not finish")

    def test_growth(self):
        path = segment(self.root, 0)
        append(path, [mark(t) for t in range(100)])
        self.assertEqual(self.last(), 99)
        with patch.object(replay, "prefix_digest") as proof:
            self.assertEqual(self.rows_read(self.last), 0)
            self.assertFalse(proof.called, "an unchanged file was read")
        append(path, [mark(100), event(101, price=0.5)])
        self.assertEqual(self.rows_read(self.last), 2)
        self.assertEqual(self.last(), 101)
        # The end of one hour and the beginning of the next, in one look.
        append(path, [mark(102)])
        append(segment(self.root, HOUR), [mark(HOUR)])
        append(segment(self.root, 2 * HOUR), [mark(2 * HOUR)])
        self.assertEqual(self.rows_read(self.last), 3)
        append(segment(self.root, 2 * HOUR), [mark(2 * HOUR + 1)])
        self.assertEqual(self.rows_read(self.last), 1)
        self.assertEqual(self.same()["health"]["last_ms"], 2 * HOUR + 1)

    def test_copied_file_continues(self):
        # The same rows in another file, with one more.
        path = segment(self.root, 0)
        append(path, [mark(1), mark(2)])
        self.last()
        new = path.with_name("new")
        new.write_bytes(path.read_bytes() + gzip.compress(encode(mark(3))))
        new.replace(path)
        self.assertEqual(self.rows_read(self.last), 1)
        self.assertEqual(self.same()["health"]["last_ms"], 3)

    def test_plain_file(self):
        path = segment(self.root, 0, False)
        append(path, [mark(1), mark(2)])
        self.assertEqual(self.last(), 2)
        with path.open("ab") as f:
            f.write(encode(mark(3)) + encode(mark(4))[:-5])
        original = client.stamp
        # The writer finishes the line after the reader noted the size.
        noted = []

        def growing(name, *args):
            answer = original(name, *args)
            if not noted:
                noted.append(answer)
                with path.open("ab") as f:
                    f.write(encode(mark(4))[-5:])
            return answer

        with patch.object(client, "stamp", growing):
            self.assertEqual(self.last(), 3)
        self.assertEqual(self.rows_read(self.last), 1)
        self.assertEqual(self.last(), 4)

    def test_latest_book_follows(self):
        from polywitness.config import load
        from polywitness.tape.core import Tape

        from .helpers import Capture, change, snapshot

        rows = Capture()
        tape = Tape(load(env={})["tape"], rows)
        tape.up(0, 0, "a", ["1"])
        tape.frame(1, 0, "a", json.dumps(snapshot()))
        tape.checkpoint(2)
        tape.tick(3)
        path = segment(self.root, 0)
        append(path, rows)
        before = self.source.get("book", {"asset": "1"})
        count = len(rows)
        tape.frame(4, 0, "a", json.dumps(change(size=77)))
        tape.tick(300)
        append(path, list(rows)[count:])
        after = self.source.get("book", {"asset": "1"})
        self.assertEqual((before["t"], before["state"]), (3, "ok"))
        self.assertEqual((after["t"], after["state"]), (300, "ok"))
        self.assertNotEqual(before["bids"], after["bids"])

    def test_range_out_of_order(self):
        append(segment(self.root, 0), [mark(50), mark(10), mark(40)])
        append(segment(self.root, HOUR), [mark(HOUR + 9), mark(HOUR + 3)])
        health = self.source.get("health")
        self.assertEqual((health["first_ms"], health["last_ms"]), (10, HOUR + 9))
        append(segment(self.root, HOUR), [mark(HOUR + 5)])
        self.assertEqual(self.last(), HOUR + 9)
        append(segment(self.root, HOUR), [mark(5)])
        health = self.source.get("health")
        self.assertEqual((health["first_ms"], health["last_ms"]), (5, HOUR + 9))
        self.same()

    def test_archive_move_reads_nothing(self):
        def read_and_wait():
            # A full reread can return the cached answer before counting rows.
            self.last()
            self.settle()

        for hour in range(3):
            append(segment(self.root, hour * HOUR), [mark(hour * HOUR)])
        read_and_wait()
        for hour in (0, 1):
            path = segment(self.root, hour * HOUR)
            target = self.root / "archive" / path.relative_to(self.root)
            target.parent.mkdir(parents=True)
            path.replace(target)
        self.assertEqual(self.rows_read(read_and_wait), 0)
        append(segment(self.root, 2 * HOUR), [mark(2 * HOUR + 1)])
        self.assertEqual(self.rows_read(read_and_wait), 1)
        self.same()

    def test_move_during_listing(self):
        path = segment(self.root, 0)
        append(path, [event(1, price=0.5)])
        append(segment(self.root, HOUR), [mark(HOUR)])
        target = self.root / "archive" / path.relative_to(self.root)
        target.parent.mkdir(parents=True)
        original = recorder.segments
        for both in (True, False):
            with self.subTest(both=both):

                def moving(root):
                    found = original(root)
                    if path.exists():
                        path.replace(target)
                    return (
                        sorted([*found, target], key=lambda p: p.parts[-5:]) if both else found
                    )

                source = Recording(self.root)
                with patch.object(recorder, "segments", moving):
                    try:
                        trades = source.get("trades")
                    except FileNotFoundError:
                        self.fail("a move stopped the read")
                    self.assertEqual(len(trades), 1)
                target.replace(path)

    def test_move_before_reading(self):
        path = segment(self.root, 0)
        append(path, [event(1, price=0.5)])
        append(segment(self.root, HOUR), [mark(HOUR)])
        target = self.root / "archive" / path.relative_to(self.root)
        original = client.listing

        def moving(root):
            found = original(root)
            target.parent.mkdir(parents=True)
            path.replace(target)
            return found

        with patch.object(client, "listing", moving):
            try:
                trades = self.source.get("trades")
            except OSError as exc:
                self.fail(f"a move stopped the read: {exc}")
        self.assertEqual(len(trades), 1)
        self.assertEqual(self.rows_read(self.last), 0)

    def test_changed_files_are_read_again(self):
        first, second = segment(self.root, 0), segment(self.root, HOUR)

        def late_row():
            append(first, [event(3, price=0.1)])

        def older_hour():
            append(segment(self.root / "archive", -HOUR), [mark(-HOUR)])

        def rewritten():
            data = gzip.compress(encode(mark(HOUR + 3)))
            with second.open("r+b") as f:
                f.write(data * 9)
                f.truncate()

        def shorter():
            with second.open("r+b") as f:
                f.truncate(kept)

        def removed():
            first.unlink()

        for change in (late_row, older_hour, rewritten, shorter, removed):
            with self.subTest(change=change.__name__):
                self.source = Recording(self.root)
                append(first, [mark(1), event(2, price=0.5)])
                append(second, [mark(HOUR)])
                kept = second.stat().st_size
                append(second, [mark(HOUR + 1)])
                self.last()
                before = self.source.catalogue
                change()
                # The saved rows answer at once. The new ones follow.
                self.last()
                end = time.monotonic() + 5
                while self.source.catalogue is before and time.monotonic() < end:
                    time.sleep(0.005)
                self.assertIsNot(self.source.catalogue, before)
                self.same()
                for path, _ in client.listing(self.root):
                    path.unlink()

    def test_damage(self):
        path = segment(self.root, 0)
        append(path, [mark(1)])
        self.assertEqual(self.last(), 1)
        whole = path.read_bytes()
        torn = gzip.compress(encode(mark(2)))
        for damage, expected in (
            (torn[:-4], "invalid_recording"),
            (b"not a gzip member", "invalid_recording"),
            (gzip.compress(b'{"v":1,"t":2}\n'), "format_version"),
        ):
            with path.open("ab") as f:
                f.write(damage)
            for source in (self.source, self.source, Recording(self.root)):
                failure = None
                try:
                    source.get("health")
                except recorder.InvalidRecording as exc:
                    failure = exc.reason
                self.assertEqual(failure, expected)
            self.reads.clear()
            with self.assertRaises(recorder.InvalidRecording):
                self.source.get("health")
            self.assertFalse(self.reads, "unchanged damage was read again")
            # A repair cuts the torn end and appends. Earlier rows are kept.
            with path.open("r+b") as f:
                f.truncate(len(whole))
            append(path, [mark(9)])
            self.assertEqual(self.rows_read(self.last), 1)
            whole = path.read_bytes()
        self.same()

    def test_repair_marker(self):
        # A pending repair does not hide damage or stop the reader.
        path = segment(self.root, 0)
        append(path, [mark(1)])
        (path.parent / ".repair-pending.json").write_bytes(b"{}")
        self.assertEqual(self.last(), 1)
        with path.open("ab") as f:
            f.write(gzip.compress(b"broken\n"))
        with self.assertRaisesRegex(recorder.InvalidRecording, "invalid_recording"):
            self.last()

    def failure(self, source):
        try:
            source.get("health")
        except recorder.InvalidRecording as exc:
            return exc.reason

    def test_torn_end_changed_during_read(self):
        path = segment(self.root, 0)
        append(path, [mark(1)])
        self.last()
        append(path, [mark(2)])
        with path.open("ab") as f:
            f.write(gzip.compress(encode(mark(3)))[:-5])
        original = replay.Sealed.open

        def opening(source):
            # A repair is announced and stops before it cuts the file.
            (path.parent / ".repair-pending.json").write_bytes(b"{}")
            return original(source)

        with patch.object(replay.Sealed, "open", opening):
            self.failure(self.source)
        self.assertEqual(self.failure(self.source), "invalid_recording")

    def test_unreadable_marker(self):
        path = segment(self.root, 0)
        append(path, [mark(1)])
        self.last()
        marker = path.parent / ".repair-pending.json"
        marker.write_bytes(b" " * 5000)
        append(path, [mark(2)])
        self.assertEqual(self.failure(self.source), "invalid_recording")
        self.settle()
        with patch.object(Recording, "index") as look:
            self.assertEqual(self.failure(self.source), "invalid_recording")
            self.settle()
            self.assertFalse(look.called, "an unchanged marker was read again")
        self.assertEqual(self.failure(Recording(self.root)), "invalid_recording")
        marker.unlink()
        self.assertEqual(self.last(), 2)

    def test_earlier_damage_is_reported_first(self):
        first, second = segment(self.root, 0), segment(self.root, HOUR)
        append(first, [mark(1)])
        append(second, [mark(HOUR)])
        self.last()
        with second.open("ab") as f:
            f.write(b"not a gzip member")
        self.assertEqual(self.failure(self.source), "invalid_recording")
        with first.open("ab") as f:
            f.write(gzip.compress(b'{"v":1,"t":2}\n'))
        # The last answer is given while everything is read again.
        self.assertEqual(self.failure(self.source), "invalid_recording")
        self.settle()
        self.assertEqual(self.failure(self.source), "format_version")
        self.settle()
        self.reads.clear()
        self.assertEqual(self.failure(self.source), "format_version")
        self.settle()
        self.assertFalse(self.reads, "unchanged damage was read again")

    def test_refresh_ends_with_the_wait(self):
        path = segment(self.root, 0)
        append(path, [mark(1)])
        self.last()
        append(path, [mark(2)])

        class Late(Future):
            def result(self, timeout=None):
                answer = super().result()
                if timeout is not None:
                    raise TimeoutError
                return answer

        with patch.object(client, "Future", Late):
            try:
                answer, _ = self.request(5)()
            except TimeoutError:
                self.fail("a finished refresh was reported as a timeout")
        self.assertEqual(answer, 2)

    def test_damage_stays_during_a_slow_read(self):
        path = segment(self.root, 0)
        append(path, [mark(1)])
        self.last()
        size = path.stat().st_size
        with path.open("ab") as f:
            f.write(b"not a gzip member")
        self.assertEqual(self.failure(self.source), "invalid_recording")
        with path.open("r+b") as f:
            f.truncate(size)
        append(path, [mark(2)])
        entered, release = self.slow()
        with patch.object(client, "PATIENCE", 0.1):
            with self.assertRaises(recorder.InvalidRecording):
                self.request(5)()
        release.set()
        self.settle()
        self.assertEqual(self.last(), 2)

    def test_busy_file_keeps_saved_rows(self):
        path = segment(self.root, 0)
        append(path, [mark(1)])
        self.last()
        append(path, [mark(2)])
        for error in (PermissionError("open"), replay.SegmentMoved(path), OSError("stream")):
            with (
                self.subTest(error=error),
                patch.object(replay.Sealed, "open", side_effect=error),
            ):
                try:
                    self.assertEqual(self.last(), 1)
                except Exception as exc:
                    self.fail(f"the saved rows were withheld: {exc!r}")
        self.assertEqual(self.last(), 2)

    def test_changed_during_first_read(self):
        append(segment(self.root, 0), [mark(1)])
        moved = replay.SegmentMoved("hour")
        with patch.object(replay.Sealed, "open", side_effect=moved):
            with self.assertRaisesRegex(OSError, "changed while it was read"):
                self.last()
        self.assertEqual(self.last(), 1)

    def test_emptied_folder(self):
        path = segment(self.root, 0)
        append(path, [mark(1)])
        self.last()
        path.unlink()
        for _ in range(100):
            try:
                self.last()
            except ValueError as exc:
                self.assertEqual(str(exc), "empty recording")
                break
            time.sleep(0.01)
        else:
            self.fail("the deleted rows are still served")
        append(path, [mark(7)])
        self.assertEqual(self.last(), 7)

    def slow(self):
        """Hold each read of a file until released."""
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = Recording._read

        def read(*args):
            entered.set()
            release.wait(10)
            return original(*args)

        self.enterContext(patch.object(Recording, "_read", read))
        return entered, release

    def request(self, seconds):
        def ask():
            request_deadline.set(time.monotonic() + seconds)
            start = time.monotonic()
            return self.last(), time.monotonic() - start

        # Keep the deadline out of the pool's threads.
        return lambda: Context().run(ask)

    def test_patience(self):
        path = segment(self.root, 0)
        append(path, [mark(1)])
        self.last()
        append(path, [mark(2)])
        entered, release = self.slow()
        with patch.object(client, "PATIENCE", 0.2), ThreadPoolExecutor(2) as pool:
            try:
                answer, took = pool.submit(self.request(5)).result(2)
            except TimeoutError:
                release.set()
                self.fail("a dashboard request waited for a slow refresh")
            self.assertEqual(answer, 1)
            self.assertGreater(took, 0.1)
            # The wait is counted from the start of the refresh, not per request.
            answer, took = pool.submit(self.request(5)).result(4)
            self.assertEqual(answer, 1)
            self.assertLess(took, 0.1)
            # A caller without a deadline waits for the new rows.
            waiting = pool.submit(self.last)
            with self.assertRaises(TimeoutError):
                waiting.result(0.4)
            release.set()
            self.assertEqual(waiting.result(5), 2)

    def test_whole_read_does_not_hold_callers(self):
        path = segment(self.root, 0)
        append(path, [mark(1)])
        append(segment(self.root, HOUR), [mark(HOUR)])
        self.last()
        append(path, [mark(2)])
        append(segment(self.root, HOUR), [mark(HOUR + 1)])
        entered, release = self.slow()
        with ThreadPoolExecutor(1) as pool:
            waiting = pool.submit(self.last)
            try:
                self.assertEqual(waiting.result(3), HOUR)
            except TimeoutError:
                self.fail("a caller waited for the whole recording")
            finally:
                release.set()
        for _ in range(200):
            if self.last() == HOUR + 1:
                break
            time.sleep(0.01)
        self.assertEqual(self.same()["health"]["last_ms"], HOUR + 1)

    def test_one_reader(self):
        path = segment(self.root, 0)
        append(path, [mark(1)])
        self.last()
        append(path, [mark(2)])
        entered, release = self.slow()
        started = []
        original = Recording.index

        def index(source):
            started.append(1)
            return original(source)

        with patch.object(Recording, "index", index), ThreadPoolExecutor(4) as pool:
            waiting = [pool.submit(self.last) for _ in range(4)]
            self.assertTrue(entered.wait(5))
            time.sleep(0.1)
            self.assertEqual(len(started), 1)
            release.set()
            self.assertEqual({w.result(5) for w in waiting}, {2})

    def test_pause(self):
        path = segment(self.root, 0)
        append(path, [mark(1)])
        clock = 1000.0
        with (
            patch.object(client, "REFRESH_SECONDS", 2),
            patch.object(client, "REFRESH_SHARE", 4),
            patch.object(client.time, "monotonic", lambda: clock),
        ):
            self.assertEqual(self.last(), 1)
            append(path, [mark(2)])
            clock += 1.9
            self.assertEqual(self.last(), 1)
            clock += 0.2
            self.assertEqual(self.last(), 2)
            # A look that took 10 or 30 seconds, for new rows or for every row.
            append(segment(self.root, HOUR), [mark(HOUR)])
            clock += 1000
            self.last()
            original = Recording._read
            for hour, took, pause in ((HOUR, 10, 40), (HOUR, 30, 60), (0, 15, 60)):
                with self.subTest(hour=hour, took=took):

                    def read(*args):
                        nonlocal clock
                        clock += took
                        return original(*args)

                    clock += 1000
                    append(segment(self.root, hour), [mark(hour + 5)])
                    with patch.object(Recording, "_read", read):
                        self.last()
                        self.settle()
                    self.assertAlmostEqual(self.source.due - clock, pause)
            # Reading every row took 30 seconds. The next time is 120 seconds later.
            append(path, [event(6, price=0.5)])
            clock += 119
            self.last()
            self.settle()
            self.assertEqual(self.source.get("trades"), [])
            clock += 2
            self.last()
            self.settle()
            self.assertEqual(len(self.source.get("trades")), 1)

    def test_repair_is_seen_soon(self):
        path = segment(self.root, 0)
        append(path, [mark(1)])
        append(segment(self.root, HOUR), [mark(HOUR)])
        whole = path.read_bytes()
        clock = 1000.0
        original = Recording._read

        def read(*args):
            nonlocal clock
            clock += 10
            return original(*args)

        with (
            patch.object(client, "REFRESH_SECONDS", 2),
            patch.object(client, "REFRESH_SHARE", 4),
            patch.object(client.time, "monotonic", lambda: clock),
            patch.object(Recording, "_read", read),
        ):
            self.last()
            clock += 1000
            path.write_bytes(b"not a gzip member")
            self.failure(self.source)
            self.settle()
            self.assertEqual(self.failure(self.source), "invalid_recording")
            path.write_bytes(whole)
            self.failure(self.source)
            self.settle()
            self.assertIsNone(self.failure(self.source))

    def test_limits_across_parts(self):
        path = segment(self.root, 0)
        with patch.object(client, "TRADE_LIMIT", 5), patch.object(client, "STATE_LIMIT", 3):
            self.source = Recording(self.root)
            append(path, [event(t, price=0.5) for t in range(3)])
            self.assertFalse(self.same()["health"]["catalogue_truncated"])
            append(path, [event(t, price=0.5) for t in range(3, 5)])
            self.assertFalse(self.same()["health"]["catalogue_truncated"])
            append(path, [event(5, price=0.5)])
            answers = self.same()
            self.assertTrue(answers["health"]["catalogue_truncated"])
            self.assertEqual([r["t"] for r in answers["trades"]], [1, 2, 3, 4, 5])
            # More trades than fit, all in the second part.
            second = segment(self.root, HOUR)
            path.unlink()
            append(second, [mark(HOUR)])
            self.source = Recording(self.root)
            self.last()
            append(second, [event(HOUR + t, price=0.5) for t in range(6)])
            self.assertTrue(self.same()["health"]["catalogue_truncated"])
            path = second
            for state, previous in (("pending", "ok"), ("ok", "pending")) * 2:
                append(path, [event(6, kind="timer", state=state, previous=previous)])
                self.same()
            self.assertEqual(len(self.source.get("states")["1"]), 3)

    def test_resolution_order(self):
        path = segment(self.root, 0)
        for asset, kinds in (
            ("1", ("resolution_unknown", "market_resolved")),
            ("2", ("market_resolved", "resolution_unknown")),
        ):
            for kind in kinds:
                append(path, [event(1, asset, kind)])
                self.same()
        self.assertEqual(self.source.get("resolved"), ["1", "2"])

    def test_answers_are_copies(self):
        path = segment(self.root, 0)
        meta = {"title": "One"}
        append(path, [event(1, kind="metadata", meta=meta, state="pending"), event(2, price=1)])
        kept = {route: self.source.get(route) for route in ("markets", "states", "trades")}
        sizes = [len(kept["markets"]["assets"]), len(kept["states"]), len(kept["trades"])]
        append(path, [event(3, "2", kind="metadata", meta=meta, state="pending")])
        append(path, [event(4, "2", price=1)])
        self.assertEqual(len(self.same()["trades"]), 2)
        self.assertEqual(
            sizes, [len(kept["markets"]["assets"]), len(kept["states"]), len(kept["trades"])]
        )

    def test_random_growth(self):
        chance = random.Random(6)
        kinds = (
            "metadata",
            "market_resolved",
            "resolution_unknown",
            "last_trade_price",
            "timer",
        )

        def row(t):
            if chance.random() < 0.2:
                return mark(t)
            kind = chance.choice(kinds)
            state = chance.choice(("ok", "pending", "dirty"))
            values = dict(meta={"title": str(t)}) if kind == "metadata" else {}
            asset = str(chance.randrange(12))
            return event(t, asset, kind, state, chance.choice(("ok", "pending")), **values)

        with patch.object(client, "TRADE_LIMIT", 40), patch.object(client, "STATE_LIMIT", 6):
            self.source = Recording(self.root)
            t = 0
            moved = 0
            for step in range(40):
                for _ in range(chance.randrange(1, 4)):
                    t += chance.choice((1, 50, HOUR // 3))
                    append(
                        segment(self.root, t), [row(t) for _ in range(chance.randrange(1, 6))]
                    )
                if chance.random() < 0.3:
                    path = segment(self.root, moved * HOUR)
                    if path.exists() and (moved + 1) * HOUR < t - t % HOUR:
                        target = self.root / "archive" / path.relative_to(self.root)
                        target.parent.mkdir(parents=True)
                        os.replace(path, target)
                    moved += not path.exists()
                with self.subTest(step=step):
                    kept = self.source.catalogue
                    self.same()
                    # Nothing in this recording needs a second read.
                    self.assertTrue(kept is None or kept is self.source.catalogue)
