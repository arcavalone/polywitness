"""Compile replay evidence from complete hours or their sealed prefixes."""

import hashlib
import re
import sys
import zlib
from array import array
from base64 import b64decode, b64encode
from bisect import bisect_right
from io import BytesIO
from pathlib import Path

from .book import Book, apply_event, serving_state
from .index_blocks import TARGET, build_blocks, read_block
from .recorder import HOUR, Continuity, encode, read

# Inline, bounded evidence. Refuse an unrepresentable hour rather than let
# an arbitrary journal determine the size of the reader's working set.
MIB = 1024**2
MAX_DIRECTORY = 2 * MIB
MAX_ITEMS = 140_000
MAX_EVIDENCE = 32 * 1024
MAX_ROW = 128 * 1024
MAX_LEVELS = 16_384
DECODED = Path("decoded.jsonl")


# One checkpoint: its time and row, the row that last cleared an interruption,
# and whether the asset is still in its initial tracking state.
ANCHOR = 4
MAX_ANCHORS = 65_536


class Bypass(ValueError):
    """An index miss, never a diagnosis of the recording."""


class IndexLimit(ValueError):
    """This prefix already exceeds the format's limits. More rows cannot fix it."""


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        yield from strings(list(value.items()))
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            yield from strings(item)


# The frequent events that can change nothing in a book's metadata but the
# market it names. All other rows have their metadata measured every time.
MARKET_ONLY = frozenset(("price_change", "best_bid_ask", "last_trade_price"))


def pack(rows):
    """Store checkpoints as compressed differences between consecutive rows.

    An hour at full capacity has tens of thousands. Written out as numbers,
    they alone would exceed the directory's limits.
    """
    columns = array("q")
    for column in zip(*rows, strict=True):
        columns.extend(b - a for a, b in zip((0, *column), column))
    if sys.byteorder == "big":
        columns.byteswap()
    return b64encode(zlib.compress(columns.tobytes())).decode()


def unpack(text):
    limit = MAX_ANCHORS * ANCHOR * 8
    decoder = zlib.decompressobj()
    raw = decoder.decompress(b64decode(text, validate=True), limit)
    size = len(raw) // (8 * ANCHOR)
    if not decoder.eof or decoder.unused_data or not size or len(raw) != size * 8 * ANCHOR:
        raise Bypass("damaged")
    values = array("q", raw)
    if sys.byteorder == "big":
        values.byteswap()
    columns = []
    for start in range(0, len(values), size):
        total, column = 0, []
        for step in values[start : start + size]:
            total += step
            column.append(total)
        columns.append(column)
    # The first differences are the first values, so none may be negative.
    # Each checkpoint has its own row, and its reset is never a later one.
    if (
        any(step < 0 for step in values[: 3 * size])
        or not all(values[size + 1 : 2 * size])
        or any(reset > row for row, reset in zip(columns[1], columns[2]))
        or not set(columns[3]) <= {0, 1}
    ):
        raise Bypass("damaged")
    return list(zip(*columns))


class Blocks:
    """Give the journal decoder a single stream, including its opening state.

    A growing hour arrives in many small parts. Extend its last block with
    the next members until it reaches the size a closed hour's blocks have.
    """

    def __init__(self, blocks, directory, offset=0, count=0, digest=None):
        self.blocks = blocks
        self.directory = directory
        self.digest = digest
        self.stream = BytesIO()
        # A later part of a growing file starts at a member boundary.
        self.offset = offset
        self.count = count

    def readline(self, size):
        line = self.stream.readline(size)
        if not line:
            part = next(self.blocks, None)
            if part is None:
                return b""
            descriptor, data = part
            if descriptor[0] != "copy":
                descriptor[1] += self.offset
            if not self.extend(descriptor, data):
                self.directory.append([self.count, None, None, descriptor])
                self.digest = hashlib.sha256(data)
            self.stream = BytesIO(data)
            line = self.stream.readline(size)
        self.count += 1
        self.length = len(line)
        return line

    def extend(self, descriptor, data):
        if not self.directory:
            return False
        last = self.directory[-1][3]
        kind, offset, stored, skip, size, _ = descriptor
        if (
            (last[0], kind) != ("gzip", "gzip")
            or skip
            or last[1] + last[2] != offset
            or last[4] + size > TARGET
        ):
            return False
        self.digest.update(data)
        last[2] += stored
        last[4] += size
        last[5] = self.digest.hexdigest()
        return True


class Compiler:
    """Fold complete parts of an hour, in order, into its replay evidence.

    A closed hour is one part. A growing hour can be continued at a later
    member boundary. After an exception the state is unusable.
    """

    def __init__(self, hour):
        self.hour = hour
        self.decoded = hashlib.sha256()
        self.opening = set()
        # Whether a row has ended the opening evidence, as replay's scans see it.
        self.closed = False
        self.history = Continuity()
        self.books, self.anchors, self.reset, self.initial = {}, {}, {}, {}
        # The last row of each outcome. One that was retired gets no more
        # checkpoints, and nothing after its last row can change its book.
        self.last = {}
        self.gaps, self.breaks, self.starts = [], [], []
        self.loss_bytes = 0
        self.directory = []
        self.block_digest = None
        self.count = 0

    def feed(self, source, compressed, write, offset=0):
        from .replay import closes_opening

        hour = self.hour
        blocks = Blocks(
            build_blocks(source, compressed, write),
            self.directory,
            offset,
            self.count,
            self.block_digest,
        )
        history = self.history
        books, anchors, reset, initial = self.books, self.anchors, self.reset, self.initial
        gaps, breaks, starts = self.gaps, self.breaks, self.starts
        # read() owns version, row and opening validation, even for other assets.
        rows = read(
            DECODED,
            digest=self.decoded,
            raw=blocks,
            opening=None if self.closed else self.opening,
            first_row=self.count == 0,
        )
        for ordinal, row in enumerate(rows, self.count):
            when, kind = row["t"], row["type"]
            last = history.latest
            if when < last or not hour <= when < hour + HOUR:
                raise ValueError("out-of-order or misplaced row")
            if blocks.length > MAX_ROW:
                raise IndexLimit("row too large for indexed replay")
            if not self.closed and closes_opening(row):
                self.closed = True
            entry = blocks.directory[-1]
            if entry[1] is None:
                entry[1] = when
            entry[2] = when
            since = history.observe(row)
            if since is not None:
                breaks.append([ordinal, since])
            if kind == "start":
                starts.append([last, when])
            if kind == "gap":
                # Refuse even a single large fold before retaining its rows.
                self.loss_bytes += len(encode(row))
                if self.loss_bytes > MAX_EVIDENCE:
                    raise IndexLimit("too much loss evidence")
                gaps.append(row)
            if kind not in ("checkpoint", "event"):
                continue
            asset = row["asset"]
            self.last[asset] = ordinal
            described = True
            if kind == "checkpoint":
                book = Book.restore(row["book"])
                if serving_state(book, when) != row["state"]:
                    raise ValueError("checkpoint_state")
                # Even an unsynced checkpoint replaces depth. It need not
                # erase an inferred interruption or an initial tracking state.
                if asset not in books:
                    initial[asset] = history.confirmed < 0
                    reset[asset] = ordinal
                if book.synced:
                    initial[asset] = False
                if book.synced or not history.inferred:
                    reset[asset] = ordinal
                anchors.setdefault(asset, []).append(
                    [when, ordinal, reset[asset], initial[asset]]
                )
                books[asset] = book
            elif asset in books:
                book = books[asset]
                event = row["event"]
                if event["kind"] not in ("up", "retire") and row["session"] != book.session:
                    raise ValueError("session_mismatch")
                if event["kind"] in MARKET_ONLY:
                    market = event.get("market")
                    # Equal numbers can differ in length, as 1 and 1.0 do.
                    described = bool(market) and (
                        not isinstance(market, str) or market != book.meta.get("market")
                    )
                apply_event(book, event, when)
                if event["kind"] == "book":
                    initial[asset] = False
                    reset[asset] = ordinal
            else:
                continue
            # Only the book is retained, however many rows lie between two
            # checkpoints. Metadata names can accumulate in it.
            if described and len(encode(book.meta)) > MAX_ROW:
                raise IndexLimit("replay working set too large")
            if len(book.bids) + len(book.asks) > MAX_LEVELS:
                raise IndexLimit("replay working set too large")
        self.block_digest = blocks.digest
        self.count = blocks.count

    def data(self, source):
        """Name the exact source bytes, so that no other pair can be proved."""
        history = self.history
        if not self.count:
            raise ValueError("empty recording")
        if any(len(rows) > MAX_ANCHORS for rows in self.anchors.values()):
            raise IndexLimit("replay directory too large")
        if len(encode([self.gaps, list(self.opening)])) > MAX_EVIDENCE:
            raise IndexLimit("too much loss evidence")
        # JSON escapes join a split surrogate pair, which would rename an
        # outcome or a session. The recorder itself never stores one.
        names = [list(self.anchors), self.gaps, self.opening, history.sessions, history.slots]
        if any(re.search("[\ud800-\udfff]", text) for text in strings(names)):
            raise IndexLimit("unsupported text")
        data = encode(
            dict(
                blocks=self.directory,
                anchors={asset: pack(rows) for asset, rows in self.anchors.items()},
                last={asset: self.last[asset] for asset in self.anchors},
                gaps=self.gaps,
                opening=list(self.opening),
                breaks=self.breaks,
                starts=self.starts,
                latest=history.latest,
                confirmed=history.confirmed,
                slots=list(history.slots.items()),
                sessions=history.sessions,
                # The complete state at the end, so that a later part or
                # hour can continue from it.
                inferred=history.inferred,
                closed=self.closed,
                rows=self.count,
                source=source,
                decoded_sha256=self.decoded.hexdigest(),
            )
        )
        # A chain of one-element containers has no commas. Count each
        # container as well as the separators before admitting the directory.
        items = sum(data.count(token) for token in (b",", b":", b"[", b"{"))
        if len(data) > MAX_DIRECTORY or items > MAX_ITEMS:
            raise IndexLimit("replay directory too large")
        return data


def compile_hour(source, compressed, write, hour):
    compiler = Compiler(hour)
    compiler.feed(source, compressed, write)
    return compiler.data([source.size, source.digest.hexdigest()])


class Plan:
    """One checkpoint and the complete continuity proof for its hour.

    A seed plan stands for the rows of an hour, or of a complete prefix of a
    growing hour, before later rows that replay reads in the ordinary way.
    It needs no checkpoint: without one the book is still absent there.
    """

    def __init__(self, source, artifact, data, asset, t, check, *, seed=False):
        self.source, self.artifact, self.data = source, artifact, data
        self.asset, self.t, self.check = asset, t, check
        # A seed's prefix ends at this boundary, with this running digest.
        self.tail = None
        self.reading_tail = False
        self.preceded = self.leading_track = self.skipped = False
        packed = data["anchors"]
        anchors = unpack(packed[asset]) if asset in packed else ()
        pos = bisect_right(anchors, t, key=lambda a: a[0])
        if not pos:
            if not seed:
                raise Bypass("no_anchor")
            self.ordinal, self.reset, self.initial = None, None, False
            return
        _, self.ordinal, self.reset, initial = anchors[pos - 1]
        self.initial = bool(initial)
        self.last = data["last"][asset]

    def rows(self):
        if self.ordinal is None:
            return
        directory = self.data["blocks"]
        pos = bisect_right(directory, self.ordinal, key=lambda block: block[0]) - 1
        for first, start, _, descriptor in directory[pos:]:
            if start > self.t or first > self.last:
                break
            self.check()
            raw = read_block(self.source, self.artifact, descriptor, self.check)
            stream = BytesIO(raw)
            del raw
            for ordinal, row in enumerate(read(DECODED, raw=stream), first):
                self.check()
                if row["t"] > self.t:
                    return
                if ordinal < self.ordinal or row.get("asset") != self.asset:
                    continue
                if row["type"] == "event" and row["event"]["kind"] == "book":
                    self.reset, self.initial = ordinal, False
                yield row
            stream.close()

    def leading_rows(self, history):
        """Continue a previous book until later rows cannot interrupt it.

        The compiler checked timestamp order across the indexed prefix. Once
        we have passed t and confirmed continuity through t, neither an
        explicit start nor a session conflict can reach back across t. The
        directory still supplies *all* gaps. The unindexed tail is separate.
        """
        for _, _, _, descriptor in self.data["blocks"]:
            self.check()
            raw = read_block(self.source, self.artifact, descriptor, self.check)
            with BytesIO(raw) as stream:
                del raw
                for row in read(DECODED, raw=stream):
                    self.check()
                    yield row
                    if row["t"] > self.t and history.confirmed >= self.t:
                        self.skipped = True
                        return

    def finish(self, history, book):
        # The suffix at and after the cutoff is evidence, never depth.
        data = self.data
        history.latest, history.confirmed = data["latest"], data["confirmed"]
        history.slots, history.sessions = dict(data["slots"]), data["sessions"]
        history.inferred = data["inferred"]
        if book is None:
            # Only a seed plan has no checkpoint. No row could have
            # interrupted or ended a book that does not exist yet.
            return False, False
        interrupted = any(i > self.reset and since < self.t for i, since in data["breaks"])
        dead = book.connected and any(a < self.t < b for a, b in data["starts"])
        return interrupted, dead
