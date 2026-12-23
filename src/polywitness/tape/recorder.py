"""Hourly UTC journal. Each batch seals a gzip member before the next append."""

import gzip
import hashlib
import json
import logging
import os
import queue
import re
import shutil
import struct
import threading
import time
import weakref
import zlib
from contextlib import closing, nullcontext
from datetime import UTC, datetime
from functools import lru_cache
from io import BytesIO
from itertools import groupby
from pathlib import Path

from ..paths import replay_cache
from ..wallet.lock import reserve

FORMAT_VERSION = 2
FORMAT_MESSAGE = (
    f"Unsupported recording format. Polywitness requires journal version {FORMAT_VERSION}. "
    "Existing files are unchanged. Record into a new folder or move the old files aside."
)
HOUR = 3600000
# Three nominal checkpoint periods. Receive stamps precede the writer queue.
SILENCE_MS = 30000
MAX_LINE = 8 * 1024 * 1024
DECODE_ERRORS = (
    ValueError,
    KeyError,
    TypeError,
    EOFError,
    OverflowError,
    RecursionError,
    OSError,
    AttributeError,
    IndexError,
    zlib.error,
    struct.error,
)
_FILE_LOCKS = weakref.WeakValueDictionary()
_FILE_LOCKS_GUARD = threading.Lock()


def _file_lock(root):
    key = Path(root).resolve()
    with _FILE_LOCKS_GUARD:
        lock = _FILE_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _FILE_LOCKS[key] = lock
        return lock


class InvalidRecording(ValueError):
    """A corrupt recording, distinct from invalid request arguments."""

    def __init__(self, source=None, reason="invalid_recording"):
        super().__init__(FORMAT_MESSAGE if reason == "format_version" else reason)
        self.reason = reason
        self.source = source


def transient_read(exc):
    # BadGzipFile inherits OSError but describes the bytes, not a failed file operation.
    return isinstance(exc, OSError) and not isinstance(exc, gzip.BadGzipFile)


def decode_reason(exc):
    if isinstance(exc, InvalidRecording):
        return exc.reason
    return "format_version" if str(exc) == "format_version" else "invalid_recording"


def segment(root, t, compressed=True):
    stamp = datetime.fromtimestamp(t / 1000, UTC).strftime("%Y/%m/%d/%H")
    return Path(root) / stamp / ("tape.jsonl.gz" if compressed else "tape.jsonl")


def segments(root):
    paths = []
    for base in (Path(root), Path(root) / "archive"):
        paths.extend(base.glob("????/??/??/??/tape.jsonl*"))
    return sorted(paths, key=lambda p: p.parts[-5:])


def gap_path(path):
    return path.with_name("gaps" + path.suffix + ".json")


@lru_cache(maxsize=1)
def file_information(loader):
    from ctypes import c_int, wintypes

    query = loader("kernel32", use_last_error=True).GetFileInformationByHandleEx
    query.argtypes = (wintypes.HANDLE, c_int, wintypes.LPVOID, wintypes.DWORD)
    query.restype = wintypes.BOOL
    return query


def change_time(path, stat):
    if os.name != "nt":
        return stat.st_ctime_ns

    # On Windows st_ctime is creation time. FILE_BASIC_INFO also exposes
    # ChangeTime, which advances on rewrites even if mtime is restored.
    import ctypes
    import msvcrt

    with path.open("rb") as stream:
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
        info = (ctypes.c_int64 * 5)()
        query = file_information(ctypes.WinDLL)
        if not query(handle, 0, info, ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        return info[3]


def stamp(path, stat=None):
    if stat is None:
        stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ino, change_time(path, stat)


def verified_gaps(path, boundary, index, digest=None, *, rebuilt=None, opening=None):
    # Hash the decompressed lines that the decoder sees. Retain backdated
    # gaps in this pass so a digest mismatch never requires a second scan.
    if digest is None:
        digest = hashlib.sha256()
    if rebuilt is None:
        rebuilt = []
    rebuilt.extend(
        row
        for row in read(path, digest, skip_ordinary=True, opening=opening)
        if row["type"] == "gap" and row["start"] < boundary
    )
    if index.get("sha256") != digest.hexdigest():
        logging.getLogger("polywitness").debug("Archived segment changed since indexing")
    elif index["gaps"] != rebuilt:
        logging.getLogger("polywitness").debug("Archived gap index disagrees with segment")
    return rebuilt


def gap_digest(gaps):
    return hashlib.sha256(encode(gaps)).hexdigest()


def archive_old(root, now, days=14):
    from .analyze import atomic
    from .repair import PENDING

    moved = []
    files = _file_lock(root)
    for path in segments(root):
        relative = path.relative_to(root)
        if len(relative.parts) != 5:
            continue
        date = datetime.strptime("/".join(relative.parts[:4]), "%Y/%m/%d/%H").replace(
            tzinfo=UTC
        )
        if int(date.timestamp() * 1000) + HOUR > min(now, now - days * 24 * HOUR):
            continue
        dest = Path(root) / "archive" / relative
        if not dest.exists() and not gap_path(dest).exists():
            # Only intervals starting before this hour can affect earlier reads.
            try:
                boundary = int(date.timestamp() * 1000)
                source = stamp(path)
                digest = hashlib.sha256()
                gaps = [
                    r
                    for r in read(path, digest)
                    if r["type"] == "gap" and r["start"] < boundary
                ]
                if not files.acquire(blocking=False):
                    continue
                try:
                    if source != stamp(path):
                        continue
                    if path.with_name(PENDING).exists():
                        continue
                    if dest.exists() or gap_path(dest).exists():
                        continue
                    dest.parent.mkdir(exist_ok=True, parents=True)
                    path.rename(dest)
                    moved.append(dest)
                    index = dict(
                        v=FORMAT_VERSION,
                        source=source[:3],
                        sha256=digest.hexdigest(),
                        gaps=gaps,
                        gaps_sha256=gap_digest(gaps),
                    )
                    atomic(gap_path(dest), json.dumps(index))
                finally:
                    files.release()
            except DECODE_ERRORS as exc:
                # A damaged old hour must not stop the live recorder.
                logging.getLogger("polywitness").warning(
                    "Could not archive hour %s: %s", date, exc
                )
    return moved


def encode(row):
    return (json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n").encode()


def packed(path, rows):
    # Seal before touching the recording; one raw write per batch. The same
    # bytes can also identify an interrupted repair-gap append on restart.
    buffer = BytesIO()
    with (
        gzip.GzipFile(filename="", fileobj=buffer, mode="wb", mtime=0)
        if path.suffix == ".gz"
        else nullcontext(buffer)
    ) as stream:
        for row in rows:
            stream.write(encode(row))
    return buffer.getvalue()


def append(path, rows, known=None, *, start=False):
    from .repair import save_tail

    path.parent.mkdir(parents=True, exist_ok=True)
    # Check the file we actually opened before writing even a gzip header.
    # A running writer need only rescan on first use or an external change.
    with path.open("a+b", buffering=0) as raw:
        info = os.fstat(raw.fileno())
        if info.st_size and stamp(path, info) != known:
            raw.seek(0)
            for _ in read(path, skip_ordinary=True, raw=raw):
                pass
        data = packed(path, rows[:1] if start else rows)
        try:
            if raw.write(data) != len(data):
                raise OSError("short recording write")
            raw.flush()
        except Exception:
            # If preserving the partial batch fails, leave its bytes for
            # startup or the next append to repair. Never discard evidence.
            before = stamp(path, os.fstat(raw.fileno()))
            if before[0] > info.st_size:
                save_tail(raw, path, info.st_size)
                if stamp(path) != before:
                    raise OSError("recording changed while saving a partial batch")
                raw.truncate(info.st_size)
                raw.flush()
                os.fsync(raw.fileno())
            raise
        return stamp(path, os.fstat(raw.fileno()))


# Only skip complete, unescaped ASCII rows with a known layout. Nested
# events, checkpoints and any other encoding go through the JSON decoder.
STRING = rb'"[\x20-\x21\x23-\x5b\x5d-\x7e]*+"'
INTEGER = rb"(?:0|[1-9][0-9]{0,18})"
SCALAR = rb"(?:%s|null|true|false|-?%s(?:\.[0-9]++)?)" % (STRING, INTEGER)
PAIR = STRING + rb":" + SCALAR
ORDINARY = re.compile(
    rb'\{"v":%d,"t":%s,"type":"(?:watermark"'
    rb'|online","slot":%s,"session":%s'
    rb'|event","asset":%s,"event":\{"kind":"price_change"(?:,(?!"kind":)%s)*+\}'
    rb',"session":%s,"bba":%s,"state":%s,"previous":%s)\}\n'
    % (FORMAT_VERSION, INTEGER, INTEGER, STRING, STRING, PAIR, SCALAR, SCALAR, STRING, STRING)
)

# The writer puts kind last for feed changes. Match only complete flat JSON
# with a single kind, plain ASCII identifiers and a non-null session.
PRICE = re.compile(
    rb'\{"v":%d,"t":(%s),"type":"event","asset":(%s),"event":\{'
    rb'(?:(?:"timestamp":%s,"market":%s,"asset_id":%s,"price":%s,"size":%s,"side":%s,'
    rb'|(?:(?!"kind":)%s,)*+)"kind":"price_change"'
    rb'|"kind":"price_change"(?:,(?!"kind":)%s)*+)'
    rb'\},"session":(%s),"bba":%s,"state":%s,"previous":%s\}\n'
    % (
        FORMAT_VERSION,
        INTEGER,
        STRING,
        SCALAR,
        SCALAR,
        STRING,
        SCALAR,
        SCALAR,
        STRING,
        PAIR,
        PAIR,
        STRING,
        SCALAR,
        STRING,
        STRING,
    )
)


def invalid_constant(value):
    raise ValueError("nonfinite JSON number")


class ReadDeadline(TimeoutError):
    """The caller ran out of time, independently of file I/O errors."""


def lines(stream, deadline):
    if deadline is None:
        while line := stream.readline(MAX_LINE + 1):
            yield line
        return
    # A single bounded read keeps the deadline cooperative and lets the
    # stream expose complete lines before a torn subsequent gzip member.
    while True:
        if time.monotonic() >= deadline:
            raise ReadDeadline
        block = stream.read1(65536)
        if not block:
            return
        end = block.rfind(b"\n") + 1
        yield from BytesIO(block[:end])
        if end < len(block):
            line = bytearray(block[end:])
            while len(line) <= MAX_LINE and not line.endswith(b"\n"):
                if time.monotonic() >= deadline:
                    raise ReadDeadline
                part = stream.readline(min(65536, MAX_LINE + 1 - len(line)))
                if not part:
                    break
                line.extend(part)
            yield line


def validate_row(row):
    # Fail inside the decoder so archive scans can cache a malformed row.
    if type(row.get("t")) is not int or not isinstance(row.get("type"), str):
        raise InvalidRecording()
    kind = row["type"]
    if kind == "gap":
        if type(row.get("start")) is not int or not isinstance(row.get("reason"), str):
            raise InvalidRecording()
    if kind in ("event", "checkpoint"):
        if not isinstance(row.get("asset"), str):
            raise InvalidRecording()
        if kind == "event":
            if not isinstance(row.get("event"), dict) or not isinstance(
                row["event"].get("kind"), str
            ):
                raise InvalidRecording()
            event = row["event"]
            if event["kind"] not in ("up", "retire") and "session" not in row:
                raise InvalidRecording()
            if event["kind"] == "last_trade_price" and "asset_id" not in event:
                raise InvalidRecording()
            if event["kind"] == "metadata" and "meta" not in event:
                raise InvalidRecording()
        elif not isinstance(row.get("book"), dict) or not isinstance(row.get("state"), str):
            raise InvalidRecording()
        elif not {"bids", "asks", "dirty", "meta"} <= row["book"].keys():
            raise InvalidRecording()


def read(
    path,
    digest=None,
    *,
    skip_ordinary=False,
    deadline=None,
    opening=None,
    first_row=True,
    raw=None,
    prices=None,
):
    # Repeated heartbeat rows are byte-identical. Only reuse a full match.
    previous = None
    if path.suffix == ".gz":
        stream = gzip.open(raw or path, "rb")
    else:
        stream = nullcontext(raw) if raw else path.open("rb")
    with stream as f:
        first = first_row
        for line in lines(f, deadline):
            if len(line) > MAX_LINE:
                raise ValueError("oversized recording row")
            if digest is not None:
                digest.update(line)
            if not line.endswith(b"\n"):
                raise ValueError("truncated")
            if skip_ordinary:
                if line == previous:
                    continue
                if ORDINARY.fullmatch(line) or (len(line) <= 1024 and PRICE.fullmatch(line)):
                    previous = line
                    if opening is None or line.endswith(b'"type":"watermark"}\n'):
                        first = False
                        continue
            if prices is not None and opening is None and len(line) <= 1024:
                match = PRICE.fullmatch(line)
                if match and prices.consume(match):
                    first = False
                    continue
            if deadline is not None and time.monotonic() >= deadline:
                raise ReadDeadline
            if b"NaN" in line or b"Infinity" in line:
                row = json.loads(line, parse_constant=invalid_constant)
            else:
                row = json.loads(line)
            if (
                not isinstance(row, dict)
                or row.get("v") != FORMAT_VERSION
                or type(row["v"]) is not int
            ):
                raise InvalidRecording(reason="format_version")
            validate_row(row)
            if opening is not None:
                # Only the leading discovery rows can contradict a session
                # in the preceding hour. Never retain depth or metadata.
                kind = row["type"]
                if kind == "start" and first:
                    opening.add((kind, None, None))
                if kind == "online":
                    opening.add((kind, row["slot"], None))
                elif kind == "checkpoint":
                    session = row["book"].get("session")
                    opening.add((kind, row["asset"], session))
                    if session is not None:
                        opening = None
                elif (
                    kind in ("gap", "start")
                    or row.get("session") is not None
                    or (kind == "event" and row["event"]["kind"] == "retire")
                ):
                    opening = None
            first = False
            yield row


def gap(start, t, count, reason):
    return dict(v=FORMAT_VERSION, type="gap", t=t, start=start, dropped=count, reason=reason)


def check_format(path):
    # Every row carries the version. Probe one row per segment at startup.
    # Append and archive validate the whole segment before modifying it.
    with closing(read(path)) as rows:
        next(rows, None)


class Continuity:
    """Track open sessions even when a scan begins midway through an hour."""

    def __init__(self):
        self.latest = self.confirmed = -1
        self.inferred = False
        self.slots = {}
        self.sessions = {}

    def conflicts(self, kind, key, session):
        if kind == "online":
            return key in self.slots
        return key in self.sessions and session != self.sessions[key]

    def observe(self, row):
        """Return the last evidence before an unexplained interruption."""
        t, kind = row["t"], row["type"]
        last = self.latest
        if t > last:
            self.latest = t
        if t - last <= SILENCE_MS:
            if kind == "watermark":
                return None
            if kind == "event" and row["event"]["kind"] not in ("up", "down", "retire"):
                if row.get("session") is not None:
                    self.confirmed = t
                return None
        if kind == "gap":
            self.confirmed = t
            if "session" not in row:
                # Lost rows may include a disconnect or a new subscription.
                self.slots.clear()
                self.sessions.clear()
            elif row["reason"] != "reader_overflow":
                self.slots.pop(row.get("slot"), None)
            return None

        interrupted = (kind == "start" or t - last > SILENCE_MS) and bool(
            self.slots or self.sessions
        )
        conflict = False
        if kind == "online":
            conflict = self.conflicts(kind, row["slot"], None)
        if kind == "checkpoint":
            asset = row["asset"]
            book = row["book"]
            conflict = self.conflicts(kind, asset, book.get("session"))
        if interrupted or conflict:
            # Legacy discovery can tick and track many new assets before
            # revealing the restart. None of those rows proves continuity.
            self.inferred = not interrupted
            if self.inferred:
                last = self.confirmed
            self.slots = {slot: start for slot, start in self.slots.items() if start > last}
            self.sessions.clear()
            self.confirmed = t
        if kind == "start":
            self.confirmed = t
        elif kind == "online":
            if not self.slots and not self.sessions:
                self.confirmed = t
            self.slots[row["slot"]] = t
        elif kind == "checkpoint" and book.get("connected"):
            self.confirmed = t
            self.sessions[asset] = book.get("session")
        elif kind == "event":
            action = row["event"]["kind"]
            if action != "metadata" or row.get("session") is not None:
                self.confirmed = t
            if action == "up":
                self.sessions[row["asset"]] = row["event"].get("session")
            elif action in ("down", "retire"):
                self.sessions.pop(row["asset"], None)
        return last if interrupted or conflict else None


class Recorder:
    def __init__(
        self, root, settings, capacity=200000, free=lambda path: shutil.disk_usage(path).free
    ):
        self.root = Path(root)
        # Check recognizable older versions before even creating the guard.
        for path in segments(self.root):
            try:
                check_format(path)
            except DECODE_ERRORS as exc:
                if decode_reason(exc) == "format_version":
                    raise
                logging.getLogger("polywitness").warning(
                    "Could not inspect recording hour %s: %s", path, exc
                )
        self.written = None
        self.root.mkdir(parents=True, exist_ok=True)
        self._guard = None
        self._files = _file_lock(self.root)
        self.floor = settings["disk_floor_bytes"]
        self.margin = settings["disk_resume_margin_bytes"]
        self.free = free
        self.capacity = capacity
        # Reserve one emergency gap slot per shard outside the data budget.
        self.queue = queue.Queue(capacity + settings.get("max_conns", 8))
        self.producers = threading.Lock()
        self.overflow = None
        self.paused = None
        # The queue wakes the writer, but a dropped batch cannot discard this row.
        self.pending_start = None
        self.error = None
        self.high_water = 0
        self.thread = None
        self.auto_index = None
        self._index_before = self._index_fence = None
        self._index_hours = set()
        self.last_repair = None
        self.repair_pending = set()
        self._startup_pause = None
        self._guard = (self.root / ".recorder.guard").open("a+b")
        try:
            try:
                self._guard.seek(0)
                reserve(self._guard)
            except OSError as exc:
                raise BlockingIOError("Another recorder holds this recording folder") from exc
            self._repair_startup()
            if settings.get("replay_index_mode", "auto") == "auto":
                from .auto_index import AutoIndex

                self.auto_index = AutoIndex(
                    self.root,
                    replay_cache(self.root, settings.get("replay_index")),
                    self.floor + self.margin,
                    live=True,
                )
        except BaseException:
            self.close()
            raise

    def _repair_startup(self):
        from .repair import PENDING

        live = [p for p in segments(self.root) if not p.is_relative_to(self.root / "archive")]
        latest = live[-1].parent if live else None
        newest = next(
            (p for p in live if p.parent == latest and p.name == "tape.jsonl.gz"), None
        )
        pending = sorted(
            p.with_name("tape.jsonl.gz") for p in self.root.glob(f"????/??/??/??/{PENDING}")
        )
        for path in dict.fromkeys([*pending, *([newest] if newest else [])]):
            try:
                self._repair(path)
            except DECODE_ERRORS as exc:
                self.error = str(exc)
                logging.getLogger("polywitness").warning(
                    "Could not repair recording hour %s: %s", path, exc
                )
                # A deferred cut carries the last sealed receive time. An
                # unreadable hour can still be bypassed when writing later hours.
                start = getattr(exc, "start", None)
                if start is not None:
                    self._drop(start, start, 0, "write_error")
                    self._startup_pause = self.paused

    def close(self):
        if self.thread is not None and self.thread.is_alive():
            raise RuntimeError("Stop the recorder before closing it")
        guard = getattr(self, "_guard", None)
        if guard is not None:
            self._guard = None
            guard.close()

    def __del__(self):
        guard = getattr(self, "_guard", None)
        if guard is not None:
            guard.close()

    def put(self, row):
        if self._guard is None:
            raise RuntimeError("Recorder is closed")
        # Both the reader and the state worker can report loss. Never wait
        # for disk or queue capacity while serializing producer bookkeeping.
        with self.producers:
            self._enqueue(row)

    def _enqueue(self, row):
        start = row.get("type") == "start"
        if start:
            self.pending_start = row
        pending = [row]
        if self.overflow:
            pending.insert(0, {**self.overflow, "t": row["t"]})
        try:
            if not (start or row.get("open")) and self.queue.qsize() >= self.capacity:
                raise queue.Full
            self.queue.put_nowait(pending)
        except queue.Full:
            if start:
                return
            if not self.overflow:
                self.overflow = gap(row["t"], row["t"], 0, "recorder_overflow")
            self.overflow["dropped"] += 1
            self.overflow["t"] = row["t"]
        else:
            self.overflow = None
            self.high_water = max(self.high_water, self.queue.qsize())

    def _drop(self, first, last, count, reason):
        if self.paused:
            first = min(first, self.paused["start"])
            count += self.paused["dropped"]
        self.paused = gap(first, max(first, last), count, reason)

    def flush(self, rows):
        if self._guard is None:
            raise RuntimeError("Recorder is closed")
        if all(type(row.get("t")) is int and row.get("v") == FORMAT_VERSION for row in rows):
            # A failed hour must not discard later hours in the same writer batch.
            if len({row["t"] // HOUR for row in rows}) > 1:
                for _, group in groupby(rows, key=lambda row: row["t"] // HOUR):
                    self.flush(list(group))
                return
        first, last = rows[0]["t"], rows[-1]["t"]
        if rows[0].get("type") == "start":
            self.pending_start = rows[0]
        start = self.pending_start
        if start is not None:
            rows = [row for row in rows if row is not start]
        dropped = len(rows)
        try:
            try:
                remaining = self.free(self.root)
            except OSError:
                remaining = 0
            threshold = self.floor + (self.margin if self.paused else 0)
            if remaining < threshold:
                reason = self.paused["reason"] if self.paused else "disk_floor"
                self._drop(first, last, dropped, reason)
                return
            # Finish deferred repairs before constructing a resume gap. If
            # no new rows were lost, the bounded repair gap is all we need.
            with self._files:
                for path in sorted(self.repair_pending):
                    self._repair(path)
            if self._startup_pause is not None and self.paused is self._startup_pause:
                self.paused = None
            self._startup_pause = None
            resumed = None
            if self.paused:
                resumed = {**self.paused, "t": max(first, self.paused["start"])}
                rows = [resumed, *rows]
            if start is not None:
                rows = [start, *rows]
            batches = {}
            for row in rows:
                if row.get("v") != FORMAT_VERSION:
                    raise InvalidRecording(reason="format_version")
                batches.setdefault(segment(self.root, row["t"]), []).append(row)
            for path, batch in batches.items():
                if batch[0] is start:
                    # Prefer the original hour, but do not strand all later hours.
                    try:
                        self._append(path, batch[:1], start=True)
                    except Exception:
                        recovery = segment(self.root, first)
                        if recovery == path:
                            raise
                        self._append(recovery, batch[:1], start=True)
                    self.pending_start = None
                    batch = batch[1:]
                    if not batch:
                        continue
                first = batch[0]["t"]
                self._append(path, batch)
                dropped -= len(batch)
                if batch[0] is resumed:
                    self.paused = None
                    dropped += 1
            self.error = None
        except Exception as exc:
            self.error = str(exc)
            reason = (
                "format_version" if decode_reason(exc) == "format_version" else "write_error"
            )
            self._drop(first, last, dropped, reason)
            if reason == "write_error":
                logging.getLogger("polywitness").exception("Recorder batch failed at %s", first)

    def _append(self, path, rows, *, start=False):
        from .repair import PENDING

        with self._files:
            if self._guard is None:
                raise RuntimeError("Recorder is closed")
            if not path.exists():
                # Never shadow a plain or archived hour added since startup.
                archived = self.root / "archive" / path.relative_to(self.root)
                for other in (path.with_suffix(""), archived, archived.with_suffix("")):
                    if other.exists():
                        check_format(other)
                        raise OSError("A recording already exists for this hour")
                if path.with_name(PENDING).exists():
                    raise InvalidRecording()
            elif stamp(path) != self.written or path.with_name(PENDING).exists():
                self._repair(path)
            self.written = append(path, rows, self.written, start=start)
            # Offer only an hour this run has written to.
            if self._index_before is not None:
                date = datetime(*map(int, path.parts[-5:-1]), tzinfo=UTC)
                hour = int(date.timestamp()) * 1000
                if hour >= self._index_before:
                    self._index_hours.add(hour)

    def _repair(self, path):
        from .repair import PENDING, RepairDeferred, trim

        with self._files:

            def can_save():
                try:
                    remaining = self.free(self.root)
                except OSError:
                    remaining = 0
                return remaining >= self.floor + (self.margin if self.paused else 0)

            try:
                before = stamp(path)
                result = trim(self.root, path, guard=self._guard, can_save=can_save)
            except RepairDeferred:
                self.repair_pending.add(path)
                raise
            except DECODE_ERRORS:
                if path.with_name(PENDING).exists():
                    self.repair_pending.add(path)
                raise
            self.repair_pending.discard(path)
            if result is not None:
                self.last_repair = dict(
                    start=result["start"], through=result["through"], saved=result["saved"].name
                )
                hour = result["start"] // HOUR * HOUR
                if self._index_before is None or hour >= self._index_before:
                    self._index_hours.add(hour)
                self.written = stamp(path)
                logging.getLogger("polywitness").warning(
                    "Saved and removed an incomplete gzip tail from %s; recorded a write gap",
                    path,
                )
            elif stamp(path) == before:
                self.written = before

    def _flush_batch(self, batch):
        self.flush(batch)
        if self._index_before is None:
            return
        # Tape.tick emits watermarks in receive order. At this point both
        # the tape worker and the journal writer have drained older rows.
        for row in reversed(batch):
            if row.get("type") == "watermark":
                self._index_fence = max(self._index_fence, row["t"] // HOUR * HOUR)
                break
        if self.pending_start is None and self._index_fence > self._index_before:
            finished = sorted(h for h in self._index_hours if h < self._index_fence)
            for hour in finished:
                self._index_hours.remove(hour)
                self.auto_index.submit(hour)
            self._index_before = self._index_fence
        self.auto_index.watching = max(self._index_hours, default=None)

    def _run(self):
        pending = []
        while True:
            batch = pending or self.queue.get()
            pending = []
            if batch is None:
                break
            deadline = time.monotonic() + 0.5
            urgent = any(row.get("type") in ("start", "gap") for row in batch)
            while len(batch) < 1024 and not urgent:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    more = self.queue.get(timeout=remaining)
                except queue.Empty:
                    break
                if more is None:
                    self._flush_batch(batch)
                    return
                room = 1024 - len(batch)
                batch.extend(more[:room])
                pending = more[room:]
                urgent = any(row.get("type") in ("start", "gap") for row in more[:room])
            self._flush_batch(batch)

    def start(self, *, started_ms=None):
        if self._guard is None:
            raise RuntimeError("Recorder is closed")
        if self.thread is not None:
            raise RuntimeError("Recorder is already started")
        if self.auto_index is not None:
            if started_ms is None:
                started_ms = time.time_ns() // 1_000_000
            self._index_before = self._index_fence = started_ms // HOUR * HOUR
            self._index_hours = {h for h in self._index_hours if h >= self._index_before}
            self.auto_index.watching = max(self._index_hours, default=None)
            self.auto_index.start()
        self.thread = threading.Thread(target=self._run, daemon=True)
        try:
            self.thread.start()
        except BaseException:
            if self.auto_index is not None:
                self.auto_index.stop()
            raise

    def stop(self):
        if self._guard is not None:
            try:
                if self.thread is not None and self.thread.is_alive():
                    if self.overflow:
                        self.queue.put([self.overflow])
                    self.queue.put(None)
                    self.thread.join()
                if self.auto_index is not None:
                    self.auto_index.stop()
            finally:
                self.close()

    def status(self):
        result = dict(
            backlog=self.queue.qsize(),
            high_water=self.high_water,
            error=self.error,
            overflow=self.overflow,
            paused=self.paused,
        )
        if self.last_repair is not None:
            result["repair"] = self.last_repair
        return result
