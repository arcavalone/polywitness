"""A frozen, filterable view of the activity rows behind one audit."""

import csv
import hashlib
import io
import json
import math
from datetime import datetime, timedelta
from sys import intern

from ..http import time_left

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


class Ledger:
    """Rows are numbered from 1 for the newest. The ID covers their content and order."""

    def __init__(self, newest, complete):
        self.complete = bool(complete)
        self.rows = []
        digest = hashlib.sha256(json.dumps([FIELDS, self.complete]).encode())
        actions = {}
        for raw in newest:
            row = tuple(plain(raw.get(name)) for name in FIELDS)
            self.rows.append(row)
            digest.update(json.dumps(row).encode() + b"\n")
            actions[self.action(row)] = None
        self.id = digest.hexdigest()[:32]
        self.actions = sorted(filter(None, actions))

    @staticmethod
    def action(row):
        return str(row[2] or row[1] or "")

    def select(self, action="", search=""):
        """Return the positions of matching rows, newest first."""
        if len(search) > MAX_SEARCH:
            raise ValueError(f"search text is limited to {MAX_SEARCH} characters")
        wanted = search.strip().casefold()
        return [
            i
            for i, row in enumerate(self.rows)
            if (not action or self.action(row) == action)
            and (
                not wanted
                or any(
                    row[column] is not None and wanted in str(row[column]).casefold()
                    for column in SEARCHED
                )
            )
        ]

    def page(self, offset=0, action="", search=""):
        if offset < 0:
            raise ValueError("offset must not be negative")
        matches = self.select(action, search)
        return dict(
            id=self.id,
            total=len(self.rows),
            matched=len(matches),
            offset=offset,
            rows=[
                dict(zip(FIELDS, self.rows[i]), row=i + 1)
                for i in matches[offset : offset + PAGE_ROWS]
            ],
        )

    def csv(self, action="", search=""):
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\r\n")
        writer.writerow(COLUMNS)
        tail = (self.id, "yes" if self.complete else "no")
        matches = self.select(action, search)
        for written, i in enumerate(matches):
            if written % 4096 == 0:
                time_left()  # An expired request must not keep working.
            row = self.rows[i]
            writer.writerow((i + 1, utc(row[0]), *map(cell, row), *tail))
        # The mark tells spreadsheet programs that the text is UTF-8.
        return len(matches), ("\ufeff" + out.getvalue()).encode("utf8", "replace")
