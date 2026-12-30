"""Strict, same-origin, opt-in channel for workspace operations only."""

import json
import sqlite3

from polywitness.tape.api import send

from .monitor import unique
from .service import Conflict

PATH = "/api/insights/workspace"
MAX_BODY = 400000


def allowed(headers, port):
    host = "127.0.0.1:" + str(port)
    return all(
        headers.get_all(k, []) == [v]
        for k, v in (
            ("Host", host),
            ("Origin", "http://" + host),
            ("Content-Type", "application/json"),
            ("X-Polywitness", "workspace"),
            ("Sec-Fetch-Site", "same-origin"),
        )
    ) and all(
        not headers.get_all(k, [])
        for k in (
            "Transfer-Encoding",
            "Content-Encoding",
            "Expect",
            "X-Wallet",
            "Authorization",
        )
    )


def handle(page):
    desk = page.server.workspace
    page.close_connection = True
    if desk is None or not allowed(page.headers, page.server.server_port):
        return send(page, {"error": "This workspace is not available."}, 403)
    sizes = page.headers.get_all("Content-Length", [])
    if (
        len(sizes) != 1
        or not sizes[0].isascii()
        or not sizes[0].isdigit()
        or len(sizes[0]) > 6
        or not 1 <= int(sizes[0]) <= MAX_BODY
    ):
        return send(page, {"error": "Check the workspace request size."}, 400)
    try:
        data = page.rfile.read(int(sizes[0]))
        if len(data) != int(sizes[0]):
            raise ValueError
        request = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
        result = desk.apply(request)
    except Conflict:
        return send(
            page, {"error": "State changed. Read the workspace again before continuing."}, 409
        )
    except ValueError, TypeError, RecursionError, OverflowError:
        return send(page, {"error": "Check the workspace request."}, 400)
    except sqlite3.Error, OSError:
        return send(page, {"error": "Workspace storage unavailable."}, 503)
    return send(
        page,
        json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(),
    )
