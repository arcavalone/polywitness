import hashlib
import io
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from polywitness.tape import recorder
from polywitness.tape.core import milliseconds
from polywitness.tape.recorder import (
    FORMAT_VERSION,
    HOUR,
    Recorder,
    append,
    archive_old,
    encode,
    read,
    segment,
)


def control(t):
    return dict(v=FORMAT_VERSION, t=t, type="watermark")


class Writing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.free = 200
        self.r = Recorder(
            self.root,
            {"disk_floor_bytes": 100, "disk_resume_margin_bytes": 50},
            1,
            lambda p: self.free,
        )
        self.addCleanup(self.r.close)
        self.path = segment(self.root, 0)

    def test_overflow_control(self):
        for i in range(5):
            self.r.put(control(i))
        self.r.flush(self.r.queue.get())
        self.r.put(control(5))
        self.r.start()
        self.r.stop()
        rows = list(read(self.path))
        self.assertEqual([r["type"] for r in rows], ["watermark", "gap", "watermark"])
        self.assertEqual(rows[1]["dropped"], 4)

    def test_shutdown(self):
        self.r.put(control(1))
        self.r.put(control(2))
        self.r.start()
        self.r.stop()
        self.assertEqual(list(read(self.path))[-1].get("reason"), "recorder_overflow")

    def test_batch_failure_log(self):
        with (
            patch.object(self.r, "_append", side_effect=RuntimeError("batch failed")),
            self.assertLogs("polywitness", level="ERROR") as log,
        ):
            self.r.flush([control(1), control(2)])
        self.assertIn("RuntimeError: batch failed", log.output[0])
        self.r.flush([control(3)])
        loss, resumed = read(self.path)
        self.assertEqual(loss, recorder.gap(1, 3, 2, "write_error"))
        self.assertEqual(resumed, control(3))

    def test_gap_marker_when_data_slots_full(self):
        self.r.put(control(1))
        self.r.put(
            dict(
                v=FORMAT_VERSION, type="gap", t=2, start=2, reason="reader_overflow", open=True
            )
        )
        self.r.start()
        self.r.stop()
        self.assertTrue(list(read(self.path))[-1].get("open"))

    def test_start_survives_full_queue(self):
        stamp = milliseconds()
        marker = dict(control(stamp), type="start")
        self.r.put(control(stamp))
        for _ in range(self.r.queue.maxsize - 1):
            self.r.put({**control(stamp), "open": True})
        self.assertTrue(self.r.queue.full())
        self.r.put(marker)
        self.r.put(control(stamp))
        self.r.start()
        self.r.stop()
        rows = list(read(segment(self.root, stamp)))
        self.assertEqual(rows[0], marker)
        self.assertEqual(rows.count(marker), 1)
        self.assertEqual(rows[-1]["reason"], "recorder_overflow")
        self.assertEqual(rows[-1]["dropped"], 1)

    def test_start_survives_writer_exception(self):
        entered = threading.Event()
        release = threading.Event()

        def fail_once(path, rows, known, **kwargs):
            if not entered.is_set():
                entered.set()
                release.wait(5)
                raise RuntimeError("synthetic writer failure")
            return append(path, rows, known, **kwargs)

        stamp = milliseconds()
        marker = dict(control(stamp), type="start")
        self.r.put(marker)
        with (
            patch.object(recorder, "append", fail_once),
            patch.object(threading, "excepthook") as crashed,
        ):
            self.r.start()
            try:
                self.assertTrue(entered.wait(5))
                self.r.put(control(stamp))
            finally:
                release.set()
                self.r.stop()
        self.assertEqual(crashed.call_count, 0)
        rows = list(read(segment(self.root, stamp)))
        self.assertEqual([row["type"] for row in rows], ["start", "gap", "watermark"])
        self.assertEqual(rows[0], marker)
        self.assertEqual(rows[1]["reason"], "write_error")

    def test_start_survives_partial_write(self):
        self.r.flush([control(0)])
        previous = self.path.read_bytes()
        marker = dict(control(1), type="start")
        original_open = Path.open

        class InterruptedWrite(io.FileIO):
            def write(self, data):
                super().write(data[:1])
                raise OSError("synthetic partial write")

        def open_with_error(path, mode="r", *args, **kwargs):
            if path == self.path and mode == "a+b":
                return InterruptedWrite(path, mode)
            return original_open(path, mode, *args, **kwargs)

        with patch.object(Path, "open", open_with_error):
            self.r.flush([marker, control(2)])
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(self.r.paused["reason"], "write_error")
        self.r.flush([control(HOUR + 1)])
        self.assertEqual(list(read(self.path)), [control(0), marker])
        resumed = list(read(segment(self.root, HOUR)))
        self.assertEqual([row["type"] for row in resumed], ["gap", "watermark"])

    def test_start_stays_written_if_later_hour_fails(self):
        marker = dict(control(0), type="start")

        def fail_later(path, rows, known, **kwargs):
            if path != self.path:
                raise OSError("synthetic write failure")
            return append(path, rows, known, **kwargs)

        with patch.object(recorder, "append", fail_later):
            self.r.flush([marker, control(HOUR)])
        self.assertEqual(self.r.paused["reason"], "write_error")
        self.r.flush([control(HOUR + 1)])
        self.assertEqual(list(read(self.path)), [marker])
        rows = list(read(segment(self.root, HOUR)))
        self.assertEqual(rows[0]["start"], HOUR)
        self.assertEqual(rows[0]["dropped"], 1)

    def test_floor(self):
        for i, n in enumerate([99, 100, 149, 150, 151]):
            self.free = n
            self.r.flush([control(i)])
        rows = list(read(self.path))
        self.assertEqual([r.get("reason") for r in rows], ["disk_floor", None, None])
        self.assertEqual(rows[0]["dropped"], 3)

    def test_archive_and_bytes(self):
        rows = [control(i) for i in range(5)]
        for compressed in (True, False):
            path = segment(self.root, HOUR, compressed)
            append(path, rows)
            digest = hashlib.sha256()
            self.assertEqual(list(read(path, digest)), rows)
            self.assertEqual(
                digest.digest(), hashlib.sha256(b"".join(map(encode, rows))).digest()
            )
        self.assertFalse(archive_old(self.root, HOUR + 1, 0))
        self.assertEqual(len(archive_old(self.root, 2 * HOUR, 0)), 2)

    def test_gap_scan_fast_and_fallback_paths(self):
        from polywitness.tape.recorder import ORDINARY

        event = dict(
            v=FORMAT_VERSION,
            t=2,
            type="event",
            asset="1",
            event=dict(kind="price_change", price=0.45, size=2, side="BUY"),
            session="a",
            bba=None,
            state="ok",
            previous="ok",
        )
        plain = [
            control(0),
            dict(v=FORMAT_VERSION, t=1, type="online", slot=0, session="a"),
            event,
        ]
        escaped = dict(event, asset='a"b')
        nested = dict(event, event=dict(kind="book", bids=[[0.4, 5]]))
        for row in plain:
            self.assertIsNotNone(ORDINARY.fullmatch(encode(row)))
        append(self.path, [*plain, escaped, nested])
        self.assertEqual(list(read(self.path, skip_ordinary=True)), [escaped, nested])

    def test_live_price_scan_is_bounded(self):
        asset = "1" * 77
        row = dict(
            v=FORMAT_VERSION,
            t=2,
            type="event",
            asset=asset,
            event=dict(
                timestamp="1700000000000",
                market="0x" + "a" * 64,
                asset_id=asset,
                price="0.450000000000000000",
                size="1234.000000000000000000",
                side="BUY",
                hash="a" * 40,
                best_bid="0.450000000000000000",
                best_ask="0.600000000000000000",
                kind="price_change",
            ),
            session="s" * 36,
            bba=None,
            state="ok",
            previous="ok",
        )
        base = encode(row)
        self.assertGreater(len(base), 587)
        padded = dict(row, event={**row["event"]})
        padded["event"].pop("kind")
        padded["event"]["tag"] = ""
        padded["event"]["kind"] = "price_change"
        padding = 1024 - len(encode(padded))
        padded["event"]["tag"] = "x" * padding
        limit = encode(padded)
        padded["event"]["tag"] += "x"
        over = encode(padded)
        self.assertEqual((len(limit), len(over)), (1024, 1025))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        import gzip

        with gzip.open(self.path, "wb") as stream:
            stream.write(base + limit + over)

        class Prices:
            def __init__(self):
                self.lines = []

            def consume(self, match):
                self.lines.append(match.string)
                return True

        prices = Prices()
        digest = hashlib.sha256()
        decoded = list(read(self.path, digest, prices=prices))
        self.assertEqual(prices.lines, [base, limit])
        self.assertEqual(decoded, [padded])
        self.assertEqual(digest.digest(), hashlib.sha256(base + limit + over).digest())
