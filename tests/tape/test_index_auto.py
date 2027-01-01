import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from polywitness.config import load
from polywitness.paths import replay_cache
from polywitness.tape import auto_index, index, recorder
from polywitness.tape.api import API
from polywitness.tape.core import Tape
from polywitness.tape.recorder import FORMAT_VERSION, HOUR, Recorder, append, archive_old, read
from polywitness.tape.replay import Replay
from tests import FLAGS
from tests.tape.helpers import Capture, Clock, snapshot

START = 2 * HOUR


def watermark(t):
    return dict(v=FORMAT_VERSION, t=t, type="watermark")


def wait_for(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= deadline:
            raise AssertionError("condition did not become true")
        time.sleep(0.01)


def wait_for_builder(condition, timeout=5, *, launches=1):
    """Allow for scheduling a new BELOW_NORMAL_PRIORITY_CLASS interpreter on Windows."""
    if os.name != "nt":
        return wait_for(condition, timeout)
    # Match the repair/replay integration test's allowance for a background build.
    # Only startup-dependent observations use this. After readiness the original
    # stop, flush and replay deadlines still apply.
    started = time.monotonic()
    wait_for(condition, timeout=60 * launches)
    elapsed = time.monotonic() - started
    if elapsed > timeout:
        warnings.warn(
            f"Slow background builder startup or build ({elapsed:.1f}s)", stacklevel=2
        )


class IndexFixture(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(tmp) / "recording"
        self.enterContext(patch.dict(os.environ, POLYWITNESS_HOME=tmp))
        self.cache = replay_cache(self.root)
        self.settings = load(env={})["tape"]
        self.settings.update(disk_floor_bytes=0, disk_resume_margin_bytes=0)

    def write_book(self, hour):
        path = recorder.segment(self.root, hour)
        rows = Capture()
        tape = Tape(self.settings, rows)
        tape.up(hour, 0, "a", ["1"])
        tape.frame(hour + 1, 0, "a", json.dumps(snapshot()))
        tape.checkpoint(hour + 2)
        append(path, rows)
        return path

    def writer(self, started=START):
        writer = Recorder(self.root, self.settings, free=lambda _: 10**20)
        self.addCleanup(writer.stop)
        writer.start(started_ms=started)
        return writer


class AutomaticIndex(IndexFixture):
    def test_recorder_accepts_existing_settings_mappings(self):
        settings = dict(disk_floor_bytes=0, disk_resume_margin_bytes=0)
        try:
            writer = Recorder(self.root, settings)
        except KeyError as exc:
            self.fail(f"recorder required a new key from an existing caller: {exc}")
        self.addCleanup(writer.stop)
        self.assertEqual(writer.auto_index.cache, self.cache)
        writer.close()

    def test_watermark_drains_both_queues(self):
        writer = self.writer()
        boundary = START + HOUR
        end = boundary - 1
        clock = Clock(end)
        tape = Tape(self.settings, writer, clock)
        tape.start()
        self.addCleanup(tape.stop)
        tape_waiting = threading.Event()
        writer_waiting = threading.Event()
        release_tape = threading.Event()
        release_writer = threading.Event()
        offered = []
        flush_append = writer._append

        def tape_work(t):
            tape_waiting.set()
            release_tape.wait(5)
            tape.write(t, "watermark")

        def blocked_append(path, rows, *, start=False):
            if rows[-1]["t"] == end:
                writer_waiting.set()
                release_writer.wait(5)
            flush_append(path, rows, start=start)

        def capture(hour):
            path = recorder.segment(self.root, hour)
            offered.append((hour, [row["t"] for row in read(path)] if path.exists() else []))

        with (
            patch.object(writer.auto_index, "submit", side_effect=capture),
            patch.object(writer, "_append", side_effect=blocked_append),
        ):
            try:
                old = tape.submit(tape_work)
                self.assertTrue(tape_waiting.wait(5))
                clock.step(1)
                new = tape.submit(tape.tick)
                # An overflow producer can write a new-hour gap before the
                # tape worker applies the last old-hour frame.
                writer.put(recorder.gap(end, boundary, 1, "reader_overflow"))
                wait_for(lambda: recorder.segment(self.root, boundary).exists())
                self.assertEqual(offered, [])
                release_tape.set()
                old.result(5)
                new.result(5)
                self.assertTrue(writer_waiting.wait(5))
                self.assertEqual(offered, [])
                release_writer.set()
                wait_for(lambda: len(offered) != 0)
                self.assertEqual(offered, [(START, [end])])
            finally:
                release_tape.set()
                release_writer.set()

    def test_only_this_run_and_no_retry(self):
        self.write_book(0)
        self.write_book(START - HOUR)
        writer = self.writer()
        later = START + HOUR
        with (
            self.assertLogs("polywitness", "WARNING") as logs,
            patch.object(
                auto_index, "launch", side_effect=OSError("synthetic launch failure")
            ) as launch,
        ):
            # Even a delayed old write belongs to an hour closed before this run.
            writer.put(watermark(START - 1))
            writer.put(watermark(START + 10))
            writer.put(watermark(later))
            wait_for(lambda: writer.auto_index.status()["skipped"] >= 1)
            writer.put(watermark(later + 1))
            writer.put(watermark(later + HOUR))
            wait_for(
                lambda: writer.auto_index.status()["skipped"] >= 2 and len(logs.records) >= 2
            )
            self.assertEqual([call.args[2] for call in launch.call_args_list], [START, later])
            health = API(Tape(self.settings, writer), Replay(self.root, writer=writer)).get(
                "health", {}
            )["replay_index"]
            self.assertEqual(health["mode"], "auto")
            self.assertEqual(
                health["last_build"],
                dict(
                    hour=index.label(later), result="skipped", reason="synthetic launch failure"
                ),
            )
            self.assertEqual((health["built"], health["skipped"], health["evicted"]), (0, 2, 0))
            self.assertEqual(len(logs.records), 2)

    def test_pending_start_can_still_write_to_the_old_hour(self):
        path = self.write_book(START)
        boundary = START + HOUR
        writer = self.writer()
        permit = threading.Event()
        real_append = recorder.append
        offered = []

        def blocked(path, rows, known=None, *, start=False):
            if start and not permit.is_set():
                raise OSError("synthetic start refusal")
            return real_append(path, rows, known, start=start)

        def capture(hour):
            offered.append((hour, [row["type"] for row in read(path)][-1]))

        with (
            self.assertLogs("polywitness", "WARNING"),
            patch.object(recorder, "append", side_effect=blocked),
            patch.object(writer.auto_index, "submit", side_effect=capture),
        ):
            writer.put(dict(watermark(START + 3), type="start"))
            writer.put(watermark(boundary))
            wait_for(lambda: writer._index_fence == boundary)
            self.assertEqual(offered, [])
            permit.set()
            writer.put(watermark(boundary + 1))
            wait_for(lambda: len(offered) != 0)
            self.assertEqual(offered, [(START, "start")])
            self.assertEqual([row["type"] for row in read(path)][-1], "start")

    def test_failed_start_hour_is_not_offered(self):
        path = self.write_book(START)
        original = path.read_bytes()
        writer = self.writer()
        real_append = recorder.append
        later = START + HOUR

        def refuse(target, rows, known=None, *, start=False):
            if target == path:
                raise OSError("synthetic start hour failure")
            return real_append(target, rows, known, start=start)

        with (
            self.assertLogs("polywitness", "WARNING"),
            patch.object(recorder, "append", side_effect=refuse),
            patch.object(writer.auto_index, "submit") as submit,
        ):
            writer.put(dict(watermark(START + 3), type="start"))
            writer.put(watermark(later))
            wait_for(lambda: writer.pending_start is None)
            writer.put(watermark(later + HOUR))
            wait_for(lambda: submit.call_count != 0)
        self.assertEqual([call.args[0] for call in submit.call_args_list], [later])
        self.assertEqual(
            [row["type"] for row in read(recorder.segment(self.root, later))][0], "start"
        )
        self.assertEqual(path.read_bytes(), original)

    def test_manual_and_off_do_not_start_a_builder(self):
        for mode in ("manual", "off"):
            with self.subTest(mode=mode), patch.object(auto_index.AutoIndex, "start") as start:
                self.settings["replay_index_mode"] = mode
                writer = self.writer()
                writer.put(watermark(START))
                writer.put(watermark(START + HOUR))
                wait_for(lambda: recorder.segment(self.root, START + HOUR).exists())
                writer.stop()
                self.assertIsNone(writer.auto_index)
                start.assert_not_called()
                self.assertFalse(self.cache.exists())

    def test_real_clock_refuses_an_open_hour(self):
        hour = time.time_ns() // 1_000_000 // HOUR * HOUR
        self.write_book(hour)
        with self.assertRaisesRegex(ValueError, "only closed UTC hours"):
            index.build_automatic(self.root, self.cache, hour, 0, self.fail)
        self.assertFalse(self.cache.exists())

    def test_auto_refuses_cache_inside_recording(self):
        path = self.write_book(START)
        before = path.read_bytes()
        inside = self.root / "cache"
        with self.assertRaisesRegex(ValueError, "unsafe_cache"):
            index.build_automatic(self.root, inside, START, 0, self.fail)
        self.assertFalse(inside.exists())
        self.assertEqual(path.read_bytes(), before)

    def test_growing_following_hour_and_archival(self):
        path = self.write_book(START)
        following = recorder.segment(self.root, START + HOUR)
        compile_hour = index.compile_hour

        def growing_hour(*args):
            directory = compile_hour(*args)
            append(following, [watermark(START + HOUR)])
            return directory

        digest = path.read_bytes()
        with patch.object(index, "compile_hour", side_effect=growing_hour):
            try:
                index.build_automatic(self.root, self.cache, START, 0, self.fail)
            except (ValueError, OSError) as exc:
                self.fail(f"sealed source was rejected: {exc}")
        self.assertEqual(path.read_bytes(), digest)
        # Once both dependencies have an index, they can be used together.
        index.build_automatic(self.root, self.cache, START + HOUR, 0, self.fail)
        for mode in ("auto", "manual"):
            reader = Replay(self.root, index_mode=mode)
            self.assertEqual(reader.at("1", START + 2)["state"], "ok")
            self.assertEqual(reader.last_index, "used")
        publications = index.inspect(self.cache)
        (moved,) = archive_old(self.root, START + (14 * 24 + 1) * HOUR)
        self.assertEqual(moved.read_bytes(), digest)
        self.assertEqual(reader.at("1", START + 2)["state"], "ok")
        self.assertEqual(reader.last_index, "stale")
        with self.assertRaisesRegex(ValueError, "missing or moved"):
            index.build_automatic(self.root, self.cache, START, 0, self.fail)
        self.assertEqual(index.inspect(self.cache), publications)
        index.build(
            self.root, self.cache, [index.label(START)], floor=0, progress=lambda _: None
        )
        reader = Replay(self.root, index_mode="manual")
        self.assertEqual(reader.at("1", START + 2)["state"], "ok")
        self.assertEqual(reader.last_index, "used")

    def test_neighbor_removed_before_publication(self):
        self.write_book(START)
        following = recorder.segment(self.root, START + HOUR)
        append(following, [watermark(START + HOUR)])
        compile_hour = index.compile_hour

        def removed_hour(*args):
            directory = compile_hour(*args)
            following.unlink()
            return directory

        with patch.object(index, "compile_hour", side_effect=removed_hour):
            try:
                index.build_automatic(self.root, self.cache, START, 0, self.fail)
            except ValueError as exc:
                self.fail(f"sealed source was rejected: {exc}")
        self.assertFalse(following.exists())
        self.assertEqual(
            list(index.verify(self.root, self.cache)["hours"]), [index.label(START)]
        )

    def test_disk_and_lock_are_counted_and_recording_continues(self):
        self.settings["disk_resume_margin_bytes"] = 10**18
        writer = self.writer()
        later = START + HOUR
        with self.assertLogs("polywitness", "WARNING") as logs:
            writer.put(watermark(START))
            writer.put(watermark(later))
            wait_for_builder(lambda: writer.auto_index.status()["skipped"] == 1)
            self.assertIn(
                "free-space reserve", writer.auto_index.status()["last_build"]["reason"]
            )
            self.assertFalse(self.cache.exists())
            writer.auto_index.floor = 0
            # A finished hour gets one build. It waits for a busy cache.
            with index.writer(self.cache, create=True):
                writer.put(watermark(later + HOUR))
                wait_for(lambda: writer.auto_index.process is not None)
                self.assertEqual(writer.auto_index.status()["built"], 0)
            writer.put(watermark(later + 2 * HOUR))
            wait_for_builder(lambda: writer.auto_index.status()["built"] == 2, launches=2)
            self.assertIsNone(writer.error)
            self.assertIsNone(writer.overflow)
            self.assertEqual(
                list(index.inspect(self.cache)["hours"]),
                [index.label(later), index.label(later + HOUR)],
            )
            self.assertEqual(len(logs.records), 1)

    def test_removed_hour_stays_removed(self):
        writer = self.writer()
        writer.put(watermark(START))
        writer.put(watermark(START + HOUR))
        wait_for_builder(lambda: writer.auto_index.status()["built"] == 1)
        index.remove(self.cache, [index.label(START)])
        writer.put(watermark(START + HOUR + 1))
        writer.put(watermark(START + 2 * HOUR))
        wait_for_builder(lambda: writer.auto_index.status()["built"] >= 2)
        self.assertEqual(list(index.inspect(self.cache)["hours"]), [index.label(START + HOUR)])

    def test_recorder_joins_its_builder_at_shutdown(self):
        writer = Recorder(self.root, self.settings)
        writer.start()
        self.addCleanup(writer.auto_index.stop)
        writer.stop()
        self.assertFalse(writer.auto_index.thread.is_alive())


class Eviction(IndexFixture):
    def test_unpublished_and_foreign_artifact_ownership(self):
        for hour in (START, START + HOUR):
            self.write_book(hour)
            index.build_automatic(self.root, self.cache, hour, 0, self.fail)
        old_ref = self.cache / f"pw-{index.label(START)}.ref"
        old = json.loads(old_ref.read_bytes())
        original = self.cache / (old["generation"] + ".pwi")
        interrupted_ref = self.cache / f"pw-{index.label(START + HOUR)}.ref"
        orphan = self.cache / (json.loads(interrupted_ref.read_bytes())["generation"] + ".pwi")
        interrupted_ref.unlink()
        prefix = f"pw-{index.label(0)}"
        report = self.cache / (prefix + "-" + "a" * 32 + ".pwi")
        data = b'{"summary":"synthetic report"}\n'
        report.write_bytes(data)
        checksum = hashlib.sha256(data).hexdigest()
        report_ref = self.cache / (prefix + ".ref")
        report_ref.write_bytes(
            recorder.encode(
                dict(
                    old,
                    hour=0,
                    generation=report.stem,
                    length=len(data),
                    directory=0,
                    digest=checksum,
                    directory_digest=checksum,
                )
            )
        )
        evicted = Mock()
        budget = index.AutomaticBudget(self.cache, 0, evicted)
        needed = original.stat().st_size + old_ref.stat().st_size + 1
        with patch.object(index, "LIMIT", budget.used):
            try:
                budget.require(needed)
            except index.BudgetExceeded as exc:
                self.fail(f"owned cache files were skipped: {exc}")
        self.assertEqual(
            [call.args[0] for call in evicted.call_args_list], [START, START + HOUR]
        )
        self.assertFalse(original.exists())
        self.assertFalse(orphan.exists())
        self.assertEqual(report.read_bytes(), data)
        self.assertTrue(report_ref.exists())

    def test_oldest_owned_hours_only(self):
        recordings = [self.write_book(h * HOUR) for h in range(4)]
        original = {p: p.read_bytes() for p in recordings}
        for hour in (HOUR, 2 * HOUR):
            index.build_automatic(self.root, self.cache, hour, 0, self.fail)
        oldest = index.label(HOUR)
        before = index.inspect(self.cache)
        foreign = [
            self.cache / "report.md",
            self.cache / f"pw-{index.label(0)}-{'a' * 32}.pwi",
            self.cache / f"pw-{oldest}-{'b' * 32}.tmp",
        ]
        for path in foreign:
            path.write_bytes(b"Synthetic report")
        evicted = Mock()
        limit = sum(index.inventory(self.cache).values()) + 64
        with patch.object(index, "LIMIT", limit):
            with self.assertRaisesRegex(index.BudgetExceeded, "cache limit"):
                index.build(self.root, self.cache, [index.label(3 * HOUR)], floor=0)
            self.assertEqual(list(index.inspect(self.cache)["hours"]), list(before["hours"]))
            index.build_automatic(self.root, self.cache, 3 * HOUR, 0, evicted)
            after = index.inspect(self.cache)
        evicted.assert_called_once_with(HOUR)
        self.assertEqual(list(after["hours"]), [index.label(2 * HOUR), index.label(3 * HOUR)])
        self.assertLessEqual(after["bytes"], limit)
        self.assertEqual({p: p.read_bytes() for p in recordings}, original)
        for path in foreign:
            self.assertTrue(path.exists())
            self.assertEqual(path.read_bytes(), b"Synthetic report")

    def test_unconvertible_hour_name_is_kept(self):
        self.write_book(START)
        odd = self.cache / "pw-0001-01-01T00.ref"
        original = index.parse
        for error in (OSError, OverflowError, ValueError):
            with self.subTest(error=error.__name__):

                def convert(text):
                    if text == "0001-01-01T00":
                        raise error("synthetic date conversion failure")
                    return original(text)

                index.build_automatic(self.root, self.cache, START, 0, self.fail)
                odd.write_bytes(b"Synthetic report")
                evicted = Mock()
                with patch.object(index, "parse", side_effect=convert):
                    budget = index.AutomaticBudget(self.cache, 0, evicted)
                    self.assertEqual(budget.used, sum(index.inventory(self.cache).values()))
                    with patch.object(index, "LIMIT", budget.used):
                        try:
                            budget.require(1)
                        except (OSError, OverflowError, ValueError) as exc:
                            self.fail(f"eviction stopped at an odd name: {exc!r}")
                evicted.assert_called_once_with(START)
                self.assertEqual(odd.read_bytes(), b"Synthetic report")
                self.assertEqual(list(self.cache.glob("*.pwi")), [])

    def test_reserve_cannot_spend_evictions(self):
        self.write_book(START)
        self.write_book(START + HOUR)
        index.build_automatic(self.root, self.cache, START, 0, self.fail)
        before = index.inspect(self.cache)
        evicted = Mock()
        with (
            patch.object(index, "disk_usage", return_value=SimpleNamespace(free=100)),
            patch.object(index, "LIMIT", before["bytes"] + 1),
        ):
            with self.assertRaisesRegex(index.BudgetExceeded, "free-space reserve"):
                index.build_automatic(self.root, self.cache, START + HOUR, 90, evicted)
        self.assertEqual(index.inspect(self.cache), before)
        evicted.assert_not_called()
        budget = index.AutomaticBudget(self.cache, 90, evicted)
        with (
            patch.object(
                index,
                "disk_usage",
                side_effect=lambda _: SimpleNamespace(free=4196 if budget.reclaimed else 100),
            ),
            patch.object(index, "LIMIT", before["bytes"] + 1),
        ):
            budget.require(10)
            evicted.assert_called_once_with(START)
            with self.assertRaisesRegex(index.BudgetExceeded, "free-space reserve"):
                budget.require(11)

    def test_foreign_publication_before_build(self):
        self.write_book(START)
        destination = self.cache / f"pw-{index.label(START)}.ref"
        reason = destination.name + " exists and is not a replay index publication"
        for guarded in (False, True):
            with self.subTest(guarded=guarded):
                self.cache.mkdir(parents=True, exist_ok=True)
                if guarded:
                    with index.writer(self.cache, create=True):
                        pass
                destination.write_bytes(b"Synthetic report")
                before = sorted(p.name for p in self.cache.iterdir())
                with (
                    patch.object(index, "compile_hour", wraps=index.compile_hour) as built,
                    self.assertRaises(ValueError) as caught,
                ):
                    index.build_automatic(self.root, self.cache, START, 0, self.fail)
                self.assertEqual(index.skip_reason(caught.exception), reason)
                self.assertEqual(destination.read_bytes(), b"Synthetic report")
                self.assertEqual(sorted(p.name for p in self.cache.iterdir()), before)
                built.assert_not_called()
        # A publication of this program is still replaced.
        destination.unlink()
        index.build_automatic(self.root, self.cache, START, 0, self.fail)
        first = index.publication(self.cache, START)["generation"]
        index.build_automatic(self.root, self.cache, START, 0, self.fail)
        self.assertNotEqual(index.publication(self.cache, START)["generation"], first)
        self.assertEqual(len(list(self.cache.glob("*.ref"))), 1)

    def test_foreign_publication_during_build(self):
        self.write_book(START)
        destination = self.cache / f"pw-{index.label(START)}.ref"
        original = index.compile_hour

        def arrive(*args):
            destination.write_bytes(b"Synthetic report")
            return original(*args)

        for guarded in (False, True):
            with self.subTest(guarded=guarded):
                destination.unlink(missing_ok=True)
                if guarded:
                    index.build_automatic(self.root, self.cache, START, 0, self.fail)
                with (
                    patch.object(index, "compile_hour", side_effect=arrive),
                    self.assertRaisesRegex(ValueError, "is not a replay index publication"),
                ):
                    index.build_automatic(self.root, self.cache, START, 0, self.fail)
                self.assertEqual(destination.read_bytes(), b"Synthetic report")
                self.assertEqual(list(self.cache.glob("*.tmp")), [])
                self.assertEqual(len(list(self.cache.glob("*.pwi"))), int(guarded))

    def test_disk_preflight_before_creating_cache(self):
        self.write_book(START)
        with patch.object(index, "disk_usage", return_value=SimpleNamespace(free=4096)):
            with self.assertRaisesRegex(index.BudgetExceeded, "free-space reserve"):
                index.build_automatic(self.root, self.cache, START, 0, self.fail)
        self.assertFalse(self.cache.exists())

    def test_replaced_publication_cannot_delete_the_replacement(self):
        self.write_book(START)
        self.write_book(START + HOUR)
        index.build_automatic(self.root, self.cache, START, 0, self.fail)
        existing = index.inventory(self.cache)
        ref = self.cache / f"pw-{index.label(START)}.ref"
        original = index.publication

        def replaced(*args, **kwargs):
            value = original(*args, **kwargs)
            ref.unlink()
            ref.write_bytes(b"Synthetic report")
            return value

        budget = index.AutomaticBudget(self.cache, 0, Mock())
        with (
            patch.object(index, "LIMIT", sum(existing.values())),
            patch.object(index, "publication", side_effect=replaced),
        ):
            with self.assertRaisesRegex(ValueError, "cache changed during eviction"):
                budget.require(32)
        self.assertTrue(ref.exists())
        self.assertEqual(ref.read_bytes(), b"Synthetic report")


CHILD = """
import ctypes
import json
import os
import sys
import time
from pathlib import Path
from polywitness.tape import auto_index

def block(*args):
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.GetPriorityClass.argtypes = (ctypes.c_void_p,)
        priority = kernel.GetPriorityClass(kernel.GetCurrentProcess())
        console = bool(kernel.GetConsoleWindow())
    else:
        priority = os.getpriority(os.PRIO_PROCESS, 0)
        console = False
    Path(sys.argv[1]).write_text(json.dumps([priority, console]))
    print(json.dumps(["evicted", 0]), flush=True)
    time.sleep(30)

auto_index.build_automatic = block
auto_index.child(*sys.argv[2:])
"""


class BuilderProcess(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.builder = auto_index.AutoIndex(root / "recording", root / "cache", 0)
        self.ready = root / "ready.json"
        self.processes = []
        self.second_launch = threading.Event()
        popen = subprocess.Popen

        def redirect(args, **kwargs):
            process = popen(
                [args[0], "-c", CHILD, str(self.ready), *args[3:]],
                **kwargs,
            )
            self.processes.append(process)
            if len(self.processes) == 2:
                self.second_launch.set()
            return process

        self.redirect = self.enterContext(
            patch.object(subprocess, "Popen", side_effect=redirect)
        )
        self.addCleanup(self.finish_processes)

    def finish_processes(self):
        for process in self.processes:
            if process.poll() is None:
                process.kill()
            process.wait(5)
            process.stdin.close()
            process.stdout.close()

    def test_priority_and_external_stop_after_ready(self):
        self.builder.start()
        self.addCleanup(self.builder.stop)
        self.builder.submit(START)
        with self.assertLogs("polywitness", "WARNING") as logs:
            wait_for_builder(lambda: self.ready.exists() and self.ready.stat().st_size > 0)
            priority, console = json.loads(self.ready.read_text())
            self.assertFalse(console)
            if os.name == "nt":
                self.assertEqual(priority, subprocess.BELOW_NORMAL_PRIORITY_CLASS)
                self.assertTrue(self.redirect.call_args.kwargs["creationflags"] & FLAGS)
            else:
                self.assertGreaterEqual(priority, 10)
            wait_for(lambda: self.builder.status()["evicted"] == 1)
            replay = Replay(self.builder.root, writer=SimpleNamespace(auto_index=self.builder))
            self.assertEqual(replay.health()["replay_index"]["evicted"], 1)
            self.builder.submit(START + HOUR)
            self.assertFalse(self.second_launch.wait(0.2))
            self.processes[0].kill()
            wait_for(lambda: self.builder.status()["skipped"] == 1 and bool(logs.records))
            self.assertIn("builder stopped", logs.records[0].getMessage())
            wait_for(lambda: len(self.processes) == 2)
            self.builder.stop()
            self.assertIsNotNone(self.processes[1].poll())
            self.assertEqual(self.builder.status()["skipped"], 2)

    def test_launch_passes_hidden_priority_flags(self):
        with (
            patch.object(auto_index, "FLAGS", 1234),
            patch.object(subprocess, "Popen") as popen,
        ):
            auto_index.launch(self.builder.root, self.builder.cache, START, 0)
        self.assertEqual(popen.call_args.kwargs["creationflags"], 1234)

    def test_child_lowers_posix_priority_and_watches_recorder(self):
        with (
            patch.object(os, "name", "posix"),
            patch.object(os, "nice", create=True) as nice,
            patch.object(threading, "Thread") as thread,
            patch.object(
                auto_index,
                "build_automatic",
                side_effect=lambda *_: nice.assert_called_once_with(10),
            ),
            patch("builtins.print") as output,
        ):
            auto_index.child("recording", "cache", str(START), "0")
        output.assert_called_once_with(json.dumps(["result", None]), flush=True)
        thread.assert_called_once_with(target=auto_index.watch_parent, daemon=True)
        thread.return_value.start.assert_called_once()

    def test_parent_pipe_ends_running_child(self):
        process = auto_index.launch(self.builder.root, self.builder.cache, START, 0)
        wait_for_builder(lambda: self.ready.exists())
        self.assertIsNone(process.poll())
        process.stdin.close()
        wait_for(lambda: process.poll() is not None)
        self.assertEqual(process.returncode, 1)

    def test_recorder_keeps_flushing_during_a_build(self):
        settings = load(env={})["tape"]
        settings.update(replay_index=str(self.builder.cache), disk_floor_bytes=0)
        writer = Recorder(self.builder.root, settings, free=lambda _: 10**20)
        subprocess_running = False
        writer.start(started_ms=START)
        try:
            writer.put(watermark(START))
            writer.put(watermark(START + HOUR))
            wait_for_builder(lambda: self.ready.exists())
            path = recorder.segment(self.builder.root, START + HOUR)
            before = path.stat().st_size
            new = watermark(START + HOUR + 1)
            writer.put(new)
            wait_for(lambda: path.stat().st_size > before)
            self.assertIn(new, list(read(path)))
            subprocess_running = self.processes[0].poll() is None
        finally:
            if not subprocess_running:
                self.finish_processes()
            writer.stop()
        self.assertTrue(subprocess_running)
        self.assertIsNotNone(self.processes[0].poll())

    def test_stop_while_child_is_being_created(self):
        launch = auto_index.launch
        launched = threading.Event()
        release = threading.Event()
        stopped = threading.Event()

        def gated(*args):
            process = launch(*args)
            launched.set()
            release.wait(5)
            return process

        def stop():
            self.builder.stop()
            stopped.set()

        with patch.object(auto_index, "launch", side_effect=gated):
            self.builder.start()
            self.builder.submit(START)
            stopper = threading.Thread(target=stop, daemon=True)
            try:
                self.assertTrue(launched.wait(5))
                stopper.start()
                self.assertTrue(self.builder.stopping.wait(5))
                release.set()
                self.assertTrue(stopped.wait(3), "a child launched during shutdown survived")
                self.assertIsNotNone(self.processes[0].poll())
            finally:
                release.set()
                self.finish_processes()
                if stopper.ident is not None:
                    stopper.join(5)
