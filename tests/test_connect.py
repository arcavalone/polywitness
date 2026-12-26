"""Local ES256 fixtures. No network or enrolled phone."""

import hashlib
import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection

from polywitness.connect.phone import Store

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    from polywitness.connect.session import Denied, Session
    from polywitness.connect.unlock import decode, encode
except ModuleNotFoundError as exc:
    if exc.name != "cryptography" or os.getenv("CI"):
        raise
    Session = None


@unittest.skipUnless(Session, "requires the optional cryptography extra")
class Connection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.t = 0
        self.origin = "http://localhost"
        self.s = self.window()
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.code = self.s.pair()
        self.reg = self.s.options()["challenge"]

    def window(self):
        return Session(lambda: self.t, 900, self.store, "localhost", self.origin)

    def proof(
        self,
        c,
        *,
        create=False,
        rp="localhost",
        origin=None,
        flags=5,
        counter=1,
        kind=None,
        key=None,
        cross=False,
    ):
        info = dict(
            type=kind or ("webauthn.create" if create else "webauthn.get"),
            challenge=c,
            origin=origin or self.origin,
            crossOrigin=cross,
        )
        client = json.dumps(info).encode()
        auth = (
            hashlib.sha256(rp.encode()).digest()
            + bytes([flags | (64 if create else 0)])
            + counter.to_bytes(4, "big")
        )
        data = dict(client=encode(client), id=encode(b"demo"))
        if create:
            auth += bytes(16) + bytes([0, 4]) + b"demo" + b"fixture"
            data["spki"] = encode(
                self.key.public_key().public_bytes(
                    serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
                )
            )
        else:
            data["sig"] = encode(
                (key or self.key).sign(
                    auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256())
                )
            )
        data["auth"] = encode(auth)
        return data

    def pair(self):
        m = self.s.register(self.code, self.proof(self.reg, create=True))
        self.assertIsNone(self.store.load())
        self.s.confirm(m)
        self.assertIsNone(self.store.load())

    def test_registration(self):
        self.assertNotEqual(self.code, self.reg)
        for c in [self.code, "bad"]:
            with self.assertRaises(Denied):
                self.s.register(self.code, self.proof(c, create=True))
        self.pair()
        self.store.delete()
        self.assertIsNone(self.store.load())

    def test_code_limit(self):
        for invalid in (None, 1234567890, "", "1" * 9, "1" * 11, "a" * 10, "１" * 10):
            with self.assertRaises(Denied):
                self.s.register(invalid, {})
        self.assertEqual(self.s.failures, 0)
        wrong = f"{(int(self.code) + 1) % 10**10:010d}"
        for _ in range(99):
            with self.assertRaises(Denied):
                self.s.register(wrong, {})
        self.assertEqual(self.s.code, self.code)
        with self.assertRaises(Denied):
            self.s.register(wrong, {})
        self.assertIsNone(self.s.code)
        code = self.s.pair()
        challenge = self.s.options()["challenge"]
        data = self.proof(challenge, create=True)
        self.s.register(code, data)
        with self.assertRaises(Denied):
            self.s.register(code, data)

    def test_confirmation(self):
        self.s.register(self.code, self.proof(self.reg, create=True))
        with self.assertRaises(Denied):
            self.s.confirm("wrong")
        self.assertIsNone(self.store.load())

    def test_bad_unlock(self):
        self.pair()
        c = self.s.options()["challenge"]
        for args in [
            dict(origin="null"),
            dict(rp="other"),
            dict(flags=1),
            dict(flags=4),
            dict(cross=True),
            dict(kind="bad"),
            dict(counter=0),
            dict(counter=1),
            dict(key=ec.generate_private_key(ec.SECP256R1())),
        ]:
            with self.subTest(args=args), self.assertRaises(Denied):
                self.s.login(c, self.proof(c, **(dict(counter=2) | args)))
        good = self.proof(c, counter=2)
        self.assertEqual(
            encode(decode(c, 72)), json.loads(decode(good["client"], 4096))["challenge"]
        )
        for change in [dict(id="bad"), dict(client="A" * 9000), dict(sig=""), dict(auth="bad")]:
            with self.assertRaises(Denied):
                self.s.login(c, good | change)
        with self.assertRaises(Denied):
            self.window().login(c, good)
        self.s.login(c, good)
        with self.assertRaises(Denied):
            self.s.login(c, self.proof(c, counter=3))
        c = self.s.options()["challenge"]
        self.t += 30
        with self.assertRaises(Denied):
            self.s.login(c, self.proof(c, counter=3))

    def test_limits(self):
        self.pair()
        c = self.s.options()["challenge"]
        for _ in range(60):
            self.s.options()
            with self.assertRaises(Denied):
                self.s.login(c, {})
        token = self.s.login(c, self.proof(c, counter=2))
        for _ in range(60):
            self.s.finish(self.s.begin(token)[0])
        with self.assertRaises(Denied):
            self.s.begin(token)
        self.s.close(token)
        with self.assertRaises(Denied):
            self.s.heartbeat(token)

    def test_timeout(self):
        self.pair()
        c = self.s.options()["challenge"]
        token = self.s.login(c, self.proof(c, counter=2))
        ticket, _ = self.s.begin(token)
        self.s.begin(token)
        self.t = 11
        self.s.begin(token)
        with self.assertRaises(Denied):
            self.s.finish(ticket)
        self.t = 30
        with self.assertRaises(Denied):
            self.s.heartbeat(token)
        self.t = 900
        self.s.tick()
        self.assertTrue(self.s.ended)

    def test_http(self):
        from polywitness.connect.server import HEADERS, adapter

        class Demo:
            def reply(self, *args):
                return 200, b"{}", "application/json"

        with adapter(
            Demo(),
            self.s,
            "localhost",
            self.origin,
            files={"/": (b"demo", "text/html")},
            paths={"/api/overview"},
        ) as srv:
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()

            def post(route, data=None, status=200, method="POST", **headers):
                from contextlib import closing

                with closing(HTTPConnection("127.0.0.1", srv.server_port, timeout=5)) as c:
                    c.request(
                        method,
                        route,
                        json.dumps(data or {}),
                        {
                            "Host": "localhost",
                            "Origin": self.origin,
                            "Content-Type": "application/json",
                        }
                        | headers,
                    )
                    r = c.getresponse()
                    body = r.read()
                    self.assertEqual(r.status, status, body)
                    for name, value in HEADERS.items():
                        self.assertEqual(r.headers.get(name), value)
                    return json.loads(body) if body else None

            try:
                req = dict(path="/api/overview", params={}, wallet="")
                post("/call", req, 401, **{"Tailscale-User-Login": "demo"})
                post("/call", req, 400, Host="localhost:123")
                post("/call", req, 400, Origin="null")
                post("/call", req, 400, **{"Content-Type": "text/plain"})
                post("/options", status=400, method="GET")
                post("/options", {"extra": 1}, 400)
                from polywitness.connect.server import FIELDS

                for route in ("/register", "/unlock"):
                    for field in FIELDS[route]:
                        for invalid in [None, {}, [], 42, False]:
                            data = dict.fromkeys(FIELDS[route], "")
                            data[field] = invalid
                            post(route, data, 400)
                reg = post("/options")["challenge"]
                m = post("/register", dict(code=self.code, **self.proof(reg, create=True)))[
                    "match"
                ]
                self.assertNotIn("id", post("/options"))
                self.s.confirm(m)
                challenge = post("/options")["challenge"]
                for _ in range(32):
                    post("/options")
                signed = dict(challenge=challenge, **self.proof(challenge, counter=2))
                post("/unlock", signed | {"id": "other"}, 401)
                auth = {"X-Polywitness-Session": post("/unlock", signed)["token"]}
                post("/heartbeat", status=204, **auth)
                post("/call", req | {"path": "/collect/start"}, 404, **auth)
                for _ in range(59):
                    post("/call", req, **auth)
                post("/call", req, 429, **auth)
                post("/close", status=204, **auth)
                post("/call", req, 401, **auth)
                self.s.end()
                post("/options", status=410)
            finally:
                srv.shutdown()
                thread.join()

    def test_bad_record(self):
        self.pair()
        challenge = self.s.options()["challenge"]
        self.store.path.write_bytes(b"{}")
        with self.assertRaises(Denied) as exc:
            self.s.login(challenge, self.proof(challenge, counter=2))
        self.assertEqual(exc.exception.status, 410)
        self.assertTrue(self.s.ended)
        with self.assertRaisesRegex(ValueError, "Invalid phone record"):
            self.window()

    def test_failed_save(self):
        from unittest.mock import patch

        match = self.s.register(self.code, self.proof(self.reg, create=True))
        self.s.confirm(match)
        c = self.s.options()["challenge"]
        with patch.object(self.store, "save", side_effect=OSError), self.assertRaises(Denied):
            self.s.login(c, self.proof(c, counter=2))
        self.assertTrue(self.s.ended)
        self.assertIsNone(self.store.load())

    def test_read_deadline(self):
        import socket

        from polywitness.connect.server import adapter

        with adapter(None, self.s, "localhost", self.origin, files={}, paths=set()) as srv:
            srv.read_seconds = 0.2
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                with socket.create_connection(srv.server_address, timeout=2) as client:
                    client.sendall(b"GET / HTTP/1.1\r\n")
                    try:
                        self.assertEqual(client.recv(1), b"")
                    except ConnectionResetError:
                        pass
            finally:
                srv.shutdown()
                thread.join()

    def test_brief_record_lock(self):
        from unittest.mock import patch

        self.pair()
        c = self.s.options()["challenge"]
        key = self.s.login(c, self.proof(c, counter=2))
        with patch.object(self.store, "load", side_effect=[PermissionError(), self.s.phone]):
            self.s.heartbeat(key)
        self.store.delete()
        with self.assertRaises(Denied):
            self.s.heartbeat(key)
        self.assertTrue(self.s.ended)

    def test_absolute_and_idle(self):
        self.s = Session(lambda: self.t, 3600, self.store, "localhost", self.origin)
        self.code = self.s.pair()
        self.reg = self.s.options()["challenge"]
        self.pair()
        c = self.s.options()["challenge"]
        key = self.s.login(c, self.proof(c, counter=2))
        for self.t in range(10, 300, 10):
            self.s.heartbeat(key)
        self.t = 300
        with self.assertRaises(Denied):
            self.s.heartbeat(key)
        c = self.s.options()["challenge"]
        key = self.s.login(c, self.proof(c, counter=3))
        for self.t in range(310, 2100, 10):
            self.s.heartbeat(key)
            self.s.finish(self.s.begin(key)[0])
        self.t = 2100
        with self.assertRaises(Denied):
            self.s.heartbeat(key)

    def test_concurrent(self):
        from concurrent.futures import ThreadPoolExecutor

        self.pair()
        c = self.s.options()["challenge"]
        proof = self.proof(c, counter=2)

        def attempt():
            try:
                return self.s.login(c, proof)
            except Denied:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: attempt(), range(2)))
        self.assertEqual(results.count(None), 1)
        self.s.heartbeat(next(v for v in results if v))

    def test_registration_fields(self):
        from cryptography.hazmat.primitives.asymmetric import rsa

        from polywitness.connect.unlock import register

        proof = self.proof(self.reg, create=True)
        for bad in [
            dict(id="other"),
            dict(auth="AA"),
            dict(client=encode(b"[]")),
            dict(client=encode(bytes([255]))),
            dict(client=encode(b"x")),
        ]:
            with self.assertRaises(ValueError):
                register(proof | bad, "localhost", self.origin, self.reg)
        for key in [
            ec.generate_private_key(ec.SECP384R1()),
            rsa.generate_private_key(65537, 2048),
        ]:
            bad = encode(
                key.public_key().public_bytes(
                    serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
                )
            )
            with self.assertRaises(ValueError):
                register(proof | dict(spki=bad), "localhost", self.origin, self.reg)
        for args in [
            dict(flags=1),
            dict(flags=4),
            dict(rp="other"),
            dict(cross=True),
            dict(origin=self.origin + ":8123"),
            dict(kind="webauthn.get"),
        ]:
            with self.assertRaises(ValueError):
                register(
                    self.proof(self.reg, create=True, **args),
                    "localhost",
                    self.origin,
                    self.reg,
                )

    def test_client_context(self):
        self.pair()
        c = self.s.options()["challenge"]
        proof = self.proof(c, counter=2)
        info = json.loads(decode(proof["client"], 4096))
        auth = bytearray(decode(proof["auth"], 4096))
        auth[32] |= 8
        for bad in [
            self.proof(c, origin=self.origin + ":8123", counter=2),
            self.proof(c, create=True),
            dict(client=encode(json.dumps(info | {"topOrigin": self.origin}).encode())),
            dict(auth=encode(auth)),
            dict(auth="AA"),
            dict(client=encode(b"[]")),
            dict(client=encode(bytes([255]))),
        ]:
            with self.assertRaises(Denied):
                self.s.login(c, proof | bad)
        with self.assertRaises(Denied):
            self.s.login(self.reg, self.proof(self.reg, counter=2))

    def test_zero_counter(self):
        self.s.confirm(self.s.register(self.code, self.proof(self.reg, create=True, counter=0)))
        c = self.s.options()["challenge"]
        self.s.login(c, self.proof(c, counter=0))

    def test_provisional(self):
        self.pair()
        self.t = 90
        self.s.tick()
        self.assertIsNone(self.s.phone)
        self.assertIsNone(self.store.load())
        self.code = self.s.pair()
        self.reg = self.s.options()["challenge"]
        self.pair()
        c = self.s.options()["challenge"]
        self.s.login(c, self.proof(c, counter=2))
        self.assertEqual(self.window().phone, self.s.phone)

    def test_end_during_pairing(self):
        self.pair()
        self.s.end()
        self.assertIsNone(self.s.phone)
        self.assertIsNone(self.store.load())

    def test_pairing_notice_on_shutdown(self):
        import contextlib
        import io
        from unittest.mock import Mock

        from polywitness.connect.command import run_window

        for case in ("window", "timeout", "manual", "verified", "previous"):
            with self.subTest(case=case):
                self.t = 0
                self.store.delete()
                self.s = self.window()
                self.code = self.s.pair()
                self.reg = self.s.options()["challenge"]
                self.pair()
                if case in ("verified", "previous"):
                    c = self.s.options()["challenge"]
                    self.s.login(c, self.proof(c, counter=2))
                if case == "previous":
                    self.s.end()
                    self.s = self.window()
                saved = self.store.load()

                def stop(timeout):
                    if case in ("window", "timeout", "previous"):
                        self.t = 90 if case == "timeout" else 900
                        self.s.tick()
                    return "end"

                events = Mock()
                events.get.side_effect = stop
                with contextlib.redirect_stdout(io.StringIO()) as log:
                    run_window(None, self.s, Mock(), Mock(), events)
                self.assertEqual(self.store.load(), saved)
                self.assertEqual(saved is None, case not in ("verified", "previous"))
                self.assertEqual(
                    log.getvalue().count("Pairing did not finish."), int(saved is None)
                )

    def test_blocked_output(self):
        self.check_blocked_output(early=False)

    def test_early_end_with_blocked_output(self):
        self.check_blocked_output(early=True)

    def check_blocked_output(self, early):
        import queue
        import sys
        import time
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import Mock, patch

        from polywitness.connect import command
        from polywitness.connect.lifetime import Foreground
        from polywitness.connect.serve import Serve

        s = self.window()
        s.now = time.monotonic
        s.until = s.now() + (30 if early else 3)
        run = Mock()
        run.status.return_value = {}
        share = Serve(run)
        share.origin = self.origin
        stand = f"import time; print('{share.origin}', flush=True)\nfor _ in range(400): time.sleep(.05)"
        run.launch.side_effect = lambda args, **kw: Foreground(
            [sys._base_executable, "-c", stand], **kw
        )
        blocked = threading.Event()
        reader, writer = os.pipe()

        def output(text, *args, **kwargs):
            if "minutes remaining" in text and not blocked.is_set():
                blocked.set()
                try:
                    os.write(writer, b"x" * 1048576)
                except BrokenPipeError:
                    pass

        events = queue.Queue()
        with patch.object(command, "print", output, create=True), ThreadPoolExecutor(1) as pool:
            task = pool.submit(command.run_window, None, s, share, Mock(), events)
            try:
                self.assertTrue(blocked.wait(5))
                guard = share.process.child
                limit = s.until + 2
                if early:
                    self.assertIsNone(guard.poll())
                    s.end()
                    limit = time.monotonic() + 8
                while (guard.poll() is None or not s.ended) and time.monotonic() < limit:
                    time.sleep(0.05)
                self.assertIsNotNone(guard.poll())
                self.assertTrue(s.ended)
                self.assertFalse(task.done())
            finally:
                events.put("end")
                os.close(reader)
                os.close(writer)
            task.result(timeout=8)

    def test_terminal(self):
        import contextlib
        import io
        from unittest.mock import Mock

        from polywitness.connect.command import terminal

        self.s = self.window()

        def steps():
            self.t = 91
            yield "pair"
            self.assertIsNotNone(self.s.code)
            self.s.register(self.s.code, self.proof(self.s.registration, create=True))
            yield ""
            yield "no"
            yield "pair"
            match = self.s.register(self.s.code, self.proof(self.s.registration, create=True))
            yield ""
            yield match
            self.assertNotIn(match, log.getvalue())
            self.assertNotIn("Paired.", log.getvalue())
            c = self.s.options()["challenge"]
            self.s.login(c, self.proof(c, counter=2))
            yield ""
            yield "end"

        events = Mock()
        events.get.side_effect = steps()
        with contextlib.redirect_stdout(io.StringIO()) as log:
            terminal(self.s, Mock(), threading.Event(), events)
        self.assertIn("Pairing refused.", log.getvalue())
        self.assertIn("Paired.", log.getvalue())

    def test_wrong_host(self):
        self.pair()
        c = self.s.options()["challenge"]
        self.s.login(c, self.proof(c, counter=2))
        with self.assertRaisesRegex(ValueError, "--forget"):
            Session(lambda: self.t, 900, self.store, "other.invalid", self.origin)
