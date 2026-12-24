import hashlib
import json
import stat
import tempfile
import threading
import time
from collections import OrderedDict
from concurrent.futures import Future
from decimal import Decimal
from importlib.resources import files
from itertools import batched
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..demo.generate import recording, wallet
from ..http import RemoteError, request_deadline, time_left
from ..tape.api import ROUTES, Handler, Server, send
from ..tape.client import Client, Recording
from ..tape.recorder import InvalidRecording
from ..wallet.client import PolymarketClient
from ..wallet.collector import directory, local_files
from ..wallet.ledger import Ledger, newest_first
from ..wallet.normalize import INVALID, normalize_address, numeric
from ..wallet.report import render
from ..wallet.verify import verified_snapshot

COMPUTING = {"status": "computing", "message": "Still computing the wallet audit."}
CHART_BUCKETS = 200
LEDGER_ROWS = 500_000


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


def manifest(folder):
    """Include files created, replaced or removed during verification, even in recovery."""
    entries = []
    pending = [folder]
    while pending:
        for path in sorted(pending.pop().iterdir()):
            info = path.stat(follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode) and not path.is_junction():
                pending.append(path)
            elif stat.S_ISREG(info.st_mode):
                entries.append(
                    (path, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                )
            else:
                raise ValueError("Expected regular wallet files")
    return tuple(entries)


def fingerprint_folder(folder):
    # Windows permits edits that preserve both file size and last-write time.
    before = manifest(folder)
    hashes = []
    for path, *_ in before:
        with path.open("rb") as stream:
            hashes.append(hashlib.file_digest(stream, "sha256").digest())
    if before != manifest(folder):
        return None
    return before, tuple(hashes)


class Ledgers:
    """Keep recent ledgers so every page and export comes from the audited rows."""

    def __init__(self):
        self.lock = threading.Lock()
        self.saved = OrderedDict()

    def keep(self, ledger):
        with self.lock:
            self.saved.pop(ledger.id, None)
            self.saved[ledger.id] = ledger
            rows = sum(len(item.rows) for item in self.saved.values())
            while len(self.saved) > 8 or (rows > LEDGER_ROWS and len(self.saved) > 1):
                rows -= len(self.saved.popitem(last=False)[1].rows)

    def get(self, key):
        with self.lock:
            if key in self.saved:
                self.saved.move_to_end(key)
            return self.saved.get(key)


class WalletAudits:
    """Keep local verification and response encoding independent of request lifetimes."""

    def __init__(self):
        self.lock = threading.Lock()
        self.active = set()
        self.ready = OrderedDict()

    def start(self, app, root, address):
        path = directory(root, address)
        with self.lock:
            # Followers poll instead of tying up another request handler.
            if path in self.active or len(self.active) >= 2:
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
        return fee, state, payload, view.get("ledger", {}).get("id")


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
        self.audits = WalletAudits()
        self.ledgers = Ledgers()
        # Each admitted request owns its permit through completion or expiry.
        self.workers = threading.BoundedSemaphore(8)
        # A custom transport may still be unwinding
        # after the response deadline. Never start a ninth dispatch thread.
        self.running = threading.BoundedSemaphore(8)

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
        receipt, activity = verified_snapshot(root, address, default_fee_rate=fee)
        newest = newest_first(activity)
        coverage = receipt.get("coverage", {}).get("activity", {})
        ledger = Ledger(newest, coverage.get("complete"))
        self.ledgers.keep(ledger)
        return {
            "audit": receipt,
            "ledger": {
                "id": ledger.id,
                "actions": ledger.actions,
                "complete": ledger.complete,
            },
            "activity": ledger.page()["rows"],
            "activity_count": len(newest),
            "cash_flow": cash_flow(newest),
        }


class Page(Handler):
    def end_headers(self):
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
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
        send(self, COMPUTING, 202)
        return True

    def do_GET(self):
        app = self.server.api
        url = urlsplit(self.path)
        path = url.path
        if path == "/":
            return send(
                self,
                files("polywitness.web").joinpath("static", "index.html").read_bytes(),
                mime="text/html",
            )
        if path == "/icon.png":
            return send(
                self,
                files("polywitness.web").joinpath("static", "icon.png").read_bytes(),
                mime="image/png",
            )
        self.response_lock = threading.Lock()
        self.responded = False
        self.expires = time.monotonic() + self.server.deadline
        if path == "/api/wallet":
            try:
                if self.local_wallet(app, url):
                    return
            except (KeyError, ValueError, TypeError, OverflowError) as exc:
                return self.answer(400, {"error": str(exc)})
            except (OSError, RuntimeError) as exc:
                return self.answer(502, {"error": str(exc)})
        if not app.workers.acquire(blocking=False):
            return self.answer(503, {"error": "busy"})
        result = Future()

        def work():
            try:
                request_deadline.set(self.expires)
                time_left()
                status, data = self.dispatch(app, url)
                time_left()
                if isinstance(data, bytes):
                    result.set_result((status, data, "text/csv"))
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
                    return self.answer(200, dict(demo=app.demo, tape=app.tape is not None))
                if not app.running.acquire(timeout=min(0.05, self.server.deadline)):
                    return self.answer(503, {"error": "busy"})
                try:
                    threading.Thread(target=work, daemon=True).start()
                except Exception:
                    app.running.release()
                    raise
                status, *reply = result.result(timeout=max(0, self.expires - time.monotonic()))
            finally:
                # Only this handler can reply. A late worker can finish privately.
                app.workers.release()
        except TimeoutError:
            return self.answer(503, {"error": self.deadline_error, "reason": "deadline"})
        except InvalidRecording as exc:
            if exc.reason == "format_version":
                return self.answer(502, {"error": str(exc), "reason": exc.reason})
            return self.answer(502, {"error": str(exc)})
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            return self.answer(400, {"error": str(exc)})
        except (OSError, RuntimeError) as exc:
            return self.answer(502, {"error": str(exc)})
        self.answer(status, *reply)

    def dispatch(self, app, url):
        params = {k: v[0] for k, v in parse_qs(url.query, max_num_fields=16).items()}
        example = params.pop("demo", None) == "1"
        if url.path == "/api/wallet":
            root, address = app.source(self.headers.get("X-Wallet", ""), example)
            path = directory(root, address)
            if any(local_files(path)):
                return 202, COMPUTING
            data = app.summary(address)
            if any(local_files(path)):
                return 202, COMPUTING
            return 200, data
        if url.path in ("/api/ledger", "/api/ledger.csv"):
            ledger = app.ledgers.get(params.get("id"))
            if ledger is None:
                return 410, {
                    "error": "These rows are no longer loaded. Inspect the wallet again.",
                    "reason": "ledger_gone",
                }
            action, search = params.get("action", ""), params.get("q", "")
            if url.path.endswith(".csv"):
                return 200, ledger.csv(action, search)[1]
            return 200, ledger.page(int(params.get("offset", 0)), action, search)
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


def serve(settings, root, tape=None, demo=False, exit_after_ready=False, fee=None):
    with tempfile.TemporaryDirectory() as tmp:
        app = Dashboard(root, tmp, tape, demo, fee)
        with Server((settings["bind"], settings["port"]), app, handler=Page) as server:
            # A cold summary requires ten calls at three tokens per second.
            server.deadline = 8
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
            server.serve_forever()
    return 0
