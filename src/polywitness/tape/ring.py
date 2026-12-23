"""Bounded ordered history. An evicted checkpoint cannot be replaced by a later snapshot."""

import json
from collections import defaultdict, deque

from .book import Book, apply_event
from .recorder import FORMAT_MESSAGE


def unavailable(t, reason):
    result = {"t": t, "state": "unavailable", "reason": reason}
    if reason == "format_version":
        result["message"] = FORMAT_MESSAGE
    return result


class StatusLog:
    def __init__(self):
        self.changes = deque()
        self.outages = deque()

    def note(self, t, state):
        if not self.changes or self.changes[-1][1] != state:
            self.changes.append((t, state))

    def down_since(self, start, end):
        self.outages.append((start, end))

    def stale(self, t):
        return any(a <= t <= b for a, b in reversed(self.outages))

    def prune(self, cut):
        while self.outages and self.outages[0][1] < cut:
            self.outages.popleft()
        while len(self.changes) > 1 and self.changes[1][0] <= cut:
            self.changes.popleft()


class Ring:
    def __init__(self, window, cap):
        self.window = window
        self.cap = cap
        self.bytes = 0
        self.order = deque()
        self.history = defaultdict(deque)
        self.status = defaultdict(StatusLog)

    def add(self, row):
        size = len(json.dumps(row, separators=(",", ":")).encode()) + 1
        self.order.append((row, size))
        self.bytes += size
        self.history[row["asset"]].append(row)
        self.prune(row["t"])

    def prune(self, now):
        while self.order and (
            self.bytes > self.cap or self.order[0][0]["t"] < now - self.window - 10000
        ):
            row, size = self.order.popleft()
            self.bytes -= size
            asset = row["asset"]
            self.history[asset].popleft()
            self.status[asset].prune(now - self.window)
            if not self.history[asset]:
                del self.history[asset]
                del self.status[asset]

    def at(self, asset, t, levels=None):
        rows = self.history.get(asset, ())
        changes = []
        for row in reversed(rows):
            if row["t"] > t:
                continue
            if row["type"] == "checkpoint":
                book = Book.restore(row["book"])
                for item in reversed(changes):
                    apply_event(book, item["event"], item["t"])
                if self.status[asset].stale(t):
                    book.connected = False
                return book.view(t, levels)
            changes.append(row)
        return unavailable(t, "aged_out")
