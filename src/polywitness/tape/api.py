"""Read-only tape routes with admission before request thread creation."""

import ipaddress
import json
import os
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from ..config import check_bind
from .ring import unavailable

ROUTES = {"health", "book", "book_at", "trades", "states", "markets", "resolved"}


def depth_limit(params):
    value = params.get("levels", 100)
    if type(value) not in (int, str):
        raise ValueError("levels")
    levels = int(value)
    if not 1 <= levels <= 10000:
        raise ValueError("levels")
    return levels


class API:
    def __init__(self, tape, replay=None):
        self.tape = tape
        self.replay = replay

    def get(self, route, params):
        tape = self.tape
        asset = params.get("asset", params.get("token_id", ""))
        levels = depth_limit(params)
        if route == "book_at":
            t = int(params["t"])
            answer = tape.at(asset, t, levels)
            if (
                answer.get("reason") == "aged_out"
                and self.replay
                and tape.cfg["recorder_fallback"]
            ):
                return self.replay.at(asset, t, levels)
            return answer
        index_health = self.replay.health() if route == "health" and self.replay else {}
        with tape.lock:
            if route == "health":
                return {
                    **tape.health(),
                    **index_health,
                    "recorder": tape.recorder.status()
                    if hasattr(tape.recorder, "status")
                    else None,
                }
            if route == "markets":
                return {
                    "assets": {
                        a: b.meta.copy() for a, b in tape.books.items() if a not in tape.retired
                    },
                    "markets": dict(tape.markets),
                }
            if route == "resolved":
                if any(b.resolution_unknown for b in tape.books.values()):
                    return unavailable(tape.applied, "resolution_unknown")
                return [a for a, b in tape.books.items() if b.resolved]
            if route not in ("book", "trades", "states"):
                raise KeyError(route)
            now = tape.query_time()
            if now is None:
                return unavailable(tape.clock(), "reader_backlog")
            if route == "book":
                if asset not in tape.books:
                    return {"state": "unknown_asset"}
                return tape.books[asset].view(now, levels)
            start = int(params.get("from", now - tape.ring.window))
            end = int(params.get("to", now))
            if start < now - tape.ring.window:
                return unavailable(start, "aged_out")
            if route == "trades":
                return [
                    r
                    for r in tape.trades
                    if (not asset or r["asset_id"] == asset) and start <= r["t"] <= end
                ]
            return {
                a: [(t, state) for t, state in log.changes if start <= t <= end]
                for a, log in tape.ring.status.items()
                if not asset or a == asset
            }


def send(handler, data, status=200, mime="application/json"):
    payload = data if isinstance(data, bytes) else json.dumps(data, allow_nan=False).encode()
    handler.send_response(status)
    text = "" if mime.startswith("image/") else "; charset=utf-8"
    handler.send_header("Content-Type", mime + text)
    handler.send_header("Content-Length", str(len(payload)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    handler.wfile.write(payload)


def allowed_host(value):
    match = re.fullmatch(
        r"([\w-]+(?:\.[\w-]+)*|\[[0-9a-fA-F:.]+\])(?::([0-9]{1,5}))?", value, re.ASCII
    )
    if not match or int(match[2] or 0) > 65535:
        return False
    name = match[1].lower()
    try:
        if name.startswith("["):
            ipaddress.IPv6Address(name[1:-1])
        elif "." in name and not name.endswith(".localhost"):
            ipaddress.IPv4Address(name)
    except ValueError:
        return False
    return True


class Handler(BaseHTTPRequestHandler):
    server_version = "polywitness"
    deadline_error = "busy"

    @classmethod
    def check(cls):
        """Called once before a server starts. A subclass may refuse its settings here."""

    def log_message(self, *args):
        pass

    def parse_request(self):
        if not super().parse_request():
            return False
        try:
            urlsplit(self.path)
        except ValueError:
            send(self, {"error": "invalid address"}, 400)
            return False
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or not allowed_host(hosts[0]):
            send(self, {"error": "invalid host"}, 400)
            return False
        # Another website or local port cannot read a reply, but could keep the server
        # busy. Following a link to either page still works.
        if (
            self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")
            and (page := self.path.partition("?")[0]) != "/"
            and page != "/overview"
        ):
            send(self, {"error": "cross-site request"}, 403)
            return False
        return True

    def answer(self, status, result, mime="application/json"):
        with self.response_lock:
            if self.responded:
                return
            self.responded = True
            if time.monotonic() >= self.expires:
                status, result = 503, {"error": self.deadline_error, "reason": "deadline"}
                mime = "application/json"
            try:
                send(self, result, status, mime=mime)
                if status == 503:
                    self.connection.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def do_GET(self):
        parsed = urlsplit(self.path)
        route = parsed.path.removeprefix("/")
        if route not in ROUTES:
            return send(self, {}, 404)
        try:
            params = {k: v[0] for k, v in parse_qs(parsed.query, max_num_fields=16).items()}
        except ValueError:
            return send(self, {"error": "invalid parameters"}, 400)
        self.response_lock = threading.Lock()
        self.responded = False
        self.expires = time.monotonic() + self.server.deadline
        timer = threading.Timer(
            self.server.deadline,
            self.answer,
            args=(503, {"error": "busy", "reason": "deadline"}),
        )
        timer.daemon = True
        timer.start()
        try:
            self.answer(200, self.server.api.get(route, params))
        except ValueError, KeyError, OverflowError:
            self.answer(400, {"error": "invalid parameters"})
        finally:
            timer.cancel()
            timer.join()


class Server(ThreadingHTTPServer):
    request_queue_size = 64
    # On Windows this option lets another program share the port and take requests.
    allow_reuse_address = os.name != "nt"
    deadline = 3

    def __init__(self, address, api, slots=8, handler=Handler):
        check_bind(address[0])
        handler.check()
        self.api = api
        self.slots = threading.BoundedSemaphore(slots)
        super().__init__(address, handler)

    def handle_error(self, request, address):
        # A client that goes away is ordinary. Its traceback would bury the private link.
        if not isinstance(sys.exception(), (ConnectionError, TimeoutError)):
            super().handle_error(request, address)

    def process_request(self, request, address):
        request.settimeout(3)
        if not self.slots.acquire(blocking=False):
            try:
                request.sendall(
                    b"HTTP/1.0 503 Busy\r\nConnection: close\r\nContent-Length: 4\r\n\r\nbusy"
                )
                request.shutdown(socket.SHUT_WR)
                until = time.monotonic() + 0.05
                remaining = 65536
                while remaining > 0 and time.monotonic() < until:
                    request.settimeout(max(0.001, until - time.monotonic()))
                    block = request.recv(min(remaining, 8192))
                    if not block:
                        break
                    remaining -= len(block)
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        super().process_request(request, address)

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()
