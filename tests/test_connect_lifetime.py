"""Terminate only a disposable test parent. Its child holds a loopback port."""

import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import venv
from pathlib import Path

from tests import FLAGS

DEADLINE_CHILD = """
import signal,sys,time
signals = 0
def requested(*args):
    global signals
    signals += 1
    print("asked",flush=True)
    if sys.argv[1]=="obey":
        sys.exit(0)
signal.signal(getattr(signal,"SIGBREAK",signal.SIGINT),requested)
print("ready",flush=True)
# Python dispatches Windows SIGBREAK handlers between bytecode instructions.
for _ in range(400):
    time.sleep(.05)
    if signals and sys.argv[1]=="overlap":
        time.sleep(.6)
        break
"""

STAND_IN = """
import socket,time,os
with socket.socket() as sock:
    sock.bind(("127.0.0.1",0))
    print(sock.getsockname()[1],os.getppid(),flush=True)
    time.sleep(25)
"""
PARENT = """
import sys, os
sys.path.insert(0,sys.argv[2])
from polywitness.connect.lifetime import Foreground
handle=Foreground([sys._base_executable,"-c",sys.argv[1]])
try:
    port,guard=map(int,handle.child.stdout.readline().split())
    print(port,flush=True)
    if sys.argv[3]=="guard":
        import signal
        os.kill(guard,signal.SIGTERM)
    sys.stdin.readline()
finally:handle.stop()
"""


class Lifetime(unittest.TestCase):
    def test_guard_rechecks_clock_after_sleep(self):
        from unittest.mock import Mock, patch

        from polywitness.connect import lifetime

        clock = Mock()
        clock.monotonic.return_value = 100
        stdin = Mock()
        stdin.buffer.read.return_value = b"1"
        waits = []

        def wait(timeout=None):
            if not waits:
                waits.append(timeout)
                clock.monotonic.return_value = 4000
                raise subprocess.TimeoutExpired("stand-in", timeout)
            return 0

        with (
            patch.object(lifetime, "time", clock),
            patch.object(lifetime.sys, "stdin", stdin),
            patch.object(lifetime.sys, "argv", ["guard", "3700", "stand-in"]),
            patch.object(lifetime.threading, "Thread"),
            patch.object(lifetime.subprocess, "Popen") as spawn,
        ):
            proc = spawn.return_value.__enter__.return_value
            proc.poll.return_value = None
            proc.wait.side_effect = wait
            lifetime.guard()
        self.assertEqual(len(waits), 1)
        self.assertLessEqual(waits[0], 0.5)
        proc.send_signal.assert_called_once()
        proc.kill.assert_not_called()

    def test_guard_refuses_to_launch_when_setup_consumes_the_window(self):
        from unittest.mock import Mock, patch

        from polywitness.connect import lifetime

        stdin = Mock()
        stdin.buffer.read.return_value = b"1"
        for now in (100, 101):
            with (
                self.subTest(now=now),
                patch.object(lifetime, "time") as clock,
                patch.object(lifetime.sys, "stdin", stdin),
                patch.object(lifetime.sys, "argv", ["guard", "100", "stand-in"]),
                patch.object(lifetime.subprocess, "Popen", side_effect=AssertionError) as spawn,
            ):
                clock.monotonic.return_value = now
                self.assertEqual(lifetime.guard(), 0)
                spawn.assert_not_called()

    def check_deadline(self, mode):
        from polywitness.connect.lifetime import Foreground

        grace = 5 if os.name == "nt" else 3
        # A cold Windows guard and its stand-in both need to start before
        # the signal handler can report a request. Keep the grace period
        # and every assertion relative to the original absolute deadline.
        deadline = time.monotonic() + (7 if os.name == "nt" else 2)
        handle = Foreground(
            [sys._base_executable, "-c", DEADLINE_CHILD, mode], deadline=deadline
        )
        try:
            limit = deadline + grace + 2
            if mode == "overlap":
                time.sleep(max(0, deadline + 0.2 - time.monotonic()))
                handle.child.stdin.close()
            handle.child.wait(timeout=max(0, limit - time.monotonic()))
            elapsed = time.monotonic() - deadline
            self.assertEqual(handle.child.stdout.read().splitlines(), [b"ready", b"asked"])
            self.assertGreaterEqual(elapsed, grace - 0.1 if mode == "ignore" else -0.1)
            self.assertLess(elapsed, grace + 2 if mode == "ignore" else 2)
        finally:
            handle.stop()

    def test_deadline_requests_stop(self):
        self.check_deadline("obey")

    def test_deadline_forces_stop_after_grace(self):
        self.check_deadline("ignore")

    def test_deadline_and_eof_signal_once(self):
        self.check_deadline("overlap")

    def test_guard_isolation(self):
        from pathlib import Path
        from unittest.mock import patch

        from polywitness.connect import lifetime

        with patch.object(lifetime.subprocess, "Popen", side_effect=OSError) as spawn:
            with self.assertRaises(OSError):
                lifetime.Foreground(["unused"])
        argv = spawn.call_args.args[0]
        self.assertEqual(
            argv[:2], [getattr(sys, "_base_executable", None) or sys.executable, "-I"]
        )
        self.assertEqual(Path(argv[2]), Path(lifetime.__file__).resolve())

    def check_stop(self, crash, python=sys.executable, mode="normal"):
        stand = STAND_IN
        if mode == "ignore":
            stand = "import signal; signal.signal(signal.SIGBREAK,signal.SIG_IGN)\n" + stand
        with subprocess.Popen(
            [
                python,
                "-c",
                PARENT,
                stand,
                str(Path(__file__).resolve().parents[1] / "src"),
                mode,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            creationflags=FLAGS,
        ) as parent:
            timer = threading.Timer(18, parent.kill)
            timer.start()
            try:
                port = int(parent.stdout.readline())
                with socket.socket() as other:
                    with self.assertRaises(OSError):
                        other.bind(("127.0.0.1", port))
                if crash:
                    parent.kill()
                else:
                    parent.stdin.close()
                parent.wait(timeout=10)
                if not crash:
                    self.assertEqual(parent.returncode, 0)
                end = time.monotonic() + 5
                while True:
                    try:
                        with socket.socket() as other:
                            other.bind(("127.0.0.1", port))
                        break
                    except OSError:
                        if time.monotonic() >= end:
                            raise
                        time.sleep(0.05)
            finally:
                timer.cancel()
                if parent.poll() is None:
                    parent.kill()

    def test_normal(self):
        self.check_stop(False)

    def test_parent_exit(self):
        self.check_stop(True)

    @unittest.skipUnless(os.name == "nt", "Windows job ownership")
    def test_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv.create(tmp, with_pip=False)
            python = Path(tmp) / "Scripts" / "python.exe"
            for mode in ("guard", "ignore"):
                with self.subTest(mode=mode):
                    self.check_stop(mode == "ignore", python, mode)
