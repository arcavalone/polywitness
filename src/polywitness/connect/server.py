"""Private phone adapter. The dashboard itself remains on its original origin."""

import json
import socket
import threading
import time
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .session import Denied
from .unlock import parse

HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
FIELDS = {
    "/options": set(),
    "/register": {"code", "id", "client", "auth", "spki"},
    "/unlock": {"challenge", "id", "client", "auth", "sig"},
    "/heartbeat": set(),
    "/close": set(),
    "/call": {"path", "params", "wallet"},
}
ERRORS = {
    410: ("ended", "The computer ended this window."),
    400: ("bad_request", "Invalid request."),
    401: ("locked", "Unlock your phone again."),
    404: ("closed", "Unavailable."),
    429: ("busy", "Wait a moment and try again."),
    503: ("busy", "The computer is busy."),
}


def result(data, status=200):
    return status, json.dumps(data).encode() if data is not None else b"", "application/json"


def error(code):
    if code not in ERRORS:
        code = 404
    reason, message = ERRORS[code]
    return result(dict(error=message, reason=reason), code)


def dispatch(server, route, token, data):
    s = server.session
    if route not in FIELDS:
        raise Denied(404)
    if (
        type(data) is not dict
        or data.keys() != FIELDS[route]
        or any(not isinstance(v, str) for k, v in data.items() if k != "params")
    ):
        raise Denied(400)
    if route == "/options":
        return result(s.options())
    if route == "/register":
        return result({"match": s.register(data.pop("code"), data)})
    if route == "/unlock":
        with s.lock:
            key = s.login(data.pop("challenge"), data)
            return result(
                dict(token=key, expires_in=max(0, int(min(s.until, s.expires) - s.now())))
            )
    if route == "/heartbeat":
        s.heartbeat(token)
        return result(None, 204)
    if route == "/close":
        s.close(token)
        return result(None, 204)
    path, params, wallet = data["path"], data["params"], data["wallet"]
    if type(params) is not dict or not all(isinstance(v, str) for v in params.values()):
        raise Denied(400)
    if path in server.paths and path in ("/api/paired/status", "/api/paired/stop"):
        ticket, deadline = s.begin(
            token, polling=path.endswith("/status"), stop=path.endswith("/stop")
        )
    else:
        ticket, deadline = s.begin(token)
    try:
        if path not in server.paths:
            raise Denied(404)
        if path.startswith("/api/paired/"):
            response = server.dashboard.paired.reply(path, params, wallet, deadline, s, ticket)
        else:
            response = server.dashboard.reply(path, params, wallet, deadline)
    finally:
        s.finish(ticket)
    return response


class Handler(BaseHTTPRequestHandler):
    def handle(self):
        self.deadline = time.monotonic() + self.server.read_seconds
        self.timer = threading.Timer(self.server.read_seconds, self.cutoff)
        self.timer.daemon = True
        self.timer.start()
        try:
            super().handle()
        finally:
            self.timer.cancel()

    def cutoff(self):
        with suppress(OSError):
            self.request.shutdown(socket.SHUT_RDWR)

    def done_reading(self):
        self.timer.cancel()
        if time.monotonic() >= self.deadline:
            raise Denied(400)

    def log_message(self, *args):
        pass

    def send_error(self, code, *args, **kw):
        self.reply(error(400))

    def reply(self, response):
        self.close_connection = True
        status, body, mime = response
        self.send_response_only(status)
        for k, v in HEADERS.items():
            self.send_header(k, v)
        self.send_header("Connection", "close")
        self.send_header("Content-Type", mime)
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def read(self):
        server = self.server
        h = self.headers
        if (
            h.get_all("Host") != [server.host]
            or "Transfer-Encoding" in h
            or self.requestline.split()[1] != self.path
        ):
            raise Denied(400)
        if server.session.ended:
            raise Denied(410)
        if self.command == "GET":
            if self.path in FIELDS:
                raise Denied(400)
            if self.path not in server.files:
                raise Denied(404)
            self.done_reading()
            return 200, *server.files[self.path]
        if self.path not in FIELDS:
            raise Denied(404)
        if h.get_all("Origin") != [server.session.origin] or h.get_all("Content-Type") != [
            "application/json"
        ]:
            raise Denied(400)
        size = h.get_all("Content-Length", [])
        tokens = h.get_all("X-Polywitness-Session", [])
        if (
            len(tokens) > 1
            or len(size) != 1
            or not size[0].isascii()
            or not size[0].isdigit()
            or not 0 < int(size[0]) <= 16384
        ):
            raise Denied(400)
        body = self.rfile.read(int(size[0]))
        self.done_reading()
        if len(body) != int(size[0]):
            raise Denied(400)
        return dispatch(
            server,
            self.path,
            tokens[0] if tokens else None,
            json.loads(body.decode(), object_pairs_hook=parse),
        )

    def do_GET(self):
        try:
            response = self.read()
        except Denied as exc:
            response = error(exc.status)
        except ValueError, RecursionError, TypeError:
            response = error(400)
        except Exception:
            response = error(503)
        self.reply(response)

    do_POST = do_GET


class Adapter(ThreadingHTTPServer):
    allow_reuse_address = False
    read_seconds = 5

    def process_request(self, request, address):
        request.settimeout(4)
        if self.slots.acquire(False):
            try:
                return super().process_request(request, address)
            except BaseException:
                self.slots.release()
                raise
        try:
            headers = "".join(f"{k}: {v}\r\n" for k, v in HEADERS.items())
            _, body, mime = error(503)
            request.sendall(
                (
                    f"HTTP/1.0 503 Busy\r\n{headers}Content-Type: {mime}\r\nContent-Length: {len(body)}\r\n\r\n"
                ).encode()
                + body
            )
            with suppress(OSError):
                request.shutdown(socket.SHUT_WR)
                until = time.monotonic() + 0.05
                remaining = 65536
                while remaining > 0 and time.monotonic() < until:
                    request.settimeout(max(0.001, until - time.monotonic()))
                    block = request.recv(min(remaining, 8192))
                    if not block:
                        break
                    remaining -= len(block)
        finally:
            self.shutdown_request(request)

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, address):
        pass


def adapter(dashboard, session, host, origin, *, files=None, paths=None):
    if (
        origin != session.origin
        or origin not in ("https://" + host, "http://" + host)
        or (origin.startswith("http:") and host.split(":")[0] != "localhost")
    ):
        raise ValueError("Unexpected phone origin")
    if files is None or paths is None:
        from ..web.server import PHONE_PATHS, phone_files

        files, paths = phone_files(), PHONE_PATHS.copy()
        if hasattr(dashboard, "paired"):
            paths.update(dashboard.paired.paths())
    server = Adapter(("127.0.0.1", 0), Handler)
    server.dashboard, server.session = dashboard, session
    server.slots = threading.BoundedSemaphore(12)
    server.files, server.paths, server.host = files, paths, host
    return server
