import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from polywitness.config import load
from polywitness.tape.api import API
from polywitness.tape.client import Recording
from polywitness.tape.core import Tape
from polywitness.tape.recorder import (
    FORMAT_VERSION,
    HOUR,
    append,
    archive_old,
    gap,
    gap_path,
    read,
    segment,
)
from polywitness.tape.replay import Replay

from .helpers import Capture, Clock, change, snapshot


class Playback(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rows = Capture()
        self.tape = Tape({**load()["tape"], "bba_grace_ms": 50}, self.rows, Clock(200))
        self.tape.up(0, 0, "a", ["1"])
        self.tape.frame(1, 0, "a", json.dumps(snapshot()))
        self.tape.frame(2, 0, "a", json.dumps(change(best_bid=0.5)))
        self.tape.checkpoint(3)
        self.tape.tick(52)
        self.tape.tick(200)
        self.path = segment(self.root, 0)
        self.replay = Replay(self.root)

    def test_equal(self):
        append(self.path, self.rows)
        archive_old(self.root, HOUR, 0)
        for t in range(150):
            self.assertEqual(self.replay.at("1", t), self.tape.at("1", t))
        self.assertEqual(len(self.replay.cache), 64)

    def test_overlap(self):
        append(
            self.path,
            [*self.rows, gap(40, 70, 4, "recorder_overflow"), gap(90, 110, 2, "disk_floor")],
        )
        self.assertEqual(self.replay.at("1", 45).get("reason"), "recorder_overflow")
        self.assertEqual(self.replay.at("1", 39)["state"], "ok")
        self.assertEqual(len(self.replay.cache), 1)
        append(self.path, [{**self.rows[5], "t": 80, "state": "dirty"}])
        self.assertEqual(self.replay.at("1", 99).get("reason"), "disk_floor")

    def test_missing(self):
        self.assertEqual(self.replay.at("1", 1).get("reason"), "missing_file")

    def test_price_scan(self):
        from polywitness.tape import recorder

        self.tape.clock.step(200)
        self.tape.frame(201, 0, "a", json.dumps(snapshot()))
        self.tape.up(201, 1, "b", ["2"])
        for t in range(202, 302):
            self.tape.frame(t, 0, "a", json.dumps(change(size=t)))
            self.tape.frame(t, 1, "b", json.dumps(change("2")))
        self.tape.checkpoint(302)
        self.tape.frame(303, 0, "a", json.dumps(change(size=303)))
        self.tape.tick(310)
        self.tape.down(311, 0, "a")
        self.tape.up(312, 0, "c", ["1"])
        self.tape.frame(313, 0, "c", json.dumps(snapshot()))
        for t in range(314, 390):
            self.tape.frame(t, 0, "c", json.dumps(change(size=t, best_bid=0.45)))
        self.tape.checkpoint(390)
        append(self.path, self.rows)
        for archived in (False, True):
            if archived:
                archive_old(self.root, HOUR, 0)
            for t in (210, 302, 306, 320, 390):
                with patch.object(recorder.json, "loads", wraps=json.loads) as decoded:
                    answer = Replay(self.root).at("1", t)
                self.assertEqual(answer, self.tape.at("1", t))
                self.assertLess(decoded.call_count, 50)

    def test_price_guard(self):
        from polywitness.tape.recorder import encode

        self.tape.frame(201, 0, "a", json.dumps(change()))
        price = self.rows.pop()
        line = encode(price)
        self.assertIn(b'"kind":"price_change"', line)
        path = segment(self.root, 0, False)
        append(path, self.rows)
        prefix = path.read_bytes()
        for bad, reason in (
            (line.replace(b'"size":2', b'"size":02'), "invalid_recording"),
            (line.replace(b'"size":2', b'"size":NaN'), "invalid_recording"),
            (line.replace(b'"kind":', b'"kind":{},'), "invalid_recording"),
            (encode(dict(price, session="other")), "session_mismatch"),
            (encode(dict(price, v=FORMAT_VERSION + 1)), "format_version"),
        ):
            with self.subTest(row=bad):
                path.write_bytes(prefix + bad + encode(dict(self.rows[5], t=202)))
                self.assertEqual(Replay(self.root).at("1", 202).get("reason"), reason)

    def test_price_deadline(self):
        from polywitness.tape import replay

        self.tape.frame(201, 0, "a", json.dumps(snapshot()))
        self.tape.frame(202, 0, "a", json.dumps(change()))
        self.tape.frame(203, 0, "a", json.dumps(change()))
        self.tape.frame(204, 0, "a", json.dumps(snapshot()))
        append(self.path, self.rows)
        apply = replay.apply_event
        reached = threading.Event()

        def slow_change(book, event, t):
            if t == 202:
                reached.set()
                time.sleep(0.35)
            return apply(book, event, t)

        with patch.object(replay, "apply_event", slow_change):
            answer = Replay(self.root, 0.2).at("1", 204)
        self.assertTrue(reached.is_set(), "replay did not reach the slow price change")
        self.assertEqual(answer.get("reason"), "recorder_deadline")

    def test_version(self):
        append(
            self.path, [*self.rows, {"v": FORMAT_VERSION + 1, "t": 201, "type": "watermark"}]
        )
        self.assertEqual(self.replay.at("1", 2).get("reason"), "format_version")

    def test_session(self):
        self.rows[3]["session"] = "other"
        append(self.path, self.rows)
        self.assertEqual(self.replay.at("1", 2).get("reason"), "session_mismatch")

    def test_deadline(self):
        append(self.path, self.rows)
        self.replay.timeout = 0.3
        import gzip

        with gzip.open(self.path, "ab", compresslevel=1) as f:
            f.write((b'{"v":%d,"t":201,"type":"watermark"}\n' % FORMAT_VERSION) * 350000)
        start = time.monotonic()
        self.assertEqual(self.replay.at("1", 2).get("reason"), "recorder_deadline")
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertFalse(self.replay.cache)
        self.replay.timeout = 0.02
        with self.replay.lock:
            self.assertEqual(self.replay.at("1", 2).get("reason"), "recorder_deadline")

    def test_checkpoint_state(self):
        self.rows[5]["state"] = "dirty"
        append(self.path, self.rows)
        self.assertEqual(self.replay.at("1", 4).get("reason"), "checkpoint_state")

    def test_hour_boundary(self):
        # Keep the recording continuous through the rollover.
        for t in range(20_000, HOUR, 20_000):
            self.tape.tick(t)
        append(self.path, self.rows)
        append(segment(self.root, HOUR), [dict(v=FORMAT_VERSION, type="watermark", t=HOUR + 5)])
        self.assertEqual(self.replay.at("1", HOUR)["state"], "dirty")
        self.assertEqual(self.replay.at("1", HOUR + 6).get("reason"), "beyond_recording")
        self.path.unlink()
        self.assertEqual(self.replay.at("1", HOUR).get("reason"), "aged_out")

    def test_future_checkpoint(self):
        append(self.path, self.rows[5:])
        self.assertEqual(self.replay.at("1", 1).get("reason"), "aged_out")

    def before_disconnect(self):
        self.tape.clock.t = HOUR + 1000
        self.tape.frame(HOUR - 30000, 0, "a", json.dumps(snapshot()))
        self.tape.checkpoint(HOUR - 25000)
        self.tape.tick(HOUR - 1)
        append(self.path, self.rows)
        self.rows.clear()
        self.tape.down(HOUR + 1000, 0, "a", since=HOUR - 20000)
        return HOUR - 5000

    def test_backdated_outage(self):
        t = self.before_disconnect()
        append(segment(self.root, HOUR), self.rows)
        expected = self.tape.at("1", t)
        self.assertEqual(expected["state"], "stale_conn")
        self.assertEqual(self.replay.at("1", t), expected)
        params = dict(asset="1", t=t)
        self.tape.clock.step(self.tape.ring.window)
        self.assertEqual(self.tape.at("1", t).get("reason"), "aged_out")
        self.assertEqual(API(self.tape, Replay(self.root)).get("book_at", params), expected)
        self.assertEqual(Recording(self.root).get("book_at", params), expected)

    def test_answer_before_stamps(self):
        from polywitness.tape.recorder import stamp

        t = self.before_disconnect()
        path = segment(self.root, HOUR)
        append(path, self.rows)
        first = self.replay.at("1", t)
        self.assertEqual(first["state"], "stale_conn")
        with (
            patch("polywitness.tape.replay.stamp", wraps=stamp) as stamps,
            patch("polywitness.tape.replay.read", wraps=read) as reads,
        ):
            self.assertEqual(self.replay.at("1", t), first)
            self.assertEqual(stamps.call_count, 0)
            reads.assert_not_called()
            path.unlink()
            self.assertEqual(self.replay.at("1", t)["state"], "ok")
            self.assertGreater(stamps.call_count, 0)
            append(path, self.rows)
            self.assertEqual(self.replay.at("1", t), first)

    def test_removed_between_stat_and_open(self):
        from polywitness.tape import replay

        t = self.before_disconnect()
        path = segment(self.root, HOUR)
        original = replay.change_time
        for recreate in (False, True):
            with self.subTest(recreate=recreate):
                path.unlink(missing_ok=True)
                append(path, self.rows)
                reader = Replay(self.root)
                self.assertEqual(reader.at("1", t)["state"], "stale_conn")

                def remove(file, info):
                    if file == path:
                        path.unlink()
                        if recreate:
                            append(path, [dict(v=FORMAT_VERSION, type="watermark", t=HOUR)])
                        raise FileNotFoundError
                    return original(file, info)

                with patch.object(replay, "change_time", remove):
                    self.assertEqual(reader.at("1", t)["state"], "ok")
                append(path, self.rows)
                self.assertEqual(reader.at("1", t)["state"], "stale_conn")

    def test_windows_metadata_error(self):
        import ctypes
        import sys
        from ctypes import wintypes
        from types import SimpleNamespace
        from unittest.mock import Mock

        from polywitness.tape import recorder

        append(self.path, self.rows)
        info = self.path.stat()
        kernel = Mock()
        query = kernel.GetFileInformationByHandleEx
        query.return_value = 0
        with (
            patch.object(recorder, "os", SimpleNamespace(name="nt")),
            patch.dict(sys.modules, msvcrt=Mock()),
            patch.object(ctypes, "WinDLL", create=True, return_value=kernel) as load,
            patch.object(ctypes, "windll", create=True, kernel32=kernel),
            patch.object(ctypes, "get_last_error", create=True, return_value=6),
            patch.object(ctypes, "WinError", create=True, return_value=OSError()) as error,
        ):
            sys.modules["msvcrt"].get_osfhandle.return_value = 123
            with self.assertRaises(OSError):
                recorder.change_time(self.path, info)
            error.assert_called_once_with(6)
            load.assert_called_once_with("kernel32", use_last_error=True)
            self.assertEqual(
                query.argtypes, (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
            )
            self.assertIs(query.restype, wintypes.BOOL)

    def test_current_anchor_ignores_prior_hour(self):
        from polywitness.tape.replay import locate

        append(self.path, self.rows)
        self.rows.clear()
        self.tape.checkpoint(HOUR)
        append(segment(self.root, HOUR), self.rows)
        with patch("polywitness.tape.replay.locate", wraps=locate) as locations:
            first = self.replay.at("1", HOUR)
            self.assertNotEqual(first["state"], "unavailable")
            self.path.unlink()
            self.assertEqual(self.replay.at("1", HOUR), first)
            self.assertNotIn(0, [call.args[1] for call in locations.call_args_list])

    def test_late_outage_invalidates_cache(self):
        t = self.before_disconnect()
        self.assertEqual(self.replay.at("1", t)["state"], "ok")
        path = segment(self.root, HOUR)
        append(path, [{**self.rows[0], "session": "other"}])
        self.assertEqual(self.replay.at("1", t)["state"], "ok")
        append(path, self.rows)
        self.assertEqual(self.replay.at("1", t)["state"], "stale_conn")

    def test_next_segment_version(self):
        t = self.before_disconnect()
        append(segment(self.root, HOUR), [{**self.rows[0], "v": FORMAT_VERSION + 1}])
        self.assertEqual(self.replay.at("1", t).get("reason"), "format_version")

    def test_malformed_following_hour(self):
        t = self.before_disconnect()
        path = segment(self.root, HOUR, False)
        path.parent.mkdir(parents=True)
        for suffix in (
            b'"event",BROKEN}',
            b'"event","asset":"1","event":{"kind":}}',
            b'"event","asset":"1","event":{"kind":"book"},"state":"bad\\q"}',
            b'"event","asset":"1","event":{"kind":"book"},"x":NaN}',
            b'"online","slot":01,"session":"a"}',
            b'"checkpoint","book":[1,]}',
            b'"watermark"} trailing',
        ):
            # Check both the opening scan and the ordinary fast path after it.
            for prefix in (b"", (b'{"v":%d,"t":3600000,"type":"start"}\n' % FORMAT_VERSION)):
                with self.subTest(prefix=prefix, suffix=suffix):
                    path.write_bytes(
                        prefix
                        + (b'{"v":%d,"t":3600100,"type":' % FORMAT_VERSION)
                        + suffix
                        + b"\n"
                    )
                    self.assertEqual(self.replay.at("1", t).get("reason"), "invalid_recording")

    def test_large_following_hour(self):
        import gzip

        t = self.before_disconnect()
        self.assertEqual(self.replay.at("1", t)["state"], "ok")
        path = segment(self.root, HOUR)
        path.parent.mkdir(parents=True)
        with gzip.open(path, "wb", compresslevel=1) as f:
            for _ in range(150):
                f.write((b'{"v":%d,"t":3600010,"type":"watermark"}\n' % FORMAT_VERSION) * 10000)
        self.assertEqual(self.replay.timeout, 2)
        answer = self.replay.at("1", t)
        self.assertEqual(answer["state"], "ok", answer)
        append(path, self.rows)
        answer = self.replay.at("1", t)
        self.assertEqual(answer["state"], "stale_conn", answer)

    def test_cold_gap_retry(self):
        from polywitness.tape.replay import GapScan

        t = self.before_disconnect()
        path = segment(self.root, HOUR)
        append(path, [dict(v=FORMAT_VERSION, t=HOUR + 10, type="watermark"), *self.rows])
        self.replay.timeout = 10
        release = threading.Event()
        scans = []
        receive = GapScan.receive

        def held_read(file, **kwargs):
            if file == path and not release.wait(10):
                raise AssertionError("test did not release the gap scan")
            yield from read(file, **kwargs)

        def short_first_wait(scan, hour, deadline, observed):
            scans.append(scan)
            if not release.is_set():
                deadline = time.monotonic()
            return receive(scan, hour, deadline, observed)

        with (
            patch("polywitness.tape.replay.read", held_read),
            patch.object(GapScan, "receive", short_first_wait),
        ):
            try:
                first = self.replay.at("1", t)
                self.assertEqual(first.get("reason"), "recorder_deadline")
                self.assertEqual(len(scans), 1)
                self.assertFalse(scans[0].done())
            finally:
                release.set()
                for scan in scans:
                    scan.result(timeout=10)
            second = self.replay.at("1", t)

        self.assertEqual(len(scans), 2)
        self.assertIs(scans[1], scans[0])
        self.assertEqual(second["state"], "stale_conn", second)
        self.assertFalse(gap_path(path).exists())

    def test_shared_gap_rebuild(self):
        t = self.before_disconnect()
        path = segment(self.root, HOUR)
        append(path, self.rows)
        self.replay.timeout = 0.05
        release = threading.Event()
        scans = []

        def delayed(file, **kwargs):
            if file == path:
                scans.append(file)
                release.wait(0.3)
            yield from read(file, **kwargs)

        with patch("polywitness.tape.replay.read", delayed):
            try:
                for _ in range(2):
                    self.assertEqual(self.replay.at("1", t).get("reason"), "recorder_deadline")
            finally:
                release.set()
            self.replay.timeout = 2
            self.assertEqual(self.replay.at("1", t)["state"], "stale_conn")
            self.assertEqual(scans, [path])
            self.assertEqual(self.replay.at("1", t + 1)["state"], "stale_conn")
            self.assertEqual(scans, [path])

    def test_rebuild_retry_after_read_failure(self):
        t = self.before_disconnect()
        path = segment(self.root, HOUR)
        append(path, self.rows)
        with patch("polywitness.tape.replay.read", side_effect=OSError("read failed")) as scans:
            self.assertEqual(self.replay.at("1", t).get("reason"), "recorder_busy")
            self.assertEqual(scans.call_count, 2)
            self.assertFalse(self.replay.cache)
        self.assertEqual(self.replay.at("1", t)["state"], "stale_conn")

    def test_rebuild_retry_after_start_failure(self):
        t = self.before_disconnect()
        append(segment(self.root, HOUR), self.rows)
        with patch.object(
            threading.Thread, "start", side_effect=RuntimeError("start")
        ) as start:
            self.assertEqual(self.replay.at("1", t).get("reason"), "recorder_busy")
            self.assertEqual(start.call_count, 1)
        self.assertIsNone(self.replay.pending)
        self.assertEqual(self.replay.at("1", t)["state"], "stale_conn")

    def test_segment_change_during_rebuild(self):
        t = self.before_disconnect()
        path = segment(self.root, HOUR)
        append(path, [dict(type="watermark", t=HOUR, v=FORMAT_VERSION)])
        read_done = threading.Event()
        release = threading.Event()

        def delayed(file, **kwargs):
            yield from read(file, **kwargs)
            if file == path:
                read_done.set()
                release.wait(2)

        with patch("polywitness.tape.replay.read", delayed):
            self.replay.timeout = 0.05
            try:
                self.assertEqual(self.replay.at("1", t).get("reason"), "recorder_deadline")
                self.assertTrue(read_done.wait(1))
                append(path, self.rows)
            finally:
                release.set()
            self.replay.timeout = 2
            self.assertEqual(self.replay.at("1", t)["state"], "stale_conn")

    def test_rewritten_archive(self):
        self.check_rewrite(True)

    def test_rewritten_in_place(self):
        self.check_rewrite(False)

    def check_rewrite(self, replace):
        self.before_disconnect()
        t = HOUR - 100
        append(segment(self.root, HOUR, False), [dict(self.rows[0], start=HOUR + 1)])
        archive_old(self.root, 2 * HOUR, 0)
        path = segment(self.root / "archive", HOUR, False)
        self.assertTrue(gap_path(path).exists())
        self.assertEqual(self.replay.at("1", t)["state"], "ok")
        old = path.stat()
        data = path.read_bytes().replace(b'"start":3600001', b'"start":3599800')
        replacement = path.with_name("replacement") if replace else path
        replacement.write_bytes(data)
        os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
        if replace:
            replacement.replace(path)
        self.assertEqual(
            (path.stat().st_size, path.stat().st_mtime_ns), (old.st_size, old.st_mtime_ns)
        )
        for reader in (Replay(self.root), self.replay):
            self.assertEqual(reader.at("1", t)["state"], "stale_conn")

    def test_rewritten_middle(self):
        self.before_disconnect()
        t = HOUR - 100
        filler = [dict(v=FORMAT_VERSION, t=HOUR, type="watermark")] * 2000
        append(
            segment(self.root, HOUR, False),
            [*filler, dict(self.rows[0], start=HOUR + 1), *filler],
        )
        archive_old(self.root, 2 * HOUR, 0)
        path = segment(self.root / "archive", HOUR, False)
        old = path.stat()
        data = path.read_bytes()
        pos = data.index(b'"start":3600001')
        self.assertGreater(min(pos, len(data) - pos), 65536)
        self.assertEqual(self.replay.at("1", t)["state"], "ok")
        path.write_bytes(data.replace(b'"start":3600001', b'"start":3599800'))
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertEqual(path.stat().st_size, old.st_size)
        self.assertEqual(path.stat().st_mtime_ns, old.st_mtime_ns)
        for reader in (Replay(self.root), self.replay):
            self.assertEqual(reader.at("1", t)["state"], "stale_conn")

    def test_edited_gap_index(self):
        t = self.before_disconnect()
        append(segment(self.root, HOUR), self.rows)
        archive_old(self.root, 2 * HOUR, 0)
        index = gap_path(segment(self.root / "archive", HOUR))
        data = json.loads(index.read_bytes())
        data["gaps"] = []
        index.write_text(json.dumps(data), encoding="utf8")
        with patch("polywitness.tape.replay.read", wraps=read) as scanned:
            self.assertEqual(self.replay.at("1", t)["state"], "stale_conn")
            self.assertIn(
                segment(self.root / "archive", HOUR),
                [c.args[0] for c in scanned.call_args_list],
            )

    def test_rehashed_gap_index(self):
        from polywitness.tape.recorder import gap_digest

        t = self.before_disconnect()
        append(segment(self.root, HOUR), self.rows)
        archive_old(self.root, 2 * HOUR, 0)
        index = gap_path(segment(self.root / "archive", HOUR))
        data = json.loads(index.read_bytes())
        self.assertTrue(data["gaps"])
        data.update(gaps=[], gaps_sha256=gap_digest([]))
        index.write_text(json.dumps(data), encoding="utf8")
        self.assertEqual(self.replay.at("1", t)["state"], "stale_conn")
        self.assertEqual(json.loads(index.read_bytes()), data)

    def test_archive_verification_shared(self):
        t = self.before_disconnect()
        append(segment(self.root, HOUR), self.rows)
        archive_old(self.root, 2 * HOUR, 0)
        path = segment(self.root / "archive", HOUR)
        release = threading.Event()
        started = threading.Event()
        scans = []

        def delayed(file, *args, **kwargs):
            if file == path:
                scans.append(file)
                started.set()
                release.wait(2)
            yield from read(file, *args, **kwargs)

        with patch("polywitness.tape.recorder.read", delayed):
            try:
                for _ in range(2):
                    reader = Replay(self.root, timeout=0.05)
                    self.assertEqual(reader.at("1", t).get("reason"), "recorder_deadline")
                    self.assertTrue(started.wait(1))
            finally:
                release.set()
            for reader in (self.replay, Replay(self.root)):
                for when in (t, t + 1):
                    self.assertEqual(reader.at("1", when)["state"], "stale_conn")
            self.assertEqual(scans, [path])

    def test_corrupt_archive_shared(self):
        from polywitness.tape import replay

        t = self.before_disconnect()
        append(segment(self.root, HOUR, False), self.rows)
        archive_old(self.root, 2 * HOUR, 0)
        path = segment(self.root / "archive", HOUR, False)
        good = path.read_bytes()
        with path.open("ab") as stream:
            stream.write((b'{"v":%d,"t":3600000,"type":"event",BROKEN}\n' % FORMAT_VERSION))
        with patch.object(replay, "load_gaps", wraps=replay.load_gaps) as scans:
            for reader in (self.replay, self.replay, Replay(self.root)):
                self.assertEqual(reader.at("1", t).get("reason"), "invalid_recording")
            self.assertEqual(scans.call_count, 1)
            path.write_bytes(good)
            self.assertEqual(self.replay.at("1", t)["state"], "stale_conn")
            self.assertEqual(scans.call_count, 2)

    def test_archive_access_time(self):
        from polywitness.tape import replay

        t = self.before_disconnect()
        append(segment(self.root, HOUR, False), [dict(self.rows[0], start=HOUR + 1)])
        archive_old(self.root, 2 * HOUR, 0)
        path = segment(self.root / "archive", HOUR, False)
        old = path.stat()
        with patch.object(replay, "load_gaps", wraps=replay.load_gaps) as scans:
            self.assertEqual(self.replay.at("1", t)["state"], "ok")
            time.sleep(0.01)
            os.utime(path, ns=(old.st_atime_ns + 1000000000, old.st_mtime_ns))
            self.assertEqual(Replay(self.root).at("1", t)["state"], "ok")
            self.assertEqual(scans.call_count, 1)
            time.sleep(0.01)
            path.write_bytes(path.read_bytes().replace(b'"start":3600001', b'"start":3590000'))
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            self.assertEqual(Replay(self.root).at("1", t)["state"], "stale_conn")
            self.assertEqual(scans.call_count, 2)

    def test_archive_lru(self):
        from collections import OrderedDict

        from polywitness.tape import replay
        from polywitness.tape.recorder import stamp

        with patch.object(replay, "_archives", OrderedDict()) as cache:
            keys = []
            for i in range(65):
                if i == 64:
                    replay.start_scan(keys[0], HOUR, True).result(2)
                path = segment(self.root / "archive", (i + 1) * HOUR, False)
                append(path, [dict(v=FORMAT_VERSION, t=(i + 1) * HOUR, type="watermark")])
                keys.append((path, stamp(path)))
                replay.start_scan(keys[-1], (i + 1) * HOUR, True).result(2)
                self.assertLessEqual(len(cache), 64)
            self.assertIn(keys[0], cache)
            self.assertNotIn(keys[1], cache)

    def test_archive_admission_while_scanning(self):
        from collections import OrderedDict

        from polywitness.tape import replay
        from polywitness.tape.recorder import stamp

        first, second = [segment(self.root / "archive", i * HOUR) for i in (1, 2)]
        for path in (first, second):
            append(path, [dict(v=FORMAT_VERSION, t=HOUR, type="watermark")])
        key = first, stamp(first)
        other = second, stamp(second)
        release = threading.Event()
        started = threading.Event()
        original = replay.load_gaps

        def delayed(*args):
            result = original(*args)
            started.set()
            release.wait(2)
            return result

        with (
            patch.object(replay, "ARCHIVE_LIMIT", 1),
            patch.object(replay, "_archives", OrderedDict()) as cache,
            patch.object(replay, "load_gaps", delayed),
        ):
            pending = replay.start_scan(key, HOUR, True)
            try:
                self.assertTrue(started.wait(1))
                self.assertIs(replay.start_scan(key, HOUR, True), pending)
                with self.assertRaises(BlockingIOError):
                    replay.start_scan(other, 2 * HOUR, True)
                first.unlink()
            finally:
                release.set()
            with self.assertRaises(FileNotFoundError):
                pending.result(2)
            self.assertFalse(cache)
            replay.start_scan(other, 2 * HOUR, True).result(2)
            append(first, self.rows)
            replay.start_scan((first, stamp(first)), HOUR, True).result(2)
            self.assertNotIn(other, cache)

    def test_archive_change_before_publication(self):
        import gzip

        from polywitness.tape.recorder import encode

        t = self.before_disconnect()
        append(segment(self.root, HOUR), [dict(v=FORMAT_VERSION, t=HOUR, type="watermark")])
        archive_old(self.root, 2 * HOUR, 0)
        path = segment(self.root / "archive", HOUR)

        def changed(file, *args, **kwargs):
            yield from read(file, *args, **kwargs)
            with gzip.open(path, "ab") as f:
                f.writelines(map(encode, self.rows))

        with patch.object(threading.Thread, "start", side_effect=RuntimeError("start")):
            self.assertEqual(self.replay.at("1", t).get("reason"), "recorder_busy")
        with patch("polywitness.tape.recorder.read", changed):
            answer = self.replay.at("1", t)
            self.assertEqual(answer["state"], "stale_conn")
            self.assertNotIn("bids", answer)
        self.assertEqual(self.replay.at("1", t)["state"], "stale_conn")

    def test_archived_gap_index(self):
        t = self.before_disconnect()
        append(segment(self.root, HOUR), self.rows)
        archive_old(self.root, 2 * HOUR, 0)
        following = segment(self.root / "archive", HOUR)
        with patch("polywitness.tape.replay.read", wraps=read) as scanned:
            self.assertEqual(self.replay.at("1", t)["state"], "stale_conn")
            self.assertNotIn(following, [call.args[0] for call in scanned.call_args_list])
        append(following, [dict(v=FORMAT_VERSION + 1, t=HOUR + 2000, type="watermark")])
        self.assertEqual(self.replay.at("1", t).get("reason"), "format_version")

    def test_suspect_without_timer(self):
        self.rows.pop()  # Omit the final watermark at 200.
        self.tape.frame(90, 0, "a", json.dumps(snapshot()))
        self.tape.frame(100, 0, "a", json.dumps(change(best_bid=0.5)))
        self.tape.checkpoint(125)
        self.tape.checkpoint(160)
        append(self.path, self.rows)
        for t, expected in [(149, "ok"), (150, "dirty"), (160, "dirty")]:
            ring = self.tape.at("1", t)
            self.assertEqual(ring["state"], expected)
            self.assertEqual(self.replay.at("1", t), ring)
        self.assertEqual(self.rows[-1]["state"], "dirty")

    def test_timer_journal_transition(self):
        self.tape.frame(201, 0, "a", json.dumps(snapshot()))
        self.tape.frame(210, 0, "a", json.dumps(change(best_bid=0.5)))
        self.tape.tick(259)
        self.tape.tick(260)
        self.tape.tick(261)
        append(self.path, self.rows)
        changes = Recording(self.root).get("states")["1"]
        self.assertEqual(changes[-2:], [(201, "ok"), (260, "dirty")])
        self.assertEqual(changes, list(self.tape.ring.status["1"].changes)[1:])
        promoted = [r for r in self.rows if r.get("bba") == "promoted"]
        self.assertEqual(
            [(r["previous"], r["state"]) for r in promoted], [("ok", "dirty"), ("ok", "dirty")]
        )

    def test_corrupt_archived_hours(self):
        import gzip
        import zlib
        from collections import OrderedDict

        from polywitness.tape import replay

        for following in (False, True):
            for corruption in ("deflate", "json", "truncated", "missing_t"):
                with (
                    self.subTest(following=following, corruption=corruption),
                    tempfile.TemporaryDirectory() as tmp,
                    patch.object(replay, "_archives", OrderedDict()) as cache,
                ):
                    root = Path(tmp)
                    if following:
                        append(segment(root, 0), self.rows)
                    path = segment(root / "archive", HOUR if following else 0)
                    append(path, self.rows)
                    good = path.read_bytes()
                    if corruption == "deflate":
                        path.write_bytes(bytes.fromhex("1f8b0800000000000003") + b"\xff" * 4)
                    elif corruption == "missing_t":
                        append(path, [dict(v=FORMAT_VERSION, type="watermark")])
                    elif corruption == "truncated":
                        path.write_bytes(good[:-2])
                    else:
                        with gzip.open(path, "ab") as stream:
                            stream.write((b'{"v":%d,"type":broken}\n' % FORMAT_VERSION))
                    reader = Replay(root)
                    with patch.object(replay, "read", wraps=read) as scans:
                        for client in (reader, reader, Replay(root)):
                            try:
                                result = client.at("1", 2)
                            except zlib.error as exc:
                                self.fail(str(exc))
                            self.assertEqual(result.get("reason"), "invalid_recording")
                        self.assertEqual(scans.call_count, 1)
                        self.assertEqual(len(cache), 1)
                        self.assertEqual(
                            next(iter(cache.values())).result().error, "invalid_recording"
                        )
                        path.write_bytes(good)
                        self.assertEqual(reader.at("1", 2)["state"], "ok")

    def test_requested_archive_waiters(self):
        from concurrent.futures import ThreadPoolExecutor

        from polywitness.tape import replay

        path = segment(self.root / "archive", 0)
        append(path, self.rows)
        path.write_bytes(path.read_bytes()[:-1])
        started, release = threading.Event(), threading.Event()

        def pause(*args, **kwargs):
            started.set()
            self.assertTrue(release.wait(3))
            yield from read(*args, **kwargs)

        with (
            patch.object(replay, "read", side_effect=pause) as scans,
            ThreadPoolExecutor(1) as pool,
        ):
            first = pool.submit(self.replay.at, "1", 2)
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(
                    Replay(self.root, 0.03).at("1", 2).get("reason"), "recorder_deadline"
                )
            finally:
                release.set()
            self.assertEqual(first.result(2).get("reason"), "invalid_recording")
            self.assertEqual(Replay(self.root).at("1", 2).get("reason"), "invalid_recording")
            self.assertEqual(scans.call_count, 1)

    def test_requested_archive_replaced(self):
        from polywitness.tape import replay

        path = segment(self.root / "archive", 0)
        append(path, self.rows)

        def replace(*args, **kwargs):
            yield from read(*args, **kwargs)
            append(path, [dict(v=FORMAT_VERSION, type="watermark", t=500)])
            raise ValueError("invalid_recording")

        with patch.object(replay, "read", side_effect=replace) as scans:
            self.assertEqual(self.replay.at("1", 2).get("reason"), "segment_moved")
            self.assertEqual(scans.call_count, 4)
            self.assertFalse(self.replay.cache)
        self.assertEqual(self.replay.at("1", 2)["state"], "ok")

    def test_oversized_first_row(self):
        from polywitness.tape import recorder

        path = segment(self.root, 0, False)
        path.parent.mkdir(parents=True)
        with path.open("wb") as stream:
            stream.write((b'{"v":%d,"t":1,"type":"watermark","padding":"' % FORMAT_VERSION))
            for _ in range(32):
                stream.write(b"a" * (1024 * 1024))
            stream.write(b'"}\n')
        with patch.object(recorder.json, "loads", wraps=json.loads) as decoded:
            start = time.monotonic()
            result = Replay(self.root, 0.01).at("1", 1)
            elapsed = time.monotonic() - start
            self.assertIn(result.get("reason"), ("invalid_recording", "recorder_deadline"))
            self.assertEqual(decoded.call_count, 0)
            self.assertLess(elapsed, 0.1)
            self.assertEqual(self.replay.at("1", 1).get("reason"), "invalid_recording")
            self.assertEqual(decoded.call_count, 0)

    def test_expiry_before_decode(self):
        from types import SimpleNamespace

        from polywitness.tape import recorder

        append(self.path, self.rows)
        clock = iter([0, 2])
        with (
            patch.object(
                recorder, "time", SimpleNamespace(monotonic=lambda: next(clock)), create=True
            ),
            patch.object(recorder.json, "loads", wraps=json.loads) as decoded,
        ):
            try:
                next(read(self.path, deadline=1))
            except TimeoutError:
                pass
            except TypeError:
                self.fail("recording reader has no pre-decode deadline")
            self.assertEqual(decoded.call_count, 0)

    def test_line_bound_digest(self):
        import hashlib

        from polywitness.tape.recorder import MAX_LINE, encode

        row = dict(v=FORMAT_VERSION, t=1, type="watermark", padding="")
        row["padding"] = "x" * (MAX_LINE - len(encode(row)))
        append(self.path, [row])
        digest = hashlib.sha256()
        self.assertEqual(list(read(self.path, digest, deadline=time.monotonic() + 3)), [row])
        self.assertEqual(digest.digest(), hashlib.sha256(encode(row)).digest())
        row["padding"] += "x"
        append(self.path, [row])
        with self.assertRaisesRegex(ValueError, "oversized"):
            list(read(self.path))

    def test_archive_sharing_violation(self):
        from polywitness.tape import replay

        t = self.before_disconnect()
        path = segment(self.root, HOUR)
        append(path, self.rows)
        self.assertEqual(self.replay.at("1", t)["state"], "stale_conn")
        original = replay.change_time

        def move(file, info):
            if file == path:
                archive_old(self.root, 2 * HOUR, 0)
                raise PermissionError("sharing violation")
            return original(file, info)

        with patch.object(replay, "change_time", move):
            self.assertEqual(self.replay.at("1", t)["state"], "stale_conn")
        self.assertFalse(path.exists())
        with patch.object(
            replay, "read", side_effect=PermissionError("sharing violation")
        ) as calls:
            reader = Replay(self.root)
            self.assertEqual(reader.at("1", t).get("reason"), "recorder_busy")
            self.assertFalse(reader.cache)
            self.assertEqual(calls.call_count, 2)
        self.assertEqual(Replay(self.root).at("1", t)["state"], "stale_conn")

    def test_sharing_violation_open(self):
        from polywitness.tape import replay

        append(self.path, self.rows)
        calls = 0

        def once(path, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise PermissionError("sharing violation")
            return read(path, **kwargs)

        with patch.object(replay, "read", once):
            self.assertEqual(self.replay.at("1", 2)["state"], "ok")
            self.assertEqual(calls, 2)

    def test_cold_archive_move(self):
        from polywitness.tape import replay

        t = self.before_disconnect()
        following = segment(self.root, HOUR)
        append(following, self.rows)
        locate = replay.locate
        stamp = replay.stamp
        moves = []

        def move(root, when):
            result = locate(root, when)
            if result and result[0] == following and not moves:
                moves.extend(archive_old(root, 2 * HOUR, 0))
            return result

        def check_path(path, info=None):
            signature = stamp(path, info)
            if path == following and moves:
                # A cached stat can stamp the old path without touching the file.
                path.stat()
            return signature

        with patch.object(replay, "locate", move), patch.object(replay, "stamp", check_path):
            answer = self.replay.at("1", t)
        self.assertIn(segment(self.root / "archive", HOUR), moves)
        self.assertEqual(answer["state"], "stale_conn")
        self.assertEqual(answer, self.replay.at("1", t))

    def test_cold_remove_and_replace(self):
        from polywitness.tape import replay

        t = self.before_disconnect()
        following = segment(self.root, HOUR)
        original = replay.stamp
        for action in ("remove", "replace", "continuous"):
            following.unlink(missing_ok=True)
            append(following, self.rows)
            attempts = 0

            def move(path, *args):
                nonlocal attempts
                if path == following:
                    attempts += 1
                    if attempts == 1 or action == "continuous":
                        following.unlink()
                        if action != "remove":
                            append(following, self.rows)
                        raise FileNotFoundError
                return original(path, *args)

            with self.subTest(action=action), patch.object(replay, "stamp", move):
                result = Replay(self.root).at("1", t)
                if action == "replace":
                    self.assertEqual(result["state"], "stale_conn")
                else:
                    self.assertEqual(result["state"], "unavailable")
                    self.assertNotIn("bids", result)
                    self.assertEqual(
                        result.get("reason"),
                        "invalid_recording" if action == "remove" else "segment_moved",
                    )
                    self.assertEqual(attempts, 1 if action == "remove" else 4)

    def test_move_after_stamp(self):
        from polywitness.tape import replay

        t = self.before_disconnect()
        for order in ("stamped", "requested", "following", "removed"):
            with self.subTest(order=order), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                current, following = segment(root, 0), segment(root, HOUR)
                current.parent.mkdir(parents=True)
                current.write_bytes(self.path.read_bytes())
                append(following, self.rows)
                moved = []
                original = replay.stamp

                def move():
                    if order == "removed":
                        following.unlink()
                        moved.append(following)
                    else:
                        moved.extend(archive_old(root, 2 * HOUR, 0))

                def stamp(path, *args):
                    value = original(path, *args)
                    if not moved and order == "stamped" and path == current:
                        move()
                    return value

                def opening(path, *args, **kwargs):
                    target = current if order == "requested" else following
                    if not moved and path == target:
                        move()
                    return read(path, *args, **kwargs)

                reader = Replay(root)
                with (
                    patch.object(replay, "stamp", stamp),
                    patch.object(replay, "read", opening),
                ):
                    answer = reader.at("1", t)
                self.assertTrue(moved)
                self.assertFalse(reader.lock.locked())
                if order == "removed":
                    self.assertEqual(answer.get("reason"), "invalid_recording")
                else:
                    self.assertEqual(answer["state"], "stale_conn")
                    self.assertEqual(answer, reader.at("1", t))

    def following_hour(self, root, *rows):
        from polywitness.tape.book import Book

        current, following = segment(root, 0), segment(root, HOUR)
        book = Book(
            "1", connected=True, synced=True, session="s", bids={0.25: 3}, asks={0.75: 5}
        )
        append(
            current,
            [
                dict(
                    v=FORMAT_VERSION,
                    t=1,
                    type="checkpoint",
                    state="ok",
                    asset="1",
                    book=book.snapshot(),
                ),
                dict(v=FORMAT_VERSION, t=101, type="watermark"),
            ],
        )
        append(following, rows)
        return current, following

    def regrow(self, path, rows):
        # The same bytes followed by rows, but as a new file. Replay answers
        # a live hour as of its captured prefix when it only grows, and
        # retries when the file is replaced.
        new = path.with_name("regrown" + path.suffix)
        new.write_bytes(path.read_bytes())
        append(new, rows)
        new.replace(path)

    def test_interrupted_gap_scan(self):
        from polywitness.tape import recorder, replay

        mark = dict(v=FORMAT_VERSION, type="watermark", t=HOUR + 20)
        for stage, replacement, start, silent in (
            ("before stamp", "watermark", 50, False),
            ("before stamp", "same", 50, False),
            ("before stamp", "remove", 50, False),
            ("after stamp", "watermark", 50, False),
            ("before read", "watermark", 50, False),
            ("during read", "watermark", 50, False),
            ("archive read", "watermark", 50, False),
            ("archive stamp", "watermark", 50, False),
            ("before stamp", "watermark", 150, False),
            ("before stamp", "same", 150, False),
            ("before stamp", "watermark", 150, True),
            ("before stamp", "same", 150, True),
            ("archive stamp", "watermark", 150, True),
            ("archive stamp", "same", 150, True),
        ):
            with self.subTest(stage=stage, replacement=replacement, start=start, silent=silent):
                loss = gap(start, HOUR + 5, 1, "recorder_overflow")
                root = self.root / stage / replacement / f"{start}-{silent}"
                current, following = self.following_hour(root, loss)
                if stage.startswith("archive"):
                    archive_old(root, 2 * HOUR, 0)
                    following = segment(root / "archive", HOUR)
                reader = Replay(root)
                interrupted = []
                original = replay.stamp

                def replace():
                    interrupted.append(True)
                    following.unlink()
                    if replacement == "same":
                        append(following, [loss, mark] if silent else [loss])
                    elif replacement != "remove":
                        append(following, [mark])
                    if not silent:
                        raise PermissionError("temporary sharing failure")

                def stamp(path, *args):
                    if path == following and not args and not interrupted:
                        if stage in ("before stamp", "archive stamp"):
                            replace()
                    return original(path, *args)

                def opening(path, *args, **kwargs):
                    if not interrupted and (
                        (path == current and stage == "after stamp")
                        or (path == following and stage == "before read")
                    ):
                        replace()
                    yield from read(path, *args, **kwargs)
                    if (
                        path == following
                        and stage in ("during read", "archive read")
                        and not interrupted
                    ):
                        replace()

                with (
                    patch.object(replay, "stamp", stamp),
                    patch.object(replay, "read", opening),
                    patch.object(recorder, "read", opening),
                    patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
                ):
                    answer = reader.at("1", 100)
                self.assertEqual(interrupted, [True])
                self.assertEqual(attempts.call_count, 2)
                if stage == "before read" or (start > 100 and replacement == "same"):
                    self.assertEqual(answer["state"], "ok")
                    self.assertEqual(answer.get("bids"), [(0.25, 3)])
                    self.assertEqual(answer.get("asks"), [(0.75, 5)])
                else:
                    reason = "recorder_overflow" if start <= 100 else "invalid_recording"
                    self.assertEqual(answer.get("reason"), reason)
                    self.assertEqual(answer["state"], "unavailable")
                    self.assertNotIn("bids", answer)
                    self.assertFalse(reader.cache)

    def test_retry_prefix(self):
        import errno
        from contextlib import closing
        from itertools import islice

        from polywitness.tape import replay

        first = gap(500, HOUR + 5, 1, "recorder_overflow")
        second = gap(600, HOUR + 6, 1, "disk_floor")
        loss = gap(50, HOUR + 21, 1, "recorder_overflow")
        mark = dict(v=FORMAT_VERSION, t=HOUR + 20, type="watermark")
        for size, scenario, reason in (
            (0, "same", None),
            (1, "same", None),
            (2, "same", None),
            (1, "conflicting prefix", "invalid_recording"),
            (1, "drop", "invalid_recording"),
            (2, "extend", None),
            (1, "backdated", "recorder_overflow"),
            (3, "partial loss", "recorder_overflow"),
        ):
            with self.subTest(size=size, scenario=scenario):
                root = self.root / scenario / str(size)
                current, following = self.following_hour(root, first, second)
                reader = Replay(root)
                scans = []

                def opening(path, **kwargs):
                    if path == current and len(scans) == 1:
                        self.regrow(
                            following, [mark, *([loss] if scenario == "partial loss" else [])]
                        )
                    if path != following:
                        yield from read(path, **kwargs)
                        return
                    scans.append([])
                    if len(scans) != 2:
                        for row in read(path, **kwargs):
                            if row["type"] == "gap":
                                scans[-1].append(row)
                            yield row
                        return
                    with closing(read(path, **kwargs)) as rows:
                        for row in islice((r for r in rows if r["type"] == "gap"), size):
                            if scenario == "conflicting prefix":
                                row = dict(row, start=501)
                            scans[-1].append(row)
                            yield row
                    if scenario in ("drop", "partial loss"):
                        following.unlink()
                        append(following, [first] if scenario == "drop" else [first, second])
                    if scenario in ("backdated", "extend"):
                        append(
                            following,
                            [loss if scenario == "backdated" else dict(loss, start=700)],
                        )
                    raise OSError(errno.EIO, "interrupted after a prefix")

                with (
                    patch.object(replay, "read", opening),
                    patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
                ):
                    answer = reader.at("1", 100)
                self.assertEqual(attempts.call_count, 3)
                self.assertEqual(scans[0], [first, second])
                self.assertEqual(len(scans[1]), size)
                if reason:
                    self.assertEqual(answer, dict(t=100, state="unavailable", reason=reason))
                    self.assertFalse(reader.cache)
                else:
                    extra = [dict(loss, start=700)] if scenario == "extend" else []
                    self.assertEqual(scans[2], scans[0] + extra)
                    self.assertEqual(answer["state"], "ok", answer)
                    self.assertEqual(answer.get("bids"), [(0.25, 3)])
                    self.assertEqual(answer.get("asks"), [(0.75, 5)])
                    self.assertEqual(len(reader.cache), 1)
                    self.assertEqual(reader.at("1", 100), answer)

    def test_eof_rollback(self):
        from itertools import product

        from polywitness.tape import recorder, replay

        changes = ("restore", "shorten", "reorder", "recompress", "append", "decode")
        for archived, filtered, scenario in product((True, False), (False, True), changes):
            with self.subTest(archived=archived, filtered=filtered, scenario=scenario):
                root = self.root / f"{archived}-{filtered}-{scenario}"
                current, following = self.following_hour(root)
                if filtered:
                    target = following
                    basis = [dict(v=FORMAT_VERSION, t=HOUR + 105, type="watermark")]
                    gaps = [
                        gap(500, HOUR + 110, 9, "disk_floor"),
                        gap(550, HOUR + 120, 7, "recorder_overflow"),
                    ]
                else:
                    following.unlink()
                    target = current
                    basis = list(read(current))
                    gaps = [
                        gap(110, 115, 9, "disk_floor"),
                        gap(120, 125, 7, "recorder_overflow"),
                    ]
                original = basis + gaps
                target.unlink()
                append(target, original)
                if archived:
                    archive_old(root, 2 * HOUR, 0)
                    target = segment(root / "archive", HOUR if filtered else 0)
                scans = []

                def replace(rows):
                    new = target.with_name("new.gz")
                    append(new, rows)
                    new.replace(target)

                def opening(path, *args, **kwargs):
                    if path != target:
                        yield from read(path, *args, **kwargs)
                        return
                    scans.append([])
                    try:
                        for row in read(path, *args, **kwargs):
                            if row["type"] == "gap":
                                scans[-1].append(row["dropped"])
                            yield row
                    except ValueError:
                        if scenario == "decode":
                            replace(original)
                        raise
                    if len(scans) == 1:
                        if scenario == "recompress":
                            replace(original)
                        elif scenario == "append":
                            replace([*original, dict(gaps[-1], dropped=3)])
                        elif scenario == "reorder":
                            replace(basis + gaps[::-1])
                        elif scenario == "decode":
                            replace([*original[:-1], dict(gaps[-1], v=FORMAT_VERSION + 1)])
                        else:
                            replace(original[:-1])
                    elif len(scans) == 2 and scenario in ("restore", "reorder"):
                        replace(original)

                reader = Replay(root)
                with (
                    patch.object(replay, "read", opening),
                    patch.object(recorder, "read", opening),
                ):
                    answer = reader.at("1", 100)
                self.assertEqual(scans[0], [9, 7])
                expected = {"recompress": [9, 7], "append": [9, 7, 3], "reorder": [7, 9]}
                self.assertEqual(scans[1], expected.get(scenario, [9]))
                if archived and scenario in ("restore", "decode"):
                    self.assertEqual(scans, [[9, 7], [9], [9, 7]])
                if scenario in ("recompress", "append", "decode"):
                    self.assertEqual(answer["state"], "ok", answer)
                    self.assertEqual(answer["bids"], [(0.25, 3)])
                    self.assertEqual(answer["asks"], [(0.75, 5)])
                    self.assertEqual(reader.cache["1", 100, None][1], answer)
                else:
                    self.assertEqual(
                        answer, dict(t=100, state="unavailable", reason="invalid_recording")
                    )
                    self.assertFalse(reader.cache)

    def test_shared_eof_rollback(self):
        from concurrent.futures import ThreadPoolExecutor
        from itertools import product

        from polywitness.tape import replay

        claim = replay.claim_scan
        for leader_time, waiter_time in product((100, HOUR + 100), repeat=2):
            with self.subTest(leader=leader_time, waiter=waiter_time):
                root = self.root / f"{leader_time}-{waiter_time}"
                gaps = [gap(500, HOUR, 9, "disk_floor"), gap(550, HOUR, 7, "recorder_overflow")]
                archive, basis = self.shared_hour(root, *gaps)
                leader, waiter = Replay(root, 5), Replay(root, 5)
                started = [threading.Event(), threading.Event()]
                joined = [threading.Event(), threading.Event()]
                scans = []

                def joining(key):
                    # Keep the same leader for both changed stamps.
                    index = len(scans)
                    if index < 2 and threading.current_thread() is owner:
                        self.assertTrue(started[index].wait(2))
                        ready, first, prior = claim(key)
                        self.assertFalse(first)
                        self.assertFalse(ready.done())
                        joined[index].set()
                        return ready, first, prior
                    return claim(key)

                def opening(path, **kwargs):
                    yield from read(path, **kwargs)
                    if path == archive and len(scans) < 2:
                        index = len(scans)
                        started[index].set()
                        self.assertTrue(joined[index].wait(2))
                        scans.append(index)
                        new = path.with_name("new.gz")
                        append(new, basis + gaps[: index + 1])
                        new.replace(path)

                owner = threading.current_thread()
                with (
                    patch.object(replay, "claim_scan", joining),
                    patch.object(replay, "read", opening),
                    ThreadPoolExecutor(1) as pool,
                ):
                    first = pool.submit(leader.at, "1", leader_time)
                    other = waiter.at("1", waiter_time)
                    answer = first.result(5)
                self.assertEqual(scans, [0, 1])
                for reader, t, result in (
                    (leader, leader_time, answer),
                    (waiter, waiter_time, other),
                ):
                    with self.subTest(client="leader" if reader is leader else "waiter"):
                        self.assertEqual(
                            result, dict(t=t, state="unavailable", reason="invalid_recording")
                        )
                        self.assertFalse(reader.cache)

    def test_interrupted_archive_prefix(self):
        from polywitness.tape import replay

        first = gap(110, 115, 9, "disk_floor")
        second = gap(120, 125, 7, "recorder_overflow")
        for reason in ("format_version", "recorder_deadline", "checkpoint_state"):
            with self.subTest(reason=reason):
                root = self.root / reason
                target = segment(root / "archive", 0)
                checkpoint = dict(self.rows[5], state="dirty")
                append(target, [first, checkpoint, second])
                reader = Replay(root)
                leader, waiter = replay.Observations(), replay.Observations()
                for observed in (leader, waiter):
                    observed.record(100, [first, second], full=True)
                claim = replay.claim_scan
                scans = []

                def claiming(key):
                    scan, owner, prior = claim(key)
                    scans.append(scan)
                    return scan, owner, prior

                def opening(path, **kwargs):
                    for row in read(path, **kwargs):
                        yield row
                        if reason == "format_version":
                            raise ValueError(reason)
                        if reason == "recorder_deadline":
                            raise replay.ReadDeadline

                with (
                    patch.object(replay, "claim_scan", claiming),
                    patch.object(replay, "Observations", return_value=leader),
                    patch.object(replay, "read", opening),
                ):
                    answer = reader.at("1", 100)
                if reason == "format_version":
                    self.assertIn("new folder", answer.pop("message", ""))
                self.assertEqual(answer, dict(t=100, state="unavailable", reason=reason))
                self.assertFalse(reader.cache)
                (scan,) = scans
                self.assertEqual(scan.gaps, [first])
                if reason == "format_version":
                    self.assertEqual(
                        scan.receive(100, time.monotonic() + 1, waiter).error, reason
                    )
                else:
                    with self.assertRaises(replay.ScanAbandoned):
                        scan.receive(100, time.monotonic() + 1, waiter)
                for observed in (leader, waiter):
                    self.assertFalse(observed.inconsistent)
                    self.assertEqual(observed.full_gaps[100], [first, second])

    def test_sealed_gap_change(self):
        from polywitness.tape import replay

        first = gap(400, HOUR + 1, 1, "disk_floor")
        extra = gap(150, HOUR + 2, 2, "recorder_overflow")
        for action, reason in (
            ("append", None),
            ("cover", "recorder_overflow"),
            ("insert", "invalid_recording"),
            ("action", "invalid_recording"),
            ("drop", "invalid_recording"),
        ):
            with self.subTest(action=action):
                root = self.root / action
                initial = [first, extra] if action == "drop" else [first]
                current, following = self.following_hour(root, *initial)
                reader = Replay(root)
                scans = []

                def opening(path, **kwargs):
                    if path == following:
                        scans.append(path)
                    if path == current and len(scans) == 1:
                        if action in ("append", "cover"):
                            self.regrow(
                                following,
                                [extra if action == "append" else dict(extra, start=50)],
                            )
                        else:
                            following.unlink()
                            append(
                                following,
                                {
                                    "insert": [extra, first],
                                    "action": [dict(first, dropped=9)],
                                    "drop": [first],
                                }[action],
                            )
                    yield from read(path, **kwargs)

                with patch.object(replay, "read", opening):
                    answer = reader.at("1", 100)
                self.assertEqual(len(scans), 2)
                if reason:
                    self.assertEqual(answer, dict(t=100, state="unavailable", reason=reason))
                    self.assertFalse(reader.cache)
                else:
                    self.assertEqual(answer["state"], "ok")
                    self.assertEqual(answer.get("bids"), [(0.25, 3)])
                    self.assertEqual(answer.get("asks"), [(0.75, 5)])
                    self.assertEqual(len(reader.cache), 1)
                    self.assertEqual(reader.at("1", 100), answer)

    def test_mixed_gap_views(self):
        from polywitness.tape import replay

        inside = gap(HOUR + 150, HOUR + 200, 1, "disk_floor")
        earlier = gap(HOUR - 100, HOUR + 50, 2, "recorder_overflow")
        current, following = self.following_hour(self.root, inside, earlier, inside)
        checkpoint, mark = read(current)
        append(following, [dict(checkpoint, t=HOUR + 60), dict(mark, t=HOUR + 101)])
        t = HOUR + 100
        key = following, replay.stamp(following)
        deadline = time.monotonic() + 5
        for index_first in (True, False):
            with self.subTest(index_first=index_first):
                observed = replay.Observations()
                if index_first:
                    self.replay.gap_index(*key, t, deadline, observed)
                answer = self.replay.lookup("1", t, None, deadline, observed)
                if not index_first:
                    self.replay.gap_index(*key, t, deadline, observed)
                self.assertFalse(observed.inconsistent)
                self.assertEqual(observed.gaps[t], [earlier])
                self.assertEqual(observed.full_gaps[t], [inside, earlier, inside])
                self.assertEqual(answer["state"], "ok")
                self.assertEqual(answer["bids"], [(0.25, 3)])
                self.assertEqual(answer["asks"], [(0.75, 5)])
                self.replay.cache.clear()

    def test_first_scan_interrupted(self):
        from polywitness.tape import replay

        gaps = [gap(start, HOUR + start, 1, "disk_floor") for start in (500, 600)]
        _, following = self.following_hour(self.root, *gaps)
        scans = []

        def opening(path, **kwargs):
            if path == following:
                scans.append(path)
                if len(scans) == 1:
                    yield gaps[0]
                    raise PermissionError("interrupted before the second gap")
            yield from read(path, **kwargs)

        with patch.object(replay, "read", opening):
            answer = self.replay.at("1", 100)
        self.assertEqual(len(scans), 2)
        self.assertEqual(answer["state"], "ok")
        self.assertEqual(answer["bids"], [(0.25, 3)])

    def test_append_during_stamp(self):
        from collections import Counter

        from polywitness.tape import replay

        for stage in ("first", "following", "current", "after following"):
            with self.subTest(stage=stage):
                root = self.root / stage
                current, following = self.following_hour(
                    root, dict(v=FORMAT_VERSION, type="watermark", t=HOUR + 20)
                )
                reader = Replay(root)
                original = replay.stamp
                counts = Counter()
                writes = []

                def stamp(path, *args):
                    counts[path] += 1
                    target = current if stage == "current" else following
                    if path != target or counts[path] != (1 if stage == "first" else 2):
                        return original(path, *args)
                    before = (
                        original(path, *args) if stage in ("first", "after following") else None
                    )
                    when = 110 if path == current else HOUR + 55
                    append(path, [dict(v=FORMAT_VERSION, type="watermark", t=when)])
                    writes.append(when)
                    return before or original(path)

                with (
                    patch.object(replay, "stamp", stamp),
                    patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
                ):
                    answer = reader.at("1", 100)
                self.assertEqual(len(writes), 1)
                # Growth past the captured prefix needs no second attempt.
                self.assertEqual(attempts.call_count, 1)
                self.assertEqual(answer["state"], "ok", answer)
                self.assertEqual(answer.get("bids"), [(0.25, 3)])
                self.assertEqual(answer.get("asks"), [(0.75, 5)])
                self.assertEqual(reader.at("1", 100), answer)

    def test_retry_deadline(self):
        from polywitness.tape import replay

        mark = dict(v=FORMAT_VERSION, t=HOUR + 5, type="watermark")
        _, following = self.following_hour(self.root, mark)
        reader = Replay(self.root, timeout=0.4)
        original = replay.stamp
        writes = []

        def stamp(path, *args):
            if path == following and not args and len(writes) < 2:
                # Each move fits on its own. Together they exceed the request budget.
                time.sleep(0.25)
                writes.append(dict(mark, t=HOUR + 6 + len(writes)))
                self.regrow(path, [writes[-1]])
            return original(path, *args)

        with (
            patch.object(replay, "stamp", stamp),
            patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
        ):
            start = time.monotonic()
            result = reader.at("1", 100)
            elapsed = time.monotonic() - start
        self.assertEqual(result, dict(t=100, state="unavailable", reason="recorder_deadline"))
        self.assertEqual(len(writes), 2)
        self.assertEqual(attempts.call_count, 2)
        self.assertGreaterEqual(elapsed, reader.timeout)
        self.assertLess(elapsed, 1.5)
        self.assertFalse(reader.cache)
        self.assertEqual(reader.at("1", 100)["state"], "ok")

    def test_unsealed_batch(self):
        from concurrent.futures import ThreadPoolExecutor

        from polywitness.tape import replay

        _, following = self.following_hour(
            self.root, dict(v=FORMAT_VERSION, t=HOUR + 5, type="watermark")
        )
        before = following.stat().st_size
        writing, seal = threading.Event(), threading.Event()
        errors = []
        self.replay.timeout = 30
        original_open = Path.open

        class InFlightWrite(io.FileIO):
            def write(self, data):
                split = max(1, len(data) // 2)
                first = super().write(data[:split])
                writing.set()
                if not seal.wait(20):
                    raise AssertionError("writer was not released")
                return first + super().write(data[split:])

        def opened(path, mode="r", *args, **kwargs):
            if path == following and mode == "a+b":
                return InFlightWrite(path, mode)
            return original_open(path, mode, *args, **kwargs)

        def batch():
            for offset in range(120000):
                yield dict(v=FORMAT_VERSION, t=HOUR + 10 + offset, type="watermark")
            yield dict(v=FORMAT_VERSION, t=HOUR + 120010, type="watermark")

        def opening(path, **kwargs):
            if path == following and not seal.is_set():
                # The lookup captured the size with half the batch written.
                # The batch completes before the decoder reaches it.
                seal.set()
                writer.result(20)
            try:
                yield from read(path, **kwargs)
            except EOFError:
                errors.append(path)
                raise

        with ThreadPoolExecutor(1) as pool, patch.object(Path, "open", opened):
            writer = pool.submit(append, following, batch())
            try:
                self.assertTrue(writing.wait(20))
                self.assertGreater(following.stat().st_size, before)
                with (
                    patch.object(replay, "read", opening),
                    patch.object(self.replay, "lookup", wraps=self.replay.lookup) as attempts,
                ):
                    result = self.replay.at("1", 100)
            finally:
                seal.set()
                writer.result(20)
        self.assertEqual(errors, [])
        self.assertEqual(attempts.call_count, 1)
        self.assertEqual(result["state"], "ok")
        self.assertEqual(result["bids"], [(0.25, 3)])
        self.assertEqual(result["asks"], [(0.75, 5)])
        self.assertEqual(result, Replay(self.root).at("1", 100))

    def test_live_conflicting_gap(self):
        import errno
        from contextlib import closing

        from polywitness.tape import replay

        benign = gap(120, 150, 1, "disk_floor")
        loss = gap(50, 150, 4, "recorder_overflow")
        for replacement in ("loss", "changed", "checkpoint"):
            with self.subTest(replacement=replacement):
                root = self.root / replacement
                path, _ = self.following_hour(root)
                append(path, [benign])
                original = list(read(path))
                reader = Replay(root)
                decoded = []

                def replace(rows):
                    new = path.with_name("new.gz")
                    append(new, rows)
                    new.replace(path)

                def opening(file, **kwargs):
                    try:
                        with closing(read(file, **kwargs)) as rows:
                            for row in rows:
                                if row["type"] == "gap":
                                    decoded.append(row["start"])
                                yield row
                    finally:
                        if len(decoded) == 2:
                            replace(original)
                    if len(decoded) == 1:
                        rows = [
                            *original[:-1],
                            loss if replacement == "loss" else dict(benign, dropped=2),
                        ]
                        if replacement == "checkpoint":
                            rows.append(dict(original[0], t=99, state="dirty"))
                        replace(rows)
                        raise PermissionError(errno.EACCES, "interrupted after gap")

                with patch.object(replay, "read", opening):
                    answer = reader.at("1", 100)
                self.assertEqual(decoded[:2], [120, 50 if replacement == "loss" else 120])
                reason = {
                    "loss": "recorder_overflow",
                    "changed": "invalid_recording",
                    "checkpoint": "checkpoint_state",
                }[replacement]
                self.assertEqual(answer, dict(t=100, state="unavailable", reason=reason))
                self.assertFalse(reader.cache)
                self.assertEqual(list(read(path)), original)

    def test_conflict_diagnostic(self):
        import errno
        from contextlib import closing

        from polywitness.tape import replay

        current, _ = self.following_hour(self.root)
        book, mark = read(current)
        checkpoint = dict(book, t=5)
        loss = gap(1, 2, 9, "disk_floor")
        overflow = dict(gap(6, 7, 1, "reader_overflow"), session="s", open=True)
        event = dict(
            v=FORMAT_VERSION,
            type="event",
            t=7,
            asset="1",
            session="other",
            event=dict(kind="timer"),
        )
        for reason, tail in (
            ("beyond_recording", [checkpoint, dict(mark, t=9)]),
            ("aged_out", [dict(mark, t=10)]),
            ("disk_floor", [checkpoint, gap(6, 9, 1, "disk_floor")]),
            ("reader_overflow", [checkpoint, overflow]),
            ("checkpoint_state", [dict(checkpoint, state="dirty")]),
            ("session_mismatch", [checkpoint, event]),
        ):
            for conflict in (False, True):
                with self.subTest(reason=reason, conflict=conflict):
                    root = self.root / reason / str(conflict)
                    target = segment(root, 0)
                    append(target, [loss, *tail])
                    calls = []

                    def opening(path, **kwargs):
                        calls.append(path)
                        if len(calls) == 1:
                            with closing(read(path, **kwargs)) as rows:
                                yield next(rows)
                            new = path.with_name("new.gz")
                            revised = dict(loss, dropped=7) if conflict else loss
                            append(new, [revised, *tail])
                            new.replace(path)
                            raise OSError(errno.EIO, "read stopped after the gap")
                        yield from read(path, **kwargs)

                    reader = Replay(root)
                    with patch.object(replay, "read", opening):
                        answer = reader.at("1", 10)
                    self.assertEqual(calls, [target, target])
                    expected = reason
                    if conflict and reason in ("aged_out", "beyond_recording"):
                        expected = "invalid_recording"
                    self.assertEqual(answer, dict(t=10, state="unavailable", reason=expected))
                    self.assertFalse(reader.cache)

    def test_conflict_after_fallback(self):
        from polywitness.tape import replay

        t = HOUR + 100
        old = gap(HOUR + 1, HOUR + 2, 9, "recorder_overflow")
        _, current = self.following_hour(self.root, dict(old, dropped=7))
        observed = replay.Observations()
        observed.record(t, [old], full=True)
        with patch.object(replay, "read", wraps=read) as reads:
            answer = self.replay.lookup("1", t, None, time.monotonic() + 2, observed)
        self.assertTrue(observed.inconsistent)
        self.assertEqual(
            [call.args[0] for call in reads.call_args_list], [current, self.path, current]
        )
        self.assertEqual(answer, dict(t=t, state="unavailable", reason="recorder_overflow"))
        self.assertFalse(self.replay.cache)

    def test_live_processing_error(self):
        from itertools import product

        from polywitness.tape import replay

        append(self.path, self.rows)
        for target, error in product(
            ("restore", "serving_state", "apply_event"), (ValueError, OSError)
        ):
            with self.subTest(target=target, error=error):
                owner = replay.Book if target == "restore" else replay
                process = getattr(owner, target)
                reader = Replay(self.root)

                def fail_once(*args):
                    if processing.call_count == 1:
                        append(self.path, [dict(v=FORMAT_VERSION, type="watermark", t=201)])
                        raise error("bad decoded row")
                    return process(*args)

                with (
                    patch.object(owner, target, side_effect=fail_once) as processing,
                    patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
                ):
                    answer = reader.at("1", 4)
                self.assertEqual(attempts.call_count, 1)
                self.assertEqual(processing.call_count, 1)
                self.assertEqual(
                    answer, dict(t=4, state="unavailable", reason="invalid_recording")
                )
                self.assertFalse(reader.cache)

    def test_live_decode_retry(self):
        import gzip
        from itertools import product

        from polywitness.tape import replay
        from polywitness.tape.recorder import encode

        for hour, kind in product((0, HOUR), ("gzip", "partial line", "malformed")):
            with self.subTest(hour=hour, kind=kind):
                root = self.root / str(hour) / kind
                self.following_hour(root, dict(v=FORMAT_VERSION, t=HOUR + 5, type="watermark"))
                target = segment(root, hour)
                line = encode(dict(v=FORMAT_VERSION, t=hour + 110, type="watermark"))
                if kind != "gzip":
                    plain = segment(root, hour, False)
                    plain.write_bytes(gzip.decompress(target.read_bytes()))
                    target.unlink()
                    target = plain
                good = target.read_bytes()
                reader = Replay(root)
                errors = []
                # The unsealed bytes are already there when the lookup
                # captures the size. The writer finishes after the error.
                stream = None
                if kind == "gzip":
                    stream = gzip.open(target, "ab")
                    stream.write(line)
                    stream.flush()
                else:
                    tail = (
                        line[:-1]
                        if kind == "partial line"
                        else (b'{"v":%d,}\n' % FORMAT_VERSION)
                    )
                    target.write_bytes(good + tail)

                def opening(path, **kwargs):
                    if path != target or errors:
                        yield from read(path, **kwargs)
                        return
                    try:
                        yield from read(path, **kwargs)
                    except EOFError:
                        errors.append("footer")
                        stream.close()
                        raise
                    except ValueError as exc:
                        errors.append(str(exc))
                        path.write_bytes(good + line)
                        raise

                try:
                    with (
                        patch.object(replay, "read", opening),
                        patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
                    ):
                        answer = reader.at("1", 100)
                finally:
                    if stream is not None:
                        stream.close()
                self.assertEqual(len(errors), 1)
                if kind == "partial line":
                    self.assertEqual(errors, ["truncated"])
                self.assertEqual(attempts.call_count, 2)
                self.assertEqual(answer["state"], "ok", answer)
                self.assertEqual(answer.get("bids"), [(0.25, 3)])
                self.assertEqual(answer.get("asks"), [(0.75, 5)])
                self.assertEqual(reader.at("1", 100), answer)

    def test_live_decode_dependencies(self):
        import gzip

        from polywitness.tape import replay
        from polywitness.tape.recorder import encode

        mark = dict(v=FORMAT_VERSION, t=HOUR + 5, type="watermark")
        loss = gap(50, HOUR + 6, 1, "recorder_overflow")
        for action in ("create", "replace", "remove"):
            with self.subTest(action=action):
                root = self.root / action
                current, following = self.following_hour(root, mark)
                target = following
                if action == "create":
                    following.unlink()
                    target = current
                reader = Replay(root)
                errors = []
                # The lookup captures the size with this member unsealed.
                writer = gzip.open(target, "ab")
                writer.write(encode(loss if target == following else dict(mark, t=110)))
                writer.flush()

                def opening(path, **kwargs):
                    if path != target or errors:
                        yield from read(path, **kwargs)
                        return
                    try:
                        yield from read(path, **kwargs)
                    except EOFError:
                        errors.append(path)
                        writer.close()
                        if action == "create":
                            append(following, [loss])
                        else:
                            following.unlink()
                            if action == "replace":
                                append(following, [mark])
                        raise

                try:
                    with patch.object(replay, "read", opening):
                        result = reader.at("1", 100)
                finally:
                    writer.close()
                self.assertEqual(errors, [target])
                reason = "invalid_recording" if action == "remove" else "recorder_overflow"
                self.assertEqual(result, dict(t=100, state="unavailable", reason=reason))
                self.assertFalse(reader.cache)

    def test_live_torn_tail(self):
        import gzip
        from itertools import product

        for hour, compressed in product((0, HOUR), (True, False)):
            with self.subTest(hour=hour, compressed=compressed):
                root = self.root / f"{hour}-{compressed}"
                self.following_hour(root, dict(v=FORMAT_VERSION, t=HOUR + 5, type="watermark"))
                target = segment(root, hour, compressed)
                if not compressed:
                    source = segment(root, hour)
                    target.write_bytes(gzip.decompress(source.read_bytes()))
                    source.unlink()
                sealed = target.read_bytes()
                target.write_bytes(sealed[:-1])
                reader = Replay(root)
                with patch.object(reader, "lookup", wraps=reader.lookup) as attempts:
                    for _ in range(2):
                        self.assertEqual(
                            reader.at("1", 100),
                            dict(t=100, state="unavailable", reason="invalid_recording"),
                        )
                        self.assertFalse(reader.cache)
                    self.assertEqual(attempts.call_count, 2)
                target.write_bytes(sealed)
                self.assertEqual(reader.at("1", 100)["state"], "ok")

    def test_continuous_live_write(self):
        import gzip

        from polywitness.tape import replay
        from polywitness.tape.recorder import encode

        for hour in (0, HOUR):
            with self.subTest(hour=hour):
                root = self.root / str(hour)
                self.following_hour(root, dict(v=FORMAT_VERSION, t=HOUR + 5, type="watermark"))
                target = segment(root, hour)
                reader = Replay(root)
                writes = []

                def opening(path, **kwargs):
                    if path == target:
                        row = dict(
                            v=FORMAT_VERSION, t=hour + 110 + len(writes), type="watermark"
                        )
                        writer.write(encode(row))
                        writer.flush()
                        writes.append(row)
                    return read(path, **kwargs)

                with gzip.open(target, "ab") as writer, patch.object(replay, "read", opening):
                    start = time.monotonic()
                    answer = reader.at("1", 100)
                    self.assertLess(time.monotonic() - start, reader.timeout)
                # Each read stops at the size captured before the write.
                self.assertEqual(len(writes), 1)
                self.assertEqual(answer["state"], "ok", answer)
                self.assertEqual(answer.get("bids"), [(0.25, 3)])
                self.assertEqual(reader.at("1", 100), answer)

    def test_live_appends(self):
        from polywitness.tape import replay

        for api in (False, True):
            for count, loss in (
                (0, False),
                (1, False),
                (2, False),
                (3, False),
                (1, True),
                (2, True),
                (8, False),
            ):
                with self.subTest(api=api, count=count, loss=loss):
                    root = self.root / f"{api}-{count}-{loss}"
                    current, following = self.following_hour(
                        root, dict(v=FORMAT_VERSION, type="watermark", t=HOUR + 1)
                    )
                    client = Recording(root)
                    reader = client.replay
                    if api:
                        tape = Tape(load()["tape"], clock=lambda: HOUR + 100)
                        self.assertEqual(tape.at("1", 100).get("reason"), "aged_out")
                        client = API(tape, reader)
                    writes = []

                    def opening(path, **kwargs):
                        if path == current and len(writes) < count:
                            when = HOUR + 10 + len(writes)
                            row = dict(v=FORMAT_VERSION, type="watermark", t=when)
                            if loss and len(writes) + 1 == count:
                                row = gap(50, when, 1, "recorder_overflow")
                            append(following, [row])
                            writes.append(row)
                        return read(path, **kwargs)

                    start = time.monotonic()
                    with (
                        patch.object(replay, "read", opening),
                        patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
                    ):
                        answer = client.get("book_at", {"asset": "1", "t": 100})
                    self.assertLess(time.monotonic() - start, reader.timeout)
                    self.assertEqual(len({call.args[3] for call in attempts.call_args_list}), 1)
                    # The following hour only grew after its prefix was scanned,
                    # so the answer is the recording as of that prefix.
                    self.assertEqual(answer["state"], "ok", answer)
                    self.assertEqual(answer.get("bids"), [(0.25, 3)])
                    self.assertEqual(answer.get("asks"), [(0.75, 5)])
                    self.assertEqual(len(writes), min(1, count))
                    self.assertEqual(attempts.call_count, 1)
                    later = reader.at("1", 100)
                    if any(row["type"] == "gap" for row in writes):
                        self.assertEqual(later.get("reason"), "recorder_overflow")
                    else:
                        self.assertEqual(later, answer)

    def test_new_anchor_after_prior(self):
        from polywitness.tape import replay

        t = HOUR + 100
        for scenario in (
            "current read",
            "previous read",
            "archive previous",
            "remove previous",
            "remove following",
            "restore following late",
        ):
            with self.subTest(scenario=scenario):
                root = self.root / scenario
                previous, current = self.following_hour(
                    root, dict(v=FORMAT_VERSION, type="watermark", t=t)
                )
                checkpoint, mark = read(previous)
                previous.unlink()
                append(previous, [dict(checkpoint, t=HOUR - 100), dict(mark, t=HOUR - 1)])
                fresh = dict(
                    checkpoint, t=t, book=dict(checkpoint["book"], bids=[(0.375, 7.5)])
                )
                following = segment(root, t + HOUR)
                if "following" in scenario:
                    append(following, [dict(mark, t=t + HOUR)])
                calls = []

                def opening(path, **kwargs):
                    if path == following:
                        yield from read(path, **kwargs)
                        return
                    calls.append(path)
                    if path == current and calls.count(current) == 2:
                        if scenario != "previous read":
                            self.regrow(current, [fresh])
                        if scenario == "archive previous":
                            archive_old(root, HOUR, 0)
                        if scenario == "remove previous":
                            previous.unlink()
                        if "following" in scenario:
                            following.unlink()
                    elif scenario == "restore following late" and calls.count(current) == 3:
                        # The retry already looked this hour up and found it missing.
                        append(following, [dict(mark, t=t + HOUR)])
                    for row in read(path, **kwargs):
                        if (
                            path == previous
                            and scenario == "previous read"
                            and row["type"] == "checkpoint"
                        ):
                            self.regrow(current, [fresh])
                        yield row

                reader = Replay(root)
                with patch.object(replay, "read", opening):
                    answer = reader.at("1", t)
                self.assertEqual(calls, [current, previous, current, current])
                if scenario == "remove previous" or "following" in scenario:
                    self.assertEqual(
                        answer, dict(t=t, state="unavailable", reason="invalid_recording")
                    )
                    self.assertFalse(reader.cache)
                else:
                    self.assertEqual(answer["state"], "ok", answer)
                    self.assertEqual(answer["bids"], [(0.375, 7.5)])
                    self.assertEqual(answer["asks"], [(0.75, 5)])
                    self.assertEqual(reader.cache["1", t, None][1], answer)
                    self.assertEqual(reader.at("1", t), answer)

    def test_three_hour_retry(self):
        from polywitness.tape import replay
        from polywitness.tape.book import Book

        for mode in (
            "absent",
            "stable",
            "move_previous",
            "lost_previous",
            "lost_following",
            "both_moved",
            "move_and_loss",
            "before_retry",
            "transient",
            "during_stamp",
            "new_following",
            "replacement_without_gap",
            "previous_before_retry",
        ):
            with self.subTest(mode=mode):
                root = self.root / mode
                previous, current, following = (segment(root, i * HOUR) for i in range(3))
                book = Book(
                    "1",
                    connected=True,
                    synced=True,
                    session="demo",
                    bids={0.42: 3},
                    asks={0.58: 6},
                )
                append(
                    previous,
                    [
                        dict(
                            v=FORMAT_VERSION,
                            t=HOUR - 50,
                            type="checkpoint",
                            state="ok",
                            asset="1",
                            book=book.snapshot(),
                        )
                    ],
                )
                append(current, [dict(v=FORMAT_VERSION, t=HOUR + 200, type="watermark")])
                loss = gap(HOUR + 50, 2 * HOUR + 10, 1, "recorder_overflow")
                if mode not in ("absent", "new_following", "previous_before_retry"):
                    append(following, [loss])
                reader = Replay(root)
                original = replay.stamp
                lookup = reader.lookup
                deadlines = []
                fired = []

                def move(path):
                    dest = root / "archive" / path.relative_to(root)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    path.replace(dest)

                def stamp(path, *args):
                    target = following if mode == "during_stamp" else previous
                    if path == target and not fired:
                        fired.append(True)
                        if mode in (
                            "lost_following",
                            "move_and_loss",
                            "transient",
                            "during_stamp",
                            "replacement_without_gap",
                        ):
                            following.unlink()
                        if mode == "replacement_without_gap":
                            append(
                                following,
                                [dict(v=FORMAT_VERSION, t=2 * HOUR + 10, type="watermark")],
                            )
                        if mode == "new_following":
                            append(following, [loss])
                        if mode == "both_moved":
                            move(following)
                        if mode in (
                            "move_previous",
                            "both_moved",
                            "move_and_loss",
                            "before_retry",
                            "previous_before_retry",
                            "replacement_without_gap",
                        ):
                            move(previous)
                        if mode == "lost_previous":
                            previous.unlink()
                        if mode in ("transient", "during_stamp"):
                            raise PermissionError("temporary")
                    return original(path, *args)

                def attempt(*args):
                    deadlines.append(args[3])
                    if len(deadlines) == 2:
                        if mode == "before_retry":
                            following.unlink()
                        if mode == "previous_before_retry":
                            segment(root / "archive", 0).unlink()
                            append(
                                current,
                                [
                                    dict(
                                        v=FORMAT_VERSION,
                                        t=HOUR + 10,
                                        type="checkpoint",
                                        state="ok",
                                        asset="1",
                                        book=book.snapshot(),
                                    )
                                ],
                            )
                    return lookup(*args)

                with (
                    patch.object(replay, "stamp", stamp),
                    patch.object(reader, "lookup", attempt),
                ):
                    result = reader.at("1", HOUR + 100)
                self.assertTrue(fired)
                self.assertLessEqual(len(deadlines), 2)
                self.assertEqual(len(set(deadlines)), 1)
                if mode == "absent":
                    self.assertEqual(result["state"], "ok")
                    self.assertTrue(reader.cache)
                else:
                    self.assertEqual(result["state"], "unavailable")
                    self.assertNotIn("bids", result)
                    self.assertFalse(reader.cache)
                    if mode in (
                        "stable",
                        "move_previous",
                        "both_moved",
                        "lost_following",
                        "new_following",
                    ):
                        self.assertEqual(result["reason"], "recorder_overflow")

    def test_repeated_archive_moves(self):
        from polywitness.tape import replay

        append(self.path, self.rows)
        archive = segment(self.root / "archive", 0)
        archive.parent.mkdir(parents=True)
        original = replay.stamp
        for count in (2, 4):
            with self.subTest(count=count):
                reader = Replay(self.root)
                moves = []

                def stamp(path, *args):
                    result = original(path, *args)
                    if len(moves) < count:
                        moves.append(path)
                        path.replace(archive if path == self.path else self.path)
                    return result

                with patch.object(replay, "stamp", stamp):
                    result = reader.at("1", 1)
                self.assertEqual(moves, [self.path, archive] * (count // 2))
                if count == 2:
                    self.assertEqual(result, self.tape.at("1", 1))
                else:
                    self.assertEqual(result["state"], "unavailable")
                    self.assertEqual(result.get("reason"), "segment_moved")
                    self.assertFalse(reader.cache)
                self.assertEqual(reader.at("1", 1)["state"], "ok")

    def test_session_in_both_query_orders(self):
        from polywitness.demo.generate import recording
        from polywitness.tape import replay
        from polywitness.tape.analyze import analyze

        rows = list(read(segment(recording(self.root / "seed"), 0)))
        for row in rows:
            for key in ("t", "start"):
                if key in row:
                    row[key] += HOUR
        (book,) = [
            row
            for row in rows
            if row["t"] == HOUR + 2000
            and row.get("asset") == "1"
            and row.get("event", {}).get("kind") == "book"
        ]
        seed = segment(self.root / "clean", HOUR)
        append(seed, rows)
        del book["session"]
        for prior in (False, True):
            with self.subTest(prior=prior):
                root = self.root / str(prior)
                path = segment(root / "archive", HOUR)
                append(path, rows)
                append(
                    segment(root / "archive", 0),
                    [dict(v=FORMAT_VERSION, t=1, type="watermark")],
                )
                reader = Recording(root)
                queries = [("1", 120), ("2", 2100), ("1", 2100)]
                with patch.object(replay, "read", wraps=replay.read) as scans:
                    if prior:
                        self.assertEqual(
                            reader.replay.at("1", 1).get("reason"), "invalid_recording"
                        )
                    for asset, when in queries * 3:
                        self.assertEqual(
                            reader.replay.at(asset, HOUR + when).get("reason"),
                            "invalid_recording",
                        )
                    self.assertEqual(scans.call_count, 1)
                self.assertEqual(analyze(root)["reason"], "invalid_recording")
                with self.assertRaisesRegex(ValueError, "invalid_recording"):
                    reader.get("health")
                path.write_bytes(seed.read_bytes())
                self.assertEqual(reader.get("health")["assets"], 2)
                self.assertEqual(analyze(root)["status"], "complete")
                for asset, when in queries:
                    self.assertEqual(reader.replay.at(asset, HOUR + when)["state"], "ok")

    def trade_fixture(self):
        def event(kind, t=1, **fields):
            return dict(
                v=FORMAT_VERSION,
                t=t,
                type="event",
                asset="1",
                event=dict(kind=kind),
                state="ok",
                previous="ok",
                **fields,
            )

        good = [
            event("up"),
            event("retire"),
            event("timer", session=None),
            event("timer", session=""),
        ]
        append(self.path, good)
        self.assertEqual(list(read(self.path)), good)
        row = event("last_trade_price", t=HOUR + 1, session="s", bba=None)
        row["event"].update(price=0.4, size=1)
        return segment(self.root / "archive", HOUR), row

    def test_trade_analysis(self):
        from polywitness.tape.analyze import analyze

        path, row = self.trade_fixture()
        before = analyze(self.root)
        self.assertEqual(before["status"], "complete")
        self.assertEqual(before["rows"]["event"], 4)
        append(path, [row])
        failed = analyze(self.root)
        self.assertEqual(failed["reason"], "invalid_recording")
        self.assertEqual(failed["status"], "incomplete")
        self.assertEqual(failed["rows"], before["rows"])
        path.unlink()
        row["event"]["asset_id"] = "1"
        append(path, [row])
        repaired = analyze(self.root)
        self.assertEqual(repaired["status"], "complete")
        self.assertEqual(repaired["rows"]["event"], 5)

    def test_event_exceptions_and_filtered_trade(self):
        from polywitness.tape.analyze import analyze
        from polywitness.tape.recorder import encode

        path, row = self.trade_fixture()
        append(path, [row])
        self.assertIn(b'"type":"event"', encode(row))
        reader = Recording(self.root)
        for time_ms in (1, HOUR + 1):
            self.assertEqual(reader.replay.at("1", time_ms).get("reason"), "invalid_recording")
        self.assertEqual(analyze(self.root)["reason"], "invalid_recording")
        with self.assertRaisesRegex(ValueError, "invalid_recording"):
            reader.get("trades", {"asset": "1"})
        path.unlink()
        row["event"]["asset_id"] = "1"
        append(path, [row])
        self.assertEqual(len(reader.get("trades", {"asset": "1"})), 1)

    def archived_hour(self, root, hour, *rows):
        self.following_hour(root, *rows)
        archive = segment(root / "archive", hour)
        archive.parent.mkdir(parents=True)
        segment(root, hour).replace(archive)
        return archive

    def test_archive_read_again(self):
        import errno
        from collections import OrderedDict
        from itertools import product

        from polywitness.tape import replay

        for hour, failures in product((0, HOUR), (1, 2)):
            with (
                self.subTest(hour=hour, failures=failures),
                patch.object(replay, "_archives", OrderedDict()) as cache,
            ):
                root = self.root / f"{hour}-{failures}"
                mark = dict(v=FORMAT_VERSION, t=HOUR + 5, type="watermark")
                archive = self.archived_hour(root, hour, mark)
                reader = Replay(root)
                reads = []

                def opening(path, **kwargs):
                    if path == archive:
                        reads.append(path)
                        if len(reads) <= failures:
                            raise BlockingIOError(errno.EAGAIN, "temporarily unavailable")
                    return read(path, **kwargs)

                with patch.object(replay, "read", opening):
                    result = reader.at("1", 100)
                self.assertEqual(len(reads), 2)
                self.assertIsNone(reader.pending)
                if failures == 1:
                    self.assertEqual(result["state"], "ok", result)
                    self.assertEqual(result.get("bids"), [(0.25, 3)])
                    self.assertEqual(result.get("asks"), [(0.75, 5)])
                else:
                    self.assertEqual(
                        result, dict(t=100, state="unavailable", reason="recorder_busy")
                    )
                    self.assertFalse(cache)
                    self.assertFalse(reader.cache)
                    self.assertFalse(any(path == archive for path, _ in reader.gap_cache))
                self.assertEqual(Replay(root).at("1", 100)["state"], "ok")

    def test_shared_archive_failure(self):
        from concurrent.futures import ThreadPoolExecutor

        from polywitness.tape import replay

        claim = replay.claim_scan
        for stage in ("success", "sharing", "move", "early close"):
            with self.subTest(stage=stage):
                root = self.root / stage
                archive = self.archived_hour(
                    root, 0, dict(v=FORMAT_VERSION, t=HOUR + 5, type="watermark")
                )
                leader, waiter = Replay(root, 5), Replay(root, 5)
                started, joined = threading.Event(), threading.Event()
                shared = []

                def joining(key):
                    ready, first, prior = claim(key)
                    if not first and not ready.done() and not joined.is_set():
                        shared.append(ready)
                        joined.set()
                    return ready, first, prior

                def opening(path, **kwargs):
                    if path != archive or started.is_set():
                        yield from read(path, **kwargs)
                        return
                    started.set()
                    self.assertTrue(joined.wait(3))
                    if stage == "sharing":
                        raise PermissionError("sharing violation")
                    for row in read(path, **kwargs):
                        if stage == "early close" and row["type"] == "checkpoint":
                            row = dict(row, state="dirty")
                        yield row
                    if stage == "move":
                        append(path, [dict(v=FORMAT_VERSION, t=110, type="watermark")])

                with (
                    patch.object(replay, "read", opening),
                    patch.object(replay, "claim_scan", joining),
                    patch.object(waiter, "lookup", wraps=waiter.lookup) as attempts,
                    ThreadPoolExecutor(2) as pool,
                ):
                    first = pool.submit(leader.at, "1", 100)
                    self.assertTrue(started.wait(2))
                    second = pool.submit(waiter.at, "1", 100)
                    a, b = first.result(5), second.result(5)
                self.assertEqual(len(shared), 1)
                self.assertEqual(b["state"], "ok", b)
                self.assertEqual(b["bids"], [(0.25, 3)])
                self.assertEqual(b["asks"], [(0.75, 5)])
                self.assertEqual(attempts.call_count, 1 if stage == "success" else 2)
                if stage == "early close":
                    self.assertEqual(a.get("reason"), "checkpoint_state")
                else:
                    self.assertEqual(a, b)
                if stage == "sharing":
                    self.assertIsInstance(shared[0].exception(), PermissionError)
                if stage == "move":
                    self.assertIsInstance(shared[0].exception(), replay.SegmentMoved)
                self.assertEqual(Replay(root).at("1", 100), b)

    def shared_hour(self, root, *gaps):
        current, following = self.following_hour(root)
        following.unlink()
        checkpoint, mark = read(current)
        archive = segment(root / "archive", HOUR)
        rows = [dict(checkpoint, t=HOUR + 1), dict(mark, t=HOUR + 101)]
        append(archive, [*rows, *gaps])
        return archive, rows

    def test_cached_views_after_append(self):
        from polywitness.tape import replay

        inside = gap(HOUR + 150, HOUR + 160, 1, "disk_floor")
        archive, _ = self.shared_hour(self.root, inside)
        self.assertEqual(Replay(self.root).at("1", HOUR + 100)["state"], "ok")
        added = []

        def opening(path, **kwargs):
            if path == self.path and not added:
                added.append(path)
                append(archive, [gap(150, HOUR + 161, 2, "recorder_overflow")])
            yield from read(path, **kwargs)

        # The completed shared scan supplies a full list. The newer gap
        # index extends only its backdated view before the answer is cached.
        with patch.object(replay, "read", opening):
            answer = self.replay.at("1", 100)
        self.assertEqual(added, [self.path])
        self.assertEqual(answer["state"], "ok")
        self.assertEqual(answer["bids"], [(0.25, 3)])
        self.assertEqual(answer["asks"], [(0.75, 5)])
        with patch.object(replay, "unchanged", side_effect=PermissionError("metadata")) as hit:
            retry = self.replay.at("1", 100)
        hit.assert_called_once()
        self.assertEqual(retry, answer)
        self.assertEqual(len(self.replay.cache), 1)

    def test_shared_archive_gap(self):
        import errno
        from concurrent.futures import ThreadPoolExecutor
        from itertools import product

        from polywitness.tape import replay

        claim = replay.claim_scan
        for signal, start in product(
            ("move", "io", "published", "late", "remove"), (HOUR - 50, HOUR + 50)
        ):
            with self.subTest(signal=signal, start=start):
                root = self.root / signal / str(start)
                hazard = gap(start, HOUR + 120, 4, "recorder_overflow")
                archive, clean = self.shared_hour(root, hazard)
                leader, waiter = Replay(root, 5), Replay(root, 5)
                started, joined = threading.Event(), threading.Event()
                shared = []

                def joining(key):
                    ready, first, prior = claim(key)
                    if key[0] == archive and not first and not joined.is_set():
                        shared.append(ready.done())
                        joined.set()
                    return ready, first, prior

                def replace():
                    new = archive.with_name("new.gz")
                    append(new, clean)
                    new.replace(archive)

                def opening(path, **kwargs):
                    if not started.is_set():
                        started.set()
                        yield from read(path, **kwargs)
                        if signal != "late":
                            self.assertTrue(joined.wait(3))
                        if signal in ("move", "io"):
                            replace()
                        if signal == "io":
                            raise PermissionError(errno.EACCES, "interrupted after gap")
                        return
                    if signal in ("published", "late"):
                        replace()
                    if signal == "remove":
                        archive.unlink()
                    yield from read(path, **kwargs)

                with (
                    patch.object(replay, "claim_scan", joining),
                    patch.object(replay, "read", opening),
                    ThreadPoolExecutor(2) as pool,
                ):
                    first = pool.submit(leader.at, "1", HOUR + 100)
                    self.assertTrue(started.wait(2))
                    if signal == "late":
                        first.result(5)
                    second = pool.submit(waiter.at, "1", HOUR + 100)
                    answers = first.result(5), second.result(5)
                self.assertEqual(shared, [signal == "late"])
                for reader, answer in zip((leader, waiter), answers, strict=True):
                    self.assertEqual(answer["state"], "unavailable", answer)
                    self.assertIn(
                        answer.get("reason"), ("invalid_recording", "recorder_overflow")
                    )
                    self.assertNotIn("bids", answer)
                    self.assertNotIn("asks", answer)
                    self.assertFalse(reader.cache)
                fresh = Replay(root).at("1", HOUR + 100)
                if signal == "remove":
                    self.assertEqual(fresh.get("reason"), "missing_file")
                else:
                    self.assertEqual(fresh["state"], "ok")

    def test_abandoned_scans(self):
        from polywitness.tape import replay

        self.shared_hour(self.root)

        def abandoned(key):
            ready = replay.GapScan()
            ready.set_exception(replay.ScanAbandoned())
            return ready, False, None

        for t in (100, HOUR + 100):
            with (
                self.subTest(t=t),
                patch.object(replay, "claim_scan", side_effect=abandoned) as scans,
            ):
                reader = Replay(self.root)
                self.assertEqual(
                    reader.at("1", t), dict(t=t, state="unavailable", reason="recorder_busy")
                )
                self.assertEqual(scans.call_count, 4)
                self.assertFalse(reader.cache)
                self.assertIsNone(reader.pending)

    def test_archive_waiter_budgets(self):
        from concurrent.futures import ThreadPoolExecutor

        from polywitness.tape import replay

        claim = replay.claim_scan
        for stage in ("leader", "waiter", "gap scan", "gap loss", "early close"):
            with self.subTest(stage=stage):
                root = self.root / stage
                hazard = (
                    [gap(50, HOUR + 120, 4, "recorder_overflow")] if stage == "gap loss" else []
                )
                archive, clean = self.shared_hour(root, *hazard)
                leader = Replay(root, 3 if stage in ("waiter", "early close") else 0.35)
                waiter = Replay(root, 0.1 if stage == "waiter" else 2.5)
                started, joined = threading.Event(), threading.Event()
                calls = []

                def joining(key):
                    ready, first, prior = claim(key)
                    if not first and not ready.done():
                        joined.set()
                    return ready, first, prior

                def opening(path, **kwargs):
                    if path != archive:
                        yield from read(path, **kwargs)
                        return
                    calls.append(path)
                    if len(calls) == 1:
                        started.set()
                        self.assertTrue(joined.wait(2))
                        if stage == "early close":
                            yield dict(clean[0], state="dirty")
                            return
                        if hazard:
                            yield from read(path, **kwargs)
                            path.unlink()
                            append(path, clean)
                        time.sleep(0.4)
                    elif stage == "early close" and len(calls) == 2:
                        raise PermissionError("single read failure after peer closed")
                    yield from read(path, **kwargs)

                with (
                    patch.object(replay, "claim_scan", joining),
                    patch.object(replay, "read", opening),
                    ThreadPoolExecutor(1) as pool,
                ):
                    first = pool.submit(leader.at, "1", HOUR + 100)
                    self.assertTrue(started.wait(2))
                    start = time.monotonic()
                    other = waiter.at("1", 100 if stage.startswith("gap") else HOUR + 100)
                    elapsed = time.monotonic() - start
                    result = first.result(4)
                self.assertTrue(joined.is_set())
                if stage == "waiter":
                    self.assertEqual(result["state"], "ok")
                    self.assertEqual(other.get("reason"), "recorder_deadline")
                    self.assertGreaterEqual(elapsed, waiter.timeout - 0.01)
                    self.assertFalse(waiter.cache)
                    self.assertEqual(waiter.at("1", HOUR + 100), result)
                    continue
                reason = "checkpoint_state" if stage == "early close" else "recorder_deadline"
                self.assertEqual(result.get("reason"), reason)
                self.assertFalse(leader.cache)
                self.assertLess(elapsed, waiter.timeout)
                if hazard:
                    self.assertEqual(other.get("reason"), "recorder_overflow")
                    self.assertFalse(waiter.cache)
                else:
                    self.assertEqual(other["state"], "ok", other)
                    self.assertEqual(other["bids"], [(0.25, 3)])
                    self.assertEqual(other["asks"], [(0.75, 5)])
                    self.assertEqual(len(calls), 3 if stage == "early close" else 2)
                    self.assertEqual(len(waiter.cache), 1)

    def test_archive_admission_busy(self):
        from collections import OrderedDict

        from polywitness.tape import replay

        archive = self.archived_hour(self.root, 0)
        other = segment(self.root / "archive", 2 * HOUR)
        append(other, [dict(v=FORMAT_VERSION, t=2 * HOUR, type="watermark")])
        with (
            patch.object(replay, "_archives", OrderedDict()),
            patch.object(replay, "ARCHIVE_LIMIT", 1),
            patch.object(self.replay, "lookup", wraps=self.replay.lookup) as attempts,
        ):
            ready, _, _ = replay.claim_scan((other, replay.stamp(other)))
            result = self.replay.at("1", 100)
            self.assertEqual(result, dict(t=100, state="unavailable", reason="recorder_busy"))
            self.assertEqual(attempts.call_count, 1)
            self.assertFalse(self.replay.cache)
            ready.set_result(replay.GapIndex([]))
            self.assertEqual(self.replay.at("1", 100)["state"], "ok")
            self.assertIn((archive, replay.stamp(archive)), replay._archives)

    def test_cached_deadline(self):
        from polywitness.tape import replay

        append(self.path, self.rows)
        expected = self.replay.at("1", 1)
        key = ("1", 1, None)
        entry = self.replay.cache[key]
        unchanged = replay.unchanged

        def delayed(*args):
            self.assertTrue(unchanged(*args))
            time.sleep(0.18)
            return True

        self.replay.timeout = 0.15
        with patch.object(replay, "unchanged", delayed):
            result = self.replay.at("1", 1)
        self.assertEqual(result, dict(t=1, state="unavailable", reason="recorder_deadline"))
        self.assertIs(self.replay.cache.get(key), entry)
        with patch.object(replay, "read", side_effect=AssertionError("cache miss")):
            self.assertEqual(self.replay.at("1", 1), expected)

    def test_file_timeout(self):
        import errno
        from itertools import product

        from polywitness.tape import replay

        for archived, hour, failures in product((False, True), (0, HOUR), (1, 2)):
            with self.subTest(archived=archived, hour=hour, failures=failures):
                root = self.root / f"{archived}-{hour}-{failures}"
                mark = dict(v=FORMAT_VERSION, t=HOUR + 5, type="watermark")
                if archived:
                    target = self.archived_hour(root, hour, mark)
                else:
                    self.following_hour(root, mark)
                    target = segment(root, hour)
                reader = Replay(root, 3)
                calls = []

                def opening(path, **kwargs):
                    if path == target:
                        calls.append(path)
                        if len(calls) <= failures:
                            raise OSError(errno.ETIMEDOUT, "slow file")
                    return read(path, **kwargs)

                with patch.object(replay, "read", opening):
                    answer = reader.at("1", 100)
                self.assertEqual(len(calls), 2)
                self.assertIsNone(reader.pending)
                if failures == 1:
                    self.assertEqual(answer["state"], "ok")
                    self.assertEqual(answer["bids"], [(0.25, 3)])
                    self.assertEqual(answer["asks"], [(0.75, 5)])
                    self.assertEqual(len(reader.cache), 1)
                else:
                    self.assertEqual(
                        answer, dict(t=100, state="unavailable", reason="recorder_busy")
                    )
                    self.assertFalse(reader.cache)
                    self.assertNotIn((target, replay.stamp(target)), replay._archives)
                    self.assertFalse(any(path == target for path, _ in reader.gap_cache))
                self.assertEqual(
                    Replay(root, 0).at("1", 100).get("reason"), "recorder_deadline"
                )

    def test_expired_request_budget(self):
        from polywitness.http import request_deadline

        token = request_deadline.set(time.monotonic() - 1)
        try:
            with patch.object(self.replay, "lookup") as lookup:
                answer = self.replay.at("1", 100)
            lookup.assert_not_called()
            self.assertEqual(
                answer, dict(t=100, state="unavailable", reason="recorder_deadline")
            )
        finally:
            request_deadline.reset(token)

    def test_cached_file_timeout(self):
        import errno

        from polywitness.tape import replay

        append(self.path, self.rows)
        expected = self.replay.at("1", 1)
        key = "1", 1, None
        saved = self.replay.cache[key]
        with (
            patch.object(replay, "unchanged", side_effect=OSError(errno.ETIMEDOUT, "metadata")),
            patch.object(self.replay, "lookup", wraps=self.replay.lookup) as attempts,
        ):
            answer = self.replay.at("1", 1)
        self.assertEqual(answer, expected)
        self.assertEqual(attempts.call_count, 2)
        self.assertIsNot(self.replay.cache[key], saved)

    def test_shared_file_timeout(self):
        import errno
        from concurrent.futures import ThreadPoolExecutor

        from polywitness.tape import replay

        claim = replay.claim_scan
        for hour in (0, HOUR):
            with self.subTest(hour=hour):
                root = self.root / str(hour)
                target = self.archived_hour(
                    root, hour, dict(v=FORMAT_VERSION, t=HOUR + 5, type="watermark")
                )
                leader, waiter = Replay(root, 5), Replay(root, 5)
                joined = [threading.Event(), threading.Event()]
                ready_list = []
                reads = []
                started = threading.Event()

                def joining(key):
                    ready, first, prior = claim(key)
                    if key[0] == target and not first and not ready.done():
                        ready_list.append(ready)
                        joined[len(ready_list) - 1].set()
                    return ready, first, prior

                def opening(path, **kwargs):
                    if path == target:
                        reads.append(path)
                        started.set()
                        self.assertTrue(joined[len(reads) - 1].wait(3))
                        raise OSError(errno.ETIMEDOUT, "archive read")
                    return read(path, **kwargs)

                with (
                    patch.object(replay, "claim_scan", joining),
                    patch.object(replay, "read", opening),
                    ThreadPoolExecutor(2) as pool,
                ):
                    first = pool.submit(leader.at, "1", 100)
                    self.assertTrue(started.wait(2))
                    second = pool.submit(waiter.at, "1", 100)
                    answers = first.result(6), second.result(6)
                self.assertEqual([r.get("reason") for r in answers], ["recorder_busy"] * 2)
                self.assertEqual(
                    [f.exception().errno for f in ready_list], [errno.ETIMEDOUT] * 2
                )
                self.assertFalse(leader.cache)
                self.assertFalse(waiter.cache)

    def test_archive_io_retry(self):
        import errno
        from collections import OrderedDict
        from itertools import product

        from polywitness.tape import replay

        errors = (
            (OSError, errno.EIO),
            (PermissionError, errno.EIO),
            (PermissionError, errno.EACCES),
        )
        for hour, (error, code) in product((HOUR, 0), errors):
            for failures in (1, 2):
                with (
                    self.subTest(hour=hour, error=error, code=code, failures=failures),
                    patch.object(replay, "_archives", OrderedDict()) as cache,
                ):
                    root = self.root / str(hour) / error.__name__ / f"{code}-{failures}"
                    archive = self.archived_hour(
                        root, hour, gap(50, HOUR + 5, 1, "recorder_overflow")
                    )
                    reader = Replay(root)
                    scans = []

                    def opening(path, **kwargs):
                        if path == archive:
                            scans.append(path)
                            if len(scans) <= failures:
                                raise error(code, "temporary read failure")
                        return read(path, **kwargs)

                    with patch.object(replay, "read", opening):
                        answer = reader.at("1", 100)
                        reason = "recorder_overflow" if failures == 1 else "recorder_busy"
                        self.assertEqual(answer.get("reason"), reason)
                        self.assertEqual(answer["state"], "unavailable")
                        self.assertNotIn("bids", answer)
                        self.assertEqual(len(scans), 2)
                        self.assertFalse(reader.cache)
                        self.assertIsNone(reader.pending)
                        if failures == 2:
                            self.assertFalse(cache)
                            if hour == HOUR:
                                self.assertFalse(reader.gap_cache)
                            else:
                                self.assertFalse(
                                    any(path == archive for path, _ in reader.gap_cache)
                                )
                        for client in (reader, Replay(root)):
                            self.assertEqual(
                                client.at("1", 100).get("reason"), "recorder_overflow"
                            )
                        # A verified requested hour still supplies rows for each
                        # reconstruction. Only the following index replaces a read.
                        expected = failures + 1 if hour == HOUR else 4
                        self.assertEqual(len(scans), expected)

    def test_busy_archive_stamp(self):
        from polywitness.tape import replay

        self.following_hour(self.root, gap(50, HOUR + 5, 1, "recorder_overflow"))
        archive_old(self.root, 2 * HOUR, 0)
        with patch.object(replay, "stamp", side_effect=PermissionError("busy")) as attempts:
            result = self.replay.at("1", 100)
        self.assertEqual(result, dict(t=100, state="unavailable", reason="recorder_busy"))
        self.assertEqual(attempts.call_count, 2)
        self.assertFalse(self.replay.cache)
        self.assertEqual(self.replay.at("1", 100).get("reason"), "recorder_overflow")

    def test_archive_decode_cache(self):
        import gzip
        from collections import OrderedDict
        from itertools import product

        from polywitness.tape import replay

        kinds = ("bad gzip", "malformed JSON", "missing session", "wrong version")
        for hour, kind in product((HOUR, 0), kinds):
            with (
                self.subTest(hour=hour, kind=kind),
                patch.object(replay, "_archives", OrderedDict()) as cache,
            ):
                root = self.root / str(hour) / kind
                archive = self.archived_hour(
                    root, hour, gap(50, HOUR + 5, 1, "recorder_overflow")
                )
                reason = "invalid_recording"
                if kind == "bad gzip":
                    archive.write_bytes(b"not gzip")
                elif kind == "malformed JSON":
                    with gzip.open(archive, "ab") as stream:
                        stream.write((b'{"v":%d,"type":broken}\n' % FORMAT_VERSION))
                elif kind == "missing session":
                    append(
                        archive,
                        [
                            dict(
                                v=FORMAT_VERSION,
                                type="event",
                                t=hour + 110,
                                asset="1",
                                event=dict(kind="timer"),
                                state="ok",
                                previous="ok",
                            )
                        ],
                    )
                else:
                    append(
                        archive, [dict(v=FORMAT_VERSION + 1, type="watermark", t=hour + 110)]
                    )
                    reason = "format_version"
                reader = Replay(root)
                with patch.object(replay, "read", wraps=read) as scans:
                    for client in (reader, reader, Replay(root)):
                        answer = client.at("1", 100)
                        self.assertEqual(answer.get("reason"), reason)
                        self.assertNotIn("bids", answer)
                        self.assertFalse(client.cache)
                    if hour == HOUR:
                        self.assertEqual(scans.call_count, 1)
                    self.assertEqual(sum(c.args[0] == archive for c in scans.call_args_list), 1)
                    self.assertEqual(len(cache), 1)
                    self.assertEqual(next(iter(cache.values())).result().error, reason)

    def test_transient_catalogue(self):
        from polywitness.tape import recorder

        append(segment(self.root / "archive", 0), self.rows)
        original = recorder.read
        for error in (
            PermissionError,
            BlockingIOError,
            FileNotFoundError,
            TimeoutError,
            OSError,
        ):
            with self.subTest(error=error):
                reader = Recording(self.root)
                attempts = []

                def once(*args, **kwargs):
                    attempts.append(True)
                    if len(attempts) == 1:
                        raise error("temporary")
                    return original(*args, **kwargs)

                with patch.object(recorder, "read", once):
                    with self.assertRaises((OSError, ValueError)):
                        reader.get("health")
                    self.assertIsNone(reader.loading)
                    for _ in range(2):
                        try:
                            health = reader.get("health")
                        except ValueError as exc:
                            self.fail(f"a passing error was kept: {exc}")
                        self.assertEqual(health["assets"], 1)
                    self.assertEqual(len(attempts), 2)

    def test_transient_during_cached_gap_check(self):
        from polywitness.tape import replay

        t = self.before_disconnect()
        following = segment(self.root, HOUR)
        original = replay.change_time
        for action in ("remove", "replace", "same"):
            with self.subTest(action=action):
                following.unlink(missing_ok=True)
                append(following, self.rows)
                reader = Replay(self.root)
                self.assertEqual(reader.at("1", t)["state"], "stale_conn")
                entered = []

                def interrupt(path, info):
                    if path == following and not entered:
                        entered.append(True)
                        following.unlink()
                        if action == "same":
                            append(following, self.rows)
                        if action == "replace":
                            append(
                                following,
                                [dict(v=FORMAT_VERSION, type="watermark", t=HOUR + 1000)],
                            )
                        raise PermissionError("temporary")
                    return original(path, info)

                with patch.object(replay, "change_time", interrupt):
                    result = reader.at("1", t)
                self.assertTrue(entered)
                if action == "same":
                    self.assertEqual(result["state"], "stale_conn")
                else:
                    self.assertEqual(result["state"], "unavailable")
                    self.assertNotIn("bids", result)
                    self.assertFalse(reader.cache)
