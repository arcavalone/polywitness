import json
import re
import tempfile
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future
from decimal import Decimal
from importlib.resources import files
from itertools import batched
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from ..demo.generate import recording, wallet
from ..demo.kalshi import DemoKalshi
from ..demo.overview import DemoVenue
from ..demo.sites import DemoHyperliquid, DemoSolana
from ..http import Busy, Full, RemoteError, request_deadline, time_left
from ..kalshi import BadTicker, KalshiClient, Limited
from ..tape.api import ROUTES, Handler, Server, send
from ..tape.client import Client, Recording
from ..tape.recorder import InvalidRecording
from ..wallet import hyperliquid, pumpfun
from ..wallet.breakdown import Trace
from ..wallet.claim import check
from ..wallet.client import CursorRefused, PaginationError, PolymarketClient
from ..wallet.collector import directory, local_files
from ..wallet.files import fingerprint_folder, manifest
from ..wallet.ledger import audited
from ..wallet.normalize import INVALID, normalize_address, numeric
from ..wallet.overview import Pictures, extras, overview, picture, picture_type, rows
from ..wallet.page import page
from ..wallet.report import render
from ..wallet.verify import verified_snapshot
from . import paired, phone_page, saved
from .collect import ROUTES as COLLECT_ROUTES
from .collect import Collections, Refused, loopback, rejection

COMPUTING = {"status": "computing", "message": "Still computing the wallet audit."}
CHART_BUCKETS = 200
LEDGER_ROWS = 500_000
PAGES = {"/": "index.html", "/overview": "overview.html", "/kalshi": "kalshi.html"}
PICTURE = "/api/overview/picture"
# A cold summary requires ten calls at three tokens per second.
DEADLINE = 8
# The only paths a phone may ask for, with the names each one takes.
PHONE_PATHS = {
    "/api/wallet": frozenset(),
    "/api/ledger": frozenset({"id", "offset", "action", "q", "market", "line"}),
    "/api/mode": frozenset(),
    "/api/overview": frozenset({"site"}),
    "/api/overview/extras": frozenset({"site", "part"}),
    "/api/overview/rows": frozenset({"site", "kind", "cursor", "exchange"}),
}
PLAIN_PATH = re.compile(r"(?:/(?!\.)[\w.-]+)+", re.ASCII)


def cash_flow(newest):
    """Sum the saved trades in time order and keep each plot bucket's extrema."""
    points = [(0, 0.0)]
    total = Decimal(0)
    trades = skipped = 0
    width = max(1, (len(newest) + CHART_BUCKETS - 1) // CHART_BUCKETS)
    for batch in batched(reversed(newest), width):
        low = high = None
        for row in batch:
            if str(row.get("type", "")).upper() != "TRADE":
                continue
            try:
                side = row.get("side")
                if side not in ("BUY", "SELL"):
                    raise ValueError("unknown trade side")
                amount = numeric(row.get("usdc_size"), exact=True)
            except INVALID:
                skipped += 1
                continue
            total += -amount if side == "BUY" else amount
            trades += 1
            if low is None or total < low[1]:
                low = (trades, total)
            if high is None or total > high[1]:
                high = (trades, total)
        if low is not None:
            points.extend((i, float(value)) for i, value in sorted({low, high}))
    if points[-1][0] != trades:
        points.append((trades, float(total)))
    return {"points": points, "skipped": skipped}


class Ledgers:
    """Keep recent ledgers so every page and export comes from the audited rows."""

    def __init__(self):
        self.lock = threading.Lock()
        self.saved = OrderedDict()

    def keep(self, ledger):
        with self.lock:
            self.saved.pop(ledger.key, None)
            self.saved[ledger.key] = ledger
            rows = sum(len(item.rows) for item in self.saved.values())
            while len(self.saved) > 8 or (rows > LEDGER_ROWS and len(self.saved) > 1):
                rows -= len(self.saved.popitem(last=False)[1].rows)

    def get(self, key):
        with self.lock:
            if key in self.saved:
                self.saved.move_to_end(key)
            return self.saved.get(key)

    def rows(self, name):
        """Find rows by key, or by the ledger ID that 0.3 returned for them."""
        with self.lock:
            same = [ledger for ledger in self.saved.values() if ledger.id == name]
        return self.get(name) or (same[-1] if same else None)


class WalletAudits:
    """Keep local verification and response encoding independent of request lifetimes."""

    def __init__(self):
        self.lock = threading.Lock()
        self.active = set()
        self.ready = OrderedDict()
        self.collections = None

    def collecting(self, path):
        """Call with the lock held."""
        return self.collections is not None and self.collections.holds(path)

    def start(self, app, root, address, *, limit=2):
        path = directory(root, address)
        with self.lock:
            # Followers poll instead of tying up another request handler.
            if path in self.active or len(self.active) >= limit or self.collecting(path):
                return None
            self.active.add(path)
            cached = self.ready.pop(path, None)
        result = Future()
        fee = app.fee

        def run():
            try:
                answer = self.compute(app, root, address, fee, cached)
            except FileNotFoundError:
                answer = None
            except BaseException as exc:
                with self.lock:
                    self.active.remove(path)
                result.set_exception(exc)
                return
            with self.lock:
                if answer is not None:
                    self.ready[path] = answer
                    if len(self.ready) > 8:
                        self.ready.popitem(last=False)
                self.active.discard(path)
            result.set_result(answer)

        try:
            threading.Thread(target=run, daemon=True).start()
        except BaseException:
            with self.lock:
                self.active.remove(path)
            raise
        return result

    def compute(self, app, root, address, fee, cached):
        path = directory(root, address)
        state = fingerprint_folder(path)
        if state is None or not any(local_files(path)):
            return None
        if (
            cached
            and type(cached[0]) is type(fee)
            and cached[:2] == (fee, state)
            and (cached[3] is None or app.ledgers.get(cached[3]))
        ):
            return cached
        view = app.audit_wallet(root, address, fee)
        payload = render(view, strict=True).encode()
        if (
            state != fingerprint_folder(path)
            or type(fee) is not type(app.fee)
            or fee != app.fee
        ):
            return None
        return fee, state, payload, view.get("ledger", {}).get("key")


def static(name):
    return files("polywitness.web").joinpath("static", name).read_bytes()


def phone_files():
    """Build the phone's page from the desktop one, with every script in its own file."""
    page = static("overview.html").decode()
    head, script, tail = re.split(r"<script>\n|</script>\n", page)
    if page.count("<script") != 1 or head.count("</head>") != 1:
        raise ValueError("overview.html must have one inline script")
    markup, audit = phone_page.build(static("index.html").decode(), static("saved.js").decode())
    head = head.replace(
        "</head>",
        '<template id="savedPage">'
        + markup
        + '</template>\n<link rel="stylesheet" href="/phone.css">\n</head>',
    )
    # phone.js comes first, so the page finds its way of asking ready.
    names = ("/phone.js", "/overview.js", "/audit.js")
    scripts = "".join(f'<script src="{name}"></script>\n' for name in names)
    code = "text/javascript; charset=utf-8"
    return {
        "/": ((head + scripts + tail).encode(), "text/html; charset=utf-8"),
        "/overview.js": (("(() => {\n" + script + "\n})();").encode(), code),
        "/audit.js": (audit.encode(), code),
        "/phone.js": (static("paired.js") + b"\n" + static("phone.js"), code),
        "/phone.css": (static("phone.css"), "text/css; charset=utf-8"),
        "/icon.png": (static("icon.png"), "image/png"),
    }


class Dashboard:
    def __init__(self, root, demo_dir, tape=None, demo=False, fee=None):
        self.root = root
        self.tape = tape
        self.demo = demo
        self.fee = fee
        self.demo_dir = Path(demo_dir)
        self.sample = Recording(recording(self.demo_dir))
        self.example = wallet(self.demo_dir)
        self.client = PolymarketClient()
        self.venue = DemoVenue()
        self.kalshi = KalshiClient(), DemoKalshi()
        self.pictures = Pictures()
        # The other sites: how to read one, its client and its made-up wallet.
        self.sites = dict(
            hyperliquid=(hyperliquid, hyperliquid.HyperliquidClient(), DemoHyperliquid()),
            pumpfun=(pumpfun, pumpfun.SolanaClient(), DemoSolana()),
        )
        self.audits = WalletAudits()
        self.paired = paired.Window()
        self.ledgers = Ledgers()
        # Each admitted request owns its permit through completion or expiry.
        self.workers = threading.BoundedSemaphore(8)
        # A custom transport may still be unwinding
        # after the response deadline. Never start a ninth dispatch thread.
        self.running = threading.BoundedSemaphore(8)

    def allow_collection(self, page_size, max_pages, transport=None):
        self.audits.collections = Collections(
            self.root, self.audits, page_size, max_pages, transport
        )
        return self.audits.collections

    def source(self, address, example):
        if example or self.demo:
            return self.demo_dir, self.example
        return self.root, normalize_address(address)

    def summary(self, address):
        return {
            "summary": self.client.summary(address),
            "hint": "Position PnL excludes rewards, rebates and yield. "
            "Run polywitness wallet collect to enable local reconciliation.",
        }

    def wallet(self, address, example):
        root, address = self.source(address, example)
        path = directory(root, address)
        if not any(local_files(path)):
            return self.summary(address)
        return self.audit_wallet(root, address, self.fee)

    def audit_wallet(self, root, address, fee):
        trace = Trace()
        receipt, activity = verified_snapshot(root, address, default_fee_rate=fee, trace=trace)
        newest, ledger = audited(receipt, activity, trace)
        ledger.synthetic = self.demo or root == self.demo_dir
        self.ledgers.keep(ledger)
        return {
            "audit": receipt,
            "ledger": {
                "id": ledger.id,
                "key": ledger.key,
                "actions": ledger.actions,
                "complete": ledger.complete,
            },
            "activity": ledger.page()["rows"],
            "activity_count": len(newest),
            "cash_flow": cash_flow(newest),
        }

    def phone_url(self, path, params, wallet):
        """Return the address a phone may ask for, or None for a request it may not make."""
        if not (isinstance(params, dict) and isinstance(wallet, str)):
            return None
        if not wallet.isascii() or len(wallet) > 64 or not params.keys() <= PHONE_PATHS[path]:
            return None
        if not all(isinstance(value, str) and len(value) <= 2048 for value in params.values()):
            return None
        if params.get("site", "polymarket") not in ("polymarket", *self.sites):
            return None
        try:
            return urlsplit(path + "?" + urlencode(params))
        except UnicodeEncodeError:
            return None

    def reply(self, path, params, wallet, deadline):
        """Answer the paired phone as Page answers the desktop. Return a status, bytes and type."""
        kind = "application/json"
        try:
            if not isinstance(path, str) or path not in PHONE_PATHS:
                return 404, b"{}", kind
            url = self.phone_url(path, params, wallet)
            if url is None:
                return 400, b'{"error": "Invalid request.", "reason": "bad_request"}', kind
            lookup = Lookup()
            lookup.wallet = wallet
            lookup.expires = min(time.monotonic() + DEADLINE, deadline)
            if path in ("/api/wallet", "/api/ledger"):
                return saved.reply(self, lookup, url)
            status, data, *_ = lookup.run(self, url)
            if path == "/api/mode" and status == 200 and self.paired.paths():
                data.pop("collect", None)
                data["paired"] = self.paired.mode()
            if time.monotonic() >= lookup.expires:
                status, data = lookup.late()
            if not isinstance(data, bytes):
                data = json.dumps(data, allow_nan=False).encode()
            return status, data, kind
        except Exception:
            message = b'{"error": "The computer could not answer this.", "reason": "failed"}'
            return 500, message, kind


def plain_path(path):
    """Refuse a manifest path that could not go into the page as it is."""
    if not (isinstance(path, str) and PLAIN_PATH.fullmatch(path)):
        raise ValueError("the manifest must be a plain path on this server")


class Lookup:
    """One question to a dashboard: its wallet, its deadline and what a late reply says."""

    deadline_error = "busy"
    wallet = ""

    def late(self):
        return 503, {"error": self.deadline_error, "reason": "deadline"}

    def run(self, app, url):
        """Return the status and the data, or the status, the bytes and their type."""
        path = url.path
        if not app.workers.acquire(blocking=False):
            return 503, {"error": "busy"}
        result = Future()

        def work():
            try:
                request_deadline.set(self.expires)
                time_left()
                status, data = self.dispatch(app, url)
                time_left()
                if isinstance(data, bytes):
                    # The saved page is a download. Never render it on this origin.
                    kind = "text/csv" if path.endswith(".csv") else "text/plain"
                    if path == PICTURE:
                        kind = picture_type(data)
                    result.set_result((status, data, kind))
                    return
                text = (
                    render(data, strict=True)
                    if path == "/api/wallet"
                    else json.dumps(data, allow_nan=False)
                )
                result.set_result((status, text.encode(), "application/json"))
            except Exception as exc:
                result.set_exception(exc)
            finally:
                app.running.release()

        try:
            try:
                if url.path == "/api/mode":
                    mode = dict(demo=app.demo, tape=app.tape is not None)
                    if app.audits.collections is not None:
                        mode["collect"] = True
                    return 200, mode
                if not app.running.acquire(
                    timeout=min(0.05, max(0, self.expires - time.monotonic()))
                ):
                    return 503, {"error": "busy"}
                try:
                    threading.Thread(target=work, daemon=True).start()
                except Exception:
                    app.running.release()
                    raise
                status, *reply = result.result(timeout=max(0, self.expires - time.monotonic()))
            finally:
                # Only this request can reply. A late worker can finish privately.
                app.workers.release()
        except TimeoutError:
            return self.late()
        except InvalidRecording as exc:
            if exc.reason == "format_version":
                return 502, {"error": str(exc), "reason": exc.reason}
            return 502, {"error": str(exc)}
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            return 400, {"error": str(exc)}
        except (OSError, RuntimeError) as exc:
            return 502, {"error": str(exc)}
        return status, *reply

    def dispatch(self, app, url):
        markets = url.path in ("/api/kalshi/markets", "/api/kalshi/market")
        try:
            fields = parse_qs(url.query, keep_blank_values=markets, max_num_fields=16)
        except ValueError:
            if not markets:
                raise
            return 400, {"error": "invalid parameters"}
        if markets and any(len(values) > 1 for values in fields.values()):
            return 400, {"error": "invalid parameters"}
        params = {k: v[0] for k, v in fields.items()}
        example = params.pop("demo", None) == "1"
        if url.path == "/api/wallet":
            root, address = app.source(self.wallet, example)
            path = directory(root, address)
            if any(local_files(path)):
                return 202, COMPUTING
            data = app.summary(address)
            if any(local_files(path)):
                return 202, COMPUTING
            return 200, data
        if url.path in ("/api/ledger", "/api/ledger.csv", "/api/claim", "/api/result.html"):
            find = app.ledgers.rows if "/ledger" in url.path else app.ledgers.get
            ledger = find(params.get("id"))
            if ledger is None:
                return 410, {
                    "error": "These rows are no longer loaded. Inspect the wallet again.",
                    "reason": "ledger_gone",
                }
            if url.path in ("/api/claim", "/api/result.html"):
                receipt = ledger.receipt
                if "claimed" in params:
                    when = int(params["at"]) if params.get("at") else None
                    claim = check(receipt, params["claimed"], when)
                    receipt = dict(receipt, claim_check=claim)
                    if url.path == "/api/claim":
                        return 200, claim
                elif url.path == "/api/claim":
                    raise ValueError("Enter a claimed amount.")
                document = page(receipt, ledger=ledger.id, synthetic=ledger.synthetic)
                return 200, document.encode()
            chosen = [params.get(name, "") for name in ("action", "q", "market", "line")]
            if url.path.endswith(".csv"):
                return 200, ledger.csv(*chosen)[1]
            return 200, ledger.page(int(params.get("offset", 0)), *chosen)
        if url.path == "/api/overview" or url.path.startswith("/api/overview/"):
            return self.overview(app, url.path, params, example or app.demo)
        if markets:
            return self.kalshi(app, url.path, params, demo=example or app.demo)
        route = url.path.removeprefix("/api/tape/")
        if url.path.startswith("/api/tape/") and route in ROUTES:
            source = app.sample if example or app.demo else app.tape
            if source is None:
                return 503, {"error": "No tape source configured"}
            if isinstance(source, Recording):
                result = source.get(route, params)
            else:
                # The handler may reach its own deadline before the client returns.
                self.deadline_error = "The tape server did not answer in time."

                def answered():
                    self.deadline_error = "busy"

                try:
                    if isinstance(source, Client):
                        result = source.get(route, params, on_response=answered)
                    else:
                        result = source.get(route, params)
                except RemoteError as exc:
                    self.deadline_error = "busy"
                    if exc.status == 503:
                        return 503, {"error": "busy"}
                    raise
                except TimeoutError:
                    raise
                except OSError:
                    return 502, {"error": "The tape server did not answer."}
                self.deadline_error = "busy"
            if isinstance(result, dict) and result.get("reason") == "format_version":
                return 502, {**result, "error": result["message"]}
            return 200, result
        return 404, {}

    def kalshi(self, app, path, params, demo):
        self.deadline_error = "Kalshi took too long to answer. Try again."
        listing = path == "/api/kalshi/markets"
        allowed = {"event", "series", "cursor"} if listing else {"ticker"}
        if params.keys() - allowed or {"event", "series"} <= params.keys():
            return 400, {"error": "invalid parameters"}
        client = app.kalshi[demo]
        try:
            if listing:
                data = client.listing(**params)
                if data is None:
                    return 404, dict(
                        reason="unknown_filter",
                        error="Kalshi refused this filter. "
                        "Check the ticker and whether it is an event or a series.",
                    )
            else:
                data = client.view(params.get("ticker"))
                if data is None:
                    return 404, dict(
                        reason="unknown_ticker",
                        error="Kalshi returned no market for this ticker. "
                        "It may be too new or already archived.",
                    )
        except BadTicker:
            return 400, dict(
                reason="bad_ticker",
                error="A ticker has only letters, digits, dots, hyphens and underscores.",
            )
        except CursorRefused:
            return 409, dict(
                reason="cursor_refused", error="This list cannot be continued. Load it again."
            )
        except Full:
            message = (
                "This dashboard limits its own requests to Kalshi, so the read was not completed. "
                "Wait a few seconds and try again."
            )
        except Limited as exc:
            message = (
                "Kalshi is limiting requests from this computer. "
                f"Try again in {exc.seconds} seconds."
            )
        else:
            return 200, dict(demo=demo, **data)
        return 503, dict(reason="busy", error=message)

    def overview(self, app, path, params, demo):
        if params.get("site", "polymarket") != "polymarket":
            return self.other_site(app, path, params, demo)
        if path == PICTURE:
            data = picture(app.client.transport, app.pictures.find(params.get("t")))
            return (404, {}) if data is None else (200, data)
        self.deadline_error = "Polymarket took too long to answer. Try again."
        client = app.venue if demo else app.client
        address = app.example if demo else self.wallet
        try:
            if path == "/api/overview":
                clock = app.venue.now if demo else time.time
                view = overview(client, address, app.pictures, clock)
                return 200, dict(view, demo=demo)
            if path == "/api/overview/extras":
                return 200, extras(client, address, params.get("part"))
            if path == "/api/overview/rows":
                return 200, rows(client, address, params.get("kind"), params.get("cursor"))
            return 404, {}
        except CursorRefused:
            return 409, {
                "error": "Polymarket can no longer continue this list. Load the wallet again.",
                "reason": "cursor_refused",
            }
        except json.JSONDecodeError, UnicodeDecodeError, PaginationError, RemoteError:
            return 502, {"error": "Polymarket did not send usable data. Try again."}

    def other_site(self, app, path, params, demo):
        if params["site"] not in app.sites:
            return 400, {"error": "unknown site"}
        module, client, sample = app.sites[params["site"]]
        self.deadline_error = f"{module.SITE} took too long to answer. Try again."
        address = self.wallet
        if demo:
            client, address = sample, sample.address
        try:
            if path == "/api/overview":
                return 200, dict(module.overview(client, address), demo=demo)
            if path == "/api/overview/rows":
                chosen = [params.get("kind"), params.get("cursor")]
                if module is hyperliquid:
                    chosen.append(params.get("exchange"))
                return 200, module.rows(client, address, *chosen)
            return 404, {}
        except Full:
            message = f"{module.SITE} was not asked, because this dashboard limits its own requests. Wait a few seconds and try again."
            return 503, {"error": message, "reason": "busy"}
        except Busy:
            message = f"{module.SITE} is busy. Try again in a minute."
            return 503, {"error": message, "reason": "busy"}
        except CursorRefused:
            return 409, {
                "error": "This list is no longer kept. Load the wallet again.",
                "reason": "cursor_refused",
            }


class Page(Lookup, Handler):
    # A desktop shell may subclass this page and name a manifest that it serves itself.
    manifest = None

    @classmethod
    def check(cls):
        if cls.manifest is not None:
            plain_path(cls.manifest)

    def end_headers(self):
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
            + ("; manifest-src 'self'" if self.manifest else ""),
        )
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def local_wallet(self, app, url):
        params = parse_qs(url.query, max_num_fields=16)
        example = params.get("demo", [""])[0] == "1"
        root, address = app.source(self.headers.get("X-Wallet", ""), example)
        path = directory(root, address)
        if not any(local_files(path)):
            return False
        job = app.audits.start(app, root, address)
        if job is not None:
            try:
                answer = job.result(timeout=max(0, self.expires - time.monotonic()))
            except TimeoutError:
                if job.done() and job.exception() is not None:
                    raise
                answer = None
            try:
                if answer is not None:
                    fee, state, payload, _ = answer
                    if (
                        state[0] == manifest(path)
                        and type(fee) is type(app.fee)
                        and fee == app.fee
                        and time.monotonic() < self.expires
                    ):
                        send(self, payload)
                        return True
            except FileNotFoundError:
                pass
        with app.audits.lock:
            collecting = app.audits.collecting(path)
        send(self, dict(COMPUTING, collecting=True) if collecting else COMPUTING, 202)
        return True

    def collection(self, url, posting):
        """Answer from memory, so a busy worker pool cannot hold up a stop."""
        jobs = self.server.api.audits.collections
        if problem := rejection(self.headers, jobs.key, posting):
            return send(self, {"error": problem, "reason": "collect_refused"}, 403)
        address = self.headers.get("X-Wallet")
        try:
            if url.path.endswith("/start"):
                expected = parse_qs(url.query, max_num_fields=16).get("expected", [""])[0]
                jobs.start(normalize_address(address or ""), expected)
            elif url.path.endswith("/stop"):
                jobs.stop()
            send(self, jobs.status(address))
        except Refused as exc:
            send(self, {"error": str(exc), "reason": "collect_conflict"}, 409)
        except ValueError as exc:
            send(self, {"error": str(exc)}, 400)

    def do_POST(self):
        url = urlsplit(self.path)
        if self.server.api.audits.collections is None or url.path not in COLLECT_ROUTES[1:]:
            return self.send_error(501, "Unsupported method")
        self.collection(url, posting=True)

    def do_GET(self):
        app = self.server.api
        url = urlsplit(self.path)
        path = url.path
        if path in PAGES:
            body = static(PAGES[path])
            if self.manifest:
                link = f'<link rel="manifest" href="{self.manifest}">\n</head>'
                body = body.replace(b"</head>", link.encode(), 1)
            return send(self, body, mime="text/html")
        if path == "/icon.png":
            return send(self, static("icon.png"), mime="image/png")
        if path == COLLECT_ROUTES[0] and app.audits.collections is not None:
            return self.collection(url, posting=False)
        self.response_lock = threading.Lock()
        self.responded = False
        self.expires = time.monotonic() + self.server.deadline
        if not path.startswith("/api/kalshi/"):
            self.wallet = self.headers.get("X-Wallet", "")
        if path == "/api/wallet":
            try:
                if self.local_wallet(app, url):
                    return
            except (KeyError, ValueError, TypeError, OverflowError) as exc:
                return self.answer(400, {"error": str(exc)})
            except (OSError, RuntimeError) as exc:
                return self.answer(502, {"error": str(exc)})
        self.answer(*self.run(app, url))


def serve(
    settings, root, tape=None, demo=False, exit_after_ready=False, fee=None, collect=None
):
    if collect is not None:
        if demo:
            raise ValueError("--allow-collect does not work with --demo")
        if not loopback(settings["bind"]):
            raise ValueError("--allow-collect needs a loopback --bind")
    with tempfile.TemporaryDirectory() as tmp:
        app = Dashboard(root, tmp, tape, demo, fee)
        with Server((settings["bind"], settings["port"]), app, handler=Page) as server:
            server.deadline = DEADLINE
            print(
                f"Dashboard ready on {server.server_address[0]}:{server.server_port}",
                flush=True,
            )
            if exit_after_ready:
                from ..http import Urllib

                thread = threading.Thread(target=server.handle_request, daemon=True)
                thread.start()
                response = Urllib().request("http://127.0.0.1:" + str(server.server_port) + "/")
                thread.join(3)
                return int(response.status != 200)
            if collect is None:
                server.serve_forever()
                return 0
            jobs = app.allow_collection(*collect)
            host = server.server_address[0]
            host = f"[{host}]" if ":" in host else host
            print(
                "Collection is allowed from this private link: http://"
                + f"{host}:{server.server_port}/#collect={jobs.key}",
                flush=True,
            )
            try:
                server.serve_forever()
            finally:
                jobs.close()
    return 0
