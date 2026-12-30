"""Fixed public reads for the local Insights client. No caller-supplied destination."""

import json
import re
from urllib.parse import parse_qsl, quote, urlencode

import recording_library

from polywitness.http import time_left
from polywitness.wallet.client import DATA
from polywitness.wallet.normalize import normalize_address

API = "/api/insights/"
PUBLIC = {
    API + name for name in ("leaderboard", "user-stats", "user-pnl", "activity", "markets")
}
MARKETS = "https://gamma-api.polymarket.com/markets?active=true&closed=false&order=volume24hr&ascending=false&limit=50"
ROUTES = PUBLIC | set(recording_library.FIELDS)
LIMIT = 4_000_000
BOARD = ("time_period", "category", "sort_by", "limit")


def request_url(url, wallets):
    if url.path not in PUBLIC or url.scheme or url.netloc or url.fragment:
        raise ValueError
    if len(url.query) > 25_000 or re.search(r"%(?![0-9A-Fa-f]{2})", url.query):
        raise ValueError
    items = parse_qsl(
        url.query,
        keep_blank_values=True,
        strict_parsing=True,
        errors="strict",
        max_num_fields=4,
    )
    args = dict(items)
    if len(args) != len(items):
        raise ValueError

    name = url.path.removeprefix(API)
    if name == "markets":
        if wallets or url.query:
            raise ValueError
        return MARKETS
    if name == "leaderboard":
        if (
            wallets
            or args.keys() != set(BOARD)
            or args["time_period"] not in ("day", "week", "month", "all")
            or args["category"]
            not in ("overall", "sports", "politics", "crypto", "esports", "combos")
            or args["sort_by"] not in ("PNL", "VOLUME")
            or (args["category"] == "combos" and args["sort_by"] == "VOLUME")
            or not re.fullmatch(r"[1-9]|1[0-9]|2[0-5]", args["limit"])
        ):
            raise ValueError
        params = {key: args[key] for key in BOARD}
    else:
        if len(wallets) != 1 or not re.fullmatch(r"0x[0-9a-fA-F]{40}", wallets[0]):
            raise ValueError
        address = normalize_address(wallets[0])
        if name == "activity":
            if args.keys() - {"cursor"}:
                raise ValueError
            params = dict(
                start=1,
                limit=50,
                sort_by="TIMESTAMP",
                sort_direction="DESC",
                exclude_deposits_withdrawals="false",
                user=address,
            )
            if "cursor" in args:
                cursor = args["cursor"]
                if not cursor.strip() or len(cursor) > 2048 or not cursor.isprintable():
                    raise ValueError
                params["cursor"] = cursor
        else:
            if args:
                raise ValueError
            params = dict(user=address)
            if name == "user-pnl":
                params.update(interval="all", fidelity="1d")
    return DATA + "/" + name + "?" + urlencode(params, quote_via=quote)


def invalid_number(_):
    raise ValueError


def public_read(app, url, headers):
    if app.demo or headers.get_all("X-Polywitness", []) != ["insights"]:
        return 403, {"error": "Public reads disabled."}
    try:
        target = request_url(url, headers.get_all("X-Wallet", []))
    except ValueError:
        return 400, {"error": "Invalid Insights request."}

    try:
        # Lookup.run owns the deadline and worker permits. Spend one token
        # on the existing client without entering any retry or redirect path.
        app.client.bucket.wait()
        reply = app.client.transport.request(target, timeout=time_left(), limit=LIMIT)
        if reply.status in (403, 429):
            return reply.status, {"error": "Public access limited."}
        if reply.status != 200 or len(reply.body) > LIMIT:
            raise ValueError
        # Validate the envelope, then forward the untouched decimal tokens.
        data = json.loads(
            reply.body.decode("utf-8"),
            parse_float=str,
            parse_int=str,
            parse_constant=invalid_number,
        )
        if not isinstance(data, list if target == MARKETS else dict):
            raise ValueError
        return 200, reply.body
    except TimeoutError:
        raise
    except OSError, RuntimeError, ValueError:
        return 502, {"error": "Public data unavailable."}
