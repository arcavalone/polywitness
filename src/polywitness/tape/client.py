import threading
import time
from collections import deque
from concurrent.futures import Future
from contextvars import Context
from io import BufferedReader
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from ..http import Urllib, time_left
from .api import ROUTES, depth_limit
from .recorder import DECODE_ERRORS, InvalidRecording, decode_reason, stamp, transient_read
from .ring import unavailable


class Client:
    def __init__(self, url, transport=None):
        parts = urlsplit(url)
        if (
            parts.scheme != "http"
            or parts.hostname not in ("localhost", "127.0.0.1", "::1", "tape")
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
            or parts.username is not None
        ):
            raise ValueError("expected local tape URL")
        self.url = url.rstrip("/")
        self.transport = transport or Urllib()

    def get(self, route, params=None, *, on_response=None):
        if route not in ROUTES:
            raise ValueError("unknown tape route")
        response = self.transport.request(
            self.url + "/" + route + "?" + urlencode(params or {}), timeout=time_left(3)
        )
        if on_response is not None:
            on_response()
        return response.json()


STATE_LIMIT = 4096
TRADE_LIMIT = 50000
# Seconds after one look at a recording before the next. A look that took
# longer earns a longer pause, so following costs a fraction of one core.
REFRESH_SECONDS = 2
REFRESH_SHARE = 4
REFRESH_LIMIT = 60
# Seconds a dashboard request waits for new rows before using the saved ones.
PATIENCE = 1


class Catalogue:
    """What the rows of a recording say about its assets, trades and times."""

    def __init__(self):
        self.start = None
        self.end = None
        self.assets = {}
        # Keep both sets whole. A resolution can arrive before or after the doubt.
        self.resolved = set()
        self.unknown = set()
        self.states = {}
        self.trades = deque(maxlen=TRADE_LIMIT)
        self.truncated = False

    def _seen(self, first, last):
        # Rows can be out of order, after a clock change or in a merged file.
        self.start = first if self.start is None else min(self.start, first)
        self.end = last if self.end is None else max(self.end, last)

    def _append(self, log, items):
        self.truncated |= len(log) + len(items) > log.maxlen
        log.extend(items)

    def _changes(self, asset, items):
        self._append(self.states.setdefault(asset, deque(maxlen=STATE_LIMIT)), items)

    def add(self, row):
        t, kind, asset = row["t"], row["type"], row.get("asset")
        self._seen(t, t)
        if kind == "checkpoint":
            book = row["book"]
            self.assets[asset] = book["meta"]
            if book.get("resolution_unknown"):
                self.unknown.add(asset)
            if book.get("resolved"):
                self.resolved.add(asset)
        if kind == "event":
            event = row["event"]
            if event["kind"] == "metadata":
                self.assets[asset] = event["meta"]
            if event["kind"] == "market_resolved":
                self.resolved.add(asset)
            if event["kind"] == "resolution_unknown":
                self.unknown.add(asset)
            if event["kind"] == "last_trade_price":
                self._append(self.trades, [{**event, "t": t}])
            if row.get("state") != row.get("previous"):
                self._changes(asset, [(t, row["state"])])

    def extend(self, later):
        """Add the rows of a later part, with the same result as one read."""
        if later.end is None:
            return
        self._seen(later.start, later.end)
        self.assets.update(later.assets)
        self.resolved |= later.resolved
        self.unknown |= later.unknown
        for asset, log in later.states.items():
            self._changes(asset, log)
        self._append(self.trades, later.trades)
        self.truncated |= later.truncated


def listing(root):
    """Each hour file with its size, modification time and identity."""
    from .recorder import segments

    for remaining in reversed(range(3)):
        try:
            return measured(root, segments(root))
        except FileNotFoundError:
            # An hour moved into the archive between the two searches.
            if not remaining:
                raise


def measured(root, paths):
    found = []
    for path in paths:
        try:
            info = path.stat()
        except FileNotFoundError:
            # Both searches can find an hour that moved between them.
            if archived(root, path) not in paths:
                raise
            continue
        found.append((path, (info.st_size, info.st_mtime_ns, info.st_ino)))
    return found


def archived(root, path):
    return Path(root) / "archive" / Path(*path.parts[-5:])


def marks(files):
    return [mark for _, mark in files]


def identify(path):
    from .repair import PENDING
    from .replay import with_pending

    source = stamp(path)
    try:
        return with_pending(path, source)
    except DECODE_ERRORS as exc:
        if transient_read(exc):
            raise
        # An unreadable repair marker. It can change without its hour.
        marker = path.with_name(PENDING)
        raise InvalidRecording((marker, stamp(marker)), decode_reason(exc)) from exc


class Recording:
    """Local source with a catalogue that follows a growing recording."""

    def __init__(self, root, *, index=None, index_mode="auto"):
        from .replay import Replay

        self.root = root
        self.replay = Replay(root, index=index, index_mode=index_mode)
        self.lock = threading.Lock()
        # The refresh in progress, and when it began.
        self.loading = None
        self.began = 0
        # When to look again, and when to read everything again.
        self.due = 0
        self.again = 0
        # The damage found by the last read, by file identity, and the files before it.
        self.failed = None
        self.before = []
        self.catalogue = None
        # Every file in the catalogue, in reading order, and the bytes of the
        # newest one that were read. Only the refresh uses these.
        self.files = []
        self.view = None

    def _added(self, current):
        """Where to continue, or None to read everything again."""
        from .replay import prefix_digest

        known = len(self.files)
        if self.catalogue is None or known > len(current):
            return None
        # Moving an hour into the archive keeps its mark.
        *older, last = marks(self.files)
        if older != marks(current[: known - 1]):
            return None
        path, mark = current[known - 1]
        if mark == last:
            return known, ()
        # Only the newest file may grow. The rows already read must be the same.
        with path.open("rb") as raw:
            digest = prefix_digest(raw, self.view.boundary)
        if digest is None or digest.hexdigest() != self.view.sha256:
            return None
        return known - 1, (self.view.boundary, digest)

    def _read(self, path, resume, catalogue):
        """Read the complete rows of one file, as far as they are written now."""
        from .recorder import read
        from .replay import BLOCK, Sealed, SegmentMoved, sealed_read

        try:
            source = identify(path)
        except FileNotFoundError:
            path = archived(self.root, path)
            source = identify(path)
        sealed = Sealed(path, source, *resume)
        try:
            with sealed_read(path, source, sealed), BufferedReader(sealed, BLOCK) as stream:
                for row in read(path, raw=stream):
                    catalogue.add(row)
        except SegmentMoved as exc:
            raise BlockingIOError("The recording changed while it was read") from exc
        except DECODE_ERRORS as exc:
            if transient_read(exc):
                if type(exc) is OSError and exc.errno is None:
                    # Unclassified stream failures get the same structured
                    # response, without poisoning the identity cache.
                    raise InvalidRecording() from exc
                raise
            raise InvalidRecording((path, source[:4]), decode_reason(exc)) from exc
        # Only a file read to its end can be skipped while it stays the same.
        return path, sealed.boundary == source[0], sealed.view()

    def index(self):
        """Look for new rows. False if a full read is needed but not yet due."""
        current = listing(self.root)
        added = self._added(current)
        whole = added is None
        first, resume = (0, ()) if whole else added
        if whole and self.catalogue is not None:
            # A repair is looked at soon. It must not be reported as damage for long.
            if self.failed is None and time.monotonic() < self.again:
                return False
            # This can take minutes. Callers use the last answer meanwhile.
            self.loading.set_result(self.failed)
        try:
            self._extend(current, first, resume, whole)
        finally:
            if whole:
                now = time.monotonic()
                self.again = now + REFRESH_SHARE * (now - self.began)
        return True

    def _extend(self, current, first, resume, whole):
        # Read privately so callers cannot observe a partial catalogue.
        later = Catalogue()
        files, view = self.files[:first], self.view
        for n, (path, mark) in enumerate(current[first:], first):
            self.before = marks(current[:n])
            path, ended, view = self._read(path, resume, later)
            # The mark is older than the read, so a later change is always seen.
            files.append((path, mark if ended else None))
            resume = ()
        if whole and later.end is None:
            with self.lock:
                self.catalogue = None
            raise ValueError("empty recording")
        with self.lock:
            if whole:
                self.catalogue = later
            else:
                self.catalogue.extend(later)
        self.files, self.view = files, view

    def _failed(self, ready, exc):
        with self.lock:
            self.loading = None
        if not ready.done():
            ready.set_exception(exc)

    def _build(self, ready):
        # Damage stays until a later read succeeds.
        failed = self.failed
        try:
            if self.index():
                failed = None
        except Exception as exc:
            if isinstance(exc, InvalidRecording) and exc.source is not None:
                failed = (*exc.source, exc.reason, self.before)
            elif self.catalogue is None or not (
                transient_read(exc) or isinstance(exc, InvalidRecording)
            ):
                return self._failed(ready, exc)
            # Otherwise a file was busy or moving. Keep the saved rows.
        now = time.monotonic()
        pause = max(REFRESH_SECONDS, REFRESH_SHARE * (now - self.began))
        with self.lock:
            self.failed = failed
            self.due = now + min(pause, REFRESH_LIMIT)
            self.loading = None
        if not ready.done():
            ready.set_result(failed)

    def _unchanged(self, failed):
        # Damage in an earlier file would be reported first.
        path, previous, _, before = failed
        try:
            return (
                stamp(path) == previous and marks(listing(self.root)[: len(before)]) == before
            )
        except OSError:
            return False

    def ensure_index(self):
        # Share a single scan across callers, even when the first caller's
        # deadline expires before publication.
        with self.lock:
            ready = self.loading
            saved = self.catalogue is not None
            leader = ready is None
            if leader:
                if self.failed is not None:
                    if self._unchanged(self.failed):
                        raise InvalidRecording(reason=self.failed[2])
                elif saved and time.monotonic() < self.due:
                    return
                self.began = time.monotonic()
                self.loading = ready = Future()
            patience = self.began + PATIENCE - time.monotonic()
        if leader:
            # Waiters can observe their own deadline during thread startup.
            try:
                worker = threading.Thread(
                    target=Context().run, args=(self._build, ready), daemon=True
                )
                worker.start()
            except Exception as exc:
                self._failed(ready, exc)
        left = time_left()
        if saved and left is not None:
            left = max(0, min(left, patience))
        try:
            failed = ready.result(timeout=left)
        except TimeoutError:
            if not saved:
                raise
            # The refresh can finish just as the wait ends.
            failed = ready.result() if ready.done() else self.failed
        if failed is not None:
            raise InvalidRecording(reason=failed[2])

    def get(self, route, params=None):
        params = params or {}
        asset = params.get("asset", "")
        levels = depth_limit(params)
        if route == "book_at":
            return self.replay.at(asset, int(params["t"]), levels)
        self.ensure_index()
        # A refresh adds to these containers. Copy what leaves the lock.
        with self.lock:
            seen = self.catalogue
            if seen is None:
                raise ValueError("empty recording")
            end = seen.end
            if route == "health":
                answer = dict(
                    source="recording",
                    first_ms=seen.start,
                    last_ms=end,
                    assets=len(seen.assets),
                    catalogue_truncated=seen.truncated,
                )
            elif route == "markets":
                return {"assets": dict(seen.assets)}
            elif route == "resolved":
                if seen.unknown - seen.resolved:
                    return unavailable(end, "resolution_unknown")
                return sorted(seen.resolved)
            elif route == "trades":
                return [r for r in seen.trades if not asset or r["asset_id"] == asset]
            elif route == "states":
                return {a: list(log) for a, log in seen.states.items()}
            elif route != "book":
                raise ValueError("unknown route")
        if route == "book":
            return self.replay.at(asset, end, levels)
        return dict(answer, **self.replay.health())


def source(url, recording, *, index=None, index_mode="auto"):
    if url:
        return Client(url)
    if recording:
        return Recording(recording, index=index, index_mode=index_mode)
    return None
