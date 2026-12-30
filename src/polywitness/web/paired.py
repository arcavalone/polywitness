"""Window-scoped extras for the authenticated phone adapter."""

import json
import re
import secrets
import threading
import time
from contextvars import Context

from ..http import request_deadline
from ..paths import replay_cache
from ..tape import index
from ..tape.client import Recording, listing
from ..wallet.collector import (
    RECORDS,
    SNAPSHOTS,
    check_snapshot_targets,
    checkpoint_data,
    directory,
    file_for,
    local_files,
    retry_backup,
    retry_hash,
    retry_plan,
)
from ..wallet.normalize import normalize_address
from . import saved
from .collect import PhoneBudget, Refused

REPLAY = {"/api/paired/recording": set(), "/api/paired/book": {"asset", "t"}}
CONTROL = {
    "/api/paired/status": set(),
    "/api/paired/start": {"expected", "confirmation"},
    "/api/paired/stop": set(),
}
STARTABLE = ("new", "resume", "retry")


class Changed(Exception):
    pass


class RecordingView:
    """Complete all catalogue work before opening the window. Never auto-index."""

    def __init__(self, root, settings):
        self.root = root.resolve(strict=True)
        if not self.root.is_dir() or settings["replay_index_mode"] == "off":
            raise ValueError("Recording or indexing unavailable")
        self.files = listing(self.root)
        if not self.files:
            raise ValueError("Empty recording")
        self.changed = threading.Event()
        time.sleep(5)
        cache = replay_cache(self.root, settings["replay_index"])
        try:
            self.check()
            hours = index.verify(
                self.root,
                cache,
                progress=lambda hour: print(f"Checking {hour} UTC", flush=True),
            )["hours"]
            for path, _ in self.files:
                year, month, day, hour = path.parts[-5:-1]
                key = f"{year}-{month}-{day}T{hour}"
                if key not in hours or not index.closed(index.parse(key)):
                    raise ValueError("Missing closed hour")
            print("Reading the recording catalogue…", flush=True)
            self.source = Recording(self.root, index=cache, index_mode="manual")
            self.source.ensure_index()
            self.check()
        except Changed as exc:
            raise ValueError("Recording changed") from exc
        catalogue = self.source.catalogue
        self.first, self.last = catalogue.start, catalogue.end
        self.assets = {
            asset: " · ".join(str(meta.get(k) or "")[:256] for k in ("title", "outcome"))
            for asset, meta in catalogue.assets.items()
        }
        if not self.assets:
            raise ValueError("No recorded outcomes")
        if len(json.dumps(self.read({})).encode()) > saved.LIMIT:
            raise ValueError("Outcome list too large")

    def check(self):
        try:
            if not self.changed.is_set() and self.files == listing(self.root):
                return
        except OSError:
            pass
        self.changed.set()
        raise Changed

    def read(self, params, deadline=None):
        self.check()
        if not params:
            return dict(first=self.first, last=self.last, assets=self.assets)
        asset, when = params["asset"], params["t"]
        if asset not in self.assets or not re.fullmatch("[0-9]{1,14}", when):
            raise ValueError
        t = int(when)
        if not self.first <= t <= self.last:
            raise ValueError
        token = request_deadline.set(deadline)
        try:
            book = self.source.get("book_at", dict(asset=asset, t=t, levels=12))
        finally:
            request_deadline.reset(token)
            self.check()
        return {key: book[key] for key in ("t", "state", "bids", "asks") if key in book}


def problem(status, reason, message):
    return status, json.dumps(dict(reason=reason, error=message)).encode(), "application/json"


def file_stamp(folder):
    entries = []
    paths = list(local_files(folder))
    backup = retry_backup(folder)
    if backup:
        paths.append(backup / "plan.json")
        paths.extend(folder / f"{name}.json" for name in (*SNAPSHOTS, "meta"))
    for path in paths:
        if not path.exists():
            continue
        stat = path.stat()
        entries.append((path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino))
    return tuple(entries)


class CheckpointCheck:
    """One read-only scan per file generation, independent of request timeouts."""

    def __init__(self, folder, stamp):
        self.stamp = stamp
        self.valid = False
        self.thread = threading.Thread(
            target=Context().run, args=(self.scan, folder), daemon=True
        )
        self.thread.start()

    def scan(self, folder):
        try:
            backup = retry_backup(folder)
            if backup:
                plan = retry_plan(backup)
                if not plan or any(
                    retry_hash(folder / name) not in pair for name, pair in plan.items()
                ):
                    return
            meta = checkpoint_data(folder)
            if not meta:
                return
            # Partial lookups can include estimates outside the returned count.
            # Check the saved bytes even when a count comparison is inapplicable.
            for name in RECORDS:
                item = meta[name]
                if not item["complete"] and "sha256" in item:
                    if retry_hash(file_for(folder, name)) != item["sha256"]:
                        return
            self.valid = True
        except OSError:
            # A sharing conflict can clear without changing the file stamp.
            self.valid = None
        except ValueError, KeyError, TypeError, RecursionError, OverflowError:
            self.valid = False


class Window:
    def __init__(self):
        self.replay = self.worker = None
        self.lock = threading.Lock()
        self.confirmation = None
        self.scan = None

    def enable_collection(self, dashboard, address, settings, transport=None):
        if dashboard.demo:
            raise ValueError("Collection is unavailable in demo mode")
        self.address = normalize_address(address)
        self.worker = dashboard.allow_collection(
            settings["page_size"], settings["max_pages"], transport
        )

    def mode(self):
        return dict(recording=bool(self.replay), collection=bool(self.worker))

    def paths(self):
        return (REPLAY if self.replay else {}) | (CONTROL if self.worker else {})

    def idle(self):
        folder = directory(self.worker.root, self.address)
        if saved.collecting(folder):
            self.confirmation = None
            raise Refused
        expected = self.worker.status(self.address)["next"]
        if expected in ("resume", "retry"):
            stamp = file_stamp(folder)
            if self.scan is None or self.scan.stamp != stamp:
                self.confirmation = None
                if self.scan and self.scan.thread.is_alive():
                    return "checking"
                self.scan = CheckpointCheck(folder, stamp)
                self.scan.thread.join(0.15)
            if self.scan.thread.is_alive() or stamp != file_stamp(folder):
                return "checking"
            if self.scan.valid is None:
                self.scan = None
                self.confirmation = None
                raise OSError("Saved files temporarily unavailable")
            if not self.scan.valid:
                return "rebuild"
        return expected

    def control(self, path, params, session, ticket):
        with self.lock:
            worker = self.worker
            unlock = session.unlock_number
            if path.endswith("/start"):
                expected = params["expected"]
                if (
                    worker.job
                    or expected not in STARTABLE
                    or self.idle() != expected
                    or self.confirmation != (unlock, expected, params["confirmation"])
                ):
                    raise Refused
                check_snapshot_targets(directory(worker.root, self.address))
                worker.start(
                    self.address,
                    expected,
                    budget=PhoneBudget(session.until),
                    commit=lambda action: session.commit(ticket, action),
                )
                self.confirmation = None
            elif path.endswith("/stop"):
                session.commit(ticket, worker.stop)
                self.confirmation = None
            job = worker.status()["job"]
            if job:
                return dict(
                    address=self.address,
                    state=job["state"],
                    rows=job["rows"],
                    requests=job["requests"],
                    limited=job["problem"] == "limit",
                    computer_only=job["problem"] == "stale",
                    **({"snapshot_kept": True} if job["problem"] == "snapshot_kept" else {}),
                )
            expected = self.idle()
            data = dict(address=self.address, state="idle", expected=expected)
            if expected in STARTABLE:
                nonce = (
                    self.confirmation[2]
                    if self.confirmation and self.confirmation[:2] == (unlock, expected)
                    else secrets.token_urlsafe()
                )
                self.confirmation = (unlock, expected, nonce)
                data["confirmation"] = nonce
            return data

    def reply(self, path, params, wallet, deadline, session, ticket):
        if (
            wallet
            or params.keys() != self.paths().get(path)
            or any(not isinstance(v, str) or len(v) > 256 for v in params.values())
        ):
            return saved.error(400)
        if time.monotonic() >= deadline:
            return saved.error(503)
        try:
            if path in REPLAY:
                data = self.replay.read(params, deadline)
            else:
                data = self.control(path, params, session, ticket)
            body = json.dumps(data, allow_nan=False).encode()
            if len(body) > saved.LIMIT:
                return saved.error(413)
            if time.monotonic() >= deadline:
                return saved.error(503)
            return 200, body, "application/json"
        except Changed:
            return problem(
                409, "recording_changed", "Recording changed. Restart the phone window."
            )
        except Refused:
            return problem(409, "stale", "Collection status changed. Check it again.")
        except ValueError, KeyError, TypeError:
            return saved.error(400)
        except OSError, RuntimeError:
            return problem(503, "busy", "The computer could not complete this request.")
