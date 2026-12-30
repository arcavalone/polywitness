"""Manual local recordings selected at desktop launch, never by a browser path."""

import math
import re
import time
from contextlib import contextmanager
from itertools import islice
from pathlib import Path
from urllib.parse import parse_qsl

from polywitness.http import request_deadline, time_left
from polywitness.tape.client import Recording, listing

BASE = "/api/insights/library"
FIELDS = {
    BASE: set(),
    BASE + "/assets": {"alias"},
    BASE + "/match": {"asset", "t", "delay"},
    BASE + "/book": {"alias", "asset", "t", "delay"},
}
ALIAS = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
ASSET = re.compile(r"[0-9]{1,78}")
MAX_TIME = 8_640_000_000_000_000
MAX_RECORDINGS = 8
MAX_DISPLAY = 500
LEVELS = 10_000


def configure(entries, default):
    if len(entries) + int(default is not None) > MAX_RECORDINGS:
        raise ValueError("Use at most eight recordings including --recording.")
    sources = {"default": default} if default else {}
    names = {"default"}
    paths = {default.root.resolve()} if default else set()
    for item in entries:
        name, _, raw = item.partition("=")
        path = Path(raw)
        if not ALIAS.fullmatch(name) or name.lower() in names:
            raise ValueError(
                "Use a unique library name starting with a letter. 'default' is reserved."
            )
        if (
            not path.is_absolute()
            or raw.startswith(("//", "\\\\"))
            or not path.is_dir()
            or path.is_symlink()
            or path.is_junction()
        ):
            raise ValueError("--library requires NAME=ABS_PATH to a local recording directory.")
        root = path.resolve(strict=True)
        if root in paths:
            raise ValueError("Use a different recording directory for each name.")
        names.add(name.lower())
        paths.add(root)
        sources[name] = Recording(root, index_mode="manual")
    return sources


def parameters(url):
    if url.scheme or url.netloc or url.fragment or len(url.query) > 256:
        raise ValueError
    fields = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True, max_num_fields=4)
    args = dict(fields)
    if len(args) != len(fields) or args.keys() != FIELDS[url.path]:
        raise ValueError
    if "alias" in args and not ALIAS.fullmatch(args["alias"]):
        raise ValueError
    if "asset" in args:
        if not ASSET.fullmatch(args["asset"]):
            raise ValueError
        for key in ("t", "delay"):
            if not re.fullmatch("0|[1-9][0-9]{0,15}", args[key]):
                raise ValueError
            args[key] = int(args[key])
        args["arrival"] = args["t"] + args.pop("delay")
        if args["arrival"] > MAX_TIME:
            raise ValueError
    return args


@contextmanager
def share(remaining):
    """Split the existing dashboard deadline, reserving time to return a partial answer."""
    interval = (time_left(8) - 0.1) / remaining
    if interval <= 0:
        raise TimeoutError
    token = request_deadline.set(time.monotonic() + interval)
    try:
        yield
        time_left()
    finally:
        request_deadline.reset(token)


def health(tape):
    if not tape.root.is_dir() or tape.root.is_symlink() or tape.root.is_junction():
        raise ValueError
    info = tape.get("health")
    first, last = info["first_ms"], info["last_ms"]
    count = info["assets"]
    limited = info["catalogue_truncated"]
    if (
        info["source"] != "recording"
        or type(first) is not int
        or type(last) is not int
        or not 0 <= first <= last <= MAX_TIME
        or type(count) is not int
        or not 0 < count <= 100_000
        or type(limited) is not bool
    ):
        raise ValueError
    return dict(status="ok", first=first, last=last, count=count, limited=limited)


def catalogue(sources):
    rows = []
    for i, (alias, tape) in enumerate(sources.items()):
        try:
            with share(len(sources) - i):
                row = health(tape)
                row["limited"] |= row["count"] > MAX_DISPLAY
        except Exception:
            row = dict(status="unavailable", first=None, last=None, count=0, limited=True)
        rows.append(dict(alias=alias, **row))
    return {"recordings": rows}


def markets(tape, info):
    assets = tape.get("markets")["assets"]
    if not isinstance(assets, dict) or len(assets) != info["count"]:
        raise ValueError
    return assets


def label(value):
    if not isinstance(value, str):
        return ""
    # Never expose file-like metadata, control characters or direction overrides.
    text = value[:100].strip()
    if not text.isprintable() or "\\" in text or re.search(r"(?:^|\s)(?:[A-Za-z]:)?/", text):
        return ""
    return text


def outcomes(tape):
    info = health(tape)
    assets = markets(tape, info)
    info["limited"] |= len(assets) > MAX_DISPLAY
    rows = []
    for asset, meta in islice(assets.items(), MAX_DISPLAY):
        if (
            not isinstance(asset, str)
            or not ASSET.fullmatch(asset)
            or not isinstance(meta, dict)
        ):
            info["limited"] = True
            continue
        title = label(meta.get("title")) or label(meta.get("slug")) or "Market"
        outcome = label(meta.get("outcome")) or asset
        rows.append(dict(id=asset, label=title + " / " + outcome))
    return dict(first=info["first"], last=info["last"], limited=info["limited"], assets=rows)


class NoCoverage(Exception):
    """A confirmed absence, unlike an unreadable or inconsistent recording."""


def validate_depth(rows, bids):
    if not isinstance(rows, list) or len(rows) > LEVELS:
        raise ValueError
    previous = None
    for row in rows:
        if not isinstance(row, (tuple, list)) or len(row) != 2:
            raise ValueError
        price, size = row
        if (
            any(
                type(n) not in (int, float) or not math.isfinite(n) or round(n, 12) != n
                for n in row
            )
            or not 0 <= price <= 1
            or not 0 < size < 1e18
            or (previous is not None and (price >= previous if bids else price <= previous))
        ):
            raise ValueError
        previous = price


def snapshot(tape, asset, t):
    book = tape.get("book_at", dict(asset=asset, t=t, levels=LEVELS))
    if type(book["t"]) is not int or book["t"] != t:
        raise ValueError
    if book["state"] == "unavailable" and book.get("reason") in ("recording_gap", "aged_out"):
        raise NoCoverage
    if book.get("asset") != asset:
        raise ValueError
    if book["state"] in (
        "dirty",
        "stale_conn",
        "resolved",
        "pending",
        "unsynced",
        "unknown_asset",
    ):
        raise NoCoverage
    if book["state"] != "ok" or book.get("reason") is not None or book.get("reasons", []) != []:
        raise ValueError
    bids, asks = book["bids"], book["asks"]
    validate_depth(bids, True)
    validate_depth(asks, False)
    if bids and asks and bids[0][0] >= asks[0][0]:
        raise ValueError
    return dict(asset=asset, t=t, state="ok", bids=bids, asks=asks)


def covered(tape, asset, t, arrival):
    info = health(tape)
    if not info["first"] <= t <= arrival <= info["last"]:
        raise NoCoverage
    # Look up the complete catalogue, independent of the UI's display limit.
    if asset not in markets(tape, info):
        if info["limited"]:
            raise ValueError
        raise NoCoverage
    if arrival != t:
        snapshot(tape, asset, t)
    return snapshot(tape, asset, arrival)


def match(sources, args):
    matches, unavailable = [], []
    verified = {}
    for i, (alias, tape) in enumerate(sources.items()):
        try:
            with share(len(sources) - i):
                before = listing(tape.root)
                try:
                    covered(tape, **args)
                finally:
                    # The core may serve a cached catalogue during refresh.
                    # Never count stale exclusions as proof of uniqueness.
                    if tape.files != before or tape.loading is not None:
                        raise ValueError
                    verified[alias] = before
        except NoCoverage:
            continue
        except Exception:
            unavailable.append(alias)
        else:
            matches.append(alias)
    for alias, before in verified.items():
        if alias in unavailable:
            continue
        try:
            time_left()
            if listing(sources[alias].root) == before:
                continue
        except OSError, TimeoutError:
            pass
        if alias in matches:
            matches.remove(alias)
        unavailable.append(alias)
    if len(matches) > 1:
        status = "ambiguous"
    elif unavailable:
        status = "incomplete"
    else:
        status = "unique" if matches else "none"
    return dict(**args, status=status, matches=matches, unavailable=unavailable)


def reply(app, url, headers):
    if (
        app.demo
        or headers.get_all("X-Polywitness", []) != ["insights"]
        or "X-Wallet" in headers
    ):
        return 403, {"error": "Local recording access denied."}
    try:
        args = parameters(url)
    except ValueError:
        return 400, {"error": "Invalid recording request."}
    sources = app.library
    if url.path == BASE:
        return 200, catalogue(sources)
    if url.path == BASE + "/match":
        return 200, match(sources, args)
    tape = sources.get(args.pop("alias"))
    if tape is None:
        return 404, {"error": "Unknown recording."}
    try:
        with share(1):
            return 200, outcomes(tape) if not args else covered(tape, **args)
    except NoCoverage:
        return 409, {"error": "No clean coverage at both requested times."}
    except Exception:
        # Filesystem and decoder exceptions may contain local paths.
        return 503, {"error": "Recording unavailable."}
