import io
import os
import socket
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock, patch

from polywitness.http import (
    ReplyTooLarge,
    TokenBucket,
    Urllib,
    parse_retry_after,
    read_reply,
    resolve,
)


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
                reply.status, reply.headers, reply.length = 200, {}, 0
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


class ReplySize(unittest.TestCase):
    """One raw reply from a loopback socket, with a small limit."""

    LIMIT = 100

    def reply(self, data, **options):
        def answer():
            peer, _ = listener.accept()
            with peer:
                peer.settimeout(5)
                peer.recv(65536)
                try:
                    peer.sendall(data)
                except OSError:
                    pass

        with socket.create_server(("127.0.0.1", 0)) as listener:
            listener.settimeout(5)
            thread = threading.Thread(target=answer, daemon=True)
            thread.start()
            try:
                with patch("polywitness.http.MAX_REPLY", self.LIMIT):
                    port = listener.getsockname()[1]
                    return Urllib().request(f"http://127.0.0.1:{port}/", timeout=5, **options)
            finally:
                thread.join(5)

    def replies(self, size, status=b"200 OK"):
        body = b"x" * size
        head = b"HTTP/1.1 " + status + b"\r\n"
        chunks = b"".join(b"1\r\nx\r\n" for _ in range(size)) + b"0\r\n\r\n"
        return dict(
            length=head + b"Content-Length: %d\r\n\r\n" % size + body,
            chunked=head + b"Transfer-Encoding: chunked\r\n\r\n" + chunks,
            until_close=head + b"Connection: close\r\n\r\n" + body,
        )

    def test_limit(self):
        for kind, data in self.replies(self.LIMIT).items():
            with self.subTest(kind=kind, size="at the limit"):
                try:
                    body = self.reply(data).body
                except ReplyTooLarge as exc:
                    self.fail(str(exc))
                self.assertEqual(body, b"x" * self.LIMIT)
        for status in (b"200 OK", b"500 Error"):
            for kind, data in self.replies(self.LIMIT + 1, status).items():
                with self.subTest(kind=kind, status=status):
                    refused = None
                    try:
                        self.reply(data)
                    except ReplyTooLarge as exc:
                        refused = str(exc)
                    self.assertIsNotNone(refused, "an oversized reply was accepted")

    def test_large_length_is_refused_before_the_body(self):
        # Nothing follows the header. Reading the body would report a broken reply.
        head = b"HTTP/1.1 200 OK\r\nContent-Length: 101\r\n\r\n"
        refused = None
        try:
            self.reply(head)
        except (ReplyTooLarge, OSError) as exc:
            refused = type(exc)
        self.assertIs(refused, ReplyTooLarge)

    def test_paired_body_charges(self):
        charges = []
        for data in self.replies(80).values():
            charges.clear()
            self.reply(data, limit=80, charge=charges.append)
            self.assertEqual(sum(charges), 80)
        for kind, data in self.replies(81).items():
            charges.clear()
            with self.assertRaises(ReplyTooLarge):
                self.reply(data, limit=80, charge=charges.append)
            self.assertEqual(sum(charges), 0 if kind == "length" else 81)
        charges.clear()
        with self.assertRaises(OSError):
            self.reply(self.replies(80)["length"][:-5], limit=80, charge=charges.append)
        self.assertEqual(sum(charges), 75)

    def test_small_reads(self):
        # A read reserves the whole size it is asked for.
        body = io.BytesIO(b"x" * 100)
        asked = []

        def read(size):
            asked.append(size)
            return body.read(size)

        self.assertEqual(read_reply(SimpleNamespace(length=None, read=read)), b"x" * 100)
        self.assertLessEqual(max(asked), 1024 * 1024)

    def test_short_body(self):
        whole = self.replies(50)
        for kind in ("length", "chunked"):
            with self.subTest(kind=kind):
                failed = None
                try:
                    self.reply(whole[kind][:-10])
                except OSError as exc:
                    failed = str(exc)
                self.assertEqual(failed, "invalid HTTP response")
