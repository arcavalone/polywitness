"""Read-only saved views for the paired phone."""

import json
import time
from collections import Counter

from ..wallet.collector import directory, local_files
from ..wallet.files import manifest
from ..wallet.lock import alive

LIMIT = 1 << 20
ERRORS = {
    400: ("bad_request", "Invalid request."),
    409: ("collecting", "This wallet is being collected on the computer."),
    410: ("ledger_gone", "These rows are no longer loaded."),
    413: ("too_large", "This saved result is too large for the phone."),
    502: ("failed", "The computer could not read this saved audit."),
    503: ("deadline", "The computer is busy. Try again."),
}


def error(status):
    reason, message = ERRORS[status]
    return status, json.dumps(dict(reason=reason, error=message)).encode(), "application/json"


def collecting(folder):
    try:
        owner = json.loads((folder / "collect.lock").read_bytes())
    except FileNotFoundError:
        return False
    except ValueError:
        return True
    pid = owner.get("pid") if isinstance(owner, dict) else None
    return type(pid) is int and pid > 0 and alive(pid)


def compact(payload):
    data = json.loads(payload)
    audit = data["audit"]
    audit.pop("ledger", None)
    detail = audit.get("cash_by_market")
    if detail:
        markets = detail["markets"]
        detail["markets_total"] = len(markets)
        titles = Counter(m.get("title") for m in markets)
        detail["markets"] = sorted(markets, key=lambda m: -abs(m["net"]))[:500]
        for market in detail["markets"]:
            if titles[market.get("title")] > 1:
                market["shared_title"] = True
    groups = {}
    for item in audit.get("reasons", []):
        reason = item.get("reason")
        source = item.get("endpoint") or item.get("source") or item.get("field")
        group = groups.setdefault((reason, source), dict(reason=reason, source=source, count=0))
        group["count"] += 1
    audit["reasons"] = list(groups.values())
    return data


def wallet_view(app, wallet, deadline):
    if app.demo and wallet:
        return 400, None
    try:
        root, address = app.source(wallet, False)
    except ValueError:
        return 400, None
    folder = directory(root, address)
    if collecting(folder):
        return 409, None
    if not any(local_files(folder)):
        return 200, {"saved": False}
    pending = (202, {"status": "computing"})
    job = app.audits.start(app, root, address, limit=1)
    if job is None:
        return pending
    try:
        result = job.result(timeout=max(0, deadline - time.monotonic()))
    except TimeoutError:
        if job.done() and job.exception() is not None:
            raise
        return pending
    if collecting(folder):
        return 409, None
    if result is None:
        return pending
    fee, state, payload, _ = result
    if type(fee) is not type(app.fee) or fee != app.fee or state[0] != manifest(folder):
        return pending
    return 200, compact(payload)


def reply(app, lookup, url):
    try:
        if url.path == "/api/wallet":
            status, data = wallet_view(app, lookup.wallet, lookup.expires)
        else:
            if lookup.wallet:
                return error(400)
            from urllib.parse import parse_qs

            key = parse_qs(url.query).get("id", [""])[0]
            ledger = app.ledgers.get(key)
            if ledger is None:
                return error(410)
            root, address = app.source(ledger.receipt["address"], False)
            if collecting(directory(root, address)):
                return error(409)
            status, data, *_ = lookup.run(app, url)
        if status not in (200, 202):
            return error(status if status in ERRORS else 502)
        body = data if isinstance(data, bytes) else json.dumps(data, allow_nan=False).encode()
        if len(body) > LIMIT:
            return error(413)
        if status == 200 and time.monotonic() >= lookup.expires:
            return error(503)
        return status, body, "application/json"
    except Exception:
        return error(502)
