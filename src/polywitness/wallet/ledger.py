"""A frozen, filterable view of the activity rows behind one audit."""

import csv
import hashlib
import io
import json
import math
from datetime import datetime, timedelta
from sys import intern

from ..http import time_left
from .breakdown import NET_LINES
from .forensics import SEPARATE_CASH
from .normalize import condition
from .report import render

FIELDS = (
    "timestamp",
    "type",
    "side",
    "title",
    "outcome",
    "size",
    "price",
    "usdc_size",
    "transaction_hash",
    "condition_id",
    "token_id",
)
SEARCHED = tuple(
    FIELDS.index(name)
    for name in ("title", "outcome", "transaction_hash", "condition_id", "token_id")
)
COLUMNS = (
    "row",
    "time_utc",
    "timestamp",
    "type",
    "side",
    "market",
    "outcome",
    "shares",
    "price",
    "usdc",
    "transaction_hash",
    "condition_id",
    "token_id",
    "ledger",
    "history_complete",
)
CONDITION = FIELDS.index("condition_id")
LEFT_OUT = "left_out"
LINES = [*NET_LINES, "rewards", "rebates", "fees", *SEPARATE_CASH.values(), LEFT_OUT]
PAGE_ROWS = 200
EPOCH = datetime(1970, 1, 1)
MAX_SEARCH = 200


def timestamp(row):
    value = row.get("timestamp")
    return value if type(value) is int else 0


def newest_first(activity):
    return sorted(activity, key=timestamp, reverse=True)


def plain(value):
    """Damaged files can hold anything. Keep text and finite numbers only."""
    if isinstance(value, str):
        return intern(value)
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        return value
    return None


def utc(seconds):
    try:
        return (EPOCH + timedelta(seconds=seconds)).isoformat(" ")
    except TypeError, OverflowError:
        return ""


def cell(value):
    """Keep a spreadsheet from running text that came from a market or a file as a formula."""
    if value is None:
        return ""
    if isinstance(value, str) and value.lstrip()[:1] in ("=", "+", "-", "@"):
        try:
            float(value)
        except ValueError:
            return "'" + value
    return str(value)


def audited(receipt, activity, trace):
    """Build the ledger for one audit, with the line each row was counted in."""
    newest = newest_first(activity)
    lines = {id(row): line for row, line in zip(activity, trace.counted)}
    complete = receipt.get("coverage", {}).get("activity", {}).get("complete")
    ledger = Ledger(newest, complete, [lines.get(id(row)) for row in newest])
    # The same rows can be audited again with other prices or another fee rate, or be
    # counted differently. The key names this audit.
    ledger.key = hashlib.sha256(ledger.id.encode() + render(receipt).encode()).hexdigest()[:32]
    ledger.receipt = {k: v for k, v in receipt.items() if k != "ledger"}
    return newest, ledger


class Ledger:
    """Rows are numbered from 1 for the newest. The ID covers their content and order."""

    def __init__(self, newest, complete, counted=None):
        """The audit names the line each row was counted in, or None if it was left out."""
        self.complete = bool(complete)
        self.counted = counted
        self.rows = []
        digest = hashlib.sha256(json.dumps([FIELDS, self.complete]).encode())
        actions = {}
        for raw in newest:
            row = tuple(plain(raw.get(name)) for name in FIELDS)
            self.rows.append(row)
            digest.update(json.dumps(row).encode() + b"\n")
            actions[self.action(row)] = None
        self.id = self.key = digest.hexdigest()[:32]
        self.receipt = {}
        self.synthetic = False
        self.recent = None
        self.actions = sorted(filter(None, actions))

    @staticmethod
    def action(row):
        return str(row[2] or row[1] or "")

    def narrow(self, market, line):
        """Keep the rows of one market and of one line of the audited total."""
        if line and self.counted is None:
            raise ValueError("these rows were loaded without an audit")
        if line and line not in LINES:
            raise ValueError(f"unknown line {line!r}, use one of: {', '.join(LINES)}")
        market = condition(market.strip())
        return (
            (i, row)
            for i, row in enumerate(self.rows)
            if (not market or condition(row[CONDITION]) == market)
            and (not line or (self.counted[i] or LEFT_OUT) == line)
        )

    def select(self, action="", search="", market="", line=""):
        """Return the positions of matching rows, newest first."""
        if len(search) > MAX_SEARCH:
            raise ValueError(f"search text is limited to {MAX_SEARCH} characters")
        if self.recent and self.recent[0] == (action, search, market, line):
            return self.recent[1]
        wanted = search.strip().casefold()
        matches = [
            i
            for i, row in self.narrow(market, line)
            if (not action or self.action(row) == action)
            and (
                not wanted
                or any(
                    row[column] is not None and wanted in str(row[column]).casefold()
                    for column in SEARCHED
                )
            )
        ]
        # Paging asks for the same rows again and again.
        self.recent = (action, search, market, line), matches
        return matches

    def page(self, offset=0, action="", search="", market="", line="", limit=PAGE_ROWS):
        if offset < 0:
            raise ValueError("offset must not be negative")
        matches = self.select(action, search, market, line)
        return dict(
            id=self.id,
            total=len(self.rows),
            matched=len(matches),
            offset=offset,
            rows=[
                dict(
                    zip(FIELDS, self.rows[i]),
                    row=i + 1,
                    **({"counted_as": self.counted[i] or LEFT_OUT} if self.counted else {}),
                )
                for i in matches[offset : offset + limit]
            ],
        )

    def csv(self, action="", search="", market="", line=""):
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\r\n")
        writer.writerow(COLUMNS)
        tail = (self.id, "yes" if self.complete else "no")
        matches = self.select(action, search, market, line)
        for written, i in enumerate(matches):
            if written % 4096 == 0:
                time_left()  # An expired request must not keep working.
            row = self.rows[i]
            writer.writerow((i + 1, utc(row[0]), *map(cell, row), *tail))
        # The mark tells spreadsheet programs that the text is UTF-8.
        return len(matches), ("\ufeff" + out.getvalue()).encode("utf8", "replace")
