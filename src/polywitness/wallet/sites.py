"""What the Hyperliquid and Pump.fun readers share."""

import json
from contextlib import contextmanager

from ..http import Busy, Offline, request_deadline, time_left
from .client import CursorRefused

# The most one reply may hold, well above any list these clients request.
REPLY_BYTES = 16 * 1024 * 1024
# Seconds kept before the deadline to send what is already known.
MARGIN = 0.5


def post(transport, url, body, limit=REPLY_BYTES):
    reply = transport.request(
        url, json.dumps(body).encode(), timeout=time_left(10), limit=limit
    )
    time_left()
    if reply.status == 429:
        raise Busy("too many requests")
    return reply.json()


@contextmanager
def early(margin=MARGIN):
    """End the reads made here a little before the deadline, to still send what is known."""
    expires = request_deadline.get()
    token = request_deadline.set(None if expires is None else expires - margin)
    try:
        yield
    finally:
        request_deadline.reset(token)


def gather(site, reads):
    """Read every part. One that fails is named, and only a full failure is an error."""
    found, errors = {}, {}
    for name, read in reads.items():
        try:
            found[name] = read()
        except TimeoutError, Offline:
            raise
        except Exception:
            found[name] = None
            errors[name] = f"{site} did not return this part."
    if len(errors) == len(reads):
        raise RuntimeError(f"{site} returned no part of this wallet. Try again.")
    return found, errors


@contextmanager
def usable(site):
    """Replace every upstream or decoder error, so its text never reaches a reply."""
    try:
        yield
    except TimeoutError, Offline, CursorRefused:
        raise
    except Exception as exc:
        raise RuntimeError(f"{site} did not send usable data. Try again.") from exc
