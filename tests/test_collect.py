"""Collecting a wallet from the dashboard: who may ask, and what a stop leaves behind."""

import contextlib
import hashlib
import http.client
import io
import json
import os
import tempfile
import threading
import time
import unittest
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polywitness.cli import main
from polywitness.http import ReplyTooLarge, Response
from polywitness.tape.api import Server
from polywitness.wallet import collector
from polywitness.wallet.collector import FILES, directory, file_for, read
from polywitness.wallet.lock import exclusive, release
from polywitness.wallet.verify import verify
from polywitness.web import collect
from polywitness.web.collect import Collections, Job, Reader, loopback, outcome, saved_state
from polywitness.web.server import Dashboard, Page, WalletAudits, serve
from tests.wallet.fakev2 import (
    ADDRESS,
    SIBLING,
    Venue,
    buy,
    interrupt,
    market,
    position,
    reward,
)

NOW = 2_000_000_000
CIDS = ["0x" + format(i, "064x") for i in range(1, 31)]


def venue():
    """Fill every endpoint, with more than one page or batch in most."""
    v = Venue(NOW)
    for route, n in (("activity", 7), ("trades", 5)):
        v.add(*(buy(k, CIDS[k]) for k in range(n)), route=route)
    v.add(
        reward(
            1500,
            type="CONVERSION",
            event_slug="ev",
            condition_id=CIDS[3],
            size=1,
            usdc_size=1,
        )
    )
    v.events["ev"] = dict(slug="ev", markets=[dict(conditionId=CIDS[3], outcomes=["Up"])])
    v.markets = {c: market(0.2, c) for c in CIDS}
    v.put(*(position(i, i + 1, condition_id=CIDS[3 + i]) for i in range(27)))
    v.put(*(position(100 + i, i + 1, condition_id=CIDS[i]) for i in range(3)), status="CLOSED")
    return v


def wait(check, limit=10):
    end = time.monotonic() + limit
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.005)


class Case(unittest.TestCase):
    page_size, max_pages = 1000, 1000

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.folder = directory(self.home, ADDRESS)
        self.venue = venue()
        self.audits = WalletAudits()
        self.jobs = self.audits.collections = Collections(
            self.home, self.audits, self.page_size, self.max_pages, self.venue
        )
        self.addCleanup(self.jobs.close)
        bucket = patch("polywitness.http.TokenBucket.wait")
        bucket.start()
        self.addCleanup(bucket.stop)

    def state(self):
        return self.jobs.job.state, self.jobs.job.problem

    def finish(self):
        self.jobs.thread.join(20)
        self.assertFalse(self.jobs.thread.is_alive())
        return self.state()

    def collect(self, expected="new"):
        self.jobs.start(ADDRESS, expected)
        return self.finish()


class StopAndResume(unittest.TestCase):
    """Compare every stopped run with one that was never stopped."""

    def run_until(self, home, client_venue, stop):
        """Run the way the dashboard does. Return the requests made and the end state."""
        audits = WalletAudits()

        class Transport:
            calls = 0

            def request(wire, url, body=None, timeout=10):
                wire.calls += 1
                answer = client_venue.request(url, body, timeout)
                if wire.calls == stop:
                    jobs.job.stop.set()
                return answer

        wire = Transport()
        jobs = Collections(home, audits, 2, 1000, wire)
        job = Job(ADDRESS, directory(home, ADDRESS))
        jobs.job = job
        if stop == 0:
            job.stop.set()
        return wire, jobs.collect(job)

    def result(self, home):
        root = directory(home, ADDRESS)
        digests = {
            name: hashlib.sha256(file_for(root, name).read_bytes()).hexdigest()
            for name in FILES
        }
        meta = read(root, "meta")
        audit = verify(home, ADDRESS)
        for item in (meta, audit):
            item.pop("generation", None)
        drafts = [path.name for path in root.glob("*.pending*")]
        return digests, meta, json.loads(json.dumps(audit, default=str)), drafts

    def prepared(self, kind, home):
        v = venue()
        if kind != "first":
            self.assertEqual(self.run_until(home, v, None)[1], ("complete", None))
        if kind == "refresh":
            v.add(buy(50, CIDS[5]), buy(51, CIDS[6]))
            v.add(buy(50, CIDS[5]), route="trades")
            v.put(position(200, 9, condition_id=CIDS[5]))
        if kind == "recovery":
            file_for(directory(home, ADDRESS), "positions").write_text("[]\n")
        return v

    def check(self, kind):
        with (
            patch("polywitness.http.TokenBucket.wait"),
            patch.object(collector.time, "time", lambda: NOW),
            tempfile.TemporaryDirectory() as tmp,
        ):
            home = Path(tmp) / "whole"
            v = self.prepared(kind, home)
            wire, end = self.run_until(home, v, None)
            self.assertEqual(end, ("complete", None))
            whole = self.result(home)
            self.assertTrue(whole[2]["complete"])
            self.assertGreater(wire.calls, 20)
            for stop in range(wire.calls):
                with self.subTest(stop=stop):
                    home = Path(tmp) / str(stop)
                    v = self.prepared(kind, home)
                    stopped, end = self.run_until(home, v, stop)
                    self.assertEqual(end, ("stopped", None))
                    self.assertEqual(stopped.calls, stop, "a request followed the stop")
                    self.assertFalse((directory(home, ADDRESS) / "collect.lock").exists())
                    self.assertEqual(self.run_until(home, v, None)[1], ("complete", None))
                    self.assertEqual(self.result(home), whole)

    def test_first_collection(self):
        self.check("first")

    def test_refresh(self):
        self.check("refresh")

    def test_recovery(self):
        self.check("recovery")


class Outcomes(Case):
    def test_complete(self):
        self.assertEqual(saved_state(self.folder), "new")
        self.assertEqual(self.collect(), ("complete", None))
        view = self.jobs.status(ADDRESS)
        self.assertEqual(view["next"], "refresh")
        job = view["job"]
        self.assertEqual(job["address"], ADDRESS)
        self.assertEqual(job["requests"], len(self.venue.calls))
        # Eight activity and five trade rows, each read again by its head check.
        self.assertEqual(job["rows"], 2 * (8 + 5) + 27 + 3)
        self.assertFalse(job["waiting"])
        self.assertTrue(verify(self.home, ADDRESS)["complete"])

    def test_missing_market_is_not_a_pause(self):
        del self.venue.markets[CIDS[0]]
        self.assertEqual(self.collect(), ("incomplete", None))
        self.assertEqual(saved_state(self.folder), "retry")

    def test_snapshot_reason(self):
        self.venue.put(position("", 40))
        self.assertEqual(self.collect(), ("incomplete", "invalid_snapshot_row"))

    def test_history_reasons(self):
        partial = {name: dict(complete=True) for name in FILES} | dict(complete=False)
        for reason, state in (
            (None, "paused"),
            ("cursor_refused", "paused"),
            ("history_shifted", "paused"),
            ("all_rows_excluded", "incomplete"),
            ("row_wallet_unknown", "incomplete"),
        ):
            with self.subTest(reason=reason):
                meta = partial | dict(trades=dict(complete=False, reason=reason))
                self.assertEqual(outcome(meta, False), (state, reason))

    def test_failed_recovery_names_its_cause(self):
        meta = dict(complete=False, reason="recovery_failed")
        self.assertEqual(outcome(meta, True), ("failed", "venue"))
        self.assertEqual(outcome(meta, False), ("failed", "files"))

    def test_venue_errors(self):
        interrupt(self.venue.client, "trades")
        with patch.object(Reader, "pause"):
            self.assertEqual(self.collect(), ("failed", "venue"))
        self.assertEqual(saved_state(self.folder), "resume")
        for fault in (404, Response(200, b"<html>", {}), ReplyTooLarge()):
            with self.subTest(fault=fault):
                self.venue.faults["trades", self.venue.counts["trades"] + 1] = fault
                self.assertEqual(self.collect("resume"), ("failed", "venue"))
        self.assertEqual(self.collect("resume"), ("complete", None))

    def test_file_errors_after_a_venue_error(self):
        # One retried request must not make a later disk fault look like the venue's.
        self.venue.faults["activity", 1] = OSError("dropped")
        with (
            patch.object(Reader, "pause"),
            patch.object(collector, "snapshot", side_effect=PermissionError("open elsewhere")),
        ):
            self.assertEqual(self.collect(), ("failed", "files"))

    def test_unexpected_error(self):
        log = io.StringIO()
        with (
            contextlib.redirect_stderr(log),
            patch.object(collect, "collect", side_effect=AssertionError("cause")),
        ):
            self.assertEqual(self.collect(), ("failed", "unexpected"))
        self.assertIn("AssertionError: cause", log.getvalue())

    def test_busy_folder(self):
        with exclusive(self.folder):
            self.assertEqual(self.collect(), ("failed", "busy"))
        self.assertFalse(self.venue.calls)

    def test_own_leftover_lock(self):
        self.folder.mkdir(parents=True)
        lock = self.folder / "collect.lock"
        lock.write_text(json.dumps(dict(pid=os.getpid(), started=1)))
        self.assertEqual(self.collect(), ("complete", None))
        lock.write_text(json.dumps(dict(pid=os.getpid() + 1, started=1)))
        with patch("polywitness.wallet.lock.alive", return_value=True):
            self.assertEqual(self.collect("refresh"), ("failed", "busy"))
        self.assertTrue(lock.exists())

    def test_low_disk(self):
        usage = namedtuple("usage", "free")
        with patch("shutil.disk_usage", return_value=usage(collect.DISK_FLOOR - 1)):
            self.assertEqual(self.collect(), ("failed", "disk"))
        self.assertFalse(self.venue.calls)
        with patch("shutil.disk_usage", return_value=usage(collect.DISK_FLOOR)):
            self.assertEqual(self.collect("resume"), ("complete", None))
        full = [usage(collect.DISK_FLOOR)] * 3 + [usage(0)]
        with patch("shutil.disk_usage", side_effect=full):
            before = len(self.venue.calls)
            self.assertEqual(self.collect("refresh"), ("failed", "disk"))
        self.assertEqual(len(self.venue.calls), before + 3)

    def test_wrong_address_offers_no_resume(self):
        self.venue.history["activity"].clear()
        self.venue.accounts = {ADDRESS: [SIBLING]}
        self.venue.add(reward(5, proxy_wallet=SIBLING))
        self.assertEqual(self.collect(), ("incomplete", "all_rows_excluded"))
        self.assertEqual(self.jobs.status(ADDRESS)["next"], "retry")

    def test_saved_state(self):
        self.assertEqual(self.collect(), ("complete", None))
        meta = read(self.folder, "meta")
        for change, expected in (
            (dict(walk=4), "rebuild"),
            (dict(complete="yes", trades=3), "rebuild"),
            (dict(complete=False), "retry"),
            (dict(complete=False, trades=dict(complete=False)), "resume"),
        ):
            with self.subTest(change=change):
                file_for(self.folder, "meta").write_text(json.dumps(meta | change))
                self.assertEqual(saved_state(self.folder), expected)
        file_for(self.folder, "meta").write_text("[")
        self.assertEqual(saved_state(self.folder), "rebuild")


class Budget(Case):
    page_size, max_pages = 2, 1

    def test_pause(self):
        self.assertEqual(self.collect(), ("paused", None))
        self.assertEqual(self.jobs.status(ADDRESS)["next"], "resume")
        first = len(self.venue.calls)
        self.assertEqual(self.collect("resume"), ("paused", None))
        self.assertLess(len(self.venue.calls), 2 * first + 2)


class Running(Case):
    def hold(self, endpoint="activity"):
        """Keep the first request of an endpoint open until the test lets go."""
        reached, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def hook():
            reached.set()
            go.wait(20)

        self.venue.hooks[endpoint, 1] = hook
        return reached, go

    def test_one_job(self):
        reached, go = self.hold()
        self.jobs.start(ADDRESS, "new")
        self.assertTrue(reached.wait(5))
        first = self.jobs.job
        for address in (ADDRESS, "0x" + "0" * 40):
            with self.assertRaisesRegex(collect.Refused, "already running"):
                self.jobs.start(address, "new")
        self.assertIs(self.jobs.job, first)
        self.assertIsNone(self.jobs.status(ADDRESS)["next"])
        self.jobs.stop()
        self.assertEqual(self.jobs.status()["job"]["state"], "stopping")
        go.set()
        self.assertEqual(self.finish(), ("stopped", None))
        self.assertEqual(self.jobs.status(ADDRESS)["next"], "resume")

    def test_stale_page(self):
        self.assertEqual(self.collect(), ("complete", None))
        before = file_for(self.folder, "meta").read_bytes()
        for expected in ("new", "resume", ""):
            with self.assertRaisesRegex(collect.Refused, "changed"):
                self.jobs.start(ADDRESS, expected)
        self.assertEqual(file_for(self.folder, "meta").read_bytes(), before)

    def test_stop_during_retry_wait(self):
        self.venue.faults["activity", 1] = 429
        self.jobs.start(ADDRESS, "new")
        with patch("polywitness.wallet.client.parse_retry_after", return_value=900):
            wait(lambda: self.jobs.job.waiting)
            self.assertTrue(self.jobs.status()["job"]["waiting"])
            self.jobs.stop()
            self.assertEqual(self.finish(), ("stopped", None))
        self.assertFalse(self.jobs.job.waiting)
        self.assertEqual(len(self.venue.calls), 1)

    def test_waits_for_an_audit(self):
        self.audits.active.add(self.folder)
        self.jobs.start(ADDRESS, "new")
        time.sleep(0.15)
        self.assertEqual(self.state(), ("running", None))
        self.assertFalse(self.venue.calls)
        self.jobs.stop()
        self.assertEqual(self.finish(), ("stopped", None))
        self.jobs.start(ADDRESS, "new")
        self.audits.active.clear()
        self.assertEqual(self.finish(), ("complete", None))

    def test_no_audit_meanwhile(self):
        reached, go = self.hold("trades")
        self.jobs.start(ADDRESS, "new")
        self.assertTrue(reached.wait(5))
        with patch.object(WalletAudits, "compute", return_value=None):
            job = self.audits.start(SimpleNamespace(fee=None), self.home, ADDRESS)
            self.assertIsNone(job)
            other = "0x" + "1" * 40
            directory(self.home, other).mkdir()
            job = self.audits.start(SimpleNamespace(fee=None), self.home, other)
            self.assertIsNotNone(job, "only the collected wallet must wait")
            job.result(5)
        self.assertFalse(self.audits.active)
        with patch.object(collect, "saved_state", side_effect=AssertionError("file read")):
            self.assertIsNone(self.jobs.status(ADDRESS)["next"])
            self.assertIsNone(self.jobs.status(other)["next"])
        go.set()
        self.assertEqual(self.finish(), ("complete", None))

    def test_no_request_deadline(self):
        from polywitness.http import request_deadline

        token = request_deadline.set(time.monotonic() - 1)
        self.addCleanup(request_deadline.reset, token)
        self.assertEqual(self.collect(), ("complete", None))

    def test_thread_failure(self):
        with patch.object(threading.Thread, "start", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.jobs.start(ADDRESS, "new")
        # This thread never ran, so nothing can wait for it.
        self.addCleanup(setattr, self.jobs, "thread", None)
        self.assertIsNone(self.jobs.job)

    def test_close(self):
        reached, go = self.hold()
        self.jobs.start(ADDRESS, "new")
        self.assertTrue(reached.wait(5))
        self.addCleanup(self.jobs.thread.join, 20)
        threading.Timer(0.1, go.set).start()
        self.jobs.close()
        self.assertEqual(self.state(), ("stopped", None))
        self.assertFalse((self.folder / "collect.lock").exists())


class Requests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.app = Dashboard(self.home / "home", self.home / "demo")
        self.server = Server(("127.0.0.1", 0), self.app, handler=Page)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.host = "127.0.0.1:" + str(self.server.server_port)
        bucket = patch("polywitness.http.TokenBucket.wait")
        bucket.start()
        self.addCleanup(bucket.stop)

    def allow(self):
        self.venue = venue()
        self.jobs = self.app.allow_collection(1000, 1000, self.venue)
        self.addCleanup(self.jobs.close)
        self.good = [
            ("Host", self.host),
            ("Origin", "http://" + self.host),
            ("X-Collect-Key", self.jobs.key),
            ("X-Wallet", ADDRESS),
        ]

    def ask(self, method, path, headers=(), body=b""):
        client = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            client.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in headers:
                client.putheader(name, value)
            client.endheaders(body or None)
            try:
                reply = client.getresponse()
            except http.client.HTTPException, OSError:
                return "no reply", None
            data = reply.read()
            self.assertIsNone(reply.getheader("Access-Control-Allow-Origin"))
            try:
                return reply.status, json.loads(data)
            except ValueError:
                return reply.status, data
        finally:
            client.close()

    def change(self, name, *values):
        kept = [item for item in self.good if item[0] != name]
        return kept + [(name, value) for value in values]

    def test_off_by_default(self):
        host = [("Host", self.host)]
        self.assertEqual(self.ask("GET", "/api/mode", host)[1], dict(demo=False, tape=False))
        self.assertEqual(self.ask("GET", "/api/collect", host)[0], 404)
        for path in ("start", "stop"):
            headers = [*host, ("X-Wallet", ADDRESS), ("X-Collect-Key", "")]
            status, _ = self.ask("POST", f"/api/collect/{path}?expected=new", headers)
            self.assertEqual(status, 501)
        self.assertFalse((self.home / "home").exists())

    def test_refused_requests(self):
        self.allow()
        port = self.host.split(":")[1]
        reads = {
            "no key": self.change("X-Collect-Key"),
            "wrong key": self.change("X-Collect-Key", self.jobs.key[:-1] + "!"),
            "short key": self.change("X-Collect-Key", self.jobs.key[:-1]),
            "empty key": self.change("X-Collect-Key", ""),
            "two keys": self.change("X-Collect-Key", self.jobs.key, self.jobs.key),
            "foreign text": self.change("X-Collect-Key", "é"),
        }
        for name in (
            "intranet",
            ".".join("1005"),
            "0.0.0.0",
            "[2001:db8::1]",
            "evil.localhost",
        ):
            host = f"{name}:{port}"
            reads[name] = [
                ("Host", host),
                ("Origin", "http://" + host),
                *self.good[2:],
            ]
        writes = {
            "no origin": self.change("Origin"),
            "null origin": self.change("Origin", "null"),
            "other port": self.change("Origin", "http://127.0.0.1:1"),
            "other name": self.change("Origin", "http://localhost:" + port),
            "https": self.change("Origin", "https://" + self.host),
            "two origins": self.change("Origin", *["http://" + self.host] * 2),
            "another site": [*self.good, ("Sec-Fetch-Site", "cross-site")],
            "another port's page": [*self.good, ("Sec-Fetch-Site", "same-site")],
            "chunked": [*self.good, ("Transfer-Encoding", "chunked")],
            "body": [*self.good, ("Content-Length", "2")],
        }
        start = "/api/collect/start?expected=new"
        for name, headers in (reads | writes).items():
            with self.subTest(name, method="POST"):
                for path in (start, "/api/collect/stop"):
                    status, answer = self.ask("POST", path, headers)
                    self.assertEqual(status, 403, answer)
                    self.assertNotIn(ADDRESS, json.dumps(answer))
        for name, headers in reads.items():
            with self.subTest(name, method="GET"):
                self.assertEqual(self.ask("GET", "/api/collect", headers)[0], 403)
        for method, path, status in (
            ("GET", start, 404),
            ("GET", "/api/collect/stop", 404),
            ("POST", "/api/collect", 501),
            ("POST", "/api/wallet", 501),
            ("OPTIONS", start, 501),
        ):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.ask(method, path, self.good)[0], status)
        self.assertIsNone(self.jobs.job)
        self.assertFalse((self.home / "home").exists())
        self.assertFalse(self.venue.calls)

    def test_collect(self):
        self.allow()
        # A browser sends no Origin when a page reads from its own server.
        self.assertEqual(
            self.ask("GET", "/api/collect", self.change("Origin")),
            (200, dict(job=None, next="new")),
        )
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.venue.hooks["trades", 1] = lambda: gate.wait(20)
        start = "/api/collect/start?expected="
        status, answer = self.ask("POST", start + "new", self.good)
        self.assertEqual((status, answer["job"]["state"]), (200, "running"))
        wait(lambda: self.venue.counts["trades"])
        status, answer = self.ask("POST", start + "resume", self.good)
        self.assertEqual((status, answer["reason"]), (409, "collect_conflict"))
        status, answer = self.ask("GET", "/api/wallet", self.good)
        self.assertEqual((status, answer["status"]), (202, "computing"))
        self.assertIs(answer.get("collecting"), True)
        gate.set()
        self.jobs.thread.join(10)
        wait(lambda: self.ask("GET", "/api/wallet", self.good)[0] == 200)
        status, answer = self.ask("GET", "/api/wallet", self.good)
        self.assertTrue(answer["audit"]["complete"])
        status, answer = self.ask("GET", "/api/collect", self.good)
        self.assertEqual((answer["job"]["state"], answer["next"]), ("complete", "refresh"))
        status, answer = self.ask("POST", "/api/collect/stop", self.good)
        self.assertEqual((status, answer["job"]["state"]), (200, "complete"))

    def test_stop(self):
        self.allow()
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.venue.hooks["trades", 1] = lambda: gate.wait(20)
        self.ask("POST", "/api/collect/start?expected=new", self.good)
        wait(lambda: self.venue.counts["trades"])
        calls = len(self.venue.calls)
        status, answer = self.ask("POST", "/api/collect/stop", self.good)
        self.assertEqual((status, answer["job"]["state"]), (200, "stopping"))
        gate.set()
        self.jobs.thread.join(10)
        status, answer = self.ask("GET", "/api/collect", self.good)
        self.assertEqual((answer["job"]["state"], answer["next"]), ("stopped", "resume"))
        self.assertEqual(len(self.venue.calls), calls)

    def test_terminal_stays_readable(self):
        self.allow()
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            for method in ("GET", "POST"):
                for target in ("[/api/collect", "[::1/api/collect/start"):
                    self.assertEqual(self.ask(method, "http://" + target, self.good)[0], 400)
            for error in (ConnectionResetError, ConnectionAbortedError, TimeoutError):
                try:
                    raise error
                except OSError:
                    self.server.handle_error(None, ("127.0.0.1", 1))
            self.assertEqual(log.getvalue(), "")
            for error in (KeyError("a real fault"), PermissionError("a file fault")):
                try:
                    raise error
                except KeyError, PermissionError:
                    self.server.handle_error(None, ("127.0.0.1", 1))
        self.assertIn("a real fault", log.getvalue())
        self.assertIn("a file fault", log.getvalue())

    def test_address(self):
        self.allow()
        start = "/api/collect/start?expected=new"
        for address in ("", "0x12", "../" + ADDRESS, ADDRESS + "/.."):
            with self.subTest(address=address):
                headers = self.change("X-Wallet", address)
                self.assertEqual(self.ask("POST", start, headers)[0], 400)
        self.assertEqual(self.ask("POST", start, self.change("X-Wallet"))[0], 400)
        self.assertFalse((self.home / "home").exists())

    def test_key_stays_private(self):
        self.allow()
        host = [("Host", self.host)]
        self.assertGreaterEqual(len(self.jobs.key), 43)
        self.assertNotEqual(self.jobs.key, Collections(None, None, 1, 1).key)
        for path in ("/", "/api/mode", "/api/collect", "/api/tape/health", "/nothing"):
            status, answer = self.ask("GET", path, host)
            text = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
            self.assertNotIn(self.jobs.key.encode(), text)
        self.assertIs(self.ask("GET", "/api/mode", host)[1]["collect"], True)

    def test_loopback(self):
        for name in ("localhost", "127.0.0.1", ".".join(("127", "8", "8", "8")), "::1"):
            self.assertTrue(loopback(name))
        for name in (
            "",
            "wpad",
            "0.0.0.0",
            "::",
            ".".join(("192", "168", "1", "9")),
            "localhost.example",
        ):
            self.assertFalse(loopback(name))

    def test_port_is_not_shared_on_windows(self):
        self.assertEqual(Server.allow_reuse_address, os.name != "nt")


class Startup(unittest.TestCase):
    def serve(self, bind="127.0.0.1", **options):
        output = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.redirect_stdout(output),
            patch.object(Server, "serve_forever", side_effect=KeyboardInterrupt),
            patch.object(Collections, "close", autospec=True) as close,
        ):
            with self.assertRaises(KeyboardInterrupt):
                serve(dict(bind=bind, port=0), Path(tmp), **options)
        return output.getvalue(), close

    def test_link(self):
        output, close = self.serve(collect=(2, 3))
        close.assert_called_once()
        jobs = close.call_args.args[0]
        self.assertRegex(output, r": http://" + r"127\.0\.0\.1:\d+/#collect=" + jobs.key + "\n")
        self.assertEqual(jobs.budget, (2, 3))

    def test_no_link_by_default(self):
        output, close = self.serve()
        self.assertNotIn("collect", output.lower())
        close.assert_not_called()

    def test_refused_settings(self):
        for options, message in (
            (dict(demo=True), "--demo"),
            (dict(bind="0.0.0.0"), "loopback"),
            (dict(bind=".".join(("192", "168", "1", "9"))), "loopback"),
        ):
            settings = dict(bind=options.pop("bind", "127.0.0.1"), port=0)
            with (
                self.subTest(message),
                patch("polywitness.web.server.Server", side_effect=AssertionError),
                self.assertRaisesRegex(ValueError, message),
            ):
                serve(settings, Path("unused"), collect=(1, 1), **options)

    def test_command_line(self):
        for flags, expected in (([], None), (["--allow-collect"], (1000, 1000))):
            with patch("polywitness.web.server.serve", return_value=0) as run:
                self.assertEqual(main(["dash", *flags]), 0)
            self.assertEqual(run.call_args.args[-1], expected)


class Lock(unittest.TestCase):
    def test_release_outlasts_a_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "collect.lock"
            lock.write_text("{}")
            unlink = Path.unlink
            busy = [PermissionError(), PermissionError(), None]

            def attempt(path, **options):
                if error := busy.pop(0):
                    raise error
                return unlink(path, **options)

            with patch.object(Path, "unlink", attempt), patch("time.sleep"):
                release(lock)
            self.assertFalse(lock.exists())

    def test_a_lock_that_cannot_be_removed_names_no_owner(self):
        with tempfile.TemporaryDirectory() as tmp, patch("polywitness.wallet.lock.time.sleep"):
            root = Path(tmp)
            with patch.object(Path, "unlink", side_effect=PermissionError):
                with exclusive(root):
                    pass
            self.assertEqual((root / "collect.lock").read_text(), "{}")
            with exclusive(root):
                owner = json.loads((root / "collect.lock").read_bytes())
            self.assertEqual(owner["pid"], os.getpid())

    def test_failure_keeps_the_first_error(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("polywitness.wallet.lock.time.sleep"),
            self.assertRaises(Exception) as caught,
        ):
            with patch.object(Path, "unlink", side_effect=PermissionError):
                with exclusive(Path(tmp)):
                    raise collect.Stopped
        self.assertIsInstance(caught.exception, collect.Stopped)


if __name__ == "__main__":
    unittest.main()
