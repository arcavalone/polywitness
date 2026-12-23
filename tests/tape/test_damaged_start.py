import gzip
import io
import json
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from polywitness.config import load
from polywitness.tape.analyze import analyze
from polywitness.tape.api import API
from polywitness.tape.core import Tape
from polywitness.tape.recorder import (
    FORMAT_VERSION,
    HOUR,
    Recorder,
    append,
    archive_old,
    read,
    segment,
)
from polywitness.tape.repair import tail_offset
from polywitness.tape.replay import Replay

from .helpers import Capture, snapshot


def marker(t):
    return dict(v=FORMAT_VERSION, t=t, type="start")


def watermark(t):
    return dict(v=FORMAT_VERSION, t=t, type="watermark")


class ObservedRecorder(Recorder):
    def __init__(self, root, cfg):
        super().__init__(root, cfg, free=lambda _: 10**12)
        self.finished = queue.Queue()

    def flush(self, rows):
        super().flush(rows)
        self.finished.put(self.status())


class DamagedStart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = load(env={})["tape"]

    def old_session(self, root, end):
        rows = Capture()
        tape = Tape(self.cfg, rows)
        tape.up(end - 1000, 0, "old", ["1"])
        tape.frame(end - 900, 0, "old", json.dumps(snapshot(hash="old")))
        tape.tick(end)
        path = segment(root, end)
        append(path, rows[:-1])
        append(path, rows[-1:])
        return path

    def bad_hour(self, root, t):
        path = segment(root, t)
        append(path, [watermark(t)])
        append(path, [watermark(t + 1)])
        # A complete corrupt member remains an unreadable hour.
        data = bytearray(path.read_bytes())
        data[-8] ^= 1
        path.write_bytes(data)
        return path

    def finished(self, writer):
        try:
            return writer.finished.get(timeout=5)
        except queue.Empty:
            self.fail("writer did not finish the batch")

    def test_recovers_after_several_damaged_hours(self):
        damaged = [self.bad_hour(self.root, hour * HOUR + 10) for hour in range(3)]
        original = {path: path.read_bytes() for path in damaged}
        writer = ObservedRecorder(self.root, self.cfg)
        api = API(Tape(self.cfg, writer))
        writer.start()
        try:
            writer.put(marker(20))
            state = self.finished(writer)
            self.assertTrue(state["error"])
            self.assertEqual(state["paused"]["reason"], "write_error")
            for hour in (1, 2):
                writer.put(watermark(hour * HOUR + 30))
                state = self.finished(writer)
                self.assertTrue(state["error"])
                self.assertEqual(state["paused"]["dropped"], hour)
                self.assertEqual(api.get("health", {})["recorder"], state)
            writer.put(watermark(3 * HOUR + 30))
            recovered = self.finished(writer)
            self.assertIsNone(recovered["error"])
            self.assertIsNone(recovered["paused"])
            self.assertEqual(api.get("health", {})["recorder"], recovered)
            writer.put(watermark(5 * HOUR + 30))
        finally:
            writer.stop()

        for path, before in original.items():
            self.assertEqual(path.read_bytes(), before)
        resumed = list(read(segment(self.root, 3 * HOUR)))
        self.assertEqual(resumed[0], marker(20))
        self.assertEqual(resumed[1]["type"], "gap")
        self.assertEqual(resumed[1]["reason"], "write_error")
        self.assertEqual((resumed[1]["start"], resumed[1]["dropped"]), (20, 2))
        self.assertEqual(resumed[-1], watermark(3 * HOUR + 30))
        self.assertEqual(list(read(segment(self.root, 5 * HOUR))), [watermark(5 * HOUR + 30)])
        report = analyze(self.root)
        self.assertEqual(
            (report["status"], report["reason"]), ("incomplete", "invalid_recording")
        )

    def test_readable_start_hour_still_records_restart_evidence(self):
        end = HOUR - 400
        path = self.old_session(self.root, end)
        before = path.read_bytes()
        writer = ObservedRecorder(self.root, self.cfg)
        api = API(Tape(self.cfg, writer))
        original_append = writer._append

        def refuse_start_hour(target, rows, **kwargs):
            if target == path:
                raise OSError("synthetic unavailable hour")
            return original_append(target, rows, **kwargs)

        with patch.object(writer, "_append", side_effect=refuse_start_hour):
            writer.start()
            try:
                writer.put(marker(HOUR - 300))
                self.assertTrue(self.finished(writer)["error"])
                writer.put(watermark(HOUR - 200))
                dropped = self.finished(writer)
                self.assertTrue(dropped["error"])
                self.assertEqual(dropped["paused"]["dropped"], 1)
                self.assertEqual(api.get("health", {})["recorder"], dropped)
                writer.put(watermark(HOUR + 100))
                recovered = self.finished(writer)
                self.assertIsNone(recovered["error"])
                self.assertIsNone(recovered["paused"])
                tape = Tape(self.cfg, writer)
                tape.up(HOUR + 200, 0, "new", ["1"])
                tape.frame(HOUR + 210, 0, "new", json.dumps(snapshot(hash="new")))
                tape.tick(HOUR + 300)
            finally:
                writer.stop()

        self.assertEqual(path.read_bytes(), before)
        later = list(read(segment(self.root, HOUR)))
        reader = Replay(self.root)
        self.assertEqual(reader.at("1", end).get("hash"), "old")
        self.assertEqual(reader.at("1", end + 1).get("reason"), "recording_gap")
        for when in (
            end + 1,
            HOUR - 301,
            HOUR - 300,
            HOUR - 1,
            HOUR,
            HOUR + 1,
            HOUR + 99,
            HOUR + 100,
            HOUR + 199,
        ):
            with self.subTest(t=when):
                self.assertEqual(reader.at("1", when)["state"], "unavailable")
        self.assertEqual(reader.at("1", HOUR + 210).get("hash"), "new")
        report = analyze(self.root)
        self.assertEqual((report["status"], report["reason"]), ("incomplete", "recording_gap"))
        self.assertEqual(later[0], marker(HOUR - 300))
        self.assertEqual((later[1]["type"], later[1]["reason"]), ("gap", "write_error"))

        archive_old(self.root, 2 * HOUR, 0)
        archived = Replay(self.root)
        self.assertEqual(archived.at("1", HOUR + 210).get("hash"), "new")
        self.assertEqual(archived.at("1", end + 1).get("reason"), "recording_gap")
        self.assertNotEqual(archived.at("1", HOUR)["state"], "ok")

    def test_truncated_tail_same_and_next_hour(self):
        for cut in (1, 2, 8, 16):
            for restart_in_next_hour in (False, True):
                with self.subTest(cut=cut, next_hour=restart_in_next_hour):
                    root = self.root / str(cut) / str(restart_in_next_hour)
                    end = HOUR - 400
                    path = self.old_session(root, end)
                    path.write_bytes(path.read_bytes()[:-cut])
                    damaged = path.read_bytes()
                    boundary = tail_offset(io.BytesIO(damaged))
                    writer = ObservedRecorder(root, self.cfg)
                    start = HOUR + 10 if restart_in_next_hour else HOUR - 200
                    writer.start()
                    try:
                        writer.put(marker(start))
                        self.finished(writer)
                        writer.put(watermark(HOUR + 100))
                    finally:
                        writer.stop()
                    self.assertTrue(path.read_bytes().startswith(damaged[:boundary]))
                    saved = list(path.parent.glob("saved-tail-*.bin"))
                    self.assertEqual([p.read_bytes() for p in saved], [damaged[boundary:]])
                    self.assertTrue(segment(root, HOUR).exists())
                    answer = Replay(root, index_mode="off").at("1", end)
                    self.assertEqual(
                        (answer["state"], answer.get("reason")),
                        ("unavailable", "write_error"),
                    )
                    self.assertEqual(analyze(root)["status"], "incomplete")

    def test_truncated_first_member_does_not_block_later_hours(self):
        for restart_in_next_hour in (False, True):
            with self.subTest(next_hour=restart_in_next_hour):
                root = self.root / str(restart_in_next_hour)
                path = segment(root, 0)
                path.parent.mkdir(parents=True, exist_ok=True)
                damaged = gzip.compress(b'{"v":2,"t":1,"type":"watermark"}\n')[:10]
                path.write_bytes(damaged)
                try:
                    writer = ObservedRecorder(root, self.cfg)
                except Exception as exc:
                    self.fail(f"damaged first member stopped the recorder: {exc}")
                writer.start()
                try:
                    writer.put(marker(HOUR + 1 if restart_in_next_hour else 100))
                    self.finished(writer)
                    writer.put(watermark(HOUR + 100))
                finally:
                    writer.stop()
                self.assertEqual(path.read_bytes(), damaged)
                self.assertTrue(segment(root, HOUR).exists())
                self.assertEqual(analyze(root)["reason"], "invalid_recording")

    def test_one_batch_crosses_several_damaged_hours(self):
        damaged = [self.bad_hour(self.root, hour * HOUR + 10) for hour in range(3)]
        original = {path: path.read_bytes() for path in damaged}
        writer = Recorder(self.root, self.cfg, free=lambda _: 10**12)
        for row in (
            marker(20),
            watermark(HOUR + 30),
            watermark(2 * HOUR + 30),
            watermark(3 * HOUR + 30),
            watermark(5 * HOUR + 30),
        ):
            writer.put(row)
        writer.start()
        writer.stop()
        self.assertTrue(segment(self.root, 3 * HOUR).exists())
        self.assertTrue(segment(self.root, 5 * HOUR).exists())
        self.assertIsNone(writer.status()["paused"])
        self.assertEqual({path: path.read_bytes() for path in damaged}, original)

    def test_old_version_after_first_member_is_untouched(self):
        path = self.old_session(self.root, HOUR - 400)
        with gzip.open(path, "ab") as stream:
            stream.write(b'{"v":1,"t":1,"type":"watermark"}\n')
        original = path.read_bytes()
        writer = ObservedRecorder(self.root, self.cfg)
        writer.start()
        try:
            writer.put(marker(HOUR - 200))
            state = self.finished(writer)
            self.assertEqual(state["paused"]["reason"], "format_version")
            writer.put(watermark(HOUR + 100))
        finally:
            writer.stop()
        self.assertEqual(path.read_bytes(), original)
        self.assertTrue(segment(self.root, HOUR).exists())
        self.assertEqual(Replay(self.root).at("1", HOUR - 400).get("reason"), "format_version")
        self.assertEqual(analyze(self.root)["reason"], "format_version")

    def test_new_damaged_recovery_file_is_not_overwritten(self):
        path = self.old_session(self.root, HOUR - 400)
        before = path.read_bytes()
        later = segment(self.root, HOUR)
        entered = threading.Event()
        release = threading.Event()
        attempts = 0
        writer = ObservedRecorder(self.root, self.cfg)
        original_append = writer._append

        def gated(target, rows, **kwargs):
            nonlocal attempts
            if target == path:
                attempts += 1
                if attempts == 2:
                    entered.set()
                    if not release.wait(5):
                        raise RuntimeError("test did not release the writer")
                raise OSError("synthetic unavailable hour")
            return original_append(target, rows, **kwargs)

        with patch.object(writer, "_append", side_effect=gated):
            writer.start()
            try:
                writer.put(marker(HOUR - 300))
                self.finished(writer)
                writer.put(watermark(HOUR + 100))
                self.assertTrue(entered.wait(5))
                later.parent.mkdir(parents=True, exist_ok=True)
                old = gzip.compress(b'{"v":1,"t":1,"type":"watermark"}\n')
                later.write_bytes(old)
                release.set()
                state = self.finished(writer)
                self.assertEqual(state["paused"]["reason"], "format_version")
                self.assertEqual(later.read_bytes(), old)
                writer.put(watermark(2 * HOUR + 100))
            finally:
                release.set()
                writer.stop()
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(later.read_bytes(), old)
        self.assertTrue(segment(self.root, 2 * HOUR).exists())
        self.assertEqual(analyze(self.root)["status"], "incomplete")

    def test_stop_during_recovery_drains_accepted_rows(self):
        path = self.old_session(self.root, HOUR - 400)
        entered = threading.Event()
        release = threading.Event()
        stopped = threading.Event()
        writer = ObservedRecorder(self.root, self.cfg)
        original_append = writer._append

        def gated(target, rows, **kwargs):
            if target == path:
                raise OSError("synthetic unavailable hour")
            if kwargs.get("start"):
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("test did not release the writer")
            return original_append(target, rows, **kwargs)

        with patch.object(writer, "_append", side_effect=gated):
            writer.start()
            try:
                writer.put(marker(HOUR - 300))
                self.assertTrue(self.finished(writer)["error"])
                writer.put(watermark(HOUR + 100))
                self.assertTrue(entered.wait(5))
                writer.put(watermark(HOUR + 200))

                def stop():
                    writer.stop()
                    stopped.set()

                stopper = threading.Thread(target=stop)
                stopper.start()
                self.assertTrue(writer.status()["paused"])
                self.assertTrue(
                    API(Tape(self.cfg, writer)).get("health", {})["recorder"]["paused"]
                )
                release.set()
                self.assertTrue(stopped.wait(5))
                stopper.join()
            finally:
                release.set()
                if not stopped.is_set():
                    writer.stop()
        rows = list(read(segment(self.root, HOUR)))
        self.assertEqual(rows[0], marker(HOUR - 300))
        self.assertEqual([row["t"] for row in rows[-2:]], [HOUR + 100, HOUR + 200])
        self.assertIsNone(writer.status()["paused"])

    def test_recovery_file_removed_before_retry_is_recreated(self):
        path = self.old_session(self.root, HOUR - 400)
        before = path.read_bytes()
        later = segment(self.root, HOUR)
        append(later, [watermark(HOUR + 10)])
        entered = threading.Event()
        release = threading.Event()
        attempts = 0
        writer = ObservedRecorder(self.root, self.cfg)
        original_append = writer._append

        def gated(target, rows, **kwargs):
            nonlocal attempts
            if target == path:
                attempts += 1
                if attempts == 2:
                    entered.set()
                    if not release.wait(5):
                        raise RuntimeError("test did not release the writer")
                raise OSError("synthetic unavailable hour")
            return original_append(target, rows, **kwargs)

        with patch.object(writer, "_append", side_effect=gated):
            writer.start()
            try:
                writer.put(marker(HOUR - 300))
                self.finished(writer)
                writer.put(watermark(HOUR + 100))
                self.assertTrue(entered.wait(5))
                later.unlink()
                release.set()
                self.assertIsNone(self.finished(writer)["error"])
            finally:
                release.set()
                writer.stop()
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(read(later))[0], marker(HOUR - 300))
        self.assertEqual(Replay(self.root).at("1", HOUR - 399).get("reason"), "recording_gap")

    def test_relocated_start_survives_failure_of_following_data(self):
        path = self.old_session(self.root, HOUR - 400)
        before = path.read_bytes()
        recovery = segment(self.root, HOUR)
        writer = ObservedRecorder(self.root, self.cfg)
        original_append = writer._append

        def fail_data(target, rows, **kwargs):
            if target == path or (target == recovery and not kwargs.get("start")):
                raise OSError("synthetic unavailable hour")
            return original_append(target, rows, **kwargs)

        with patch.object(writer, "_append", side_effect=fail_data):
            writer.start()
            try:
                writer.put(marker(HOUR - 300))
                self.finished(writer)
                writer.put(watermark(HOUR + 100))
                failed = self.finished(writer)
                self.assertTrue(failed["error"])
                self.assertEqual(failed["paused"]["dropped"], 1)
                writer.put(watermark(2 * HOUR + 100))
            finally:
                writer.stop()

        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(read(recovery)), [marker(HOUR - 300)])
        resumed = list(read(segment(self.root, 2 * HOUR)))
        self.assertEqual([row["type"] for row in resumed], ["gap", "watermark"])
        self.assertEqual(resumed[0]["dropped"], 1)
        self.assertEqual(Replay(self.root).at("1", HOUR - 399).get("reason"), "recording_gap")
        self.assertEqual(analyze(self.root)["status"], "incomplete")
