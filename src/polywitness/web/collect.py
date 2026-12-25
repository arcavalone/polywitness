"""One wallet collection at a time, started from the local page and never on its own."""

import ipaddress
import secrets
import shutil
import threading
import traceback
from contextvars import Context
from urllib.parse import urlsplit

from ..http import RemoteError, ReplyTooLarge, Urllib
from ..wallet.client import PolymarketClient
from ..wallet.collector import (
    FILES,
    HISTORIES,
    WALK_VERSION,
    collect,
    directory,
    local_files,
    read,
)
from ..wallet.lock import forget

DISK_FLOOR = 1_000_000_000
STOP_WAIT = 12
RESUMABLE = (None, "cursor_refused", "history_shifted")
ROUTES = ("/api/collect", "/api/collect/start", "/api/collect/stop")


class Stopped(Exception):
    """Neither an OSError nor a ValueError, which the client or collector would handle."""


class LowDisk(Exception):
    pass


class Refused(Exception):
    pass


def loopback(name):
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def rejection(headers, key, posting):
    """Say why a collection request is refused, or return None. The body is never read."""
    sent = headers.get_all("X-Collect-Key", [])
    if len(sent) != 1 or not secrets.compare_digest(
        sent[0].encode("utf8", "replace"), key.encode()
    ):
        return "Open the link that the dashboard printed in the terminal."
    host = headers.get("Host", "")
    if not loopback(urlsplit("//" + host).hostname or ""):
        return "Collection works only from this computer."
    if posting:
        if [origin.lower() for origin in headers.get_all("Origin", [])] != [
            "http://" + host.lower()
        ]:
            return "Collection works only from the dashboard page."
        if headers.get("Transfer-Encoding") or headers.get("Content-Length", "0") != "0":
            return "Collection requests carry no body."
    return None


def saved_state(path):
    """Name what a collection of this folder would do now."""
    if not any(local_files(path)):
        return "new"
    try:
        meta = read(path, "meta")
        if meta["walk"] != WALK_VERSION:
            return "rebuild"
        if meta["complete"] is True:
            return "refresh"
        histories = [meta[name] for name in HISTORIES]
        done = all(
            item["complete"] is True or item.get("reason") not in RESUMABLE
            for item in histories
        )
    except OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError:
        return "rebuild"
    return "retry" if done else "resume"


class Reader(PolymarketClient):
    """Check for a stop before every request. Every page read so far is already saved."""

    def __init__(self, job, transport):
        self.job = job
        self.wire = transport
        super().__init__(transport=self, sleep=self.pause)

    def request(self, url, body=None, timeout=10):
        job = self.job
        if job.stop.is_set():
            raise Stopped
        if shutil.disk_usage(job.path).free < DISK_FLOOR:
            raise LowDisk
        job.venue_failed = False
        job.requests += 1
        try:
            return self.wire.request(url, body, timeout)
        except OSError:
            job.venue_failed = True
            raise

    def pause(self, seconds):
        # The venue can ask for a wait of several minutes.
        self.job.waiting = True
        self.job.stop.wait(seconds)
        self.job.waiting = False

    def page(self, endpoint, *args, **params):
        self.job.stage = endpoint
        rows, following = super().page(endpoint, *args, **params)
        self.job.rows += len(rows)
        return rows, following

    def events(self, slug):
        self.job.stage = "events"
        return super().events(slug)

    def markets(self, ids):
        self.job.stage = "markets"
        return super().markets(ids)


class Job:
    def __init__(self, address, path):
        self.address = address
        self.path = path
        self.stop = threading.Event()
        self.state = "running"
        self.problem = None
        self.stage = None
        self.requests = self.rows = 0
        self.waiting = self.venue_failed = False

    def view(self):
        running = self.state == "running"
        return dict(
            address=self.address,
            state="stopping" if running and self.stop.is_set() else self.state,
            problem=self.problem,
            stage=self.stage,
            requests=self.requests,
            rows=self.rows,
            waiting=self.waiting,
        )


def outcome(meta, venue_failed):
    """Turn a collector receipt into an end state the page can explain."""
    if meta["complete"]:
        return "complete", None
    if meta.get("reason") == "recovery_failed":
        return "failed", "venue" if venue_failed else "files"
    for name in HISTORIES:
        reason = meta[name].get("reason")
        if not meta[name]["complete"] and reason in RESUMABLE:
            return "paused", reason
    reasons = (meta[name].get("reason") for name in FILES if not meta[name]["complete"])
    return "incomplete", next(filter(None, reasons), None)


class Collections:
    def __init__(self, root, audits, page_size, max_pages, transport=None):
        self.root = root
        self.audits = audits
        self.budget = page_size, max_pages
        self.transport = transport or Urllib()
        self.key = secrets.token_urlsafe(32)
        self.job = None
        self.thread = None

    def holds(self, path):
        """Call with the audit lock held."""
        return self.job is not None and self.job.state == "running" and self.job.path == path

    def status(self, address=None):
        with self.audits.lock:
            answer = dict(job=self.job.view() if self.job else None)
            if address:
                # The page asks every second during a run. On Windows an open reader could
                # block a checkpoint, here or in a command-line collector.
                busy = self.job is not None and self.job.state == "running"
                path = directory(self.root, address)
                answer["next"] = None if busy else saved_state(path)
            return answer

    def start(self, address, expected):
        path = directory(self.root, address)
        with self.audits.lock:
            if self.job is not None and self.job.state == "running":
                raise Refused("A collection is already running.")
            # A stale tab must not turn a finished collection into a full refresh.
            if saved_state(path) != expected:
                raise Refused("The saved files changed since this page loaded them.")
            job = Job(path.name, path)
            thread = threading.Thread(target=Context().run, args=(self.run, job), daemon=True)
            thread.start()
            self.job, self.thread = job, thread

    def stop(self):
        job = self.job
        if job is not None:
            job.stop.set()

    def close(self):
        self.stop()
        if self.thread is not None:
            self.thread.join(STOP_WAIT)

    def run(self, job):
        state, problem = "failed", "unexpected"
        try:
            state, problem = self.collect(job)
        finally:
            with self.audits.lock:
                job.state, job.problem = state, problem

    def collect(self, job):
        # An audit that began earlier may still have the saved files open.
        while True:
            with self.audits.lock:
                if job.path not in self.audits.active:
                    break
            if job.stop.wait(0.05):
                return "stopped", None
        try:
            forget(job.path)
            client = Reader(job, self.transport)
            meta = collect(self.root, job.address, client, *self.budget)
            return outcome(meta, job.venue_failed)
        except Stopped:
            return "stopped", None
        except LowDisk:
            return "failed", "disk"
        except BlockingIOError:
            return "failed", "busy"
        except RemoteError, ReplyTooLarge, ValueError:
            return "failed", "venue"
        except OSError:
            return "failed", "venue" if job.venue_failed else "files"
        except Exception:
            # The page shows a fixed sentence. The details belong in the terminal.
            traceback.print_exc()
            return "failed", "unexpected"
