"""Cooperative replay with a single admission lock and completed-answer cache."""

import gzip
import hashlib
import io
import json
import logging
import os
import threading
import time
import zlib
from collections import Counter, OrderedDict
from concurrent.futures import Future, wait
from contextlib import ExitStack, closing, contextmanager
from contextvars import Context
from dataclasses import dataclass, field
from pathlib import Path
from stat import S_ISREG

from ..http import time_left
from ..paths import replay_cache
from .book import Book, apply_event, serving_state
from .recorder import (
    DECODE_ERRORS,
    FORMAT_VERSION,
    HOUR,
    MAX_LINE,
    SILENCE_MS,
    Continuity,
    InvalidRecording,
    ReadDeadline,
    change_time,
    decode_reason,
    gap_digest,
    gap_path,
    read,
    segment,
    stamp,
    transient_read,
    verified_gaps,
)
from .repair import MAGIC, is_repair_gap, parse_pending, repair_gap, with_pending
from .ring import unavailable


def locate(root, t):
    for directory in (root, root / "archive"):
        for compressed in (True, False):
            path = segment(directory, t, compressed)
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            if S_ISREG(info.st_mode):
                return path, info
    return None


class SegmentMoved(Exception):
    """An observed hour grew or moved during replay."""


class AdmissionBusy(BlockingIOError):
    """No archive slot or worker is available to start a scan."""


class RecordingError(Exception):
    """A recording's own error met after an index plan, never an index miss.

    The ordinary reader would have read the same bytes in the same way, so
    the error belongs to the request.
    """

    def __init__(self, error):
        super().__init__(error)
        self.error = error


@dataclass
class Observations:
    # Keep evidence across attempts, including failures before stamp returns.
    hours: set = field(default_factory=set)
    gaps: dict = field(default_factory=dict)
    full_gaps: dict = field(default_factory=dict)
    openings: dict = field(default_factory=dict)
    initial_track: bool = False
    inconsistent: bool = False
    # Index plans that stand for the rows of an hour, or of its prefix.
    plans: dict = field(default_factory=dict)
    proof: tuple = ()
    retry_index: bool = False
    outcome: str = "unavailable"
    # The complete prefix each live hour was read to in the current attempt.
    views: dict = field(default_factory=dict)
    # A following hour's scan that is too large to keep after this lookup.
    scan: tuple | None = None

    def size(self):
        evidence = (self.gaps, self.full_gaps, self.openings)
        return sum(len(rows) for kind in evidence for rows in kind.values())

    def record(self, hour, gaps, *, full=False, partial=False):
        # The index knows only backdated gaps. A full read also proves a
        # prefix in that view, even when in-hour rows occur between them.
        if full:
            boundary = hour - hour % HOUR
            self.record(hour, [row for row in gaps if row["start"] < boundary], partial=partial)
        evidence = self.full_gaps if full else self.gaps
        prior = evidence.get(hour, [])
        if partial and prior[: len(gaps)] == gaps:
            return
        if gaps[: len(prior)] != prior:
            # Keep both versions for loss reporting. No later read can
            # restore confidence in the answer for this request.
            self.inconsistent = True
            gaps = prior + gaps
        evidence[hour] = gaps


def source_at(root, t, observed):
    entry = locate(root, t)
    if entry is None:
        return None
    observed.hours.add(t)
    path, info = entry
    try:
        source = with_pending(path, stamp(path, info))
        if len(source) > 4 and path.is_relative_to(root / "archive"):
            raise InvalidRecording()
        return path, source
    except FileNotFoundError:
        # Re-locate once. A vanished dependency without a replacement
        # cannot safely be treated as an initially absent following hour.
        if locate(root, t) is None:
            raise
        raise SegmentMoved(path)


def unchanged(root, sources):
    # Only check metadata for hours the answer depended on. An absent
    # following hour matters too, since it can acquire a backdated gap.
    for when, saved in sources.items():
        entry = locate(root, when)
        if entry is None or saved is None:
            if entry is not saved:
                return False
            continue
        path, info = entry
        old, source = saved
        if path != old or (info.st_size, info.st_mtime_ns, info.st_ino) != source[:3]:
            return False
        try:
            changed = change_time(path, info)
            if with_pending(path, source[:4]) != source:
                return False
        except FileNotFoundError:
            # Archival can move a segment after locate() returned its stat.
            return False
        if changed != source[3]:
            return False
    return True


def check(deadline):
    if time.monotonic() >= deadline:
        raise ReadDeadline


BLOCK = 65536
# Raw bytes held back for one unfinished gzip member before it is passed on
# as the ordinary decoder would. The recorder writes one small member per batch.
MEMBER_LIMIT = 8 * 1024 * 1024
# Gap and opening rows a resumable follower scan may keep.
STATE_LIMIT = 65536


@dataclass(frozen=True)
class View:
    """The complete prefix of a live segment that one read decoded."""

    path: Path
    ino: int
    boundary: int
    sha256: str
    pending: tuple


def prefix_digest(stream, length, check=None):
    digest = hashlib.sha256()
    while length:
        block = stream.read(min(1 << 20, length))
        if not block:
            return None
        digest.update(block)
        length -= len(block)
        if check:
            check()
    return digest


def proof_digest(stream, length, deadline):
    if deadline is None:
        return prefix_digest(stream, length)
    check(deadline)
    return prefix_digest(stream, length, lambda: check(deadline))


def proven(view, deadline=None):
    # The bytes before the boundary are still the ones decoded. Growth,
    # metadata and the bytes after the boundary do not matter. A shorter
    # file has no digest, and a moved one is not proven.
    try:
        with view.path.open("rb") as stream:
            if os.fstat(stream.fileno()).st_ino != view.ino:
                return False
            digest = proof_digest(stream, view.boundary, deadline)
    except FileNotFoundError:
        return False
    return (
        digest is not None
        and digest.hexdigest() == view.sha256
        and with_pending(view.path, ()) == view.pending
    )


class Sealed(io.RawIOBase):
    """Raw bytes of the complete gzip members or lines before a captured size.

    The ordinary decoder reads these bytes, so it sees exactly a copy of the
    file cut after its last complete member. An incomplete last member is
    passed on only when the file is unchanged when the reader reaches it, so
    a torn and finished hour keeps its error. Bytes that can never start
    or continue a member are passed on in full, for the decoder's own error.
    """

    def __init__(self, path, source, start=0, digest=None, deadline=None, mark=None):
        super().__init__()
        # Open on the first read, like the ordinary reader.
        self.raw = None
        self.path = path
        self.source = source
        self.gz = path.suffix == ".gz"
        self.end = source[0]
        self.digest = digest or hashlib.sha256()
        self.deadline = deadline
        self.boundary = start  # passed on and hashed through here
        self.ready = start  # complete through here
        self.scanned = start  # read from the file through here
        self.held = bytearray()  # file bytes from boundary to scanned
        self.member = None
        self.head = b""
        # Zero padding is valid only after a member, as in the gzip module.
        self.padding = start > 0
        self.streaming = False
        self.whole = False
        self.torn = False
        # The digest of the first mark bytes, once they are passed on.
        self.mark = mark
        self.marked = self.digest.hexdigest() if mark == start else None

    def readable(self):
        return True

    def close(self):
        if self.raw is not None:
            self.raw.close()
        super().close()

    def open(self):
        raw = self.path.open("rb")
        try:
            # A shorter file ends early in fill().
            if os.fstat(raw.fileno()).st_ino != self.source[2]:
                raise SegmentMoved(self.path)
            raw.seek(self.scanned)
        except BaseException:
            raw.close()
            raise
        self.raw = raw

    def readinto(self, buffer):
        if self.raw is None:
            self.open()
        while self.ready == self.boundary:
            if self.raw.closed:
                return 0
            if self.scanned == self.end:
                self.finish()
                if self.ready == self.boundary:
                    # Release the file at end of data, as the ordinary
                    # reader does. Windows cannot replace an open file.
                    self.raw.close()
                    return 0
                continue
            self.fill()
        size = min(len(buffer), self.ready - self.boundary)
        buffer[:size] = self.consume(size)
        return size

    def consume(self, size):
        data = self.held[:size]
        cut = -1 if self.mark is None else self.mark - self.boundary
        if 0 < cut <= size:
            self.digest.update(data[:cut])
            self.marked = self.digest.hexdigest()
            self.digest.update(data[cut:])
        else:
            self.digest.update(data)
        del self.held[:size]
        self.boundary += size
        return data

    def fill(self):
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ReadDeadline
        data = self.raw.read(min(BLOCK, self.end - self.scanned))
        if not data:
            raise SegmentMoved(self.path)
        self.held += data
        self.scanned += len(data)
        if self.whole:
            pass
        elif self.gz:
            self.track(data)
            if self.member is not None and self.scanned - self.ready > MEMBER_LIMIT:
                self.streaming = True
        else:
            newline = data.rfind(b"\n")
            if newline >= 0:
                self.ready = self.scanned - len(data) + newline + 1
            if self.scanned - self.ready > MAX_LINE:
                self.whole = True
        if self.whole or self.streaming:
            self.ready = self.scanned

    def track(self, data):
        view = memoryview(data)
        offset = self.scanned - len(data)
        while view:
            if self.member is None:
                if self.padding:
                    rest = bytes(view).lstrip(b"\0")
                    zeros = len(view) - len(rest)
                    if offset == self.boundary:
                        # The decoder skips padding after a member, but a
                        # resumed stream must not start with it. Hash it here.
                        self.consume(zeros)
                        self.ready = self.boundary
                    offset += zeros
                    view = memoryview(rest)
                    if not view:
                        return
                self.member = zlib.decompressobj(31)
                self.head = b""
                self.padding = False
            if len(self.head) < len(MAGIC):
                self.head += bytes(view[: len(MAGIC) - len(self.head)])
                if not MAGIC.startswith(self.head):
                    self.whole = True
                    return
            # With an output limit, input past the end of a member can stay in
            # unconsumed_tail too. Another call would only add it to
            # unused_data again.
            chunk = view
            try:
                while True:
                    self.member.decompress(chunk, BLOCK)
                    chunk = self.member.unconsumed_tail
                    if self.member.eof or not chunk:
                        break
            except zlib.error:
                self.whole = True
                return
            if not self.member.eof:
                return
            rest = len(self.member.unused_data)
            offset += len(view) - rest
            view = view[len(view) - rest :]
            self.ready = offset
            self.member = None
            self.padding = True
            self.streaming = False

    def finish(self):
        # Called when every captured byte is read and none is ready.
        if self.streaming:
            # Part of this member is already decoded. Its error
            # can resolve only if the file grew.
            self.torn = True
        elif self.held and with_pending(self.path, stamp(self.path)) == self.source:
            # A torn final member of an unchanged file keeps its error.
            # Growth before that error is classified still means a retry.
            self.torn = True
            self.whole = True
            self.ready = self.scanned

    def view(self):
        return View(
            self.path, self.source[2], self.boundary, self.digest.hexdigest(), self.source[4:]
        )

    def intact(self):
        # A decode error is the recording's own when the decoded bytes are
        # still the file's, unless only growth can complete a torn member.
        # A vanished file raises FileNotFoundError for the lookup to decide,
        # as an open that loses a race does.
        with self.path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if info.st_ino != self.source[2] or (self.torn and info.st_size > self.end):
                return False
            digest = proof_digest(stream, self.boundary, self.deadline)
        return (
            digest is not None
            and digest.hexdigest() == self.digest.hexdigest()
            and with_pending(self.path, ()) == self.source[4:]
        )


@contextmanager
def sealed_read(path, source, sealed):
    try:
        yield
    except DECODE_ERRORS as exc:
        # The error is the recording's when the decoded bytes are still the
        # file's. Growth alone does not make it transient.
        if not transient_read(exc) and not sealed.intact():
            raise SegmentMoved(path) from exc
        raise


def closes_opening(row):
    # The same rows end opening evidence in read(). Every row it parses
    # while collecting that evidence is also yielded.
    kind = row["type"]
    if kind == "online":
        return False
    if kind == "checkpoint":
        return row["book"].get("session") is not None
    return (
        kind in ("gap", "start")
        or row.get("session") is not None
        or (kind == "event" and row["event"]["kind"] == "retire")
    )


@contextmanager
def index_attempt(observed):
    from .index import Bypass

    # Only verification and indexed reconstruction may turn errors into
    # index misses. The ordinary reader's errors belong to the request.
    try:
        yield
    except ReadDeadline:
        raise
    except Bypass as exc:
        observed.outcome = str(exc)
    except FileNotFoundError:
        observed.outcome = "missing"
    except DECODE_ERRORS:
        observed.outcome = "damaged"


# A verified archived hour is shared even across separate replay clients.
_archives = OrderedDict()
_archive_lock = threading.Lock()
ARCHIVE_LIMIT = 64


def load_gaps(path, source, boundary, ready, digest=None):
    found = ready.gaps
    try:
        index = json.loads(gap_path(path).read_bytes())
        gaps = index["gaps"]
        if (
            index.get("v") != FORMAT_VERSION
            or index["source"][:3] != list(source[:3])
            or not isinstance(gaps, list)
            or index["gaps_sha256"] != gap_digest(gaps)
            or any(row["v"] != FORMAT_VERSION or row["type"] != "gap" for row in gaps)
        ):
            raise ValueError("stale index")
    except DECODE_ERRORS:
        found.extend(
            row
            for row in read(path, digest=digest, skip_ordinary=True, opening=ready.opening)
            if row["type"] == "gap" and row["start"] < boundary
        )
        return found
    return verified_gaps(path, boundary, index, digest, rebuilt=found, opening=ready.opening)


@dataclass(frozen=True)
class GapIndex:
    gaps: list
    accessed: int = 0
    digest: bytes = b""
    error: str = ""
    opening: set = field(default_factory=set)
    # Live hours only: the prefix scanned, and whether a later scan may
    # continue after it instead of reading the hour again.
    view: object = None
    resumable: bool = False


def archive_index(path, source, boundary, prior, ready):
    # Setting atime explicitly can also advance ChangeTime. A rewrite with
    # restored mtime can do the same, so prove equality before reusing gaps.
    if prior and prior.digest and prior.accessed != path.stat().st_atime_ns:
        with (gzip.open if path.suffix == ".gz" else open)(path, "rb") as stream:
            if hashlib.file_digest(stream, "sha256").digest() == prior.digest:
                ready.gaps.extend(prior.gaps)
                ready.opening.update(prior.opening)
                ready.complete = True
                return GapIndex(
                    ready.gaps, path.stat().st_atime_ns, prior.digest, opening=ready.opening
                )
    digest = hashlib.sha256()
    gaps = load_gaps(path, source, boundary, ready, digest)
    ready.complete = True
    return GapIndex(gaps, path.stat().st_atime_ns, digest.digest(), opening=ready.opening)


def failure(exc):
    # Never retain a decoder traceback in the shared cache.
    return GapIndex([], error=decode_reason(exc))


class ScanAbandoned(Exception):
    """The leader stopped for its own deadline or closed its iterator."""


class GapScan(Future):
    def __init__(self):
        super().__init__()
        self.gaps = []
        self.opening = set()
        self.full = False
        # EOF proves the length of this view even if a later stamp check fails.
        self.complete = False

    def record(self, hour, observed):
        observed.record(hour, self.gaps, full=self.full, partial=not self.complete)
        if self.opening:
            observed.openings.setdefault(hour, set()).update(self.opening)

    def receive(self, hour, deadline, observed):
        # Read the publication only after completion. A waiter timing out
        # must never inspect a list that the leader is still extending.
        if wait([self], timeout=max(0, deadline - time.monotonic())).not_done:
            raise ReadDeadline
        self.record(hour, observed)
        return self.result()


@contextmanager
def live_read(path, source):
    # A reader may reach the last line or gzip member before the writer
    # seals it. Only retry a decode error if the file actually changed.
    try:
        yield
    except DECODE_ERRORS as exc:
        if not transient_read(exc) and with_pending(path, stamp(path)) != source:
            raise SegmentMoved(path) from exc
        raise


def resumes(prior, path, source):
    # Only resumable scans are kept, by path.
    view = prior.view if prior else None
    return (
        view
        and view.ino == source[2]
        and view.pending == source[4:]
        and view.boundary <= source[0]
    )


def live_gaps(ready, path, source, boundary, prior):
    # Read the complete prefix captured in source. Continue after a prior
    # scan of the same file only if its prefix still has the same bytes.
    # A live hour has no gap index, and load_gaps returns these rows anyway.
    sealed = None
    collect = ready.opening
    if resumes(prior, path, source):
        with path.open("rb") as raw:
            digest = prefix_digest(raw, prior.view.boundary)
        # The post-scan proof covers this prefix again, so a change after
        # this check is still caught.
        if digest is not None and digest.hexdigest() == prior.view.sha256:
            sealed = Sealed(path, source, prior.view.boundary, digest)
            ready.gaps.extend(prior.gaps)
            ready.opening.update(prior.opening)
            # Only a closed opening is resumed. Later rows add nothing.
            collect = None
    if sealed is None:
        sealed = Sealed(path, source)
    closed = collect is None
    with sealed_read(path, source, sealed), io.BufferedReader(sealed, BLOCK) as stream:
        for row in read(path, raw=stream, skip_ordinary=True, opening=collect):
            if not closed and closes_opening(row):
                closed = True
            if row["type"] == "gap" and row["start"] < boundary:
                ready.gaps.append(row)
    ready.complete = True
    kept = closed and len(ready.gaps) + len(ready.opening) <= STATE_LIMIT
    return GapIndex(ready.gaps, opening=ready.opening, view=sealed.view(), resumable=kept)


def drop_oversized(key, ready, result):
    # The result can be small, or an error, while the scan holds every loss.
    # Waiters hold the scan itself. Drop it before they can see the result.
    if any(len(n.gaps) + len(n.opening) > STATE_LIMIT for n in (ready, result)):
        with _archive_lock:
            if _archives.get(key) is ready:
                del _archives[key]


def scan_gaps(ready, key, boundary, archived, prior):
    path, source = key
    try:
        if archived:
            try:
                result = archive_index(path, source, boundary, prior, ready)
            except DECODE_ERRORS as exc:
                if transient_read(exc):
                    raise
                result = failure(exc)
            if with_pending(path, stamp(path)) != source:
                raise SegmentMoved(path)
        else:
            with live_read(path, source):
                if len(source) > 4:
                    # The captured marker is bounded to this hour. Validate
                    # it even when scanning only backdated gaps for a follower.
                    parse_pending(source[4], boundary)
            result = live_gaps(ready, path, source, boundary, prior)
    except Exception as exc:
        if archived:
            with _archive_lock:
                _archives.pop(key, None)
        ready.set_exception(exc)
    else:
        if not result.error:
            ready.gaps = result.gaps
        if archived:
            drop_oversized(key, ready, result)
        ready.set_result(result)


def claim_scan(key):
    ready = GapScan()
    prior = None
    with _archive_lock:
        if key in _archives:
            _archives.move_to_end(key)
            return _archives[key], False, None
        path, source = key
        for (old, stamp_key), scan in reversed(_archives.items()):
            if old == path and stamp_key[:3] == source[:3] and scan.done():
                prior = scan.result()
                break
        if len(_archives) >= ARCHIVE_LIMIT:
            for oldest, scan in _archives.items():
                if scan.done():
                    del _archives[oldest]
                    break
            else:
                raise AdmissionBusy("all archive scans busy")
        _archives[key] = ready
    return ready, True, prior


def start_scan(key, boundary, archived, resume=None):
    if archived:
        ready, leader, prior = claim_scan(key)
        if not leader:
            return ready
    else:
        ready, prior = GapScan(), resume
    worker = threading.Thread(
        target=Context().run,
        args=(scan_gaps, ready, key, boundary, archived, prior),
        daemon=True,
    )
    try:
        worker.start()
    except RuntimeError as exc:
        if archived:
            with _archive_lock:
                _archives.pop(key, None)
        busy = AdmissionBusy("gap scan could not start")
        ready.set_exception(busy)
        raise busy from exc
    return ready


def live_rows(key, hour, deadline, observed, prices, start=0, digest=None):
    # Decode only the complete prefix captured in the source stamp, and
    # keep its digest for the final check. Exceptions in the consumer never
    # enter this generator. An indexed prefix ends at start, and digest is
    # the proven digest of its bytes.
    path, source = key
    # The previous-hour fallback reads this hour again. Evidence from the
    # first read stays in observed, so the second must extend its bytes.
    first = observed.views.get(hour)
    sealed = Sealed(
        path, source, start, digest, deadline=deadline, mark=first and first.boundary
    )
    with sealed_read(path, source, sealed), io.BufferedReader(sealed, BLOCK) as stream:
        yield from read(path, raw=stream, deadline=deadline, prices=prices)
    if first and (first.path, first.ino, first.sha256) != (path, source[2], sealed.marked):
        raise SegmentMoved(path)
    observed.views[hour] = sealed.view()


def recording_rows(root, key, hour, deadline, observed, prices):
    plan = observed.plans.get(hour)
    gaps = []
    if plan is not None:
        # If both reads found no book, the ordinary seed plan already
        # proves absence. A new unsynced track can still depend on earlier
        # sessions even when the previous hour has no book for this asset.
        if plan.preceded and (prices.book is not None or plan.leading_track):
            # From the first event, including any price before a checkpoint.
            yield from plan.leading_rows(prices.continuity)
            # Inspect every tail timestamp, even for an ordinary price.
            prices = None
        else:
            yield from plan.rows()
            # The consumer takes the state at the end of the indexed rows here.
            yield plan
        if plan.tail is None:
            observed.record(hour, plan.data["gaps"], full=True)
            return
        # Every later row of a growing hour takes the ordinary path.
        plan.reading_tail = True
        rows = live_rows(key, hour, deadline, observed, prices, *plan.tail)
        gaps.extend(plan.data["gaps"])
    elif key[0].is_relative_to(root / "archive"):
        ready, leader, _ = claim_scan(key)
        rows = archive_rows(key, hour, deadline, observed, ready, leader, prices)
        if leader:
            try:
                yield from rows
            finally:
                ready.record(hour, observed)
            return
    else:
        rows = live_rows(key, hour, deadline, observed, prices)
    complete = False
    last = None
    try:
        with closing(rows):
            for row in rows:
                last = row
                if row["type"] == "gap":
                    gaps.append(row)
                yield row
        if len(key[1]) > 4:
            value = parse_pending(key[1][4], hour - hour % HOUR)
            pending = repair_gap(value["start"], value["t"])
            if last != pending:
                gaps.append(pending)
                yield pending
        complete = True
    except ReadDeadline:
        raise
    except DECODE_ERRORS as exc:
        # After an index plan, the ordinary reader would meet this error
        # too. It is the request's answer, not a reason to read again.
        if observed.plans:
            raise RecordingError(exc) from exc
        raise
    finally:
        observed.record(hour, gaps, full=True, partial=not complete)


def archive_rows(key, hour, deadline, observed, ready, leader, prices):
    path, source = key
    if not leader:
        result = ready.receive(hour, deadline, observed)
        if result.error:
            raise ValueError(result.error)
        yield from read(path, deadline=deadline, prices=prices)
        return

    # The first reconstruction can validate and index the archive inline.
    # An early return, timeout or move must never publish a partial index.
    digest = hashlib.sha256()
    ready.full = True
    boundary = hour - hour % HOUR
    interrupted = None
    try:
        try:
            for row in read(
                path, digest=digest, deadline=deadline, opening=ready.opening, prices=prices
            ):
                if row["type"] == "gap":
                    ready.gaps.append(row)
                yield row
            ready.complete = True
            filtered = [row for row in ready.gaps if row["start"] < boundary]
            result = GapIndex(
                filtered, path.stat().st_atime_ns, digest.digest(), opening=ready.opening
            )
        except DECODE_ERRORS as exc:
            if transient_read(exc):
                raise
            result = failure(exc)
        if with_pending(path, stamp(path)) != source:
            raise SegmentMoved(path)
        drop_oversized(key, ready, result)
        ready.set_result(result)
        if result.error:
            raise ValueError(result.error)
    except ReadDeadline:
        raise
    except Exception as exc:
        interrupted = exc
        raise
    finally:
        if not ready.done():
            with _archive_lock:
                _archives.pop(key, None)
            ready.set_exception(interrupted or ScanAbandoned())


class PriceScan:
    """Observe every change, deferring depth work until we know it is needed."""

    def __init__(self, asset, t, continuity):
        self.asset = f'"{asset}"'.encode("utf8", "surrogatepass")
        self.t = t
        self.continuity = continuity
        self.book = None
        self.pending = []

    def bind(self, book):
        # Checkpoints and ordinary events can change the active session.
        # The matcher only accepts short, unescaped ASCII strings.
        self.book = book
        session = book.session
        self.session = (
            f'"{session}"'.encode()
            if isinstance(session, str) and len(session) <= 512 and session.isascii()
            else None
        )

    def consume(self, match):
        when = int(match[1])
        history = self.continuity
        if when - history.latest > SILENCE_MS:
            return False
        book = self.book
        if when <= self.t and book is not None and match[2] == self.asset:
            # A checkpoint replaces depth, never a session mismatch. Leave
            # pre-existing quote suspicions to the regular transition path.
            if (
                match[3] != self.session
                or book.suspect is not None
                or len(self.pending) >= 4096
            ):
                return False
            self.pending.append(match.string)
        if when > history.latest:
            history.latest = when
        history.confirmed = when
        return True

    def apply(self, deadline):
        for line in self.pending:
            check(deadline)
            row = json.loads(line)
            apply_event(self.book, row["event"], row["t"])
        self.pending.clear()


def reconstruct(root, sources, asset, t, levels, deadline, following_gaps, observed):
    book = None
    anchor = None
    continuity = Continuity()
    prices = PriceScan(asset, t, continuity)
    interrupted = False
    dead_time = False
    observed.initial_track = False
    loss = []
    repair_seen = set()
    repair_cleared = set()
    for hour, key in sources:
        handoff = observed.plans.get(hour)
        with closing(recording_rows(root, key, hour, deadline, observed, prices)) as rows:
            for row in rows:
                if row is handoff:
                    # The state after every indexed row. The suffix after
                    # the cutoff was evidence, never depth.
                    interrupted, dead_time = handoff.finish(continuity, book)
                    observed.initial_track = handoff.initial
                    continue
                when, kind = row["t"], row["type"]
                if handoff and handoff.skipped and when <= t:
                    from .index_history import Bypass

                    # A backdated event may need session state from the rows
                    # we skipped. The ordinary reader can supply that state.
                    raise Bypass("out_of_order_tail")
                try:
                    if kind == "gap" and is_repair_gap(row):
                        repair_seen.add(id(row))
                    last = continuity.latest
                    since = continuity.observe(row)
                    if since is not None and since < t and book is not None:
                        interrupted = True
                    if kind == "start" and last < t < when and book is not None:
                        dead_time = book.connected
                    if when > t or row.get("asset") != asset:
                        continue
                    if kind == "checkpoint":
                        if book is None and continuity.confirmed < 0:
                            observed.initial_track = True
                        book = Book.restore(row["book"])
                        prices.bind(book)
                        prices.pending.clear()
                        if serving_state(book, when) != row["state"]:
                            return unavailable(t, "checkpoint_state")
                        anchor = when
                        if book.synced:
                            observed.initial_track = False
                            repair_cleared.update(repair_seen)
                        if book.synced or not continuity.inferred:
                            interrupted = False
                    if kind == "event" and book is not None:
                        prices.apply(deadline)
                        event = row["event"]
                        if (
                            event["kind"] not in ("up", "retire")
                            and row["session"] != book.session
                        ):
                            return unavailable(t, "session_mismatch")
                        apply_event(book, event, when)
                        prices.bind(book)
                        if event["kind"] == "book":
                            observed.initial_track = False
                            interrupted = False
                            repair_cleared.update(repair_seen)
                except ReadDeadline:
                    raise
                except DECODE_ERRORS as exc:
                    # Continuity, restore and apply run outside the row
                    # iterator. A bad ordinary row must not trigger a retry as
                    # index damage. In-memory processing never needs a file retry.
                    error = InvalidRecording() if isinstance(exc, OSError) else exc
                    if observed.plans and (handoff is None or handoff.reading_tail):
                        raise RecordingError(error) from exc
                    if error is not exc:
                        raise error from exc
                    raise
        loss.extend(observed.full_gaps[hour])
        if observed.inconsistent:
            # A filtered scan may also have seen a loss the full read dropped.
            loss.extend(observed.gaps[hour])
    check(deadline)
    if book is None:
        return unavailable(t, "aged_out")
    prices.apply(deadline)
    opening = observed.openings.get(t + HOUR, ())
    if continuity.latest < t and ("start", None, None) in opening:
        dead_time = book.connected
    loss.extend(row for row in following_gaps if row["start"] <= t)
    open_gaps = set()
    for n, row in enumerate(loss):
        if n % 1024 == 0:
            check(deadline)
        if row["reason"] == "reader_overflow" and row.get("session") == book.session:
            if row.get("open"):
                if row["start"] <= t:
                    open_gaps.add(row["start"])
                continue
            open_gaps.discard(row["start"])
        if "session" in row:
            if book.session == row["session"] and row["start"] <= t <= row["t"]:
                book.connected = False
                continuity.latest = max(continuity.latest, row["t"])
        elif is_repair_gap(row):
            if (
                row["start"] <= t
                and id(row) not in repair_cleared
                and (not dead_time or t <= row["t"])
            ):
                return unavailable(t, row["reason"])
        elif row["start"] <= t and row["t"] >= anchor:
            if not dead_time or t <= row["t"]:
                return unavailable(t, row["reason"])
    if open_gaps:
        return unavailable(t, "reader_overflow")
    if continuity.latest < t and not dead_time:
        return unavailable(t, "beyond_recording")
    if continuity.confirmed < t:
        for evidence in opening:
            if continuity.conflicts(*evidence):
                interrupted = True
                break
    interrupted = interrupted or dead_time
    if interrupted and serving_state(book, t) in ("ok", "unsynced", "pending", "dirty"):
        return unavailable(t, "recording_gap")
    return book.view(t, levels)


class Replay:
    def __init__(self, root, timeout=2, writer=None, index=None, *, index_mode="auto"):
        self.root = Path(root)
        self.timeout = timeout
        self.writer = writer
        self.lock = threading.Lock()
        self.cache = OrderedDict()
        self.gap_cache = OrderedDict()
        # The latest resumable live follower scan per path.
        self.scans = OrderedDict()
        self.pending = None
        self.index_mode = index_mode
        self.index = None if index_mode == "off" else replay_cache(self.root, index)
        self.last_index = None
        self._counts = Counter()
        self._stats = threading.Lock()

    def health(self):
        with self._stats:
            counts = dict(self._counts)
        builder = getattr(self.writer, "auto_index", None)
        builds = (
            builder.status()
            if builder
            else dict(
                last_build=None,
                built=0,
                skipped=0,
                evicted=0,
                partial=0,
                partial_skipped=0,
            )
        )
        return {
            "replay_index": dict(
                mode=self.index_mode, used=counts.pop("used", 0), fallback=counts, **builds
            )
        }

    def _report(self, outcome):
        if self.index is not None:
            with self._stats:
                self._counts[outcome] += 1
                self.last_index = outcome
            logging.getLogger("polywitness").debug(
                "Replay index %s", "used" if outcome == "used" else f"fallback {outcome}"
            )

    def _indexed(self, sources, key, cached, deadline, observed):
        from .index import Bypass, folder, verified
        from .index_history import Plan

        asset, t, levels = key
        hour = t - t % HOUR

        def tick():
            check(deadline)

        cache = None
        next_digest = None
        following = sources[t + HOUR]
        with index_attempt(observed):
            cache = folder(self.index, self.root)
            if following:
                with verified(self.root, cache, hour + HOUR, following, tick) as view:
                    data, digest = view[2:]
                    gaps = [g for g in data["gaps"] if g["start"] < hour + HOUR]
                    observed.record(t + HOUR, gaps)
                    observed.openings[t + HOUR] = set(map(tuple, data["opening"]))
                    del data, view
                next_digest = digest
        tick()
        if cache is None:
            return
        current = sources[t]
        indexed_sources = sources if following else {t: current}
        if following and next_digest is None:
            # An open or unindexed follower still needs its complete loss
            # and opening scan, under the original request's deadline.
            self.gap_index(*following, t + HOUR, deadline, observed)
            # Fresh scan evidence must participate in the answer even when
            # the current index and the saved source stamps match.
            cached = None
            # Use the normal lookup recheck for scanned dependencies. Once
            # an unavailable answer is established, ordinary replay returns
            # it even if the follower changes during reconstruction.
            indexed_sources = {t: current}
        gaps = observed.gaps.get(t + HOUR, ())
        need_previous = None
        with index_attempt(observed):
            try:
                with verified(self.root, cache, hour, current, tick) as (
                    raw,
                    artifact,
                    data,
                    digest,
                ):
                    proof = digest, next_digest
                    # The compact plan drops intervening rows, while a
                    # repair gap needs the order of a later fresh book.
                    if any(is_repair_gap(g) and g["start"] <= t for g in data["gaps"]):
                        raise Bypass("repair_gap")
                    if cached and cached[0] == sources and cached[2].proof == proof:
                        observed.record(t, cached[2].full_gaps[t], full=True)
                        result = cached[1].copy()
                    else:
                        # A verified directory also proves the absence of a
                        # checkpoint through t. Preserve that proof for the
                        # previous-hour retry, including after .part retires.
                        seed = t >= HOUR
                        observed.plans[t] = Plan(raw, artifact, data, asset, t, tick, seed=seed)
                        result = reconstruct(
                            self.root,
                            [(t, current)],
                            asset,
                            t,
                            levels,
                            deadline,
                            gaps,
                            observed,
                        )
                        initial = observed.initial_track and result["state"] == "unsynced"
                        if t >= HOUR and (initial or result.get("reason") == "aged_out"):
                            need_previous = "previous_hour" if initial else "no_anchor"
            finally:
                observed.plans.clear()
            tick()
            if not unchanged(self.root, indexed_sources):
                raise SegmentMoved
            if following is None and locate(self.root, t + HOUR) is not None:
                # Even a brief appearance makes this hour a dependency.
                observed.hours.add(t + HOUR)
                observed.retry_index = True
                raise SegmentMoved
            tick()
            observed.proof = ("seed",) if need_previous else proof
            observed.outcome = need_previous or "used"
            return result
        tick()
        if observed.outcome in ("active", "missing", "stale", "damaged", "incompatible"):
            # While the final generation is being built, the last live
            # generation is still safe after a fresh prefix proof.
            return self._seeded([(t, current)], key, deadline, gaps, observed)

    def _seeded(self, paths, key, deadline, gaps, observed):
        """Seed replay from a partial hour, or from the preceding hour.

        When the previous file supplies a book, the second file must start
        from its first event. A proved prefix can skip later confirmations.
        """
        from .index import Bypass, folder, verified
        from .index_history import Plan
        from .index_live import prefix

        asset, t, levels = key
        when, source = paths[0]
        hour = when - when % HOUR
        prior = observed.outcome

        def tick():
            check(deadline)

        try:
            with index_attempt(observed), ExitStack() as stack:
                cache = folder(self.index, self.root)
                complete = None
                if when != t:
                    try:
                        complete = stack.enter_context(
                            verified(self.root, cache, hour, source, tick)
                        )
                    except ReadDeadline:
                        raise
                    except DECODE_ERRORS:
                        pass
                if complete is None:
                    try:
                        raw, artifact, data, digest, boundary = stack.enter_context(
                            prefix(self.root, cache, hour, source, tick)
                        )
                        tail = boundary, digest
                    except FileNotFoundError:
                        # A final builder can publish and retire the old
                        # pointer between the two opens. Recheck once.
                        from .index import label

                        if not (cache / f"pw-{label(hour)}.ref").exists():
                            raise
                        complete = stack.enter_context(
                            verified(self.root, cache, hour, source, tick)
                        )
                if complete is not None:
                    raw, artifact, data, _ = complete
                    tail = None
                if any(is_repair_gap(g) and g["start"] <= t for g in data["gaps"]):
                    raise Bypass("repair_gap")
                plan = Plan(raw, artifact, data, asset, t, tick, seed=True)
                plan.tail = tail
                observed.plans[when] = plan
                try:
                    if when != t and observed.proof == ("seed",):
                        self._continue_prefix(stack, cache, paths[-1], key, tick, observed)
                    result = reconstruct(
                        self.root, paths, asset, t, levels, deadline, gaps, observed
                    )
                finally:
                    observed.plans.clear()
                tick()
                # This lookup depends on an indexed prefix. A cache hit
                # needs its proof again, even with unchanged file metadata.
                observed.proof = ("seed",)
                observed.outcome = "used"
                return result
        except RecordingError as exc:
            raise exc.error from None
        if observed.outcome == "missing":
            observed.outcome = prior

    def _continue_prefix(self, stack, cache, current, key, tick, observed):
        """Recheck the current hour after obtaining the previous book."""
        from .index import verified
        from .index_history import Plan
        from .index_live import prefix

        asset, t, _ = key
        hour = t - t % HOUR
        tail = None
        try:
            if t in observed.views:
                try:
                    raw, artifact, data, digest, end = stack.enter_context(
                        prefix(self.root, cache, hour, current[1], tick)
                    )
                    tail = end, digest
                except FileNotFoundError:
                    # A final publication may have retired this prefix.
                    pass
            if tail is None:
                raw, artifact, data, _ = stack.enter_context(
                    verified(self.root, cache, hour, current[1], tick)
                )
        except ReadDeadline:
            raise
        except DECODE_ERRORS:
            # The previous book remains usable with an ordinary current read.
            return
        if any(is_repair_gap(g) and g["start"] <= t for g in data["gaps"]):
            return
        plan = Plan(raw, artifact, data, asset, t, tick, seed=True)
        plan.preceded = True
        plan.leading_track = observed.initial_track
        plan.tail = tail
        observed.plans[t] = plan

    def rebuild(self, key, hour, deadline, observed):
        # Called under the replay admission lock. Keep just one scan alive,
        # independent of the deadline of the request that started it.
        if self.pending is not None and self.pending[0] != key:
            previous = self.pending[1]
            if wait([previous], timeout=max(0, deadline - time.monotonic())).not_done:
                raise ReadDeadline
            self.pending = None
            # A scan of an earlier size of a growing hour can be continued.
            if previous.exception() is None:
                self.keep(previous.result())
        if self.pending is None:
            check(deadline)
            archived = key[0].is_relative_to(self.root / "archive")
            resume = None if archived else self.scans.get(key[0])
            if not archived and self.index is not None:
                resume = self.seed_scan(key, hour - hour % HOUR, resume, deadline)
            ready = start_scan(key, hour - hour % HOUR, archived, resume)
            self.pending = key, ready
        ready = self.pending[1]
        try:
            result = ready.receive(hour, deadline, observed)
            if result.error:
                self.pending = None
                raise ValueError(result.error)
            self.keep(result)
            return result
        finally:
            # Completion immediately after a timeout belongs to the next caller.
            if ready.done() and ready.exception() is not None:
                self.pending = None

    def seed_scan(self, key, hour, resume, deadline):
        # A partial index of a growing hour holds the same evidence a scan
        # of its prefix would find. The scan proves that prefix first, and
        # reads the whole hour if it differs.
        from .index import folder
        from .index_live import follower

        try:
            seed = follower(
                self.root,
                folder(self.index, self.root),
                hour,
                *key,
                lambda: check(deadline),
            )
        except ReadDeadline:
            raise
        except DECODE_ERRORS:
            return resume
        if seed is None or (resume is not None and resume.view.boundary >= seed.view.boundary):
            return resume
        return seed

    def keep(self, result):
        # Only the newest scan of a path is kept. A later scan proves its
        # prefix again before using it, so an unproven result is safe here.
        if result.resumable:
            self.scans[result.view.path] = result
            self.scans.move_to_end(result.view.path)
            if len(self.scans) > 64:
                self.scans.popitem(last=False)

    def gap_index(self, path, source, hour, deadline, observed):
        key = (path, source)
        if key in self.gap_cache:
            self.gap_cache.move_to_end(key)
        index = self.gap_cache.get(key)
        if index is None and observed.scan is not None and observed.scan[0] == key:
            # Too large to keep, but this lookup needs it a second time.
            index = observed.scan[1]
        if index is not None:
            observed.record(hour, index.gaps)
            observed.openings.setdefault(hour, set()).update(index.opening)
            if index.view:
                observed.views[hour] = index.view
            return
        gaps = self.rebuild(key, hour, deadline, observed)
        check(deadline)
        # A live hour may grow during the scan. Its scanned prefix must
        # still hold the same bytes.
        if with_pending(path, stamp(path)) != source:
            if not (gaps.view and proven(gaps.view, deadline)):
                raise SegmentMoved(path)
        if gaps.view:
            observed.views[hour] = gaps.view
            for old in [k for k in self.gap_cache if k[0] == path]:
                del self.gap_cache[old]
        if len(gaps.gaps) + len(gaps.opening) <= STATE_LIMIT:
            self.gap_cache[key] = gaps
        else:
            observed.scan = key, gaps
        if self.pending is not None and self.pending[0] == key:
            self.pending = None
        if len(self.gap_cache) > 64:
            self.gap_cache.popitem(last=False)

    def extended(self, hour, saved, now, observed, deadline):
        # A live hour that only grew past the prefix this attempt decoded.
        view = observed.views.get(hour)
        # Only an hour present when the lookup started has a view.
        if view is None or now is None:
            return False
        # Another file at the same hour, such as a .gz beside a .jsonl,
        # is a different recording even if the old one is unchanged.
        return now[0] == saved[0] == view.path and proven(view, deadline)

    def lookup(self, asset, t, levels, deadline, observed):
        check(deadline)
        if self.writer:
            for gap in (self.writer.paused, self.writer.overflow):
                if gap and t >= gap["start"]:
                    observed.outcome = "writer_gap"
                    return unavailable(t, gap["reason"])
        key = asset, t, levels
        cached = self.cache.get(key) if not observed.hours else None
        # An arriving follower needs its own scan, but the original hour
        # can still use a fresh index proof. Never reuse the previous answer.
        attempt = self.index is not None and (not observed.hours or observed.retry_index)
        observed.retry_index = False
        try:
            if cached and unchanged(self.root, cached[0]):
                check(deadline)
                # Preserve the same retry evidence on a sharing race. An
                # indexed hit still needs both of its digests verified.
                if not cached[2].proof:
                    observed.outcome = cached[2].outcome
                    self.cache.move_to_end(key)
                    return cached[1].copy()
        except ReadDeadline:
            raise
        except OSError:
            # The metadata check itself can lose a sharing race. Carry the
            # evidence supporting the interrupted hit into the retry.
            prior = self.cache.pop(key)[2]
            observed.hours.update(prior.hours)
            observed.openings.update(prior.openings)
            # Both saved views prove prefixes. A later index scan may
            # have extended the filtered view since the last full read.
            for hour, gaps in prior.gaps.items():
                observed.record(hour, gaps, partial=True)
            for hour, gaps in prior.full_gaps.items():
                observed.record(hour, gaps, full=True, partial=True)
            raise
        observed.views = {}
        current = source_at(self.root, t, observed)
        if current is None:
            observed.outcome = "missing_file"
            return unavailable(t, "missing_file")
        following = source_at(self.root, t + HOUR, observed)
        sources = {t: current, t + HOUR: following}
        result = None
        try:
            if attempt:
                result = self._indexed(sources, key, cached, deadline, observed)
            if result is None:
                if following:
                    self.gap_index(*following, t + HOUR, deadline, observed)
                gaps = observed.gaps.get(t + HOUR, ())
                # Avoid reading an unrelated prior hour if this one supplies its own anchor.
                result = reconstruct(
                    self.root, [(t, current)], asset, t, levels, deadline, gaps, observed
                )
            else:
                gaps = observed.gaps.get(t + HOUR, ())
            # A leading track checkpoint can itself be the first evidence
            # of a legacy restart. A synced book needs no earlier context.
            initial = observed.initial_track and result["state"] == "unsynced"
            if (result.get("reason") == "aged_out" or initial) and t >= HOUR:
                previous = source_at(self.root, t - HOUR, observed)
                if previous or self.index is not None:
                    sources[t - HOUR] = previous
                if previous:
                    paths = [(t - HOUR, previous), (t, current)]
                    result = attempt and self._seeded(paths, key, deadline, gaps, observed)
                    if not result:
                        result = reconstruct(
                            self.root, paths, asset, t, levels, deadline, gaps, observed
                        )
        except FileNotFoundError as exc:
            # An open can lose the race after a successful stamp. Retry only
            # if every observed dependency still has a replacement.
            if any(locate(self.root, hour) is None for hour in observed.hours):
                raise
            raise SegmentMoved from exc
        if observed.inconsistent and result.get("reason") in ("aged_out", "beyond_recording"):
            return unavailable(t, "invalid_recording")
        if result["state"] != "unavailable":
            if observed.inconsistent:
                raise InvalidRecording()
            # A new checkpoint can make a previous hour unnecessary on retry.
            for hour in observed.hours:
                entry = sources[hour] if hour in sources else locate(self.root, hour)
                if entry is None:
                    raise InvalidRecording()
            for hour, saved in sources.items():
                check(deadline)
                now = source_at(self.root, hour, observed)
                if now != saved and not self.extended(hour, saved, now, observed, deadline):
                    if hour == t + HOUR and saved is None and observed.proof:
                        observed.retry_index = True
                    raise SegmentMoved
            check(deadline)
            if observed.size() > STATE_LIMIT:
                self.cache.pop(key, None)
                return result
            observed.scan = None
            self.cache[key] = sources, result.copy(), observed
            self.cache.move_to_end(key)
            if len(self.cache) > 64:
                self.cache.popitem(last=False)
        return result

    def at(self, asset, t, levels=None):
        try:
            deadline = time.monotonic() + time_left(self.timeout)
        except TimeoutError:
            self._report("deadline")
            return unavailable(t, "recorder_deadline")
        if not self.lock.acquire(timeout=max(0, deadline - time.monotonic())):
            self._report("deadline")
            return unavailable(t, "recorder_deadline")
        try:
            observed = Observations()
            retried_io = False
            # Re-locate all hours on each attempt. Both the evidence and
            # the deadline belong to the request, even as a live hour grows.
            for remaining in reversed(range(4)):
                try:
                    result = self.lookup(asset, t, levels, deadline, observed)
                    check(deadline)
                    return result
                except SegmentMoved:
                    observed.outcome = "changed"
                    observed.proof = ()
                    check(deadline)
                except ScanAbandoned:
                    check(deadline)
                    if not remaining:
                        return unavailable(t, "recorder_busy")
                except AdmissionBusy:
                    check(deadline)
                    return unavailable(t, "recorder_busy")
                except OSError as exc:
                    # Bad gzip is a decode failure. Missing dependencies
                    # have already been checked for a move in lookup.
                    if not transient_read(exc) or isinstance(
                        exc, (FileNotFoundError, ReadDeadline)
                    ):
                        raise
                    check(deadline)
                    if retried_io or not remaining:
                        return unavailable(t, "recorder_busy")
                    retried_io = True
            return unavailable(t, "segment_moved")
        except ReadDeadline:
            observed.outcome = "deadline"
            return unavailable(t, "recorder_deadline")
        except DECODE_ERRORS as exc:
            if time.monotonic() >= deadline:
                observed.outcome = "deadline"
                return unavailable(t, "recorder_deadline")
            return unavailable(t, failure(exc).error)
        finally:
            self.lock.release()
            self._report(observed.outcome)
