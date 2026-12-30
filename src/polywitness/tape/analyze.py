"""Single-pass offline quality report. Durations use receive time in milliseconds."""

import json
import os
import tempfile
import time
from collections import Counter, defaultdict, deque
from contextlib import suppress
from pathlib import Path

from .book import Book, apply_event, number
from .recorder import (
    DECODE_ERRORS,
    FORMAT_MESSAGE,
    Continuity,
    InvalidRecording,
    decode_reason,
    encode,
    read,
    segments,
    stamp,
    transient_read,
)
from .repair import PENDING, with_pending


def atomic(path, content, *, prefix=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content if isinstance(content, bytes) else content.encode("utf8")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            "wb", dir=path.parent, delete=False, prefix=prefix
        ) as f:
            tmp = Path(f.name)
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        if tmp is not None:
            with suppress(OSError):
                tmp.unlink(missing_ok=True)
        raise


def ratio(n, d):
    return n / d if d else None


class BudgetSpent(Exception):
    """Not a TimeoutError, which a slow drive can raise too."""


def check_budget(start, budget):
    if time.process_time() - start >= budget:
        raise BudgetSpent


def stop_reason(exc, path, saved):
    """Name what stopped the read. A healthy recording can move or grow meanwhile."""
    reason = decode_reason(exc)
    if reason != "invalid_recording":
        return reason
    if saved is not None and not transient_read(exc):
        # Only an hour that stayed the same can be called damaged.
        try:
            same = with_pending(path, stamp(path)) == saved
            return reason if same else "recording_changed"
        except DECODE_ERRORS as later:
            exc = later
    if isinstance(exc, FileNotFoundError):
        return "recording_changed"
    return "unreadable_file" if transient_read(exc) else reason


def analyze(root, budget=60, *, _progress=None):
    start = time.process_time()
    online = {}
    gaps = {}
    uptime = Counter()
    durations = Counter()
    codes = Counter()
    bba = Counter()
    states = Counter()
    kinds = Counter()
    books = {}
    pending = defaultdict(deque)
    pairs = deque(maxlen=4096)
    hashed = set()
    stats = Counter()
    first = last = None
    reason = None
    continuity = Continuity()
    checked = {}
    path = saved = None

    def settle(end):
        for slot, since in list(online.items()):
            if since <= end:
                uptime[slot] += end - since
                del online[slot]
        for cause, since in gaps.values():
            durations[cause] += end - since
        gaps.clear()

    try:
        sources = segments(root)
        repair_pending = False
        for path in sources:
            # Preserve the decoder's first-damage diagnosis. Before moving
            # to another hour, even an empty one, honor the CPU budget.
            if checked:
                check_budget(start, budget)
            saved = None
            saved = checked[path] = with_pending(path, stamp(path))
            if len(saved) > 4:
                repair_pending = True
            for row in read(path):
                check_budget(start, budget)
                t = row["t"]
                kind = row["type"]
                if first is None:
                    first = t
                since = continuity.observe(row)
                # A writer loss invalidates session comparisons, but it
                # doesn't close connections still counted toward uptime.
                if kind == "start" and online:
                    since = last
                if since is not None:
                    settle(since)
                    durations["recording_gap"] += t - since
                    reason = "recording_gap"
                    pairs.clear()
                    pending.clear()
                last = continuity.latest
                kinds[kind] += 1
                stats["bytes"] += len(encode(row))
                slot = str(row.get("slot"))
                if kind == "online":
                    if slot in gaps:
                        cause, since = gaps.pop(slot)
                        durations[cause] += t - since
                    online[slot] = t
                elif kind == "gap":
                    if row["reason"] == "write_error" and reason is None:
                        reason = "write_error"
                    if "slot" in row and row["reason"] != "reader_overflow":
                        codes[str(row["close_code"])] += 1
                        since = row["start"]
                        uptime[slot] += max(0, since - online.pop(slot, since))
                        gaps[slot] = (row["reason"], since)
                    else:
                        durations[row["reason"]] += t - row["start"]
                elif kind in ("checkpoint", "event"):
                    asset = row["asset"]
                    if kind == "checkpoint":
                        states[row["state"]] += 1
                        books[asset] = Book.restore(row["book"])
                    elif asset in books:
                        event = row["event"]
                        book = books[asset]
                        if row.get("bba"):
                            bba[row["bba"]] += 1
                        if event["kind"] == "last_trade_price":
                            pending[asset].append(t)
                            stats["prints"] += 1
                            digest = event.get("transaction_hash") or event.get("hash")
                            if digest and isinstance(digest, str):
                                stats["hashed"] += 1
                                stats["duplicate_hash"] += int(digest in hashed)
                                hashed.add(digest)
                            market = event.get("market")
                            size = event.get("size")
                            try:
                                price = number(event.get("price"), 1)
                            except TypeError, ValueError, OverflowError:
                                # The recorder keeps a print it cannot read, but
                                # never calls the book healthy after it.
                                if row["state"] in ("ok", "pending"):
                                    raise InvalidRecording() from None
                            else:
                                pair = next(
                                    (
                                        p
                                        for p in reversed(pairs)
                                        if market
                                        and market == p[0]
                                        and asset != p[1]
                                        and t - p[2] <= 1000
                                        and abs(p[3] + price - 1) < 1e-9
                                        and size == p[4]
                                    ),
                                    None,
                                )
                                if pair:
                                    stats["pairs"] += 1
                                    pairs.remove(pair)
                                else:
                                    pairs.append((market, asset, t, price, size))
                        if event["kind"] == "book":
                            while pending[asset]:
                                stats["lag_total_ms"] += t - pending[asset].popleft()
                                stats["lag_count"] += 1
                            prior = (book.bids, book.asks) if book.dirty else None
                            apply_event(book, event, t)
                            if prior:
                                stats["dirty_checked"] += 1
                                stats["same_depth"] += int(prior == (book.bids, book.asks))
                        else:
                            apply_event(book, event, t)
                    b = books.get(asset)
                    if (
                        row["state"] == "ok"
                        and b
                        and b.bids
                        and b.asks
                        and max(b.bids) >= min(b.asks)
                    ):
                        stats["crossed_served"] += 1
        if checked:
            check_budget(start, budget)
        if sources != segments(root):
            raise InvalidRecording(reason="recording_changed")
        for path, saved in checked.items():
            check_budget(start, budget)
            if with_pending(path, stamp(path)) != saved:
                raise InvalidRecording(reason="recording_changed")
        if (
            repair_pending
            or next(Path(root).glob(f"????/??/??/??/{PENDING}"), None) is not None
        ):
            reason = reason or "write_error"
        if checked:
            check_budget(start, budget)
        if _progress is not None:
            _progress.append(True)
    except BudgetSpent:
        reason = "cpu_budget"
    except DECODE_ERRORS as exc:
        reason = stop_reason(exc, path, saved)
        if reason == "format_version":
            return dict(status="incomplete", reason=reason, message=FORMAT_MESSAGE)
    if first is None and not reason:
        reason = "no_data"
    end = last or 0
    settle(end)
    return dict(
        status="incomplete" if reason else "complete",
        reason=reason,
        first_ms=first,
        last_ms=last,
        uptime_ms=dict(uptime),
        gap_ms=dict(durations),
        close_codes=dict(codes),
        closes_1013_per_connection_hour=ratio(codes["1013"] * 3600000, sum(uptime.values())),
        bba=dict(bba),
        checkpoint_rows=dict(states),
        completeness={k: ratio(v, states.total()) for k, v in states.items()},
        crossed_served=stats["crossed_served"],
        print_to_book_mean_ms=ratio(stats["lag_total_ms"], stats["lag_count"]),
        false_dirty_share=ratio(stats["same_depth"], stats["dirty_checked"]),
        mirrored_share=ratio(2 * stats["pairs"], stats["prints"]),
        hash_presence=ratio(stats["hashed"], stats["prints"]),
        duplicate_hashes=stats["duplicate_hash"],
        rows=dict(kinds),
        bytes=stats["bytes"],
        assets=len(books),
        events_per_s=ratio(1000 * kinds["event"], end - (first or 0)),
    )


def report(root, out, budget=60):
    result, _ = report_with_path(root, out, budget)
    return result


def within_recording(root, out):
    try:
        recording = Path(root).stat()
    except FileNotFoundError:
        # The folder was moved during the analysis, so nothing rules out a match.
        return True
    for directory in (out, *out.parents):
        try:
            if os.path.samestat(recording, directory.stat()):
                return True
        except FileNotFoundError, NotADirectoryError:
            continue
    return False


def report_with_path(root, out, budget=60):
    """Return the analysis result and the JSON path if reports were written."""
    completed = []
    result = analyze(root, budget, _progress=completed)
    out = destination = Path(out)
    reason = result["reason"]
    # Damage and an unsupported version are findings about the recording. Without
    # one of those or any rows, a report could only replace a useful one.
    if reason not in ("format_version", "invalid_recording") and result["first_ms"] is None:
        result["message"] = (
            f"No recorded rows found in {root}. No report was written."
            if reason == "no_data"
            else f"No rows of {root} were analyzed: {reason}. No report was written."
        )
        return result, None
    if reason in ("format_version", "cpu_budget") or not completed:
        destination = out.resolve()
        if within_recording(root, destination):
            if reason == "cpu_budget":
                result["message"] = (
                    "CPU budget exhausted before all recording versions could be checked. "
                    "Files are unchanged. Choose --out outside the recording folder."
                )
            else:
                result["message"] = (
                    result.get(
                        "message", "Analysis stopped before reading the whole recording."
                    )
                    + " Choose --out outside the recording folder."
                )
            return result, None
        # The original path may traverse a directory that does not exist.
        if ".." in out.parts:
            out = destination
    lines = ["# Tape validation", "", "| Measure | Value |", "|---|---|"]
    for name, value in sorted(result.items()):
        lines.append(f"| {name} | `{json.dumps(value, sort_keys=True)}` |")
    path = destination / "validation_report.json"
    atomic(path, json.dumps(result, sort_keys=True, indent=2) + "\n")
    atomic(destination / "validation_report.md", "\n".join(lines) + "\n")
    return result, out / path.name
