import gzip
import io
import json
import os
import random
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from polywitness.config import load
from polywitness.tape import app, recorder, repair
from polywitness.tape.analyze import analyze
from polywitness.tape.api import API, Server
from polywitness.tape.client import Client
from polywitness.tape.core import Tape
from polywitness.tape.recorder import (
    DECODE_ERRORS,
    FORMAT_VERSION,
    HOUR,
    InvalidRecording,
    Recorder,
    append,
    archive_old,
    encode,
    read,
    segment,
)
from polywitness.tape.repair import PENDING, tail_offset
from polywitness.tape.replay import Replay
from tests import FLAGS

from .helpers import Capture, Clock, snapshot


def watermark(t, **fields):
    return dict(v=FORMAT_VERSION, t=t, type="watermark", **fields)


class MemberInspection(unittest.TestCase):
    def test_every_sampled_cut(self):
        rng = random.Random(81721)
        prefix = gzip.compress(encode(watermark(1)), mtime=0)
        refused = []
        for attempt in range(320):
            rows = [watermark(i + 2, nonce=rng.randbytes(24).hex()) for i in range(1024)]
            member = gzip.compress(b"".join(map(encode, rows)), mtime=0)
            # Include header/trailer cuts and random interior cuts.
            cut = (1, 2, 3, 10, len(member) - 8, len(member) - 1)[attempt % 6]
            if attempt >= 6:
                cut = rng.randrange(1, len(member))
            try:
                boundary = tail_offset(io.BytesIO(prefix + member[:cut]))
            except DECODE_ERRORS as exc:
                refused.append((attempt, cut, str(exc)))
            else:
                if boundary != len(prefix):
                    refused.append((attempt, cut, boundary))
        self.assertFalse(refused, refused[:5])

    def test_first_member_requires_a_current_row(self):
        good = gzip.compress(encode(watermark(1)), mtime=0)
        self.assertEqual(tail_offset(io.BytesIO(good[:-1])), 0)
        with self.assertRaises(DECODE_ERRORS):
            tail_offset(io.BytesIO(good[:10]))

    def test_complete_and_interior_damage_is_refused(self):
        good = gzip.compress(encode(watermark(1)), mtime=0)
        corrupt = bytearray(good)
        corrupt[-8] ^= 1
        bad_size = bytearray(good)
        bad_size[-4] ^= 1
        later = gzip.compress(encode(watermark(2)), mtime=0)
        old = gzip.compress(b'{"v":1,"t":2,"type":"watermark"}\n', mtime=0)
        for data in (
            bytes(corrupt),
            bytes(bad_size),
            bytes(corrupt) + good,
            good + gzip.compress(b"bad row\n"),
            good + b"\0\0\x01",
            good + later[:3] + later,
        ):
            with self.subTest(data=data), self.assertRaises(DECODE_ERRORS):
                tail_offset(io.BytesIO(data))
        for data in (good + old, good + old[:-1], good + later[:3] + old):
            with self.subTest(data=data), self.assertRaises(InvalidRecording) as caught:
                tail_offset(io.BytesIO(data))
            self.assertEqual(caught.exception.reason, "format_version")

    def test_partial_old_version_is_refused(self):
        good = gzip.compress(encode(watermark(1)), mtime=0)
        old = gzip.compress(b'{"v":1,"t":2,"type":"watermark"}\n', mtime=0)
        for cut in range(1, len(old)):
            data = zlib.decompressobj(31).decompress(old[:cut])
            if b'"v":1' in data and not data.endswith(b"\n"):
                with self.assertRaises(InvalidRecording) as caught:
                    tail_offset(io.BytesIO(good + old[:cut]))
                self.assertEqual(caught.exception.reason, "format_version")
                break
        else:
            self.fail("fixture did not expose an old version")


class RepairFixture(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, POLYWITNESS_HOME=str(tmp / "h")))
        self.root = tmp / "r"
        self.cache = tmp / "i"
        self.cfg = dict(
            load(env={})["tape"],
            disk_floor_bytes=0,
            disk_resume_margin_bytes=0,
            replay_index_mode="off",
        )

    def hour(self, hour=0, *, tail=b"", root=None):
        rows = Capture()
        tape = Tape(self.cfg, rows)
        tape.up(hour, 0, "old", ["1"])
        tape.frame(hour + 10, 0, "old", json.dumps(snapshot(hash="old")))
        tape.checkpoint(hour + 20)
        tape.tick(hour + 200)
        path = segment(root or self.root, hour)
        path.parent.mkdir(parents=True, exist_ok=True)
        prefix = gzip.compress(b"".join(map(encode, rows)), mtime=0)
        path.write_bytes(prefix + tail)
        return path, prefix, tape, rows

    def writer(self, **kwargs):
        writer = Recorder(self.root, self.cfg, free=lambda _: 10**12, **kwargs)
        self.addCleanup(writer.stop)
        return writer

    def torn(self, hour=0):
        return gzip.compress(encode(watermark(hour + 250)), mtime=0)[:-1]

    def saved(self, path):
        return [p.read_bytes() for p in sorted(path.parent.glob("saved-tail-*.bin"))]

    def reader(self):
        return Replay(self.root, index_mode="off")

    def pending(self, hour=0):
        tail = self.torn(hour)
        path, prefix, _, _ = self.hour(hour, tail=tail)
        original = recorder.append

        def fail_gap(target, rows, *args, **kwargs):
            if repair.is_repair_gap(rows[0]):
                raise OSError("synthetic gap write failure")
            return original(target, rows, *args, **kwargs)

        with (
            patch.object(recorder, "append", side_effect=fail_gap),
            patch.object(repair, "now_ms", return_value=hour + 300),
        ):
            self.writer().close()
        marker = path.with_name(PENDING)
        self.assertTrue(marker.exists())
        self.assertEqual(path.read_bytes(), prefix)
        self.assertEqual(self.saved(path), [tail])
        return path, marker


class TailRepair(RepairFixture):
    def test_preserved_bytes_and_bounded_history(self):
        self.hour(0)
        self.hour(4 * HOUR)
        hour = 2 * HOUR
        tail = self.torn(hour)
        path, prefix, tape, rows = self.hour(hour, tail=tail)
        reader = self.reader()
        intact = [reader.at("1", when) for when in (100, 4 * HOUR + 100)]
        self.assertTrue(all(a["state"] == "ok" for a in intact), intact)
        # Older live hours are checked on append, as well as the newest at startup.
        with patch.object(repair, "now_ms", return_value=hour + 300):
            writer = self.writer()
            self.assertEqual(path.read_bytes(), prefix + tail)
            writer.flush([watermark(hour + 400)])
        self.assertIsNone(writer.error)
        self.assertTrue(path.read_bytes().startswith(prefix))
        self.assertEqual(self.saved(path), [tail])
        self.assertEqual(
            list(read(path))[: len(rows)], [json.loads(encode(row)) for row in rows]
        )
        loss = [row for row in read(path) if row["type"] == "gap"]
        self.assertEqual(loss, [repair.repair_gap(hour + 200, hour + 300)])
        self.assertEqual([reader.at("1", when) for when in (100, 4 * HOUR + 100)], intact)
        self.assertEqual(reader.at("1", hour + 100)["state"], "ok")
        self.assertEqual(reader.at("1", hour + 250)["reason"], "write_error")
        self.assertEqual(analyze(self.root)["status"], "incomplete")
        tape.recorder = writer
        writer.start(started_ms=hour)
        tape.frame(hour + 400, 0, "old", json.dumps(snapshot(hash="fresh")))
        tape.tick(hour + 500)
        writer.stop()
        self.assertEqual(reader.at("1", hour + 450).get("hash"), "fresh")

    def test_zero_filled_member_and_padding(self):
        member = gzip.compress(encode(watermark(250, nonce="x" * 1024)), mtime=0)
        tail = member[: len(member) // 2] + b"\0" * 4096
        path, prefix, _, _ = self.hour(tail=tail)
        with patch.object(repair, "now_ms", return_value=300):
            writer = self.writer()
            self.assertIsNone(writer.error)
            self.assertEqual(self.saved(path), [tail])
            writer.flush([watermark(350)])
            with path.open("ab") as stream:
                stream.write(b"\0" * 64)
            writer.flush([watermark(400)])
        writer.close()
        self.assertTrue(path.read_bytes().startswith(prefix))
        self.assertCountEqual(self.saved(path), [tail, b"\0" * 64])
        self.assertEqual(list(read(path))[-1], watermark(400))

    def test_padding_between_complete_members_is_preserved(self):
        for padding in (b"\0", b"\0\0", b"\0" * 8):
            with self.subTest(padding=padding):
                path, prefix, _, _ = self.hour()
                suffix = gzip.compress(encode(watermark(250)), mtime=0)
                before = prefix + padding + suffix
                path.write_bytes(before)
                writer = self.writer()
                try:
                    self.assertIsNone(writer.error)
                    self.assertEqual(path.read_bytes(), before)
                    self.assertEqual(self.saved(path), [])
                    writer.flush([watermark(300)])
                    self.assertIsNone(writer.error)
                finally:
                    writer.close()

    def test_real_clock_clamps_an_old_hour(self):
        tail = self.torn()
        path, _, _, _ = self.hour(tail=tail)
        writer = self.writer()
        self.assertIsNone(writer.error)
        writer.close()
        self.assertEqual(self.saved(path), [tail])
        self.assertEqual(list(read(path))[-1], repair.repair_gap(200, HOUR - 1))

    def test_clock_rollback_does_not_invert_gap(self):
        path, _, _, _ = self.hour(tail=self.torn())
        with patch.object(repair, "now_ms", return_value=100):
            writer = self.writer()
            self.assertIsNone(writer.error)
            writer.close()
        self.assertEqual(list(read(path))[-1], repair.repair_gap(200, 200))

    def test_backup_failure_leaves_tail_and_retries(self):
        tail = self.torn()
        path, prefix, _, _ = self.hour(tail=tail)
        with patch.object(repair, "save_tail", side_effect=OSError("synthetic save failure")):
            writer = self.writer()
            self.assertTrue(writer.error)
            self.assertEqual(path.read_bytes(), prefix + tail)
            self.assertFalse(path.with_name(PENDING).exists())
        with patch.object(repair, "now_ms", return_value=300):
            writer.flush([watermark(HOUR + 1)])
        self.assertIsNone(writer.error)
        self.assertEqual(self.saved(path), [tail])
        self.assertEqual(list(read(path))[-1], repair.repair_gap(200, 300))
        self.assertEqual(list(read(segment(self.root, HOUR))), [watermark(HOUR + 1)])

    def test_disk_floor_defers_preservation(self):
        tail = self.torn()
        path, prefix, _, _ = self.hour(tail=tail)
        self.cfg["disk_floor_bytes"] = 1
        writer = Recorder(self.root, self.cfg, free=lambda _: 0)
        self.addCleanup(writer.stop)
        self.assertTrue(writer.error)
        self.assertEqual(path.read_bytes(), prefix + tail)
        self.assertEqual(self.saved(path), [])
        self.assertFalse(path.with_name(PENDING).exists())
        writer.free = lambda _: 10**12
        with patch.object(repair, "now_ms", return_value=300):
            writer.flush([watermark(400)])
        self.assertIsNone(writer.error)
        self.assertEqual(self.saved(path), [tail])

    def test_changed_recording_after_save_prevents_the_cut(self):
        path, prefix, _, _ = self.hour(tail=self.torn())
        changed = prefix + self.torn() + b"changed"
        original = repair._publish_pending

        def publish(marker, value):
            original(marker, value)
            path.write_bytes(changed)

        with patch.object(repair, "_publish_pending", publish):
            writer = self.writer()
        self.assertTrue(writer.error)
        self.assertTrue(path.with_name(PENDING).exists())
        self.assertEqual(path.read_bytes(), changed)
        self.assertEqual(self.saved(path), [self.torn()])

    def test_pending_is_durable_before_the_cut(self):
        tail = self.torn()
        path, prefix, _, _ = self.hour(tail=tail)
        with (
            patch.object(repair, "_finish", side_effect=RuntimeError("interrupted")),
            self.assertRaisesRegex(RuntimeError, "interrupted"),
        ):
            self.writer()
        self.assertEqual(path.read_bytes(), prefix + tail)
        self.assertEqual(self.saved(path), [tail])
        self.assertTrue(path.with_name(PENDING).exists())
        self.writer().close()
        self.assertFalse(path.with_name(PENDING).exists())
        self.assertEqual(len(self.saved(path)), 1)
        self.assertTrue(repair.is_repair_gap(list(read(path))[-1]))

    def test_startup_finishes_an_older_pending_hour(self):
        path, marker = self.pending()
        self.hour(2 * HOUR)
        self.writer().close()
        self.assertFalse(marker.exists())
        self.assertEqual(self.saved(path), [self.torn()])
        self.assertEqual(list(read(path))[-1], repair.repair_gap(200, 300))

    def test_changed_backup_or_prefix_prevents_the_cut(self):
        for target in ("backup", "prefix"):
            with self.subTest(target=target):
                self.root = self.root.parent / target
                path, prefix, _, _ = self.hour(tail=self.torn())
                with (
                    patch.object(repair, "_finish", side_effect=RuntimeError("interrupted")),
                    self.assertRaisesRegex(RuntimeError, "interrupted"),
                ):
                    self.writer()
                changed = path if target == "prefix" else next(path.parent.glob("saved-tail-*"))
                data = bytearray(changed.read_bytes())
                data[len(prefix) // 2 if target == "prefix" else -1] ^= 1
                changed.write_bytes(data)
                before = path.read_bytes()
                writer = self.writer()
                self.assertTrue(writer.error)
                self.assertEqual(path.read_bytes(), before)
                self.assertTrue(path.with_name(PENDING).exists())
                writer.close()

    def test_reader_and_archive_never_trim(self):
        tail = self.torn()
        path, prefix, _, _ = self.hour(tail=tail, root=self.root / "archive")
        self.assertEqual(self.reader().at("1", 100)["state"], "unavailable")
        self.assertEqual(analyze(self.root)["status"], "incomplete")
        writer = self.writer()
        with self.assertRaisesRegex(ValueError, "archived"):
            repair.trim(self.root, path, guard=writer._guard)
        self.assertEqual(path.read_bytes(), prefix + tail)
        self.assertEqual(self.saved(path), [])

    def test_crash_during_repair_resumes_once(self):
        script = r"""
import os, sys
from pathlib import Path
from polywitness.config import load
from polywitness.tape import recorder, repair
repair.now_ms = lambda: 300
mode = sys.argv[2]
original = recorder.append
if mode == 'before_cut':
    repair._finish = lambda *args: os._exit(71)
elif mode == 'after_gap':
    unlink = Path.unlink
    def stop(path, *args, **kwargs):
        if path.name == repair.PENDING:
            os._exit(71)
        return unlink(path, *args, **kwargs)
    Path.unlink = stop
else:
    def interrupted(path, rows, *args, **kwargs):
        if repair.is_repair_gap(rows[0]):
            if mode in ('partial_gap', 'zero_gap'):
                member = recorder.packed(path, rows)
                partial = member[:len(member) // 2]
                if mode == 'zero_gap':
                    partial += b'\0' * 4096
                with path.open('ab', buffering=0) as stream:
                    stream.write(partial)
            os._exit(71)
        return original(path, rows, *args, **kwargs)
    recorder.append = interrupted
cfg = dict(load(env={})['tape'], replay_index_mode='off', disk_floor_bytes=0)
recorder.Recorder(sys.argv[1], cfg, free=lambda _: 10**12).close()
sys.exit(4)
"""
        for mode in ("before_cut", "after_cut", "partial_gap", "zero_gap", "after_gap"):
            with self.subTest(mode=mode):
                self.root = self.root.parent / mode
                tail = self.torn()
                path, prefix, _, _ = self.hour(tail=tail)
                result = subprocess.run(
                    [sys.executable, "-c", script, str(self.root), mode],
                    capture_output=True,
                    timeout=60,
                    creationflags=FLAGS,
                )
                self.assertEqual(result.returncode, 71, result.stderr)
                self.assertTrue(path.with_name(PENDING).exists())
                self.writer().close()
                self.assertFalse(path.with_name(PENDING).exists())
                self.assertTrue(path.read_bytes().startswith(prefix))
                saved = [tail]
                if mode in ("partial_gap", "zero_gap"):
                    member = recorder.packed(path, [repair.repair_gap(200, 300)])
                    partial = member[: len(member) // 2]
                    if mode == "zero_gap":
                        partial += b"\0" * 4096
                    saved.append(partial)
                self.assertCountEqual(self.saved(path), saved)
                self.assertEqual(
                    [r for r in read(path) if r["type"] == "gap"],
                    [repair.repair_gap(200, 300)],
                )
                self.assertEqual(self.reader().at("1", 100)["state"], "ok")
                self.assertEqual(self.reader().at("1", 250)["reason"], "write_error")


class BatchWrites(RepairFixture):
    def test_one_write_per_batch(self):
        path = segment(self.root, 0)
        original = Path.open
        writes = []

        class CountWrites(io.FileIO):
            def write(self, data):
                writes.append(len(data))
                return super().write(data)

        def opened(target, mode="r", *args, **kwargs):
            if target == path and mode == "a+b":
                return CountWrites(target, mode)
            return original(target, mode, *args, **kwargs)

        writer = self.writer()
        rows = [watermark(t) for t in range(1024)]
        with patch.object(Path, "open", opened):
            for row in rows:
                writer.put(row)
            writer.start()
            writer.stop()
        self.assertEqual(len(writes), 1, writes)
        self.assertEqual(list(read(path)), rows)

    def test_short_write_preserves_removed_bytes(self):
        path, prefix, _, _ = self.hour()
        original = Path.open
        row = watermark(250)
        partial = recorder.packed(path, [row])[:5]

        class ShortWrite(io.FileIO):
            def write(self, data):
                return super().write(data[:5])

        def opened(target, mode="r", *args, **kwargs):
            if target == path and mode == "a+b":
                return ShortWrite(target, mode)
            return original(target, mode, *args, **kwargs)

        with patch.object(Path, "open", opened), self.assertRaises(OSError):
            append(path, [row])
        self.assertEqual(path.read_bytes(), prefix)
        self.assertEqual(self.saved(path), [partial])
        with (
            patch.object(Path, "open", opened),
            patch.object(repair, "save_tail", side_effect=OSError("synthetic save failure")),
            self.assertRaises(OSError),
        ):
            append(path, [row])
        self.assertEqual(path.read_bytes(), prefix + partial)
        with patch.object(repair, "now_ms", return_value=300):
            self.writer().close()
        self.assertEqual(self.saved(path), [partial, partial])


class RepairOrdering(RepairFixture):
    def test_archival_rechecks_marker_creation_and_completion(self):
        for action in ("created", "completed"):
            with self.subTest(action=action):
                self.root = self.root.parent / action
                if action == "completed":
                    path, marker = self.pending()
                else:
                    path, _, _, _ = self.hour()
                    marker = path.with_name(PENDING)
                original = recorder.read

                def change_after_read(target, *args, **kwargs):
                    yield from original(target, *args, **kwargs)
                    if target == path:
                        if action == "created":
                            marker.write_bytes(b"pending")
                        else:
                            self.writer().close()

                with patch.object(recorder, "read", change_after_read):
                    self.assertEqual(archive_old(self.root, HOUR, 0), [])
                self.assertTrue(path.exists())
                if action == "completed":
                    self.assertEqual(len(archive_old(self.root, HOUR, 0)), 1)
                    self.assertEqual(self.saved(path), [self.torn()])

    def test_archive_skips_an_inflight_batch_and_repair(self):
        for torn in (False, True):
            with self.subTest(torn=torn):
                self.root = self.root.parent / str(torn)
                path, _, _, _ = self.hour(tail=self.torn() if torn else b"")
                self.hour(2 * HOUR)
                writer = self.writer()
                entered, release = threading.Event(), threading.Event()
                original = recorder.append

                def hold(target, rows, *args, **kwargs):
                    if target == path:
                        entered.set()
                        if not release.wait(30):
                            raise AssertionError("writer was not released")
                    return original(target, rows, *args, **kwargs)

                with patch.object(recorder, "append", hold):
                    writer.start()
                    try:
                        writer.put(watermark(400))
                        self.assertTrue(entered.wait(30), "writer did not reach append")
                        self.assertEqual(archive_old(self.root, HOUR, 0), [])
                        self.assertTrue(path.exists())
                    finally:
                        release.set()
                        writer.stop()
                self.assertEqual(list(read(path))[-1], watermark(400))

    def test_archive_holds_the_writer_lock_through_rename(self):
        path, prefix, _, _ = self.hour()
        writer = self.writer()
        original = Path.rename
        entered, release = threading.Event(), threading.Event()
        errors = []

        def hold(source, dest):
            if source == path:
                entered.set()
                if not release.wait(30):
                    raise AssertionError("archive was not released")
            return original(source, dest)

        def move():
            try:
                archive_old(self.root, HOUR, 0)
            except Exception as exc:
                errors.append(exc)

        with patch.object(Path, "rename", hold):
            thread = threading.Thread(target=move)
            thread.start()
            try:
                self.assertTrue(entered.wait(30))
                acquired = writer._files.acquire(blocking=False)
                if acquired:
                    writer._files.release()
                self.assertFalse(acquired, "writer could enter during archive rename")
            finally:
                release.set()
                thread.join(30)
        self.assertFalse(thread.is_alive())
        self.assertFalse(errors)
        self.assertEqual(segment(self.root / "archive", 0).read_bytes(), prefix)

    def test_memory_answers_while_disk_writer_is_held(self):
        answers = []
        for torn in (False, True):
            with self.subTest(torn=torn):
                self.root = self.root.parent / str(torn)
                self.hour(tail=self.torn() if torn else b"")
                writer = self.writer()
                entered, release = threading.Event(), threading.Event()
                original = writer._append

                def hold(path, rows, **kwargs):
                    entered.set()
                    if not release.wait(30):
                        raise AssertionError("writer was not released")
                    return original(path, rows, **kwargs)

                hour = 2 * HOUR
                tape = Tape(self.cfg, writer, Clock(hour + 200))
                api = API(tape, Replay(self.root, writer=writer, index_mode="off"))
                server = Server(("127.0.0.1", 0), api)
                serving = threading.Thread(target=server.serve_forever, daemon=True)
                serving.start()
                with patch.object(writer, "_append", hold):
                    writer.start()
                    try:
                        tape.up(hour + 100, 0, "new", ["1"])
                        tape.frame(hour + 110, 0, "new", json.dumps(snapshot(hash="live")))
                        tape.tick(hour + 200)
                        self.assertTrue(entered.wait(30), "writer did not reach append")
                        client = Client(f"http://127.0.0.1:{server.server_port}")
                        answer = client.get("book_at", {"asset": "1", "t": hour + 150})
                        self.assertEqual(answer["state"], "ok", answer)
                        answers.append(answer)
                    finally:
                        release.set()
                        writer.stop()
                        server.shutdown()
                        serving.join(30)
                        server.server_close()
        self.assertEqual(len(answers), 2)
        self.assertEqual(answers[0], answers[1])


class RecorderLock(RepairFixture):
    def test_old_version_refused_before_guard(self):
        path, _, _, _ = self.hour()
        old = segment(self.root / "archive", HOUR)
        old.parent.mkdir(parents=True)
        old.write_bytes(gzip.compress(b'{"v":1,"t":3600000,"type":"watermark"}\n'))

        def contents():
            return {
                p.relative_to(self.root): p.read_bytes()
                for p in self.root.rglob("*")
                if p.is_file()
            }

        before = contents()
        with patch.object(recorder, "reserve", wraps=recorder.reserve) as reserve:
            with self.assertRaises(InvalidRecording) as caught:
                self.writer()
            self.assertEqual(caught.exception.reason, "format_version")
            reserve.assert_not_called()
        self.assertEqual(contents(), before)
        self.assertFalse((self.root / ".recorder.guard").exists())
        self.assertTrue(path.exists())

    def test_owner_process_death_releases_lock(self):
        script = r"""
import os, sys
from polywitness.config import load
from polywitness.tape.recorder import Recorder
cfg = dict(load(env={})['tape'], replay_index_mode='off')
writer = Recorder(sys.argv[1], cfg)
print('READY', os.getpid(), flush=True)
sys.stdin.buffer.read(1)
"""
        child = subprocess.Popen(
            [sys.executable, "-c", script, str(self.root)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=FLAGS,
        )
        ready = threading.Event()
        lines = []

        def receive():
            lines.append(child.stdout.readline())
            ready.set()

        thread = threading.Thread(target=receive)
        thread.start()
        pid = None
        try:
            self.assertTrue(ready.wait(30), "recorder did not report readiness")
            fields = lines[0].split()
            self.assertEqual(fields[0:1], [b"READY"], lines)
            pid = int(fields[1])
            with self.assertRaisesRegex(BlockingIOError, "recorder"):
                self.writer()
            # A Windows venv launcher can outlive or die before its Python
            # child. End the interpreter that reported holding the guard.
            os.kill(pid, signal.SIGTERM)
            child.wait(timeout=30)
            pid = None
            replacement = self.writer()
            replacement.close()
        finally:
            child.stdin.close()
            if pid is not None:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            child.wait(timeout=30)
            thread.join(30)
            child.stdout.close()
            child.stderr.close()

    def test_second_instance_and_stop_release(self):
        first = self.writer()
        with self.assertRaises(BlockingIOError):
            self.writer()
        first.start()
        original = first.thread
        try:
            with (
                patch.object(threading.Thread, "start"),
                self.assertRaisesRegex(RuntimeError, "started"),
            ):
                first.start()
        finally:
            first.thread = original
        first.stop()
        self.writer().close()
        with self.assertRaisesRegex(RuntimeError, "closed"):
            first.flush([watermark(1)])

    def test_service_startup_failure_releases_lock(self):
        import asyncio

        observed = []

        async def fail(settings, root, writer):
            observed.append(writer)
            writer.start()
            raise RuntimeError("synthetic startup failure")

        try:
            with (
                patch.object(app, "_serve", fail),
                self.assertRaisesRegex(RuntimeError, "synthetic startup failure"),
            ):
                asyncio.run(app.serve(self.cfg, self.root))
            self.assertFalse(observed[0].thread.is_alive())
            self.writer().close()
        finally:
            if observed:
                observed[0].stop()
