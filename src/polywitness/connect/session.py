"""Single-window state. Never write the pairing code or bearer to disk."""

import hmac
import secrets
import struct
import threading
import time
from collections import deque
from functools import wraps

from . import unlock


class Denied(Exception):
    def __init__(self, status=401):
        self.status = status


def same(a, b):
    return (
        type(a) is str
        and type(b) is str
        and a.isascii()
        and b.isascii()
        and secrets.compare_digest(a, b)
    )


def locked(fn):
    @wraps(fn)
    def method(self, *args, **kw):
        with self.lock:
            self.tick()
            if self.ended:
                raise Denied(410)
            try:
                return fn(self, *args, **kw)
            except (OSError, ValueError) as exc:
                self.end()
                raise Denied(410) from exc

    return method


class Session:
    """Use time.monotonic in production, shared with the dashboard deadlines."""

    def __init__(self, now, window_seconds, store, rp, origin):
        if window_seconds not in (900, 3600, 28800):
            raise ValueError("Invalid duration")
        self.lock = threading.RLock()
        self.now, self.until = now, now() + window_seconds
        self.store, self.rp, self.origin = store, rp, origin
        self.provisional = None
        self.pairing_failed = False
        self.phone = store.load()
        if self.phone and self.phone.rp != rp:
            raise ValueError("Different paired host. Use --forget before pairing again.")
        self.ended = False
        self.unlock_number = 0
        self.on_end = None
        self.secret = secrets.token_bytes()
        self.used = {}
        self.views = {}
        self.calls = deque()
        self.stops = deque()
        self.logins = deque()
        self.token = self.code = self.registration = self.match = self.candidate = None
        self.pair_until = 0

    def _drop(self):
        self.views.clear()
        self.token = None

    def _cancel_pair(self):
        self.match = self.code = self.registration = self.candidate = None

    def _expire_pending(self):
        if self.provisional is not None:
            self.phone = self.provisional = None
            # The watchdog can end the window before the terminal wakes up.
            self.pairing_failed = True

    def end(self):
        with self.lock:
            self.ended = True
            self._expire_pending()
            self._drop()
            self._cancel_pair()
            self.secret = None
            self.used.clear()
            if self.on_end:
                self.on_end()
                self.on_end = None

    def tick(self):
        with self.lock:
            t = self.now()
            if self.ended or t >= self.until:
                self.end()
                return
            if self.provisional is not None and t >= self.provisional:
                self._expire_pending()
            if t >= self.pair_until:
                self._cancel_pair()
            if self.token and (
                t >= self.expires or t - self.beat >= 30 or t - self.last >= 300
            ):
                self._drop()
            self.views = {k: v for k, v in self.views.items() if v > t}
            self.used = {k: v for k, v in self.used.items() if v > t}

    @locked
    def pair(self):
        if self.phone or self.code or self.match:
            raise Denied(409)
        self.code = f"{secrets.randbelow(10**10):010d}"
        self.registration = secrets.token_urlsafe()
        self.pair_until = self.now() + 90
        self.failures = 0
        return self.code

    @locked
    def options(self):
        if self.phone:
            body = struct.pack(">d", self.now() + 30) + secrets.token_bytes(32)
            challenge = unlock.encode(body + hmac.digest(self.secret, body, "sha256"))
            return {"id": self.phone.id, "challenge": challenge}
        if self.candidate:
            return {"challenge": self.registration}
        if not self.code:
            raise Denied(404)
        return {"challenge": self.registration}

    @locked
    def register(self, code, data):
        if not self.code:
            raise Denied(404)
        if (
            not isinstance(code, str)
            or len(code) != 10
            or not code.isascii()
            or not code.isdigit()
        ):
            raise Denied()
        try:
            if not same(code, self.code):
                raise ValueError()
            candidate = unlock.register(data, self.rp, self.origin, self.registration)
        except ValueError, RecursionError:
            self.failures += 1
            if self.failures >= 100:
                self._cancel_pair()
            raise Denied() from None
        self.tick()
        if not self.code:
            raise Denied()
        self.code = None
        self.candidate = candidate
        self.match = secrets.token_hex(4)
        return self.match

    @locked
    def confirm(self, match):
        if not self.candidate or not same(match, self.match):
            self._cancel_pair()
            raise Denied()
        if self.store.load() is not None:
            self.end()
            raise Denied(410)
        self.provisional = self.now() + 90
        self.phone = self.candidate
        self._cancel_pair()

    def _limit(self, q, n):
        t = self.now()
        while q and t - q[0] >= 60:
            q.popleft()
        if len(q) >= n:
            raise Denied(429)
        q.append(t)

    @locked
    def login(self, challenge, data):
        if (
            not self.phone
            or not isinstance(challenge, str)
            or not challenge.isascii()
            or len(challenge) > 180
            or challenge in self.used
        ):
            raise Denied()
        try:
            raw = unlock.decode(challenge, 72)
        except ValueError:
            raise Denied() from None
        body, tag = raw[:40], raw[40:]
        if not secrets.compare_digest(tag, hmac.digest(self.secret, body, "sha256")):
            raise Denied()
        deadline = struct.unpack(">d", body[:8])[0]
        if self.now() >= deadline:
            raise Denied()
        try:
            updated = unlock.verify(data, self.phone, self.origin, challenge)
        except ValueError, RecursionError:
            raise Denied() from None
        self._limit(self.logins, 30)
        if self.store.load() != (None if self.provisional else self.phone):
            self.end()
            raise Denied()
        if self.now() >= min(deadline, self.until, self.provisional or self.until):
            raise Denied()
        if self.provisional or updated != self.phone:
            self.store.save(updated)
        self.provisional = None
        self.phone = updated
        t = self.now()
        if t >= min(deadline, self.until):
            raise Denied()
        self.used[challenge] = deadline
        self._drop()
        self.token = secrets.token_urlsafe()
        self.unlock_number += 1
        self.last = self.beat = t
        self.expires = t + 1800
        return self.token

    def _check(self, token):
        if not self.token or not same(token, self.token):
            raise Denied()

    @locked
    def close(self, token):
        self._check(token)
        self._drop()

    @locked
    def heartbeat(self, token):
        self._check(token)
        try:
            current = self.store.load()
        except PermissionError:
            time.sleep(0.05)
            current = self.store.load()
            self.tick()
            self._check(token)
        if current != self.phone:
            self.end()
            raise Denied(410)
        self.beat = self.now()

    @locked
    def begin(self, token, *, polling=False, stop=False):
        self._check(token)
        if stop:
            self._limit(self.stops, 6)
        else:
            if len(self.views) >= 2:
                raise Denied(429)
            self._limit(self.calls, 60)
        now = self.now()
        if not polling:
            self.last = now
        ticket = secrets.token_urlsafe()
        self.views[ticket] = min(now + 10, self.until, self.expires)
        return ticket, self.views[ticket]

    @locked
    def commit(self, ticket, action):
        """Order a short mutation against revocation, after slow file checks."""
        if self.views.get(ticket, 0) <= self.now():
            raise Denied(503)
        action()

    @locked
    def finish(self, ticket):
        if self.views.pop(ticket, 0) <= self.now():
            raise Denied(503)
