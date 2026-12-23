import gzip
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polywitness.config import load
from polywitness.tape import recorder
from polywitness.tape.core import Tape
from polywitness.tape.recorder import FORMAT_VERSION, Recorder, encode, gap, read, segment
from polywitness.tape.replay import Replay

from .helpers import snapshot


def watermark(t):
    return dict(v=FORMAT_VERSION, t=t, type="watermark")


class ParkedQueue(queue.Queue):
    """Let the test decide when a timed queue wait receives another item."""

    def __init__(self):
        super().__init__()
        self.waiting = threading.Event()

    def get(self, block=True, timeout=None):
        if timeout is not None:
            self.waiting.set()
            return super().get(block=True)
        return super().get(block=block, timeout=timeout)


class Batching(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = load(env={})["tape"]
        self.writer = Recorder(self.root, self.cfg, capacity=2048, free=lambda _: 10**12)
        self.addCleanup(self.writer.close)

    def test_batch_drained_on_stop(self):
        writer = self.writer
        writer.queue = ParkedQueue()
        rows = [watermark(1), watermark(2)]
        writer.start()
        try:
            writer.put(rows[0])
            self.assertTrue(writer.queue.waiting.wait(5), "writer did not wait for another row")
            writer.put(rows[1])
        finally:
            writer.stop()
        path = segment(self.root, 0)
        self.assertEqual(gzip.decompress(path.read_bytes()), b"".join(map(encode, rows)))
        with path.open("rb") as raw:
            import zlib

            member = zlib.decompressobj(31)
            member.decompress(raw.read())
            self.assertTrue(member.eof)
            self.assertEqual(member.unused_data, b"")

    def test_urgent_rows_flush_without_another_input(self):
        for kind, preceded in (("start", False), ("gap", False), ("gap", True)):
            with (
                self.subTest(kind=kind, preceded=preceded),
                tempfile.TemporaryDirectory() as tmp,
            ):
                writer = Recorder(tmp, self.cfg, free=lambda _: 10**12)
                writer.queue = ParkedQueue()
                flushed = threading.Event()
                batches = []
                original = writer.flush

                def flush(rows):
                    batches.append(list(rows))
                    original(rows)
                    flushed.set()

                writer.flush = flush
                writer.start()
                try:
                    if preceded:
                        writer.put(watermark(1))
                        self.assertTrue(writer.queue.waiting.wait(5))
                    urgent = (
                        dict(watermark(2), type="start")
                        if kind == "start"
                        else gap(2, 2, 1, "reader_overflow")
                    )
                    writer.put(urgent)
                    self.assertTrue(flushed.wait(5), "urgent row remained in the batch")
                finally:
                    writer.stop()
                self.assertEqual(batches[0], ([watermark(1)] if preceded else []) + [urgent])
                self.assertIn(urgent, list(read(segment(tmp, 0))))

    def test_quiet_feed_flushes_on_real_clock(self):
        flushed = threading.Event()
        original = self.writer.flush

        def flush(rows):
            original(rows)
            flushed.set()

        self.writer.flush = flush
        self.writer.start()
        try:
            self.writer.put(watermark(1))
            self.assertTrue(flushed.wait(5), "quiet batch was never written")
            self.assertEqual(list(read(segment(self.root, 0))), [watermark(1)])
        finally:
            self.writer.stop()

    def test_full_batch_flushes_before_shutdown(self):
        flushed = threading.Event()
        batches = []
        self.writer.queue = ParkedQueue()
        original = self.writer.flush

        def flush(rows):
            batches.append(list(rows))
            original(rows)
            flushed.set()

        self.writer.flush = flush
        rows = [watermark(t) for t in range(1024)]
        for row in rows:
            self.writer.put(row)
        self.writer.start()
        try:
            self.assertTrue(flushed.wait(5))
            self.assertEqual(batches[0], rows)
        finally:
            self.writer.stop()
        self.assertEqual(list(read(segment(self.root, 0))), rows)

    def test_deadline_is_from_first_row(self):
        clock = SimpleNamespace(now=100.0)
        clock.monotonic = lambda: clock.now
        timeouts = []
        flushed = []

        class ScriptedQueue:
            def get(self, block=True, timeout=None):
                if not timeouts and timeout is None:
                    timeouts.append(None)
                    return [watermark(1)]
                if len(timeouts) == 1:
                    timeouts.append(timeout)
                    clock.now += 0.4
                    return [watermark(2)]
                if len(timeouts) == 2:
                    timeouts.append(timeout)
                    raise queue.Empty
                return None

        self.writer.queue = ScriptedQueue()
        self.writer.flush = lambda rows: flushed.append(rows)
        with patch.object(recorder, "time", clock):
            self.writer._run()
        self.assertEqual(flushed, [[watermark(1), watermark(2)]])
        self.assertAlmostEqual(timeouts[1], 0.5)
        self.assertAlmostEqual(timeouts[2], 0.1)

    def test_overflow_pair_at_batch_limit(self):
        writer = self.writer
        writer.queue = ParkedQueue()
        rows = [watermark(t) for t in range(1023)]
        overflow = gap(1023, 1023, 1, "recorder_overflow")
        last = watermark(1024)
        for row in rows:
            writer.queue.put([row])
        writer.queue.put([overflow, last])
        batches = []
        original = writer.flush

        def flush(batch):
            batches.append(list(batch))
            original(batch)

        writer.flush = flush
        writer.start()
        writer.stop()
        self.assertEqual(batches, [rows + [overflow], [last]])
        self.assertEqual(list(read(segment(self.root, 0))), rows + [overflow, last])

    def test_arrival_after_timeout_is_kept_for_next_batch(self):
        clock = SimpleNamespace(now=100.0)
        clock.monotonic = lambda: clock.now
        flushed = []

        class ScriptedQueue:
            def __init__(self):
                self.step = 0

            def get(self, block=True, timeout=None):
                self.step += 1
                if self.step == 1:
                    return [watermark(1)]
                if self.step == 2:
                    clock.now += timeout
                    raise queue.Empty
                if self.step == 3:
                    return [watermark(2)]
                return None

        self.writer.queue = ScriptedQueue()
        self.writer.flush = lambda rows: flushed.append(rows)
        with patch.object(recorder, "time", clock):
            self.writer._run()
        self.assertEqual(flushed, [[watermark(1)], [watermark(2)]])

    def test_abrupt_exit_then_restart_marks_missing_period(self):
        self.writer.close()
        script = r"""
import json, os, queue, sys, threading
from polywitness.config import load
from polywitness.tape.core import Tape
from polywitness.tape.recorder import FORMAT_VERSION, Recorder
from tests.tape.helpers import Capture, change, snapshot
cfg = load(env={})["tape"]
captured = Capture()
tape = Tape(cfg, captured)
tape.up(100, 0, "old", ["1"])
tape.frame(110, 0, "old", json.dumps(snapshot()))
writer = Recorder(sys.argv[1], cfg, free=lambda _: 10**12)
writer.flush([dict(v=FORMAT_VERSION, t=90, type="start"), *captured])
assert writer.error is None
waiting = threading.Event()
class Hold(queue.Queue):
    def get(self, block=True, timeout=None):
        if timeout is not None:
            waiting.set()
            threading.Event().wait(30)
        return super().get(block, timeout)
writer.queue = Hold()
writer.start()
tape.recorder = writer
tape.frame(120, 0, "old", json.dumps(change()))
if not waiting.wait(5):
    os._exit(2)
os._exit(0)
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.root)],
            capture_output=True,
            timeout=20,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        path = segment(self.root, 0)
        self.assertNotIn(120, [row["t"] for row in read(path)])
        self.assertEqual(Replay(self.root).at("1", 120).get("reason"), "beyond_recording")

        writer = Recorder(self.root, self.cfg, free=lambda _: 10**12)
        writer.start()
        try:
            writer.put(dict(v=FORMAT_VERSION, t=200, type="start"))
            tape = Tape(self.cfg, writer)
            tape.up(201, 0, "new", ["1"])
            tape.frame(210, 0, "new", json.dumps(snapshot()))
        finally:
            writer.stop()
        answer = Replay(self.root).at("1", 120)
        self.assertEqual(answer["state"], "unavailable", answer)
        self.assertEqual(answer.get("reason"), "recording_gap")
        self.assertNotIn("bids", answer)
