"""Small synchronous HTTP boundary shared by the public clients."""

import http.client
import json
import math
import os
import socket
import ssl
import threading
import time
from concurrent.futures import Future
from contextvars import Context, ContextVar
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Protocol
from urllib.parse import urlsplit

from . import __version__

AGENT = f"polywitness/{__version__}"
# The most one reply may hold in memory, well above any page these clients request.
MAX_REPLY = 64 * 1024 * 1024
PART = 256 * 1024
# A request with a body goes to exactly one of these addresses, all of them reads.
POSTS = {
    "https://clob.polymarket.com/books",
    "https://api.hyperliquid.xyz/info",
    "https://api.mainnet-beta.solana.com/",
}


request_deadline = ContextVar("request_deadline", default=None)


def time_left(limit=None):
    expires = request_deadline.get()
    if expires is None:
        return limit
    left = expires - time.monotonic()
    if left <= 0:
        raise TimeoutError("request deadline")
    return left if limit is None else min(left, limit)


@dataclass
class Response:
    status: int
    body: bytes
    headers: dict

    def json(self):
        if self.status < 200 or self.status >= 300:
            raise RemoteError(self)
        return json.loads(self.body)


class RemoteError(RuntimeError):
    def __init__(self, response):
        self.status = response.status
        self.body = response.body.decode("utf8", "replace")
        super().__init__(f"HTTP {self.status} {self.body}")


class ReplyTooLarge(RuntimeError):
    """Not an OSError: asking again would only download the same reply again."""

    def __init__(self, limit=None):
        limit = MAX_REPLY if limit is None else limit
        super().__init__(f"The server's reply is larger than {limit >> 20} MiB.")


def read_reply(reply):
    # A known length is refused before the body. read(n) would accept a body
    # that ends early, so only use it where the length is unknown.
    if reply.length is not None:
        if reply.length > MAX_REPLY:
            raise ReplyTooLarge
        return reply.read()
    # In parts, because a read reserves the whole size it is asked for.
    parts, size = [], 0
    while part := reply.read(PART):
        size += len(part)
        if size > MAX_REPLY:
            raise ReplyTooLarge
        parts.append(part)
    return b"".join(parts)


def read_capped(reply, limit):
    """Read a small reply whole, or refuse it at its first byte over the limit."""
    if reply.length is not None:
        if reply.length > limit:
            raise ReplyTooLarge(limit)
        return reply.read()
    body = reply.read(limit + 1)
    if len(body) > limit:
        raise ReplyTooLarge(limit)
    return body


def read_metered(reply, limit, charge):
    """Count body bytes as they arrive, even if the request times out later."""
    expected = reply.length
    if expected is not None and expected > limit:
        raise ReplyTooLarge(limit)
    parts = []
    total = 0
    while expected is None or total < expected:
        # On a socket exception HTTPResponse can discard a partial read.
        # Reserve only that outstanding chunk, never the entire response.
        size = min(65536, (limit + 1 if expected is None else expected) - total)
        try:
            part = reply.read(size)
        except OSError, http.client.HTTPException:
            charge(size)
            raise
        if not part:
            if expected is not None:
                raise OSError("short response body")
            break
        charge(len(part))
        total += len(part)
        if total > limit:
            raise ReplyTooLarge(limit)
        parts.append(part)
    return b"".join(parts)


class Transport(Protocol):
    def request(self, url: str, body: bytes | None = None, timeout: float = 10) -> Response: ...


class Offline(OSError):
    pass


def guard(url):
    if os.getenv("POLYWITNESS_OFFLINE") == "1" and urlsplit(url).hostname not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise Offline("offline")


_resolving = {}
_resolver_lock = threading.Lock()


def resolve(host, port, secure, expires):
    # The system resolver has no timeout. Share one outstanding lookup per
    # destination, without giving it a socket, dispatch permit or reply handle.
    key = host, port, secure
    ready = Future()
    with _resolver_lock:
        shared = _resolving.setdefault(key, ready)

    def publish(result=None, error=None):
        with _resolver_lock:
            del _resolving[key]
        if error is None:
            ready.set_result(result)
        else:
            ready.set_exception(error)

    def lookup():
        try:
            addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            context = ssl.create_default_context() if secure else None
        except Exception as exc:
            publish(error=exc)
        else:
            publish((addresses, context))

    if shared is ready:
        try:
            threading.Thread(target=Context().run, args=(lookup,), daemon=True).start()
        except RuntimeError as exc:
            publish(error=exc)
    return shared.result(timeout=max(0, expires - time.monotonic()))


class Urllib:
    def request(
        self, url, body=None, timeout=10, *, limit=None, charge=None, skip_429_body=False
    ):
        expires = time.monotonic() + time_left(timeout)
        guard(url)
        parts = urlsplit(url)
        method = "GET" if body is None else "POST" if url in POSTS else None
        if not parts.hostname or parts.scheme not in ("http", "https") or not method:
            raise ValueError("unsupported public endpoint")
        secure = parts.scheme == "https"
        port = parts.port if parts.port is not None else (443 if secure else 80)
        target = parts.path or "/"
        if parts.query:
            target += "?" + parts.query
        headers = {
            "User-Agent": AGENT,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Connection": "close",
        }

        interrupted = threading.Event()

        def remaining():
            left = expires - time.monotonic()
            if left <= 0 or interrupted.is_set():
                raise TimeoutError("request deadline")
            return left

        received_429 = False
        conn = None
        sock = None

        def interrupt():
            # Keep the connected socket even when getresponse hands ownership
            # to a close-delimited response and clears conn.sock.
            # A timer may wake just before the next monotonic clock tick.
            interrupted.set()
            active = sock
            if active is not None:
                try:
                    active.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        timer = threading.Timer(remaining(), interrupt)
        timer.daemon = True
        timer.start()
        try:
            addresses, context = resolve(parts.hostname, port, secure, expires)
            error = OSError("no addresses")
            for family, kind, protocol, _, address in addresses:
                remaining()
                try:
                    sock = socket.socket(family, kind, protocol)
                    sock.settimeout(remaining())
                    sock.connect(address)
                    break
                except TimeoutError:
                    raise
                except OSError as exc:
                    if sock is not None:
                        sock.close()
                        sock = None
                    error = exc
            else:
                remaining()
                raise error
            if secure:
                # Publish the TLS socket before the handshake can block.
                sock = context.wrap_socket(
                    sock, server_hostname=parts.hostname, do_handshake_on_connect=False
                )
                sock.settimeout(remaining())
                sock.do_handshake()
                conn = http.client.HTTPSConnection(parts.hostname, port, context=context)
            else:
                conn = http.client.HTTPConnection(parts.hostname, port)
            sock.settimeout(remaining())
            conn.sock = sock
            conn.request(method, target, body, headers)
            with conn.getresponse() as reply:
                if skip_429_body and reply.status == 429:
                    received_429 = True
                    return Response(429, b"", dict(reply.headers.items()))
                if limit is not None:
                    body = (
                        read_metered(reply, limit, charge)
                        if charge
                        else read_capped(reply, limit)
                    )
                    return Response(reply.status, body, dict(reply.headers.items()))
                return Response(reply.status, read_reply(reply), dict(reply.headers.items()))
        except http.client.HTTPException as exc:
            raise OSError("invalid HTTP response") from exc
        finally:
            timer.cancel()
            if conn is not None:
                conn.close()
            if sock is not None:
                sock.close()
            timer.join(timeout=0.05)
            if not received_429 and time.monotonic() >= expires:
                raise TimeoutError("response deadline")


def parse_retry_after(headers, body=None, now=None, *, cap=900):
    raw = next((v for k, v in headers.items() if k.lower() == "retry-after"), None)
    try:
        if raw is None:
            data = json.loads(body or b"{}") if not isinstance(body, dict) else body
            raw = data.get("retry_after", data.get("retryAfter"))
        try:
            wait = float(raw)
        except ValueError:
            date = parsedate_to_datetime(raw)
            if date.tzinfo is None:
                return None
            wait = date.timestamp() - (time.time() if now is None else now)
        if math.isfinite(wait):
            return min(cap, max(1, wait))
    except ValueError, TypeError, AttributeError, OverflowError:
        pass
    return None


class TokenBucket:
    def __init__(self, rate, capacity=1, clock=time.monotonic):
        self.rate = rate
        self.capacity = self.credit = capacity
        self.clock = clock
        self.last = clock()
        self.lock = threading.Lock()

    def take(self):
        with self.lock:
            now = self.clock()
            self.credit = min(self.capacity, self.credit + (now - self.last) * self.rate)
            self.last = now
            if self.credit < 1:
                return (1 - self.credit) / self.rate
            self.credit -= 1
            return 0

    def wait(self):
        while delay := self.take():
            time.sleep(time_left(delay))
            time_left()


class Busy(TimeoutError):
    """The service, or its own limit here, has no room for this call now."""


class Full(Busy):
    """The limit kept here has no room. The service itself may be fine."""


class Budget(TokenBucket):
    """A limit counted in weight. A long wait is refused at once instead of slept."""

    def __init__(self, rate, capacity=1, clock=time.monotonic, sleep=time.sleep):
        super().__init__(rate, capacity, clock)
        self.sleep = sleep

    def refill(self):
        """Call with the lock held."""
        now = self.clock()
        self.credit = min(self.capacity, self.credit + (now - self.last) * self.rate)
        self.last = now

    def spend(self, weight=1):
        while True:
            with self.lock:
                self.refill()
                if self.credit >= weight:
                    self.credit -= weight
                    return
                delay = (weight - self.credit) / self.rate
            left = time_left()
            if left is not None and delay >= left:
                raise Full("no room before the request deadline")
            self.sleep(delay)

    def charge(self, weight):
        """Count what a reply turned out to cost. The next call waits for it."""
        with self.lock:
            self.refill()
            self.credit -= weight
