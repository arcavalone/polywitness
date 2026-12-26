"""Transport rehearsal with an injected process. Never invokes a network tool."""

import importlib.util
import os
import queue
import threading
import unittest
from unittest.mock import Mock

from polywitness.connect.command import watchdog
from polywitness.connect.serve import Problem, Serve


class Fake:
    def __init__(self):
        self.lines = queue.Queue()
        self.state = {}
        self.commands = []
        self.child = self
        self.stdout = self
        self.done = False

    def status(self, args, timeout=5):
        self.commands.append(args)
        if args == ("status", "--json"):
            return {"BackendState": "Running", "Self": {"DNSName": "demo.invalid."}}
        return self.state.copy()

    def launch(self, args, *, deadline):
        self.deadline = deadline
        self.commands.append(args)
        return self

    def poll(self):
        return 1 if self.done else None

    def readline(self, size):
        return self.lines.get(timeout=4)

    def stop(self):
        self.done = True
        self.lines.put(b"")


class Sharing(unittest.TestCase):
    @unittest.skipIf(
        not os.getenv("CI") and importlib.util.find_spec("cryptography") is None,
        "requires the optional cryptography extra",
    )
    def test_worker_start_failure_returns_slot(self):
        from http.server import ThreadingHTTPServer
        from unittest.mock import patch

        from polywitness.connect.server import Adapter

        adapter = object.__new__(Adapter)
        adapter.slots = threading.BoundedSemaphore(1)
        with patch.object(ThreadingHTTPServer, "process_request", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                adapter.process_request(Mock(), ("127.0.0.1", 0))
        self.assertTrue(adapter.slots.acquire(False))

    def setUp(self):
        self.fake = Fake()
        self.s = Serve(self.fake)
        self.address = self.s.inspect()

    def test_vectors(self):
        self.fake.lines.put(self.address.encode())
        self.s.start(42001, deadline=1234)
        self.assertEqual(self.fake.deadline, 1234)
        self.assertTrue(self.s.alive())
        self.fake.done = True
        self.assertFalse(self.s.alive())
        self.s.stop()
        self.assertEqual(
            self.fake.commands,
            [
                ("status", "--json"),
                ("serve", "status", "--json"),
                ("serve", "--https=8443", "http://127.0.0.1:42001"),
                ("serve", "status", "--json"),
            ],
        )

    def test_existing(self):
        for key in ("TCP", "Web", "AllowFunnel", "Services", "Foreground"):
            self.fake.state = {key: {"owner": {"demo.invalid:8443": {}}}}
            with self.assertRaises(Problem):
                self.s.start(40000, deadline=1234)
            self.assertIsNone(self.s.process)

    def test_timeout(self):
        with self.assertRaises(Problem):
            self.s.start(12345, deadline=1234, timeout=0.01)
        self.s.stop()
        self.assertTrue(self.fake.done)

    def test_consent(self):
        self.fake.lines.put(b"Please visit https://github.com/")
        with self.assertRaises(Problem):
            self.s.start(12345, deadline=1234, timeout=1)
        self.s.stop()
        self.assertTrue(self.fake.done)

    def test_sleep(self):
        s = Mock()
        halt = threading.Event()
        stop = Mock()
        watchdog(s, halt, iter([1, 82]).__next__, request_stop=stop)
        s.end.assert_called_once()
        self.assertTrue(halt.is_set())
        stop.assert_called_once_with()

    def test_window_ends_waiting_for_address(self):
        self.fake.request_stop = self.fake.stop
        self.s.ready.wait = Mock(side_effect=lambda timeout: self.s.request_stop())
        with self.assertRaisesRegex(Problem, "Phone access ended"):
            self.s.start(12345, deadline=1234, timeout=0)
        self.s.stop()

    def test_stop_during_launch(self):
        guard = Mock()

        def launch(*args, **kwargs):
            self.s.request_stop()
            return guard

        self.fake.launch = launch
        with self.assertRaises(Problem):
            self.s.start(12345, deadline=1234)
        guard.request_stop.assert_called_once_with()
        guard.stop.assert_not_called()
        self.s.stop()
        guard.stop.assert_called_once_with()

    def test_clock_failure(self):
        s = Mock()
        halt = threading.Event()
        with self.assertRaises(OSError):
            watchdog(s, halt, Mock(side_effect=OSError))
        s.end.assert_called_once()
        self.assertTrue(halt.is_set())
