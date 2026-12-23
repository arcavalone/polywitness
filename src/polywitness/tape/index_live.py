"""Partial indexes of the complete prefix of an hour that is still being recorded.

A partial index is the closed-hour index of the first bytes of a growing
journal, which end after a complete gzip member. Its publication names the
prefix: the file's path and identity, the length and the SHA-256 of those
bytes. A reader proves the prefix before using the index and reads every later
row in the ordinary way, so every answer equals a read of the whole captured
file. A partial index is never accepted as a closed-hour index or the reverse.
"""

import hashlib
import io
import json
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .index import (
    GUARD,
    NAME,
    PARTIAL,
    REF_LIMIT,
    SCHEMA,
    SEMANTICS,
    UNVERIFIED,
    AutomaticBudget,
    Budget,
    artifact_header,
    check_destination,
    check_segment,
    digest,
    discard_staged,
    file_version,
    folder,
    identity,
    label,
    patient_writer,
    publication,
    regular,
    require_owner,
    require_version,
    sealed,
    skip_reason,
    staged_version,
    verified,
)
from .index_history import MAX_DIRECTORY, MIB, Bypass, Compiler, IndexLimit
from .recorder import DECODE_ERRORS, FORMAT_VERSION, encode, segment, stamp, transient_read
from .repair import MAGIC, pending_bytes
from .replay import BLOCK, GapIndex, Sealed, SegmentMoved, View, prefix_digest, proven

# Rows folded since the last publication that trigger the next one. A reader
# reads these rows, and those appended since, in the ordinary way.
PUBLISH_ROWS = 16_384
PUBLISH_BYTES = 512 * 1024
# Complete bytes appended since the last fold that trigger the next fold.
FOLD_BYTES = 8 * 1024
# Bytes of large gzip members that a partial index may carry as copies.
COPY_LIMIT = 64 * MIB
POLL_SECONDS = 0.5
# Longest pause, in seconds, between attempts while publication is refused.
RETRY_LIMIT = 64
# An explicit build of one large hour can hold the cache guard this long.
PUBLISH_WAIT = 30


def name(hour):
    return "pw-" + label(hour) + ".part"


def partial_publication(cache, hour):
    return publication(cache, hour, kind=PARTIAL)


def replaceable_partial(cache, hour):
    """Refuse to replace a partial publication this program did not write."""
    try:
        return partial_publication(cache, hour)
    except FileNotFoundError:
        pass
    except DECODE_ERRORS as exc:
        raise ValueError(f"{name(hour)} exists and is not a partial index publication") from exc


def same_prefix(root, ref, path, source):
    resolved = root.resolve()
    if (ref["root"], ref["path"], ref["ino"]) != (
        str(resolved),
        str(resolved / path.relative_to(root)),
        source[2],
    ):
        raise Bypass("stale")
    if len(source) > 4:
        # A repair marker means the hour may still change below any boundary.
        raise Bypass("repair_pending")
    if not 0 < ref["boundary"] <= source[0]:
        raise Bypass("stale")


def directory(ref, artifact, check):
    if digest(artifact, check) != ref["digest"]:
        raise Bypass("damaged")
    artifact.seek(ref["directory"])
    raw = artifact.read(MAX_DIRECTORY)
    if hashlib.sha256(raw).hexdigest() != ref["directory_digest"]:
        raise Bypass("damaged")
    data = json.loads(raw)
    if data["rows"] != ref["rows"] or data["source"] != [ref["boundary"], ref["sha256"]]:
        raise Bypass("damaged")
    check()
    return data


@contextmanager
def partial(root, cache, hour, key, check):
    path, source = key
    # A publisher can retire a generation between reading its name and
    # opening it. Try the latest pointer once, under the same deadline.
    for attempt in range(2):
        check()
        ref = partial_publication(cache, hour)
        same_prefix(root, ref, path, source)
        file = cache / (ref["generation"] + ".pwi")
        try:
            length = regular(file)
            if length != ref["length"] or not 0 < length - ref["directory"] <= MAX_DIRECTORY:
                raise Bypass("damaged")
            artifact = file.open("rb")
        except FileNotFoundError:
            if attempt:
                raise
        else:
            break
    with artifact:
        yield ref, artifact, directory(ref, artifact, check)


@contextmanager
def prefix(root, cache, hour, key, check):
    """Prove the source bytes before handing the plan to the ordinary reader."""
    path, source = key
    with (
        partial(root, cache, hour, key, check) as (ref, artifact, data),
        path.open("rb") as raw,
    ):
        if os.fstat(raw.fileno()).st_ino != source[2]:
            raise Bypass("stale")
        hashed = prefix_digest(raw, ref["boundary"], check)
        if hashed is None or hashed.hexdigest() != ref["sha256"]:
            raise Bypass("stale")
        check()
        yield raw, artifact, data, hashed, ref["boundary"]


def follower(root, cache, hour, path, source, check):
    """Seed live_gaps, which verifies the source digest before using this evidence."""
    key = path, source
    try:
        with partial(root, cache, hour, key, check) as (ref, _, data):
            view = View(path, source[2], ref["boundary"], ref["sha256"], ())
    except FileNotFoundError:
        # The live pointer may just have been retired. Keep using the
        # already captured source stamp and the same request deadline.
        if not (cache / f"pw-{label(hour)}.ref").exists():
            raise
        with verified(root, cache, hour, key, check) as (raw, _, data, _):
            view = View(path, source[2], source[0], digest(raw, check), ())
    if not data["closed"]:
        # The next row may still contribute to opening evidence.
        return None
    gaps = [row for row in data["gaps"] if row["start"] < hour]
    return GapIndex(gaps, opening=set(map(tuple, data["opening"])), view=view, resumable=True)


def discard_artifact(path):
    """Delete one generation written for this cache, never a different file."""
    try:
        regular(path)
        before = stamp(path)
        header = artifact_header(path.parent, path.stem)
        with path.open("rb") as stream:
            if stream.read(len(header)) != header:
                return
        if stamp(path) == before:
            path.unlink()
    except DECODE_ERRORS:
        pass  # Already gone, or a reader on Windows still has it open.


def sweep(cache, hour, keep=()):
    """Delete the hour's generations that nothing names. Needs the guard.

    A publisher can stop at any point, so its memory is not enough. Leftovers
    would count against the cache limit until they were the oldest files.
    """
    named = set(keep)
    for kind in ("final", PARTIAL):
        try:
            named.add(publication(cache, hour, kind=kind)["generation"])
        except FileNotFoundError:
            pass
        except DECODE_ERRORS:
            return  # An unreadable pointer may name any of them.
    for path in cache.glob(f"pw-{label(hour)}-*.pwi"):
        if NAME.fullmatch(path.name) and path.stem not in named:
            discard_artifact(path)


def retire(cache, hour, root):
    """Retire the partial pointer only after the final one is durable."""
    path = cache / name(hour)
    try:
        regular(path)
        before = stamp(path)
        ref = partial_publication(cache, hour)
        require_owner(root, ref)
        if stamp(path) == before:
            path.unlink()
    except DECODE_ERRORS:
        # A busy reader or an unrecognizable file may stay. The final wins.
        pass
    sweep(cache, hour)


class Changed(Exception):
    """The followed file is no longer the bytes already folded."""


class Members(Sealed):
    """Complete gzip members only. An unfinished member is not data yet."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = 0

    def finish(self):
        pass

    def readinto(self, buffer):
        size = super().readinto(buffer)
        self.passed += size
        return size


class LiveIndex:
    """Fold one growing hour incrementally and publish partial indexes of it."""

    def __init__(self, root, cache, hour):
        self.root, self.cache, self.hour = root, cache, hour
        self.path = segment(root, hour)
        self.header = len(artifact_header(cache, "pw-" + label(hour) + "-" + "0" * 32))
        self.reset()

    def reset(self):
        self.compiler = Compiler(self.hour)
        self.boundary = 0
        self.digest = hashlib.sha256()
        self.ino = None
        self.copies = []
        self.copied = 0
        self.published = self.published_bytes = 0

    @property
    def unpublished(self):
        return self.compiler.count - self.published

    def copy(self, data):
        offset = self.header + self.copied
        self.copied += len(data)
        if self.copied > COPY_LIMIT:
            raise IndexLimit("too many large members for a partial index")
        self.copies.append(data)
        return offset

    def pending(self):
        """Complete-or-not bytes appended after the folded prefix."""
        info = self.path.stat()
        if self.ino is not None and (info.st_ino != self.ino or info.st_size < self.boundary):
            raise Changed(self.path)
        return info.st_size - self.boundary

    def fold(self):
        """Fold the complete members appended since the last fold."""
        if pending_bytes(self.path) is not None:
            raise Changed(self.path)
        info = self.path.stat()
        if self.ino is not None and info.st_ino != self.ino:
            raise Changed(self.path)
        if info.st_size <= self.boundary:
            if info.st_size < self.boundary:
                raise Changed(self.path)
            return 0
        if self.boundary:
            with self.path.open("rb") as raw:
                raw.seek(self.boundary)
                # The recorder never pads. Keep file and stream offsets equal.
                if not MAGIC.startswith(raw.read(len(MAGIC))):
                    raise ValueError("unexpected bytes after a member")
        before = self.compiler.count
        members = Members(
            self.path, (info.st_size, 0, info.st_ino, 0), self.boundary, self.digest
        )
        with io.BufferedReader(members, BLOCK) as stream:
            self.compiler.feed(stream, True, self.copy, self.boundary)
        if members.passed != members.boundary - self.boundary:
            raise ValueError("unexpected padding")
        self.boundary = members.boundary
        self.ino = info.st_ino
        return self.compiler.count - before

    def validate(self):
        key = identity(self.root, self.hour)
        view = View(self.path, self.ino, self.boundary, self.digest.hexdigest(), ())
        if not key or key[0] != self.path or not proven(view):
            raise Changed(self.path)

    def publish(self, floor, evicted):
        """An unsuccessful publication leaves the old prefix usable."""
        cache, hour = self.cache, self.hour
        if folder(cache, self.root) != cache:
            raise Bypass("unsafe_cache")
        # The whole recording was checked before the first fold.
        check_segment(self.path, cache, set())
        replaceable_partial(cache, hour)
        data = self.compiler.data([self.boundary, self.digest.hexdigest()])
        generation = "pw-" + label(hour) + "-" + uuid.uuid4().hex
        artifact = cache / (generation + ".pwi")
        staging = cache / (generation + ".tmp")
        marker = 0 if (cache / GUARD).exists() else len(encode(str(cache)))
        estimate = self.header + self.copied + len(data) + REF_LIMIT
        initial = Budget(cache, floor)
        if marker:
            initial.require(marker)
        initial.require_free(estimate + marker)
        created = staged = published = False
        saved = staged_key = None
        with patient_writer(cache, self.root, PUBLISH_WAIT):
            budget = AutomaticBudget(cache, floor, evicted, protect=hour)
            budget.require_free(estimate)
            try:
                with artifact.open("x+b", buffering=0) as out:
                    artifact_id = os.fstat(out.fileno()).st_ino
                    created = True
                    hashed = hashlib.sha256()

                    def write(chunk):
                        hashed.update(chunk)
                        return budget.write(out, chunk)

                    if (
                        write(artifact_header(cache, generation)) != 0
                        or out.tell() != self.header
                    ):
                        raise ValueError("unexpected header length")
                    for chunk in self.copies:
                        write(chunk)
                    offset = write(data)
                    os.fsync(out.fileno())
                    length = out.tell()
                saved = UNVERIFIED
                saved = staged_version(artifact, artifact_id, length, hashed.hexdigest())
                ref = dict(
                    schema=SCHEMA,
                    semantics=SEMANTICS,
                    version=FORMAT_VERSION,
                    kind=PARTIAL,
                    generation=generation,
                    hour=hour,
                    cache=str(cache),
                    root=str(self.root),
                    path=str(self.path),
                    ino=self.ino,
                    boundary=self.boundary,
                    sha256=self.digest.hexdigest(),
                    rows=self.compiler.count,
                    length=length,
                    digest=hashed.hexdigest(),
                    directory=offset,
                    directory_digest=hashlib.sha256(data).hexdigest(),
                )
                encoded = sealed(ref)
                if len(encoded) > REF_LIMIT:
                    raise ValueError("publication too large")
                with staging.open("xb", buffering=0) as f:
                    staging_id = os.fstat(f.fileno()).st_ino
                    staged = True
                    budget.write(f, encoded)
                    os.fsync(f.fileno())
                staged_key = UNVERIFIED
                staged_key = staged_version(
                    staging, staging_id, len(encoded), hashlib.sha256(encoded).hexdigest()
                )
                self.validate()
                require_version(artifact, saved)
                outgoing = replace(staging, cache, hour, staged_key, self.root)
                published = True
            finally:
                try:
                    if staged and not published:
                        discard_staged(staging, staging_id, staged_key)
                    if created and not published:
                        discard_staged(artifact, artifact_id, saved)
                except OSError, Bypass:
                    pass
            self.published = self.compiler.count
            self.published_bytes = self.boundary
            # Keep the one just replaced, whoever published it: a reader may
            # have read its name and not opened it yet.
            sweep(cache, hour, (outgoing["generation"],) if outgoing else ())
        return ref


def replace(staging, cache, hour, staged_key, root, attempts=5):
    # Windows refuses to replace a file another process has open. Readers
    # hold a publication only while reading it, so a short retry suffices.
    for attempt in range(attempts):
        try:
            pointer = cache / name(hour)
            before = file_version(pointer)
            outgoing = replaceable_partial(cache, hour)
            require_owner(root, outgoing)
            require_version(staging, staged_key)
            require_version(pointer, before)
            staging.replace(pointer)
            return outgoing
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.02 * (attempt + 1))


def follow(root, cache, hour, floor, send, *, stopping=lambda: False, poll=POLL_SECONDS):
    """Follow the one hour offered by the recorder, until it seals or stops."""
    root = Path(root).resolve(strict=True)
    cache = folder(cache, root)
    check_destination(root, cache)
    live = LiveIndex(root, cache, hour)
    failures = 0
    refused, delay, retry, resume = None, 0, 0, 0
    repairing = False

    def refuse(exc):
        # A full disk, a shared cache or an unreadable file can last for
        # hours. Report each reason once and slow down.
        nonlocal refused, delay
        reason = skip_reason(exc)
        if reason != refused:
            send("skipped", reason)
        refused, delay = reason, min(delay * 2 or 1, RETRY_LIMIT)
        return time.monotonic() + delay

    while not stopping():
        if time.monotonic() < resume:
            time.sleep(poll)
            continue
        try:
            if pending_bytes(live.path) is not None:
                # A deferred trim may outlast the transient-error retry limit.
                # Wait for the writer, then start with the repaired bytes.
                if not repairing:
                    send("skipped", "repair_pending")
                    live.reset()
                    failures = 0
                    repairing = True
                time.sleep(poll)
                continue
            repairing = False
            if live.pending() >= FOLD_BYTES and live.fold():
                failures = 0
            # Not tied to a new fold: a refused publication is still due when
            # the journal has gone quiet.
            due = (
                live.unpublished >= PUBLISH_ROWS
                or live.boundary - live.published_bytes >= PUBLISH_BYTES
            )
            if due and time.monotonic() >= retry:
                try:
                    live.publish(floor, lambda h: send("evicted", h))
                except IndexLimit:
                    raise
                except DECODE_ERRORS as exc:
                    retry = refuse(exc)
                else:
                    send("partial", live.boundary)
                    refused, delay = None, 0
        except IndexLimit as exc:
            send("skipped", skip_reason(exc))
            return
        except (Changed, SegmentMoved, *DECODE_ERRORS) as exc:
            # A failed fold can already have consumed rows. Never extend it.
            live.reset()
            failures += 1
            if failures >= 3:
                if not (transient_read(exc) or isinstance(exc, (Changed, SegmentMoved))):
                    # The same rows would fail again.
                    send("skipped", skip_reason(exc))
                    return
                resume = refuse(exc)
        time.sleep(poll)
