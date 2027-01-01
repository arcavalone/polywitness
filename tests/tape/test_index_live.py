"""Compare partial replay with the ordinary reader on the same journal bytes."""

import gzip
import hashlib
import io
import json
import os
import subprocess
import threading
import zlib
from base64 import b64decode, b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, call, patch

from polywitness.config import load
from polywitness.tape import auto_index, index, index_blocks, index_history, index_live, replay
from polywitness.tape.core import Tape
from polywitness.tape.index_live import Changed, LiveIndex
from polywitness.tape.recorder import (
    HOUR,
    Recorder,
    append,
    encode,
    gap,
    packed,
)
from polywitness.tape.repair import PENDING, repair_gap
from polywitness.tape.replay import Replay

from .helpers import Capture, change, snapshot
from .test_index_auto import wait_for, wait_for_builder
from .test_live_prefix import Base, T, checkpoint, mark, pending_marker


class Fixture(Base):
    def setUp(self):
        super().setUp()
        self.cache = self.base / "cache"
        self.live = LiveIndex(self.root.resolve(), self.cache.resolve(), 0)
        self.reader = Replay(self.root, index=self.cache)

    def publish(self, live=None):
        live = live or self.live
        live.fold()
        return live.publish(0, self.fail)

    def final(self):
        return index.build(
            self.root, self.cache, [index.label(0)], floor=0, progress=lambda _: None
        )

    def compare(self, t=T, reader=None, *, expected=None, asset="1"):
        reader = reader or self.reader
        answer = reader.at(asset, t)
        full = Replay(self.root, index_mode="off").at(asset, t)
        self.assertEqual(answer, full)
        if expected:
            self.assertEqual(reader.last_index, expected)
        return answer

    @contextmanager
    def seeded(self, ref):
        """The following hour's scan continues from this partial index."""
        with patch.object(replay, "live_gaps", wraps=replay.live_gaps) as scan:
            yield
        # The second scan is the plain reader that compare() checks against.
        prior = scan.call_args_list[0].args[-1]
        self.assertIsNotNone(prior)
        self.assertEqual(prior.view.boundary, ref["boundary"])

    def artifact(self, ref):
        return self.cache / (ref["generation"] + ".pwi")

    def pointer(self):
        return self.cache / index_live.name(0)


class Answers(Fixture):
    def test_extend_at_complete_members(self):
        self.live.fold()
        self.assertEqual(self.live.boundary, self.current.stat().st_size)
        first = self.publish()
        self.assertEqual(first["rows"], 2)
        self.assertEqual(self.live.unpublished, 0)
        tail = packed(self.current, [checkpoint(120, bids={0.33: 7}), mark(130)])
        with self.current.open("ab") as stream:
            stream.write(tail[:1])
        self.assertEqual(self.live.fold(), 0)
        self.assertEqual(self.live.boundary, first["boundary"])
        with self.current.open("ab") as stream:
            stream.write(tail[1:-1])
        self.assertEqual(self.live.fold(), 0)
        self.assertEqual(self.live.digest.hexdigest(), first["sha256"])
        with self.current.open("ab") as stream:
            stream.write(tail[-1:])
        self.assertEqual(self.live.fold(), 2)
        self.assertEqual(self.live.unpublished, 2)
        for t in (2, 100, 120, 130, 131):
            self.compare(t, expected="used")
        second = self.publish()
        self.assertEqual(second["rows"], 4)
        self.assertEqual(second["boundary"], self.current.stat().st_size)
        self.assertEqual(
            second["sha256"], hashlib.sha256(self.current.read_bytes()).hexdigest()
        )
        self.assertNotEqual(first["generation"], second["generation"])
        # The later members extend the first block instead of adding one.
        self.assertEqual(len(self.live.compiler.directory), 1)
        block = self.live.compiler.directory[0]
        self.assertEqual((block[0], *block[3][1:3]), (0, 0, second["boundary"]))
        self.assertEqual(self.compare(125, expected="used")["bids"], [(0.33, 7)])
        self.assertEqual(self.compare(70, expected="used")["bids"], [(0.25, 3)])

    def test_loss_in_tail(self):
        self.publish()
        for row, reason in [
            (gap(50, 112, 2, "disk_floor"), "disk_floor"),
            (
                dict(gap(50, 112, 2, "reader_overflow"), session="s", open=True),
                "reader_overflow",
            ),
            (dict(gap(50, 112, 1, "disconnect"), session="s"), "stale_conn"),
            (repair_gap(50, 112), "write_error"),
        ]:
            with self.subTest(reason=reason):
                original = self.current.read_bytes()
                append(self.current, [row])
                result = self.compare(expected="used")
                self.assertEqual(result.get("reason") or result["state"], reason)
                self.compare(45, expected="used")
                self.current.write_bytes(original)

    def test_loss_in_prefix_and_recovery_in_tail(self):
        append(self.current, [dict(gap(50, 110, 1, "reader_overflow"), open=True, session="s")])
        self.publish()
        self.assertEqual(self.compare(expected="used")["reason"], "reader_overflow")
        append(
            self.current, [dict(gap(50, 115, 1, "reader_overflow"), open=False, session="s")]
        )
        self.compare(115, expected="used")
        append(self.current, [repair_gap(112, 121), checkpoint(130), mark(142)])
        self.assertEqual(self.compare(120, expected="used")["reason"], "write_error")
        self.assertEqual(self.compare(131, expected="used")["state"], "ok")
        self.publish()
        self.assertEqual(self.compare(131, expected="repair_gap")["state"], "ok")

    def test_corruption_and_version_in_tail(self):
        self.publish()
        original = self.current.read_bytes()
        for data in (
            b"wrong",
            packed(self.current, [mark(120)])[:-4],
            gzip.compress(b"no json\n"),
            packed(self.current, [dict(mark(120), v=1)]),
            packed(self.current, [dict(mark(120), type="event")]),
        ):
            with self.subTest(data=data[:5]):
                self.current.write_bytes(original + data)
                with patch.object(replay, "live_rows", wraps=replay.live_rows) as rows:
                    answer = self.reader.at("1", T)
                self.assertEqual(answer, Replay(self.root, index_mode="off").at("1", T))
                self.assertEqual(answer["state"], "unavailable")
                self.assertEqual(rows.call_count, 1)
                self.assertGreater(rows.call_args.args[5], 0)

    def test_ordinary_continuity_errors_are_read_once(self):
        ref = self.publish()
        raw = self.current.read_bytes()
        for row in (
            dict(mark(120), type="online", session="fresh"),
            dict(mark(120), type="event", session="s", asset="1", event={}),
            dict(mark(120), type="checkpoint", asset="1", book=[]),
            dict(mark(120), type="online", slot=2, session="new"),
        ):
            with self.subTest(row=row):
                self.current.write_bytes(raw + packed(self.current, [row]))
                plain = Replay(self.root, index_mode="off").at("1", T)
                if "slot" in row:
                    self.assertEqual(plain["state"], "ok")
                else:
                    self.assertEqual(plain["reason"], "invalid_recording")
                with patch.object(replay, "live_rows", wraps=replay.live_rows) as rows:
                    self.assertEqual(Replay(self.root, index=self.cache).at("1", T), plain)
                self.assertEqual(
                    [call.args[5] if len(call.args) > 5 else 0 for call in rows.call_args_list],
                    [ref["boundary"]],
                )

    def test_session_and_state_after_prefix(self):
        self.publish()
        raw = self.current.read_bytes()
        event = dict(
            v=2, t=110, type="event", event={"kind": "down"}, session="other", asset="1"
        )
        for row, reason in (
            (event, "session_mismatch"),
            (dict(checkpoint(110), state="dirty"), "checkpoint_state"),
        ):
            with self.subTest(reason=reason):
                self.current.write_bytes(raw + packed(self.current, [row]))
                self.assertEqual(self.compare(111, expected="used")["reason"], reason)

    def test_interruption_and_restart(self):
        self.publish()
        append(self.current, [dict(mark(200), type="start")])
        self.assertEqual(self.compare(170, expected="used")["reason"], "recording_gap")
        append(self.current, [checkpoint(203, session="b"), mark(222)])
        for t in (101, 140, 199, 200, 201, 203, 215, 222):
            self.compare(t, expected="used")
        self.publish()
        for t in (101, 140, 199, 200, 201, 203, 215, 222):
            self.compare(t, expected="used")

    def test_prices_from_real_tape(self):
        rows = Capture()
        tape = Tape(load(env={})["tape"], rows)
        tape.up(120, 0, "s", ["1"])
        tape.frame(121, 0, "s", json.dumps(snapshot()))
        tape.checkpoint(122)
        append(self.current, rows)
        self.publish()
        rows.clear()
        for i in range(40):
            tape.frame(123 + i, 0, "s", json.dumps(change(size=i + 1)))
        tape.tick(170)
        append(self.current, rows)
        for t in (100, 121, 122, 123, 147, 170):
            self.compare(t, expected="used")
        self.publish()
        for t in (100, 121, 122, 123, 147, 170):
            self.compare(t, expected="used")

    def test_zero_rows_seeded_from_previous(self):
        self.final()
        append(self.following, [dict(mark(HOUR + 250), type="start"), checkpoint(HOUR + 251)])
        with (
            patch.object(replay, "live_rows", wraps=replay.live_rows) as rows,
            patch.object(index_live, "prefix", wraps=index_live.prefix) as opened,
        ):
            result = self.reader.at("1", HOUR + 15)
        self.assertNotIn(0, [c.args[2] for c in opened.call_args_list])
        self.assertEqual(self.reader.last_index, "used")
        self.assertEqual(result, self.static({}, HOUR + 15))
        self.assertEqual(result["reason"], "recording_gap")
        self.assertTrue(rows.call_args_list)
        self.assertTrue(all(call.args[0][0] == self.following for call in rows.call_args_list))

    def test_previous_still_partial(self):
        self.publish()
        append(self.current, [mark(HOUR - 1)])
        append(self.following, [mark(HOUR + 102)])
        self.compare(HOUR + 23, expected="used")
        self.compare(HOUR + 28, expected="used", asset="absent")

    def opening(self):
        append(self.current, [checkpoint(HOUR - 20), mark(HOUR - 1)])
        self.final()
        rows = Capture()
        tape = Tape(load(env={})["tape"], rows)
        tape.up(HOUR - 20, 0, "s", ["1"])
        tape.frame(HOUR - 18, 0, "s", json.dumps(snapshot()))
        rows.clear()
        for size in (3, 5):
            tape.frame(HOUR + 12, 0, "s", json.dumps(change(price=0.37, size=size)))
        tape.checkpoint(HOUR + 25)
        append(self.following, rows)
        live = LiveIndex(self.root, self.cache, HOUR)
        live.fold()
        append(self.following, [mark(HOUR + 50), mark(HOUR + 70)])
        return live, rows[0], self.publish(live)["boundary"]

    def test_early_prices_before_first_checkpoint(self):
        with patch.object(index_history, "TARGET", 1):
            # Keep the second fold's members in a block of their own.
            _, _, cut = self.opening()
        append(self.following, [mark(HOUR + 90)])
        for ms in (5, 12, 20):
            with (
                self.subTest(ms=ms),
                patch.object(replay, "live_rows", wraps=replay.live_rows) as rows,
                patch.object(
                    index_history, "read_block", wraps=index_history.read_block
                ) as blocks,
            ):
                answer = self.reader.at("1", HOUR + ms)
                self.assertEqual(self.reader.last_index, "used")
                # One block from each file. The second live block is irrelevant.
                self.assertEqual(blocks.call_count, 2)
                self.assertTrue(all(len(c.args) >= 6 for c in rows.call_args_list))
                self.assertEqual([c.args[5] for c in rows.call_args_list], [cut, cut])
            self.assertEqual(answer, self.static({}, HOUR + ms))
            self.assertEqual(answer["bids"][0], (0.25, 3) if ms < 12 else (0.37, 5))
        append(self.following, [gap(HOUR + 9, HOUR + 101, 2, "disk_floor")])
        self.assertEqual(self.compare(HOUR + 15, expected="used")["reason"], "disk_floor")

    def test_final_early_continuation(self):
        self.opening()
        self.compare(HOUR + 12, expected="used")
        index.build_automatic(self.root, self.cache, HOUR, 0, self.fail)
        self.assertFalse((self.cache / index_live.name(HOUR)).exists())
        for ms in (5, 12, 20, 25, 30):
            with self.subTest(ms=ms):
                t = HOUR + ms
                plain = Replay(self.root, index_mode="off").at("1", t)
                reader = Replay(self.root, index=self.cache)
                with patch.object(replay, "live_rows", wraps=replay.live_rows) as rows:
                    for attempt in (reader, self.reader):
                        self.assertEqual(attempt.at("1", t), plain)
                        self.assertEqual(attempt.last_index, "used")
                    rows.assert_not_called()
                if ms < 25:
                    self.assertEqual(plain["bids"][0], (0.25, 3) if ms < 12 else (0.37, 5))
        append(self.following, [gap(HOUR + 9, HOUR + 101, 2, "disk_floor")])
        index.build_automatic(self.root, self.cache, HOUR, 0, self.fail)
        self.assertEqual(self.compare(HOUR + 15, expected="used")["reason"], "disk_floor")

    def test_final_replaces_prefix_between_reads(self):
        self.opening()
        original = self.reader._continue_prefix

        def publish(*args):
            index.build_automatic(self.root, self.cache, HOUR, 0, self.fail)
            original(*args)

        t = HOUR + 15
        with (
            patch.object(self.reader, "_continue_prefix", publish),
            patch.object(replay, "live_rows", wraps=replay.live_rows) as rows,
        ):
            answer = self.reader.at("1", t)
        self.assertEqual(answer, self.static({}, t))
        self.assertEqual(answer["bids"][0], (0.37, 5))
        self.assertEqual(len(rows.call_args_list), 1)
        self.assertGreater(rows.call_args.args[5], 0)

    def test_opening_needs_confirmation(self):
        append(self.current, [checkpoint(HOUR - 20), mark(HOUR - 1)])
        self.final()
        append(self.following, [mark(HOUR + 11), checkpoint(HOUR + 21, "next")])
        ref = self.publish(LiveIndex(self.root, self.cache, HOUR))
        with patch.object(replay, "live_rows", wraps=replay.live_rows) as rows:
            answer = self.reader.at("1", HOUR + 5)
        self.assertEqual(self.reader.last_index, "used")
        self.assertEqual({c.args[5:6] for c in rows.call_args_list}, {(ref["boundary"],)})
        self.assertEqual(answer, self.static({}, HOUR + 5))
        self.assertEqual(answer["reason"], "recording_gap")

    def test_unordered_price_in_opening_tail(self):
        _, price, _ = self.opening()
        append(self.following, [dict(price, t=HOUR + 13)])
        answer = self.compare(HOUR + 13, expected="out_of_order_tail")
        self.assertEqual(answer["bids"][0], (0.37, 3))

    def test_opening_rechecked(self):
        live, _, _ = self.opening()
        original = index_live.prefix

        for error in (FileNotFoundError, replay.ReadDeadline):
            with self.subTest(error=error):
                reader = Replay(self.root, index=self.cache)
                first = original(
                    self.root, self.cache, HOUR, index.identity(self.root, HOUR), lambda: None
                )
                with patch.object(index_live, "prefix", side_effect=[first, error()]):
                    answer = reader.at("1", HOUR + 6)
                if error is replay.ReadDeadline:
                    self.assertEqual(answer.get("reason"), "recorder_deadline")
                else:
                    self.assertEqual(answer, self.static({}, HOUR + 6))
                    self.assertEqual(reader.last_index, "used")
        append(self.following, [repair_gap(HOUR + 3, HOUR + 115)])
        opened = []

        def refresh(*args):
            if opened:
                self.publish(live)
            opened.append(1)
            return original(*args)

        with (
            patch.object(index_live, "prefix", refresh),
            patch.object(replay, "live_rows", wraps=replay.live_rows) as rows,
        ):
            answer = self.reader.at("1", HOUR + 7)
        self.assertEqual(answer, self.static({}, HOUR + 7))
        self.assertEqual(answer.get("reason"), "write_error")
        self.assertEqual(len(opened), 2)
        self.assertEqual(len(rows.call_args.args), 5)

    def test_absence_does_not_read_unrelated_blocks(self):
        for partial in (True, False):
            with self.subTest(partial=partial):
                self.setUp()
                if partial:
                    self.publish()
                    append(self.current, [mark(HOUR - 1)])
                else:
                    self.final()
                append(self.following, [checkpoint(HOUR + 10), mark(HOUR + 300)])
                self.publish(LiveIndex(self.root, self.cache, HOUR))
                append(self.following, [mark(HOUR + 400)])
                with patch.object(
                    index_history, "read_block", wraps=index_history.read_block
                ) as blocks:
                    result = self.compare(HOUR + 255, expected="used", asset="absent")
                self.assertEqual(result["reason"], "aged_out")
                blocks.assert_not_called()

    def test_new_track_still_needs_previous_sessions(self):
        before = Capture()
        Tape(load(env={})["tape"], before).up(HOUR - 25, 0, "old", ["1"])
        append(self.current, [*before, mark(HOUR - 1)])
        self.final()
        after = Capture()
        tape = Tape(load(env={})["tape"], after)
        tape.track(HOUR + 10, "2")
        tape.up(HOUR + 60, 0, "new", ["2"])
        append(self.following, after)
        self.publish(LiveIndex(self.root, self.cache, HOUR))
        result = self.compare(HOUR + 20, expected="used", asset="2")
        self.assertEqual(result.get("reason"), "recording_gap")
        index.build_automatic(self.root, self.cache, HOUR, 0, self.fail)
        reader = Replay(self.root, index=self.cache)
        with patch.object(replay, "live_rows", wraps=replay.live_rows) as rows:
            self.assertEqual(reader.at("2", HOUR + 20), result)
            rows.assert_not_called()

    def test_follower_prefix_and_late_gap(self):
        self.final()
        append(self.following, [checkpoint(HOUR + 1)])
        ref = self.publish(LiveIndex(self.root, self.cache, HOUR))
        append(self.following, [gap(50, HOUR + 3, 1, "disk_floor")])
        with patch.object(replay, "live_gaps", wraps=replay.live_gaps) as scan:
            answer = self.reader.at("1", T)
        self.assertIsNotNone(scan.call_args.args[-1])
        self.assertEqual(scan.call_args.args[-1].view.boundary, ref["boundary"])
        self.assertEqual(answer.get("reason"), "disk_floor")
        self.assertEqual(answer, self.static({}))
        append(self.following, [dict(mark(HOUR + 10), v=1)])
        self.assertEqual(self.compare().get("reason"), "format_version")

    def test_follower_includes_prefix_loss(self):
        self.final()
        append(self.following, [gap(20, HOUR + 1, 1, "write_error")])
        ref = self.publish(LiveIndex(self.root, self.cache, HOUR))
        append(self.following, [mark(HOUR + 10)])
        with self.seeded(ref):
            self.assertEqual(self.compare(expected="used")["reason"], "write_error")

    def test_unfinished_opening(self):
        self.final()
        append(self.following, [mark(HOUR + 1)])
        live = LiveIndex(self.root, self.cache, HOUR)
        self.publish(live)
        append(self.following, [dict(mark(HOUR + 2), type="start"), checkpoint(HOUR + 3)])
        with patch.object(replay, "live_gaps", wraps=replay.live_gaps) as scan:
            result = self.reader.at("1", T)
        self.assertIsNone(scan.call_args.args[-1])
        self.assertEqual(result, self.static({}))
        self.publish(live)
        self.assertFalse(live.compiler.opening)
        self.compare(200, reader=Replay(self.root, index=self.cache), expected="used")

    def test_closed_opening_follower(self):
        self.final()
        append(self.following, [dict(mark(HOUR + 1), type="start")])
        ref = self.publish(LiveIndex(self.root, self.cache, HOUR))
        with self.seeded(ref):
            self.assertEqual(self.compare(150, expected="used")["reason"], "recording_gap")
        append(self.following, [checkpoint(HOUR + 5)])
        self.compare(150, expected="used")


class SourceProof(Fixture):
    def test_growing_hour_at_each_phase(self):
        for phase in ("stamp", "directory", "rows", "check"):
            with self.subTest(phase=phase):
                self.setUp()
                self.publish()
                append(self.current, [mark(120)])
                before = self.current.stat().st_size
                expected = self.static({self.current: before})
                names = {
                    "stamp": (replay, "stamp"),
                    "directory": (index_live, "directory"),
                    "rows": (replay, "live_rows"),
                    "check": (replay, "reconstruct"),
                }
                mod, name = names[phase]
                original = getattr(mod, name)

                def grow(*args, **kwargs):
                    result = original(*args, **kwargs)
                    if self.current.stat().st_size == before:
                        append(self.current, [gap(50, 150, 1, "disk_floor")])
                    return result

                with patch.object(mod, name, grow), self.attempts(self.reader) as attempts:
                    answer = self.reader.at("1", T)
                self.assertEqual(answer, expected)
                self.assertEqual(attempts.call_count, 1)
                self.assertEqual(self.reader.last_index, "used")
                self.assertEqual(self.compare(expected="used")["reason"], "disk_floor")

    def test_torn_tail_completed_while_reading(self):
        self.publish()
        length = self.current.stat().st_size
        data = packed(self.current, [gap(50, 130, 1, "write_error")])
        with self.current.open("ab") as stream:
            stream.write(data[:-2])
        original = index_live.directory

        def finish(*args):
            with self.current.open("ab") as stream:
                stream.write(data[-2:])
            return original(*args)

        with patch.object(index_live, "directory", finish), self.attempts(self.reader) as calls:
            result = self.reader.at("1", T)
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(result, self.static({self.current: length}))
        self.assertEqual(self.compare(expected="used")["reason"], "write_error")

    def test_published_after_the_captured_cut(self):
        captured = index.identity(self.root, 0)
        append(self.current, [gap(50, 150, 2, "disk_floor")])
        self.publish()
        with self.assertRaisesRegex(index.Bypass, "stale"):
            with index_live.prefix(self.root, self.cache, 0, captured, lambda: None):
                pass

    def test_truncate_and_same_path_replacement(self):
        self.publish()
        data = self.current.read_bytes()
        self.current.write_bytes(data[:-4])
        self.assertEqual(self.compare(expected="stale")["state"], "unavailable")
        with self.assertRaises(Changed):
            self.live.pending()
        with self.assertRaises(Changed):
            self.live.fold()
        new = self.base / "new.gz"
        new.write_bytes(data)
        new.replace(self.current)
        self.assertEqual(self.compare(expected="stale")["state"], "ok")
        with self.assertRaises(Changed):
            self.live.pending()
        with self.assertRaises(Changed):
            self.live.fold()

    def test_rewrite_with_restored_time(self):
        self.publish()
        original = self.current.stat()
        self.compare(expected="used")
        # Keep inode, size and mtime. Change just the gzip timestamp.
        data = bytearray(self.current.read_bytes())
        data[4] ^= 1
        self.current.write_bytes(data)
        os.utime(self.current, ns=(original.st_atime_ns, original.st_mtime_ns))
        self.compare(expected="stale")
        append(self.current, [mark(123)])
        self.live.fold()
        with self.assertRaises(Changed):
            self.live.publish(0, self.fail)
        self.live.reset()
        self.publish()
        self.compare(expected="used")

    def test_archive_after_publish(self):
        from polywitness.tape.recorder import archive_old

        self.publish()
        self.compare(expected="used")
        self.assertEqual(len(archive_old(self.root, HOUR * 24 * 18)), 1)
        self.compare(expected="stale")

    def test_marker_and_startup_trim(self):
        append(self.current, [checkpoint(222, bids={0.45: 9}), mark(240)])
        self.publish()
        marker = self.current.with_name(PENDING)
        marker.write_bytes(pending_marker(0))
        self.compare(expected="repair_pending")
        with self.assertRaises(Changed):
            self.live.fold()
        marker.unlink()
        self.current.write_bytes(self.current.read_bytes()[:-3])
        with self.assertLogs("polywitness", "WARNING"):
            writer = Recorder(self.root, load(env={})["tape"], free=lambda _: 10**12)
        self.addCleanup(writer.close)
        self.assertIsNotNone(writer.last_repair)
        self.assertEqual(self.compare(230, expected="stale")["reason"], "write_error")

    def test_first_and_second_decode_share_an_exact_prefix(self):
        self.final()
        append(self.following, [mark(HOUR + 25)])
        live = LiveIndex(self.root, self.cache, HOUR)
        self.publish(live)
        source = replay.reconstruct
        movement = []

        def change_after(*args):
            answer = source(*args)
            if not movement:
                movement.append(1)
                data = bytearray(self.following.read_bytes())
                data[4] ^= 1
                self.following.write_bytes(data)
            return answer

        with (
            patch.object(replay, "reconstruct", change_after),
            self.attempts(self.reader) as attempts,
        ):
            result = self.reader.at("1", HOUR + 10)
        self.assertGreater(attempts.call_count, 1)
        self.assertEqual(result, self.static({}, HOUR + 10))

    def test_damaged_or_swapped_generation(self):
        ref = self.publish()
        artifact = self.artifact(ref)
        content = artifact.read_bytes()
        for pos in (0, -1):
            altered = bytearray(content)
            altered[pos] ^= 1
            artifact.write_bytes(altered)
            self.compare(reader=Replay(self.root, index=self.cache), expected="damaged")
        artifact.write_bytes(content)
        for k, value in (
            ("length", ref["length"] + 1),
            ("boundary", ref["boundary"] + 1),
            ("boundary", True),
            ("rows", 2.0),
            ("rows", 42),
            ("directory", -1),
            ("directory", ref["length"]),
            ("directory_digest", "9" * 64),
            ("digest", "a" * 64),
            ("sha256", "4" * 64),
            ("ino", ref["ino"] + 1),
            ("kind", "final"),
            ("generation", "foreign"),
            ("root", "wrong"),
            ("path", "wrong"),
            # Consistent in itself, but it names another recording's hour.
            ("moved", str(self.base / "other")),
        ):
            with self.subTest(field=k, value=value):
                changed = {**ref, k: value}
                if k == "moved":
                    del changed[k]
                    changed.update(root=value, path=str(index.segment(value, 0)))
                self.pointer().write_bytes(index.sealed(changed))
                self.reader = Replay(self.root, index=self.cache)
                self.compare()
                self.assertNotEqual(self.reader.last_index, "used")
        self.pointer().write_bytes(index.sealed(ref))
        self.reader = Replay(self.root, index=self.cache)
        self.compare(expected="used")
        closed = self.pointer().with_suffix(".ref")
        self.pointer().replace(closed)
        self.compare(expected="damaged")
        with self.assertRaises(ValueError):
            self.final()

    def test_tampered_coverage_with_matching_source_hash(self):
        ref = self.publish()
        append(self.current, [gap(5, 130, 1, "write_error")])
        modified = dict(
            ref,
            boundary=self.current.stat().st_size,
            sha256=hashlib.sha256(self.current.read_bytes()).hexdigest(),
        )
        self.pointer().write_bytes(index.sealed(modified))
        self.assertEqual(self.compare(expected="damaged")["reason"], "write_error")

    def test_damaged_follower_uses_full_scan(self):
        self.final()
        append(self.following, [gap(52, HOUR + 1, 1, "recorder_overflow")])
        ref = self.publish(LiveIndex(self.root, self.cache, HOUR))
        file = self.artifact(ref)
        data = bytearray(file.read_bytes())
        data[0] ^= 1
        file.write_bytes(data)
        with patch.object(replay, "live_gaps", wraps=replay.live_gaps) as scan:
            self.assertEqual(self.reader.at("1", T)["reason"], "recorder_overflow")
        self.assertIsNone(scan.call_args.args[-1])

    def test_deadline_during_prefix_proof(self):
        self.publish()
        with patch.object(index_live, "prefix_digest", side_effect=replay.ReadDeadline):
            self.assertEqual(self.reader.at("1", T)["reason"], "recorder_deadline")
        self.assertFalse(self.reader.cache)
        self.final()
        append(self.following, [checkpoint(HOUR + 10)])
        self.publish(LiveIndex(self.root, self.cache, HOUR))
        with patch.object(index_live, "follower", side_effect=replay.ReadDeadline):
            self.assertEqual(self.reader.at("1", T).get("reason"), "recorder_deadline")
        self.assertFalse(self.reader.cache)


class Publication(Fixture):
    def test_switch_and_active_hour(self):
        first = self.publish()
        report = index.inspect(self.cache)
        self.assertEqual(report["hours"], {})
        self.assertEqual(report["partial"][index.label(0)]["rows"], 2)
        with patch.object(index, "closed", return_value=False):
            self.compare(expected="used")
            with self.assertRaisesRegex(ValueError, "only closed"):
                self.final()
            with self.assertRaisesRegex(ValueError, "no published"):
                index.verify(self.root, self.cache)
        self.final()
        self.assertFalse(self.pointer().exists())
        self.assertFalse(self.artifact(first).exists())
        self.assertIn(index.label(0), index.verify(self.root, self.cache)["hours"])
        self.compare(expected="used")

    def test_publish_between_opens(self):
        self.publish()
        original = index_live.partial_publication
        changes = []

        def switch(*args):
            if not changes:
                changes.append(1)
                self.final()
            return original(*args)

        with patch.object(index_live, "partial_publication", switch):
            self.compare(expected="used")
        self.assertTrue(changes)

    def test_follower_publish_between_opens(self):
        self.final()
        append(self.following, [gap(52, HOUR + 3, 1, "write_error")])
        self.publish(LiveIndex(self.root, self.cache, HOUR))
        original = index_live.partial_publication
        changes = []

        def switch(*args):
            if not changes:
                changes.append(1)
                index.build(
                    self.root, self.cache, [index.label(HOUR)], floor=0, progress=lambda _: None
                )
            return original(*args)

        with (
            patch.object(index_live, "partial_publication", switch),
            patch.object(replay, "live_gaps", wraps=replay.live_gaps) as scan,
        ):
            answer = self.reader.at("1", T)
        self.assertIsNotNone(scan.call_args.args[-1])
        self.assertEqual(answer["reason"], "write_error")
        self.assertTrue(changes)

    def test_missing_generation_during_open(self):
        self.publish()
        original = index_live.partial_publication
        updates = []

        def rotate(*args):
            ref = original(*args)
            if not updates:
                updates.append(1)
                for t in (120, 150):
                    append(self.current, [mark(t)])
                    self.publish()
            return ref

        # Both publications point to the same captured prefix in this test.
        def swap(*args):
            ref = original(*args)
            if not updates:
                updates.append(1)
                self.publish()
                self.publish()
            return ref

        with patch.object(index_live, "partial_publication", swap):
            self.compare(expected="used")
        self.assertTrue(updates)
        updates.clear()
        with patch.object(index_live, "partial_publication", rotate):
            self.compare()
        self.assertTrue(updates)

    def test_failed_replacement_and_recovery(self):
        self.publish()
        before = self.pointer().read_bytes()
        inventory = index.inventory(self.cache)
        append(self.current, [checkpoint(120), mark(150)])
        self.live.fold()
        with (
            patch.object(Path, "replace", side_effect=PermissionError),
            patch.object(index_live.time, "sleep") as sleep,
        ):
            with self.assertRaises(PermissionError):
                self.live.publish(0, self.fail)
        self.assertEqual(sleep.call_count, 4)
        self.assertEqual(self.live.unpublished, 2)
        self.assertEqual(self.pointer().read_bytes(), before)
        self.assertEqual(index.inventory(self.cache), inventory)
        self.compare(144, expected="used")
        self.publish()
        self.assertNotEqual(self.pointer().read_bytes(), before)

    def test_concurrent_publication(self):
        first = self.publish()
        opened, release = threading.Event(), threading.Event()
        original = index_live.directory

        def hold(*args):
            if args[0]["generation"] == first["generation"]:
                opened.set()
                if not release.wait(10):
                    raise AssertionError("reader was never released")
            return original(*args)

        with patch.object(index_live, "directory", hold), ThreadPoolExecutor(4) as pool:
            waiting = pool.submit(self.reader.at, "1", T)
            try:
                self.assertTrue(opened.wait(5))
                readers = []
                for i in range(6):
                    readers.append(pool.submit(Replay(self.root, index=self.cache).at, "1", T))
                    append(self.current, [mark(125 + i)])
                    self.publish()
                if os.name == "nt":
                    self.assertTrue(self.artifact(first).exists())
            finally:
                release.set()
            expected = self.static({})
            for task in [waiting, *readers]:
                self.assertEqual(task.result(5), expected)
        self.publish()
        self.assertFalse(self.artifact(first).exists())
        self.assertEqual(len(list(self.cache.glob("*.pwi"))), 2)

    def test_shared_cache_refuses_another_recording(self):
        for partial in (True, False):
            with self.subTest(partial=partial):
                self.setUp()
                if partial:
                    self.publish()
                else:
                    self.final()
                other = (self.base / "other").resolve()
                for hour in (0, HOUR):
                    append(
                        index.segment(other, hour),
                        [checkpoint(hour + 1, bids={0.33: 4}), mark(hour + 101)],
                    )

                def contents():
                    return {p.name: p.read_bytes() for p in self.cache.iterdir()}

                saved = contents()
                for hour in (0, HOUR):
                    with self.assertRaisesRegex(ValueError, "different recording"):
                        self.publish(LiveIndex(other, self.cache, hour))
                    with self.assertRaisesRegex(ValueError, "different recording"):
                        index.build(other, self.cache, [index.label(hour)], floor=0)
                    with (
                        patch.object(index, "LIMIT", sum(map(len, saved.values())) + 32),
                        self.assertRaisesRegex(ValueError, "different recording"),
                    ):
                        index.build_automatic(other, self.cache, hour, 0, self.fail)
                    self.assertEqual(contents(), saved)
                self.assertEqual(self.compare(expected="used")["bids"][0], (0.25, 3))
                other_reader = Replay(other, index=self.cache)
                self.assertEqual(other_reader.at("1", T)["bids"][0], (0.33, 4))

    def test_live_owner_changes_before_retirement(self):
        ref = self.publish()
        pointer, artifact = self.pointer(), self.artifact(ref)
        saved = artifact.read_bytes()
        original = index.generate

        def changed(*args):
            result = original(*args)
            other = (self.base / "other").resolve()
            pointer.write_bytes(
                index.sealed(dict(ref, root=str(other), path=str(index.segment(other, 0))))
            )
            return result

        with patch.object(index, "generate", changed):
            index.build_automatic(self.root, self.cache, 0, 0, self.fail)
        self.assertTrue(pointer.is_file())
        self.assertEqual(artifact.read_bytes(), saved)

    def test_foreign_and_replaced_files(self):
        self.cache.mkdir()
        self.pointer().write_bytes(b"private report")
        self.live.fold()
        with self.assertRaisesRegex(ValueError, "not a partial"):
            self.live.publish(0, self.fail)
        self.assertEqual(list(self.cache.iterdir()), [self.pointer()])
        self.pointer().unlink()
        first = self.publish()
        file = self.artifact(first)
        self.publish()
        file.write_bytes(b"user data")
        self.publish()
        self.assertEqual(file.read_bytes(), b"user data")
        self.pointer().write_bytes(b"foreign")
        index.remove(self.cache)
        self.assertEqual(file.read_bytes(), b"user data")
        self.assertEqual(self.pointer().read_bytes(), b"foreign")

    def test_foreign_file_during_build(self):
        self.publish()
        original = self.live.validate

        def conflict():
            original()
            self.pointer().write_bytes(b"owner report")

        with patch.object(self.live, "validate", conflict):
            with self.assertRaisesRegex(ValueError, "not a partial"):
                self.publish()
        self.assertEqual(self.pointer().read_bytes(), b"owner report")
        self.assertFalse(list(self.cache.glob("*.tmp")))
        self.assertEqual(len(list(self.cache.glob("*.pwi"))), 1)

    def test_final_keeps_foreign_replacement(self):
        first = self.publish()
        file = self.artifact(first)
        file.write_bytes(b"user data")
        self.final()
        self.assertTrue(file.exists())
        self.assertEqual(file.read_bytes(), b"user data")
        self.assertFalse(self.pointer().exists())

    def test_pointer_busy_during_eviction(self):
        for partial in (True, False):
            with self.subTest(partial=partial):
                self.setUp()
                if partial:
                    ref = self.publish()
                    pointer = self.pointer()
                else:
                    self.final()
                    ref = index.publication(self.cache, 0)
                    pointer = self.pointer().with_suffix(".ref")
                file = self.artifact(ref)
                before = index.inventory(self.cache)
                evicted = []
                real_unlink = Path.unlink

                def busy(path):
                    if path == pointer and os.name != "nt":
                        raise PermissionError("pointer still open")
                    real_unlink(path)

                with (
                    pointer.open("rb"),
                    index.writer(self.cache),
                    patch.object(Path, "unlink", busy),
                    patch.object(index, "LIMIT", sum(before.values())),
                ):
                    budget = index.AutomaticBudget(self.cache, 0, evicted.append)
                    with self.assertRaises(PermissionError):
                        budget.require(1)
                self.assertEqual(evicted, [])
                self.assertTrue(file.exists())
                self.assertEqual(index.inventory(self.cache), before)
                self.compare(expected="used")
                self.assertEqual(index.remove(self.cache), {"removed": 2})
                self.assertFalse(pointer.exists())

    def test_late_pointer_edit(self):
        for partial in (True, False):
            for existing in (False, True):
                with self.subTest(partial=partial, existing=existing):
                    self.setUp()
                    module = index_live if partial else index
                    method = "replaceable_partial" if partial else "replaceable"
                    original = getattr(module, method)
                    pointer = self.pointer() if partial else self.pointer().with_suffix(".ref")
                    build = self.publish if partial else self.final
                    if existing:
                        build()

                    def changed(cache, hour):
                        original(cache, hour)
                        if list(cache.glob("*.tmp")):
                            pointer.write_bytes(b"separate report")

                    with patch.object(module, method, changed):
                        with self.assertRaises(ValueError):
                            build()
                    self.assertEqual(pointer.read_bytes(), b"separate report")
                    self.assertFalse(list(self.cache.glob("*.tmp")))
                    self.assertEqual(len(list(self.cache.glob("*.pwi"))), int(existing))

    def test_changed_staging_file(self):
        for suffix in (".tmp", ".pwi"):
            with self.subTest(suffix=suffix):
                self.setUp()
                self.live.fold()

                def changed():
                    (file,) = self.cache.glob("*" + suffix)
                    file.write_bytes(b"separate report")

                with patch.object(self.live, "validate", changed):
                    with self.assertRaisesRegex(ValueError, "changed during publication"):
                        self.live.publish(0, self.fail)
                self.assertFalse(self.pointer().exists())
                kept = [p for p in self.cache.iterdir() if p.name != index.GUARD]
                self.assertEqual([p.suffix for p in kept], [suffix])
                self.assertEqual(kept[0].read_bytes(), b"separate report")

    def test_budget_and_guard(self):
        self.live.fold()
        with patch.object(index, "disk_usage", return_value=Mock(free=4096)):
            with self.assertRaisesRegex(ValueError, "free-space"):
                self.live.publish(99, self.fail)
        self.assertFalse(self.cache.exists())
        self.publish()
        original = index.inventory(self.cache)
        with patch.object(index, "LIMIT", sum(original.values())):
            with self.assertRaises(index.BudgetExceeded):
                self.live.publish(0, self.fail)
            with self.assertRaises(index.BudgetExceeded):
                index.build_automatic(self.root, self.cache, 0, 0, self.fail)
        self.assertEqual(index.inventory(self.cache), original)
        guard = self.cache / index.GUARD
        guard.write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "unsafe_cache"):
            self.live.publish(0, self.fail)
        self.assertEqual(guard.read_bytes(), b"wrong")

    def test_eviction_and_scoped_remove(self):
        first = self.publish()
        append(self.following, [checkpoint(HOUR + 10), mark(HOUR + 190)])
        second = LiveIndex(self.root, self.cache, HOUR)
        self.publish(second)
        groups = list(index.owned_hours(self.cache, index.inventory(self.cache)))
        self.assertEqual([h for h, _ in groups], [0, HOUR])
        self.assertIn(self.pointer(), groups[0][1])
        self.assertIn(self.artifact(first), groups[0][1])
        evicted = []
        budget = index.AutomaticBudget(self.cache, 0, evicted.append)
        with patch.object(index, "LIMIT", budget.used):
            budget.require(1)
        self.assertEqual(evicted, [0])
        self.assertFalse(self.pointer().exists())
        self.publish()
        index.remove(self.cache, [index.label(HOUR)])
        self.assertTrue(self.pointer().exists())
        self.assertFalse((self.cache / index_live.name(HOUR)).exists())

    def test_copy_budget_and_offsets(self):
        with patch.object(index_live, "COPY_LIMIT", 4):
            self.assertEqual(self.live.copy(b"ab"), self.live.header)
            self.assertEqual(self.live.copy(b"cd"), self.live.header + 2)
            with self.assertRaisesRegex(ValueError, "large members"):
                self.live.copy(b"e")
        self.live.reset()
        with (
            patch.object(index_blocks, "TARGET", 128),
            patch.object(index_blocks, "MEMBER", 128),
            patch.object(index_blocks, "CHUNK", 128),
        ):
            append(self.current, [checkpoint(i) for i in range(120, 143)])
            self.publish()
            self.assertTrue(self.live.copies)
            self.compare(130, expected="used")
            self.compare(141, expected="used")

    def test_no_mode_writes_and_manual_reads(self):
        for mode in ("manual", "off"):
            cfg = load(env={})["tape"]
            cfg.update(replay_index_mode=mode, replay_index=str(self.cache))
            writer = Recorder(self.root, cfg)
            try:
                self.assertIsNone(writer.auto_index)
                writer.start(started_ms=0)
                writer.put(mark(103))
            finally:
                writer.stop()
            self.assertFalse(self.cache.exists())
        self.publish()
        self.compare(
            reader=Replay(self.root, index=self.cache, index_mode="manual"), expected="used"
        )
        with patch.object(index_live, "prefix") as use:
            self.compare(reader=Replay(self.root, index=self.cache, index_mode="off"))
        use.assert_not_called()

    def test_final_pointer_names_its_source(self):
        # Two separately valid hashes must also belong together.
        self.final()
        pointer = self.pointer().with_suffix(".ref")
        append(self.current, [gap(T - 1, HOUR - 2, 1, "disk_floor")])
        ref = json.loads(pointer.read_bytes())
        ref["source"] = list(index.stamp(self.current))
        ref["sha256"] = hashlib.sha256(self.current.read_bytes()).hexdigest()
        pointer.write_bytes(index.sealed(ref))
        result = self.compare(expected="damaged")
        self.assertEqual(result.get("reason"), "disk_floor")

    def test_near_publications_are_kept(self):
        self.final()
        final = self.pointer().with_suffix(".ref")
        report = dict(json.loads(final.read_bytes()), notes="mine")
        report.pop("sha256")
        final.write_bytes(index.sealed(report))
        with self.assertRaisesRegex(ValueError, "not a replay index publication"):
            index.build_automatic(self.root, self.cache, 0, 0, self.fail)
        self.assertEqual(final.read_bytes(), index.sealed(report))
        kept = dict(self.publish(), path="not a journal", notes="mine")
        self.pointer().write_bytes(index.sealed(kept))
        append(self.current, [mark(HOUR - 1)])
        with self.assertRaisesRegex(ValueError, "not a partial index publication"):
            self.publish()
        index_live.retire(self.cache.resolve(), 0, self.root.resolve())
        self.assertEqual(self.pointer().read_bytes(), index.sealed(kept))

    def test_impossible_publications_are_kept(self):
        self.final()
        final = self.pointer().with_suffix(".ref")
        whole = final.read_bytes()
        ref = json.loads(whole)
        header = index.artifact_header(self.cache.resolve(), ref["generation"])
        size, modified, _, changed = ref["source"]
        private = b'{"path":"private report",'
        for data in (
            private + whole.lstrip()[1:],
            whole.rstrip()[:-1] + f',"schema":{index.SCHEMA}}}'.encode(),
            index.sealed(dict(ref, directory=1, length=2)),
            index.sealed(dict(ref, directory=len(header) - 1)),
            index.sealed(dict(ref, source=[size, modified, -1, changed])),
            index.sealed(dict(ref, source=[*ref["source"], 1])),
            # Plausible in shape, with values no build here produced.
            encode(dict(ref, length=ref["directory"] + 1)),
            encode(dict(ref, source=[1, modified, 2**150, changed])),
            encode({k: v for k, v in ref.items() if k != "seal"}),
            json.dumps(ref).encode(),
        ):
            with self.subTest(data=data[:60]):
                final.write_bytes(data)
                for action in (
                    lambda: index.build_automatic(self.root, self.cache, 0, 0, self.fail),
                    lambda: index.remove(self.cache),
                ):
                    try:
                        action()
                    except ValueError:
                        pass
                    self.assertTrue(final.exists())
                    self.assertEqual(final.read_bytes(), data)

    def test_sweep_needs_the_exact_name(self):
        self.publish()
        cache = self.cache.resolve()
        names = [f"pw-{index.label(0)}-{end}" for end in ("notes", "A" * 32, "a" * 33)]
        for stem in names:
            (cache / f"{stem}.pwi").write_bytes(index.artifact_header(cache, stem) + b"mine")
        index_live.sweep(cache, 0)
        self.assertLessEqual(set(names), self.artifacts())

    def test_new_publisher_keeps_the_generation_it_replaces(self):
        first = self.publish()
        original = index_live.partial_publication
        published = []

        def restarted(*args):
            # A new publisher runs between a reader's two opens.
            ref = original(*args)
            if not published:
                published.append(ref)
                append(self.current, [mark(200)])
                live = LiveIndex(self.root.resolve(), self.cache.resolve(), 0)
                published.append(self.publish(live))
            return ref

        with patch.object(index_live, "partial_publication", restarted):
            answer = self.reader.at("1", T)
        self.assertEqual(self.reader.last_index, "used")
        self.assertEqual(answer["state"], "ok")
        self.assertNotEqual(published[1]["generation"], first["generation"])
        self.assertEqual(self.artifacts(), {first["generation"], published[1]["generation"]})

    def test_refused_publication_needs_no_new_rows(self):
        original = LiveIndex.publish
        events, clock, refusals = [], [0.0], []

        def publish(live, *args):
            if len(refusals) < 2:
                refusals.append(clock[0])
                raise PermissionError("busy")
            return original(live, *args)

        size = self.current.stat().st_size

        def stop():
            clock[0] += 0.5
            if refusals and self.current.stat().st_size == size:
                # Too little for another fold.
                append(self.current, [mark(200)])
            return clock[0] > 30

        with (
            patch.object(index_live, "FOLD_BYTES", size),
            patch.object(index_live, "PUBLISH_ROWS", 1),
            patch.object(index_live.time, "monotonic", lambda: clock[0]),
            patch.object(LiveIndex, "publish", publish),
        ):
            index_live.follow(
                self.root, self.cache, 0, 0, lambda *a: events.append(a), stopping=stop, poll=0
            )
        self.assertEqual(events, [("skipped", "busy"), ("partial", size)])
        self.compare(expected="used")

    def artifacts(self):
        return {p.stem for p in self.cache.glob("*.pwi")}

    def test_listing_survives_a_vanishing_file(self):
        self.publish()
        staging = self.cache / "pw-staging.tmp"
        original = index.regular

        def vanish(path):
            if path == staging:
                path.unlink()
            return original(path)

        staging.touch()
        with patch.object(index, "regular", vanish):
            try:
                files = index.inventory(self.cache)
            except FileNotFoundError:
                self.fail("a vanished file stopped the listing")
        self.assertNotIn(staging, files)
        self.assertIn(self.pointer(), files)

    def test_leftover_generations_are_swept(self):
        # A stopped publisher forgets what it wrote. The next one must not.
        for n in range(4):
            append(self.current, [mark(200 + 2 * n)])
            live = LiveIndex(self.root.resolve(), self.cache.resolve(), 0)
            ref = self.publish(live)
            append(self.current, [mark(201 + 2 * n)])
            ref = self.publish(live)
        self.assertEqual(len(self.artifacts()), 2)
        self.assertIn(ref["generation"], self.artifacts())
        label = index.label(0)
        foreign = self.cache / f"pw-{label}-{'a' * 32}.pwi"
        foreign.write_bytes(b"report")
        index.build_automatic(self.root, self.cache, 0, 0, self.fail)
        final = index.publication(self.cache.resolve(), 0)["generation"]
        self.assertEqual(self.artifacts(), {final, foreign.stem})
        # An unreadable pointer may name any generation, so nothing goes.
        self.pointer().write_bytes(b"{}")
        extra = self.cache / f"pw-{label}-{'b' * 32}.pwi"
        extra.write_bytes(index.artifact_header(self.cache.resolve(), extra.stem))
        index_live.sweep(self.cache.resolve(), 0)
        self.assertTrue(extra.exists())
        self.pointer().unlink()
        index_live.sweep(self.cache.resolve(), 0)
        self.assertEqual(self.artifacts(), {final, foreign.stem})

    def test_refusals_are_reported_once_and_slow_down(self):
        events, attempts, clock = [], [], [0.0]

        def stop():
            clock[0] += 0.5
            append(self.current, [mark(200 + int(clock[0] * 2))])
            return clock[0] > 100

        def publish(live, floor, evicted):
            attempts.append(clock[0])
            raise index.BudgetExceeded("full" if clock[0] < 60 else "shared")

        with (
            patch.object(index_live, "FOLD_BYTES", 1),
            patch.object(index_live, "PUBLISH_ROWS", 1),
            patch.object(index_live.time, "monotonic", lambda: clock[0]),
            patch.object(LiveIndex, "publish", publish),
        ):
            index_live.follow(
                self.root, self.cache, 0, 0, lambda *a: events.append(a), stopping=stop, poll=0
            )
        self.assertEqual(events, [("skipped", "full"), ("skipped", "shared")])
        steps = [b - a for a, b in zip(attempts, attempts[1:])]
        self.assertEqual(steps, [1, 2, 4, 8, 16, 32])

    def test_each_publication_checks_only_its_own_hour(self):
        live = LiveIndex(self.root.resolve(), self.cache.resolve(), 0)
        with patch.object(index, "segments", side_effect=AssertionError("walked")):
            self.publish(live)
        # As if the hour's year directory were a link to the cache's parent.
        outside = self.base.resolve() / "outside"
        live.cache = outside / "cache"
        live.path = outside / "01" / "01" / "00" / self.current.name
        with self.assertRaises(ValueError) as caught:
            live.publish(0, self.fail)
        self.assertIn("unsafe_cache", str(caught.exception))

    def test_interrupted_guard_is_completed(self):
        self.cache.mkdir()
        guard = self.cache / index.GUARD
        guard.touch()
        try:
            self.publish()
        except ValueError as exc:
            self.fail(f"an interrupted creation disabled the cache: {exc}")
        self.assertEqual(guard.read_bytes(), encode(str(self.cache.resolve())))
        self.compare(expected="used")
        # Beside anything else, an empty guard is not known to be ours.
        guard.write_bytes(b"")
        with self.assertRaisesRegex(index_history.Bypass, "unsafe_cache"):
            self.final()
        self.assertEqual(guard.read_bytes(), b"")

    def test_builds_wait_for_a_busy_guard(self):
        self.live.fold()
        with index.writer(self.cache.resolve(), create=True, root=self.root.resolve()):
            with patch.object(index, "BUILD_WAIT", 0), self.assertRaises(index.Busy):
                self.final()
            self.assertGreaterEqual(min(index.BUILD_WAIT, index.FINAL_WAIT), 5)
            entered = []
            thread = threading.Thread(
                target=lambda: entered.append(
                    index.build_automatic(self.root, self.cache, 0, 0, self.fail)
                )
            )
            thread.start()
            thread.join(0.5)
            self.assertTrue(thread.is_alive())
        thread.join(20)
        self.assertEqual(entered, [None])
        original, waits = index.patient_writer, []

        def record(cache, root, limit):
            waits.append(limit)
            return original(cache, root, limit)

        with patch.object(index, "patient_writer", record):
            self.final()
            index.build_automatic(self.root, self.cache, 0, 0, self.fail)
        self.assertEqual(waits, [index.BUILD_WAIT, index.FINAL_WAIT])

    def test_explicit_build_steps_aside(self):
        append(self.following, [checkpoint(HOUR + 1), mark(HOUR + 101)])
        self.assertGreater(index.BUILD_PAUSE, 2 * index.GUARD_POLL)
        for turn, pauses in ((0, 2), (60, 0)):
            with (
                self.subTest(turn=turn),
                patch.object(index, "BUILD_TURN", turn),
                patch.object(index.time, "sleep") as sleep,
            ):
                index.build(self.root, self.cache, floor=0)
                self.assertEqual(sleep.call_args_list, [call(index.BUILD_PAUSE)] * pauses)

    def test_live_publication_waits_for_a_build(self):
        self.live.fold()
        with index.writer(self.cache.resolve(), create=True, root=self.root.resolve()):
            with patch.object(index_live, "PUBLISH_WAIT", 0), self.assertRaises(index.Busy):
                self.live.publish(0, self.fail)
            pool = ThreadPoolExecutor(1)
            self.addCleanup(pool.shutdown)
            pending = pool.submit(self.live.publish, 0, self.fail)
            with self.assertRaises(TimeoutError):
                pending.result(0.5)
        self.assertEqual(pending.result(20)["hour"], 0)

    def test_explicit_build_releases_guard_between_hours(self):
        append(self.following, [checkpoint(HOUR + 1), mark(HOUR + 101)])
        active, seen = [], []
        original = index.writer

        @contextmanager
        def counted(*args, **kwargs):
            with original(*args, **kwargs):
                active.append(1)
                yield
            active.pop()

        def progress(text):
            seen.append((text.split()[0], len(active)))

        with patch.object(index, "writer", counted):
            index.build(self.root, self.cache, floor=0, progress=progress)
        self.assertEqual([n for word, n in seen if word == "Building"], [1, 1])
        self.assertEqual(active, [])

    def test_renamed_case_is_the_same_recording(self):
        root, ref = "/Tapes/Rec", {"root": "/tapes/rec"}
        with patch.object(index.os.path, "normcase", lambda p: str(p).lower()):
            try:
                index.require_owner(root, ref)
            except ValueError as exc:
                self.fail(f"the same recording was refused: {exc}")
        with patch.object(index.os.path, "normcase", str):
            with self.assertRaisesRegex(index_history.Bypass, "different recording"):
                index.require_owner(root, ref)

    def test_live_builder_never_writes_into_the_recording(self):
        before = {p for p in self.root.rglob("*")}
        linked = self.base / "linked"
        if os.name == "nt":
            from _winapi import CreateJunction

            CreateJunction(str(self.root), str(linked))
        else:
            linked.symlink_to(self.root, target_is_directory=True)
        for cache in (
            self.root / "cache",
            self.root / "archive" / "cache",
            self.current.parent / "cache",
            linked / "cache",
        ):
            with self.subTest(cache=cache):
                run = iter([False, False, True])
                with (
                    patch.object(index_live, "FOLD_BYTES", 1),
                    patch.object(index_live, "PUBLISH_ROWS", 1),
                ):
                    for attempt in (
                        lambda: index_live.follow(
                            self.root, cache, 0, 0, Mock(), stopping=lambda: next(run), poll=0
                        ),
                        lambda: self.publish(
                            LiveIndex(self.root.resolve(), cache.resolve(), 0)
                        ),
                    ):
                        try:
                            attempt()
                        except ValueError as exc:
                            self.assertIn("unsafe_cache", str(exc))
                        else:
                            self.fail("accepted a cache inside the recording")
                        self.assertEqual({p for p in self.root.rglob("*")}, before)


class Capacity(Fixture):
    ASSETS = 96  # max_conns * max_assets_per_conn at their defaults

    def test_full_capacity_hour(self):
        # Every asset is checkpointed every ten seconds. The hour arrives in
        # small flushes and must still fit one directory at its last fold.
        rows = Capture()
        tape = Tape(load(env={})["tape"], rows)
        names = [str(n) for n in range(self.ASSETS)]
        for slot in range(8):
            tape.up(HOUR + 110, slot, f"s{slot}", names[slot * 12 : slot * 12 + 12])
        for n, name in enumerate(names):
            tape.frame(HOUR + 111, n // 12, f"s{n // 12}", json.dumps(snapshot(name)))
        tape.checkpoint(HOUR + 112)
        saved = [encode(dict(r, t=0)) for r in rows if r["type"] == "checkpoint"]
        saved = saved[-self.ASSETS :]
        append(self.following, rows)
        live = LiveIndex(self.root.resolve(), self.cache.resolve(), HOUR)
        folds = 0
        with self.following.open("ab") as out:
            for second in range(10, 3600, 10):
                when = b'"t":%d' % (HOUR + second * 1000)
                body = [text.replace(b'"t":0', when, 1) for text in saved]
                self.assertIn(when, body[0])
                out.write(gzip.compress(b"".join(body), compresslevel=1))
                out.flush()
                folds += live.fold() > 0
        self.assertEqual(folds, 359)
        ref = self.publish(live)
        self.assertLess(ref["length"], index_history.MAX_DIRECTORY // 4)
        self.assertLess(len(live.compiler.directory), folds // 2)
        for t in (HOUR + 5000, 2 * HOUR - 100):
            for asset in ("0", "95"):
                self.compare(t, expected="used", asset=asset)
        index.build_automatic(self.root, self.cache, HOUR, 0, self.fail)
        self.compare(2 * HOUR - 100, expected="used", asset="50")

    def test_blocks_join_only_adjacent_members(self):
        def feed(*parts):
            blocks = index_history.Blocks(iter(parts), [])
            while blocks.readline(1 << 20):
                pass
            return blocks.directory

        def part(offset, kind="gzip", skip=0, size=4):
            data = b"x" * (size - 1) + b"\n"
            return [kind, offset, 10, skip, size, hashlib.sha256(data).hexdigest()], data

        joined = feed(part(0), part(10))
        self.assertEqual(len(joined), 1)
        data = part(0)[1] + part(10)[1]
        self.assertEqual(joined[0][3][1:], [0, 20, 0, 8, hashlib.sha256(data).hexdigest()])
        for other in (
            part(11),
            part(10, skip=1),
            part(10, kind="copy"),
            part(10, size=index_history.TARGET),
        ):
            self.assertEqual(len(feed(part(0), other)), 2)

    def test_packed_anchors(self):
        rows = [[1, 5, 5, True], [9, 7, 5, False], [2**62, 2**40, 6, True]]
        text = index_history.pack(rows)
        self.assertEqual(index_history.unpack(text), [tuple(map(int, r)) for r in rows])
        raw = zlib.decompress(b64decode(text))
        good = zlib.compress(raw)
        for bad in (good[:-1], zlib.compress(raw + bytes(8)), zlib.compress(b""), good + b"x"):
            with self.assertRaises(index_history.Bypass):
                index_history.unpack(b64encode(bad).decode())

        for row in ([-42, 0, 0, 1], [5, -7, 0, 1], [5, 7, 0, 2], [5, 7, -1, 1], [5, 7, 9, 0]):
            with self.subTest(row=row), self.assertRaises(index_history.Bypass):
                index_history.unpack(index_history.pack([row]))
        for rows in ([5, 7, 0, 1], [4, 8, 0, 1]), ([5, 7, 0, 1], [5, 7, 0, 1]):
            with self.subTest(rows=rows), self.assertRaises(index_history.Bypass):
                index_history.unpack(index_history.pack(rows))
        with self.assertRaises(index_history.Bypass):
            index_history.unpack(index_history.pack([[5, 7, 3, 1], [6, 8, 2, 1]]))
        with self.assertRaises(index_history.Bypass):
            index_history.Plan(None, None, dict(anchors={"1": ""}), "1", 9, None, seed=True)

    def test_anchor_limit(self):
        self.live.fold()
        with patch.object(index_history, "MAX_ANCHORS", 0):
            with self.assertRaisesRegex(index_history.IndexLimit, "directory too large"):
                self.live.compiler.data([1, "0" * 64])


class Recovery(Fixture):
    def test_unreadable_hour_is_retried(self):
        # The recorder outlasts a short read failure. So must its index.
        events, clock, tries = [], [0.0], []
        original = LiveIndex.fold

        def fold(live):
            tries.append(clock[0])
            if clock[0] < 60:
                raise PermissionError("busy")
            return original(live)

        def stop():
            clock[0] += 0.5
            return clock[0] > 140

        with (
            patch.object(index_live, "FOLD_BYTES", 1),
            patch.object(index_live, "PUBLISH_ROWS", 1),
            patch.object(index_live.time, "monotonic", lambda: clock[0]),
            patch.object(LiveIndex, "fold", fold),
        ):
            index_live.follow(
                self.root, self.cache, 0, 0, lambda *a: events.append(a), stopping=stop, poll=0
            )
        size = self.current.stat().st_size
        self.assertEqual(events, [("skipped", "busy"), ("partial", size)])
        self.assertLess(len(tries), 12)
        self.compare(expected="used")

    def test_dead_builder_is_started_again(self):
        clock = [100.0]
        builder = auto_index.AutoIndex(self.root, self.cache, 0, live=True)
        builder.watching = 0

        def dead(*args):
            launched.append(clock[0])
            process = Mock(stdout=io.StringIO(""))
            process.poll.return_value = process.wait.return_value = 9
            return process

        launched = []
        with (
            patch.object(auto_index, "launch", side_effect=dead),
            patch.object(auto_index, "stop_live", lambda process: process.wait()),
            patch.object(auto_index, "close_input"),
            patch.object(auto_index.time, "monotonic", lambda: clock[0]),
            patch.object(index_live, "FOLD_BYTES", 1),
            patch.object(auto_index.LOG, "warning"),
        ):
            for _ in range(3000):
                builder._poll()
                clock[0] += 0.5
            steps = [b - a for a, b in zip(launched, launched[1:])]
            self.assertEqual([round(n) for n in steps], [6, 10, 20, 40, 80, 160, 320, 600])
            # The next hour starts with a clean slate.
            append(self.following, [mark(HOUR + 1)])
            builder.watching = HOUR
            count = len(launched)
            builder._poll()
            self.assertEqual(len(launched), count + 1)
            self.assertEqual(builder.delay, 0)

    def test_hour_that_shrank_is_started_when_it_grows(self):
        builder = auto_index.AutoIndex(self.root, self.cache, 0, live=True)
        builder.watching = builder.active = 0
        builder.retry = 0
        with (
            patch.object(auto_index, "launch", side_effect=OSError("later")) as launch,
            patch.object(auto_index.LOG, "warning"),
        ):
            builder._poll()
            launch.assert_not_called()
            with patch.object(index_live, "FOLD_BYTES", 1):
                builder._poll()
        self.assertEqual(launch.call_count, 1)

    def test_temporary_setup_failure_is_not_final(self):
        for error, code in ((PermissionError("busy"), 1), (ValueError("bad"), None)):
            events = []
            with (
                self.subTest(code=code),
                patch.object(auto_index, "watch_parent"),
                patch.object(auto_index.os, "nice", create=True),
                patch.object(index_live, "check_destination", side_effect=error),
                patch("builtins.print", lambda text, **_: events.append(json.loads(text)[0])),
            ):
                left = None
                try:
                    auto_index.child(str(self.root), str(self.cache), "live-0", "0")
                except SystemExit as exc:
                    left = exc.code
                self.assertEqual((left, events), (code, ["retry" if code else "result"]))

    def test_reported_stop_is_final(self):
        builder = auto_index.AutoIndex(self.root, self.cache, 0, live=True)
        builder.watching = 0
        process = Mock(stdout=io.StringIO('["result", "full"]\n'))
        process.poll.return_value = process.wait.return_value = 1
        with (
            patch.object(auto_index, "launch", return_value=process) as launch,
            patch.object(auto_index, "stop_live", lambda process: process.wait()),
            patch.object(auto_index, "close_input"),
            patch.object(auto_index, "RELAUNCH_SECONDS", 0),
            patch.object(index_live, "FOLD_BYTES", 1),
            patch.object(auto_index.LOG, "warning"),
        ):
            builder._poll()
            builder.live_thread.join()
            for _ in range(4):
                builder._poll()
        self.assertEqual(launch.call_count, 1)


class Startup(Fixture):
    def fill(self, hour=0):
        path = index.segment(self.root, hour)
        if hour:
            append(path, [checkpoint(hour + 1), mark(hour + 101)])
        append(path, [mark(hour + i) for i in range(110, 18110)])
        self.assertGreater(path.stat().st_size, index_live.FOLD_BYTES)

    def recorder(self, mode="auto"):
        cfg = load(env={})["tape"]
        cfg.update(
            disk_floor_bytes=0,
            disk_resume_margin_bytes=0,
            replay_index=str(self.cache),
            replay_index_mode=mode,
        )
        writer = Recorder(self.root, cfg)
        self.addCleanup(writer.stop)
        return writer

    def test_start_does_no_index_work(self):
        # The live feed connects after start returns. Reading, hashing or
        # preparing anything here would lose market data on every restart.
        self.fill()
        self.publish()
        writer = self.recorder()
        refused = AssertionError("index work before the feed connects")
        with (
            patch.object(auto_index, "launch", side_effect=refused) as launch,
            patch.object(index, "digest", side_effect=refused),
            patch.object(index_live, "digest", side_effect=refused),
            patch.object(index_live, "prefix_digest", side_effect=refused),
        ):
            writer.start(started_ms=50000)
            self.assertTrue(writer.thread.is_alive())
            launch.assert_not_called()

    def test_first_write_starts_publication(self):
        self.fill()
        writer = self.recorder()
        builder = writer.auto_index
        writer.start(started_ms=50000)
        self.assertIsNone(builder.watching)
        self.assertFalse(self.cache.exists())
        before = self.current.stat().st_size
        writer.put(mark(50000))
        wait_for_builder(lambda: builder.status()["partial"] == 1)
        self.assertGreater(index_live.partial_publication(self.cache, 0)["boundary"], before)
        child = builder.live_process
        self.compare(reader=Replay(self.root, writer=writer, index=self.cache), expected="used")
        writer.stop()
        self.assertIsNotNone(child.poll())
        self.assertFalse(builder.status()["partial_skipped"])

    def test_saved_prefix_serves_before_first_write(self):
        self.fill()
        ref = self.publish()
        append(self.current, [gap(22, 41000, 3, "disk_floor")])
        writer = self.recorder()
        writer.start(started_ms=50000)
        with patch.object(replay, "live_rows", wraps=replay.live_rows) as rows:
            reader = Replay(self.root, writer=writer, index=self.cache)
            self.assertEqual(
                self.compare(reader=reader, expected="used")["reason"], "disk_floor"
            )
        self.assertEqual(rows.call_args_list[0].args[5], ref["boundary"])

    def test_other_modes_do_nothing(self):
        self.fill()
        for mode in ("manual", "off"):
            with self.subTest(mode=mode), patch.object(auto_index, "launch") as launch:
                writer = self.recorder(mode)
                writer.start(started_ms=50000)
                writer.stop()
                launch.assert_not_called()
                self.assertFalse(self.cache.exists())

    def test_launch_failure_keeps_writer(self):
        self.fill()
        with (
            patch.object(auto_index, "launch", side_effect=OSError("launch failed")),
            self.assertLogs("polywitness", "WARNING") as logs,
        ):
            writer = self.recorder()
            writer.start(started_ms=50000)
            before = self.current.stat().st_size
            writer.put(dict(mark(50000), type="start"))
            wait_for(lambda: self.current.stat().st_size > before)
            wait_for(lambda: writer.auto_index.status()["partial_skipped"] == 1)
            self.assertIsNone(writer.auto_index.live_process)
            writer.stop()
        self.assertIn("launch failed", logs.output[0])
        self.assertFalse(self.cache.exists())


class Automatic(Fixture):
    def test_owned_hour_and_rollover(self):
        # An unrelated newer hour exists, but has not been touched this run.
        append(self.following, [checkpoint(HOUR + 10), mark(HOUR + 90)])
        append(self.current, [mark(i + 110) for i in range(index_live.PUBLISH_ROWS + 1)])
        cfg = load(env={})["tape"]
        cfg.update(disk_floor_bytes=0, disk_resume_margin_bytes=0, replay_index=str(self.cache))
        writer = Recorder(self.root, cfg)
        writer.start(started_ms=0)
        builder = writer.auto_index
        try:
            builder._poll()
            self.assertIsNone(builder.live_process)
            writer.put(mark(30000))
            wait_for_builder(lambda: builder.status()["partial"] > 0, timeout=12)
            process = builder.live_process
            self.assertIsNotNone(process)
            self.assertIsNone(process.poll())
            self.assertEqual(list(index.inspect(self.cache)["partial"]), [index.label(0)])
            self.assertEqual(self.compare(expected="used")["state"], "ok")
            writer.put(mark(HOUR + 100))
            wait_for_builder(lambda: builder.status()["built"] == 1, timeout=12)
            self.assertIsNotNone(process.poll())
            self.assertFalse(self.pointer().exists())
            self.assertEqual(
                list(index.verify(self.root, self.cache)["hours"]), [index.label(0)]
            )
            self.assertFalse(builder.status()["partial_skipped"])
        finally:
            writer.stop()
        self.assertIsNone(builder.live_process)
        self.assertIsNone(builder.live_thread)
        self.assertFalse(builder.thread.is_alive())

    def test_live_child_stop_and_parent_pipe(self):
        for approach in ("close", "stop"):
            with self.subTest(approach=approach):
                builder = auto_index.AutoIndex(self.root, self.cache, 0, live=True)
                builder.watching = 0
                with patch.object(index_live, "FOLD_BYTES", 1):
                    builder.start()
                    try:
                        wait_for(lambda: builder.live_thread is not None)
                        process = builder.live_process
                        if approach == "close":
                            process.stdin.close()
                            # The pipe closes immediately after spawn, before Python
                            # has necessarily started the parent watcher.
                            wait_for_builder(lambda: process.poll() is not None)
                            self.assertEqual(process.returncode, 1)
                    finally:
                        builder.stop()
                    self.assertIsNotNone(process.poll())
                    self.assertIsNone(builder.live_thread)
                    self.assertIsNone(builder.live_process)

    def test_no_launch_for_untouched_small_or_missing_hour(self):
        builder = auto_index.AutoIndex(self.root, self.cache, 0, live=True)
        with patch.object(auto_index, "launch") as launch:
            builder._poll()
            builder.watching = 0
            builder._poll()
            launch.assert_not_called()
            builder.watching = HOUR
            with self.assertLogs("polywitness", "WARNING"):
                builder._poll()
                builder._poll()
            self.assertEqual(builder.status()["partial_skipped"], 1)
            launch.assert_not_called()

    def test_thresholds_and_bounded_recovery(self):
        # One iteration per poll. No writes for an idle journal.
        def run(n):
            count = iter([False] * n + [True])
            events = []
            index_live.follow(
                self.root,
                self.cache,
                0,
                0,
                lambda *a: events.append(a),
                stopping=lambda: next(count),
                poll=0,
            )
            return events

        self.assertEqual(run(2), [])
        self.assertFalse(self.cache.exists())
        with patch.object(index_live, "FOLD_BYTES", 1):
            self.assertEqual(run(3), [])
            self.assertFalse(self.cache.exists())
            with patch.object(index_live, "PUBLISH_ROWS", 2):
                events = run(3)
                self.assertEqual(events, [("partial", self.current.stat().st_size)])
            with patch.object(index_live, "PUBLISH_BYTES", 1):
                self.assertEqual(run(2), [("partial", self.current.stat().st_size)])
                with patch.object(
                    LiveIndex, "publish", side_effect=PermissionError("busy")
                ) as put:
                    self.assertEqual(run(4), [("skipped", "busy")])
                    self.assertEqual(put.call_count, 1)
            with patch.object(LiveIndex, "fold", side_effect=ValueError("bad row")) as fold:
                self.assertEqual(run(7), [("skipped", "bad row")])
                self.assertEqual(fold.call_count, 3)
        self.compare(expected="used")

    def test_reset_after_interrupted_fold(self):
        events = []
        original = LiveIndex.fold
        attempts = []

        def flaky(live):
            result = original(live)
            attempts.append(result)
            if len(attempts) == 1:
                raise Changed("retry")
            return result

        done = iter([False, False, True])
        with (
            patch.object(index_live, "FOLD_BYTES", 1),
            patch.object(index_live, "PUBLISH_ROWS", 1),
            patch.object(LiveIndex, "fold", flaky),
        ):
            index_live.follow(
                self.root,
                self.cache,
                0,
                0,
                lambda *a: events.append(a),
                stopping=lambda: next(done),
                poll=0,
            )
        self.assertEqual(attempts, [2, 2])
        self.assertEqual(events, [("partial", self.current.stat().st_size)])

    def test_native_checkpoint_period(self):
        # A ten-second burst at 2,000 updates per second spans 20,000 rows.
        rows = Capture()
        tape = Tape(load(env={})["tape"], rows)
        tape.up(110, 0, "s", ["1"])
        tape.frame(111, 0, "s", json.dumps(snapshot()))
        tape.checkpoint(112)
        tape.frame(113, 0, "s", json.dumps(change()))
        update = rows.pop()
        append(self.current, rows)
        self.live.fold()
        for base in range(0, 25000, 1000):
            rows = [dict(update, t=113 + i // 2) for i in range(base, base + 1000)]
            append(self.current, rows, known=index.stamp(self.current))
            self.live.fold()
        self.publish()
        self.compare(12600, expected="used")

    def test_burst_of_books_on_one_asset(self):
        # Every trade can bring a whole book. Nothing before it is retained.
        rows = Capture()
        tape = Tape(load(env={})["tape"], rows)
        tape.up(HOUR + 110, 0, "s", ["1"])
        levels = [[n / 1000, n] for n in range(1, 400)]
        for n in range(100):
            book = snapshot(bids=levels, asks=[[0.6, n + 1]])
            tape.frame(HOUR + 120 + n, 0, "s", json.dumps(book))
            if n == 5:
                tape.checkpoint(HOUR + 125)
        append(self.following, rows)
        self.assertGreater(sum(len(encode(r)) for r in rows[-90:]), 1 << 18)
        self.publish(LiveIndex(self.root.resolve(), self.cache.resolve(), HOUR))
        self.assertEqual(self.compare(HOUR + 215, expected="used")["asks"], [(0.6, 96)])

    def test_retired_outcome_reads_only_to_its_last_row(self):
        # Outcome 1 ends early in a long hour. Outcome 9 trades on.
        rows = Capture()
        tape = Tape(load(env={})["tape"], rows)
        tape.up(HOUR + 110, 0, "s", ["1", "9"])
        for asset in "19":
            tape.frame(HOUR + 120, 0, "s", json.dumps(snapshot(asset_id=asset)))
        tape.checkpoint(HOUR + 130)
        tape.move(HOUR + 140, "1", dict(kind="retire"))
        for n in range(60):
            for size in range(1, 9):
                change = dict(asset_id="9", price="0.3", size=str(size), side="BUY")
                tape.frame(
                    HOUR + 1000 + n * 1000,
                    0,
                    "s",
                    json.dumps(dict(event_type="price_change", price_changes=[change])),
                )
            tape.checkpoint(HOUR + 1500 + n * 1000)
        append(self.following, rows)
        original = index_history.read_block
        with (
            patch.object(index_blocks, "TARGET", 512),
            patch.object(index_history, "TARGET", 512),
            patch.object(index_blocks, "MEMBER", 512),
            patch.object(index_blocks, "CHUNK", 64),
        ):
            live = LiveIndex(self.root.resolve(), self.cache.resolve(), HOUR)
            self.publish(live)
            for final in (False, True):
                if final:
                    index.build(self.root, self.cache, [index.label(HOUR)], floor=0)
                for t in (HOUR + 135, HOUR + 145, HOUR + 60_000):
                    with (
                        self.subTest(final=final, t=t),
                        patch.object(index_history, "read_block", side_effect=original) as read,
                    ):
                        self.compare(t, expected="used")
                        self.assertLessEqual(read.call_count, 4)
        self.assertGreater(len(live.compiler.directory), 20)

    def test_retired_outcome_that_returns_is_read_to_its_new_last_row(self):
        rows = Capture()
        tape = Tape(load(env={})["tape"], rows)

        def trade(start, asset="9"):
            for n in range(20):
                change = dict(asset_id=asset, price="0.3", size=str(n + 1), side="BUY")
                tape.frame(
                    start + n,
                    0,
                    "s",
                    json.dumps(dict(event_type="price_change", price_changes=[change])),
                )

        def record():
            append(self.following, rows)
            rows.clear()

        tape.up(HOUR + 110, 0, "s", ["1", "9"])
        for asset in "19":
            tape.frame(HOUR + 120, 0, "s", json.dumps(snapshot(asset_id=asset)))
        for n in range(3):
            trade(HOUR + 1000 * n + 200)
            trade(HOUR + 1000 * n + 300, "1")
            tape.checkpoint(HOUR + 1000 * n + 900)
        # Rows of outcome 1 after its last checkpoint, then it ends.
        trade(HOUR + 3000, "1")
        tape.move(HOUR + 3100, "1", dict(kind="retire"))
        trade(HOUR + 3200)
        record()
        times = [HOUR + t for t in (890, 950, 2350, 2950, 3010, 3050, 3150, 3300)]
        with (
            patch.object(index_blocks, "TARGET", 512),
            patch.object(index_history, "TARGET", 512),
            patch.object(index_blocks, "MEMBER", 512),
            patch.object(index_blocks, "CHUNK", 64),
        ):
            live = LiveIndex(self.root.resolve(), self.cache.resolve(), HOUR)
            self.publish(live)
            first = live.compiler.last["1"]

            def check(stage, expected):
                for t in times:
                    with self.subTest(stage=stage, t=t):
                        answer = self.compare(t, expected="used")
                        if t in expected:
                            self.assertEqual(answer["bids"][-1], expected[t])

            self.assertGreater(first, live.compiler.anchors["1"][-1][1])
            check("retired", {HOUR + 3010: (0.3, 11)})

            # It returns after the published prefix.
            tape.up(HOUR + 4000, 0, "s", ["1", "9"])
            for asset in "19":
                tape.frame(HOUR + 4010, 0, "s", json.dumps(snapshot(asset_id=asset)))
            trade(HOUR + 4100, "1")
            record()
            times += [HOUR + t for t in (4005, 4050, 4110, 4119)]
            check("in the tail", {HOUR + 4110: (0.3, 11), HOUR + 4119: (0.3, 20)})

            # A later publication covers its return and the rows after it.
            self.publish(live)
            self.assertGreater(live.compiler.last["1"], first)
            check("published again", {HOUR + 4110: (0.3, 11), HOUR + 4119: (0.3, 20)})

            tape.checkpoint(HOUR + 4900)
            trade(HOUR + 5000, "1")
            record()
            times.append(HOUR + 5010)
            index.build(self.root, self.cache, [index.label(HOUR)], floor=0)
            check("finished", {HOUR + 4110: (0.3, 11), HOUR + 5010: (0.3, 11)})

    def test_split_surrogates_are_not_indexed(self):
        # The index would read the pair back as one other character.
        pair = "\ud83d\ude00"

        def raw(row):
            line = json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n"
            return gzip.compress(line.encode("utf8", "surrogatepass"))

        saved = self.current.read_bytes()
        for asset, session in ((pair, "s"), ("9", pair)):
            row = checkpoint(120)
            row["asset"] = row["book"]["asset"] = asset
            row["book"]["session"] = session
            with self.subTest(asset=ascii(asset)):
                self.current.write_bytes(saved + raw(row) + gzip.compress(encode(mark(130))))
                live = LiveIndex(self.root.resolve(), self.cache.resolve(), 0)
                live.fold()
                with self.assertRaisesRegex(index_history.IndexLimit, "unsupported text"):
                    live.publish(0, self.fail)
                self.assertEqual(self.reader.at(asset, 125)["state"], "ok")

    def test_every_stored_name_is_checked(self):
        lone = "\ud83d"
        live = self.live
        live.fold()
        compiler, history = live.compiler, live.compiler.history
        compiler.last[lone] = 1
        for name, target, value in (
            ("anchors", compiler.anchors, {lone: [[1, 1, 1, 0]]}),
            ("gaps", compiler.gaps, [dict(note=lone)]),
            ("opening", compiler.opening, {("track", lone, None)}),
            ("sessions", history.sessions, {"1": lone}),
            ("slots", history.slots, {lone: 1}),
        ):
            saved = target.copy()
            with self.subTest(name=name):
                (target.extend if name == "gaps" else target.update)(value)
                with self.assertRaisesRegex(index_history.IndexLimit, "unsupported text"):
                    compiler.data([1, "0" * 64])
            target.clear()
            (target.extend if name == "gaps" else target.update)(saved)
        self.assertTrue(compiler.data([1, "0" * 64]))

    def test_metadata_does_not_accumulate(self):
        # Each name stays in the book. No checkpoint row could hold them.
        rows = [
            dict(
                v=2,
                t=120 + n,
                type="event",
                asset="1",
                session="s",
                event=dict(kind="metadata", meta={str(n): "x" * 30000}),
                bba=None,
                state="ok",
                previous="ok",
            )
            for n in range(5)
        ]
        append(self.current, rows[:4])
        self.live.fold()
        size = len(encode(self.live.compiler.books["1"].meta))
        for limit, fits in ((size, True), (size - 1, False)):
            with self.subTest(limit=limit), patch.object(index_history, "MAX_ROW", limit):
                live = LiveIndex(self.root.resolve(), self.cache.resolve(), 0)
                try:
                    live.fold()
                except index_history.IndexLimit:
                    self.assertFalse(fits)
                else:
                    self.assertTrue(fits)
        # Any other event can add to it as well.
        long = "m" * 30000
        price = dict(kind="price_change", price="0.3", size="7", side="BUY", market=long)
        quote = dict(kind="best_bid_ask", best_bid="0.3", best_ask="0.7", market=long)
        trade = dict(kind="last_trade_price", asset_id="1", price="0.3", market=long)
        named = dict(kind="book", bids=[], asks=[], market=long)
        sized = dict(kind="book", bids=[], asks=[], min_order_size=long)
        for event in (rows[4]["event"], price, quote, trade, named, sized):
            with self.subTest(event=sorted(event)):
                live = LiveIndex(self.root.resolve(), self.cache.resolve(), 0)
                live.fold()
                before = self.current.read_bytes()
                append(self.current, [dict(rows[4], event=event)])
                with self.assertRaisesRegex(index_history.IndexLimit, "working set"):
                    live.fold()
                self.current.write_bytes(before)

    def test_metadata_is_measured_as_it_is_stored(self):
        def event(t, **event):
            return dict(
                v=2,
                t=t,
                type="event",
                asset="1",
                session="s",
                event=event,
                bba=None,
                state="ok",
                previous="ok",
            )

        def fold():
            live = LiveIndex(self.root.resolve(), self.cache.resolve(), 0)
            live.fold()
            return len(encode(live.compiler.books["1"].meta))

        # Exactly at the limit, with the market given as a number.
        empty = dict(kind="book", bids=[], asks=[], market=1)
        append(self.current, [event(120, **empty, tick_size="a" * 65000)])
        rest = index_history.MAX_ROW - fold() - len(',"min_order_size":""')
        append(self.current, [event(121, **empty, min_order_size="b" * rest)])
        self.assertEqual(fold(), index_history.MAX_ROW)
        change = dict(kind="price_change", price="0.3", size="7", side="BUY")
        append(self.current, [event(122, **change, market=1)])
        self.assertEqual(fold(), index_history.MAX_ROW)
        # An equal number, two bytes longer.
        append(self.current, [event(123, **change, market=1.0)])
        with self.assertRaisesRegex(index_history.IndexLimit, "working set"):
            fold()

    def test_restored_metadata_is_measured(self):
        # A short row can restore metadata that is written out longer.
        row = checkpoint(150)
        row["book"]["meta"] = {"a": "\u00e9" * 30000}
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
        self.assertLess(len(line.encode()), index_history.MAX_ROW)
        with self.current.open("ab") as file:
            file.write(gzip.compress(line.encode()))
        with self.assertRaisesRegex(index_history.IndexLimit, "working set"):
            self.live.fold()

    def test_permanent_limits_stop_at_once(self):
        # Reading the same rows again cannot help.
        append(self.current, [checkpoint(i) for i in range(120, 143)])
        for module, bound in (
            (index_history, "MAX_LEVELS"),
            (index_history, "MAX_ROW"),
            (index_live, "COPY_LIMIT"),
        ):
            events, polls = [], iter([False] * 6 + [True])
            with (
                self.subTest(bound=bound),
                patch.object(module, bound, 1),
                patch.object(index_blocks, "TARGET", 1),
                patch.object(index_blocks, "MEMBER", 1),
                patch.object(index_blocks, "CHUNK", 64),
                patch.object(index_live, "FOLD_BYTES", 1),
                patch.object(
                    LiveIndex, "fold", autospec=True, side_effect=LiveIndex.fold
                ) as fold,
            ):
                index_live.follow(
                    self.root,
                    self.cache,
                    0,
                    0,
                    lambda *a: events.append(a),
                    stopping=lambda: next(polls),
                    poll=0,
                )
                self.assertEqual((fold.call_count, len(events)), (1, 1))
            self.assertFalse(self.cache.exists())


class Rollover(Fixture):
    def test_follower_appears_after_indexed_read(self):
        for final in (False, True):
            for loss in (False, True):
                with self.subTest(final=final, loss=loss):
                    self.setUp()
                    if final:
                        self.final()
                    else:
                        self.publish()
                    original = replay.reconstruct
                    deadlines = []

                    def appear(*args):
                        deadlines.append(args[5])
                        answer = original(*args)
                        if len(deadlines) == 1:
                            self.assertEqual(answer["state"], "ok")
                            row = gap(50, HOUR + 2, 1, "disk_floor") if loss else mark(HOUR + 2)
                            append(self.following, [row])
                        return answer

                    with (
                        patch.object(replay, "reconstruct", appear),
                        patch.object(replay, "live_rows", wraps=replay.live_rows) as rows,
                    ):
                        answer = self.reader.at("1", T)
                    self.assertEqual(answer, self.static({}))
                    self.assertEqual(answer.get("reason"), "disk_floor" if loss else None)
                    self.assertEqual(len(deadlines), 2)
                    self.assertEqual(deadlines[0], deadlines[1])
                    starts = [
                        c.args[5] if len(c.args) > 5 else 0
                        for c in rows.call_args_list
                        if c.args[0][0] == self.current
                    ]
                    self.assertEqual(starts, [] if final else [self.current.stat().st_size] * 2)
                    self.assertEqual(self.reader.last_index, "used")

    def test_arriving_follower_cannot_disappear(self):
        for final in (False, True):
            with self.subTest(final=final):
                self.setUp()
                if final:
                    self.final()
                else:
                    self.publish()
                original = self.reader.lookup
                attempts = []

                def lookup(*args):
                    if attempts:
                        self.following.unlink()
                    attempts.append(args[3])
                    return original(*args)

                real = replay.reconstruct

                def appear(*args):
                    result = real(*args)
                    if len(attempts) == 1:
                        append(self.following, [mark(HOUR + 2)])
                    return result

                with (
                    patch.object(replay, "reconstruct", appear),
                    patch.object(self.reader, "lookup", lookup),
                ):
                    answer = self.reader.at("1", T)
                self.assertEqual(answer.get("reason"), "invalid_recording")
                self.assertEqual(len(attempts), 2)
                self.assertFalse(self.reader.cache)

    def test_follower_retry_rechecks_each_source(self):
        for final in (False, True):
            for replace in ("current", "following"):
                with self.subTest(final=final, replace=replace):
                    self.setUp()
                    if final:
                        self.final()
                    else:
                        self.publish()
                    lookup = self.reader.lookup
                    original = replay.reconstruct
                    attempts = []

                    def begin(*args):
                        attempts.append(args[3])
                        if len(attempts) == 2 and replace == "current":
                            new = self.current.with_name("new.gz")
                            append(new, [checkpoint(1, bids={0.41: 7}), mark(101)])
                            new.replace(self.current)
                        return lookup(*args)

                    def change(*args):
                        result = original(*args)
                        if len(attempts) == 1:
                            append(self.following, [mark(HOUR + 1)])
                        elif len(attempts) == 2 and replace == "following":
                            new = self.following.with_name("new.gz")
                            append(new, [gap(50, HOUR + 2, 1, "disk_floor")])
                            new.replace(self.following)
                        return result

                    with (
                        patch.object(replay, "reconstruct", change),
                        patch.object(self.reader, "lookup", begin),
                    ):
                        answer = self.reader.at("1", T)
                    self.assertEqual(answer, self.static({}))
                    self.assertEqual(len(set(attempts)), 1)
                    if replace == "current":
                        self.assertEqual(answer["bids"][0], (0.41, 7))
                        self.assertEqual(len(attempts), 2)
                    else:
                        self.assertEqual(answer["reason"], "disk_floor")
                        self.assertEqual(len(attempts), 3)
                        self.assertEqual(self.reader.last_index, "changed")

    def test_final_retains_prefix_on_staging_change(self):
        for suffix, conflict in ((".tmp", False), (".pwi", False), (".pwi", True)):
            with self.subTest(suffix=suffix, conflict=conflict):
                self.setUp()
                old = self.publish()
                pointer = self.pointer().with_suffix(".ref")
                identity = index.identity
                replaced = []

                def inspect_sources(*args):
                    if list(self.cache.glob("*.tmp")) and not replaced:
                        (path,) = (
                            p for p in self.cache.glob("*" + suffix) if p != self.artifact(old)
                        )
                        path.write_bytes(b"separate report")
                        replaced.append(path)
                        if conflict:
                            pointer.write_bytes(b"keep")
                    return identity(*args)

                with patch.object(index, "identity", inspect_sources):
                    with self.assertRaises(ValueError):
                        index.build_automatic(self.root, self.cache, 0, 0, self.fail)
                self.assertEqual(len(replaced), 1)
                self.assertTrue(replaced[0].is_file())
                self.assertEqual(replaced[0].read_bytes(), b"separate report")
                kept = index_live.partial_publication(self.cache, 0)
                self.assertEqual(index.sealed(kept), index.sealed(old))
                if conflict:
                    self.assertEqual(pointer.read_bytes(), b"keep")
                else:
                    self.assertFalse(pointer.exists())
                    self.compare(expected="used")

    def test_malformed_checkpoint_is_read_once(self):
        self.publish()
        bad = checkpoint(170)
        del bad["book"]["grace"]
        append(self.current, [mark(120), bad])
        with patch.object(replay, "live_rows", wraps=replay.live_rows) as calls:
            answer = self.reader.at("1", 175)
        self.assertEqual(answer, self.static({}, 175))
        self.assertEqual(answer.get("reason"), "format_version")
        self.assertEqual(calls.call_count, 1)
        self.assertGreater(calls.call_args.args[5], 0)

    def test_final_growth_proof_stops_at_deadline(self):
        from contextlib import contextmanager

        with self.current.open("ab") as stream:
            for i in range(24):
                line = encode(dict(mark(150 + i), padding="p" * 98000))
                stream.write(gzip.compress(line, compresslevel=0))
        self.publish()
        initial = replay.reconstruct
        proof = replay.proven
        open_path = Path.open
        for mode in ("off", "auto"):
            with self.subTest(mode=mode):
                now = [100.0]
                reads = []

                def grow(*args):
                    result = initial(*args)
                    append(self.current, [mark(200)])
                    return result

                class Slow:
                    def __init__(self, src):
                        self.src = src

                    def fileno(self):
                        return self.src.fileno()

                    def read(self, n):
                        reads.append(now[0])
                        now[0] += 2.25
                        return self.src.read(n)

                @contextmanager
                def slowdown(path, *args, **kwargs):
                    with open_path(path, *args, **kwargs) as stream:
                        yield Slow(stream) if path == self.current else stream

                def recheck(*args, **kwargs):
                    with patch.object(Path, "open", slowdown):
                        return proof(*args, **kwargs)

                client = Replay(self.root, index=self.cache, index_mode=mode)
                with (
                    patch.object(replay, "reconstruct", grow),
                    patch.object(replay, "proven", recheck),
                    patch.object(replay.time, "monotonic", lambda: now[0]),
                ):
                    answer = client.at("1", T)
                self.assertEqual(answer.get("reason"), "recorder_deadline")
                self.assertEqual(reads, [100.0])
                self.assertFalse(client.cache)

    def test_follower_proof_respects_request(self):
        append(self.following, [mark(HOUR + 1)])
        path, source = index.identity(self.root, HOUR)
        state = replay.Observations()
        view = replay.View(
            path, source[2], source[0], hashlib.sha256(path.read_bytes()).hexdigest(), ()
        )
        scanned = replay.GapIndex([], opening=set(), view=view, resumable=True)
        append(path, [mark(HOUR + 100)])
        with (
            patch.object(self.reader, "rebuild", return_value=scanned),
            patch.object(replay.time, "monotonic", side_effect=[0, 5, 5, 5]),
        ):
            with self.assertRaises(replay.ReadDeadline):
                self.reader.gap_index(path, source, HOUR, 2, state)
        self.assertFalse(self.reader.gap_cache)

    def test_error_proof_respects_request(self):
        path, source = index.identity(self.root, 0)
        with replay.Sealed(path, source, deadline=0) as sealed:
            with self.assertRaises(replay.ReadDeadline):
                sealed.intact()

    def test_terminal_report_counted_once(self):
        for event, expected in (("result", 1), ("retry", 1), ("skipped", 2)):
            with self.subTest(event=event):
                builder = auto_index.AutoIndex(self.root, self.cache, 0, live=True)
                child = builder.live_process = Mock()
                child.poll.return_value = child.wait.return_value = 23
                child.stdin.close.side_effect = BrokenPipeError()
                child.stdout = io.BytesIO(encode([event, "failed"]))
                with patch.object(auto_index.LOG, "warning") as logs:
                    builder._drain(child)
                    builder._end_live()
                self.assertEqual(builder.status()["partial_skipped"], expected)
                self.assertEqual(logs.call_count, expected)
                self.assertEqual(builder.retry is None, event == "result")
                self.assertTrue(child.stdout.closed)

    def test_live_exit_while_stopping(self):
        for polled, waited, forced, skips in (
            (23, 23, False, 1),
            (None, 23, False, 1),
            (None, 1, False, 1),
            (None, 0, False, 0),
            (None, 23, True, 1),
            (None, 1 if os.name == "nt" else -9, True, 0),
        ):
            with self.subTest(polled=polled, waited=waited, forced=forced):
                builder = auto_index.AutoIndex(self.root, self.cache, 0, live=True)
                child = builder.live_process = Mock()
                child.poll.return_value = polled
                child.wait.return_value = waited
                if forced:
                    child.wait.side_effect = [subprocess.TimeoutExpired("child", 1), waited]
                with patch.object(auto_index.LOG, "warning") as warnings:
                    builder._end_live()
                    builder._end_live()
                self.assertEqual(builder.status()["partial_skipped"], skips)
                self.assertEqual(warnings.call_count, skips)
                self.assertEqual(child.kill.call_count, int(forced))
                self.assertIsNone(builder.live_process)

    def test_rollover_reports_child_that_already_exited(self):
        append(self.current, [mark(i) for i in range(110, 17110)])
        builder = auto_index.AutoIndex(self.root, self.cache, 0, live=True)
        self.addCleanup(builder._end_live)
        builder.watching = 0
        builder._poll()
        wait_for_builder(lambda: builder.status()["partial"] == 1, timeout=12)
        child = builder.live_process
        child.stdin.close()
        self.assertNotEqual(child.wait(5), 0)
        builder.jobs.put(0)
        builder.jobs.put(None)
        builder._run()
        self.assertEqual(builder.status()["built"], 1)
        self.assertEqual(builder.status()["partial_skipped"], 1)
        self.assertIsNone(builder.live_process)

    def test_resume_after_repair(self):
        events = []
        marker = self.current.with_name(PENDING)
        step = 0
        live = LiveIndex(self.root, self.cache, 0)

        def stop():
            nonlocal step
            step += 1
            if step == 2:
                marker.write_bytes(pending_marker(0))
                # Repair can change bytes below the previous folded boundary.
                self.current.write_bytes(packed(self.current, [checkpoint(80), mark(160)]))
            if step == 3:
                self.assertEqual(live.boundary, 0)
            if step == 7:
                marker.unlink()
                append(self.current, [mark(170)])
            return step > 9

        with (
            patch.object(index_live, "LiveIndex", return_value=live),
            patch.object(index_live, "PUBLISH_ROWS", 1),
            patch.object(index_live, "FOLD_BYTES", 1),
        ):
            index_live.follow(
                self.root, self.cache, 0, 0, lambda *a: events.append(a), stopping=stop, poll=0
            )
        self.assertEqual([x[0] for x in events], ["partial", "skipped", "partial"])
        self.assertEqual(events[1][1], "repair_pending")
        self.assertEqual(
            index_live.partial_publication(self.cache, 0)["boundary"],
            self.current.stat().st_size,
        )
        self.compare(165, expected="used")

    def test_stop_after_evidence_limit(self):
        events = []
        live = LiveIndex(self.root, self.cache, 0)
        n = 0

        def stop():
            nonlocal n
            if n == 3:
                return True
            first = 150 + n * 500
            append(
                self.current, [gap(0, t, 1, "disk_floor") for t in range(first, first + 500)]
            )
            n += 1
            return False

        with (
            patch.object(index_live, "LiveIndex", return_value=live),
            patch.object(index_live, "PUBLISH_ROWS", 1),
            patch.object(index_live, "FOLD_BYTES", 1),
        ):
            index_live.follow(
                self.root, self.cache, 0, 0, lambda *a: events.append(a), stopping=stop, poll=0
            )
        self.assertEqual(events, [("skipped", "too much loss evidence")])
        self.assertEqual(n, 1)
        self.assertLess(len(live.compiler.gaps), 500)
        self.assertFalse(self.cache.exists())

    def test_explicit_removal_of_dangling_pointer(self):
        for partial in (True, False):
            with self.subTest(partial=partial):
                self.setUp()
                if partial:
                    ref = self.publish()
                    pointer = self.pointer()
                else:
                    self.final()
                    ref = index.publication(self.cache, 0)
                    pointer = self.pointer().with_suffix(".ref")
                self.artifact(ref).unlink()
                original = pointer.read_bytes()
                malformed = [
                    dict(ref, sha256="not a digest"),
                    dict(ref, unknown="unrelated"),
                    dict(ref, length=True),
                    dict(ref, hour=False),
                    dict(ref, length=ref["directory"]),
                    dict(ref, root="relative", path=str(index.segment("relative", 0))),
                    dict(ref, path=str(self.following)),
                ]
                if not partial:
                    malformed.extend(
                        [
                            dict(ref, source=[1]),
                            dict(ref, source=[1, 2, 3, "4"]),
                            dict(ref, source=[0, 1, 2, 3]),
                        ]
                    )
                for other in malformed:
                    pointer.write_bytes(index.sealed(other))
                    self.assertEqual(index.remove(self.cache), {"removed": 0})
                    self.assertEqual(pointer.read_bytes(), index.sealed(other))
                pointer.write_bytes(original)
                self.assertFalse(
                    list(index.owned_hours(self.cache, index.inventory(self.cache)))
                )
                self.artifact(ref).write_bytes(b"separate report")
                self.assertEqual(index.remove(self.cache), {"removed": 0})
                self.assertEqual(self.artifact(ref).read_bytes(), b"separate report")
                self.artifact(ref).unlink()
                self.assertEqual(index.remove(self.cache, [index.label(HOUR)]), {"removed": 0})
                self.assertEqual(index.remove(self.cache, [index.label(0)]), {"removed": 1})
                self.assertFalse(pointer.exists())

    def test_stop_after_directory_limit(self):
        events = []
        polls = []

        def stop():
            polls.append(1)
            append(self.current, [mark(120 + len(polls))])
            return len(polls) > 3

        with (
            patch.object(index_history, "MAX_ITEMS", 1),
            patch.object(index_live, "PUBLISH_ROWS", 1),
            patch.object(index_live, "FOLD_BYTES", 1),
        ):
            index_live.follow(
                self.root, self.cache, 0, 0, lambda *a: events.append(a), stopping=stop, poll=0
            )
        self.assertEqual(events, [("skipped", "replay directory too large")])
        self.assertEqual(len(polls), 1)
        self.assertFalse(self.cache.exists())

    def test_deadline_does_not_start_error_proof(self):
        check = Mock()
        with self.assertRaises(replay.ReadDeadline):
            with replay.sealed_read(self.current, (), check):
                raise replay.ReadDeadline
        check.intact.assert_not_called()

    def test_abandoned_staging_identity(self):
        path = self.base / "other.tmp"
        path.write_bytes(b"keep")
        key = index.stamp(path)
        index.discard_staged(path, key[2] + 1, None)
        self.assertTrue(path.is_file())
        path.unlink()
        index.discard_staged(path, key[2], key)

    def test_change_at_writer_close(self):
        for partial in (True, False):
            for suffix in (".tmp", ".pwi"):
                for how in ("same_size", "larger", "changed_file"):
                    with self.subTest(partial=partial, suffix=suffix, how=how):
                        self.setUp()
                        stamp = index.stamp
                        changed = {}
                        checked = []
                        original = index.digest

                        def record(stream, check):
                            checked.append(Path(stream.name))
                            return original(stream, check)

                        def after_close(path, *args):
                            if path.suffix == suffix and not changed:
                                payload = path.read_bytes()
                                if how == "changed_file":
                                    # A different file containing the same bytes.
                                    other = path.with_suffix(".other")
                                    other.write_bytes(payload)
                                    other.replace(path)
                                else:
                                    payload = (
                                        b"?" + payload[1:] + (b"!" if how == "larger" else b"")
                                    )
                                    path.write_bytes(payload)
                                changed[path] = payload
                            return stamp(path, *args)

                        with (
                            patch.object(index, "stamp", after_close),
                            patch.object(index, "digest", record),
                            patch.object(index_live, "stamp", after_close),
                        ):
                            with self.assertRaises(ValueError):
                                if partial:
                                    self.publish()
                                else:
                                    self.final()
                        self.assertEqual(len(changed), 1)
                        for path, data in changed.items():
                            if how == "larger":
                                self.assertNotIn(path, checked)
                            self.assertTrue(path.is_file())
                            self.assertEqual(path.read_bytes(), data)
                        self.assertFalse(self.pointer().exists())
                        self.assertFalse(self.pointer().with_suffix(".ref").exists())
