"""Match local recording aliases by exact outcome and receive time, without guessing."""

import re
import threading
from decimal import Decimal

from polywitness.http import request_deadline, time_left
from polywitness.tape.client import Recording, listing
from polywitness.tape.recorder import InvalidRecording
from polywitness.tape.replay import proven

from .catalog import ALIAS, CLOCK, Problem

MAX_RECORDINGS = 8
LEVELS = 10000
NO_BOOK = {"dirty", "unsynced", "stale_conn", "pending", "resolved"}
GAPS = {"recording_gap", "reader_overflow", "write_error", "aged_out"}
UNVERIFIED = {
    "missing_file",
    "invalid_recording",
    "format_version",
    "recorder_busy",
    "recorder_deadline",
    "segment_moved",
    "resolution_unknown",
}


def safe_folder(path):
    return not path.is_symlink() and not path.is_junction() and path.is_dir()


class CoverageError(Problem):
    def __init__(self, reason, message="No reliable book at this time.", *, excluded=False):
        super().__init__(message)
        self.reason = reason
        self.status = "excluded" if excluded else "unknown"


def validate_depth(frame, levels):
    """Reject unusable levels before claiming a recording is eligible for the app."""
    for side in ("bids", "asks"):
        rows = frame.get(side)
        if not isinstance(rows, list) or len(rows) > levels:
            raise CoverageError("invalid_book")
        previous = None
        for pair in rows:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise CoverageError("invalid_book")
            # The core recorder returns numeric price/size pairs. The fill engine
            # accepts at most 12 fractional digits and 18 whole digits.
            for n in pair:
                if type(n) not in (int, float) or not 0 <= n < 10**18:
                    raise CoverageError("invalid_book")
                value = Decimal(str(n))
                if value.is_signed() or value.as_tuple().exponent < -12:
                    raise CoverageError("invalid_book")
            price, size = pair
            if price > 1 or size == 0:
                raise CoverageError("invalid_book")
            if previous is not None and (
                price >= previous if side == "bids" else price <= previous
            ):
                raise CoverageError("invalid_book")
            previous = price
    if frame["bids"] and frame["asks"] and frame["bids"][0][0] >= frame["asks"][0][0]:
        raise CoverageError("invalid_book")


def book_at(tape, asset, t, levels):
    frame = tape.get("book_at", dict(asset=asset, t=t, levels=levels))
    if type(frame.get("t")) is not int or frame["t"] != t or frame.get("asset", asset) != asset:
        raise CoverageError("book_mismatch")
    state = frame.get("state")
    if state == "unavailable":
        reason = frame.get("reason")
        # A journal gap may contain arbitrary text. Only share recognized codes.
        if reason in GAPS:
            raise CoverageError(reason, excluded=True)
        raise CoverageError(reason if reason in UNVERIFIED else "unavailable")
    if frame.get("asset") != asset:
        raise CoverageError("book_mismatch")
    if state in NO_BOOK:
        raise CoverageError(state, excluded=True)
    if state != "ok" or frame.get("reason") is not None or frame.get("reasons", []) != []:
        raise CoverageError("invalid_book")
    validate_depth(frame, levels)
    return {key: frame[key] for key in ("t", "asset", "state", "bids", "asks")}


def metadata(frame):
    return dict(
        asset=frame["asset"],
        t=frame["t"],
        state=frame["state"],
        bid_levels=len(frame["bids"]),
        ask_levels=len(frame["asks"]),
        best_bid=frame["bids"][0][0] if frame["bids"] else None,
        best_ask=frame["asks"][0][0] if frame["asks"] else None,
    )


def check_coverage(tape, health, asset, start, arrival):
    if not health["first_ms"] <= start <= arrival <= health["last_ms"]:
        raise CoverageError(
            "outside_bounds",
            "Trade and arrival must both be within the recording.",
            excluded=True,
        )
    assets = tape.get("markets")["assets"]
    if not isinstance(assets, dict):
        raise CoverageError("invalid_catalogue")
    if asset not in assets:
        raise CoverageError(
            "outcome_absent",
            "This outcome is absent from the recording catalogue.",
            excluded=True,
        )


def appended(before, view, after):
    """Accept only an intact catalogue prefix in the same growing final segment."""
    if not before or view is None or len(before) != len(after) or before[:-1] != after[:-1]:
        return False
    path, mark = before[-1]
    current, (size, _, ino) = after[-1]
    return (
        mark is not None
        and path == current == view.path
        and ino == mark[2] == view.ino
        and mark[0] <= view.boundary <= size
        and size > mark[0]
        and proven(view, request_deadline.get())
    )


class RecordingLibrary:
    def __init__(self, paths, *, implicit_default=False):
        if len(paths) > MAX_RECORDINGS or any(
            not isinstance(alias, str)
            or len(alias) > ALIAS["maxLength"]
            or not re.fullmatch(ALIAS["pattern"], alias)
            for alias in paths
        ):
            raise Problem("Use up to eight recording aliases including default.")
        self.paths = dict(paths)
        self.implicit_default = implicit_default
        self.opened = {}
        self.open_lock = threading.Lock()

    def available(self):
        return sorted(alias for alias, path in self.paths.items() if safe_folder(path))

    def recording(self, alias):
        path = self.paths.get(alias)
        if not path or not safe_folder(path):
            raise CoverageError(
                "recording_unavailable",
                "No such local recording. Check research_status or supply an exact snapshot. Wallet history alone has no historical depth.",
            )
        # Recording shares a scan even after its caller times out. Let it
        # verify the old prefix and extend its catalogue instead of reopening.
        with self.open_lock:
            if alias not in self.opened:
                self.opened[alias] = Recording(path, index_mode="manual")
            tape = self.opened[alias]
        files = listing(path)
        with tape.lock:
            if tape.loading is None and tape.files != files:
                # Ask for a refresh now. Keep the core limit on full rebuilds.
                tape.due = 0
        health = tape.get("health")
        with tape.lock:
            busy, indexed, view = tape.loading is not None, tape.files, tape.view
        if indexed != files:
            # A scan already in flight may have read a later append.
            files = listing(path)
        if busy or (indexed != files and not appended(indexed, view, files)):
            # A full rebuild may return the previous catalogue while it works.
            # A stale exclusion must never turn an overlap into a unique match.
            raise CoverageError(
                "recording_changed", "The recording is refreshing. Retry shortly."
            )
        first, last = health.get("first_ms"), health.get("last_ms")
        if (
            health.get("source") != "recording"
            or type(first) is not int
            or type(last) is not int
            or not 0 <= first <= last <= CLOCK
        ):
            raise CoverageError("invalid_bounds", "The recording has no verified time bounds.")
        return tape, dict(health, recording=alias)

    def _probe(self, row, asset, start, arrival, observed):
        alias = row["recording"]
        time_left()
        tape, health = self.recording(alias)
        with tape.lock:
            # Another call may have finished a refresh since get("health").
            # Pair these file marks only with their own catalogue bounds.
            if (
                tape.loading is not None
                or tape.catalogue is None
                or tape.catalogue.start != health["first_ms"]
                or tape.catalogue.end != health["last_ms"]
            ):
                raise CoverageError("recording_changed")
            observed[alias] = tape.files, tape.view
        row.update(first_ms=health["first_ms"], last_ms=health["last_ms"])
        check_coverage(tape, health, asset, start, arrival)
        if start != arrival:
            row["checked_ms"] = start
            row["start_book"] = metadata(book_at(tape, asset, start, LEVELS))
        row["checked_ms"] = arrival
        frame = book_at(tape, asset, arrival, LEVELS)
        row.update(status="eligible", reason="ok", book=metadata(frame))
        return frame

    def _confirm(self, row, observed):
        """A later lookup can take seconds. Recheck earlier exclusions as well as matches."""
        if row["status"] == "unknown":
            return row
        alias = row["recording"]
        path = self.paths[alias]
        reason = "recording_changed"
        try:
            time_left()
            if row["status"] == "absent":
                try:
                    path.lstat()
                except FileNotFoundError:
                    return None
            elif safe_folder(path) and alias in observed:
                before, view = observed[alias]
                after = listing(path)
                if before == after:
                    return row
                # A historical match can stand as of a verified prefix.
                # An exclusion could become a match, so always recheck it
                # on a fresh request if the journal changed.
                if (
                    row["status"] == "eligible"
                    and row["checked_ms"] < row["last_ms"]
                    and appended(before, view, after)
                ):
                    return dict(row, verified_prefix=True)
        except TimeoutError:
            reason = "recorder_deadline"
        except OSError:
            reason = "recording_unavailable"
        return dict(recording=alias, status="unknown", reason=reason)

    def _match(self, asset, start, delay):
        arrival = start + delay
        rows = []
        observed = {}
        selected = None
        for alias in sorted(self.paths):
            row = dict(recording=alias, status="unknown")
            try:
                # The home/tape convention is optional. An explicitly configured
                # but missing directory, including a default override, is unknown.
                if self.implicit_default and alias == "default" and alias not in self.opened:
                    try:
                        self.paths[alias].lstat()
                    except FileNotFoundError:
                        rows.append(dict(recording=alias, status="absent"))
                        continue
                frame = self._probe(row, asset, start, arrival, observed)
                if selected is None:
                    selected = frame
            except CoverageError as exc:
                row.update(status=exc.status, reason=exc.reason)
            except TimeoutError:
                row["reason"] = "recorder_deadline"
            except InvalidRecording as exc:
                row["reason"] = (
                    "format_version" if exc.reason == "format_version" else "invalid_recording"
                )
            except OSError:
                row["reason"] = "recording_unavailable"
            except ValueError, KeyError, TypeError, AttributeError, OverflowError, RuntimeError:
                row["reason"] = "invalid_recording"
            rows.append(row)
        rows = [confirmed for row in rows if (confirmed := self._confirm(row, observed))]
        eligible = [row for row in rows if row["status"] == "eligible"]
        if len(eligible) > 1:
            selection = "ambiguous"
        elif any(row["status"] == "unknown" for row in rows):
            selection = "incomplete"
        else:
            selection = "unique" if eligible else "none"
        match = eligible[0] if selection == "unique" else None
        report = dict(
            asset=asset,
            timestamp_ms=start,
            delay_ms=delay,
            arrival_ms=arrival,
            selection=selection,
            recording=match["recording"] if match else None,
            recordings=rows,
            note="Only the exact local receive times at trade and arrival are checked. Counts cover up to 10,000 levels per side. A match does not establish a fill.",
        )
        return report, match, selected if match else None

    def find(self, asset, timestamp_ms, delay_ms=0):
        return self._match(asset, timestamp_ms, delay_ms)[0]

    def select(self, asset, start, delay):
        report, match, frame = self._match(asset, start, delay)
        if not match:
            message = {
                "ambiguous": "Multiple recordings match. Choose an explicit recording alias.",
                "incomplete": "Some recordings could not be verified. Check the sources or choose an explicit recording alias.",
                "none": "No such local recording covers this outcome and time with reliable depth.",
            }[report["selection"]]
            raise Problem(message + " Use find_recordings to check coverage.")
        return match, frame
