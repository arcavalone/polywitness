import gzip
import json
import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polywitness.config import load
from polywitness.tape import index
from polywitness.tape.core import Tape
from polywitness.tape.recorder import HOUR, append, archive_old, encode, gap, segment
from polywitness.tape.replay import Replay

from .helpers import Capture, change, snapshot


def whole_second_mtime(path):
    # A restored timestamp must be representable even on volumes which
    # round utime() to whole seconds.
    info = path.stat()
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns // 10**9 * 10**9))


class Index(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.object(index, "disk_usage", return_value=SimpleNamespace(free=10**10))
        )
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, POLYWITNESS_HOME=tmp.name))
        self.root = Path(tmp.name) / "recording"
        self.cache = self.root.with_name("cache")
        self.rows = Capture()
        self.tape = Tape(load(env={})["tape"], self.rows)
        self.tape.up(0, 0, "a", ["1"])
        self.tape.frame(1, 0, "a", json.dumps(snapshot()))
        self.tape.checkpoint(2)
        self.tape.frame(2, 0, "a", json.dumps(change()))
        self.tape.tick(10)
        self.path = segment(self.root, 0, False)
        self.reader = Replay(self.root, index=self.cache)

    def build(self, **kwargs):
        return index.build(self.root, self.cache, progress=lambda _: None, **kwargs)

    def outcome(self, expected, reader=None):
        self.assertEqual((reader or self.reader).last_index, expected)

    def compare(self, times):
        full = Replay(self.root, index_mode="off")
        for t in times:
            with self.subTest(t=t):
                self.assertEqual(self.reader.at("1", t), full.at("1", t))
                self.outcome("used")

    def test_equal(self):
        for i in range(11, 100):
            if i % 8 == 0:
                self.tape.checkpoint(i)
            self.tape.frame(i, 0, "a", json.dumps(change(size=i)))
        self.tape.frame(100, 0, "a", json.dumps(change(best_bid=0.5)))
        self.tape.tick(1110)
        append(self.path, self.rows)
        before = self.path.read_bytes()
        self.build()
        self.compare([*range(100), 101, 1099, 1100, 1110, 1111, 12])
        self.assertEqual(len(self.reader.cache), 64)
        self.assertEqual(self.reader.health()["replay_index"]["used"], 106)
        index.verify(self.root, self.cache)
        index.remove(self.cache)
        self.reader.at("1", 12)
        self.outcome("missing")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([p for p in self.root.rglob("*") if p.is_file()], [self.path])

    def test_loss(self):
        delayed = gap(4, 30, 2, "disk_floor")
        disconnect = dict(gap(7, 35, 1, "disconnect"), session="a")
        overflow = dict(gap(36, 40, 1, "reader_overflow"), session="a", open=True)
        append(self.path, [*self.rows, delayed, disconnect, overflow])
        self.build()
        self.compare([1, 2, 3, 4, 7, 12, 30, 31, 35, 36, 40, 41])
        append(self.path, [dict(overflow, t=50, open=False)])
        self.build()
        self.compare([36, 49, 50, 51])

    def test_silence_and_start(self):
        append(
            self.path,
            [
                *self.rows,
                dict(v=2, t=30010, type="watermark"),
                dict(v=2, t=60011, type="watermark"),
                dict(v=2, t=61000, type="start"),
            ],
        )
        self.build()
        self.compare([2, 9, 10, 11, 30010, 30011, 60011, 60999, 61000, 61001])

    def test_inferred_and_recovery(self):
        second = Tape(load(env={})["tape"], self.rows)
        second.track(11, "1", {})
        second.up(12, 0, "b", ["1"])
        second.frame(13, 0, "b", json.dumps(snapshot(hash="second")))
        second.checkpoint(14)
        second.tick(20)
        append(self.path, self.rows)
        self.build()
        self.compare(range(21))

    def test_following(self):
        self.tape.tick(20)
        next_path = segment(self.root, HOUR)
        append(self.path, self.rows)
        append(
            next_path,
            [
                dict(v=2, type="online", slot=0, t=HOUR, session="b"),
                dict(gap(12, HOUR + 5, 1, "disconnect"), session="a"),
            ],
        )
        self.build()
        self.compare([2, 3, 10, 11, 12, 20, 21])
        self.assertEqual(self.reader.at("1", 11).get("reason"), "recording_gap")
        self.assertEqual(self.reader.at("1", 12)["state"], "stale_conn")
        next_path.unlink()
        self.assertEqual(self.reader.at("1", 12)["state"], "ok")
        self.outcome("used")
        append(next_path, [gap(6, HOUR + 6, 1, "disk_floor")])
        self.assertEqual(self.reader.at("1", 12).get("reason"), "disk_floor")
        self.outcome("used")

    def test_unindexed_following(self):
        from polywitness.tape import replay

        append(self.path, self.rows)
        self.build()
        following = segment(self.root, HOUR)
        synced = next(r for r in self.rows if r["type"] == "checkpoint" and r["t"] == 2)
        cases = (
            ([dict(v=2, t=HOUR, type="online", slot=0, session="b")], {3: "recording_gap"}),
            ([dict(v=2, t=HOUR, type="start")], {HOUR - 1: "recording_gap"}),
            (
                [dict(synced, t=HOUR, book={**synced["book"], "session": "b"})],
                {3: "recording_gap"},
            ),
            (
                [
                    gap(HOUR, HOUR + 1, 1, "recorder_overflow"),
                    dict(gap(4, HOUR + 5, 1, "disconnect"), session="a"),
                    gap(8, HOUR + 6, 1, "disk_floor"),
                ],
                {3: "ok", 4: "stale_conn", 8: "disk_floor"},
            ),
        )
        for active in (True, False):
            for rows, times in cases:
                with self.subTest(active=active, rows=rows):
                    following.unlink(missing_ok=True)
                    append(following, rows)
                    full = Replay(self.root, index_mode="off")
                    reader = Replay(self.root, index=self.cache)
                    expected = {t: full.at("1", t) for t in times}
                    with (
                        patch.object(
                            index, "closed", side_effect=lambda h: h == 0 or not active
                        ),
                        patch.object(replay, "read", wraps=replay.read) as scan,
                    ):
                        for t, reason in times.items():
                            self.assertEqual(
                                expected[t].get("reason", expected[t]["state"]), reason
                            )
                            self.assertEqual(reader.at("1", t), expected[t])
                            self.outcome("used", reader)
                        self.assertEqual(
                            [call.args[0] for call in scan.call_args_list], [following]
                        )

    def test_real_active_follower(self):
        hour = time.time_ns() // 1_000_000 // HOUR * HOUR
        previous = hour - HOUR
        append(segment(self.root, previous), [dict(r, t=r["t"] + previous) for r in self.rows])
        append(segment(self.root, hour), [dict(v=2, t=hour, type="start")])
        self.build(hours=[index.label(previous)])
        self.assertFalse(index.closed(hour))
        t = previous + 3
        expected = Replay(self.root, index_mode="off").at("1", t)
        self.assertEqual(self.reader.at("1", t), expected)
        self.outcome("used")

    def test_unusable_following_index(self):
        from polywitness.tape import replay

        append(self.path, self.rows)
        following = segment(self.root, HOUR)
        append(following, [gap(4, HOUR + 2, 1, "disk_floor")])
        self.build()
        publication = self.cache / f"pw-{index.label(HOUR)}.ref"
        raw = publication.read_bytes()
        info = json.loads(raw)
        artifact = self.cache / (info["generation"] + ".pwi")
        data = artifact.read_bytes()
        expected = Replay(self.root, index_mode="off").at("1", 5)
        self.assertEqual(expected.get("reason"), "disk_floor")
        with patch.object(self.reader, "gap_index", wraps=self.reader.gap_index) as scan:
            self.assertEqual(self.reader.at("1", 5), expected)
            self.outcome("used")
            scan.assert_not_called()
        for damaged, ref in (
            (b" " + data[1:], raw),
            (data, encode({**info, "schema": 0})),
            (data, b"{"),
        ):
            with self.subTest(ref=ref == raw):
                artifact.write_bytes(damaged)
                publication.write_bytes(ref)
                reader = Replay(self.root, index=self.cache)
                with patch.object(replay, "read", wraps=replay.read) as scan:
                    self.assertEqual(reader.at("1", 5), expected)
                    self.outcome("used", reader)
                    self.assertEqual(
                        [call.args[0] for call in scan.call_args_list], [following]
                    )

    def test_unindexed_following_decode_precedence(self):
        from polywitness.tape import replay

        append(self.path, [*self.rows, gap(3, 11, 1, "disk_floor")])
        self.build()
        loss = encode(gap(2, HOUR, 1, "recorder_overflow"))
        cases = (
            (False, loss + b'{"v":2', "invalid_recording"),
            (True, gzip.compress(loss)[:-1], "invalid_recording"),
            (False, loss + encode(dict(v=1, t=HOUR + 1, type="watermark")), "format_version"),
        )
        for active, (compressed, content, reason) in product((True, False), cases):
            with self.subTest(active=active, compressed=compressed, reason=reason):
                following = segment(self.root, HOUR, compressed)
                segment(self.root, HOUR, not compressed).unlink(missing_ok=True)
                following.parent.mkdir(parents=True, exist_ok=True)
                following.write_bytes(content)
                expected = Replay(self.root, index_mode="off").at("1", 5)
                self.assertEqual(expected.get("reason"), reason)
                reader = Replay(self.root, index=self.cache)
                with (
                    patch.object(index, "closed", side_effect=lambda h: h == 0 or not active),
                    patch.object(
                        replay, "reconstruct", wraps=replay.reconstruct
                    ) as reconstruct,
                    patch.object(reader, "gap_index", wraps=reader.gap_index) as scan,
                ):
                    self.assertEqual(reader.at("1", 5), expected)
                    reconstruct.assert_not_called()
                    self.assertEqual(scan.call_count, 1)
                self.assertFalse(reader.cache)

    def test_unindexed_following_changes_during_scan(self):
        from polywitness.tape import replay

        append(self.path, self.rows)
        self.build()
        following = segment(self.root, HOUR)
        mark = dict(v=2, t=HOUR, type="watermark")
        loss = gap(2, HOUR + 1, 1, "disk_floor")
        for active, action in product((True, False), ("grow", "replace", "remove")):
            with self.subTest(active=active, action=action):
                following.unlink(missing_ok=True)
                append(following, [mark])
                reader = Replay(self.root, index=self.cache)
                scans = []

                def opening(path, **kwargs):
                    if path == following:
                        scans.append(path)
                        if len(scans) == 1 and action != "grow":
                            following.unlink()
                            if action == "replace":
                                append(following, [loss])
                            raise FileNotFoundError(path)
                    yield from replay_read(path, **kwargs)
                    if path == following and len(scans) == 1:
                        append(following, [loss])

                replay_read = replay.read
                with (
                    patch.object(index, "closed", side_effect=lambda h: h == 0 or not active),
                    patch.object(replay, "read", opening),
                ):
                    answer = reader.at("1", 3)
                if action == "remove":
                    self.assertEqual(answer.get("reason"), "invalid_recording")
                    self.assertEqual(len(scans), 1)
                elif action == "grow":
                    # The loss came after the scanned prefix. The answer is the
                    # recording as of that prefix, and the next lookup sees it.
                    self.assertEqual(answer["state"], "ok", answer)
                    self.assertEqual(len(scans), 1)
                    self.assertEqual(reader.at("1", 3).get("reason"), "disk_floor")
                    continue
                else:
                    self.assertEqual(answer.get("reason"), "disk_floor")
                    self.assertEqual(answer, Replay(self.root, index_mode="off").at("1", 3))
                    self.assertEqual(len(scans), 2)
                    self.outcome("changed", reader)
                self.assertFalse(reader.cache)

    def test_unindexed_following_changes_during_plan(self):
        from polywitness.tape.index_history import Plan

        append(self.path, self.rows)
        self.build()
        following = segment(self.root, HOUR)
        loss = gap(2, HOUR + 1, 1, "disk_floor")
        finish = Plan.finish
        for action in ("grow", "replace"):
            with self.subTest(action=action):
                following.unlink(missing_ok=True)
                append(following, [dict(v=2, t=HOUR, type="watermark")])
                reader = Replay(self.root, index=self.cache)
                changed = []

                def change(plan, history, book):
                    if not changed:
                        changed.append(action)
                        if action == "grow":
                            append(following, [loss])
                        else:
                            new = following.with_name("new.gz")
                            new.write_bytes(following.read_bytes())
                            append(new, [loss])
                            new.replace(following)
                    return finish(plan, history, book)

                with patch.object(Plan, "finish", change):
                    answer = reader.at("1", 3)
                if action == "grow":
                    # The following hour only grew after its scanned prefix.
                    self.assertEqual(answer["state"], "ok", answer)
                    self.outcome("used", reader)
                else:
                    self.assertEqual(answer.get("reason"), "disk_floor")
                    self.outcome("changed", reader)
                    self.assertFalse(reader.cache)
                full = Replay(self.root, index_mode="off").at("1", 3)
                self.assertEqual(full.get("reason"), "disk_floor")
                self.assertEqual(reader.at("1", 3), full)

    def test_unindexed_following_unavailable_after_growth(self):
        from polywitness.tape import replay
        from polywitness.tape.index_history import Plan

        append(self.path, self.rows)
        self.build()
        following = segment(self.root, HOUR)
        loss = gap(2, HOUR, 1, "disk_floor")
        legacy = dict(v=1, t=HOUR + 1, type="watermark")
        append(following, [loss])
        original = replay.read
        finish = Plan.finish

        def grow_on_read(path, **kwargs):
            if path == self.path:
                append(following, [legacy])
            return original(path, **kwargs)

        def grow_on_plan(plan, history, book):
            append(following, [legacy])
            return finish(plan, history, book)

        with patch.object(replay, "read", grow_on_read):
            expected = Replay(self.root, index_mode="off").at("1", 3)
        self.assertEqual(expected.get("reason"), "disk_floor")
        following.unlink()
        append(following, [loss])
        with patch.object(Plan, "finish", grow_on_plan):
            self.assertEqual(self.reader.at("1", 3), expected)
            self.outcome("used")
        self.assertEqual(self.reader.at("1", 3).get("reason"), "format_version")

    def test_following_verification_exit(self):
        append(self.path, self.rows)
        following = segment(self.root, HOUR)
        append(following, [dict(v=2, t=HOUR, type="watermark")])
        self.build()
        expected = Replay(self.root, index_mode="off").at("1", 3)
        identity = index.identity

        def moved(root, hour):
            # The follower's publication is rejected on leaving verified().
            return None if hour == HOUR else identity(root, hour)

        with (
            patch.object(index, "identity", moved),
            patch.object(self.reader, "gap_index", wraps=self.reader.gap_index) as scan,
        ):
            self.assertEqual(self.reader.at("1", 3), expected)
            self.outcome("used")
            self.assertEqual(scan.call_count, 1)
            self.assertIsNone(self.reader.cache[("1", 3, None)][2].proof[1])

    def test_following_publication_arrives(self):
        append(self.path, self.rows)
        self.build()
        following = segment(self.root, HOUR)
        append(following, [dict(v=2, t=HOUR, type="watermark")])
        expected = Replay(self.root, index_mode="off").at("1", 3)
        scan = self.reader.gap_index

        def publish(*args):
            self.build(hours=[index.label(HOUR)])
            scan(*args)

        with patch.object(self.reader, "gap_index", publish):
            self.assertEqual(self.reader.at("1", 3), expected)
            self.outcome("used")
            self.assertIsNone(self.reader.cache[("1", 3, None)][2].proof[1])
        with patch.object(self.reader, "gap_index", wraps=scan) as ordinary:
            self.assertEqual(self.reader.at("1", 3), expected)
            self.outcome("used")
            ordinary.assert_not_called()
            self.assertIsNotNone(self.reader.cache[("1", 3, None)][2].proof[1])

    def test_unindexed_following_cached_evidence(self):
        from polywitness.tape import recorder, replay

        append(self.path, self.rows)
        self.build()
        following = segment(self.root, HOUR, False)
        append(following, [gap(8, HOUR, 1, "disk_floor")])
        whole_second_mtime(following)
        self.assertEqual(self.reader.at("1", 3)["state"], "ok")
        self.outcome("used")
        source = self.reader.cache[("1", 3, None)][0][HOUR + 3][1]
        info = following.stat()
        following.write_bytes(encode(gap(2, HOUR, 1, "disk_floor")))
        os.utime(following, ns=(info.st_atime_ns, info.st_mtime_ns))
        change_time = recorder.change_time

        def previous_stamp(path, info):
            return source[3] if path == following else change_time(path, info)

        # Simulate equal metadata and an evicted follower scan. Fresh loss
        # evidence must still participate in an otherwise matching proof.
        self.reader.gap_cache.clear()
        with (
            patch.object(recorder, "change_time", previous_stamp),
            patch.object(replay, "change_time", previous_stamp),
        ):
            self.assertEqual(recorder.stamp(following), source)
            expected = Replay(self.root, index_mode="off").at("1", 3)
            self.assertEqual(expected.get("reason"), "disk_floor")
            self.assertEqual(self.reader.at("1", 3), expected)
        self.outcome("used")

    def test_unindexed_following_deadline(self):
        from polywitness.tape import replay

        append(self.path, self.rows)
        self.build()
        following = segment(self.root, HOUR)
        append(following, [dict(v=2, t=HOUR, type="watermark")])
        expected = Replay(self.root, index_mode="off").at("1", 3)
        reader = Replay(self.root, 0.2, index=self.cache)
        entered, release = threading.Event(), threading.Event()
        original = replay.read

        def held(path, **kwargs):
            if path == following:
                entered.set()
                release.wait(5)
            return original(path, **kwargs)

        with (
            patch.object(replay, "read", held),
            patch.object(reader, "lookup", wraps=reader.lookup) as lookup,
            patch.object(reader, "gap_index", wraps=reader.gap_index) as scan,
            patch.object(replay, "reconstruct", wraps=replay.reconstruct) as reconstruct,
        ):
            try:
                start = time.monotonic()
                self.assertEqual(reader.at("1", 3).get("reason"), "recorder_deadline")
                elapsed = time.monotonic() - start
                self.assertTrue(entered.is_set())
                self.assertGreaterEqual(elapsed, reader.timeout - 0.01)
                self.assertLess(elapsed, 1.0)
                self.assertEqual(scan.call_args.args[3], lookup.call_args.args[3])
                reconstruct.assert_not_called()
                self.assertFalse(reader.cache)
                self.assertIsNotNone(reader.pending)
            finally:
                release.set()
                if reader.pending:
                    reader.pending[1].result(5)
        self.assertEqual(reader.at("1", 3), expected)
        self.outcome("used", reader)

    def test_following_verification_deadline(self):
        from polywitness.tape.recorder import ReadDeadline

        append(self.path, self.rows)
        self.build()
        append(segment(self.root, HOUR), [dict(v=2, t=HOUR, type="watermark")])
        with (
            patch.object(index, "verified", side_effect=ReadDeadline),
            patch.object(self.reader, "gap_index", wraps=self.reader.gap_index) as scan,
        ):
            self.assertEqual(self.reader.at("1", 3).get("reason"), "recorder_deadline")
            scan.assert_not_called()

        def late(hour):
            if hour == HOUR:
                time.sleep(0.15)
                return False
            return True

        self.reader.timeout = 0.1
        with (
            patch.object(index, "closed", late),
            patch.object(self.reader, "gap_index", wraps=self.reader.gap_index) as scan,
        ):
            self.assertEqual(self.reader.at("1", 3).get("reason"), "recorder_deadline")
            scan.assert_not_called()

    def test_unindexed_following_scan_error(self):
        from polywitness.tape import replay

        append(self.path, self.rows)
        self.build()
        following = segment(self.root, HOUR)
        append(following, [dict(v=2, t=HOUR, type="watermark")])
        expected = Replay(self.root, index_mode="off").at("1", 3)
        original = replay.read
        for failures in (1, 2):
            with self.subTest(failures=failures):
                calls = []

                def opening(path, **kwargs):
                    if path == following:
                        calls.append(path)
                        if len(calls) <= failures:
                            time.sleep(0.01)
                            raise PermissionError("synthetic scan failure")
                    return original(path, **kwargs)

                reader = Replay(self.root, index=self.cache)
                with (
                    patch.object(replay, "read", opening),
                    patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
                ):
                    answer = reader.at("1", 3)
                self.assertEqual(attempts.call_count, 2)
                self.assertEqual(len(calls), 2)
                self.assertIsNone(reader.pending)
                if failures == 1:
                    self.assertEqual(answer, expected)
                else:
                    self.assertEqual(answer.get("reason"), "recorder_busy")
                    self.assertFalse(reader.cache)

    def test_opening_start(self):
        append(self.path, self.rows)
        append(segment(self.root, HOUR), [dict(v=2, type="start", t=HOUR)])
        self.build()
        self.compare([10, 11, HOUR - 1])

    def test_needs_previous(self):
        append(self.path, self.rows)
        path = segment(self.root, HOUR)
        append(path, [dict(v=2, type="watermark", t=HOUR + 10)])
        self.build()
        full = Replay(self.root, index_mode="off")
        for when in (HOUR, HOUR + 5, HOUR + 11, 2 * HOUR):
            self.assertEqual(self.reader.at("1", when), full.at("1", when))
        self.path.unlink()
        self.assertEqual(self.reader.at("1", HOUR)["reason"], "aged_out")
        self.outcome("no_anchor")
        path.unlink()
        append(
            path, [dict(next(row for row in self.rows if row["type"] == "checkpoint"), t=HOUR)]
        )
        self.build()
        self.reader.at("1", HOUR)
        self.outcome("previous_hour")
        append(self.path, self.rows)
        self.assertEqual(
            self.reader.at("1", HOUR), Replay(self.root, index_mode="off").at("1", HOUR)
        )

    def test_bad_prefix(self):
        for field, reason in (("session", "session_mismatch"), ("state", "checkpoint_state")):
            with self.subTest(reason=reason):
                self.path.unlink(missing_ok=True)
                rows = [dict(r) for r in self.rows]
                kind = "event" if field == "session" else "checkpoint"
                next(
                    r for r in rows if r["type"] == kind and (field == "state" or r["t"] == 1)
                )[field] = "wrong"
                append(self.path, rows)
                with self.assertRaisesRegex(ValueError, reason):
                    self.build()
                self.assertEqual(self.reader.at("1", 3).get("reason"), reason)
                self.assertFalse(list(self.cache.glob("*.ref")))

    def test_bad_suffix(self):
        append(self.path, [*self.rows, dict(v=1, t=20, type="watermark")])
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(self.reader.at("1", 2)["reason"], "format_version")
        self.path.unlink()
        append(self.path, [*self.rows, dict(v=2, t=7, type="watermark")])
        with self.assertRaisesRegex(ValueError, "out-of-order"):
            self.build()
        self.assertEqual(self.reader.at("1", 2), Replay(self.root, index_mode="off").at("1", 2))

    def test_archive_and_missing(self):
        append(self.path, self.rows)
        self.build()
        answer = self.reader.at("1", 5)
        self.outcome("used")
        (moved,) = archive_old(self.root, HOUR, 0)
        self.assertEqual(self.reader.at("1", 5), answer)
        self.outcome("stale")
        self.build()
        fresh = Replay(self.root, index=self.cache)
        self.assertEqual(fresh.at("1", 5), answer)
        self.outcome("used", fresh)
        moved.unlink()
        self.assertEqual(fresh.at("1", 5)["reason"], "missing_file")
        with self.assertRaises(ValueError):
            index.verify(self.root, self.cache)

    def test_replacement(self):
        append(self.path, self.rows)
        self.build()
        self.reader.at("1", 4)
        stat = self.path.stat()
        other = self.path.with_suffix(".replacement")
        other.write_bytes(self.path.read_bytes())
        os.utime(other, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        other.replace(self.path)
        self.assertEqual(self.reader.at("1", 4), Replay(self.root, index_mode="off").at("1", 4))
        self.outcome("stale")

    def test_restored_stamp(self):
        from polywitness.tape import recorder, replay

        append(self.path, [*self.rows, gap(6, 11, 1, "disk_floor")])
        whole_second_mtime(self.path)
        self.build()
        self.assertEqual(self.reader.at("1", 4)["state"], "ok")
        self.outcome("used")
        source = tuple(index.publication(self.cache, 0)["source"])
        stat = self.path.stat()
        self.path.write_bytes(self.path.read_bytes().replace(b'"start":6', b'"start":3'))
        os.utime(self.path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        with (
            patch.object(recorder, "change_time", return_value=source[3]),
            patch.object(replay, "change_time", return_value=source[3]),
        ):
            self.assertEqual(recorder.stamp(self.path), source)
            self.assertEqual(self.reader.at("1", 4).get("reason"), "disk_floor")
            self.outcome("stale")

    def test_damaged(self):
        append(self.path, self.rows)
        self.build()
        expected = self.reader.at("1", 4)
        ref = next(self.cache.glob("*.ref"))
        artifact = next(self.cache.glob("*.pwi"))
        original = ref.read_bytes()
        info = json.loads(original)
        for key in ("schema", "version", "semantics"):
            ref.write_text(json.dumps({**info, key: 0}))
            self.assertEqual(Replay(self.root, index=self.cache).at("1", 4), expected)
            with self.assertRaisesRegex(ValueError, "incompatible"):
                index.verify(self.root, self.cache)
        ref.write_bytes(original)
        raw = artifact.read_bytes()
        artifact.write_bytes(b" " + raw[1:])
        self.assertEqual(self.reader.at("1", 4), expected)
        self.outcome("damaged")
        with self.assertRaisesRegex(ValueError, "damaged"):
            index.verify(self.root, self.cache)
        artifact.write_bytes(raw[:-1])
        with self.assertRaises(ValueError):
            index.verify(self.root, self.cache)

    def test_active(self):
        now = time.time_ns() // 1_000_000
        hour = now - now % HOUR
        append(segment(self.root, hour), [dict(v=2, type="watermark", t=hour)])
        with self.assertRaisesRegex(ValueError, "closed"):
            self.build(hours=[index.label(hour)])
        with self.assertRaisesRegex(ValueError, "no closed"):
            self.build()
        self.reader.at("1", hour)
        self.outcome("active")
        self.assertFalse(self.cache.exists())
        append(self.path, self.rows)
        with self.assertRaisesRegex(ValueError, "closed"):
            self.build(hours=[index.label(0), index.label(hour)])
        self.assertEqual(list(index.inspect(self.cache)["hours"]), [index.label(0)])

    def test_location(self):
        append(self.path, self.rows)
        inside = self.root / "nested"
        inside.mkdir()
        alias = self.root.with_name("alias")
        archive = self.root.with_name("outside")
        archive.mkdir()

        def link(target, name):
            if os.name == "nt":
                from _winapi import CreateJunction

                CreateJunction(str(target), str(name))
            else:
                name.symlink_to(target, target_is_directory=True)

        link(inside, alias)
        link(archive, self.root / "archive")
        for base in (self.root, inside, alias, self.root / "archive", archive):
            with self.subTest(base=base):
                destination = base / "private"
                with self.assertRaisesRegex(ValueError, "unsafe_cache"):
                    index.build(self.root, destination, progress=lambda _: None)
                self.assertFalse(destination.exists())
                reader = Replay(self.root, index=destination)
                with patch.object(index, "verified", wraps=index.verified) as verify:
                    self.assertEqual(reader.at("1", 2)["state"], "ok")
                verify.assert_not_called()
                self.outcome("unsafe_cache", reader)

    def test_disk(self):
        append(self.path, self.rows)
        estimate = index.MAX_DIRECTORY + index.REF_LIMIT
        with patch.object(index, "disk_usage", return_value=SimpleNamespace(free=estimate)):
            with self.assertRaisesRegex(ValueError, "reserve"):
                self.build(floor=0)
        self.assertFalse(self.cache.exists())
        report = self.build()
        with patch.object(index, "LIMIT", estimate + report["bytes"] - 1):
            with self.assertRaisesRegex(ValueError, "limit"):
                self.build()
        self.assertEqual(index.inspect(self.cache), report)
        self.assertEqual(index.LIMIT, 512 * 1024**2)

    def test_interrupted(self):
        append(self.path, self.rows)
        first = self.build()
        with patch.object(Path, "replace", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.build()
        self.assertEqual(index.verify(self.root, self.cache), first)
        self.assertFalse(list(self.cache.glob("*.tmp")))
        self.compare([3, 4])

    def test_concurrent(self):
        append(self.path, self.rows)
        self.build()
        expected = Replay(self.root, index_mode="off").at("1", 5)
        with index.writer(self.cache):
            with self.assertRaises((ValueError, OSError)):
                self.build()
            with ThreadPoolExecutor(max_workers=4) as pool:
                answers = list(pool.map(lambda _: self.reader.at("1", 5), range(8)))
        self.assertEqual(answers, [expected] * 8)
        self.assertEqual(self.reader.health()["replay_index"]["used"], 8)

    def test_deadline(self):
        from polywitness.tape import replay

        append(self.path, self.rows)
        self.build()
        reader = Replay(self.root, 0.15, index=self.cache)
        with reader.lock:
            self.assertEqual(reader.at("1", 5).get("reason"), "recorder_deadline")

        deadlines = []

        def slow_check(*args):
            time.sleep(0.1)
            return "stale"

        def slow_fallback(*args):
            deadlines.append(args[5])
            time.sleep(0.1)
            return dict(state="ok")

        with (
            patch.object(index, "digest", slow_check),
            patch.object(replay, "reconstruct", slow_fallback),
        ):
            started = time.monotonic()
            self.assertEqual(reader.at("1", 5).get("reason"), "recorder_deadline")
        # The ordinary read gets what is left, not a deadline of its own.
        self.assertTrue(all(d - started < 0.2 for d in deadlines))
        self.assertEqual(len(deadlines), 1)
        self.assertEqual(reader.health()["replay_index"]["fallback"], {"deadline": 2})

    def test_publication_race(self):
        from polywitness.tape.index_history import Plan

        append(self.path, self.rows)
        self.build()
        next_path = segment(self.root, HOUR)
        finish = Plan.finish

        def arrive(plan, history, book):
            append(next_path, [gap(2, HOUR, 1, "disk_floor")])
            return finish(plan, history, book)

        with patch.object(Plan, "finish", arrive):
            self.assertEqual(self.reader.at("1", 3).get("reason"), "disk_floor")
        # The new follower is scanned and the current index is verified again.
        self.outcome("used")
        self.build()

        def disappear(plan, history, book):
            next_path.unlink()
            return finish(plan, history, book)

        with patch.object(Plan, "finish", disappear):
            # A retry retains an already observed loss until this request ends.
            self.assertEqual(self.reader.at("1", 3).get("reason"), "disk_floor")
        self.outcome("changed")
        append(next_path, [dict(v=2, type="watermark", t=HOUR)])
        self.build()
        with patch.object(Plan, "finish", disappear):
            self.assertEqual(self.reader.at("1", 3).get("reason"), "invalid_recording")
        self.assertEqual(self.reader.at("1", 3)["state"], "ok")

    def test_missing_and_torn_following(self):
        append(self.path, self.rows)
        self.build()
        path = segment(self.root, HOUR, False)
        self.reader.at("1", 3)
        path.parent.mkdir(parents=True)
        path.write_bytes(b'{"v":2')
        self.assertEqual(self.reader.at("1", 3).get("reason"), "invalid_recording")
        self.outcome("missing")
        path.unlink()
        append(path, [gap(1, HOUR, 1, "disk_floor")])
        self.assertEqual(self.reader.at("1", 3).get("reason"), "disk_floor")

    def test_neighbour_during_build(self):
        # The recorder writes the next hour and can archive the previous one.
        current = segment(self.root, HOUR, False)
        append(current, [dict(row, t=row["t"] + HOUR) for row in self.rows])
        previous, following = segment(self.root, 0), segment(self.root, 2 * HOUR)
        compile_hour = index.compile_hour
        require = index.Budget.require

        def check_usage(budget, size):
            if self.cache.exists():
                self.assertEqual(budget.used, sum(index.inventory(self.cache).values()))
            require(budget, size)

        def appear():
            append(following, [dict(v=2, type="watermark", t=2 * HOUR)])

        def grow():
            append(following, [gap(HOUR + 5, 2 * HOUR + 1, 1, "disk_floor")])

        def move():
            path = segment(self.root / "archive", 0)
            path.parent.mkdir(parents=True)
            previous.replace(path)

        append(previous, [dict(v=2, type="watermark", t=1)])
        for change_hour in (appear, grow, move):

            def changed(*args):
                data = compile_hour(*args)
                change_hour()
                return data

            with (
                self.subTest(change=change_hour.__name__),
                patch.object(index, "compile_hour", changed),
                patch.object(index.Budget, "require", check_usage),
            ):
                refused = None
                try:
                    self.build(hours=[index.label(HOUR)])
                except ValueError as exc:
                    refused = str(exc)
                self.assertIsNone(refused)
                self.assertEqual(
                    list(index.verify(self.root, self.cache)["hours"]), [index.label(HOUR)]
                )
                self.assertFalse(list(self.cache.glob("*.tmp")))
        # The loss written during a build still reaches the earlier answer.
        self.assertEqual(self.reader.at("1", HOUR + 7).get("reason"), "disk_floor")
        self.outcome("used")
        self.assertEqual(self.reader.at("1", HOUR + 3)["state"], "ok")

    def test_hour_changed_during_build(self):
        append(self.path, self.rows)
        compile_hour = index.compile_hour

        def changed(*args):
            data = compile_hour(*args)
            append(self.path, [dict(v=2, type="watermark", t=20)])
            return data

        with patch.object(index, "compile_hour", changed):
            with self.assertRaisesRegex(ValueError, "source changed"):
                self.build()
        self.assertFalse(list(self.cache.glob("*.ref")))

    def test_digest_during_build(self):
        append(self.path, self.rows)
        original = index.digest
        for target in (".pwi", ".jsonl"):

            def damaged(stream, check):
                return (
                    "incorrect"
                    if str(stream.name).endswith(target)
                    else original(stream, check)
                )

            with self.subTest(target=target), patch.object(index, "digest", damaged):
                with self.assertRaisesRegex(ValueError, "damaged staged|source changed"):
                    self.build()
                self.assertFalse(list(self.cache.glob("*.ref")))

    def test_disk_during_build(self):
        append(self.path, self.rows)
        first = self.build()
        append(segment(self.root, HOUR), [dict(v=2, type="watermark", t=HOUR)])
        staging = f"pw-{index.label(0)}-*.tmp"
        require = index.Budget.require

        def remaining(path):
            return SimpleNamespace(free=0 if list(path.glob(staging)) else 10**10)

        def lower_limit(budget, size):
            if list(self.cache.glob(staging)):
                with patch.object(index, "LIMIT", budget.used):
                    require(budget, size)
            else:
                require(budget, size)

        for reason, check in (
            ("reserve", patch.object(index, "disk_usage", remaining)),
            ("limit", patch.object(index.Budget, "require", lower_limit)),
        ):
            with self.subTest(reason=reason), check:
                with self.assertRaisesRegex(ValueError, reason):
                    self.build()
            self.assertEqual(index.verify(self.root, self.cache), first)

    def test_recheck_before_return(self):
        from polywitness.tape.index_history import Plan

        append(self.path, self.rows)
        self.build()
        original = Plan.finish

        def change_source(plan, history, book):
            append(self.path, [gap(2, 15, 1, "disk_floor")])
            return original(plan, history, book)

        with patch.object(Plan, "finish", change_source):
            # The changed index is refused. Ordinary replay answers as of
            # the size captured before the append.
            self.assertEqual(self.reader.at("1", 3)["state"], "ok")
        self.outcome("stale")
        self.assertEqual(self.reader.at("1", 3).get("reason"), "disk_floor")

    def test_ref_guards(self):
        append(self.path, self.rows)
        self.build()
        path = next(self.cache.glob("*.ref"))
        ref = json.loads(path.read_bytes())
        for key, value in (
            ("hour", HOUR),
            ("cache", ""),
            ("root", ""),
            ("path", ""),
            ("length", ref["length"] + 1),
            ("directory_digest", "0" * 64),
            ("digest", "0" * 64),
            ("digest", "changed"),
            ("generation", "../invalid"),
        ):
            with self.subTest(field=key):
                path.write_bytes(index.sealed({**ref, key: value}))
                with self.assertRaisesRegex(ValueError, "damaged|stale"):
                    index.verify(self.root, self.cache)
        path.write_bytes(b" " * (index.REF_LIMIT + 1))
        with self.assertRaisesRegex(ValueError, "damaged"):
            index.verify(self.root, self.cache)

    def test_foreign_publication_before_build(self):
        append(self.path, self.rows)
        destination = self.cache / f"pw-{index.label(0)}.ref"
        for guarded in (False, True):
            with self.subTest(guarded=guarded):
                self.cache.mkdir(exist_ok=True)
                if guarded:
                    with index.writer(self.cache, create=True):
                        pass
                destination.write_bytes(b"Synthetic report")
                before = sorted(p.name for p in self.cache.iterdir())
                with (
                    patch.object(index, "compile_hour", wraps=index.compile_hour) as built,
                    self.assertRaisesRegex(
                        index.SkippedHours, "Skipping .* is not a replay index publication"
                    ),
                ):
                    self.build()
                self.assertEqual(destination.read_bytes(), b"Synthetic report")
                self.assertEqual(sorted(p.name for p in self.cache.iterdir()), before)
                built.assert_not_called()
        # A publication of this program is still replaced.
        destination.unlink()
        self.build()
        first = index.publication(self.cache, 0)["generation"]
        self.build()
        self.assertNotEqual(index.publication(self.cache, 0)["generation"], first)
        self.assertEqual(len(list(self.cache.glob("*.ref"))), 1)

    def test_foreign_publication_during_build(self):
        append(self.path, self.rows)
        destination = self.cache / f"pw-{index.label(0)}.ref"
        original = index.compile_hour

        def arrive(*args):
            destination.write_bytes(b"Synthetic report")
            return original(*args)

        for guarded in (False, True):
            with self.subTest(guarded=guarded):
                destination.unlink(missing_ok=True)
                if guarded:
                    self.build()
                with (
                    patch.object(index, "compile_hour", side_effect=arrive),
                    self.assertRaisesRegex(
                        index.SkippedHours, "is not a replay index publication"
                    ),
                ):
                    self.build()
                self.assertEqual(destination.read_bytes(), b"Synthetic report")
                self.assertEqual(list(self.cache.glob("*.tmp")), [])
                self.assertEqual(len(list(self.cache.glob("*.pwi"))), int(guarded))

    def test_working_set(self):
        from polywitness.tape import index_history

        append(self.path, self.rows)
        for name in ("MAX_ROW", "MAX_DIRECTORY", "MAX_ITEMS"):
            message = "row too large" if name == "MAX_ROW" else "too large"
            with self.subTest(bound=name), patch.object(index_history, name, 1):
                with self.assertRaisesRegex(ValueError, message):
                    self.build()
        compiler = index_history.Compiler(0)
        compiler.count = 1
        compiler.opening.add(("track", "x" * 32768, None))
        with self.assertRaisesRegex(ValueError, "loss evidence"):
            compiler.data([1, "0" * 64])
        append(self.path, [dict(gap(1, 20, 1, "disk_floor"), note="x" * 32768)])
        with self.assertRaisesRegex(ValueError, "loss evidence"):
            self.build()

    def test_logging_and_pause(self):
        from types import SimpleNamespace

        append(self.path, self.rows)
        with self.assertLogs("polywitness", "DEBUG") as messages:
            self.reader.at("1", 2)
            self.build()
            self.reader.at("1", 3)
            self.reader.writer = SimpleNamespace(
                paused=gap(1, 9, 1, "disk_floor"), overflow=None
            )
            self.assertEqual(self.reader.at("1", 3)["reason"], "disk_floor")
        self.assertEqual(
            [r.getMessage() for r in messages.records],
            [
                "Replay index fallback missing",
                "Replay index used",
                "Replay index fallback writer_gap",
            ],
        )
        health = self.reader.health()["replay_index"]
        self.assertEqual(health["used"], 1)
        self.assertEqual(health["fallback"], {"missing": 1, "writer_gap": 1})

    def test_select_and_remove(self):
        append(self.path, self.rows)
        later = index.label(2 * HOUR)
        append(segment(self.root, 2 * HOUR), [dict(v=2, type="watermark", t=2 * HOUR)])
        with self.assertRaisesRegex(ValueError, "expected UTC hour"):
            self.build(hours=["1970-01-01T2"])
        with self.assertRaisesRegex(ValueError, "missing"):
            self.build(hours=["1970-01-01T01"])
        with self.assertRaisesRegex(ValueError, "1970-01-01T01 UTC: missing recording"):
            self.build(hours=[index.label(0), "1970-01-01T01", later])
        self.assertEqual(list(index.inspect(self.cache)["hours"]), [index.label(0), later])
        first = self.build(hours=[index.label(0)])
        self.assertEqual(len(first["hours"]), 2)
        unrelated = self.cache / "other.pwi"
        unrelated.write_bytes(b"keep")
        index.remove(self.cache, [index.label(0)])
        self.assertEqual(list(index.inspect(self.cache)["hours"]), [later])
        self.assertEqual(list(index.verify(self.root, self.cache)["hours"]), [later])
        self.assertEqual(unrelated.read_bytes(), b"keep")
        self.assertEqual(len(list(self.cache.glob("pw-*.pwi"))), 1)

    def test_reject_linked_cache_file(self):
        append(self.path, self.rows)
        self.cache.mkdir()
        (self.cache / "unrelated").hardlink_to(self.path)
        with self.assertRaisesRegex(ValueError, "unsafe_cache"):
            self.build()
        self.assertFalse((self.cache / index.GUARD).exists())

    def test_empty_and_misplaced(self):
        append(self.path, [])
        with self.assertRaisesRegex(ValueError, "empty"):
            self.build()
        append(self.path, [dict(v=2, type="watermark", t=HOUR)])
        with self.assertRaisesRegex(ValueError, "misplaced"):
            self.build()

    def test_open_handle(self):
        append(self.path, self.rows)
        with self.path.open("rb") as source:
            with self.assertRaisesRegex(ValueError, "stale"):
                index.same_handle(source, (0, 0, 0))

    def test_source_guard(self):
        append(self.path, self.rows)
        self.build()
        key = index.identity(self.root, 0)
        with self.assertRaisesRegex(ValueError, "stale"):
            with index.verified(self.root, self.cache, 0, key, lambda: None):
                append(segment(self.root, 0), self.rows)

    def test_digest_deadline(self):
        from io import BytesIO

        from polywitness.tape.recorder import ReadDeadline

        def expire():
            raise ReadDeadline

        stream = BytesIO(bytes(3 * index.MIB))
        with self.assertRaises(ReadDeadline):
            index.digest(stream, expire)
        self.assertLessEqual(stream.tell(), index.MIB)

    def test_cached_proof(self):
        from polywitness.tape import replay

        append(self.path, self.rows)
        self.build()
        expected = self.reader.at("1", 5)
        with patch.object(replay, "reconstruct", wraps=replay.reconstruct) as scan:
            self.assertEqual(self.reader.at("1", 5), expected)
            scan.assert_not_called()
            index.remove(self.cache)
            self.assertEqual(self.reader.at("1", 5), expected)
            self.outcome("missing")
            self.assertEqual(scan.call_count, 1)

    def test_guard_identity(self):
        append(self.path, self.rows)
        self.build()
        guard = self.cache / index.GUARD
        guard.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "unsafe_cache"):
            index.remove(self.cache)

    def test_late_start_and_pause(self):
        # A restart discovered after the query suppresses the reason of
        # a completed earlier pause and reports the recording interruption.
        append(
            self.path, [*self.rows, gap(3, 13, 1, "disk_floor"), dict(v=2, t=20, type="start")]
        )
        self.build()
        self.compare([12, 13, 14, 19, 20])

    def test_checkpoint_session_conflict(self):
        append(self.path, self.rows)
        synced = next(r for r in self.rows if r["type"] == "checkpoint" and r["t"] == 2)
        append(
            segment(self.root, HOUR),
            [dict(synced, t=HOUR, book={**synced["book"], "session": "b"})],
        )
        self.build()
        self.compare([2, 3, 9, 10])

    def test_resolution_pending_retire(self):
        self.tape.frame(
            11,
            0,
            "a",
            json.dumps(dict(event_type="last_trade_price", asset_id="1", price=0.43)),
        )
        self.tape.tick(300)
        self.tape.checkpoint(310)
        for i, kind in enumerate(("resolution_unknown", "market_resolved", "retire"), 320):
            self.rows.append(
                dict(v=2, t=i, type="event", asset="1", event={"kind": kind}, session="a")
            )
        append(self.path, self.rows)
        self.build()
        self.compare([2, 10, 11, 260, 261, 262, 309, 310, 319, 320, 321, 322])

    def test_linked_recording_copy(self):
        append(self.path, self.rows)
        copy = self.root.with_name("copy")
        alias = segment(copy, 0, False)
        alias.parent.mkdir(parents=True)
        alias.hardlink_to(self.path)
        for parent in (copy, alias.parent):
            with self.subTest(parent=parent):
                with self.assertRaisesRegex(ValueError, "unsafe_cache"):
                    index.build(self.root, parent / "extra", progress=lambda _: None)
                self.assertFalse((parent / "extra").exists())

    def test_linked_year(self):
        target = self.root.with_name("year")
        target.mkdir()
        self.root.mkdir()
        year = self.root / "1970"
        if os.name == "nt":
            from _winapi import CreateJunction

            CreateJunction(str(target), str(year))
        else:
            year.symlink_to(target, target_is_directory=True)
        append(self.path, self.rows)
        with self.assertRaisesRegex(ValueError, "unsafe_cache"):
            index.build(self.root, target / "extra", progress=lambda _: None)
        self.assertFalse((target / "extra").exists())

    def test_cached_sharing_race(self):
        from polywitness.tape import recorder, replay

        append(self.path, self.rows)
        following = segment(self.root, HOUR)
        append(following, [dict(gap(2, HOUR, 1, "disconnect"), session="a")])
        self.build()
        self.assertEqual(self.reader.at("1", 5)["state"], "stale_conn")

        change_time = recorder.change_time

        def lose_dependency(path, info):
            if path == self.path and following.exists():
                following.unlink()
                raise PermissionError
            return change_time(path, info)

        with (
            patch.object(replay, "change_time", lose_dependency),
            patch.object(recorder, "change_time", lose_dependency),
        ):
            answer = self.reader.at("1", 5)
        self.assertEqual(answer.get("reason"), "invalid_recording")
        self.assertEqual(self.reader.at("1", 5)["state"], "ok")

    def test_nested_directory(self):
        from polywitness.tape import index_history

        nested = []
        for _ in range(300):
            nested = [nested]
        checkpoint = next(r for r in self.rows if r["type"] == "checkpoint" and r["t"] == 2)
        book = {**checkpoint["book"], "session": nested}
        append(self.path, [dict(v=2, t=0, type="start"), dict(checkpoint, book=book)])
        with patch.object(index_history, "MAX_ITEMS", 200):
            with self.assertRaisesRegex(ValueError, "directory too large"):
                self.build()

    def test_bounded_writes(self):
        from unittest.mock import Mock

        self.cache.mkdir()
        stream = Mock()
        stream.write.return_value = 1
        with self.assertRaisesRegex(OSError, "short"):
            index.Budget(self.cache, 0).write(stream, b"two")
        append(self.path, self.rows)
        with patch.object(index, "REF_LIMIT", 256):
            with self.assertRaisesRegex(ValueError, "publication too large"):
                self.build()

    def test_missing_directory(self):
        append(self.path, self.rows)
        self.build()
        path = next(self.cache.glob("*.ref"))
        ref = json.loads(path.read_bytes())
        good = path.read_bytes()
        path.write_bytes(index.sealed({**ref, "directory": ref["length"]}))
        with patch.object(index, "digest", wraps=index.digest) as hashed:
            with self.assertRaisesRegex(ValueError, "damaged"):
                index.verify(self.root, self.cache)
            hashed.assert_not_called()
        path.write_bytes(good)
        index.remove(self.cache)
        with self.assertRaisesRegex(ValueError, "no published"):
            index.verify(self.root, self.cache)

    def test_changed_source_while_seeking(self):
        from polywitness.tape import replay
        from polywitness.tape.index_history import Plan

        append(self.path, self.rows)
        self.build()
        original = Plan.finish
        competing = segment(self.root, 0)

        def publish(plan, history, book):
            append(competing, [*self.rows, gap(2, 15, 1, "disk_floor")])
            return original(plan, history, book)

        with patch.object(Plan, "finish", publish):
            self.assertEqual(self.reader.at("1", 3).get("reason"), "disk_floor")
        self.outcome("changed")
        self.assertEqual(replay.locate(self.root, 3)[0], competing)
