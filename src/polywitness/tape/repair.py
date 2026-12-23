"""Preserve a damaged final member and commit its loss evidence before resuming."""

import hashlib
import json
import os
import re
import time
import zlib
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from . import recorder

MAGIC = b"\x1f\x8b\x08"
BLOCK = 65536
PENDING = ".repair-pending.json"
PENDING_LIMIT = 4096
VERSION = re.compile(rb'^\s*\{\s*"v"\s*:\s*(-?(?:0|[1-9][0-9]*))')


class RepairDeferred(OSError):
    """The saved evidence or gap could not be committed."""

    def __init__(self, message, start):
        super().__init__(message)
        self.start = start


def repair_gap(start, through):
    # Only these gaps use recovery in file order. Existing write-error
    # gaps retain the checkpoint and receive-time rules of version 2.
    return dict(recorder.gap(start, through, 0, "write_error"), repair=True)


def is_repair_gap(row):
    return row.get("repair") is True and row.get("reason") == "write_error"


def _row(line):
    if len(line) > recorder.MAX_LINE:
        raise ValueError("oversized recording row")
    if recorder.ORDINARY.fullmatch(line) or (
        len(line) <= 1024 and recorder.PRICE.fullmatch(line)
    ):
        return
    list(recorder.read(Path("row.jsonl"), raw=BytesIO(line)))


def _lines(pending, data, check=_row):
    pending.extend(data)
    last = None
    while (end := pending.find(b"\n")) >= 0:
        last = bytes(pending[: end + 1])
        check(last)
        del pending[: end + 1]
    if len(pending) > recorder.MAX_LINE:
        raise ValueError("oversized recording row")
    return last


def _known_boundary(saw_row, boundary):
    if not saw_row:
        raise ValueError("Cannot determine journal version from incomplete first member")
    return boundary


def _candidate(raw, offset, end):
    """Recognize a complete later member with valid current or older rows."""
    raw.seek(offset)
    stream = zlib.decompressobj(31)
    pending = bytearray()
    saw_row = False
    old = False

    def check(line):
        nonlocal old
        try:
            _row(line)
        except recorder.InvalidRecording as exc:
            if exc.reason != "format_version":
                raise
            row = json.loads(line)
            if (
                not isinstance(row, dict)
                or type(row.get("v")) is not int
                or type(row.get("t")) is not int
                or not isinstance(row.get("type"), str)
            ):
                raise
            old = True

    try:
        while raw.tell() < end:
            chunk = raw.read(min(BLOCK, end - raw.tell()))
            if not chunk:
                raise OSError("recording changed during repair scan")
            while chunk:
                out = stream.decompress(chunk, BLOCK)
                saw_row = _lines(pending, out, check) is not None or saw_row
                if stream.eof:
                    if pending or not saw_row:
                        return None
                    return "format_version" if old else "valid"
                chunk = stream.unconsumed_tail
    except OSError:
        raise
    except recorder.DECODE_ERRORS:
        pass
    return None


def _later_member(raw, boundary, end):
    raw.seek(boundary + 1)
    previous = b""
    while raw.tell() < end:
        block = raw.read(min(BLOCK, end - raw.tell()))
        if not block:
            raise OSError("recording changed during repair scan")
        start = raw.tell() - len(block) - len(previous)
        combined = previous + block
        index = 0
        while (index := combined.find(MAGIC, index)) >= 0:
            offset = start + index
            saved = raw.tell()
            found = _candidate(raw, offset, end)
            raw.seek(saved)
            if found:
                return found
            index += 1
        previous = combined[-2:]
    return None


def _scan(raw, size):
    boundary = 0
    saw_row = False
    sealed = None
    while boundary < size:
        raw.seek(boundary)
        head = raw.read(min(3, size - boundary))
        raw.seek(boundary)
        if head.startswith(b"\0"):
            # gzip permits zero padding. Keep padding before a later member;
            # a zero-filled suffix after the final member is recoverable loss.
            while raw.tell() < size:
                block = raw.read(min(BLOCK, size - raw.tell()))
                if not block:
                    raise OSError("recording changed during repair scan")
                nonzero = block.lstrip(b"\0")
                if nonzero:
                    if not boundary:
                        raise ValueError("invalid gzip header")
                    boundary = raw.tell() - len(nonzero)
                    break
            else:
                return _known_boundary(saw_row, boundary), sealed
            continue
        if not head or not MAGIC.startswith(head):
            raise ValueError("invalid gzip header")
        stream = zlib.decompressobj(31)
        pending = bytearray()
        last = None
        while raw.tell() < size:
            chunk = raw.read(min(BLOCK, size - raw.tell()))
            if not chunk:
                raise OSError("recording changed during repair scan")
            while chunk:
                out = stream.decompress(chunk, BLOCK)
                line = _lines(pending, out)
                if line is not None:
                    saw_row = True
                    last = line
                if stream.eof:
                    if pending:
                        raise ValueError("truncated recording row")
                    if last is not None:
                        sealed = json.loads(last)["t"]
                    raw.seek(-len(stream.unused_data), 1)
                    boundary = raw.tell()
                    break
                chunk = stream.unconsumed_tail
            if stream.eof:
                break
        else:
            later = _later_member(raw, boundary, size)
            if later == "format_version":
                raise recorder.InvalidRecording(reason="format_version")
            if later:
                raise ValueError("ambiguous incomplete member")
            if pending:
                version = VERSION.match(pending)
                if version and int(version[1]) != recorder.FORMAT_VERSION:
                    raise recorder.InvalidRecording(reason="format_version")
                try:
                    _row(bytes(pending) + b"\n")
                except recorder.InvalidRecording as exc:
                    if exc.reason == "format_version":
                        raise
                except recorder.DECODE_ERRORS:
                    pass
            return _known_boundary(saw_row, boundary), sealed
    return None, sealed


def _zero_suffix(raw, size):
    end = size
    while end:
        start = max(0, end - BLOCK)
        raw.seek(start)
        block = raw.read(end - start)
        if len(block) != end - start:
            raise OSError("recording changed during repair scan")
        nonzero = block.rstrip(b"\0")
        if nonzero:
            return start + len(nonzero)
        end = start
    return 0


def scan(raw):
    """Find a torn final member, preserving complete members and their rows."""
    raw.seek(0, 2)
    size = raw.tell()
    try:
        return _scan(raw, size)
    except recorder.DECODE_ERRORS as exc:
        if isinstance(exc, OSError) or recorder.decode_reason(exc) == "format_version":
            raise
        # A preallocated or zero-filled tail may yield a deflate, CRC or row
        # error. A run of at least a full trailer gives evidence beyond the
        # ordinary trailing zero bytes of a member's ISIZE. Prove that the
        # nonzero prefix is a readable journal with an incomplete member.
        end = _zero_suffix(raw, size)
        if size - end < 8:
            raise
        boundary, last = _scan(raw, end)
        if boundary is None:
            raise
        return boundary, last


def tail_offset(raw):
    return scan(raw)[0]


def now_ms():
    return time.time_ns() // 1_000_000


def pending_bytes(path):
    """Capture the exact small marker, including its absence, for readers."""
    try:
        with path.with_name(PENDING).open("rb") as stream:
            data = stream.read(PENDING_LIMIT + 1)
    except FileNotFoundError:
        return None
    if len(data) > PENDING_LIMIT:
        raise recorder.InvalidRecording()
    return data


def with_pending(path, source):
    data = pending_bytes(path)
    return source if data is None else (*source, data)


def parse_pending(data, hour):
    value = json.loads(data)
    if (
        not isinstance(value, dict)
        or type(value.get("v")) is not int
        or value["v"] != recorder.FORMAT_VERSION
        or type(value.get("boundary")) is not int
        or value["boundary"] < 0
        or type(value.get("size")) is not int
        or value["size"] <= 0
        or type(value.get("start")) is not int
        or type(value.get("t")) is not int
        or not hour <= value["start"] <= value["t"] < hour + recorder.HOUR
        or not isinstance(value.get("saved"), str)
        or not re.fullmatch(r"saved-tail-[A-Za-z0-9_-]+\.bin", value["saved"])
        or any(
            not isinstance(value.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", value[key])
            for key in ("prefix", "tail")
        )
    ):
        raise recorder.InvalidRecording()
    return value


def _publish_pending(path, value):
    temporary = path.with_name(".repair-pending-" + uuid4().hex + ".tmp")
    with temporary.open("xb") as stream:
        data = recorder.encode(value)
        if stream.write(data) != len(data):
            raise OSError("short write while saving loss evidence")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _digest(raw, start, length):
    raw.seek(start)
    digest = hashlib.sha256()
    while length:
        block = raw.read(min(BLOCK, length))
        if not block:
            raise OSError("recording changed while checking its tail")
        digest.update(block)
        length -= len(block)
    return digest.hexdigest()


def save_tail(raw, path, boundary):
    saved = path.with_name("saved-tail-" + uuid4().hex + ".bin")
    raw.seek(boundary)
    digest = hashlib.sha256()
    length = 0
    with saved.open("xb") as backup:
        while block := raw.read(BLOCK):
            if backup.write(block) != len(block):
                raise OSError("short write while saving tail")
            digest.update(block)
            length += len(block)
        backup.flush()
        os.fsync(backup.fileno())
    return saved, length, digest.hexdigest()


def _hour(root, path, guard):
    if guard is None or guard.closed:
        raise RuntimeError("Recorder lock is not held")
    root = Path(root).resolve()
    path = Path(path).resolve()
    if not path.is_relative_to(root) or path.is_relative_to(root / "archive"):
        raise ValueError("refusing to repair an archived or foreign recording")
    parts = path.relative_to(root).parts
    if len(parts) != 5 or path.name != "tape.jsonl.gz":
        raise ValueError("not a live gzip hour")
    date = datetime.strptime("/".join(parts[:4]), "%Y/%m/%d/%H").replace(tzinfo=UTC)
    if date.strftime("%Y/%m/%d/%H") != "/".join(parts[:4]):
        raise ValueError("not a canonical live hour")
    return path, int(date.timestamp() * 1000)


def _interrupted_gap(raw, boundary, size, member):
    suffix = size - boundary
    raw.seek(boundary)
    data = raw.read(min(suffix, len(member)))
    if len(data) != min(suffix, len(member)):
        raise OSError("recording changed during repair")
    if suffix <= len(member) and member.startswith(data):
        return suffix == len(member)
    # The gap's own write can tear into a zero-filled extent too. Its
    # nonzero bytes must still be a prefix of the exact intended member.
    end = max(boundary, _zero_suffix(raw, size))
    if size - end < 8 or end - boundary >= len(member):
        raise ValueError("recording changed during repair")
    raw.seek(boundary)
    if not member.startswith(raw.read(end - boundary)):
        raise ValueError("recording changed during repair")
    return False


def _finish(path, hour, can_save, data):
    marker = path.with_name(PENDING)
    value = parse_pending(data, hour)
    boundary = value["boundary"]
    row = repair_gap(value["start"], value["t"])
    member = recorder.packed(path, [row])
    saved = path.with_name(value["saved"])
    if not can_save():
        raise RepairDeferred("Disk floor prevents completing the repair", value["start"])
    try:
        with saved.open("rb") as backup:
            if (
                os.fstat(backup.fileno()).st_size != value["size"]
                or _digest(backup, 0, value["size"]) != value["tail"]
            ):
                raise ValueError("saved tail changed")
        with path.open("r+b", buffering=0) as raw:
            before = recorder.stamp(path, os.fstat(raw.fileno()))
            size = before[0]
            if size < boundary or _digest(raw, 0, boundary) != value["prefix"]:
                raise ValueError("recording changed during repair")
            suffix = size - boundary
            complete = False
            cut = False
            if suffix == value["size"] and _digest(raw, boundary, suffix) == value["tail"]:
                cut = True
            else:
                complete = _interrupted_gap(raw, boundary, size, member)
                if suffix and not complete:
                    save_tail(raw, path, boundary)
                    cut = True
            if recorder.stamp(path) != before or pending_bytes(path) != data:
                raise OSError("recording changed before completing its repair")
            if cut:
                raw.truncate(boundary)
                raw.flush()
                os.fsync(raw.fileno())
        if not complete:
            recorder.append(path, [row], recorder.stamp(path))
            with path.open("r+b", buffering=0) as raw:
                os.fsync(raw.fileno())
        if pending_bytes(path) != data:
            raise OSError("repair marker changed before cleanup")
        marker.unlink()
    except OSError as exc:
        raise RepairDeferred("Could not complete the saved repair", value["start"]) from exc
    return dict(saved=saved, start=row["start"], through=row["t"])


def trim(root, path, *, guard, can_save=lambda: True):
    """Preserve and trim only a proven incomplete live gzip tail."""
    path, hour = _hour(root, path, guard)
    marker = path.with_name(PENDING)
    data = pending_bytes(path)
    if data is not None:
        return _finish(path, hour, can_save, data)
    with path.open("r+b", buffering=0) as raw:
        before = recorder.stamp(path, os.fstat(raw.fileno()))
        boundary, last = scan(raw)
        if recorder.stamp(path) != before or pending_bytes(path) is not None:
            raise OSError("recording changed while checking its tail")
        if boundary is None:
            return None
        start = min(hour + recorder.HOUR - 1, max(hour, last if last is not None else hour))
        if not can_save():
            raise RepairDeferred("Disk floor prevents saving the incomplete tail", start)
        try:
            prefix = _digest(raw, 0, boundary)
            saved, size, tail = save_tail(raw, path, boundary)
            if recorder.stamp(path) != before or pending_bytes(path) is not None:
                raise OSError("recording changed while saving its tail")
            through = max(start, min(now_ms(), hour + recorder.HOUR - 1))
            value = dict(
                v=recorder.FORMAT_VERSION,
                boundary=boundary,
                size=size,
                prefix=prefix,
                tail=tail,
                saved=saved.name,
                start=start,
                t=through,
            )
            _publish_pending(marker, value)
        except OSError as exc:
            raise RepairDeferred("Could not preserve the incomplete tail", start) from exc
    return _finish(path, hour, can_save, recorder.encode(value))
