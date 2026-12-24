"""Live hours are answered as of a captured complete prefix.

A lookup against a growing hour must equal a lookup against a copy of its
bytes cut at the boundary the reader captured.
"""

import gzip
import io
import os
import shutil
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from polywitness.tape import replay
from polywitness.tape.book import Book
from polywitness.tape.recorder import (
    FORMAT_VERSION,
    HOUR,
    append,
    encode,
    gap,
    read,
    segment,
    stamp,
)
from polywitness.tape.repair import PENDING, with_pending
from polywitness.tape.replay import Replay, Sealed

T = 100


def mark(t):
    return dict(v=FORMAT_VERSION, t=t, type="watermark")


def later(path):
    """Two writes in one tick of a coarse clock would leave the same stamp."""
    info = path.stat()
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))


def checkpoint(t, session="s", bids=None):
    book = Book(
        "1",
        connected=True,
        synced=True,
        session=session,
        bids=bids or {0.25: 3},
        asks={0.75: 5},
    )
    return dict(
        v=FORMAT_VERSION, t=t, type="checkpoint", state="ok", asset="1", book=book.snapshot()
    )


def pending_marker(hour):
    return encode(
        dict(
            v=FORMAT_VERSION,
            boundary=1,
            size=2,
            start=hour + 50,
            t=hour + 60,
            saved="saved-tail-x.bin",
            prefix="0" * 64,
            tail="1" * 64,
        )
    )


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "live"
        self.current = segment(self.root, 0)
        self.following = segment(self.root, HOUR)
        append(self.current, [checkpoint(1), mark(101)])

    def static(self, cut, t=T, root=None):
        # The same recording with each named file cut at a byte count.
        root = root or self.root
        copy = self.base / f"static-{len(list(self.base.iterdir()))}"
        shutil.copytree(root, copy)
        for path, size in cut.items():
            target = copy / path.relative_to(root)
            target.write_bytes(target.read_bytes()[:size])
        return Replay(copy, index_mode="off").at("1", t)

    def attempts(self, reader):
        return patch.object(reader, "lookup", wraps=reader.lookup)


class Cuts(Base):
    """Sealed passes on exactly the complete members of a captured size."""

    def members(self, compressed, padding=False):
        path = segment(self.base / f"cuts-{compressed}-{padding}", HOUR, compressed)
        rows = [
            [checkpoint(HOUR + 1)],
            [gap(50, HOUR + 2, 1, "disk_floor"), mark(HOUR + 3)],
            [mark(HOUR + 4), gap(60, HOUR + 5, 2, "recorder_overflow")],
        ]
        ends = []
        for batch in rows:
            append(path, batch)
            if padding:
                with path.open("ab") as stream:
                    stream.write(b"\0" * 3)
            ends.append(path.stat().st_size)
        return path, path.read_bytes(), ends

    def released(self, path, source, start=0, digest=None):
        sealed = Sealed(path, source, start, digest)
        with io.BufferedReader(sealed) as stream:
            rows = list(read(path, raw=stream))
        return rows, sealed

    def decoded(self, *args):
        # A grown file must decode without error up to its boundary.
        try:
            return self.released(*args)
        except (EOFError, OSError, ValueError) as exc:
            self.fail(f"decode error {exc!r}")

    def test_every_cut_of_a_grown_file(self):
        for compressed, padding in ((True, False), (True, True), (False, False)):
            path, data, ends = self.members(compressed, padding)
            ino = path.stat().st_ino
            if compressed:
                boundaries = [end - 3 if padding else end for end in ends]
            else:
                boundaries = [i + 1 for i, byte in enumerate(data) if byte == 10]
            for cut in range(len(data) + 1):
                with self.subTest(compressed=compressed, padding=padding, cut=cut):
                    boundary = max([0, *(b for b in boundaries if b <= cut)])
                    # The file has grown past the captured size.
                    rows, sealed = self.decoded(path, (cut, 0, ino, 0))
                    copy = path.with_name("copy" + path.suffix)
                    copy.write_bytes(data[:boundary])
                    self.assertEqual(rows, list(read(copy)))
                    # Only padding may follow the last complete member.
                    self.assertLessEqual(boundary, sealed.boundary)
                    self.assertLessEqual(sealed.boundary, cut)
                    self.assertFalse(data[boundary : sealed.boundary].strip(b"\0"))
                    self.assertEqual(sealed.view().sha256, sealed.digest.hexdigest())

    def test_torn_tail_of_an_unchanged_file(self):
        # Nothing grew, so the torn member is passed on for today's error.
        for compressed in (True, False):
            path, data, ends = self.members(compressed)
            for cut in (ends[1] + 5, len(data) - 1):
                with self.subTest(compressed=compressed, cut=cut):
                    path.write_bytes(data[:cut])
                    source = with_pending(path, stamp(path))
                    with self.assertRaises((EOFError, ValueError)) as error:
                        self.released(path, source)
                    with self.assertRaises(type(error.exception)):
                        list(read(path))

    def test_resume_after_zero_padding(self):
        path, data, ends = self.members(True, padding=True)
        ino = path.stat().st_ino
        start = ends[0] - 3
        with path.open("rb") as stream:
            digest = replay.prefix_digest(stream, start)
        rows, sealed = self.decoded(path, (len(data), 0, ino, 0), start, digest)
        self.assertEqual(rows, list(read(path))[1:])
        self.assertEqual(sealed.boundary, len(data) - 3)
        with path.open("rb") as stream:
            self.assertEqual(
                replay.prefix_digest(stream, sealed.boundary).hexdigest(),
                sealed.digest.hexdigest(),
            )

    def test_garbage_tail_is_damage(self):
        # A byte that cannot start a member is damage even if the file grew.
        path, data, ends = self.members(True)
        path.write_bytes(data + b"A")
        source = (len(data) + 1, 0, path.stat().st_ino, 0)
        with path.open("ab") as stream:
            stream.write(gzip.compress(encode(mark(HOUR + 9))))
        with self.assertRaises(gzip.BadGzipFile):
            self.released(path, source)

    def test_replaced_file(self):
        path, data, ends = self.members(True)
        source = with_pending(path, stamp(path))
        new = path.with_name("new.gz")
        new.write_bytes(data)
        new.replace(path)
        with self.assertRaises(replay.SegmentMoved):
            self.released(path, source)

    def test_deadline(self):
        path, data, ends = self.members(True)
        sealed = Sealed(path, (len(data), 0, path.stat().st_ino, 0), deadline=0)
        with self.assertRaises(replay.ReadDeadline), io.BufferedReader(sealed) as stream:
            stream.read()

    def test_compressible_member_then_another(self):
        # A member can end while output is still limited.
        path = segment(self.base / "compressible", HOUR)
        path.parent.mkdir(parents=True)
        with gzip.open(path, "wb") as stream:
            stream.write(encode(mark(HOUR + 1)) * 300_000)
        append(path, [gap(50, HOUR + 2, 1, "disk_floor")])
        real = zlib.decompressobj

        class Counted:
            def __init__(self, *args):
                self.inner = real(*args)
                self.calls = 0
                self.past = b""

            def decompress(self, *args):
                self.calls += 1
                # The fixture needs about 200 bounded output chunks. Stop
                # a no-progress decoder before it copies the suffix repeatedly.
                if self.calls > 1_024:
                    raise AssertionError("member scan does not end")
                kept = len(self.inner.unused_data)
                output = self.inner.decompress(*args)
                self.past = self.inner.unused_data[kept:]
                return output

            @property
            def unconsumed_tail(self):
                # Before Python 3.14.8, input past the end was left here too.
                return self.inner.unconsumed_tail or self.past

            def __getattr__(self, name):
                return getattr(self.inner, name)

        source = (path.stat().st_size, 0, path.stat().st_ino, 0)
        with patch.object(replay.zlib, "decompressobj", Counted):
            rows, sealed = self.released(path, source)
        self.assertEqual(rows, list(read(path)))
        self.assertEqual(sealed.boundary, path.stat().st_size)

    def test_complete_unchanged_file(self):
        path, data, ends = self.members(True)
        rows, sealed = self.released(path, with_pending(path, stamp(path)))
        self.assertEqual(rows, list(read(path)))
        self.assertEqual(sealed.boundary, len(data))
        self.assertFalse(sealed.torn)

    def test_moved_file_is_not_proven(self):
        path, data, ends = self.members(True)
        rows, sealed = self.released(path, with_pending(path, stamp(path)))
        view = sealed.view()
        self.assertTrue(replay.proven(view))
        self.assertTrue(sealed.intact())
        path.rename(path.with_name("moved.gz"))
        try:
            self.assertFalse(replay.proven(view))
        except FileNotFoundError:
            self.fail("a moved file is reported as missing")
        # The lookup decides whether a vanished dependency has a replacement.
        with self.assertRaises(FileNotFoundError):
            sealed.intact()

    def test_marked_digest(self):
        # The digest of a first read's prefix, taken while reading more.
        for compressed, padding in ((True, False), (True, True), (False, False)):
            path, data, ends = self.members(compressed, padding)
            source = (len(data), 0, path.stat().st_ino, 0)
            for mark_at in (0, ends[0], ends[1]):
                with self.subTest(compressed=compressed, padding=padding, mark=mark_at):
                    sealed = Sealed(path, source, mark=mark_at)
                    with io.BufferedReader(sealed) as stream:
                        list(read(path, raw=stream))
                    with path.open("rb") as stream:
                        expected = replay.prefix_digest(stream, mark_at).hexdigest()
                    self.assertEqual(sealed.marked, expected)
                    with path.open("rb") as stream:
                        whole = replay.prefix_digest(stream, sealed.boundary).hexdigest()
                    self.assertEqual(sealed.view().sha256, whole)

    def test_truncated_file(self):
        path, data, ends = self.members(True)
        source = with_pending(path, stamp(path))
        with path.open("r+b") as stream:
            stream.truncate(ends[1])
        with self.assertRaises(Exception) as caught:
            self.released(path, source)
        self.assertIsInstance(caught.exception, replay.SegmentMoved)

    def test_long_plain_line_is_damage(self):
        # A line longer than any line the recorder writes is not held back.
        path, data, ends = self.members(False)
        with path.open("ab") as stream:
            stream.write(b"x" * 40)
        source = (len(data) + 40, 0, path.stat().st_ino, 0)
        with path.open("ab") as stream:
            stream.write(b"\n")
        with patch.object(replay, "MAX_LINE", 30), self.assertRaises(ValueError):
            self.released(path, source)

    def test_streaming_ends_with_its_member(self):
        # Later members are held back again until complete.
        path = segment(self.base / "streaming", HOUR)
        append(path, [gap(n, HOUR + 1, n, "disk_floor") for n in range(40)])
        append(path, [mark(HOUR + 2)])
        sealed_size = path.stat().st_size
        append(path, [mark(HOUR + 3)])
        data = path.read_bytes()
        source = (len(data) - 4, 0, path.stat().st_ino, 0)
        copy = path.with_name("copy.gz")
        copy.write_bytes(data[:sealed_size])
        with patch.object(replay, "BLOCK", 16), patch.object(replay, "MEMBER_LIMIT", 64):
            rows, sealed = self.decoded(path, source)
        self.assertEqual(rows, list(read(copy)))
        self.assertEqual(sealed.boundary, sealed_size)

    def test_large_member_streams(self):
        # Beyond the limit a member is passed on as it is read, as today.
        path, data, ends = self.members(True)
        ino = path.stat().st_ino
        with patch.object(replay, "MEMBER_LIMIT", 8):
            rows, sealed = self.decoded(path, (len(data), 0, ino, 0))
            self.assertEqual(rows, list(read(path)))
            with self.assertRaises(EOFError):
                self.released(path, (len(data) - 1, 0, ino, 0))


class Lookups(Base):
    def grow_during(self, phase, rows, reader=None, target=None):
        # Append rows once, at the named point of the first attempt.
        target = target or self.following
        reader = reader or Replay(self.root, index_mode="off")
        sizes = []
        original_read, original_stamp = replay.read, replay.stamp

        def grow():
            if not sizes:
                sizes.append(target.stat().st_size)
                if isinstance(rows, bytes):
                    # The recorder would not append after damage.
                    with target.open("ab") as stream:
                        stream.write(rows)
                else:
                    append(target, rows)
                self.assertGreater(target.stat().st_size, sizes[0])

        def reading(path, **kwargs):
            if phase == "scan" and path == target:
                grow()
            if phase == "reconstruct" and path == self.current:
                grow()
            yield from original_read(path, **kwargs)

        def stamping(path, *args):
            result = original_stamp(path, *args)
            if phase == "stamp" and path == target and args:
                grow()
            return result

        def reconstructing(*args):
            result = original_reconstruct(*args)
            if phase == "check":
                grow()
            return result

        original_reconstruct = replay.reconstruct
        with (
            patch.object(replay, "read", reading),
            patch.object(replay, "stamp", stamping),
            patch.object(replay, "reconstruct", reconstructing),
            patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
        ):
            answer = reader.at("1", T)
        return answer, sizes, attempts.call_count

    def test_growth_in_each_phase(self):
        append(self.following, [mark(HOUR + 1)])
        loss = gap(50, HOUR + 7, 1, "recorder_overflow")
        for phase in ("stamp", "scan", "reconstruct"):
            with self.subTest(phase=phase):
                self.setUp()
                append(self.following, [mark(HOUR + 1)])
                answer, sizes, attempts = self.grow_during(phase, [loss])
                self.assertEqual(attempts, 1)
                self.assertEqual(answer, self.static({self.following: sizes[0]}))
                self.assertEqual(answer["state"], "ok")
                later = Replay(self.root, index_mode="off").at("1", T)
                self.assertEqual(later.get("reason"), "recorder_overflow")

    def test_growth_before_final_check(self):
        # The final check runs only for an answer that is not unavailable.
        append(self.following, [mark(HOUR + 1)])
        loss = gap(50, HOUR + 7, 1, "recorder_overflow")
        answer, sizes, attempts = self.grow_during("check", [loss])
        self.assertEqual((attempts, answer["state"]), (1, "ok"))
        self.assertEqual(answer, self.static({self.following: sizes[0]}))

    def test_live_hour(self):
        # A lookup inside the hour being written, with no following hour.
        later = [checkpoint(150, bids={0.5: 1}), mark(160), gap(90, 170, 1, "disk_floor")]
        reader = Replay(self.root, index_mode="off")
        answer, sizes, attempts = self.grow_during(
            "reconstruct", later, reader=reader, target=self.current
        )
        self.assertEqual(attempts, 1)
        self.assertEqual(answer, self.static({self.current: sizes[0]}))
        self.assertEqual(answer["state"], "ok")
        self.assertEqual(reader.at("1", T).get("reason"), "disk_floor")

    def change_during_reconstruct(self, change, reader=None):
        reader = reader or Replay(self.root, index_mode="off")
        done = []
        original_read = replay.read

        def reading(path, **kwargs):
            if path == self.current and not done:
                done.append(True)
                change()
            yield from original_read(path, **kwargs)

        with (
            patch.object(replay, "read", reading),
            patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
        ):
            try:
                answer = reader.at("1", T)
            except Exception as exc:
                self.fail(f"lookup raised {exc!r}")
            return answer, attempts.call_count

    def plain_following(self, *rows):
        self.following = segment(self.root, HOUR, False)
        append(self.following, list(rows))

    def test_in_place_prefix_change(self):
        # Same file, same size or larger, different bytes before the boundary.
        for grow in (False, True):
            with self.subTest(grow=grow):
                self.setUp()
                self.plain_following(mark(HOUR + 1), gap(150, HOUR + 2, 1, "disk_floor"))
                data = self.following.read_bytes()

                def rewrite():
                    changed = data.replace(b'"start":150', b'"start": 50')
                    with self.following.open("r+b") as stream:
                        stream.write(changed + (encode(mark(HOUR + 9)) if grow else b""))
                    later(self.following)

                answer, attempts = self.change_during_reconstruct(rewrite)
                self.assertEqual(attempts, 2)
                self.assertEqual(answer, dict(t=T, state="unavailable", reason="disk_floor"))

    def test_truncation(self):
        self.plain_following(mark(HOUR + 1), mark(HOUR + 2))
        size = len(encode(mark(HOUR + 1)))

        def truncate():
            with self.following.open("r+b") as stream:
                stream.truncate(size)

        answer, attempts = self.change_during_reconstruct(truncate)
        self.assertEqual(attempts, 2)
        self.assertEqual(answer, self.static({}))

    def test_archive_move(self):
        # Retry and read the moved hour, as before.
        for moved in ("current", "following"):
            with self.subTest(moved=moved):
                self.setUp()
                append(self.following, [mark(HOUR + 1)])
                path = getattr(self, moved)

                def archive():
                    target = self.root / "archive" / path.relative_to(self.root)
                    target.parent.mkdir(parents=True)
                    path.replace(target)

                answer, attempts = self.change_during_reconstruct(archive)
                self.assertEqual(attempts, 2)
                self.assertEqual(answer["state"], "ok", answer)
                self.assertEqual(answer, self.static({}))

    def test_compressed_copy_beside_plain_hour(self):
        self.plain_following(mark(HOUR + 1))

        def copy():
            append(segment(self.root, HOUR), [gap(50, HOUR + 2, 1, "disk_floor")])

        answer, attempts = self.change_during_reconstruct(copy)
        self.assertEqual(attempts, 2)
        self.assertEqual(answer, self.static({}))
        self.assertEqual(answer.get("reason"), "disk_floor")

    def test_archived_hour_changes(self):
        # An archived hour has no live-prefix view and must stay unchanged.
        archived = self.root / "archive" / self.current.relative_to(self.root)
        archived.parent.mkdir(parents=True)
        self.current.replace(archived)
        self.current = archived

        def regrow():
            new = archived.with_name("new.gz")
            new.write_bytes(archived.read_bytes())
            append(new, [mark(102)])
            new.replace(archived)

        answer, attempts = self.change_during_reconstruct(regrow)
        self.assertEqual(attempts, 2)
        self.assertEqual(answer["state"], "ok", answer)
        self.assertEqual(answer, self.static({}))

    def test_following_hour_appears(self):
        def create():
            append(self.following, [gap(50, HOUR + 2, 1, "disk_floor")])

        answer, attempts = self.change_during_reconstruct(create)
        self.assertEqual(attempts, 2)
        self.assertEqual(answer.get("reason"), "disk_floor")

    def test_following_hour_removed(self):
        # A dependency that vanishes without a replacement is not treated as
        # an absent following hour, as before.
        append(self.following, [mark(HOUR + 1)])

        def remove():
            self.following.unlink()

        answer, attempts = self.change_during_reconstruct(remove)
        self.assertEqual(answer, dict(t=T, state="unavailable", reason="invalid_recording"))

    def test_following_hour_gone_at_final_check(self):
        # The final check can lose a race with a removal.
        append(self.following, [mark(HOUR + 1)])
        reader = Replay(self.root, index_mode="off")
        original, original_reconstruct = replay.source_at, replay.reconstruct
        state = []

        def reconstructing(*args):
            result = original_reconstruct(*args)
            state.append("built")
            return result

        def locating(root, t, observed):
            if t >= HOUR and state == ["built"]:
                state.append("gone")
                return None
            return original(root, t, observed)

        with (
            patch.object(replay, "reconstruct", reconstructing),
            patch.object(replay, "source_at", locating),
            patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
        ):
            try:
                answer = reader.at("1", T)
            except Exception as exc:
                self.fail(f"lookup raised {exc!r}")
        self.assertEqual(attempts.call_count, 2)
        self.assertEqual(answer, self.static({}))

    def second_read(self, change):
        # A lookup in a live hour with no checkpoint reads it, then reads
        # it again after the previous hour.
        self.current.unlink()
        append(self.current, [checkpoint(HOUR - 100), mark(HOUR - 50)])
        live = segment(self.root, HOUR, False)
        append(live, [mark(HOUR + 1), mark(HOUR + 100)])
        reader = Replay(self.root, index_mode="off")
        reads = []
        original_read = replay.read

        def reading(path, **kwargs):
            if path == live:
                reads.append(path)
                if len(reads) == 2:
                    change(live)
            yield from original_read(path, **kwargs)

        with (
            patch.object(replay, "read", reading),
            patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
        ):
            answer = reader.at("1", HOUR + 50)
        return answer, attempts.call_count, reads

    def test_second_read_extends_the_first(self):
        sizes = []

        def grow(live):
            sizes.append(live.stat().st_size)
            append(live, [mark(HOUR + 101)])

        answer, attempts, reads = self.second_read(grow)
        self.assertEqual((attempts, len(reads)), (1, 2))
        self.assertEqual(answer["state"], "ok", answer)
        live = segment(self.root, HOUR, False)
        self.assertEqual(answer, self.static({live: sizes[0]}, HOUR + 50))

    def test_second_read_sees_other_bytes(self):
        changed = []

        def rewrite(live):
            if not changed:
                changed.append(True)
                data = live.read_bytes().replace(b'"t":3600001', b'"t":3600002')
                with live.open("r+b") as stream:
                    stream.write(data)

        answer, attempts, reads = self.second_read(rewrite)
        self.assertEqual(attempts, 2)
        self.assertEqual(answer["state"], "ok", answer)

    def test_replacement_with_the_same_prefix(self):
        # Equal bytes in a new file are a different recording.
        append(self.following, [mark(HOUR + 1)])

        def replace():
            new = self.following.with_name("new.gz")
            new.write_bytes(self.following.read_bytes())
            append(new, [mark(HOUR + 2)])
            new.replace(self.following)

        answer, attempts = self.change_during_reconstruct(replace)
        self.assertEqual(attempts, 2)
        self.assertEqual(answer, self.static({}))

    def test_marker_during_decode_error(self):
        # Damage found while a repair is being published is read again.
        good = gzip.compress(encode(mark(150)))
        bad = bytearray(gzip.compress(encode(mark(160))))
        bad[-8] ^= 1
        with self.current.open("ab") as stream:
            stream.write(good + bytes(bad))
        reader = Replay(self.root, index_mode="off")
        original_read = replay.read
        published = []

        def reading(path, **kwargs):
            if path == self.current and not published:
                published.append(True)
                with self.current.open("ab") as stream:
                    stream.write(gzip.compress(encode(mark(170))))
                self.current.with_name(PENDING).write_bytes(pending_marker(0))
            yield from original_read(path, **kwargs)

        with (
            patch.object(replay, "read", reading),
            patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
        ):
            answer = reader.at("1", 200)
        self.assertEqual(attempts.call_count, 2)
        self.assertEqual(answer, self.static({}, 200))

    def test_same_size_replacement(self):
        self.plain_following(gap(150, HOUR + 2, 1, "disk_floor"))

        def replace():
            new = self.following.with_name("new.jsonl")
            new.write_bytes(self.following.read_bytes().replace(b'"start":150', b'"start": 50'))
            self.assertEqual(new.stat().st_size, self.following.stat().st_size)
            new.replace(self.following)

        answer, attempts = self.change_during_reconstruct(replace)
        self.assertEqual(attempts, 2)
        self.assertEqual(answer, dict(t=T, state="unavailable", reason="disk_floor"))

    def test_pending_marker(self):
        # A repair marker for the live hour appears during the read.
        marker = pending_marker(0)

        def publish():
            self.current.with_name(PENDING).write_bytes(marker)

        answer, attempts = self.change_during_reconstruct(publish)
        self.assertEqual(attempts, 2)
        self.assertEqual(answer, dict(t=T, state="unavailable", reason="write_error"))
        self.assertEqual(answer, self.static({}))

    def test_marker_changed_before_validation(self):
        # A marker that was invalid when captured but has since changed is
        # read again rather than reported as damage.
        append(self.following, [mark(HOUR + 1)])
        marker = self.following.with_name(PENDING)
        marker.write_bytes(b"{}")
        valid = pending_marker(HOUR)
        original = replay.parse_pending

        def parsing(data, hour):
            if data == b"{}":
                marker.write_bytes(valid)
            return original(data, hour)

        reader = Replay(self.root, index_mode="off")
        with (
            patch.object(replay, "parse_pending", parsing),
            patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
        ):
            answer = reader.at("1", T)
        self.assertEqual(attempts.call_count, 2)
        self.assertEqual(answer["state"], "ok", answer)
        self.assertEqual(answer, self.static({}))

    def test_damaged_following_hour(self):
        # Damage before the boundary is the recording's, even while it grows.
        good = gzip.compress(encode(mark(HOUR + 1)))
        bad = bytearray(gzip.compress(encode(mark(HOUR + 2))))
        bad[-8] ^= 1
        self.following.parent.mkdir(parents=True)
        self.following.write_bytes(good + bytes(bad))
        answer, sizes, attempts = self.grow_during(
            "scan", gzip.compress(encode(mark(HOUR + 3)))
        )
        self.assertEqual(attempts, 1)
        self.assertEqual(answer, dict(t=T, state="unavailable", reason="invalid_recording"))
        self.assertEqual(answer, self.static({self.following: sizes[0]}))

    def test_version_one_following_hour(self):
        append(self.following, [dict(mark(HOUR + 1), v=1)])
        answer, sizes, attempts = self.grow_during("scan", [mark(HOUR + 3)])
        self.assertEqual(attempts, 1)
        self.assertEqual(answer.get("reason"), "format_version")
        self.assertEqual(answer, self.static({self.following: sizes[0]}))

    def test_backdated_gap_while_growing(self):
        append(self.following, [gap(50, HOUR + 1, 1, "recorder_overflow")])
        answer, sizes, attempts = self.grow_during("scan", [mark(HOUR + 3)])
        self.assertEqual(attempts, 1)
        self.assertEqual(answer.get("reason"), "recorder_overflow")
        self.assertEqual(answer, self.static({self.following: sizes[0]}))

    def test_torn_member_completed_during_lookup(self):
        whole = gzip.compress(encode(gap(50, HOUR + 2, 1, "recorder_overflow")))
        append(self.following, [mark(HOUR + 1)])
        sealed = self.following.stat().st_size
        with self.following.open("ab") as stream:
            stream.write(whole[:-4])
        original_read = replay.read

        def reading(path, **kwargs):
            if path == self.following:
                with self.following.open("ab") as stream:
                    stream.write(whole[-4:])
            yield from original_read(path, **kwargs)

        reader = Replay(self.root, index_mode="off")
        with (
            patch.object(replay, "read", reading),
            patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
        ):
            answer = reader.at("1", T)
        self.assertEqual(attempts.call_count, 1)
        self.assertEqual(answer, self.static({self.following: sealed}))
        self.assertEqual(answer["state"], "ok")
        self.assertEqual(reader.at("1", T).get("reason"), "recorder_overflow")

    def test_torn_large_member_retried(self):
        # A member passed on as it streams can complete only by growth.
        whole = gzip.compress(encode(gap(150, HOUR + 2, 1, "recorder_overflow")))
        append(self.following, [mark(HOUR + 1)])
        with self.following.open("ab") as stream:
            stream.write(whole[:-4])
        original_read = replay.read
        reader = Replay(self.root, index_mode="off")

        def reading(path, **kwargs):
            try:
                yield from original_read(path, **kwargs)
            except EOFError:
                with self.following.open("ab") as stream:
                    stream.write(whole[-4:])
                raise

        with (
            patch.object(replay, "MEMBER_LIMIT", 8),
            patch.object(replay, "read", reading),
            patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
        ):
            answer = reader.at("1", T)
        self.assertEqual(attempts.call_count, 2)
        self.assertEqual(answer["state"], "ok")
        self.assertEqual(answer, self.static({}))

    def test_cached_follower_grows(self):
        # A reader that already scanned this size of the following hour
        # proves the same prefix when the hour grows during the lookup.
        append(self.following, [mark(HOUR + 1)])
        reader = Replay(self.root, index_mode="off")
        self.assertEqual(reader.at("1", T)["state"], "ok")
        reader.cache.clear()
        answer, sizes, attempts = self.grow_during(
            "reconstruct", [gap(50, HOUR + 2, 1, "disk_floor")], reader=reader
        )
        self.assertEqual(attempts, 1)
        self.assertEqual(answer, self.static({self.following: sizes[0]}))

    def test_gap_scan_prefix_proved(self):
        # An unavailable answer skips the final check, so the scan itself
        # must prove the bytes that its gaps came from.
        self.plain_following(gap(50, HOUR + 2, 1, "disk_floor"), mark(HOUR + 3))
        data = self.following.read_bytes()
        original_read = replay.read
        changed = []

        def reading(path, **kwargs):
            yield from original_read(path, **kwargs)
            if path == self.following and not changed:
                changed.append(True)
                with self.following.open("r+b") as stream:
                    stream.write(data.replace(b"disk_floor", b"recovered!"))
                later(self.following)

        reader = Replay(self.root, index_mode="off")
        with (
            patch.object(replay, "read", reading),
            patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
        ):
            answer = reader.at("1", T)
        # Both versions of the loss stay in the evidence of this request.
        self.assertEqual(attempts.call_count, 2)
        self.assertEqual(answer["state"], "unavailable")


class Resume(Base):
    def scanned_from(self, reader):
        # The offset each follower scan started at.
        starts = []
        original = Sealed.__init__

        def init(sealed, path, source, start=0, *args, **kwargs):
            if path == self.following:
                starts.append(start)
            return original(sealed, path, source, start, *args, **kwargs)

        return starts, patch.object(Sealed, "__init__", init)

    def test_long_lived_reader_matches_cold_reader(self):
        append(self.following, [checkpoint(HOUR + 1, session="t"), mark(HOUR + 2)])
        reader = Replay(self.root, index_mode="off")
        starts, scanned = self.scanned_from(reader)
        steps = [
            [mark(HOUR + 3)],
            [gap(150, HOUR + 4, 1, "disk_floor")],
            [dict(v=FORMAT_VERSION, t=HOUR + 5, type="start")],
            [mark(HOUR + 6)],
            [gap(80, HOUR + 7, 1, "recorder_overflow")],
            # Opening evidence is only the start of the hour.
            [checkpoint(HOUR + 8, session="u")],
        ]
        for rows in [[], *steps]:
            if rows:
                append(self.following, rows)
            before = self.following.stat().st_size
            with scanned:
                answer = reader.at("1", T)
            with self.subTest(rows=rows):
                self.assertEqual(answer, Replay(self.root, index_mode="off").at("1", T))
                kept = reader.scans.get(self.following)
                self.assertIsNotNone(kept)
                fresh = Replay(self.root, index_mode="off")
                fresh.at("1", T)
                self.assertEqual(kept.gaps, fresh.scans[self.following].gaps)
                self.assertEqual(kept.opening, fresh.scans[self.following].opening)
                self.assertEqual(kept.view.boundary, before)
        self.assertEqual(answer.get("reason"), "recorder_overflow")
        self.assertEqual(starts[0], 0)
        self.assertTrue(all(start > 0 for start in starts[1:]), starts)

    def test_open_opening_is_rescanned(self):
        # Only rows that cannot end the opening evidence so far.
        online = dict(v=FORMAT_VERSION, t=HOUR + 1, type="online", slot=0, session="t")
        append(self.following, [online])
        reader = Replay(self.root, index_mode="off")
        reader.at("1", T)
        self.assertNotIn(self.following, reader.scans)
        append(self.following, [checkpoint(HOUR + 2, session="t")])
        starts, scanned = self.scanned_from(reader)
        with scanned:
            reader.at("1", T)
        self.assertEqual(starts, [0])
        self.assertIn(("checkpoint", "1", "t"), reader.scans[self.following].opening)

    def test_changed_prefix_is_rescanned(self):
        self.following = segment(self.root, HOUR, False)
        append(self.following, [checkpoint(HOUR + 1), gap(150, HOUR + 2, 1, "disk_floor")])
        reader = Replay(self.root, index_mode="off")
        self.assertEqual(reader.at("1", T)["state"], "ok")
        data = self.following.read_bytes().replace(b'"start":150', b'"start": 50')
        with self.following.open("r+b") as stream:
            stream.write(data)
        append(self.following, [mark(HOUR + 3)])
        starts, scanned = self.scanned_from(reader)
        with scanned:
            answer = reader.at("1", T)
        self.assertEqual(answer.get("reason"), "disk_floor")
        self.assertEqual(starts, [0])

    def test_replaced_or_marked_file_is_rescanned(self):
        # Equal bytes in a different file, or a new repair marker, start over.
        append(self.following, [checkpoint(HOUR + 1), mark(HOUR + 2)])
        for change in ("replace", "marker"):
            with self.subTest(change=change):
                reader = Replay(self.root, index_mode="off")
                reader.at("1", T)
                self.assertIn(self.following, reader.scans)
                if change == "replace":
                    new = self.following.with_name("new.gz")
                    new.write_bytes(self.following.read_bytes())
                    append(new, [mark(HOUR + 3)])
                    new.replace(self.following)
                else:
                    append(self.following, [mark(HOUR + 3)])
                    self.following.with_name(PENDING).write_bytes(pending_marker(HOUR))
                starts, scanned = self.scanned_from(reader)
                with scanned:
                    reader.at("1", T)
                self.assertEqual(starts, [0])
                self.following.with_name(PENDING).unlink(missing_ok=True)

    def test_resume_needs_a_longer_capture(self):
        append(self.following, [checkpoint(HOUR + 1), mark(HOUR + 2)])
        reader = Replay(self.root, index_mode="off")
        reader.at("1", T)
        prior = reader.scans[self.following]
        source = with_pending(self.following, stamp(self.following))
        self.assertTrue(replay.resumes(prior, self.following, source))
        shorter = (prior.view.boundary - 1, *source[1:])
        self.assertFalse(replay.resumes(prior, self.following, shorter))

    def test_state_limit(self):
        append(self.following, [checkpoint(HOUR + 1)])
        append(self.following, [gap(150 + i, HOUR + 2, 1, "disk_floor") for i in range(3)])
        with patch.object(replay, "STATE_LIMIT", 3):
            reader = Replay(self.root, index_mode="off")
            reader.at("1", T)
            self.assertNotIn(self.following, reader.scans)
        with patch.object(replay, "STATE_LIMIT", 4):
            reader = Replay(self.root, index_mode="off")
            reader.at("1", T)
            self.assertIn(self.following, reader.scans)

    def test_oversized_evidence_is_not_kept(self):
        # Losses that start at the end of the hour leave this answer usable.
        append(self.following, [checkpoint(HOUR + 1)])
        append(self.following, [gap(HOUR - 1, HOUR + 2, 1, "disk_floor") for _ in range(3)])
        for limit, kept in ((3, 0), (5, 1)):
            with self.subTest(limit=limit), patch.object(replay, "STATE_LIMIT", limit):
                reader = Replay(self.root, index_mode="off")
                for _ in range(2):
                    self.assertEqual(reader.at("1", T)["state"], "ok")
                self.assertEqual((len(reader.gap_cache), len(reader.cache)), (kept, kept))

    def test_late_answer_is_a_deadline(self):
        # Even the last step, after every check inside the lookup.
        clock = [0.0]
        original = Replay.lookup

        def late(*args):
            result = original(*args)
            clock[0] = 3
            return result

        with (
            patch.object(replay.time, "monotonic", lambda: clock[0]),
            patch.object(Replay, "lookup", late),
        ):
            answer = Replay(self.root, index_mode="off").at("1", T)
        self.assertEqual(answer.get("reason"), "recorder_deadline")

    def test_late_error_is_a_deadline(self):
        clock = [0.0]

        def late(*args):
            clock[0] = 3
            raise ValueError("damaged")

        with (
            patch.object(replay.time, "monotonic", lambda: clock[0]),
            patch.object(Replay, "lookup", late),
        ):
            reader = Replay(self.root, index_mode="off")
            self.assertEqual(reader.at("1", T).get("reason"), "recorder_deadline")

    def test_late_admission_error_is_a_deadline(self):
        for late, reason in ((0, "recorder_busy"), (3, "recorder_deadline")):
            clock = [0.0]

            def refuse(*args, late=late):
                clock[0] = late
                raise replay.AdmissionBusy("all archive scans busy")

            with (
                self.subTest(reason=reason),
                patch.object(replay.time, "monotonic", lambda: clock[0]),
                patch.object(Replay, "lookup", refuse),
            ):
                answer = Replay(self.root, index_mode="off").at("1", T)
                self.assertEqual(answer.get("reason"), reason)

    def test_oversized_archive_evidence_is_not_kept(self):
        # A full read, whose losses do not reach back before the hour, and a
        # damaged file whose result is only an error.
        losses = [gap(150 + i, 160 + i, 1, "disk_floor") for i in range(3)]
        for damaged in (False, True):
            for limit, kept in ((2, False), (9, True)):
                with (
                    self.subTest(damaged=damaged, limit=limit),
                    patch.object(replay, "STATE_LIMIT", limit),
                ):
                    self.setUp()
                    hour = HOUR if damaged else 0
                    path = self.following if damaged else self.current
                    if damaged:
                        append(
                            path,
                            [
                                checkpoint(HOUR + 1),
                                *[gap(150 + i, HOUR + 2, 1, "disk_floor") for i in range(3)],
                            ],
                        )
                        with path.open("ab") as file:
                            file.write(gzip.compress(b"{bad\n"))
                    else:
                        append(path, losses)
                    archived = segment(self.root / "archive", hour)
                    archived.parent.mkdir(parents=True)
                    path.replace(archived)
                    Replay(self.root, index_mode="off").at("1", T)
                    self.assertEqual(any(key[0] == archived for key in replay._archives), kept)

    def test_oversized_scan_serves_the_whole_lookup(self):
        # The index attempt and the ordinary read need the same following hour.
        append(self.following, [gap(HOUR - 1, HOUR + 2, 1, "disk_floor") for _ in range(3)])
        original = Replay.rebuild
        scans = []

        def rebuild(reader, *args):
            scans.append(args[0])
            return original(reader, *args)

        with (
            patch.object(replay, "STATE_LIMIT", 2),
            patch.object(Replay, "rebuild", rebuild),
        ):
            for _ in range(2):
                scans.clear()
                reader = Replay(self.root, index=self.base / "empty")
                self.assertEqual(reader.at("1", T)["state"], "ok")
                self.assertEqual(len(scans), 1)

    def test_oversized_archive_scan_is_not_kept(self):
        append(self.following, [gap(150 + i, HOUR + 2, 1, "disk_floor") for i in range(3)])
        archived = segment(self.root / "archive", HOUR)
        archived.parent.mkdir(parents=True)
        self.following.replace(archived)
        for limit, kept in ((2, False), (3, True)):
            with self.subTest(limit=limit), patch.object(replay, "STATE_LIMIT", limit):
                Replay(self.root, index_mode="off").at("1", T)
                self.assertEqual(any(key[0] == archived for key in replay._archives), kept)

    def test_loss_rows_stop_at_the_deadline(self):
        losses = [gap(HOUR + n, HOUR + n + 1, 1, "disk_floor") for n in range(3000)]
        append(self.current, losses)
        clock = [0.0]
        original = replay.is_repair_gap

        def slow(row):
            clock[0] += row["start"] >= HOUR and self.reading[0]
            return original(row)

        self.reading = [0]
        view = replay.PriceScan.apply

        def applied(*args):
            # Reading is over. Only the loss rows remain.
            self.reading[0] = 1
            return view(*args)

        with (
            patch.object(replay.time, "monotonic", lambda: clock[0]),
            patch.object(replay, "is_repair_gap", slow),
            patch.object(replay.PriceScan, "apply", applied),
        ):
            reader = Replay(self.root, 100, index_mode="off")
            self.assertEqual(reader.at("1", T).get("reason"), "recorder_deadline")
        self.assertLess(clock[0], 1100)

    def test_resume_after_timed_out_scan(self):
        append(self.following, [checkpoint(HOUR + 1), mark(HOUR + 2)])
        reader = Replay(self.root, 0.05, index_mode="off")
        original_read = replay.read
        held = []

        def slow(path, **kwargs):
            if path == self.following and not held:
                held.append(True)
                time.sleep(0.3)
            yield from original_read(path, **kwargs)

        with patch.object(replay, "read", slow):
            self.assertEqual(reader.at("1", T).get("reason"), "recorder_deadline")
        reader.pending[1].result(5)
        first = self.following.stat().st_size
        append(self.following, [mark(HOUR + 3)])
        reader.timeout = 2
        starts, scanned = self.scanned_from(reader)
        with scanned:
            second = reader.at("1", T)
        self.assertEqual(second["state"], "ok", second)
        self.assertEqual(starts, [first])

    def test_kept_scans_are_capped(self):
        reader = Replay(self.root, index_mode="off")
        for n in range(65):
            view = replay.View(self.base / f"{n}.gz", n, 0, "", ())
            reader.keep(replay.GapIndex([], view=view, resumable=True))
        self.assertEqual(len(reader.scans), 64)
        self.assertNotIn(self.base / "0.gz", reader.scans)
        self.assertIn(self.base / "64.gz", reader.scans)

    def test_old_scans_dropped(self):
        append(self.following, [checkpoint(HOUR + 1, session="t")])
        reader = Replay(self.root, index_mode="off")
        for n in range(3):
            append(self.following, [mark(HOUR + 2 + n)])
            reader.at("1", T)
        self.assertEqual([key[0] for key in reader.gap_cache], [self.following])
