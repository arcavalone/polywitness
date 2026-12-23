import hashlib
import json
import os
import threading
from unittest.mock import patch

from polywitness.tape import analyze as analyzer
from polywitness.tape import index, recorder, repair, replay
from polywitness.tape.analyze import analyze
from polywitness.tape.recorder import HOUR, append, gap, read, segment
from polywitness.tape.replay import Replay
from polywitness.tape.ring import unavailable

from .helpers import snapshot
from .test_repair import RepairFixture, watermark


class UndamagedAnswers(RepairFixture):
    def test_regular_gaps_keep_base_anchor_and_time_rules(self):
        # These are the version 2 answers before tail repair. In particular,
        # an ordinary snapshot does not replace the checkpoint as gap anchor,
        # and an ordinary gap is evaluated by receive time, including ties.
        for reason in ("disk_floor", "recorder_overflow", "write_error"):
            for ordering in ("snapshot", "equal", "backdated"):
                with self.subTest(reason=reason, ordering=ordering):
                    self.root = self.root.parent / (reason + ordering)
                    cache = self.root.with_name(self.root.name + "i")
                    path, _, tape, rows = self.hour()
                    initial = list(rows)[:-1]  # omit the final watermark
                    rows.clear()
                    if ordering == "snapshot":
                        tape.frame(100, 0, "old", json.dumps(snapshot(hash="new")))
                        ordered = [gap(30, 80, 1, reason), *rows]
                    else:
                        tape.checkpoint(100)
                        loss = gap(30, 100 if ordering == "equal" else 80, 1, reason)
                        ordered = [loss, *rows] if ordering == "equal" else [*rows, loss]
                    path.unlink()
                    append(path, [*initial, *ordered, watermark(110)])
                    expected = (
                        tape.books["1"].view(110, None)
                        if ordering == "backdated"
                        else unavailable(110, reason)
                    )
                    self.assertEqual(Replay(self.root, index_mode="off").at("1", 110), expected)
                    if ordering == "backdated":
                        with self.assertRaises(index.SkippedHours):
                            index.build(self.root, cache, floor=0, progress=lambda _: None)
                    else:
                        index.build(self.root, cache, floor=0, progress=lambda _: None)
                    indexed = Replay(self.root, index=cache, index_mode="manual")
                    self.assertEqual(indexed.at("1", 110), expected)
                    if ordering != "backdated":
                        self.assertEqual(indexed.last_index, "used")

    def test_ordinary_write_error_marks_report_incomplete(self):
        path = segment(self.root, 0)
        append(path, [watermark(1), gap(2, 3, 1, "write_error"), watermark(4)])
        result = analyze(self.root)
        self.assertEqual((result["status"], result["reason"]), ("incomplete", "write_error"))
        self.assertEqual(result["gap_ms"], {"write_error": 1})

    def test_repair_gap_uses_only_subsequent_fresh_evidence(self):
        for evidence in ("snapshot", "checkpoint"):
            for after in (False, True):
                with self.subTest(evidence=evidence, after=after):
                    self.root = self.root.parent / (evidence + str(after))
                    path, _, tape, rows = self.hour()
                    original = list(rows)
                    rows.clear()
                    # The receive clock can be behind the repair time.
                    if evidence == "snapshot":
                        tape.frame(250, 0, "old", json.dumps(snapshot(hash="fresh")))
                    else:
                        tape.checkpoint(250)
                    loss = repair.repair_gap(200, 300)
                    ordered = [loss, *rows] if after else [*rows, loss]
                    path.unlink()
                    append(path, [*original, *ordered, watermark(350)])
                    answer = self.reader().at("1", 350)
                    self.assertEqual(answer["state"], "ok" if after else "unavailable", answer)
                    self.assertEqual(self.reader().at("1", 100)["state"], "ok")


class PendingEvidence(RepairFixture):
    def test_cache_presence_and_exact_marker_bytes(self):
        path, marker = self.pending()
        evidence = marker.read_bytes()
        held = self.root.parent / "pending"
        marker.replace(held)
        reader = self.reader()
        before = path.read_bytes()
        self.assertEqual(reader.at("1", 200)["state"], "ok")
        held.replace(marker)
        self.assertEqual(reader.at("1", 200).get("reason"), "write_error")
        # Prime an answer that remains valid with the original pending loss.
        second = marker.stat().st_mtime_ns // 1_000_000_000 * 1_000_000_000
        os.utime(marker, ns=(second, second))
        self.assertEqual(reader.at("1", 150)["state"], "ok")
        info = marker.stat()
        changed = dict(json.loads(evidence), start=100)
        marker.write_bytes(recorder.encode(changed))
        os.utime(marker, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertEqual(marker.stat().st_size, info.st_size)
        self.assertEqual(marker.stat().st_mtime_ns, info.st_mtime_ns)
        self.assertEqual(reader.at("1", 150).get("reason"), "write_error")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(analyze(self.root)["status"], "incomplete")
        marker.write_bytes(evidence)
        self.assertEqual(reader.at("1", 150)["state"], "ok")

    def test_marker_created_after_read(self):
        _, marker = self.pending()
        held = self.root.parent / "pending"
        marker.replace(held)
        real = replay.reconstruct
        reader = self.reader()
        fired = []

        def appear(*args, **kwargs):
            answer = real(*args, **kwargs)
            if not fired:
                fired.append(True)
                held.replace(marker)
            return answer

        with (
            patch.object(replay, "reconstruct", appear),
            patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
        ):
            answer = reader.at("1", 200)
        self.assertTrue(fired)
        self.assertGreaterEqual(attempts.call_count, 2)
        self.assertEqual(answer.get("reason"), "write_error")

    def test_marker_completed_or_removed_before_recheck(self):
        for action in ("completed", "removed"):
            with self.subTest(action=action):
                self.root = self.root.parent / action
                _, marker = self.pending()
                reader = self.reader()
                real = replay.reconstruct
                fired = []

                def change(*args, **kwargs):
                    answer = real(*args, **kwargs)
                    if not fired:
                        fired.append(True)
                        if action == "completed":
                            self.writer().close()
                        else:
                            marker.replace(self.root.parent / "held")
                    return answer

                with (
                    patch.object(replay, "reconstruct", change),
                    patch.object(reader, "lookup", wraps=reader.lookup) as attempts,
                ):
                    reader.at("1", 100)
                self.assertTrue(fired)
                self.assertGreaterEqual(attempts.call_count, 2)
                self.assertFalse(marker.exists())
                self.assertEqual(reader.at("1", 100)["state"], "ok")

    def test_parse_uses_captured_marker_bytes_during_edit(self):
        _, marker = self.pending()
        original = marker.read_bytes()
        changed = recorder.encode(dict(json.loads(original), start=100))
        captured = []
        parse = replay.parse_pending

        def edit(data, hour):
            captured.append(data)
            if len(captured) == 1:
                marker.write_bytes(changed)
            return parse(data, hour)

        with patch.object(replay, "parse_pending", edit):
            answer = self.reader().at("1", 150)
        self.assertEqual(captured, [original, changed])
        self.assertEqual(answer.get("reason"), "write_error")

    def test_analysis_rechecks_completed_repair(self):
        path, _, _, _ = self.hour()
        original = analyzer.read
        fired = []

        def change(target, *args, **kwargs):
            yield from original(target, *args, **kwargs)
            if target == path and not fired:
                fired.append(True)
                with path.open("ab") as stream:
                    stream.write(self.torn())
                self.writer().close()

        with patch.object(analyzer, "read", change):
            result = analyze(self.root)
        self.assertTrue(fired)
        self.assertEqual(result["status"], "incomplete")


class RepairedIndex(RepairFixture):
    def build(self):
        return index.build(self.root, self.cache, floor=0, progress=lambda _: None)

    def indexed(self):
        return Replay(self.root, index=self.cache, index_mode="manual")

    def test_pending_marker_is_an_index_source(self):
        path, marker = self.pending()
        evidence = marker.read_bytes()
        held = self.root.parent / "pending"
        marker.replace(held)
        self.build()
        old = index.identity(self.root, 0)
        reader = self.indexed()
        self.assertEqual(reader.at("1", 200)["state"], "ok")
        self.assertEqual(reader.last_index, "used")
        before = path.read_bytes()
        held.replace(marker)
        marked = index.identity(self.root, 0)
        self.assertNotEqual(old, marked)
        self.assertEqual(marked[1][4:], (evidence,))
        self.assertEqual(reader.at("1", 200).get("reason"), "write_error")
        self.assertNotEqual(reader.last_index, "used")
        with self.assertRaises(index.Bypass):
            with index.verified(self.root, self.cache, 0, old, lambda: None):
                pass
        marker.write_bytes(recorder.encode(dict(json.loads(evidence), start=100)))
        self.assertNotEqual(index.identity(self.root, 0), marked)
        self.assertEqual(reader.at("1", 150).get("reason"), "write_error")
        self.assertEqual(path.read_bytes(), before)

    def test_old_generation_cannot_serve_repaired_hour(self):
        path, _, _, _ = self.hour()
        self.build()
        reader = self.indexed()
        intact = reader.at("1", 100)
        self.assertEqual(reader.last_index, "used")
        with path.open("ab") as stream:
            stream.write(self.torn())
        with patch.object(repair, "now_ms", return_value=300):
            self.writer().close()
        self.assertEqual(reader.at("1", 100), intact)
        self.assertNotEqual(reader.last_index, "used")
        self.assertEqual(reader.at("1", 250).get("reason"), "write_error")
        self.build()
        reader = self.indexed()
        self.assertEqual(reader.at("1", 100), intact)
        self.assertEqual(reader.last_index, "used")
        self.assertEqual(reader.at("1", 250), self.reader().at("1", 250))

    def test_new_generation_scans_recovery_evidence(self):
        path, _, tape, _ = self.hour(tail=self.torn())
        with patch.object(repair, "now_ms", return_value=300):
            self.writer().close()
        tape.recorder.clear()
        tape.frame(350, 0, "old", json.dumps(snapshot(hash="fresh")))
        tape.tick(400)
        append(path, tape.recorder)
        self.build()
        expected = self.reader().at("1", 375)
        self.assertEqual(expected.get("hash"), "fresh")
        reader = self.indexed()
        self.assertEqual(reader.at("1", 375), expected)
        self.assertEqual(reader.last_index, "repair_gap")

    def test_pending_prefix_cannot_be_indexed(self):
        path, marker = self.pending()
        before = path.read_bytes()
        reason = None
        try:
            index.build_automatic(self.root, self.cache, 0, 0, self.fail)
        except recorder.DECODE_ERRORS as exc:
            reason = str(exc)
        self.assertEqual(reason, "repair_pending")
        self.assertFalse(list(self.cache.glob("*.ref")))
        self.assertTrue(marker.exists())
        self.assertEqual(path.read_bytes(), before)

    def test_marker_appearing_during_build_prevents_publication(self):
        _, marker = self.pending()
        held = self.root.parent / "pending"
        marker.replace(held)
        original = index.compile_hour

        def compile_and_mark(*args, **kwargs):
            data = original(*args, **kwargs)
            held.replace(marker)
            return data

        reason = None
        with patch.object(index, "compile_hour", compile_and_mark):
            try:
                index.build_automatic(self.root, self.cache, 0, 0, self.fail)
            except recorder.DECODE_ERRORS as exc:
                reason = str(exc)
        self.assertEqual(reason, "source changed during build")
        self.assertFalse(list(self.cache.glob("*.ref")))

    def test_marker_completed_or_removed_after_initial_build_read(self):
        for action in ("completed", "removed"):
            with self.subTest(action=action):
                self.root = self.root.parent / action
                self.cache = self.root.with_name(action + "i")
                _, marker = self.pending()
                original = index.generate

                def finish(*args, **kwargs):
                    if action == "completed":
                        self.writer().close()
                    else:
                        marker.replace(self.root.parent / "held")
                    return original(*args, **kwargs)

                reason = None
                with patch.object(index, "generate", finish):
                    try:
                        index.build_automatic(self.root, self.cache, 0, 0, self.fail)
                    except recorder.DECODE_ERRORS as exc:
                        reason = str(exc)
                self.assertEqual(reason, "repair_pending")
                self.assertFalse(list(self.cache.glob("*.ref")))
                self.assertFalse(marker.exists())
                index.build_automatic(self.root, self.cache, 0, 0, self.fail)
                self.assertTrue(list(self.cache.glob("*.ref")))

    def test_auto_indexes_startup_repair_only_after_sealing(self):
        path, _, _, _ = self.hour(tail=self.torn())
        self.cfg.update(replay_index_mode="auto", replay_index=str(self.cache))
        with patch.object(repair, "now_ms", return_value=300):
            writer = self.writer()
        self.assertTrue(repair.is_repair_gap(list(read(path))[-1]))
        self.assertFalse(path.with_name(repair.PENDING).exists())
        flushed, recorded = threading.Event(), threading.Event()
        flush = writer._flush_batch
        report = writer.auto_index._record

        def finished(batch):
            flush(batch)
            flushed.set()

        def built(hour, reason):
            report(hour, reason)
            recorded.set()

        with (
            patch.object(writer, "_flush_batch", finished),
            patch.object(writer.auto_index, "_record", built),
            patch.object(writer.auto_index, "submit", wraps=writer.auto_index.submit) as submit,
        ):
            writer.start(started_ms=0)
            try:
                # No ordinary append to the repaired hour in this run.
                writer.put(watermark(HOUR))
                self.assertTrue(flushed.wait(30), "writer did not drain the boundary")
                submit.assert_called_once_with(0)
                self.assertTrue(recorded.wait(60), "automatic build did not finish")
                self.assertEqual(writer.auto_index.status()["built"], 1)
            finally:
                writer.stop()
        ref = index.publication(self.cache, 0)
        self.assertEqual(ref["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(index.verify(self.root, self.cache)["hours"].keys(), {index.label(0)})
