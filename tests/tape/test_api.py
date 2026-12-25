import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from polywitness.config import load
from polywitness.http import RemoteError
from polywitness.tape.api import API, Server
from polywitness.tape.client import Client
from polywitness.tape.core import Tape
from polywitness.tape.recorder import FORMAT_VERSION, append, segment
from polywitness.tape.replay import Replay

from .helpers import Capture, Clock, snapshot


class Queries(unittest.TestCase):
    def setUp(self):
        self.rows = Capture()
        self.tape = Tape(load()["tape"], self.rows, Clock())
        self.tape.up(0, 1, "a", ["1"])
        self.tape.frame(1, 1, "a", json.dumps(snapshot()))
        self.api = API(self.tape)
        server = Server(("127.0.0.1", 0), self.api)
        self.server = server
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        self.client = Client("http://127.0.0.1:" + str(server.server_port))

    def test_sources(self):
        with tempfile.TemporaryDirectory() as root:
            params = dict(asset="1", t=1)
            self.api.replay = Replay(root)
            self.assertEqual(self.client.get("book_at", params)["state"], "ok")
            self.tape.ring.prune(9000000)
            append(segment(root, 1), self.rows)
            self.assertEqual(self.client.get("book_at", params)["state"], "ok")
            self.tape.cfg["recorder_fallback"] = False
            self.assertEqual(self.client.get("book_at", params).get("reason"), "aged_out")
            self.assertEqual(self.client.get("book", params)["state"], "ok")
            for route in ("health", "trades", "states", "markets", "resolved"):
                self.assertIsNotNone(self.client.get(route))

    def test_busy(self):
        start = threading.Barrier(9)
        done = threading.Event()

        def wait(route, params):
            start.wait(3)
            done.wait(3)
            return {}

        self.api.get = wait
        with ThreadPoolExecutor(8) as pool:
            calls = [pool.submit(self.client.get, "health") for i in range(8)]
            start.wait(3)
            try:
                with self.assertRaises(RemoteError) as err:
                    self.client.get("health")
                self.assertEqual(err.exception.status, 503)
            finally:
                done.set()
            for f in calls:
                f.result()

    def test_simultaneous_recording_queries(self):
        import time

        from polywitness.demo.generate import recording
        from polywitness.tape.client import Recording

        with tempfile.TemporaryDirectory() as root:
            source = Recording(recording(root))
            entered = threading.Event()
            calls = []
            original = source.index

            def slow():
                calls.append(1)
                entered.set()
                time.sleep(0.04)
                original()

            source.index = slow
            with ThreadPoolExecutor(3) as pool:
                first = pool.submit(source.get, "health")
                second = None
                self.assertTrue(entered.wait(1))
                second = pool.submit(source.get, "trades")
                self.assertEqual(first.result()["assets"], 2)
                self.assertEqual(len(second.result()), 2)
            self.assertEqual(len(calls), 1)

    def test_watchdog(self):
        import time

        self.server.deadline = 0.05
        release = threading.Event()
        finished = threading.Event()

        def wait(route, params):
            release.wait(1)
            finished.set()
            return {}

        self.api.get = wait
        start = time.monotonic()
        try:
            with self.assertRaises(RemoteError) as caught:
                self.client.get("health")
            self.assertEqual(caught.exception.status, 503)
            self.assertIn("deadline", caught.exception.body)
            self.assertLess(time.monotonic() - start, 0.8)
            self.assertFalse(finished.is_set())
        finally:
            release.set()
            finished.wait(1)

    def test_local_addresses(self):
        scheme = "http:" + "//"
        for place in ("[::1]:8711", "127.0.0.1:8711", "localhost:8711"):
            try:
                self.assertEqual(Client(scheme + place + "/").url, scheme + place)
            except ValueError as exc:
                self.fail(f"{place} was refused: {exc}")
        for url in (
            scheme + "user@127.0.0.1:8711",
            scheme + ":secret@127.0.0.1:8711",
            scheme + "@127.0.0.1:8711",
            scheme + "[::2]:8711",
            scheme + "tape.example:8711",
            "https:" + "//127.0.0.1:8711",
        ):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "local tape URL"):
                Client(url)

    def test_catalogue_start_failure(self):
        from unittest.mock import patch

        from polywitness.tape.client import Recording

        with tempfile.TemporaryDirectory() as root:
            append(segment(root, 0), self.rows)
            source = Recording(root)
            with patch.object(threading.Thread, "start", side_effect=RuntimeError("start")):
                with self.assertRaisesRegex(RuntimeError, "start"):
                    source.get("health")
            self.assertIsNone(source.loading)
            self.assertEqual(source.get("health")["assets"], 1)

    def test_catalogue_waiter_during_failed_start(self):
        import time
        from unittest.mock import patch

        from polywitness.http import request_deadline
        from polywitness.tape.client import Recording

        entered = threading.Event()
        release = threading.Event()

        def failed_start():
            entered.set()
            release.wait(2)
            raise RuntimeError("cannot start")

        def query(source):
            request_deadline.set(time.monotonic() + 0.05)
            return source.get("health")

        with tempfile.TemporaryDirectory() as root, ThreadPoolExecutor(2) as pool:
            append(segment(root, 0), self.rows)
            source = Recording(root)
            with patch("polywitness.tape.client.threading") as threads:
                threads.Thread.return_value.start.side_effect = failed_start
                first = pool.submit(source.get, "health")
                try:
                    self.assertTrue(entered.wait(1))
                    second = pool.submit(query, source)
                    with self.assertRaises(TimeoutError):
                        second.result(0.5)
                    self.assertTrue(second.done(), "waiter blocked by thread startup")
                finally:
                    release.set()
                    if second is not None:
                        second.exception(timeout=1)
                with self.assertRaisesRegex(RuntimeError, "cannot start"):
                    first.result(1)
                self.assertEqual(threads.Thread.call_count, 1)
            self.assertIsNone(source.loading)
            self.assertEqual(source.get("health")["assets"], 1)

    def test_catalogue_repaired_during_scan(self):
        import gzip
        from pathlib import Path
        from unittest.mock import patch

        from polywitness.tape import recorder
        from polywitness.tape.client import Recording

        with tempfile.TemporaryDirectory() as tmp:
            path = segment(Path(tmp) / "archive", 0)
            append(path, self.rows)
            source = Recording(tmp)
            entered, resume = threading.Event(), threading.Event()
            original = recorder.read
            calls = 0

            def scan(path, **options):
                nonlocal calls
                calls += 1
                if calls == 1:
                    entered.set()
                    self.assertTrue(resume.wait(5))
                    raise OSError("truncated stream")
                return original(path, **options)

            with patch.object(recorder, "read", scan), ThreadPoolExecutor(1) as pool:
                first = pool.submit(source.get, "health")
                try:
                    self.assertTrue(entered.wait(5))
                    with gzip.open(path, "ab") as f:
                        f.write(
                            recorder.encode(dict(v=FORMAT_VERSION, t=100, type="watermark"))
                        )
                finally:
                    resume.set()
                with self.assertRaisesRegex(ValueError, "invalid_recording"):
                    first.result(5)
                self.assertEqual(source.get("health")["last_ms"], 100)
                self.assertEqual(calls, 2)

    def test_catalogue_failure_can_retry(self):
        from polywitness.tape.client import Recording

        with tempfile.TemporaryDirectory() as root:
            source = Recording(root)
            with self.assertRaisesRegex(ValueError, "empty recording"):
                source.get("health")
            append(segment(root, 0), self.rows)
            self.assertEqual(source.get("health")["assets"], 1)
            self.assertEqual(source.get("book", {"asset": "1"})["state"], "ok")

    def test_single_reply(self):
        from unittest.mock import Mock, patch

        from polywitness.tape.api import Handler

        handler = object.__new__(Handler)
        handler.connection = Mock()
        handler.response_lock = threading.Lock()
        handler.responded = False
        handler.expires = 0
        with patch("polywitness.tape.api.send") as sending:
            handler.answer(200, {})
            handler.answer(200, {})
            self.assertEqual(sending.call_count, 1)
            self.assertEqual(sending.call_args.args[-1], 503)

    def test_default_interval(self):
        self.tape.clock = lambda: self.clock.step(1)
        self.clock = Clock()
        self.assertEqual(self.api.get("trades", {}), [])

    def test_depth_limits(self):
        from polywitness.mcp.tools import Tools
        from polywitness.tape.client import Recording

        with tempfile.TemporaryDirectory() as root:
            append(segment(root, 1), self.rows)
            offline = Recording(root)
            tools = Tools(root, offline)
            for route in ("book", "book_at"):
                for levels in (-1, 0, 10001):
                    params = dict(asset="1", t=1, levels=levels)
                    for source in (self.api, offline):
                        with self.assertRaisesRegex(ValueError, "levels"):
                            source.get(route, params)
                    with self.assertRaises(RemoteError) as err:
                        self.client.get(route, params)
                    self.assertEqual(err.exception.status, 400)
                    self.assertTrue(tools.call("get_" + route, params).get("isError"))
                for levels in (1, "10000"):
                    params = dict(asset="1", t=1, levels=levels)
                    self.assertEqual(offline.get(route, params)["bids"], [(0.4, 5)])

    def test_bounded_catalogue(self):
        from polywitness.tape.client import Recording

        def rows():
            for t in range(50003):
                yield dict(
                    v=FORMAT_VERSION,
                    t=t,
                    type="event",
                    session="a",
                    asset="1",
                    event=dict(kind="last_trade_price", asset_id="1", price=0.5),
                    state="pending",
                    previous="pending",
                )
            for t in range(5000):
                yield dict(
                    v=FORMAT_VERSION,
                    t=50003 + t,
                    type="event",
                    session="a",
                    asset="2",
                    state="ok" if t % 2 else "pending",
                    previous="pending" if t % 2 else "ok",
                    event=dict(kind="timer"),
                )

        with tempfile.TemporaryDirectory() as root:
            append(segment(root, 0), rows())
            offline = Recording(root)
            health = offline.get("health")
            self.assertEqual(len(offline.catalogue.trades), 50000)
            self.assertEqual(offline.get("trades")[0]["t"], 3)
            self.assertTrue(health.get("catalogue_truncated"))
            changes = offline.get("states")["2"]
            self.assertEqual(len(changes), 4096)
            self.assertEqual(changes[-1][0], 55002)
            self.assertIsInstance(changes, list)

    def test_state_truncation_only(self):
        from polywitness.tape.client import Recording

        with tempfile.TemporaryDirectory() as root:
            path = segment(root, 0)
            append(path, self.rows)
            self.assertFalse(Recording(root).get("health")["catalogue_truncated"])
            append(
                path,
                (
                    dict(
                        v=FORMAT_VERSION,
                        t=t,
                        type="event",
                        session="a",
                        asset="1",
                        state="ok",
                        previous="pending",
                        event=dict(kind="timer"),
                    )
                    for t in range(2, 4100)
                ),
            )
            self.assertTrue(Recording(root).get("health")["catalogue_truncated"])
