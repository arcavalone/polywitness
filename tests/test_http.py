import os
import socket
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from polywitness.http import TokenBucket, Urllib, parse_retry_after, resolve


class HTTP(unittest.TestCase):
    addresses = [
        (family, socket.SOCK_STREAM, 0, "", address)
        for family, address in (
            (socket.AF_INET6, ("::1", 0)),
            (socket.AF_INET, ("127.0.0.1", 0)),
        )
    ]

    def test_address_fallback(self):
        for failure in ("create", "connect"):
            failed, good = Mock(), Mock()
            first = OSError("unsupported family") if failure == "create" else failed
            failed.connect.side_effect = ConnectionRefusedError()
            with (
                self.subTest(failure=failure),
                patch("polywitness.http.resolve", return_value=(self.addresses, None)),
                patch.object(socket, "socket", side_effect=[first, good]),
                patch("http.client.HTTPConnection") as connection,
            ):
                reply = connection.return_value.getresponse.return_value.__enter__.return_value
                reply.status, reply.headers = 200, {}
                try:
                    result = Urllib().request("http://127.0.0.1/")
                except OSError as exc:
                    self.fail(f"second address was never tried: {exc}")
                self.assertEqual(result.status, 200)
                good.connect.assert_called_once_with(self.addresses[1][-1])
                good.close.assert_called_once()
                if failure == "connect":
                    failed.close.assert_called_once()

    def test_connect_stops_at_deadline(self):
        for phase in ("timeout", "expired", "resolved_late"):
            sock = Mock()
            interrupted = threading.Event()
            sock.shutdown.side_effect = lambda how: interrupted.set()

            def lookup(*args):
                if phase == "resolved_late":
                    time.sleep(0.08)
                return self.addresses * 3, None

            def stall(address):
                if phase == "expired":
                    self.assertTrue(interrupted.wait(1))
                    raise OSError("interrupted")
                raise TimeoutError("timed out")

            sock.connect.side_effect = stall
            with (
                self.subTest(phase=phase),
                patch("polywitness.http.resolve", lookup),
                patch.object(socket, "socket", return_value=sock) as create,
            ):
                with self.assertRaises(TimeoutError):
                    Urllib().request("http://127.0.0.1/", timeout=0.05)
                self.assertEqual(create.call_count, 0 if phase == "resolved_late" else 1)
                if phase != "resolved_late":
                    sock.close.assert_called_once()

    def test_connect_and_handshake_budgets(self):
        raw, tls, context = Mock(), Mock(), Mock()
        context.wrap_socket.return_value = tls
        budgets = []
        raw.settimeout.side_effect = budgets.append
        tls.settimeout.side_effect = budgets.append

        def connect(address):
            self.assertEqual(len(budgets), 1, "missing TCP timeout before connect")
            time.sleep(0.02)

        def handshake():
            self.assertEqual(len(budgets), 2, "missing TLS timeout before handshake")
            raise TimeoutError("handshake")

        raw.connect.side_effect = connect
        tls.do_handshake.side_effect = handshake
        with (
            patch("polywitness.http.resolve", return_value=(self.addresses, context)),
            patch.object(socket, "socket", return_value=raw),
            self.assertRaises(TimeoutError),
        ):
            Urllib().request("https://127.0.0.1/", timeout=1)
        self.assertTrue(0 < budgets[1] < budgets[0] <= 1)
        tls.close.assert_called_once()

    def test_shared_lookup_deadlines(self):
        started = threading.Event()
        release = threading.Event()

        def lookup(*args, **kwargs):
            started.set()
            release.wait(2)
            return []

        with (
            patch.object(socket, "getaddrinfo", side_effect=lookup) as calls,
            ThreadPoolExecutor(1) as pool,
        ):
            args = ("127.0.0.1", 0, False)
            leader = pool.submit(resolve, *args, time.monotonic() + 2)
            try:
                self.assertTrue(started.wait(1))
                with self.assertRaises(TimeoutError):
                    resolve(*args, time.monotonic() + 0.05)
            finally:
                release.set()
            self.assertEqual(leader.result(1), ([], None))
            self.assertEqual(calls.call_count, 1)

    def test_lookup_failure_retry(self):
        args = ("127.0.0.1", 0, False)
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("start")):
            with self.assertRaises(RuntimeError):
                resolve(*args, time.monotonic() + 1)
        with patch.object(socket, "getaddrinfo", side_effect=[OSError("failed"), []]):
            with self.assertRaises(OSError):
                resolve(*args, time.monotonic() + 1)
            self.assertEqual(resolve(*args, time.monotonic() + 1), ([], None))

    def test_offline(self):
        with (
            patch.dict(os.environ, POLYWITNESS_OFFLINE="1"),
            self.assertRaisesRegex(OSError, "offline"),
        ):
            Urllib().request("https://polymarket.com")

    def test_retry(self):
        for value, want in [
            ("0", 1),
            ("1000", 900),
            ("20", 20),
            ("bad", None),
            ("Thu, 01 Jan 1970 00:00:10 GMT", 10),
            ("Thu, 01 Jan 1970 00:00:10", None),
        ]:
            self.assertEqual(parse_retry_after({"retry-after": value}, now=0), want)
        self.assertEqual(parse_retry_after({}, b'{"retry_after":7}'), 7)

    def test_clock(self):
        bucket = TokenBucket(20)
        now = time.monotonic()
        for _ in range(3):
            bucket.wait()
        self.assertGreaterEqual(time.monotonic() - now, 0.095)

    def test_final_address_interruption(self):
        from types import SimpleNamespace

        for phase in ("early_timer", "expired", "refused"):
            with self.subTest(phase=phase):
                now = 0
                sock = Mock()

                def fail(address):
                    nonlocal now
                    if phase != "refused":
                        now = 0.999999 if phase == "early_timer" else 1.01
                        timer.call_args.args[1]()
                    raise ConnectionRefusedError("connect failed")

                sock.connect.side_effect = fail
                with (
                    patch("polywitness.http.resolve", return_value=(self.addresses[-1:], None)),
                    patch("polywitness.http.time", SimpleNamespace(monotonic=lambda: now)),
                    patch.object(threading, "Timer") as timer,
                    patch.object(socket, "socket", return_value=sock),
                ):
                    with self.assertRaises(OSError) as raised:
                        Urllib().request("http://127.0.0.1/", timeout=1)
                    expected = ConnectionRefusedError if phase == "refused" else TimeoutError
                    self.assertIsInstance(raised.exception, expected)
                    sock.close.assert_called_once()

    def test_only_address_real_deadline(self):
        sock = Mock()
        fired = threading.Event()
        sock.shutdown.side_effect = lambda how: fired.set()

        def stall(address):
            self.assertTrue(fired.wait(1))
            raise OSError("interrupted by shutdown")

        sock.connect.side_effect = stall
        with (
            patch("polywitness.http.resolve", return_value=(self.addresses[-1:], None)),
            patch.object(socket, "socket", return_value=sock),
        ):
            with self.assertRaises(OSError) as raised:
                Urllib().request("http://127.0.0.1/", timeout=0.05)
            self.assertIsInstance(raised.exception, TimeoutError)
            sock.close.assert_called_once()
