"""No enrolled device, public requests, or configuration changes."""

import gzip
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from polywitness.config import load
from polywitness.demo.generate import recording, wallet
from polywitness.http import Offline, Response, read_metered
from polywitness.tape import index
from polywitness.tape.core import Tape
from polywitness.tape.recorder import HOUR, encode, segment
from polywitness.web.collect import Job, LimitReached, PhoneBudget, Reader
from polywitness.web.paired import RecordingView
from polywitness.web.server import PHONE_PATHS, Dashboard
from tests import test_connect
from tests.tape.helpers import Capture, snapshot
from tests.wallet.fakev2 import ADDRESS


class TestProcess(unittest.TestCase):
    def test_abrupt_exit(self):
        from polywitness.wallet.collector import directory
        from polywitness.web.collect import saved_state
        from tests.test_collect import venue

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        program = """
import os, sys, time
from unittest.mock import patch
from pathlib import Path
from polywitness.web.server import Dashboard
from polywitness.web.collect import PhoneBudget
from tests.test_collect import venue, ADDRESS
fake = venue()
class Wire:
    def request(self, url, body, timeout, *, limit, charge):
        if fake.counts["activity"] == 1:
            os._exit(57)
        return fake.request(url, body, timeout)
root = Path(sys.argv[1])
worker = Dashboard(root, root / "child").allow_collection(2, 1000, Wire())
with patch("polywitness.http.TokenBucket.wait"):
    worker.start(ADDRESS, "new", budget=PhoneBudget(time.monotonic() + 900))
    worker.thread.join()
"""
        child = subprocess.run([sys.executable, "-c", program, str(root)], timeout=30)
        self.assertEqual(child.returncode, 57)
        folder = directory(root, ADDRESS)
        self.assertEqual(saved_state(folder), "resume")
        fake = venue()
        wire = Mock()
        wire.request.side_effect = lambda url, body, timeout, **kw: fake.request(
            url, body, timeout
        )
        worker = Dashboard(root, root / "parent").allow_collection(2, 1000, wire)
        with patch("polywitness.http.TokenBucket.wait"):
            worker.start(ADDRESS, "resume", budget=PhoneBudget(time.monotonic() + 900))
            worker.thread.join(10)
        self.assertEqual(worker.job.state, "complete")


def signature(root):
    result = {}
    for path in root.rglob("*"):
        if path.is_file():
            with path.open("rb") as f:
                result[path] = (
                    path.stat().st_mtime_ns,
                    hashlib.file_digest(f, "sha256").digest(),
                )
    return result


class ProtectedWallet(unittest.TestCase):
    def test_refusal_preserves_files(self):
        from polywitness.wallet.collector import ComputerOnly, collect, directory, file_for
        from polywitness.wallet.lock import exclusive

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        address = wallet(root)
        folder = directory(root, address)
        # An existing wallet has a stable writer guard, independent of its contents.
        with exclusive(folder):
            pass
        client = Mock()
        for damaged in (False, True):
            if damaged:
                file_for(folder, "meta").write_bytes(b"broken")
            before = signature(folder)
            with self.assertRaises(ComputerOnly):
                collect(root, address, client, incomplete_only=True)
            self.assertEqual(signature(folder), before)
            self.assertFalse(client.mock_calls)


class Replay(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cache = self.root / "index"
        self.settings = dict(replay_index=str(self.cache), replay_index_mode="auto")
        self.tape = self.root / "tape"
        self.enterContext(
            patch.object(index, "disk_usage", return_value=SimpleNamespace(free=10**10))
        )

    def test_read_only(self):
        recording(self.tape)
        with patch("polywitness.web.paired.time.sleep") as wait:
            with self.assertRaises((ValueError, OSError)):
                RecordingView(self.tape, self.settings)
            self.assertFalse(self.cache.exists())
            index.build(self.tape, self.cache, progress=lambda message: None)
            before = signature(self.root)
            view = RecordingView(self.tape, self.settings)
            self.assertEqual(view.source.replay.index_mode, "manual")
            wait.assert_called_with(5)
            self.assertEqual(view.read({})["last"], 10000)
            self.assertEqual(view.read(dict(asset="1", t="200"))["state"], "ok")
            self.assertNotEqual(view.read(dict(asset="1", t="4000"))["state"], "ok")
            for params in [
                dict(asset="1", t="1.5"),
                dict(asset="../", t="200"),
                dict(asset="1", t="999999"),
            ]:
                with self.assertRaises(ValueError):
                    view.read(params)
            self.assertEqual(signature(self.root), before)
            with segment(self.tape, 0).open("ab") as f:
                f.write(b" ")
            from polywitness.web.paired import Changed

            with self.assertRaises(Changed):
                view.read({})

    @unittest.skipUnless(os.getenv("POLYWITNESS_TEST_DAY"), "large offline fixture")
    def test_day(self):
        for n in range(24):
            start = n * HOUR
            rows = Capture()
            tape = Tape(load(env={})["tape"], rows)
            tape.up(start, 1, "a", ["1"])
            tape.frame(start + 1, 1, "a", json.dumps(snapshot()))
            tape.checkpoint(start + 2)
            path = segment(self.tape, start)
            path.parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(path, "wb", compresslevel=1) as f:
                f.writelines(map(encode, rows))
                sample = encode(dict(rows[-2], t=start + 3))
                for _ in range(200):
                    f.write(sample * 1000)
                f.write(encode(dict(rows[-1], t=start + 3)))
        index.build(self.tape, self.cache, progress=lambda message: None)
        before = signature(self.root)
        then = time.monotonic()
        view = RecordingView(self.tape, self.settings)
        print("preflight", time.monotonic() - then)
        for when in (view.last, 3, 8 * HOUR + 3, 16 * HOUR + 3):
            then = time.monotonic()
            self.assertEqual(view.read(dict(asset="1", t=str(when)))["state"], "ok")
            print("seek", when, time.monotonic() - then)
        self.assertEqual(signature(self.root), before)


@unittest.skipUnless(test_connect.Session, "requires connect")
class Control(unittest.TestCase):
    def setUp(self):
        from polywitness.connect.session import Session

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app = Dashboard(root, root / "demo")
        self.window = self.app.paired
        self.wire = Mock()
        store = SimpleNamespace(load=lambda: None)
        self.s = Session(time.monotonic, 900, store, "localhost", "http://localhost")
        self.s.token = "unlocked"
        self.s.beat = self.s.last = time.monotonic()
        self.s.expires = self.s.until
        self.server = SimpleNamespace(
            session=self.s, dashboard=self.app, paths=PHONE_PATHS.copy()
        )

    def enable(self):
        self.window.enable_collection(self.app, ADDRESS, load(env={})["wallet"], self.wire)
        self.s.on_end = self.window.worker.stop
        self.addCleanup(self.window.worker.close)
        self.server.paths.update(self.window.paths())

    def ask(self, name, params=None, wallet="", token="unlocked"):
        from polywitness.connect.server import dispatch

        path = "/api/paired/" + name
        status, body, _ = dispatch(
            self.server, "/call", token, dict(path=path, params=params or {}, wallet=wallet)
        )
        return status, json.loads(body)

    def checked_status(self):
        """A saved-wallet scan may outlast the first status request."""
        code, reply = self.ask("status")
        if code == 200 and reply.get("expected") == "checking":
            self.assertNotIn("confirmation", reply)
            self.assertIsNone(self.window.confirmation)
            scan = self.window.scan
            self.assertIsNotNone(scan)
            scan.thread.join(10)
            self.assertFalse(scan.thread.is_alive(), "Saved wallet scan did not finish")
            code, reply = self.ask("status")
            self.assertNotEqual(reply.get("expected"), "checking")
        return code, reply

    def interrupted_retry(self, end):
        from polywitness.wallet import collector as c
        from tests.test_collect import CIDS, venue

        self.enable()
        worker = self.window.worker
        worker.budget = (8, 1000)
        fake = venue()
        fake.markets.pop(CIDS[3])
        folder = c.directory(worker.root, ADDRESS)

        def saved():
            return [c.file_for(folder, n).read_bytes() for n in (*c.FILES, "meta")]

        release = threading.Event()
        hit = threading.Event()
        pages = 0

        def request(url, body, timeout, **kw):
            nonlocal pages
            if "/positions" in url and "CLOSED" not in url:
                pages += 1
                if pages == 2:
                    hit.set()
                    release.wait(10)
            return fake.request(url, body, timeout)

        self.wire.request.side_effect = request
        with patch("polywitness.http.TokenBucket.wait"):
            c.collect(worker.root, ADDRESS, fake.client, 8)
            before = saved()
            code, status = self.checked_status()
            self.assertEqual((code, status.get("expected")), (200, "retry"))
            try:
                self.assertEqual(
                    self.ask(
                        "start", dict(expected="retry", confirmation=status["confirmation"])
                    )[0],
                    200,
                )
                self.assertTrue(hit.wait(6))
                if end:
                    self.s.end()
                else:
                    self.assertEqual(self.ask("stop")[0], 200)
            finally:
                release.set()
                if worker.thread is not None:
                    worker.thread.join(10)
                    self.assertFalse(worker.thread.is_alive())
        self.assertEqual(worker.job.state, "stopped")
        self.assertEqual(saved(), before)

    def test_kept_positions_notice(self):
        from polywitness.wallet import collector as c
        from tests.test_collect import CIDS, venue

        self.enable()
        worker = self.window.worker
        worker.budget = (8, 1000)
        fake = venue()
        fake.markets.pop(CIDS[3])

        def request(url, body, timeout, **kw):
            return fake.request(url, body, timeout)

        self.wire.request.side_effect = request
        with patch("polywitness.http.TokenBucket.wait"):
            c.collect(worker.root, ADDRESS, fake.client, 8)
            code, status = self.checked_status()
            self.assertEqual((code, status.get("expected")), (200, "retry"))
            with patch.object(c, "SNAPSHOT_PAGE_LIMIT", 1):
                self.assertEqual(
                    self.ask(
                        "start", dict(expected="retry", confirmation=status["confirmation"])
                    )[0],
                    200,
                )
                worker.thread.join(10)
        result = self.ask("status")[1]
        self.assertEqual(result["state"], "incomplete")
        self.assertTrue(result.get("snapshot_kept"))
        self.assertEqual(len(c.read(c.directory(worker.root, ADDRESS), "positions")), 27)

    def test_window_ends_during_retry(self):
        self.interrupted_retry(True)

    def test_phone_stops_retry(self):
        self.interrupted_retry(False)

    def test_busy_wallet_avoids_status_reads(self):
        from polywitness.wallet.collector import directory
        from polywitness.wallet.lock import exclusive

        self.enable()
        with (
            exclusive(directory(self.window.worker.root, ADDRESS)),
            patch(
                "polywitness.web.collect.saved_state", side_effect=AssertionError("meta read")
            ),
        ):
            self.assertEqual(self.ask("status")[0], 409)
        self.assertEqual(self.ask("status")[1]["expected"], "new")

    def test_held_target_does_not_spend_start(self):
        self.enable()
        status = self.ask("status")[1]
        params = dict(expected=status["expected"], confirmation=status["confirmation"])
        with patch(
            "polywitness.web.paired.check_snapshot_targets", side_effect=PermissionError
        ):
            self.assertEqual(self.ask("start", params)[0], 503)
        self.assertIsNone(self.window.worker.job)
        self.assertIn("confirmation", self.ask("status")[1])

    def test_slow_scan_reused_and_invalidated(self):
        from polywitness.wallet import collector as c
        from tests.test_collect import venue

        self.enable()
        worker = self.window.worker
        with patch("polywitness.http.TokenBucket.wait"):
            c.collect(worker.root, ADDRESS, venue().client, 2, 1)
        folder = c.directory(worker.root, ADDRESS)
        release = threading.Event()

        def slow(folder):
            release.wait(5)
            return c.checkpoint_data(folder)

        with patch("polywitness.web.paired.checkpoint_data", side_effect=slow) as scan:
            try:
                for _ in range(2):
                    status = self.ask("status")[1]
                    self.assertEqual(status["expected"], "checking")
                    self.assertNotIn("confirmation", status)
                self.assertEqual(scan.call_count, 1)
            finally:
                release.set()
            self.window.scan.thread.join(3)
            for _ in range(3):
                self.assertEqual(self.ask("status")[1]["expected"], "resume")
            self.assertEqual(scan.call_count, 1)
            c.file_for(folder, "activity").write_bytes(b"")
            self.assertEqual(self.checked_status()[1]["expected"], "rebuild")
            self.assertEqual(scan.call_count, 2)

    def test_scan_retries_a_temporary_read_error(self):
        from polywitness.wallet import collector as c
        from tests.test_collect import CIDS, venue

        self.enable()
        worker = self.window.worker
        fake = venue()
        fake.markets.pop(CIDS[3])
        with patch("polywitness.http.TokenBucket.wait"):
            c.collect(worker.root, ADDRESS, fake.client, 8)
        with patch("polywitness.web.paired.checkpoint_data", side_effect=PermissionError):
            code, reply = self.checked_status()
        self.assertEqual((code, reply.get("reason")), (503, "busy"))
        self.assertNotIn("confirmation", reply)
        self.assertIsNone(worker.job)
        self.assertEqual(self.checked_status()[1]["expected"], "retry")

    def test_malformed_completed_receipt(self):
        from polywitness.wallet import collector as c
        from tests.test_collect import venue

        self.enable()
        worker = self.window.worker
        with patch("polywitness.http.TokenBucket.wait"):
            c.collect(worker.root, ADDRESS, venue().client, 8)
        folder = c.directory(worker.root, ADDRESS)
        meta = c.read(folder, "meta")
        with patch("polywitness.web.paired.checkpoint_data") as scan:
            self.assertEqual(self.ask("status")[1]["expected"], "refresh")
            for item in ([], dict(complete=True), meta["positions"] | {"complete": False}):
                c.save(folder, "meta", meta | {"positions": item})
                status = self.ask("status")[1]
                self.assertEqual(status["expected"], "rebuild")
                self.assertNotIn("confirmation", status)
            scan.assert_not_called()

    def test_torn_resume_is_refused_before_start(self):
        from polywitness.wallet import collector as c
        from tests.test_collect import venue

        self.enable()
        worker = self.window.worker
        with patch("polywitness.http.TokenBucket.wait"):
            c.collect(worker.root, ADDRESS, venue().client, 2, 1)
        folder = c.directory(worker.root, ADDRESS)
        offered = self.checked_status()[1]
        self.assertEqual(offered["expected"], "resume")
        c.file_for(folder, "activity").write_bytes(b"")
        self.assertEqual(self.checked_status()[1]["expected"], "rebuild")
        self.assertIsNone(worker.job)

    def test_retry_validates_saved_files(self):
        from polywitness.wallet import collector as c
        from tests.test_collect import CIDS, venue

        self.enable()
        worker = self.window.worker
        fake = venue()
        fake.markets.pop(CIDS[3])
        with patch("polywitness.http.TokenBucket.wait"):
            c.collect(worker.root, ADDRESS, fake.client, 8)
        folder = c.directory(worker.root, ADDRESS)
        for name in ("trades", "activity", "events", "markets"):
            with self.subTest(name=name):
                path = c.file_for(folder, name)
                data = path.read_bytes()
                self.assertEqual(self.checked_status()[1]["expected"], "retry")
                path.write_bytes(data + b"\n")
                status = self.checked_status()[1]
                self.assertEqual(status["expected"], "rebuild")
                self.assertNotIn("confirmation", status)
                self.assertIsNone(worker.job)
                path.write_bytes(data)
        meta = c.read(folder, "meta")
        for value in ([], dict(pages=1, count=1, complete=True)):
            meta["positions"] = value
            c.save(folder, "meta", meta)
            code, status = self.checked_status()
            self.assertEqual(code, 200)
            self.assertEqual(status["expected"], "rebuild")

    def test_torn_snapshot_does_not_offer_or_spend_start(self):
        from polywitness.wallet import collector as c
        from tests.test_collect import CIDS, venue

        self.enable()
        worker = self.window.worker
        fake = venue()
        fake.markets.pop(CIDS[3])
        with patch("polywitness.http.TokenBucket.wait"):
            c.collect(worker.root, ADDRESS, fake.client, 8)
        folder = c.directory(worker.root, ADDRESS)
        before = self.checked_status()[1]
        self.assertEqual(before["expected"], "retry")
        rows = c.read(folder, "positions")
        meta = c.read(folder, "meta")
        receipt = c.save(folder, "positions", rows[:8])
        meta["positions"].update(receipt, complete=False, pages=1)
        c.save(folder, "meta", meta)
        before = self.checked_status()[1]
        self.assertEqual(before["expected"], "retry")
        for n in (16, 24):
            c.save(folder, "positions", rows[:n])
            self.assertEqual(
                self.ask("start", dict(expected="retry", confirmation=before["confirmation"]))[
                    0
                ],
                409,
            )
            idle = self.checked_status()[1]
            self.assertEqual(idle["expected"], "rebuild")
            self.assertNotIn("confirmation", idle)
            self.assertIsNone(worker.job)
        c.save(folder, "positions", rows[:8])
        self.assertEqual(self.checked_status()[1]["expected"], "retry")
        c.save(folder, "positions", list(reversed(rows[:8])))
        self.assertEqual(self.checked_status()[1]["expected"], "rebuild")
        self.assertIsNone(worker.job)

    def test_controls(self):
        from polywitness.connect.session import Denied

        with self.assertRaises(Denied):
            self.ask("status")
        self.enable()
        with self.assertRaises(Denied):
            self.ask("status", token="")
        self.assertEqual(self.ask("status", wallet=ADDRESS)[0], 400)
        self.assertEqual(self.ask("status", {"path": "bad"})[0], 400)
        self.assertEqual(self.app.reply("/api/paired/start", {}, "", self.s.until)[0], 404)
        _, status = self.ask("status")
        self.assertEqual(status["address"], ADDRESS.lower())
        params = dict(expected="new", confirmation=status["confirmation"])
        self.assertEqual(self.ask("start", dict(params, expected="refresh"))[0], 409)
        self.assertEqual(self.ask("start", dict(params, confirmation="stale"))[0], 409)
        pending = threading.Event()
        self.addCleanup(pending.set)
        from polywitness.http import Response

        def request(*args, **kwargs):
            pending.wait(4)
            return Response(200, b"[]", {})

        self.wire.request.side_effect = request
        self.assertEqual(self.ask("start", params)[1]["state"], "running")
        self.assertEqual(self.ask("start", params)[0], 409)
        self.assertIn(self.ask("stop")[1]["state"], ("stopping", "stopped"))
        pending.set()
        self.window.worker.close()
        self.assertEqual(self.ask("status")[1]["state"], "stopped")
        self.assertEqual(self.ask("start", params)[0], 409)
        self.s.end()
        with self.assertRaises(Denied):
            self.ask("status")

    def test_expired(self):
        self.enable()
        ticket, _ = self.s.begin("unlocked")
        self.s.close("unlocked")
        with self.assertRaises(test_connect.Denied):
            self.s.commit(ticket, self.wire)
        self.wire.assert_not_called()

    def test_failed_start_is_spent(self):
        self.enable()
        self.wire.request.side_effect = ValueError("offline fixture")
        _, status = self.ask("status")
        params = dict(expected="new", confirmation=status["confirmation"])
        self.assertEqual(self.ask("start", params)[0], 200)
        self.window.worker.thread.join(5)
        _, failed = self.ask("status")
        self.assertEqual(failed["state"], "failed")
        self.assertNotIn("confirmation", failed)
        self.assertEqual(self.ask("start", params)[0], 409)
        self.assertEqual(self.wire.request.call_count, 1)

    def test_start_after_stop(self):
        self.enable()
        _, status = self.ask("status")
        params = dict(expected="new", confirmation=status["confirmation"])
        self.assertEqual(self.ask("stop")[0], 200)
        self.assertEqual(self.ask("start", params)[0], 409)
        self.assertIsNone(self.window.worker.job)

    def test_confirmation_bound_to_unlock(self):
        self.enable()
        _, status = self.ask("status")
        params = dict(expected="new", confirmation=status["confirmation"])
        self.s.close("unlocked")
        self.s.token = "again"
        self.s.unlock_number += 1
        self.assertEqual(self.ask("start", params, token="again")[0], 409)
        self.assertIsNone(self.window.worker.job)

    def test_demo_and_mode(self):
        from polywitness.connect import command

        with patch.object(command, "Serve") as serve:
            for options in (dict(address=ADDRESS), dict(recording=self.app.root)):
                self.assertEqual(command.main(self.app.root, {}, 15, False, True, **options), 1)
            serve.assert_not_called()
        self.enable()
        status, body, _ = self.app.reply("/api/mode", {}, "", self.s.until)
        self.assertEqual(status, 200)
        self.assertNotIn("collect", json.loads(body))
        self.assertTrue(json.loads(body)["paired"]["collection"])

    def test_window_end(self):
        self.enable()
        job = self.window.worker.job = Job(ADDRESS, self.app.root)
        self.s.close("unlocked")
        self.assertFalse(job.stop.is_set())
        observed = []

        def on_end():
            observed.append((self.s.ended, self.s.token))
            self.window.worker.stop()

        self.s.on_end = on_end
        self.s.token = "second"
        self.s.end()
        self.assertEqual(observed, [(True, None)])
        self.assertTrue(job.stop.is_set())

    def test_idle_and_stop(self):
        self.enable()
        a, b = self.s.begin("unlocked"), self.s.begin("unlocked")
        self.s.calls.extend([time.monotonic()] * 58)
        self.assertEqual(self.ask("stop")[0], 200)
        self.s.finish(a[0])
        self.s.finish(b[0])
        self.s.calls.clear()
        initial = self.s.last
        for seconds in range(5, 300, 5):
            self.s.now = lambda: initial + seconds
            self.s.beat = self.s.now()
            self.assertEqual(self.ask("status")[0], 200)
            self.assertEqual(self.s.last, initial)
        self.s.now = lambda: initial + 300
        with self.assertRaises(test_connect.Denied):
            self.ask("status")

    def test_limits(self):
        job = Job(ADDRESS, self.app.demo_dir, PhoneBudget(self.s.until))
        reader = Reader(job, self.wire)
        job.requests = 2000
        with self.assertRaises(LimitReached):
            reader.request("test")

        job.requests = 0
        job.budget.remaining = 0
        with self.assertRaises(LimitReached):
            reader.request("test")
        job.budget.remaining = 10
        job.budget.until = 0
        with self.assertRaises(LimitReached):
            reader.request("test")
        self.wire.request.assert_not_called()
        from polywitness.http import ReplyTooLarge

        self.wire.request.side_effect = ReplyTooLarge(10)
        job.budget.until = self.s.until
        with self.assertRaises(LimitReached):
            reader.request("test")

    def test_late_venue_response(self):
        budget = PhoneBudget(self.s.until)
        job = Job(ADDRESS, self.app.demo_dir, budget)
        reader = Reader(job, self.wire)
        self.wire.request.return_value = Response(200, b"[]", {})
        with patch("time.monotonic", side_effect=[budget.until - 1, budget.until]):
            with self.assertRaises(LimitReached):
                reader.request("test")
        self.assertEqual(budget.remaining, (256 << 20) - 2)
        self.assertFalse(job.venue_failed)
        self.wire.request.side_effect = TimeoutError("transport timeout")
        with (
            patch("time.monotonic", return_value=budget.until - 2),
            self.assertRaises(TimeoutError),
        ):
            reader.request("test")
        self.assertTrue(job.venue_failed)
        with (
            patch("time.monotonic", side_effect=[budget.until - 1, budget.until]),
            self.assertRaises(LimitReached),
        ):
            reader.request("test")
        self.assertFalse(job.venue_failed)

    def test_oversized_transport(self):
        from polywitness.http import ReplyTooLarge

        budget = PhoneBudget(self.s.until)
        job = Job(ADDRESS, self.app.demo_dir, budget)
        reader = Reader(job, self.wire)
        before = budget.remaining
        reply = Mock(length=1000)
        with self.assertRaises(ReplyTooLarge):
            read_metered(reply, 10, budget.charge)
        reply.read.assert_not_called()
        self.assertEqual(before, budget.remaining)
        reply = Mock(length=None)
        reply.read.side_effect = [b"abc", b"def"]
        with self.assertRaises(ReplyTooLarge):
            read_metered(reply, 5, budget.charge)
        self.assertEqual(before - budget.remaining, 6)
        self.wire.request.return_value = Response(200, b"abcdef", {})
        with patch("polywitness.web.collect.MAX_REPLY", 5), self.assertRaises(ReplyTooLarge):
            reader.request("test")
        self.assertEqual(before - budget.remaining, 12)

    def test_failed_reads(self):
        budget = PhoneBudget(self.s.until)
        before = budget.remaining
        job = Job(ADDRESS, self.app.demo_dir, budget)
        reader = Reader(job, self.wire)
        for failure in (Offline, TimeoutError):
            self.wire.request.side_effect = failure
            for _ in range(5):
                with self.assertRaises(OSError):
                    reader.request("test")
            self.assertEqual(budget.remaining, before)

        def request(*args, limit, charge):
            return Response(200, read_metered(reply, limit, charge), {})

        self.wire.request.side_effect = request
        reply = Mock(length=None)
        reply.read.side_effect = [b"x" * 65536, TimeoutError()]
        with self.assertRaises(TimeoutError):
            reader.request("test")
        self.assertEqual(before - budget.remaining, 2 * 65536)
        reply.length = 6
        reply.read.side_effect = [b"123", b""]
        with self.assertRaises(OSError):
            reader.request("test")
        self.assertEqual(before - budget.remaining, 2 * 65536 + 3)
        reply.read.side_effect = [b"123456"]
        self.assertEqual(reader.request("test").body, b"123456")
        self.assertEqual(before - budget.remaining, 2 * 65536 + 9)
        self.assertEqual(job.requests, 13)
