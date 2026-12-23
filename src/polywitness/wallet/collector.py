"""Page checkpoints include the committed row count to recover an interrupted replacement."""

import hashlib
import json
import math
import re
import shutil
import tempfile
import time
from collections import Counter
from contextlib import suppress
from itertools import groupby
from pathlib import Path
from uuid import uuid4

from ..tape.analyze import atomic
from .client import (
    COMBO_ENDPOINTS,
    ENDPOINTS,
    PAGE_MAX,
    CursorRefused,
    CursorRepeated,
    PaginationError,
)
from .combos import FeedIndex, activity_link, token_id, token_link, transaction
from .lock import exclusive
from .normalize import combo_condition, normalize, normalize_address

HISTORIES = ("activity", "trades")
RECORDS = ("markets", "events")
SNAPSHOT_ORDER = {
    "positions": ("token_id", "last_event_at", False),
    "closed_positions": ("token_id", "last_event_at", False),
    "combo_activity": ("id", "block_number", True),
    "combo_positions": ("combo_position_id", "updated_at_micros", False),
}
SNAPSHOTS = (*RECORDS, *SNAPSHOT_ORDER)
EVENT_LIMIT = 1000
WINDOW_LAG = 300
SNAPSHOT_PAGE_LIMIT = 1000
WALK_VERSION = 5
ATTEMPTS = 3
PAGED = ENDPOINTS + COMBO_ENDPOINTS
FILES = (*PAGED, "events", "markets")
FILE_ERRORS = (OSError, ValueError, RecursionError)
MEASUREMENTS = ("count", "bytes", "sha256")


def identity(row):
    fields = (
        "condition_id",
        "outcome",
        "transaction_hash",
        "timestamp",
        "type",
        "side",
        "price",
        "size",
        "usdc_size",
        "token_id",
        "proxy_wallet",
    )
    return (*map(str, (row.get(field, "") for field in fields)), row.get("is_combo") is True)


def directory(home, address):
    return Path(home) / "wallets" / normalize_address(address)


def file_for(root, name):
    return root / (
        name + (".jsonl" if name in HISTORIES or name.endswith(".pending") else ".json")
    )


def signature(data):
    return dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())


def cursor_digest(cursor):
    return hashlib.blake2b(cursor.encode(), digest_size=12).hexdigest()


def finite_number(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("invalid stored number")
    return number


def decode(data):
    return json.loads(data, parse_float=finite_number, parse_constant=finite_number)


def read(root, name, default=None, digest=None):
    path = file_for(root, name)
    try:
        path.stat()
    except FileNotFoundError:
        return default
    if digest is not None:
        data = path.read_bytes()
        value = decode(data)
        if name in SNAPSHOTS:
            if not isinstance(value, dict if name in RECORDS else list):
                raise ValueError("invalid snapshot")
            items = value.values() if name in RECORDS else value
            if not all(
                isinstance(row, dict) and isinstance(row.get("condition_id", ""), str)
                for row in items
            ):
                raise ValueError("invalid snapshot row")
            digest.update(count=len(value))
        digest.update(signature(data))
        return value
    with path.open(encoding="utf8") as f:
        if path.suffix == ".jsonl":
            return [decode(line) for line in f]
        return decode(f.read())


def save(root, name, data):
    path = file_for(root, name)

    def line(item):
        return json.dumps(item, sort_keys=True, allow_nan=False) + "\n"

    content = "".join(map(line, data)) if path.suffix == ".jsonl" else line(data)
    atomic(path, content)
    if name in SNAPSHOTS:
        return dict(count=len(data), **signature(content.encode()))


def valid_progress(progress, name=None):
    if not {"pages", "count"} <= progress.keys() or type(progress.get("complete")) is not bool:
        return False
    for key in (
        "pages",
        "count",
        "bytes",
        "excluded",
        "boundary_excluded",
        "zero_clock",
        "repeated",
        "end",
        "seek",
    ):
        if key in progress and (type(progress[key]) is not int or progress[key] < 0):
            return False
    if progress.get("boundary_excluded", 0) > progress.get("excluded", 0):
        return False
    if "limit" in progress and (
        type(progress["limit"]) is not int or not 1 <= progress["limit"] <= PAGE_MAX
    ):
        return False
    if type(progress.get("refresh", False)) is not bool:
        return False
    if "compared" in progress and (
        name not in HISTORIES
        or progress["complete"]
        or not progress.get("refresh")
        or not progress.get("end")
        or not progress["pages"]
        or progress.get("cursor") is not None
        or progress.get("reason")
    ):
        return False
    if name in HISTORIES:
        if progress["complete"] or "end" in progress:
            if not progress.get("end") or "excluded" not in progress:
                return False
        if not progress["complete"] and "end" in progress:
            if (
                not {"bytes", "draft_sha256", "limit", "seek", "cursor", "last_ts", "refresh"}
                <= progress.keys()
            ):
                return False
            if not 1 <= progress["seek"] <= progress["end"]:
                return False
            last, cursor = progress["last_ts"], progress["cursor"]
            if last is not None and (
                type(last) is not int or not 1 <= last <= progress["seek"]
            ):
                return False
            if cursor is not None and (
                not isinstance(cursor, str) or not cursor or last is None
            ):
                return False
    if "cursor_digests" in progress:
        digests = progress["cursor_digests"]
        cursor = progress.get("cursor")
        if (
            name not in HISTORIES
            or progress["complete"]
            or "end" not in progress
            or not isinstance(digests, list)
            or len(digests) > progress["pages"]
            or not all(
                isinstance(item, str) and re.fullmatch(r"[0-9a-f]{24}", item)
                for item in digests
            )
            or len(set(digests)) != len(digests)
            or (cursor is not None and cursor_digest(cursor) not in digests)
            or (progress.get("reason") == "cursor_refused" and digests)
        ):
            return False
    for key in ("estimated", "missing"):
        values = progress.get(key, [])
        if not isinstance(values, list) or not all(isinstance(i, str) for i in values):
            return False
    if not isinstance(progress.get("reason", ""), str):
        return False
    if progress["complete"] and any(
        progress.get(k) for k in ("refresh", "reason", "missing", "estimated")
    ):
        return False
    return True


def matches_signature(progress, actual):
    return valid_progress(progress) and actual == {
        key: progress.get(key) for key in MEASUREMENTS
    }


def unchanged(root, name, progress):
    try:
        if name in HISTORIES:
            actual = fingerprint(file_for(root, name))
        else:
            actual = {}
            read(root, name, None, actual)
        return matches_signature(progress, actual)
    except FILE_ERRORS:
        return False


def publish(root, meta):
    # Reopen after both comparisons and all dependent writes. Never
    # replace the measurements with those of a file edited in the meantime.
    for name in FILES:
        progress = meta[name]
        if progress["complete"] and not unchanged(root, name, progress):
            if name in HISTORIES:
                meta[name] = shifted_history()
            else:
                meta[name] = dict(pages=0, count=0, complete=False, reason="generation_changed")
            meta["complete"] = False
    # Readers need a fresh marker on disk even for a partial publication.
    generation = uuid4().hex
    save(root, "meta", dict(meta, generation=generation))
    meta["generation"] = generation if meta["complete"] else None


def groups(rows):
    for timestamp, group in groupby(rows, key=lambda row: row["timestamp"]):
        yield timestamp, Counter(map(identity, group))


def file_rows(path, measurements=None):
    digest = hashlib.sha256()
    size = count = 0
    with path.open("rb") as stream:
        for line in stream:
            if measurements is not None:
                digest.update(line)
                size += len(line)
                count += 1
            row = decode(line)
            if not isinstance(row, dict) or not isinstance(row.get("condition_id", ""), str):
                raise ValueError("invalid history row")
            yield row
    if measurements is not None:
        measurements.update(count=count, bytes=size, sha256=digest.hexdigest())


class HistoryShifted(Exception):
    pass


class UnknownWallet(Exception):
    pass


def belongs(row, address):
    wallet = row.get("proxy_wallet")
    if not isinstance(wallet, str):
        raise UnknownWallet
    try:
        return normalize_address(wallet) == address
    except ValueError as exc:
        raise UnknownWallet from exc


def history_page(page, address, seek, previous, boundary_excluded=0):
    kept = []
    for row in page:
        ts = row.get("timestamp")
        if (
            type(ts) is not int
            or not 1 <= ts <= seek
            or (previous is not None and ts > previous)
        ):
            raise HistoryShifted
        if ts != previous:
            boundary_excluded = 0
        previous = ts
        if belongs(row, address):
            kept.append(normalize(row))
        else:
            boundary_excluded += 1
    return kept, previous, boundary_excluded


def encoded(row):
    return (json.dumps(row, sort_keys=True, allow_nan=False) + "\n").encode()


def reanchor(path, progress):
    # The cursor can cut a second of arbitrary width. Replay that whole second,
    # even if the boundary row itself belonged to a sibling wallet.
    seek = progress["last_ts"]
    digest = hashlib.sha256()
    actual = hashlib.sha256()
    size = count = 0
    cut = False
    try:
        with path.open("r+b") as stream:
            for line in stream:
                actual.update(line)
                if cut:
                    continue
                if decode(line)["timestamp"] <= seek:
                    cut = True
                    continue
                digest.update(line)
                size += len(line)
                count += 1
            if actual.hexdigest() != progress["draft_sha256"]:
                raise HistoryShifted
            stream.truncate(size)
    except (FileNotFoundError, KeyError, TypeError, ValueError, RecursionError) as exc:
        raise HistoryShifted from exc
    progress.update(
        count=count,
        bytes=size,
        draft_sha256=digest.hexdigest(),
        seek=seek,
        cursor=None,
        cursor_digests=[],
        excluded=progress["excluded"] - progress.get("boundary_excluded", 0),
        boundary_excluded=0,
        reason="cursor_refused",
    )
    return digest


def head_check(fetch, path, address, progress):
    width = PAGE_MAX if progress["limit"] != PAGE_MAX else PAGE_MAX - 1
    cursor = previous = None

    def head_rows():
        nonlocal cursor, previous
        newest = None
        seen = set()
        remaining = progress["count"] + progress["excluded"] + width
        while remaining > 0:
            try:
                raw, cursor = fetch(min(width, remaining), cursor, progress["end"])
            except PaginationError as exc:
                raise HistoryShifted from exc
            remaining -= len(raw)
            if cursor in seen:
                raise HistoryShifted
            if cursor is not None:
                seen.add(cursor)
            head, previous, _ = history_page(raw, address, progress["end"], previous)
            if newest is None and head:
                newest = head[0]["timestamp"]
            yield from head
            if cursor is None or (newest is not None and previous < newest):
                return
        raise HistoryShifted

    # Hash the same bytes we parse. Also check the entire decoded draft against
    # what was appended, so an edit below the head cannot acquire a new signature.
    actual = {}
    digest = hashlib.sha256()

    def checked_rows():
        for row in file_rows(path, actual):
            if type(row.get("timestamp")) is not int:
                raise HistoryShifted
            digest.update(encoded(row))
            yield row

    stored = checked_rows()
    observed = groups(stored)
    try:
        for ts, keys in groups(head_rows()):
            timestamp, saved = next(observed, (None, None))
            partial = cursor is not None and ts == previous
            if ts != timestamp or not (keys <= saved if partial else keys == saved):
                raise HistoryShifted
        tail = next(observed, None)
        if tail is not None and (cursor is None or tail[0] > previous):
            raise HistoryShifted
        for _ in stored:
            pass
    finally:
        stored.close()
    if actual["count"] != progress["count"] or digest.hexdigest() != progress["draft_sha256"]:
        raise HistoryShifted
    return actual


def history(root, endpoint, address, fetch, progress, page_size, max_pages, checkpoint):
    if progress["complete"]:
        return
    baseline = file_for(root, endpoint)
    path = file_for(root, endpoint + ".pending") if progress["refresh"] else baseline
    promoted = progress["refresh"] and "end" in progress and not path.exists()
    if promoted:
        path = baseline
    if "compared" in progress:
        try:
            compared = fingerprint(path)
        except (FileNotFoundError, ValueError, RecursionError) as exc:
            raise HistoryShifted from exc
        if compared != progress["compared"]:
            raise HistoryShifted
        finish_history(path, baseline, progress, compared)
        checkpoint()
        return
    if "end" not in progress:
        end = int(time.time()) - WINDOW_LAG
        path.write_bytes(b"")
        progress.update(
            limit=page_size,
            end=end,
            seek=end,
            cursor=None,
            last_ts=None,
            bytes=0,
            draft_sha256=hashlib.sha256().hexdigest(),
            excluded=0,
            boundary_excluded=0,
        )
        checkpoint()
    digest = hashlib.sha256()
    with path.open("rb" if promoted else "r+b") as stream:
        if not promoted:
            stream.truncate(progress["bytes"])
        for line in stream:
            digest.update(line)
    if digest.hexdigest() != progress["draft_sha256"]:
        raise HistoryShifted

    # A saved final page has no cursor. A fresh walk or a re-anchor also
    # starts without one, but still has a page to fetch.
    remaining = max_pages
    refused = None
    seen = dict.fromkeys(progress.get("cursor_digests", ()))
    if progress["cursor"] is not None:
        # Older checkpoints remember only the current cursor.
        seen[cursor_digest(progress["cursor"])] = None
    while (
        not progress["pages"]
        or progress["cursor"] is not None
        or progress.get("reason") == "cursor_refused"
    ):
        if remaining <= 0:
            return
        try:
            raw, cursor = fetch(progress["limit"], progress["cursor"], progress["seek"])
        except CursorRefused:
            boundary = progress["last_ts"]
            if boundary is None:
                raise HistoryShifted
            digest = reanchor(path, progress)
            seen.clear()
            checkpoint()
            if refused == boundary:
                return
            refused = boundary
            continue
        except CursorRepeated as exc:
            raise HistoryShifted from exc
        if cursor is not None:
            position = cursor_digest(cursor)
            if position in seen:
                raise HistoryShifted
            seen[position] = None
        if progress.get("reason") == "cursor_refused" and (
            not raw or raw[0].get("timestamp") != progress["seek"]
        ):
            raise HistoryShifted
        kept, previous, boundary_excluded = history_page(
            raw,
            address,
            progress["seek"],
            progress["last_ts"],
            progress.get("boundary_excluded", 0),
        )
        with path.open("ab") as stream:
            for row in kept:
                line = encoded(row)
                stream.write(line)
                digest.update(line)
            stream.flush()
            size = stream.tell()
        progress.pop("reason", None)
        progress.update(
            pages=progress["pages"] + 1,
            count=progress["count"] + len(kept),
            bytes=size,
            draft_sha256=digest.hexdigest(),
            cursor=cursor,
            cursor_digests=list(seen),
            last_ts=previous,
            excluded=progress["excluded"] + len(raw) - len(kept),
            boundary_excluded=boundary_excluded,
        )
        checkpoint()
        remaining -= 1

    if endpoint == "activity" and not progress["count"] and progress["excluded"]:
        progress["reason"] = "all_rows_excluded"
        checkpoint()
        return
    for attempt in range(2):
        try:
            compared = head_check(fetch, path, address, progress)
            break
        except CursorRefused:
            if attempt:
                if promoted:
                    raise HistoryShifted
                if progress["last_ts"] is None:
                    raise HistoryShifted
                reanchor(path, progress)
                checkpoint()
                return
    if path != baseline:
        # Save the checked bytes before replacing the baseline. The comparison can
        # accept a draft whose JSON lines were rewritten with equivalent whitespace.
        progress["compared"] = compared
        checkpoint()
    finish_history(path, baseline, progress, compared)
    checkpoint()


def finish_history(path, baseline, progress, compared):
    if path != baseline:
        # Install the copy whose bytes match the head check, even if the draft changes again.
        with tempfile.TemporaryDirectory(dir=baseline.parent) as folder:
            checked = Path(folder) / path.name
            try:
                shutil.copyfile(path, checked)
            except FileNotFoundError as exc:
                raise HistoryShifted from exc
            with checked.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest != compared["sha256"]:
                raise HistoryShifted
            checked.replace(baseline)
        path.unlink(missing_ok=True)
    for key in (
        "draft_sha256",
        "refresh",
        "limit",
        "cursor",
        "cursor_digests",
        "last_ts",
        "seek",
        "reason",
        "boundary_excluded",
        "compared",
    ):
        progress.pop(key, None)
    progress.update(compared)
    progress["complete"] = True


def fingerprint(path, rows=None, *, combos=None):
    """Hash the exact bytes used for the audit, including line endings."""
    actual = {}
    found = set()
    for row in file_rows(path, actual):
        if rows is not None:
            rows.append(row)
        if combos is not None and (cid := combo_condition(row)):
            found.add(cid)
    if combos is not None:
        combos.update(found)
    return actual


def local_files(root):
    for name in ("meta", *FILES, "activity.pending", "trades.pending"):
        path = file_for(root, name)
        try:
            path.stat()
        except FileNotFoundError:
            continue
        yield path


def checkpoint_data(root):
    """Return a usable checkpoint, an empty start, or None for damaged storage."""
    try:
        if not any(local_files(root)):
            return {}
        meta = read(root, "meta")
        if not isinstance(meta, dict) or type(meta.get("complete")) is not bool:
            return None
        if (
            meta.get("walk") != WALK_VERSION
            or type(meta["walk"]) is not int
            or not isinstance(meta.get("generation", ""), str)
        ):
            return None
        for name in FILES:
            progress = meta.get(name)
            if not isinstance(progress, dict) or not valid_progress(progress, name):
                return None
            if meta["complete"] and not progress["complete"]:
                return None
            if name in HISTORIES:
                baseline = file_for(root, name)
                pending = file_for(root, name + ".pending")
                path = pending if progress.get("refresh") else baseline
                if path != pending and pending.exists():
                    return None
                if progress.get("refresh"):
                    baseline_actual = fingerprint(baseline)
                    if "compared" in progress:
                        actual = fingerprint(pending) if pending.exists() else baseline_actual
                        if (
                            actual != progress["compared"]
                            or actual["count"] != progress["count"]
                        ):
                            return None
                        continue
                    if "end" in progress and not pending.exists():
                        # An older writer saved no proof of the comparison. Retain
                        # the matching walk and let history recheck only its head.
                        if (
                            not progress["pages"]
                            or progress["cursor"] is not None
                            or progress.get("reason")
                            or baseline_actual
                            != dict(
                                count=progress["count"],
                                bytes=progress["bytes"],
                                sha256=progress["draft_sha256"],
                            )
                        ):
                            return None
                        continue
                if not progress["complete"]:
                    if "end" not in progress:
                        if (
                            progress["pages"]
                            or progress["count"]
                            or (path.exists() and path.stat().st_size)
                        ):
                            return None
                        continue
                    with path.open("rb") as stream:
                        size = progress["bytes"]
                        digest = hashlib.sha256()
                        count = 0
                        while size:
                            line = stream.readline(size)
                            if not line.endswith(b"\n"):
                                return None
                            size -= len(line)
                            digest.update(line)
                            count += 1
                    if (
                        count != progress["count"]
                        or digest.hexdigest() != progress["draft_sha256"]
                    ):
                        return None
                    continue
                actual = fingerprint(path)
            else:
                actual = {}
                read(root, name, None, actual)
                if progress.get("reason") == "generation_changed":
                    return None
                if not progress["complete"] and (name == "markets" or not progress["pages"]):
                    if name != "markets" and progress["count"]:
                        return None
                    continue
            if not matches_signature(progress, actual):
                return None
        return meta
    except FileNotFoundError, ValueError, RecursionError, OverflowError:
        return None


def preserve(root, archive, *, move=False):
    evidence = archive / uuid4().hex
    evidence.mkdir(parents=True)
    for path in local_files(root):
        target = evidence / path.name
        if move:
            path.replace(target)
        else:
            shutil.copyfile(path, target)
    return evidence


def recover(root, address, client, page_size, max_pages):
    """Build independently under the original wallet lock. Keep the old bytes."""
    archive = root / "recovery"
    work = archive / "draft"
    progress = checkpoint_data(work)
    if progress is None:
        preserve(work, archive, move=True)
        progress = {}
    meta = collect_locked(work, address, client, page_size, max_pages, progress)
    if not meta["complete"]:
        return dict(meta, generation=None, reason="recovery_pending")

    evidence = preserve(root, archive)
    # Withdraw the old receipt before the first replacement. If interrupted,
    # readers cannot certify a mix. The next collect can start a fresh draft.
    save(root, "meta", dict(complete=False, reason="recovery_pending"))
    replaced = []
    try:
        for name in FILES:
            file_for(work, name).replace(file_for(root, name))
            replaced.append(name)
        for name in HISTORIES:
            pending = file_for(root, name + ".pending")
            if pending.exists():
                pending.unlink()
        publish(root, meta)
    except OSError:
        for name in replaced:
            old = file_for(evidence, name)
            if old.exists():
                shutil.copyfile(old, file_for(root, name))
        raise
    # Publication has committed. With all data files moved, checkpoint_data
    # will reject a leftover draft receipt on the next repair.
    with suppress(OSError):
        file_for(work, "meta").unlink()
    return meta


def collect(home, address, client, page_size=1000, max_pages=1000):
    root = directory(home, address)
    with exclusive(root):
        try:
            meta = checkpoint_data(root)
            if meta is None:
                return recover(root, address, client, page_size, max_pages)
        except FILE_ERRORS:
            return dict(
                complete=False,
                generation=None,
                reason="recovery_failed",
                **{
                    name: dict(complete=False, count=0, pages=0, reason="recovery_failed")
                    for name in FILES
                },
            )
        return collect_locked(root, address, client, page_size, max_pages, meta)


def shifted_history(refresh=True, reason="history_shifted"):
    return dict(pages=0, complete=False, count=0, refresh=refresh, reason=reason)


def snapshot(root, endpoint, address, client, page_size, meta):
    progress = meta[endpoint]
    progress.update(excluded=0, zero_clock=0, repeated=0)
    cursor = None
    key, clock_field, descending = SNAPSHOT_ORDER[endpoint]
    previous = None
    seen_ids = set()
    cursors = set()
    by_token = {}
    rows = []
    for _ in range(SNAPSHOT_PAGE_LIMIT):
        try:
            continuing = cursor is not None
            page, cursor = client.page(endpoint, address, page_size, cursor)
            if cursor is not None:
                if cursor in cursors:
                    raise CursorRepeated("snapshot cursor cycle")
                cursors.add(cursor)
            if continuing and not page:
                progress["reason"] = "snapshot_shifted"
            for raw in page:
                clock = raw.get(clock_field)
                ordinary = clock_field == "last_event_at"
                if ordinary and clock is None:
                    clock = 0
                if type(clock) is not int or clock < 0:
                    progress["reason"] = "invalid_snapshot_row"
                    break
                if descending:
                    identifier = raw.get(key)
                    combo = raw.get("combo_position_id")
                    if (
                        not isinstance(identifier, str)
                        or not isinstance(combo, str)
                        or not combo.strip()
                    ):
                        progress["reason"] = "invalid_snapshot_row"
                        break
                    prefix, _, suffix = identifier.rpartition("-")
                    if not prefix or not suffix.isdecimal() or len(suffix) > 20:
                        progress["reason"] = "invalid_snapshot_row"
                        break
                    clock = (clock, int(suffix))
                    if identifier in seen_ids:
                        progress["reason"] = "snapshot_shifted"
                        break
                    seen_ids.add(identifier)
                if clock or not ordinary:
                    if previous is not None and (
                        clock > previous if descending else clock < previous
                    ):
                        progress["reason"] = "snapshot_shifted"
                        break
                    previous = clock
                else:
                    progress["zero_clock"] += 1
                if not belongs(raw, address):
                    progress["excluded"] += 1
                    continue
                row = normalize(raw)
                token = row.get(key)
                if not isinstance(token, str) or not token:
                    progress["reason"] = "invalid_snapshot_row"
                    break
                if token in by_token:
                    if not descending and clock <= (by_token[token].get(clock_field) or 0):
                        progress["reason"] = "snapshot_shifted"
                        break
                    del by_token[token]
                    progress["repeated"] += 1
                by_token[token] = row
        except CursorRefused:
            progress["reason"] = "cursor_refused"
        except CursorRepeated:
            progress["reason"] = "snapshot_shifted"
        except UnknownWallet:
            progress["reason"] = "row_wallet_unknown"
        if "reason" in progress:
            save(root, "meta", meta)
            break
        rows = list(by_token.values())
        progress.update(save(root, endpoint, rows))
        progress.update(pages=progress["pages"] + 1, complete=cursor is None)
        save(root, "meta", meta)
        if cursor is None:
            break
    else:
        progress["reason"] = "snapshot_page_limit"
        save(root, "meta", meta)
    return rows


def collect_events(root, slugs, client, meta):
    progress = meta["events"]
    events = {}
    if len(slugs) > EVENT_LIMIT:
        progress["reason"] = "event_limit"
    else:
        for slug in sorted(slugs):
            try:
                event = client.events(slug)
            except ValueError:
                continue
            if event is not None:
                events[slug] = event
        missing = sorted(slugs - events.keys())
        progress.update(pages=len(slugs), missing=missing, complete=not missing)
    progress.update(save(root, "events", events))
    save(root, "meta", meta)


def collect_locked(root, address, client, page_size, max_pages, meta):
    address = normalize_address(address)
    refresh = meta.get("complete", False)
    meta = {name: meta[name] for name in HISTORIES if name in meta}
    meta.update(walk=WALK_VERSION, complete=False)
    for name in FILES:
        meta.setdefault(name, dict(pages=0, complete=False, count=0))
    for name in HISTORIES:
        progress = meta[name]
        if refresh or progress.get("reason") in (
            "history_shifted",
            "all_rows_excluded",
            "row_wallet_unknown",
        ):
            meta[name] = dict(
                pages=0, complete=False, count=0, refresh=refresh or progress["refresh"]
            )
        elif not progress["complete"]:
            progress.setdefault("refresh", False)
    save(root, "meta", meta)

    def checkpoint():
        save(root, "meta", meta)

    candidates = set()
    blank_payouts = set()
    links = set()
    combos = set()
    feeds = {}
    slugs = set()
    for endpoint in PAGED:
        progress = meta[endpoint]
        if endpoint in HISTORIES:

            def fetch(width, cursor, end):
                rows, following = client.page(endpoint, address, width, cursor, end=end)
                if (cursor is not None or following is not None) and not rows:
                    raise HistoryShifted
                return rows, following

            try:
                history(
                    root, endpoint, address, fetch, progress, page_size, max_pages, checkpoint
                )
            except (HistoryShifted, UnknownWallet) as exc:
                initial = not progress["refresh"]
                if initial:
                    save(root, endpoint, [])
                reason = (
                    "row_wallet_unknown"
                    if isinstance(exc, UnknownWallet)
                    else "history_shifted"
                )
                meta[endpoint] = shifted_history(not initial, reason)
                checkpoint()
                file_for(root, endpoint + ".pending").unlink(missing_ok=True)
            # A shifted walk still needs the retained history's saved estimates.
            rows = (
                file_rows(file_for(root, endpoint)) if file_for(root, endpoint).exists() else ()
            )
        else:
            if not all(meta[name]["complete"] for name in HISTORIES):
                break
            rows = snapshot(root, endpoint, address, client, page_size, meta)
            if endpoint in COMBO_ENDPOINTS:
                feeds[endpoint] = rows
                continue
        for row in rows:
            if endpoint == "activity" and str(row.get("type", "")).upper() == "CONVERSION":
                slug = row.get("event_slug")
                if isinstance(slug, str) and slug.strip():
                    slugs.add(slug)
            if endpoint == "activity":
                link = activity_link(row)
            elif endpoint in ("positions", "closed_positions"):
                link = token_link(row)
            else:
                link = None
            if link:
                links.add(link)
            if row.get("condition_id") and (
                endpoint not in HISTORIES or str(row.get("type", "")).upper() != "CONVERSION"
            ):
                if cid := combo_condition(row):
                    combos.add(cid)
                elif not row.get("combo_position_id"):
                    identifier = token_id(row)
                    if not identifier and str(row.get("type", "")).upper() == "REDEEM":
                        blank_payouts.add((row["condition_id"], transaction(row)))
                    else:
                        candidates.add((row["condition_id"], identifier))
    markets = read(root, "markets", {})
    progress = meta["markets"]
    feed = (
        FeedIndex(feeds["combo_activity"], feeds["combo_positions"], links)
        if all(meta[k]["complete"] for k in COMBO_ENDPOINTS)
        else FeedIndex()
    )
    candidates.update((cid, None) for cid, tx in blank_payouts if not feed.ambiguous(cid, tx))
    conditions = {
        cid
        for cid, identifier in candidates
        if identifier not in feed.tokens and not (cid in combos and feed.exclusive(cid))
    }
    if conditions & markets.keys():
        for endpoint in HISTORIES:
            draft = file_for(root, endpoint + ".pending")
            if draft.exists():
                conditions.difference_update(
                    cid for row in file_rows(draft) if (cid := combo_condition(row))
                )
    progress["estimated"] = sorted(conditions & markets.keys())
    if not all(meta[name]["complete"] for name in PAGED):
        publish(root, meta)
        return meta
    collect_events(root, slugs, client, meta)
    progress["refresh"] = True
    save(root, "meta", meta)
    ids = sorted(conditions)
    returned = set()
    for i in range(0, len(ids), 25):
        batch = ids[i : i + 25]
        reply = client.markets(batch)
        current = reply.keys() & set(batch)
        returned.update(current)
        markets.update({key: reply[key] for key in current})
        progress["estimated"] = sorted((conditions - returned) & markets.keys())
        progress.update(pages=progress["pages"] + 1, count=len(returned))
        save(root, "markets", markets)
        save(root, "meta", meta)
    markets = {key: markets[key] for key in ids if key in markets}
    progress.update(save(root, "markets", markets))
    progress["count"] = len(returned)
    missing = conditions - returned
    progress.pop("refresh")
    progress["complete"] = not missing
    progress["missing"] = sorted(missing)
    progress["estimated"] = sorted(missing & markets.keys())
    meta["complete"] = all(meta[k]["complete"] for k in FILES)
    publish(root, meta)
    return meta
