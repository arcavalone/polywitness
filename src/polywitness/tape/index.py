"""Disposable local generations and publications for version 2 journals."""

import hashlib
import json
import os
import re
import time
import uuid
from collections import defaultdict
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from errno import ENOSPC
from pathlib import Path
from shutil import disk_usage
from stat import S_ISREG

from ..wallet.lock import reserve
from .index_history import MAX_DIRECTORY, MIB, Bypass, compile_hour
from .recorder import (
    DECODE_ERRORS,
    FORMAT_VERSION,
    HOUR,
    InvalidRecording,
    encode,
    segment,
    segments,
    stamp,
)
from .repair import with_pending
from .replay import locate

LIMIT = 512 * MIB
SCHEMA = 3
SEMANTICS = 1
REF_LIMIT = 32768
HOUR_FORMAT = "%Y-%m-%dT%H"
# A .ref publishes the index of a closed hour. A .part publishes a partial
# index of the complete prefix of an hour that is still being recorded.
NAME = re.compile(r"pw-(\d{4}-\d\d-\d\dT\d\d)(\.ref|\.part|-[0-9a-f]{32}\.(?:pwi|tmp))")
PARTIAL = "partial"
GUARD = ".polywitness-index"
# A live publication holds the guard briefly. An explicit build of one large
# hour can hold it for a minute, and the finished hour gets a single attempt.
BUILD_WAIT = 5
FINAL_WAIT = 180
GUARD_POLL = 0.2
# An explicit build steps aside this often, long enough for a waiting writer.
BUILD_TURN = 5
BUILD_PAUSE = 0.5
FIELDS = {
    "seal",
    "schema",
    "semantics",
    "version",
    "hour",
    "cache",
    "root",
    "path",
    "generation",
    "length",
    "directory",
    "sha256",
    "digest",
    "directory_digest",
}


class BudgetExceeded(ValueError):
    """The cache or filesystem cannot accommodate the build."""


class Busy(ValueError):
    """Another writer holds the cache guard for now."""


class SkippedHours(ValueError):
    """The build finished with one or more skipped hours."""


def label(hour):
    return datetime.fromtimestamp(hour / 1000, UTC).strftime(HOUR_FORMAT)


def parse(text):
    hour = int(datetime.strptime(text, HOUR_FORMAT).replace(tzinfo=UTC).timestamp()) * 1000
    if label(hour) != text:
        raise ValueError(f"expected UTC hour YYYY-MM-DDTHH, got {text}")
    return hour


def closed(hour):
    return hour + HOUR <= time.time_ns() // 1_000_000


def folder(cache, root=None):
    cache = Path(cache).resolve()
    if root is not None:
        from .analyze import within_recording

        for base in (root, root / "archive"):
            if cache.is_relative_to(base.resolve()) or (
                base.exists() and within_recording(base, cache)
            ):
                raise Bypass("unsafe_cache")
    return cache


def check_segment(path, cache, seen):
    for directory in path.parents[:4]:
        if directory not in seen:
            seen.add(directory)
            if cache.is_relative_to(directory.resolve()):
                raise Bypass("unsafe_cache")


def check_destination(root, cache):
    # A date directory can itself be a junction out of the recording.
    # Also catch independent directory trees that link the same journals.
    parents = []
    for base in (cache, *cache.parents):
        if root.is_relative_to(base):
            break
        if base.exists():
            parents.append(base)
    seen = set()
    for path in segments(root):
        check_segment(path, cache, seen)
        relative = Path(*path.parts[-5:])
        for base in parents:
            if (base / relative).is_file() or (base / "archive" / relative).is_file():
                raise Bypass("unsafe_cache")


def regular(path):
    info = path.lstat()
    if not S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Bypass("unsafe_cache")
    return info.st_size


def inventory(cache):
    files = {}
    for path in cache.iterdir():
        try:
            files[path] = regular(path)
        except FileNotFoundError:
            # A publisher renamed or removed its staging file meanwhile.
            continue
    return files


def require_owner(root, ref):
    # Default caches are keyed the same way, so a folder renamed only in
    # letter case on Windows is still the same recording.
    if ref is not None and os.path.normcase(ref["root"]) != os.path.normcase(root):
        raise Bypass("replay cache belongs to a different recording")


def check_owners(cache, root):
    """All published hours share one cache budget and one writer lock."""
    for path in cache.iterdir():
        match = NAME.fullmatch(path.name)
        if not match or path.suffix == ".pwi":
            continue
        try:
            hour = parse(match[1])
        except ValueError, OSError, OverflowError:
            continue
        try:
            ref = publication(cache, hour, path=path, kind=None)
        except FileNotFoundError:
            continue
        except OSError:
            # An inaccessible pointer might be another recording's.
            raise
        except DECODE_ERRORS:
            # Unrecognizable files remain subject to the usual ownership
            # and replacement checks. They cannot authorize any deletion.
            continue
        require_owner(root, ref)


@contextmanager
def writer(cache, *, create=False, root=None):
    guard = cache / GUARD
    if create:
        cache.mkdir(parents=True, exist_ok=True)
        # Never open an existing file for truncation or follow a cache link.
        if not guard.exists():
            if root is not None:
                check_owners(cache, root)
            try:
                with guard.open("xb") as f:
                    f.write(encode(str(cache)))
            except FileExistsError as exc:
                raise Busy("another replay index writer is active") from exc
        elif regular(guard) == 0 and list(cache.iterdir()) == [guard]:
            # A process stopped between creating and filling the guard. Two
            # writers here can only write the same bytes.
            with guard.open("r+b") as f:
                f.write(encode(str(cache)))
    regular(guard)
    with guard.open("rb") as f:
        try:
            owner = f.read(REF_LIMIT)
        except PermissionError as exc:
            raise Busy("replay cache guard is locked or inaccessible") from exc
        if owner != encode(str(cache)):
            raise Bypass("unsafe_cache")
        try:
            reserve(f)
        except OSError as exc:
            raise Busy("another replay index writer is active") from exc
        if root is not None:
            check_owners(cache, root)
        yield


@contextmanager
def patient_writer(cache, root, seconds):
    """Wait a bounded time while another process publishes or builds."""
    end = time.monotonic() + seconds
    with ExitStack() as stack:
        while True:
            try:
                stack.enter_context(writer(cache, create=True, root=root))
                break
            except Busy:
                if time.monotonic() >= end:
                    raise
                time.sleep(GUARD_POLL)
        yield


def selected(root, hours):
    if hours:
        return sorted({parse(h) for h in hours}), []
    found, malformed = set(), set()
    for path in segments(root):
        if path.name in ("tape.jsonl", "tape.jsonl.gz"):
            year, month, day, hh = path.parts[-5:-1]
            try:
                hour = parse(f"{year}-{month}-{day}T{hh}")
            except ValueError, OSError, OverflowError:
                malformed.add(path.parent.relative_to(root).as_posix())
                continue
            if closed(hour):
                found.add(hour)
    if not found and not malformed:
        raise ValueError("no closed hours")
    return sorted(found), sorted(malformed)


def identity(root, hour):
    entry = locate(root, hour)
    if entry:
        path, info = entry
        return path, with_pending(path, stamp(path, info))


def same_handle(stream, source):
    info = os.fstat(stream.fileno())
    if (info.st_size, info.st_mtime_ns, info.st_ino) != source[:3]:
        raise Bypass("stale")


class HashReader:
    def __init__(self, stream):
        self.stream = stream
        self.digest = hashlib.sha256()
        self.size = 0

    def read(self, size):
        data = self.stream.read(size)
        self.digest.update(data)
        self.size += len(data)
        return data


def digest(stream, check):
    reader = HashReader(stream)
    stream.seek(0)
    while reader.read(MIB):
        check()
    return reader.digest.hexdigest()


class Budget:
    def __init__(self, cache, floor):
        self.cache = cache
        self.floor = floor
        self.files = inventory(cache) if cache.exists() else {}
        self.used = sum(self.files.values())
        self.reclaimed = 0

    def require(self, size):
        if self.used + size > LIMIT:
            raise BudgetExceeded(
                f"replay cache limit exceeded ({self.used} + {size} > {LIMIT})"
            )
        self.require_free(size)

    def free(self):
        place = self.cache
        while place.parent != place and not place.exists():
            place = place.parent
        return disk_usage(place).free

    def require_free(self, size):
        available = self.free()
        if available < self.floor + size:
            raise BudgetExceeded(f"free-space reserve would be crossed ({self.floor} bytes)")
        return available

    def write(self, stream, data):
        self.require(len(data))
        offset = stream.tell()
        if stream.write(data) != len(data):
            raise OSError("short replay index write")
        self.used += len(data)
        return offset


def artifact_header(cache, generation):
    return encode(["polywitness-index", str(cache), generation])


def sealed(ref):
    """Encode a pointer with a checksum of its own fields.

    Pointers are replaced and removed by name. A document that this program
    did not write has no matching checksum, whatever values it holds.
    """
    body = {k: v for k, v in ref.items() if k != "seal"}
    mark = hashlib.sha256(b"polywitness pointer\n" + encode(body)).hexdigest()
    return encode({**body, "seal": mark})


def well_formed(hour, ref):
    """Accept exactly the fields and types this program publishes.

    Replacing, retiring, evicting and removing all depend on this check, so
    a file that only resembles a publication is never treated as ours.
    """
    partial = "kind" in ref
    extra = {"kind", "ino", "boundary", "rows"} if partial else {"source"}
    if ref.keys() != FIELDS | extra or (partial and ref["kind"] != PARTIAL):
        return False
    numbers = ["schema", "semantics", "version", "hour", "length", "directory"]
    if partial:
        numbers += ["ino", "boundary", "rows"]
    if any(type(ref[k]) is not int for k in numbers) or any(ref[k] <= 0 for k in numbers[4:]):
        return False
    if not ref["directory"] < ref["length"] <= ref["directory"] + MAX_DIRECTORY:
        return False
    # The directory follows the identifying header.
    if ref["directory"] < len(artifact_header(ref["cache"], ref["generation"])):
        return False
    if any(
        not re.fullmatch("[0-9a-f]{64}", ref[k])
        for k in ("sha256", "digest", "directory_digest")
    ):
        return False
    # Do not follow any path supplied by the pointer.
    root = Path(ref["root"])
    if not root.is_absolute() or ".." in root.parts:
        return False
    if partial:
        return ref["path"] == str(segment(root, hour))
    source = ref["source"]
    return (
        isinstance(source, list)
        and len(source) == 4
        and all(type(n) is int for n in source)
        and source[0] > 0
        and source[2] > 0
        and ref["path"]
        in {
            str(segment(base, hour, compressed))
            for base in (root, root / "archive")
            for compressed in (True, False)
        }
    )


def owned_hours(cache, files, *, orphans=False):
    """Find disposable artifacts and their publications, oldest hour first."""
    groups = defaultdict(list)
    for path in files:
        match = NAME.fullmatch(path.name)
        if match:
            try:
                groups[parse(match[1])].append(path)
            except ValueError, OSError, OverflowError:
                # Not an hour this program could have written: keep it.
                continue
    for hour, paths in sorted(groups.items()):
        refs = {}
        for path in paths:
            if path.suffix == ".pwi":
                continue
            try:
                key = stamp(path)
                kind = {".part": PARTIAL, ".ref": "final"}.get(path.suffix)
                ref = publication(cache, hour, path=path, kind=kind)
                if path.suffix in (".ref", ".part") or ref["generation"] == path.stem:
                    refs[path] = ref, key
            except DECODE_ERRORS:
                continue
        owned = {}
        for path in paths:
            if path.suffix != ".pwi":
                continue
            regular(path)
            key = stamp(path)
            header = artifact_header(cache, path.stem)
            with path.open("rb") as stream:
                if stream.read(len(header)) == header:
                    owned[path] = key
        for path, (ref, key) in refs.items():
            artifact = cache / (ref["generation"] + ".pwi")
            if artifact in owned:
                owned[path] = key
            elif (
                orphans
                and path.suffix in (".ref", ".part")
                and artifact not in files
                and file_version(artifact) is None
            ):
                # Explicit removal only. Eviction still requires the artifact.
                owned[path] = key
        if owned:
            yield hour, owned


class AutomaticBudget(Budget):
    def __init__(self, cache, floor, evicted, *, protect=None):
        super().__init__(cache, floor)
        # Never evict the prefix that still serves this hour while its
        # replacement (or its final index) is under construction.
        self.candidates = (
            (h, files) for h, files in owned_hours(cache, self.files) if h != protect
        )
        self.evicted = evicted
        self.disk_credit = 0

    def require(self, size):
        # Reclaimed space counts towards the cache cap only.
        self.require_free(size + self.disk_credit)
        need = self.used + size - LIMIT
        if need <= 0:
            return
        plan = []
        for hour, owned in self.candidates:
            plan.append((hour, owned))
            need -= sum(key[0] for key in owned.values())
            if need <= 0:
                break
        if need > 0:
            super().require(size)
        before = self.require_free(size + self.disk_credit)
        reclaimed = self.reclaimed
        for hour, owned in plan:
            removed = False
            try:
                # A reader on Windows may still hold a pointer open. If the
                # unlink fails, its generation must still be there.
                for path in sorted(owned, key=lambda p: p.suffix == ".pwi"):
                    key = owned[path]
                    regular(path)
                    if stamp(path) != key:
                        raise Bypass("cache changed during eviction")
                    path.unlink()
                    self.used -= key[0]
                    self.reclaimed += key[0]
                    removed = True
            finally:
                if removed:
                    self.evicted(hour)
        # Deleting a short file can return a whole filesystem allocation unit.
        self.disk_credit += max(self.free() - before, self.reclaimed - reclaimed)
        self.require_free(size + self.disk_credit)


def file_version(path):
    """Recognize a file changing or appearing during the publication checks."""
    try:
        regular(path)
        return stamp(path)
    except FileNotFoundError:
        return None


def require_version(path, expected):
    if file_version(path) != expected:
        raise Bypass("cache changed during publication")


def replaceable(cache, hour):
    """Refuse a destination this program did not publish."""
    try:
        return publication(cache, hour)
    except FileNotFoundError:
        pass
    except DECODE_ERRORS as exc:
        raise ValueError(
            f"pw-{label(hour)}.ref exists and is not a replay index publication"
        ) from exc


# A write in progress (None) can be cleaned up by file identity. Once
# complete, only remove a generation whose verified version is still ours.
UNVERIFIED = object()


def staged_version(path, inode, length, expected):
    # Windows can defer timestamps until the writer closes. Verify the
    # bytes at that point and recheck this version just before publication.
    key = file_version(path)
    if key is None or key[2] != inode or key[0] != length:
        raise Bypass("cache changed during publication")
    with path.open("rb") as stream:
        if digest(stream, lambda: None) != expected:
            raise ValueError("damaged staged artifact")
    return key


def discard_staged(path, inode, saved):
    """Remove an unfinished file. Leave one that another writer put there."""
    current = file_version(path)
    if current is None or current[2] != inode or (saved is not None and current != saved):
        return
    path.unlink(missing_ok=True)


def generate(root, cache, hour, sources, budget):
    path, source = sources[hour]
    if len(source) > 4:
        raise Bypass("repair_pending")
    name = f"pw-{label(hour)}"
    generation = name + "-" + uuid.uuid4().hex
    artifact = cache / (generation + ".pwi")
    staging = cache / (generation + ".tmp")
    created = staged = published = False
    saved = staged_key = None
    try:
        with path.open("rb") as raw, artifact.open("x+b", buffering=0) as out:
            artifact_id = os.fstat(out.fileno()).st_ino
            created = True
            same_handle(raw, source)
            stored = HashReader(raw)
            hashed = hashlib.sha256()

            def write(data):
                hashed.update(data)
                return budget.write(out, data)

            write(artifact_header(cache, generation))
            directory = compile_hour(stored, path.suffix == ".gz", write, hour)
            offset = write(directory)
            os.fsync(out.fileno())
            ref = dict(
                schema=SCHEMA,
                semantics=SEMANTICS,
                version=FORMAT_VERSION,
                hour=hour,
                cache=str(cache),
                root=str(root),
                path=str(path),
                source=source,
                sha256=stored.digest.hexdigest(),
                generation=generation,
                length=out.tell(),
                digest=hashed.hexdigest(),
                directory=offset,
                directory_digest=hashlib.sha256(directory).hexdigest(),
            )
            if digest(raw, lambda: None) != ref["sha256"]:
                raise ValueError("source changed during build")
            same_handle(raw, source)
        saved = UNVERIFIED
        saved = staged_version(artifact, artifact_id, ref["length"], ref["digest"])
        data = sealed(ref)
        if len(data) > REF_LIMIT:
            raise ValueError("publication too large")
        with staging.open("xb", buffering=0) as f:
            staging_id = os.fstat(f.fileno()).st_ino
            staged = True
            budget.write(f, data)
            os.fsync(f.fileno())
        staged_key = UNVERIFIED
        staged_key = staged_version(
            staging, staging_id, len(data), hashlib.sha256(data).hexdigest()
        )
        if any(identity(root, h) != key for h, key in sources.items()):
            raise ValueError("source changed during build")
        # A conflicting file can appear while the hour is being built.
        pointer = cache / (name + ".ref")
        before = file_version(pointer)
        require_owner(root, replaceable(cache, hour))
        require_version(artifact, saved)
        require_version(staging, staged_key)
        require_version(pointer, before)
        staging.replace(pointer)
        published = True
        return ref
    finally:
        try:
            if staged and not published:
                discard_staged(staging, staging_id, staged_key)
            if created and not published:
                discard_staged(artifact, artifact_id, saved)
        except (OSError, Bypass) as exc:
            raise RuntimeError("could not clean up incomplete replay index") from exc


def skip_reason(exc):
    if isinstance(exc, InvalidRecording):
        return (
            "unsupported recording version"
            if exc.reason == "format_version"
            else "invalid recording"
        )
    if isinstance(exc, (json.JSONDecodeError, UnicodeError)):
        return "invalid recording JSON"
    reason = (exc.strerror if isinstance(exc, OSError) else None) or str(exc)
    return reason.split("\n", 1)[0][:120] or "invalid recording"


def build(root, cache, hours=None, *, floor=3_000_000_000, progress=print):
    root = Path(root).resolve(strict=True)
    cache = folder(cache, root)
    chosen, malformed = selected(root, hours)
    sources = {}
    skipped = [f"Skipping {date}: invalid date folder" for date in malformed]
    for message in skipped:
        progress(message)

    def skip(hour, exc):
        if isinstance(exc, OSError) and exc.errno == ENOSPC:
            raise exc
        message = f"Skipping {label(hour)} UTC: {skip_reason(exc)}"
        skipped.append(message)
        progress(message)

    estimate = 0
    for h in chosen:
        try:
            if not closed(h):
                raise ValueError("only closed UTC hours may be indexed")
            key = identity(root, h)
            if key is None:
                raise ValueError("missing recording")
            replaceable(cache, h)
        except (OSError, ValueError) as exc:
            skip(h, exc)
            continue
        sources[h] = key
        path, source = key
        estimate += MAX_DIRECTORY + REF_LIMIT
        if path.suffix == ".gz":
            estimate += source[0]
    if not sources:
        raise SkippedHours("\n".join(skipped))
    progress(f"Estimated additional bytes: {estimate} for {len(sources)} hour(s)")
    check_destination(root, cache)
    marker = 0 if (cache / GUARD).exists() else len(encode(str(cache)))
    Budget(cache, floor).require(estimate + marker)
    turn = time.monotonic()
    for i, (h, key) in enumerate(sources.items(), 1):
        # Let the recorder publish its live hour between two builds.
        if time.monotonic() - turn >= BUILD_TURN:
            time.sleep(BUILD_PAUSE)
            turn = time.monotonic()
        with patient_writer(cache, root, BUILD_WAIT):
            budget = Budget(cache, floor)
            if i == 1:
                budget.require(estimate)
            progress(f"Building {label(h)} UTC ({i}/{len(sources)})")
            try:
                # The next hour can be growing. Replay validates each hour on its own.
                ref = generate(root, cache, h, {h: key}, budget)
                retire_partial(cache, h, root)
            except BudgetExceeded:
                raise
            except DECODE_ERRORS as exc:
                skip(h, exc)
                continue
            progress(f"Published {label(h)} UTC ({ref['length']} bytes)")
    if skipped:
        raise SkippedHours("\n".join(skipped))
    return inspect(cache)


def build_automatic(root, cache, hour, floor, evicted):
    if not closed(hour):
        raise ValueError("only closed UTC hours may be indexed")
    root = Path(root).resolve(strict=True)
    cache = folder(cache, root)
    key = identity(root, hour)
    if key is None or key[0] != segment(root, hour):
        raise ValueError("missing or moved recording")
    check_destination(root, cache)
    replaceable(cache, hour)
    marker = 0 if (cache / GUARD).exists() else len(encode(str(cache)))
    estimate = MAX_DIRECTORY + REF_LIMIT + key[1][0]
    initial = Budget(cache, floor)
    if marker:
        initial.require(marker)
    initial.require_free(estimate + marker)
    with patient_writer(cache, root, FINAL_WAIT):
        budget = AutomaticBudget(cache, floor, evicted, protect=hour)
        budget.require_free(estimate)
        # This hour is sealed. The following hour can be growing during
        # the build. Replay validates each hour it needs independently.
        generate(root, cache, hour, {hour: key}, budget)
        retire_partial(cache, hour, root)


def retire_partial(cache, hour, root):
    # The final index replaces a partial one of the same hour.
    from .index_live import retire

    retire(cache, hour, root)


def publication(cache, hour, *, path=None, kind="final"):
    name = "pw-" + label(hour)
    if path is None:
        path = cache / (name + (".part" if kind == PARTIAL else ".ref"))
    if regular(path) > REF_LIMIT:
        raise Bypass("damaged")
    with path.open("rb") as f:
        raw = f.read(REF_LIMIT)
    ref = json.loads(raw)
    if (ref["schema"], ref["semantics"], ref["version"]) != (SCHEMA, SEMANTICS, FORMAT_VERSION):
        raise Bypass("incompatible")
    if (
        ref["hour"] != hour
        or ref["cache"] != str(cache)
        or not re.fullmatch(name + "-[0-9a-f]{32}", ref["generation"])
    ):
        raise Bypass("damaged")
    try:
        # Exactly the bytes this program writes, so no repeated name either.
        shaped = raw == sealed(ref) and well_formed(hour, ref)
    except (TypeError, OverflowError) as exc:
        raise Bypass("damaged") from exc
    # A partial index covers only a prefix. Never accept one kind for the other.
    if not shaped or (kind is not None and ref.get("kind", "final") != kind):
        raise Bypass("damaged")
    return ref


@contextmanager
def verified(root, cache, hour, key, check):
    check()
    if not closed(hour):
        raise Bypass("active")
    ref = publication(cache, hour)
    path, source = key
    if len(source) > 4:
        raise Bypass("repair_pending")
    resolved = root.resolve()
    if (ref["root"], ref["path"], ref["source"]) != (
        str(resolved),
        str(resolved / path.relative_to(root)),
        list(source),
    ):
        raise Bypass("stale")
    file = cache / (ref["generation"] + ".pwi")
    length = regular(file)
    if length != ref["length"]:
        raise Bypass("damaged")
    with path.open("rb") as raw, file.open("rb") as artifact:
        same_handle(raw, source)
        if digest(raw, check) != ref["sha256"]:
            raise Bypass("stale")
        if digest(artifact, check) != ref["digest"]:
            raise Bypass("damaged")
        artifact.seek(ref["directory"])
        directory = artifact.read(MAX_DIRECTORY)
        if hashlib.sha256(directory).hexdigest() != ref["directory_digest"]:
            raise Bypass("damaged")
        data = json.loads(directory)
        if data["source"] != [source[0], ref["sha256"]]:
            raise Bypass("damaged")
        check()
        yield raw, artifact, data, ref["digest"]
        check()
        same_handle(raw, source)
        if identity(root, hour) != key:
            raise Bypass("stale")


def inspect(cache):
    cache = folder(cache)
    files = inventory(cache)
    hours = {}
    partial = {}
    for path in sorted(files):
        match = NAME.fullmatch(path.name)
        if match and match[2] == ".ref":
            try:
                ref = publication(cache, parse(match[1]))
                hours[match[1]] = dict(generation=ref["generation"], bytes=ref["length"])
            except DECODE_ERRORS as exc:
                raise ValueError(f"invalid publication for {match[1]}: {exc}") from exc
        elif match and match[2] == ".part":
            # Rewritten while the hour grows. A damaged one is only unused.
            try:
                ref = publication(cache, parse(match[1]), kind=PARTIAL)
                partial[match[1]] = dict(
                    generation=ref["generation"], bytes=ref["length"], rows=ref["rows"]
                )
            except DECODE_ERRORS:
                partial[match[1]] = dict(generation=None)
    report = dict(hours=hours, bytes=sum(files.values()), limit=LIMIT)
    if partial:
        report["partial"] = partial
    return report


def verify(root, cache, *, progress=None):
    root = Path(root).resolve(strict=True)
    cache = folder(cache, root)
    result = inspect(cache)
    # A growing prefix is proved per lookup. Only final generations are
    # covered by the explicit closed-hour verification report.
    result.pop("partial", None)
    if not result["hours"]:
        raise ValueError("no published hours")
    for text in result["hours"]:
        if progress:
            progress(text)
        hour = parse(text)
        try:
            with verified(root, cache, hour, identity(root, hour), lambda: None):
                pass
        except DECODE_ERRORS as exc:
            raise ValueError(f"verification failed for {text}: {exc}") from exc
    return result


def remove(cache, hours=None):
    cache = folder(cache)
    chosen = {label(parse(h)) for h in hours} if hours else None
    count = 0
    with writer(cache):
        files = inventory(cache)
        for hour, owned in owned_hours(cache, files, orphans=True):
            if chosen and label(hour) not in chosen:
                continue
            for path in sorted(owned, key=lambda p: p.suffix == ".pwi"):
                regular(path)
                if stamp(path) != owned[path]:
                    raise Bypass("cache changed during removal")
                path.unlink()
                count += 1
    return dict(removed=count)
