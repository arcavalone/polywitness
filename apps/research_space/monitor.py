"""Small, fixed public read surface. No queued jobs or execution callbacks."""

import json
import re
import time
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from urllib.parse import urlencode

from polywitness.http import parse_retry_after, request_deadline, time_left
from polywitness.wallet.client import DATA

ADDRESS = re.compile(r"0x[0-9a-f]{40}")
SAMPLES = ("Sample A", "Sample B")
PERIODS = (5, 15, 30)
MAX_RULES = 8
FRESH_MS = 15 * 60000
GAP_GRACE = 60000


def publication_gap(minutes):
    # The prior publication can already be FRESH_MS old at the prior poll.
    # A repeated observation still proves that poll completed on time.
    return minutes * 60000 + GAP_GRACE + FRESH_MS


class Limited(Exception):
    def __init__(self, seconds):
        self.seconds = seconds


def unique(items):
    result = dict(items)
    if len(items) != len(result):
        raise ValueError("Duplicate fields.")
    return result


def cents(value):
    if type(value) is Decimal:
        if (
            not value.is_finite()
            or abs(value.as_tuple().exponent) > 32
            or len(value.as_tuple().digits) > 45
        ):
            raise ValueError("Expected a signed USD amount.")
    elif type(value) not in (int, str) or not re.fullmatch(
        r"-?[0-9]{1,13}(?:\.[0-9]{1,32})?", str(value)
    ):
        raise ValueError("Expected a signed USD amount.")
    try:
        n = Decimal(value)
        if not n.is_finite() or n.copy_abs() > 10**12:
            raise ValueError("Amount out of range.")
        return int(n.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) * 100)
    except InvalidOperation as exc:
        raise ValueError("Invalid amount.") from exc


def validate(rules, minutes, demo):
    if (
        type(minutes) is not int
        or minutes not in PERIODS
        or not isinstance(rules, list)
        or not 1 <= len(rules) <= MAX_RULES
    ):
        raise ValueError("Invalid watch list.")
    keys = set()
    for rule in rules:
        if type(rule) is not dict or rule.keys() != {"key", "direction", "threshold"}:
            raise ValueError("Invalid rule.")
        key = rule["key"]
        if (
            type(key) is not str
            or key in keys
            or not (key in SAMPLES if demo else ADDRESS.fullmatch(key))
            or rule["direction"] not in ("above", "below")
            or type(rule["threshold"]) is not int
            or abs(rule["threshold"]) > 10**14
        ):
            raise ValueError("Invalid rule.")
        keys.add(key)


def public_read(client, key):
    if not ADDRESS.fullmatch(key):
        raise ValueError("Invalid proxy address.")
    token = request_deadline.set(time.monotonic() + 8)
    try:
        client.bucket.wait()
        url = DATA + "/user-stats?" + urlencode(dict(user=key))
        reply = client.transport.request(url, timeout=time_left(), limit=500000)
        if reply.status in (403, 429):
            wait = parse_retry_after(reply.headers, reply.body)
            raise Limited(max(300, int(wait or 0) + 1))
        if reply.status != 200 or len(reply.body) > 500000:
            raise ValueError("Unavailable summary.")
        doc = json.loads(
            reply.body.decode("utf-8"), parse_float=Decimal, object_pairs_hook=unique
        )
        stats = doc["data"]
        pnl = stats["all_time_pnl"]
        for record in (stats, pnl):
            for name in ("proxy_wallet", "user_id", "address"):
                if name in record and str(record[name]).lower() != key:
                    raise ValueError("Wallet mismatch.")
        t = pnl["timestamp"]
        if type(t) is str and re.fullmatch("[1-9][0-9]{9,10}", t):
            t = int(t)
        if type(t) is not int or not 10**9 <= t < 10**11:
            raise ValueError("Missing timestamp.")
        return t * 1000, cents(pnl["position_pnl"])
    finally:
        request_deadline.reset(token)


def transition(rule, previous, observation, now, minutes):
    """A missing, stale, contradictory or late result cannot create a crossing."""
    older = previous.get("asOf")
    cutoff = previous.get("through", older)

    def unavailable(why):
        return dict(state=why, checked=now, through=cutoff), None

    if observation is None:
        return unavailable("unavailable")
    stamp, value = observation
    if (
        type(stamp) is not int
        or type(value) is not int
        or abs(value) > 10**14
        or not 0 <= now - stamp <= FRESH_MS
    ):
        return unavailable("stale")
    if cutoff is not None and (
        stamp < cutoff or stamp == cutoff and value != previous.get("value")
    ):
        return unavailable("conflict")
    threshold = rule["threshold"]
    met = value >= threshold if rule["direction"] == "above" else value <= threshold
    current = dict(state="ready", checked=now, asOf=stamp, value=value, met=met)
    period = minutes * 60000 + GAP_GRACE
    if (
        older is None
        or not 0 < stamp - older <= publication_gap(minutes)
        or not 0 < now - previous["checked"] <= period
        or previous["met"]
        or not met
    ):
        return current, None
    return current, dict(
        **rule,
        asOf=stamp,
        value=value,
        previous=previous["value"],
        previousAt=older,
        received=now,
    )
