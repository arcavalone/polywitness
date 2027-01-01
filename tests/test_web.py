import csv
import http.client
import io
import json
import os
import re
import socket
import ssl
import tempfile
import threading
import time
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from polywitness.demo.generate import wallet
from polywitness.http import Response, TokenBucket, Urllib
from polywitness.tape.api import Handler, Server
from polywitness.tape.recorder import FORMAT_VERSION
from polywitness.wallet.ledger import Ledger
from polywitness.web.server import Dashboard, Ledgers, Page
from tests.test_hygiene import violations
from tests.wallet.fakev2 import Venue


class Proxy:
    def __init__(self):
        self.calls = []

    def get(self, route, params):
        self.calls.append((route, params))
        return {"state": "ok"}


class BindPolicy(unittest.TestCase):
    def check_servers(self, platform, mode, marker, *, allowed=False):
        address = ("0.0.0.0", 0)
        env = {} if mode is None else {"POLYWITNESS_CONTAINER": mode}
        for handler in (Handler, Page):
            with (
                self.subTest(
                    handler=handler.__name__, platform=platform, mode=mode, marker=marker
                ),
                patch.dict(os.environ, env, clear=True),
                patch("sys.platform", platform),
                patch("os.path.isfile", side_effect=lambda path: path == marker),
                patch("http.server.ThreadingHTTPServer.__init__", return_value=None) as start,
            ):
                if allowed:
                    Server(address, None, handler=handler)
                    start.assert_called_once_with(address, handler)
                else:
                    with self.assertRaisesRegex(ValueError, "non-loopback"):
                        Server(address, None, handler=handler)
                    start.assert_not_called()

    def test_missing_marker(self):
        self.check_servers("linux", "1", None)

    def test_host_platforms(self):
        for platform in ("win32", "darwin"):
            self.check_servers(platform, "1", "/.dockerenv")

    def test_container_markers(self):
        for marker in ("/.dockerenv", "/run/.containerenv"):
            self.check_servers("linux", "1", marker, allowed=True)

    def test_missing_opt_in(self):
        for mode in (None, "0"):
            self.check_servers("linux", mode, "/.dockerenv")


class LocalPage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fake = Proxy()
        self.app = Dashboard(Path(tmp.name), tmp.name, self.fake)
        self.server = Server(("127.0.0.1", 0), self.app, handler=Page)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.url = "http://127.0.0.1:" + str(self.server.server_port)

    def check_hosts(self, server, path):
        def request(route, *hosts):
            client = http.client.HTTPConnection(*server.server_address, timeout=3)
            try:
                client.putrequest("GET", route, skip_host=True)
                for host in hosts:
                    client.putheader("Host", host)
                if hosts:
                    client.putheader("Origin", "http://" + hosts[0])
                client.endheaders()
                reply = client.getresponse()
                return reply.status, reply.read()
            finally:
                client.close()

        refused = (400, b'{"error": "invalid host"}')
        for hosts in (
            ("evil.example:8710",),
            ("evil.example",),
            ("evil.example.",),
            ("localhost.:8711",),
            ("localHost.example",),
            ("[evil.example]",),
            ("tape:80.example",),
            ("localhost", "evil.example"),
            ("",),
            (),
        ):
            with self.subTest(hosts=hosts):
                self.assertEqual(request(path, *hosts), refused)
        self.assertEqual(request("/", "evil.example"), refused)
        self.assertFalse(self.fake.calls)
        for name in (
            "127.0.0.1",
            "[::1]",
            "[2001:db8::1]",
            "localhost",
            "a.b.LOCALHOST",
            "tape",
        ):
            for port in ("", ":8711"):
                with self.subTest(host=name + port):
                    self.assertEqual(request(path, name + port)[0], 200)

    def test_dashboard_host(self):
        self.check_hosts(self.server, "/api/tape/health")

    def test_tape_host(self):
        with Server(("127.0.0.1", 0), self.fake) as server:
            threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
            try:
                self.check_hosts(server, "/health")
            finally:
                server.shutdown()

    def test_empty(self):
        page = Urllib().request(self.url + "/")
        text = page.body.decode()
        self.assertEqual(page.status, 200)
        self.assertFalse(list(violations("index.html", page.body)))
        self.assertNotRegex(text, r"0x[\da-fA-F]{40}|localStorage|innerHTML|[?&]wallet=")
        for expected in ["Load demo", "textContent", "<svg", "No tape loaded", "X-Wallet"]:
            self.assertIn(expected, text)
        self.assertIn("frame-ancestors 'none'", page.headers["Content-Security-Policy"])
        self.assertFalse(self.fake.calls)
        self.assertEqual(Urllib().request(self.url + "/api/wallet").status, 400)

    def test_icon(self):
        page = Urllib().request(self.url + "/")
        policy = page.headers["Content-Security-Policy"]
        self.assertIn("default-src 'none'", policy)
        self.assertIn("img-src 'self';", policy)
        self.assertNotIn("data:", policy)
        link = re.search(
            r'<link rel="icon" type="image/png" href="([^"]+)">', page.body.decode()
        )
        self.assertIsNotNone(link)
        icon = Urllib().request(self.url + link[1])
        self.assertEqual(icon.status, 200)
        self.assertEqual(icon.headers["Content-Type"], "image/png")
        self.assertTrue(icon.body.startswith(b"\x89PNG\r\n"))
        self.assertEqual(Urllib().request(self.url + "/index.html").status, 404)

    def raw(self, server, path, **headers):
        client = http.client.HTTPConnection(*server.server_address, timeout=3)
        try:
            client.request("GET", path, headers=headers)
            reply = client.getresponse()
            return reply.status, reply.read()
        finally:
            client.close()

    def test_cross_site_requests(self):
        site = {"Sec-Fetch-Site": "cross-site"}
        refused = (403, b'{"error": "cross-site request"}')
        for path in ("/api/tape/health", "/api/wallet?demo=1", "/icon.png", "//api/wallet"):
            with self.subTest(path=path):
                self.assertEqual(self.raw(self.server, path, **site), refused)
        self.assertFalse(self.fake.calls)
        for path in ("/", "/?from=link"):
            self.assertEqual(self.raw(self.server, path, **site)[0], 200)
        local = {"Sec-Fetch-Site": "same-site"}
        self.assertEqual(self.raw(self.server, "/api/tape/health", **local), refused)
        for value in ("same-origin", "none"):
            headers = {"Sec-Fetch-Site": value}
            self.assertEqual(self.raw(self.server, "/api/tape/health", **headers)[0], 200)
        with Server(("127.0.0.1", 0), self.fake) as server:
            threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
            try:
                self.assertEqual(self.raw(server, "/health", **site), refused)
                self.assertEqual(self.raw(server, "/health")[0], 200)
            finally:
                server.shutdown()

    def test_newest_activity(self):
        from polywitness.wallet.collector import collect, directory, save
        from tests.wallet.fakev2 import ADDRESS, account

        self.assertTrue(collect(self.app.root, ADDRESS, account(205))["complete"])
        self.app.example = ADDRESS
        view = self.wait_for_audit()
        self.assertTrue(view["audit"]["complete"])
        self.assertEqual(view.get("activity_count"), 205)
        self.assertEqual(
            [r["timestamp"] for r in view["activity"]], list(range(1204, 1004, -1))
        )
        # Damaged files are still displayed alongside the incomplete receipt.
        rows = [
            dict(timestamp=t, size=i)
            for i, t in enumerate([None, 1, True, 4, 4, "9", 2.5, -1, 2])
        ]
        save(directory(self.app.root, ADDRESS), "activity", rows)
        view = self.app.wallet(ADDRESS, False)
        self.assertFalse(view["audit"]["complete"])
        self.assertEqual(view.get("activity_count"), len(rows))
        self.assertEqual([r["size"] for r in view["activity"]], [3, 4, 8, 1, 0, 2, 5, 6, 7])

    def test_ledger_pages(self):
        rows = [
            dict(timestamp=i, type="TRADE", side="BUY", title=f"Market {i % 3}", size=i)
            for i in range(450)
        ]
        rows[7].update(side="", type="REDEEM", transaction_hash="0xAbC7")
        rows[8].update(condition_id="0xC0nd", token_id=0)
        rows[0]["size"] = 1e-11
        with patch("polywitness.web.server.verified_snapshot", return_value=({}, rows)):
            view = self.wait_for_audit()
        self.assertEqual(view["ledger"]["actions"], ["BUY", "REDEEM"])
        self.assertIs(view["ledger"]["complete"], False)
        key, ledger_id = view["ledger"]["key"], view["ledger"]["id"]

        def page(**params):
            query = urlencode({"id": key, "demo": 1, **params})
            reply = Urllib().request(self.url + "/api/ledger?" + query)
            return reply.status, json.loads(reply.body)

        numbers, times, offset = [], [], 0
        while offset < 450:
            status, data = page(offset=offset)
            self.assertEqual((status, data["total"], data["matched"]), (200, 450, 450))
            numbers += [row["row"] for row in data["rows"]]
            times += [row["timestamp"] for row in data["rows"]]
            offset += 200
        self.assertEqual(numbers, list(range(1, 451)))
        self.assertEqual(page()[1]["rows"], view["activity"])
        self.assertEqual(page(offset=449)[1]["rows"][0]["size"], 1e-11)
        self.assertEqual(times, list(range(449, -1, -1)))
        self.assertEqual(page(offset=450)[1]["rows"], [])
        self.assertEqual(page(q=" MARKET 1 ")[1]["matched"], 150)
        self.assertEqual(page(q="market 1", action="REDEEM")[1]["rows"][0]["row"], 443)
        self.assertEqual(page(q="0xabc7")[1]["matched"], 1)
        self.assertEqual(page(q="0xc0nd")[1]["matched"], 1)
        for bad in (dict(offset=-1), dict(offset="x"), dict(q="x" * 201)):
            with self.subTest(bad=bad):
                self.assertEqual(page(**bad)[0], 400)

        reply = Urllib().request(
            self.url + "/api/ledger.csv?" + urlencode(dict(id=key, action="REDEEM"))
        )
        self.assertEqual(reply.headers["Content-Type"], "text/csv; charset=utf-8")
        saved = list(csv.DictReader(io.StringIO(reply.body.decode("utf-8-sig"))))
        self.assertEqual(
            [(r["row"], r["type"], r["ledger"]) for r in saved], [("443", "REDEEM", ledger_id)]
        )

        with patch("polywitness.wallet.ledger.time_left", side_effect=TimeoutError("late")):
            self.assertEqual(
                Urllib().request(self.url + f"/api/ledger.csv?id={key}").status, 503
            )
        for path in ("ledger", "ledger.csv"):
            reply = Urllib().request(self.url + f"/api/{path}?id=unknown")
            self.assertEqual(reply.status, 410)
            self.assertEqual(json.loads(reply.body)["reason"], "ledger_gone")
        self.assertEqual(page(id="")[0], 410)

    def test_result_routes(self):
        view = self.wait_for_audit()
        key = view["ledger"]["key"]
        end = view["audit"]["coverage"]["activity"]["end"]
        net = view["audit"]["mark_to_market_net"]

        def fetch(path, **params):
            query = urlencode({"id": key, **params})
            reply = Urllib().request(self.url + f"/api/{path}?" + query)
            return reply.status, reply.headers["Content-Type"], reply.body

        def claim(**params):
            status, _, body = fetch("claim", **params)
            return status, json.loads(body)

        self.assertEqual(claim(claimed=net, at=end)[1]["verdict"], "consistent")
        self.assertEqual(claim(claimed="9999", at=end)[1]["verdict"], "different")
        self.assertEqual(claim(claimed=net)[1]["reason"], "no_time")
        self.assertEqual(claim(at=end)[0], 400)
        self.assertEqual(claim(claimed=net, at="x")[0], 400)
        self.assertEqual(claim(claimed=net, at=0)[0], 400)

        status, kind, body = fetch("result.html", claimed="9999", at=end)
        self.assertEqual(status, 200)
        # The browser must not run a saved page as part of the dashboard.
        self.assertEqual(kind, "text/plain; charset=utf-8")
        self.assertIn(b"<strong>Different</strong>", body)
        self.assertIn(view["ledger"]["id"].encode(), body)
        # The data decides the label. The address of the request cannot remove it.
        self.assertIn(b"Synthetic demo data", body)
        body = fetch("result.html", demo=1)[2]
        self.assertIn(b"Synthetic demo data", body)
        self.assertNotIn(b"Claim check", body)
        with tempfile.TemporaryDirectory() as tmp:
            own = self.app.audit_wallet(Path(tmp), wallet(tmp), None)["ledger"]
        for params in ({}, {"demo": 1}):
            query = urlencode({"id": own["key"], **params})
            reply = Urllib().request(self.url + "/api/result.html?" + query)
            self.assertNotIn(b"Synthetic", reply.body)
        for path in ("claim", "result.html"):
            reply = Urllib().request(self.url + f"/api/{path}?id=unknown&claimed=1")
            self.assertEqual(reply.status, 410)

        lines = view["audit"]["cash_by_market"]["lines"]
        status, _, body = fetch("ledger", line="sells")
        page = json.loads(body)
        self.assertEqual(page["matched"], lines["sells"]["rows"])
        self.assertEqual({r["counted_as"] for r in page["rows"]}, {"sells"})
        [market] = view["audit"]["cash_by_market"]["markets"]
        body = fetch("ledger.csv", market=market["condition_id"], line="buys")[2]
        self.assertEqual(body.count(b"\n"), lines["buys"]["rows"] + 1)
        self.assertEqual(json.loads(fetch("ledger", market="0xno")[2])["matched"], 0)
        self.assertEqual(fetch("ledger", line="sales")[0], 400)
        self.assertEqual(fetch("ledger.csv", line="sales")[0], 400)

        # A client written for 0.3 sends the ledger ID. A claim needs the exact audit.
        old = view["ledger"]["id"]
        self.assertEqual(json.loads(fetch("ledger", id=old)[2]).get("total"), 5)
        self.assertEqual(fetch("ledger.csv", id=old)[0], 200)
        self.assertEqual(fetch("result.html", id=old)[0], 410)

    def test_result_key_follows_the_audit(self):
        # The rows stay the same when only a price changes, but the result does not.
        from polywitness.wallet.verify import verified_snapshot

        first = self.app.audit_wallet(self.app.demo_dir, self.app.example, None)["ledger"]

        def repriced(*args, **kwargs):
            receipt, rows = verified_snapshot(*args, **kwargs)
            return dict(receipt, mark_to_market_net=5), rows

        with patch("polywitness.web.server.verified_snapshot", side_effect=repriced):
            second = self.app.audit_wallet(self.app.demo_dir, self.app.example, None)["ledger"]
        self.assertEqual(first["id"], second["id"])
        self.assertNotEqual(first["key"], second["key"])
        self.assertNotEqual(self.app.ledgers.get(first["key"]).receipt["mark_to_market_net"], 5)

    def test_ledger_survives_later_audits(self):
        ledgers = Ledgers()
        made = [Ledger([dict(timestamp=i)] * 3, True) for i in range(9)]
        for item in made[:8]:
            ledgers.keep(item)
        self.assertIs(ledgers.get(made[0].id), made[0])
        ledgers.keep(made[8])
        self.assertIs(ledgers.get(made[0].id), made[0])
        self.assertIsNone(ledgers.get(made[1].id))
        with patch("polywitness.web.server.LEDGER_ROWS", 7):
            ledgers.keep(made[1])
            self.assertEqual(list(ledgers.saved), [made[0].id, made[1].id])
        with patch("polywitness.web.server.LEDGER_ROWS", 1):
            ledgers.keep(made[2])
            self.assertEqual(list(ledgers.saved), [made[2].id])

    def test_cached_audit_restores_its_ledger(self):
        key = self.wait_for_audit()["ledger"]["key"]
        self.assertIsNotNone(self.app.ledgers.get(key))
        self.app.ledgers.saved.clear()
        self.assertEqual(self.wait_for_audit()["ledger"]["key"], key)
        self.assertIsNotNone(self.app.ledgers.get(key))

    def test_full_cash_flow(self):
        def trade(timestamp, side, amount):
            return dict(type="TRADE", timestamp=timestamp, side=side, usdc_size=amount)

        rows = [trade(i, "SELL", 2) for i in range(608)]
        # A dip and a peak in the first bucket are older than the ledger cutoff.
        rows[:4] = [
            trade(0, "BUY", 100),
            trade(1, "SELL", 300),
            trade(2, "BUY", 199),
            trade(3, "SELL", 2),
        ]
        # The last trade ends between this bucket's extrema and must still be plotted.
        rows[-4:] = [
            trade(604, "SELL", 10),
            trade(605, "BUY", 50),
            trade(606, "SELL", 20),
            trade(607, "SELL", 5),
        ]
        rows += [
            dict(type="REDEEM", timestamp=608, usdc_size=9999),
            trade(609, "OTHER", 500),
            trade(610, "BUY", "unknown"),
            trade(611, "BUY", True),
        ]
        with patch("polywitness.web.server.verified_snapshot", return_value=({}, rows[::-1])):
            data = self.wait_for_audit()
        flow = data.get("cash_flow", {})
        self.assertEqual(flow.get("skipped"), 3)
        points = flow.get("points", [])
        self.assertEqual(points[:1], [[0, 0]])
        self.assertEqual(points[1:3], [[1, -100], [2, 200]])
        self.assertEqual(points[-1:], [[608, 1188]])
        self.assertLessEqual(len(points), 402)
        self.assertEqual([i for i, _ in points], sorted({i for i, _ in points}))

    def test_cash_flow_without_trades(self):
        rows = [dict(type="REDEEM", timestamp=1, usdc_size=20)]
        with patch("polywitness.web.server.verified_snapshot", return_value=({}, rows)):
            data = self.wait_for_audit()
        self.assertEqual(data.get("cash_flow"), {"points": [[0, 0]], "skipped": 0})

    def test_wallet_output_precision(self):
        value = {"rewards": 0.1 + 0.2}
        with patch.object(self.app.client, "summary", return_value=value):
            status, data = self.lookup()
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(data)["summary"]["rewards"], 0.3)
        with patch.object(self.app, "audit_wallet", return_value={"audit": value}):
            data = Urllib().request(self.url + "/api/wallet?demo=1").json()
            self.assertEqual(data["audit"]["rewards"], 0.3)
        self.assertEqual(value["rewards"], 0.1 + 0.2)

    def test_wallet_summary_refuses_nonfinite_numbers(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with (
                self.subTest(value=value),
                patch.object(self.app.client, "summary", return_value={"position_pnl": value}),
            ):
                status, data = self.lookup()
                self.assertEqual(status, 400)
                self.assertIn("nonfinite", json.loads(data)["error"].lower())

    def test_wallet_audit_refuses_nonfinite_numbers(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            view = {"audit": {"nested": [{"position_pnl": value}]}}
            with (
                self.subTest(value=value),
                patch.object(self.app, "audit_wallet", return_value=view),
            ):
                reply = Urllib().request(self.url + "/api/wallet?demo=1")
                self.assertEqual(reply.status, 400)
                self.assertIn("nonfinite", json.loads(reply.body)["error"].lower())
        with patch.object(
            self.app, "audit_wallet", return_value={"audit": {"position_pnl": 1.5}}
        ):
            reply = Urllib().request(self.url + "/api/wallet?demo=1")
            self.assertEqual(reply.status, 200)
            self.assertEqual(reply.json()["audit"].get("position_pnl"), 1.5)

    def test_demo(self):
        self.app.demo = True
        with patch.object(self.app.client, "summary", side_effect=AssertionError("outbound")):
            data = Urllib().request(self.url + "/api/wallet").json()
            self.assertIn("mark_to_market_net", data["audit"])
            self.assertTrue(data["activity"])
            self.assertEqual(
                Urllib().request(self.url + "/api/tape/book?asset=1").json()["state"], "ok"
            )
            self.assertEqual(
                Urllib().request(self.url + "/api/tape/book_at?asset=1&t=1600").json()["state"],
                "dirty",
            )
            self.assertFalse(self.fake.calls)

    def test_corrupt_gzip(self):
        from polywitness.tape.client import Recording
        from polywitness.tape.recorder import segment

        with tempfile.TemporaryDirectory() as tmp:
            self.app.tape = Recording(tmp)
            path = segment(Path(tmp) / "archive", 0)
            path.parent.mkdir(parents=True)
            path.write_bytes(bytes.fromhex("1f8b0800000000000003") + b"\\xff" * 4)
            response = Urllib().request(self.url + "/api/tape/book_at?asset=1&t=2")
            self.assertEqual(response.status, 200)
            self.assertEqual(response.json().get("reason"), "invalid_recording")

    def test_corrupt_catalogue(self):
        import gzip

        from polywitness.tape import recorder
        from polywitness.tape.client import Recording

        good = gzip.compress((b'{"v":%d,"t":1,"type":"watermark"}\n' % FORMAT_VERSION))
        for kind, data in (
            ("deflate", bytes.fromhex("1f8b0800000000000003ffffffff")),
            ("trailer", good[:-1]),
            ("json", good + gzip.compress((b'{"v":%d,"type":broken}\n' % FORMAT_VERSION))),
            (
                "missing_time",
                good + gzip.compress((b'{"v":%d,"type":"watermark"}\n' % FORMAT_VERSION)),
            ),
        ):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                path = recorder.segment(Path(tmp) / "archive", 0)
                path.parent.mkdir(parents=True)
                path.write_bytes(data)
                self.app.tape = Recording(tmp)
                url = self.url + "/api/tape/health"
                with patch.object(recorder, "read", wraps=recorder.read) as scans:
                    for _ in range(3):
                        try:
                            reply = Urllib().request(url)
                        except http.client.RemoteDisconnected as exc:
                            self.fail(str(exc))
                        self.assertEqual(reply.status, 502)
                        self.assertEqual(json.loads(reply.body), {"error": "invalid_recording"})
                    self.assertEqual(scans.call_count, 1)
                    path.write_bytes(good)
                    self.assertEqual(Urllib().request(url).status, 200)
                    self.assertEqual(scans.call_count, 2)

    def test_routes(self):
        for path in ("unknown", "../wallet", "health/more", "%2fhealth"):
            self.assertEqual(Urllib().request(self.url + "/api/tape/" + path).status, 404)
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        connection.request("POST", "/api/tape/health")
        self.assertEqual(connection.getresponse().status, 501)
        connection.close()
        self.assertFalse(self.fake.calls)
        Urllib().request(self.url + "/api/tape/book?asset=2")
        self.assertEqual(self.fake.calls, [("book", {"asset": "2"})])

    def lookup(self, timeout=3):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=timeout)
        try:
            connection.request("GET", "/api/wallet", headers={"X-Wallet": "0x" + "0" * 40})
            reply = connection.getresponse()
            return reply.status, reply.read()
        finally:
            connection.close()

    def local_request(self):
        response = Urllib().request(self.url + "/api/wallet?demo=1", timeout=4)
        return response.status, json.loads(response.body)

    def wait_for_audit(self):
        end = time.monotonic() + 3
        while True:
            status, body = self.local_request()
            if status != 202:
                self.assertEqual(status, 200, body)
                return body
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)

    def test_slow_audit(self):
        from polywitness.wallet.collector import collect
        from polywitness.wallet.verify import verified_snapshot
        from tests.wallet.fakev2 import ADDRESS, account

        self.app.example = ADDRESS
        collect(self.app.root, ADDRESS, account(205))
        self.server.deadline = 0.18
        entered = threading.Event()
        release = threading.Event()

        def slow(*args, **kwargs):
            entered.set()
            if not release.wait(4):
                raise RuntimeError("timed out")
            return verified_snapshot(*args, **kwargs)

        jobs = []
        launch = self.app.audits.start

        def track(*args):
            job = launch(*args)
            if job is not None:
                jobs.append(job)
            return job

        with (
            patch.object(self.app.audits, "start", side_effect=track),
            patch("polywitness.web.server.verified_snapshot", side_effect=slow) as called,
            ThreadPoolExecutor(4) as pool,
        ):
            try:
                start = time.monotonic()
                first = pool.submit(self.local_request)
                self.assertTrue(entered.wait(1))
                self.assertEqual(first.result(1)[0], 202)
                self.assertLess(time.monotonic() - start, 0.7)
                followers = list(pool.map(lambda _: self.local_request(), range(8)))
                for status, body in followers:
                    self.assertEqual(status, 202)
                    self.assertEqual(body["status"], "computing")
                    self.assertIn("still computing", body["message"].lower())
                self.assertEqual(called.call_count, 1)
                for permits in (self.app.running, self.app.workers, self.server.slots):
                    for _ in range(8):
                        self.assertTrue(permits.acquire(timeout=0.2))
                    for _ in range(8):
                        permits.release()
                for route in ("mode", "tape/health"):
                    self.assertEqual(Urllib().request(self.url + "/api/" + route).status, 200)
            finally:
                release.set()
                for job in jobs:
                    job.result(timeout=3)
            self.server.deadline = 2
            ready = self.wait_for_audit()
            self.assertTrue(ready["audit"]["complete"])
            self.assertEqual(
                [r["timestamp"] for r in ready["activity"]], list(range(1204, 1004, -1))
            )
            self.assertEqual(self.local_request(), (200, ready))
            self.assertEqual(called.call_count, 1)

    def test_audit_admission(self):
        from polywitness.wallet.collector import collect
        from tests.wallet.fakev2 import ADDRESS, SIBLING, Venue

        audits = self.app.audits
        root = self.app.demo_dir
        for address in (ADDRESS, SIBLING):
            collect(root, address, Venue().client)
        release = threading.Event()
        jobs = []
        try:
            with patch.object(
                self.app, "audit_wallet", side_effect=lambda *_: {} if release.wait(2) else None
            ):
                for address in (ADDRESS, self.app.example):
                    jobs.append(audits.start(self.app, root, address))
                extra = audits.start(self.app, root, SIBLING)
                if extra is not None:
                    jobs.append(extra)
                self.assertIsNone(extra)
                self.assertEqual(self.local_request()[0], 202)
                self.assertEqual(Urllib().request(self.url + "/api/mode").status, 200)
        finally:
            release.set()
            for job in jobs:
                job.result(3)

    def test_wallet_cache_key(self):
        from polywitness.wallet.collector import directory
        from polywitness.wallet.verify import verified_snapshot

        folder = directory(self.app.demo_dir, self.app.example)
        extra = folder / "other.json"
        with patch(
            "polywitness.web.server.verified_snapshot", wraps=verified_snapshot
        ) as called:
            self.wait_for_audit()
            self.wait_for_audit()
            self.assertEqual(called.call_count, 1)
            self.app.fee = 0.02
            self.assertEqual(self.local_request()[0], 200)
            self.assertEqual(called.call_count, 2)
            self.assertEqual(called.call_args.kwargs["default_fee_rate"], 0.02)
            extra.write_bytes(b"{}")
            self.wait_for_audit()
            self.assertEqual(called.call_count, 3)
            extra.unlink()
            self.wait_for_audit()
            self.assertEqual(called.call_count, 4)
            for count, name in enumerate(
                (
                    "combo_positions.json",
                    "events.json",
                    "combo_activity.json",
                    "markets.json",
                    "positions.json",
                    "closed_positions.json",
                    "activity.jsonl",
                    "trades.jsonl",
                    "meta.json",
                ),
                5,
            ):
                path = folder / name
                path.write_bytes(path.read_bytes() + b" ")
                self.assertFalse(self.wait_for_audit()["audit"]["complete"])
                self.assertEqual(called.call_count, count)
            # Simulate a filesystem where all visible timestamps can be restored.
            from polywitness.web.server import manifest

            original = manifest(folder)
            file = folder / "events.json"
            stamp = file.stat()
            file.write_bytes(b"[]\n ")
            os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            with (
                patch("polywitness.web.server.manifest", return_value=original),
                patch("polywitness.wallet.files.manifest", return_value=original),
            ):
                self.wait_for_audit()
            self.assertEqual(called.call_count, 14)

    def test_change_during_audit(self):
        from polywitness.wallet.collector import directory
        from polywitness.wallet.verify import verified_snapshot

        folder = directory(self.app.demo_dir, self.app.example)
        late = folder / "late.json"
        for action in ("create", "remove", "fee", "replace"):
            with self.subTest(action=action):
                self.app.fee = None

                def change(*args, **kwargs):
                    view = verified_snapshot(*args, **kwargs)
                    if action == "create":
                        late.write_bytes(b"[]")
                    elif action == "remove":
                        late.unlink()
                    elif action == "fee":
                        self.app.fee = 0.1
                    else:
                        (folder / "combo_activity.json").write_bytes(b"[{}]")
                    return view

                with patch("polywitness.web.server.verified_snapshot", side_effect=change):
                    self.assertEqual(self.local_request()[0], 202)
                    self.assertFalse(self.app.audits.ready)
        self.assertFalse(self.wait_for_audit()["audit"]["complete"])

    def test_ready_recheck(self):
        from polywitness.wallet.collector import directory
        from polywitness.web import server

        folder = directory(self.app.demo_dir, self.app.example)
        self.wait_for_audit()
        original = server.WalletAudits.compute

        def change(*args):
            reply = original(*args)
            (folder / "closed_positions.json").unlink()
            return reply

        with patch.object(server.WalletAudits, "compute", change):
            self.assertEqual(self.local_request()[0], 202)
        self.assertFalse(self.wait_for_audit()["audit"]["complete"])

    def test_retry_failed_audit(self):
        with patch(
            "polywitness.web.server.verified_snapshot", side_effect=OSError("interrupted")
        ):
            self.assertEqual(self.local_request()[0], 502)
        self.assertFalse(self.app.audits.active)
        self.assertTrue(self.wait_for_audit()["audit"]["complete"])

    def test_wallet_appears_during_summary(self):
        from polywitness.wallet.collector import collect
        from tests.wallet.fakev2 import account

        def appear(address):
            collect(self.app.root, address, account())
            return {}

        with patch.object(self.app.client, "summary", side_effect=appear):
            self.assertEqual(self.lookup()[0], 202)
            status, payload = self.lookup()
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(payload)["audit"]["complete"])

    def test_position_pnl_hint(self):
        with patch.object(self.app.client, "summary", return_value={}):
            status, data = self.lookup()
        self.assertEqual(status, 200)
        self.assertIn(
            "Position PnL excludes rewards, rebates and yield.", json.loads(data)["hint"]
        )

    def test_tape_server_errors(self):
        from polywitness.tape.client import Client

        transport = SimpleNamespace()
        self.app.tape = Client("http://127.0.0.1", transport)
        url = self.url + "/api/tape/health"
        for trouble in (TimeoutError(), ConnectionRefusedError()):
            with self.subTest(trouble=trouble):

                def fail(*args, **kwargs):
                    raise trouble

                transport.request = fail
                reply = Urllib().request(url)
                self.assertIn("tape server did not answer", json.loads(reply.body)["error"])
        transport.request = lambda *a, **kw: Response(503, b"busy", {})
        reply = Urllib().request(url)
        self.assertEqual(reply.status, 503)
        self.assertEqual(json.loads(reply.body), {"error": "busy"})

    def test_dashboard_deadline_waiting_for_tape(self):
        from polywitness.tape.client import Client

        entered, release = threading.Event(), threading.Event()

        def delayed(*args, **kwargs):
            entered.set()
            release.wait(3)
            return Response(200, b'{"assets": 1}', {})

        self.app.tape = Client("http://127.0.0.1", SimpleNamespace(request=delayed))
        self.server.deadline = 0.15
        url = self.url + "/api/tape/health"
        original = Page.answer

        def expired(page, *args, **kwargs):
            # A wait may end just before the deadline, and the caller's own 503 would
            # then be sent. Hold it so the reply always comes from the deadline check.
            while (left := page.expires - time.monotonic()) > 0:
                time.sleep(left)
            return original(page, *args, **kwargs)

        try:
            with patch.object(Page, "answer", expired):
                reply = Urllib().request(url)
            self.assertTrue(entered.is_set())
            self.assertEqual(reply.status, 503)
            self.assertEqual(
                json.loads(reply.body)["error"], "The tape server did not answer in time."
            )
        finally:
            release.set()
        self.assertEqual(Urllib().request(url).json(), {"assets": 1})

    def test_dashboard_deadline_after_tape_answer(self):
        from polywitness.tape.client import Client

        self.server.deadline = 0.2
        original = Page.dispatch
        url = self.url + "/api/tape/health"
        for status, body in (
            (503, b"busy"),
            (500, b"failure"),
            (200, b"{invalid"),
            (200, b'{"assets":1}'),
        ):
            with self.subTest(status=status, body=body):
                reached, release, finished = (
                    threading.Event(),
                    threading.Event(),
                    threading.Event(),
                )

                def hold_after_dispatch(page, app, target):
                    try:
                        return original(page, app, target)
                    finally:
                        reached.set()
                        release.wait(3)
                        finished.set()

                transport = SimpleNamespace(request=lambda *a, **kw: Response(status, body, {}))
                self.app.tape = Client("http://127.0.0.1", transport)
                try:
                    with patch.object(Page, "dispatch", hold_after_dispatch):
                        reply = Urllib().request(url)
                    self.assertTrue(reached.is_set())
                    self.assertEqual(reply.status, 503)
                    self.assertEqual(
                        json.loads(reply.body), {"error": "busy", "reason": "deadline"}
                    )
                finally:
                    release.set()
                    self.assertTrue(finished.wait(3))

    def test_dashboard_deadline_while_decoding_tape_answer(self):
        from polywitness.tape.client import Client

        self.server.deadline = 0.2
        url = self.url + "/api/tape/health"
        for status, body in ((503, b"busy"), (500, b"failure"), (200, b'{"assets":1}')):
            with self.subTest(status=status):
                reached, release, finished = (
                    threading.Event(),
                    threading.Event(),
                    threading.Event(),
                )

                class SlowResponse(Response):
                    def json(self):
                        reached.set()
                        try:
                            release.wait(3)
                            return super().json()
                        finally:
                            finished.set()

                transport = SimpleNamespace(
                    request=lambda *a, **kw: SlowResponse(status, body, {})
                )
                self.app.tape = Client("http://127.0.0.1", transport)
                try:
                    reply = Urllib().request(url)
                    self.assertTrue(reached.is_set())
                    self.assertEqual(reply.status, 503)
                    self.assertEqual(
                        json.loads(reply.body), {"error": "busy", "reason": "deadline"}
                    )
                finally:
                    release.set()
                    self.assertTrue(finished.wait(3))

    def test_dashboard_deadline_after_remote_source_error(self):
        from polywitness.http import RemoteError

        self.server.deadline = 0.2
        original = Page.dispatch
        url = self.url + "/api/tape/health"
        for status in (503, 500):
            with self.subTest(status=status):
                reached, release, finished = (
                    threading.Event(),
                    threading.Event(),
                    threading.Event(),
                )

                def fail(*args):
                    raise RemoteError(Response(status, b"failure", {}))

                def hold_after_dispatch(page, app, target):
                    try:
                        return original(page, app, target)
                    finally:
                        reached.set()
                        release.wait(3)
                        finished.set()

                self.app.tape = SimpleNamespace(get=fail)
                try:
                    with patch.object(Page, "dispatch", hold_after_dispatch):
                        reply = Urllib().request(url)
                    self.assertTrue(reached.is_set())
                    self.assertEqual(
                        json.loads(reply.body), {"error": "busy", "reason": "deadline"}
                    )
                finally:
                    release.set()
                    self.assertTrue(finished.wait(3))

    def test_summary_deadline(self):
        self.server.deadline = 0.18
        timeouts = []

        def slow(url, timeout=10):
            timeouts.append(timeout)
            time.sleep(0.05)
            return Venue().request(url, timeout=timeout)

        self.app.client.bucket = TokenBucket(10000)
        self.app.client.transport.request = slow
        start = time.monotonic()
        status, body = self.lookup()
        self.assertEqual(status, 503)
        self.assertIn(b"deadline", body)
        self.assertLess(time.monotonic() - start, 0.45)
        time.sleep(0.12)
        self.assertTrue(1 <= len(timeouts) <= 4, timeouts)
        self.assertLessEqual(timeouts[0], self.server.deadline)
        self.assertEqual(timeouts, sorted(timeouts, reverse=True))
        for _ in range(8):
            self.assertTrue(self.server.slots.acquire(timeout=0.1))
            self.addCleanup(self.server.slots.release)

    def test_static_page_after_slow_lookups(self):
        self.server.deadline = 0.35
        ready = threading.Barrier(9)
        release = threading.Event()
        calls = []

        def stalled(url, timeout=10):
            calls.append(timeout)
            ready.wait(2)
            release.wait(2)
            return Venue().request(url, timeout=timeout)

        self.app.client.bucket = TokenBucket(10000, 1000)
        self.app.client.transport.request = stalled
        with ThreadPoolExecutor(8) as pool:
            jobs = [pool.submit(self.lookup) for _ in range(8)]
            try:
                ready.wait(2)
                start = time.monotonic()
                while (page := Urllib().request(self.url + "/")).status == 503:
                    self.assertLess(time.monotonic() - start, self.server.deadline + 0.25)
                    time.sleep(0.01)
                self.assertLess(time.monotonic() - start, self.server.deadline + 0.25)
                self.assertEqual(page.status, 200)
                self.assertEqual([job.result(1)[0] for job in jobs], [503] * 8)
                self.assertEqual(Urllib().request(self.url + "/api/mode").status, 200)
                self.assertEqual(self.lookup()[0], 503)
                self.assertEqual(len(calls), 8)
            finally:
                release.set()

    def test_trickle_deadline(self):
        self.check_trickle(headers=False)

    def test_trickle_header(self):
        self.check_trickle(headers=True)

    def check_trickle(self, headers):
        release = threading.Event()
        finished = threading.Condition()
        outcomes = []
        active = set()
        peaks = []

        class Trickle(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                try:
                    if headers:
                        self.wfile.write(b"HTTP/1.0 200 OK\r\nX-Partial: ")
                    else:
                        self.send_response(200)
                        self.send_header("Content-Length", "82")
                        self.end_headers()
                        self.wfile.write(b"[")
                    for _ in range(80):
                        if release.wait(0.03):
                            return
                        self.wfile.write(b"x" if headers else b" ")
                    self.wfile.write(b"\r\nContent-Length: 2\r\n\r\n[]" if headers else b"]")
                except OSError:
                    pass

        class Upstream(ThreadingHTTPServer):
            request_queue_size = 32

        upstream = Upstream(("127.0.0.1", 0), Trickle)
        self.addCleanup(upstream.server_close)
        self.addCleanup(upstream.shutdown)
        self.addCleanup(release.set)
        threading.Thread(target=upstream.serve_forever, args=(0.01,), daemon=True).start()
        url = f"http://127.0.0.1:{upstream.server_port}/"

        def request(path, timeout=10):
            with finished:
                active.add(threading.current_thread())
                peaks.append(len(active))
            try:
                return Urllib().request(url, timeout=timeout)
            except TimeoutError:
                with finished:
                    outcomes.append("timeout")
                raise
            finally:
                with finished:
                    active.remove(threading.current_thread())
                    finished.notify_all()

        self.server.deadline = 0.30
        self.app.client.bucket = TokenBucket(10000, 1000)
        self.app.client.transport.request = request
        with ThreadPoolExecutor(8) as pool:
            for _ in range(3):
                replies = list(pool.map(lambda _: self.lookup(), range(8)))
                self.assertTrue(all(s == 503 and b"deadline" in b for s, b in replies), replies)
                with finished:
                    finished.wait_for(lambda: not active, timeout=0.1)
        self.assertLessEqual(max(peaks), 8)
        self.assertEqual(len(outcomes), 24)
        self.assertFalse(active)
        for _ in range(8):
            self.assertTrue(self.app.workers.acquire(timeout=0.1))
        for _ in range(8):
            self.app.workers.release()
        self.assertEqual(Urllib().request(self.url + "/api/mode").status, 200)

    def check_connect_wave(self, url):
        self.server.deadline = 0.5
        self.app.client.bucket = TokenBucket(10000, 1000)
        self.app.client.transport.request = lambda path, timeout: Urllib().request(
            url, timeout=timeout
        )
        start = time.monotonic()
        with ThreadPoolExecutor(8) as pool:
            replies = list(pool.map(lambda _: self.lookup(), range(8)))
        self.assertTrue(all(s == 503 and b"deadline" in b for s, b in replies), replies)
        self.assertLess(time.monotonic() - start, 1.25)
        for permits in (self.app.workers, self.app.running):
            for _ in range(8):
                self.assertTrue(permits.acquire(timeout=0.15), "expired connect held a permit")
                self.addCleanup(permits.release)

    def test_stalled_resolution(self):
        self.check_stalled_setup(secure=False)

    def test_stalled_trust_setup(self):
        self.check_stalled_setup(secure=True)

    def check_stalled_setup(self, *, secure):
        release = threading.Event()
        finished = threading.Event()
        entered = threading.Event()
        original = socket.getaddrinfo
        context = ssl.create_default_context() if secure else None
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            listener.listen(16)

            def stall():
                entered.set()
                release.wait(3)
                finished.set()

            def resolve(host, service, *args, **kwargs):
                if service == port:
                    stall()
                return original(host, service, *args, **kwargs)

            def prepare():
                stall()
                return context

            if secure:
                setup = patch.object(ssl, "create_default_context", prepare)
                scheme = "https"
            else:
                setup = patch.object(socket, "getaddrinfo", resolve)
                scheme = "http"
            with setup:
                try:
                    self.check_connect_wave(f"{scheme}://127.0.0.1:{port}/")
                    self.assertTrue(entered.is_set())
                    self.assertFalse(finished.is_set())
                finally:
                    release.set()
                    self.assertTrue(finished.wait(1))
            listener.settimeout(0.15)
            with self.assertRaises(TimeoutError):
                late, _ = listener.accept()
                late.close()

    def test_stalled_handshakes(self):
        # Load the system roots before the timed wave. Each real socket must
        # reach the stalled handshake. Slow trust setup is tested separately.
        context = ssl.create_default_context()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(16)
            listener.settimeout(2)
            accepted = []

            def accept():
                for _ in range(8):
                    conn, _ = listener.accept()
                    accepted.append(conn)

            with ThreadPoolExecutor(1) as pool:
                task = pool.submit(accept)
                try:
                    port = listener.getsockname()[1]
                    with patch.object(ssl, "create_default_context", lambda: context):
                        self.check_connect_wave(f"https://127.0.0.1:{port}/")
                    task.result(2)
                    self.assertEqual(len(accepted), 8)
                    for conn in accepted:
                        conn.settimeout(0.5)
                        self.assertTrue(conn.recv(4096))
                finally:
                    for conn in accepted:
                        conn.close()

    def test_full_connect_backlog(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            for _ in range(8):
                try:
                    conn = socket.create_connection(listener.getsockname(), timeout=0.1)
                except TimeoutError:
                    break
                self.addCleanup(conn.close)
            else:
                self.skipTest("listener backlog did not saturate")
            port = listener.getsockname()[1]
            self.check_connect_wave(f"http://127.0.0.1:{port}/")

    def test_worker_start_failure(self):
        original = threading.Thread.start

        def fail_dispatch(thread):
            if thread.name.endswith("(work)"):
                raise RuntimeError("no worker")
            original(thread)

        with patch.object(threading.Thread, "start", fail_dispatch):
            self.assertEqual(self.lookup()[0], 502)
        self.assertEqual(Urllib().request(self.url + "/api/tape/health").status, 200)
        for permits in (self.app.workers, self.app.running):
            for _ in range(8):
                self.assertTrue(permits.acquire(timeout=0.1))
                self.addCleanup(permits.release)

    def test_late_worker_cannot_reply(self):
        self.server.deadline = 30
        elapsed = 7
        started = int(time.monotonic())
        readings = iter((started, started + elapsed))
        clock = SimpleNamespace(monotonic=lambda: next(readings, started + elapsed))
        expire = threading.Event()
        release = threading.Event()
        entered = threading.Event()
        done = threading.Event()
        timeouts = []
        self.app.workers = threading.BoundedSemaphore(1)

        class DeadlineFuture(Future):
            def result(self, timeout=None):
                timeouts.append(timeout)
                # Start a real timed wait after the test sees the occupied slot.
                if not expire.wait(10):
                    raise AssertionError("test did not release the deadline wait")
                return super().result(timeout=0.05)

        def stalled(url, timeout=10):
            entered.set()
            release.wait()
            done.set()
            return Venue().request(url, timeout=timeout)

        self.app.client.transport.request = stalled
        with (
            patch("polywitness.web.server.time", clock),
            patch("polywitness.web.server.Future", DeadlineFuture),
            ThreadPoolExecutor(1) as pool,
        ):
            job = pool.submit(self.lookup, 15)
            try:
                self.assertTrue(entered.wait(10))
                self.assertEqual(Urllib().request(self.url + "/api/mode").status, 503)
                expire.set()
                status, body = job.result(10)
                self.assertEqual(status, 503)
                self.assertEqual(json.loads(body)["reason"], "deadline")
                self.assertEqual(len(timeouts), 1)
                timeout = timeouts[0]
                self.assertIn(type(timeout), (int, float))
                self.assertGreaterEqual(timeout, 0)
                self.assertLessEqual(timeout, self.server.deadline)
                self.assertEqual(timeout, self.server.deadline - elapsed)
                self.assertFalse(done.is_set())
                self.assertEqual(Urllib().request(self.url + "/api/mode").status, 200)
            finally:
                expire.set()
                release.set()
        self.assertTrue(done.wait(10))
        self.assertTrue(self.app.workers.acquire(timeout=10))
        self.assertFalse(self.app.workers.acquire(blocking=False))
        self.app.workers.release()

    def test_summary_skips_retry(self):
        self.app.client.sleep = lambda delay: self.fail("dashboard must not retry")
        with patch.object(
            self.app.client.transport,
            "request",
            return_value=Response(429, b"busy", {"Retry-After": "900"}),
        ) as send:
            status, body = self.lookup()
        self.assertEqual(status, 502)
        self.assertIn(b"429", body)
        self.assertEqual(send.call_count, 1)

        self.app.client.bucket = TokenBucket(10000)
        with patch.object(
            self.app.client.transport, "request", side_effect=Venue().request
        ) as send:
            self.assertEqual(self.lookup()[0], 200)
        self.assertEqual(send.call_count, 10)

    def test_deadline_during_bucket_wait(self):
        self.server.deadline = 0.08
        self.app.client.bucket = TokenBucket(0.01)
        self.app.client.bucket.take()
        with patch.object(self.app.client.transport, "request") as send:
            self.assertEqual(self.lookup()[0], 503)
            for _ in range(8):
                self.assertTrue(self.app.workers.acquire(timeout=0.25))
                self.addCleanup(self.app.workers.release)
            send.assert_not_called()

    def test_offline_depth_limits(self):
        self.app.demo = True
        for route in ("book", "book_at"):
            for levels in (-1, 0, 10001):
                url = f"{self.url}/api/tape/{route}?asset=1&t=100&levels={levels}"
                self.assertEqual(Urllib().request(url).status, 400)

    def test_recording_range_uses_first_and_last_rows(self):
        from polywitness.tape.client import Recording
        from polywitness.tape.recorder import append, segment

        root = self.app.root / "bounds"
        self.app.tape = Recording(root)
        start, end = 3600123, 7200001
        for t in (start, end):
            append(segment(root, t), [dict(v=FORMAT_VERSION, t=t, type="watermark")])
        reply = Urllib().request(self.url + "/api/tape/health")
        self.assertEqual(reply.status, 200)
        self.assertEqual((reply.json()["first_ms"], reply.json()["last_ms"]), (start, end))

    def test_cold_catalogue_outlives_request(self):
        import gzip

        from polywitness.tape.client import Recording
        from polywitness.tape.recorder import segment

        source = self.app.tape = Recording(self.app.root / "long")
        path = segment(source.root, 0)
        path.parent.mkdir(parents=True)
        with gzip.open(path, "wb", compresslevel=1) as out:
            out.write((b'{"v":%d,"t":42,"type":"watermark"}\n' % FORMAT_VERSION) * 150000)
        self.server.deadline = 0.05
        url = self.url + "/api/tape/health"
        finished = threading.Event()
        original = source.index

        def scan():
            original()
            finished.set()

        with patch.object(source, "index", side_effect=scan) as indexing:
            self.assertEqual(Urllib().request(url).status, 503)
            self.assertTrue(finished.wait(4), "cold scan discarded its progress")
            reply = Urllib().request(url)
            self.assertEqual(reply.status, 200)
            self.assertEqual(reply.json()["last_ms"], 42)
            self.assertEqual(indexing.call_count, 1)

    def test_trade_and_version_errors(self):
        from polywitness.tape.client import Recording
        from polywitness.tape.recorder import append, segment

        trade = dict(
            v=FORMAT_VERSION,
            t=1,
            type="event",
            asset="1",
            event=dict(kind="last_trade_price", price=0.5, size=1),
            session="s",
            bba=None,
            state="ok",
            previous="ok",
        )
        for row, reason in (
            (trade, "invalid_recording"),
            (dict(v=FORMAT_VERSION + 1, t=1, type="watermark"), "format_version"),
        ):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as tmp:
                path = segment(Path(tmp) / "archive", 0)
                append(path, [row])
                self.app.tape = Recording(tmp)
                for route in ("trades?asset=1", "health", "trades?asset=2"):
                    response = Urllib().request(self.url + "/api/tape/" + route)
                    self.assertEqual(response.status, 502)
                    data = json.loads(response.body)
                    if reason == "format_version":
                        self.assertEqual(data.get("reason"), reason)
                        self.assertIn("new folder", data["error"])
                    else:
                        self.assertEqual(data, dict(error=reason))
