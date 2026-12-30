"""The phone's page and replies, with a stand-in for the adapter on a loopback socket."""

import http.client
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler
from importlib.resources import files
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from polywitness import cli
from polywitness.http import Urllib
from polywitness.tape.api import Server
from polywitness.web import server
from polywitness.web.server import PHONE_PATHS, Dashboard, Page, phone_files
from tests import FLAGS, test_packaging
from tests.test_hygiene import ROOT
from tests.test_overview import live_venue
from tests.wallet.fakev2 import ADDRESS

STATIC = "src/polywitness/web/static/"
JSON = "application/json"
FIELDS = {
    "/options": set(),
    "/register": {"code", "id", "client", "auth", "spki"},
    "/unlock": {"challenge", "id", "client", "auth", "sig"},
    "/heartbeat": set(),
    "/close": set(),
    "/call": {"path", "params", "wallet"},
}
ERRORS = {
    400: ("bad_request", "Invalid request."),
    401: ("locked", "Unlock your phone again."),
    404: ("closed", "Unavailable."),
    410: ("ended", "The computer ended this window."),
    429: ("busy", "Wait a moment and try again."),
}


def built():
    """Build the page from the text a planted fault may have changed."""

    def read(name):
        if name.endswith(".png"):
            return b"icon"
        return test_packaging.content(STATIC + name).encode()

    with patch.object(server, "static", side_effect=read):
        return phone_files()


class Refused(Exception):
    pass


class Phone:
    """The adapter's side of the contract, without its signature checks."""

    challenge = "Y2hhbGxlbmdl"

    def __init__(self, demo, live):
        self.apps = {True: demo, False: live}
        self.reset()

    def reset(self, paired=True, demo=True):
        self.id = "cGhvbmUtMQ" if paired else None
        self.app = self.apps[demo]
        self.open, self.ended = not paired, False
        self.candidate = self.token = None
        self.sessions = 0
        self.once = None

    def test(self, do, **options):
        if do == "reset":
            self.reset(**options)
        elif do == "confirm":
            self.id, self.open = self.candidate, False
        elif do in ("refuse", "forget"):
            self.id, self.open = None, False
        elif do == "other":
            self.id = "b3RoZXI"
        elif do == "end":
            self.ended = True
        elif do == "lock":
            self.token = None
        elif do == "sample":
            deadline = time.monotonic() + 8
            return json.loads(self.app.reply("/api/overview", {}, "", deadline)[1])
        else:
            self.once = do
        return {}

    def answer(self, path, data, token):
        if self.ended:
            raise Refused(410)
        if path not in FIELDS:
            raise Refused(404)
        if data.keys() != FIELDS[path]:
            raise Refused(400)
        if path == "/options":
            if self.id:
                return dict(challenge=self.challenge, id=self.id)
            if not self.open:
                raise Refused(404)
            return dict(challenge=self.challenge)
        if path == "/register":
            if data["code"] != "0123456789" or data["client"] != "WTJoaGJHeGxibWRs":
                raise Refused(401)
            self.candidate = data["id"]
            return dict(match="1a2b3c4d")
        once, self.once = self.once, None
        if path == "/unlock":
            if once == "deny" or (data["id"], data["challenge"]) != (self.id, self.challenge):
                raise Refused(401)
            self.once = once
            self.sessions += 1
            self.token = f"token-{self.sessions}"
            return dict(token=self.token, expires_in=900)
        if once == "lock-next":
            self.token = None
        if not token or token != self.token:
            raise Refused(401)
        if once == "busy":
            raise Refused(429)
        if path == "/close":
            self.token = None
        if path != "/call":
            return None
        return self.app.reply(
            data["path"], data["params"], data["wallet"], time.monotonic() + 8
        )


class Adapter(BaseHTTPRequestHandler):
    @classmethod
    def check(cls):
        pass

    def log_message(self, *args):
        pass

    def finish_with(self, status, body, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        found = self.server.files.get(self.path)
        self.finish_with(*((200, *found) if found else (404, b"{}", JSON)))

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        phone = self.server.api
        if self.path == "/test":
            return self.finish_with(200, json.dumps(phone.test(**data)).encode(), JSON)
        try:
            origin = "http://" + self.headers["Host"]
            if (self.headers["Content-Type"], self.headers["Origin"]) != (JSON, origin):
                raise Refused(400)
            answer = phone.answer(self.path, data, self.headers["X-Polywitness-Session"])
        except Refused as exc:
            reason, message = ERRORS[exc.args[0]]
            answer = dict(error=message, reason=reason)
            return self.finish_with(exc.args[0], json.dumps(answer).encode(), JSON)
        if answer is None:
            self.send_response(204)
            return self.end_headers()
        if isinstance(answer, dict):
            answer = 200, json.dumps(answer).encode(), JSON
        self.finish_with(*answer)


class Base(unittest.TestCase):
    def dashboard(self, demo=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = Dashboard(Path(tmp.name), tmp.name, demo=demo)
        if not demo:
            self.venue = live_venue()
            app.client = self.venue.client
        return app

    def serve(self, app, handler):
        found = Server(("127.0.0.1", 0), app, handler=handler)
        self.addCleanup(found.server_close)
        self.addCleanup(found.shutdown)
        threading.Thread(target=found.serve_forever, args=(0.01,), daemon=True).start()
        return found


class Screens(Base):
    @unittest.skipUnless(shutil.which("node"), "Phone behavior checks use Node.js")
    def check(self, name):
        pages = built()
        found = self.serve(Phone(self.dashboard(), self.dashboard(False)), Adapter)
        found.files = pages
        text = {k: v[0].decode() for k, v in pages.items() if k != "/icon.png"}
        url = f"http://127.0.0.1:{found.server_port}"
        result = subprocess.run(
            ["node", str(ROOT / "tests" / "phone.cjs"), name],
            input=json.dumps(dict(url=url, files=text)).encode(),
            capture_output=True,
            timeout=60,
            creationflags=FLAGS,
        )
        errors = result.stderr.decode("utf8", "replace")
        if result.returncode and "AssertionError [ERR_ASSERTION]" not in errors:
            raise RuntimeError(errors)
        self.assertEqual(result.returncode, 0, errors)
        self.assertIn(b"Phone behavior passed", result.stdout)


for _name in re.findall(
    r"^  async (\w+)\(\) \{", (ROOT / "tests/phone.cjs").read_text(encoding="utf8"), re.M
) + ["page"]:
    setattr(Screens, "test_" + _name, lambda self, name=_name: self.check(name))


class Files(Base):
    def test_desktop_script(self):
        import hashlib
        from base64 import b64encode

        script = (
            test_packaging.content(STATIC + "index.html")
            .split("<script>\n")[1]
            .split("</script>")[0]
        )
        original = re.sub(r"^// (?:end )?desktop only\n", "", script, flags=re.M)
        self.assertEqual(
            b64encode(hashlib.sha256(original.encode()).digest()).decode(),
            "KCakHQJn8hInuyBj9nQF2C759xIgGv3DEcGz/CpsKzc=",
        )

    def test_saved_build(self):
        script = built()["/audit.js"][0].decode()
        self.assertNotRegex(
            script,
            r"Storage|setInterval\(|fetch\(|location\.|history\.|createObjectURL|onhashchange",
        )
        desktop = test_packaging.content(STATIC + "index.html")
        for token in ("// desktop only", "// end desktop only"):
            with self.assertRaises(ValueError):
                server.phone_page.build(desktop.replace(token, "", 1), "")
        for bad in (
            "fetch(",
            "sessionStorage",
            "location.hash",
            "setInterval(",
            "history.",
            "createObjectURL",
        ):
            with self.assertRaises(ValueError):
                server.phone_page.build(desktop, bad)

    def test_page(self):
        pages = built()
        self.assertEqual(
            list(pages),
            [
                "/",
                "/overview.js",
                "/audit.js",
                "/phone.js",
                "/phone.css",
                "/icon.png",
            ],
        )
        page = pages["/"][0].decode()
        scripts = re.findall(r"<script[^>]*>[^<]*</script>", page)
        self.assertEqual(
            scripts,
            [
                '<script src="/phone.js"></script>',
                '<script src="/overview.js"></script>',
                '<script src="/audit.js"></script>',
            ],
        )
        self.assertNotRegex(page, r"\son\w+=|javascript:")
        self.assertIn('<link rel="stylesheet" href="/phone.css">\n</head>', page)
        desktop = test_packaging.content(STATIC + "overview.html")
        script = desktop.split("<script>\n")[1].split("</script>")[0]
        self.assertEqual(pages["/overview.js"][0].decode(), "(() => {\n" + script + "\n})();")
        self.assertIn('<template id="savedPage">', page)
        self.assertIn("Back to wallet</button>", page)
        for link in re.findall(r'(?:src|href)="(/[^"]+)"', page):
            self.assertIn(link, pages)
        kinds = [mime for _, mime in pages.values()]
        self.assertEqual(kinds[0], "text/html; charset=utf-8")
        self.assertEqual(set(kinds[1:3]), {"text/javascript; charset=utf-8"})
        self.assertEqual(kinds[3:], [kinds[1], "text/css; charset=utf-8", "image/png"])

    def test_script(self):
        script = built()["/phone.js"][0].decode()
        self.assertEqual(script.count("fetch("), 1)
        self.assertNotRegex(script, r"localStorage|sessionStorage|cookie|innerHTML|console")

    def test_unexpected_page(self):
        page = test_packaging.content(STATIC + "overview.html")
        original = server.static
        second = page.replace("<main>", '<main><script src="/icon.png"></script> ')
        for changed in (
            page.replace("<script>", "<script defer>"),
            page + "<script>\n",
            second,
        ):
            with patch.object(
                server,
                "static",
                side_effect=lambda name: (
                    changed.encode() if name == "overview.html" else original(name)
                ),
            ):
                self.assertRaises(ValueError, phone_files)

    def test_icon(self):
        icon = files("polywitness.web").joinpath("static", "icon.png").read_bytes()
        self.assertEqual(phone_files()["/icon.png"], (icon, "image/png"))


class Replies(Base):
    def test_saved(self):
        app = self.dashboard()
        with patch.object(app, "summary") as summary:
            status, raw, _ = self.ask(app, "/api/wallet")
            self.assertEqual(status, 200, raw[:150])
            view = json.loads(raw)
            self.assertNotIn("ledger", view["audit"])
            key = view["ledger"]["key"]
            status, raw, _ = self.ask(app, "/api/ledger", dict(id=key))
            self.assertEqual(status, 200, raw[:150])
            self.assertEqual(json.loads(raw)["rows"], view["activity"])
            for name in ("offset", "line"):
                status, raw, _ = self.ask(app, "/api/ledger", {"id": key, name: "not-a-line"})
                self.assertEqual(status, 400)
                self.assertNotIn(b"not-a-line", raw)
            app.ledgers.saved.clear()
            status, raw, _ = self.ask(app, "/api/ledger", dict(id=key))
            self.assertEqual((status, json.loads(raw)["reason"]), (410, "ledger_gone"))
            summary.assert_not_called()

    def test_unsaved(self):
        app = self.dashboard(False)
        with (
            patch.object(app, "summary") as summary,
            patch.object(app.audits, "start") as start,
        ):
            status, raw, _ = self.ask(app, "/api/wallet", wallet="0x" + "d" * 40)
            summary.assert_not_called()
            start.assert_not_called()
            self.assertEqual((status, json.loads(raw)), (200, {"saved": False}))

    def test_collecting(self):
        from polywitness.wallet.lock import exclusive

        app = self.dashboard()
        self.assertEqual(self.ask(app, "/api/wallet")[0], 200)
        folder = server.directory(app.demo_dir, app.example)
        with exclusive(folder), patch.object(server.saved, "local_files") as read:
            status, raw, _ = self.ask(app, "/api/wallet")
            self.assertEqual((status, json.loads(raw)["reason"]), (409, "collecting"))
            read.assert_not_called()

    def test_collection_race(self):
        from polywitness.wallet.lock import exclusive

        app = self.dashboard()
        self.assertEqual(self.ask(app, "/api/wallet", wallet=ADDRESS)[0], 400)
        folder = server.directory(app.demo_dir, app.example)
        job = app.audits.start(app, app.demo_dir, app.example)
        key = job.result(timeout=8)[3]
        with (
            patch.object(app.audits, "start", return_value=job),
            patch.object(server.saved, "collecting", side_effect=[False, True]),
        ):
            self.assertEqual(self.ask(app, "/api/wallet")[0], 409)
        with exclusive(folder):
            self.assertEqual(self.ask(app, "/api/ledger", dict(id=key))[0], 409)

    def test_changed_audit(self):
        app = self.dashboard()
        folder = server.directory(app.demo_dir, app.example)
        job = app.audits.start(app, app.demo_dir, app.example)
        job.result(timeout=8)
        with patch.object(app.audits, "start", return_value=job):
            self.assertEqual(self.ask(app, "/api/wallet", seconds=-1)[0], 503)
            with patch.object(app, "fee", 0.123):
                self.assertEqual(self.ask(app, "/api/wallet")[0], 202)
            (folder / "activity.jsonl").write_bytes(b"")
            self.assertEqual(self.ask(app, "/api/wallet")[0], 202)

    def test_damaged_audit(self):
        app = self.dashboard()
        folder = server.directory(app.demo_dir, app.example)
        (folder / "activity.jsonl").write_bytes(b'{"type":')
        desktop = app.wallet("", False)
        status, raw, _ = self.ask(app, "/api/wallet")
        self.assertEqual(status, 200)
        phone = json.loads(raw)
        for view in (desktop, phone):
            self.assertFalse(view["ledger"]["complete"])
            self.assertIn(
                "stored_history_mismatch", [r["reason"] for r in view["audit"]["reasons"]]
            )

        # When verification raises instead of reporting an incomplete ledger, hide its details.
        other = self.dashboard()
        with patch.object(other, "audit_wallet", side_effect=ValueError(str(folder))):
            status, raw, _ = self.ask(other, "/api/wallet")
        self.assertEqual(status, 502)
        self.assertEqual(json.loads(raw)["reason"], "failed")
        self.assertNotIn(str(folder).encode(), raw)
        self.assertEqual(self.ask(self.dashboard(False), "/api/wallet", wallet="bad")[0], 400)

    def test_busy_audit(self):
        app = self.dashboard()
        app.audits.active.add("other")
        status, raw, _ = self.ask(app, "/api/wallet")
        self.assertEqual(status, 202)
        self.assertEqual(json.loads(raw)["status"], "computing")

    def test_saved_error(self):
        app = self.dashboard()
        with patch.object(
            app, "audit_wallet", side_effect=PermissionError("private/folder/file")
        ):
            status, raw, _ = self.ask(app, "/api/wallet")
            self.assertEqual(status, 502)
            self.assertNotIn(b"private", raw)
            self.assertNotIn(b"/", raw)
            self.assertNotIn(b"\\", raw)

    def test_compact(self):
        marks = [dict(net=i) for i in range(500)] + [dict(net=-700)]
        marks[0]["title"] = marks[-1]["title"] = "Shared"
        warnings = [dict(reason="problem", endpoint="activity")] * 4
        audit = dict(cash_by_market=dict(markets=marks), reasons=warnings, ledger=["big"])
        data = server.saved.compact(json.dumps(dict(audit=audit)))["audit"]
        detail = data["cash_by_market"]
        self.assertEqual(detail["markets_total"], 501)
        self.assertEqual(len(detail["markets"]), 500)
        self.assertEqual(detail["markets"][0]["net"], -700)
        self.assertTrue(detail["markets"][0].get("shared_title"))
        self.assertEqual(data["reasons"], [dict(reason="problem", source="activity", count=4)])
        self.assertNotIn("ledger", data)
        with patch.object(server.saved, "LIMIT", 32):
            app = self.dashboard()
            for path in ("/api/wallet", "/api/ledger"):
                query = {} if path == "/api/wallet" else dict(id=next(iter(app.ledgers.saved)))
                status, raw, _ = self.ask(app, path, query)
                self.assertEqual((status, json.loads(raw)["reason"]), (413, "too_large"))

    def ask(self, app, path, params=None, wallet="", seconds=8):
        return app.reply(path, params or {}, wallet, time.monotonic() + seconds)

    def desktop(self, app, path, params, wallet):
        found = self.serve(app, Page)
        found.deadline = server.DEADLINE
        client = http.client.HTTPConnection(*found.server_address, timeout=5)
        try:
            query = "?" + urlencode(params) if params else ""
            client.request("GET", path + query, headers={"X-Wallet": wallet})
            answer = client.getresponse()
            return answer.status, answer.read(), answer.headers["Content-Type"]
        finally:
            client.close()

    def test_same_as_the_desktop(self):
        for demo in (True, False):
            app = self.dashboard(demo)
            cases = [("/api/mode", {}), ("/api/overview", {})]
            sites = ("polymarket", "hyperliquid", "pumpfun") if demo else ("polymarket",)
            for site in sites:
                cases.append(("/api/overview", dict(site=site)))
                kinds = ("open", "positions", "trades", "none")
                cases += [("/api/overview/rows", dict(site=site, kind=k)) for k in kinds]
                cases.append(("/api/overview/extras", dict(site=site, part="open")))
            for path, params in cases:
                with self.subTest(demo=demo, path=path, params=params):
                    status, body, kind = self.ask(app, path, params, ADDRESS)
                    found = self.desktop(app, path, params, ADDRESS)
                    if path == "/api/overview" and not demo:
                        # Each reply names the picture with its own random token.
                        hide = rb'"picture": "[^"]+"'
                        body = re.sub(hide, b"", body)
                        found = found[0], re.sub(hide, b"", found[1]), found[2]
                    self.assertEqual((status, body, kind + "; charset=utf-8"), found)
            for wallet in ("", "nonsense"):
                if not demo:
                    status, body, _ = self.ask(app, "/api/overview", {}, wallet)
                    self.assertEqual(status, 400)
                    self.assertEqual(
                        self.desktop(app, "/api/overview", {}, wallet)[:2], (status, body)
                    )

    def test_paths(self):
        app = self.dashboard()
        self.assertEqual(
            {path: set(names) for path, names in PHONE_PATHS.items()},
            {
                "/api/mode": set(),
                "/api/wallet": set(),
                "/api/ledger": {"id", "offset", "action", "q", "market", "line"},
                "/api/overview": {"site"},
                "/api/overview/extras": {"site", "part"},
                "/api/overview/rows": {"site", "kind", "cursor", "exchange"},
            },
        )
        for path in (
            "/",
            "/overview",
            "/icon.png",
            "/api/ledger.csv",
            "/api/result.html",
            "/api/tape/health",
            "/api/collect",
            "/api/collect/start",
            "/api/overview/picture",
            "/api/overview?site=pumpfun",
            "/api/overview/",
            "",
            None,
            7,
            ["/api/mode"],
        ):
            with self.subTest(path=path):
                self.assertEqual(app.reply(path, {}, "", 1e12), (404, b"{}", JSON))

    def test_refusals(self):
        app = self.dashboard()
        bad = [
            ("/api/wallet", {"demo": "1"}, ""),
            ("/api/ledger", {}, ADDRESS),
            ("/api/mode", {"site": "polymarket"}, ""),
            ("/api/overview", {"demo": "1"}, ""),
            ("/api/overview", {"kind": "open"}, ""),
            ("/api/overview", {"site": "elsewhere"}, ""),
            ("/api/overview", {"site": ""}, ""),
            ("/api/overview", {"site": 1}, ""),
            ("/api/overview", {"site": ["polymarket"]}, ""),
            ("/api/overview", {1: "polymarket"}, ""),
            ("/api/overview", [], ""),
            ("/api/overview", None, ""),
            ("/api/overview", {}, None),
            ("/api/overview", {}, b"0x"),
            ("/api/overview", {}, "\u00e9"),
            ("/api/overview", {}, "a" * 65),
            ("/api/overview/rows", {"cursor": "a" * 2049}, ""),
            ("/api/overview/rows", {"cursor": "\ud800"}, ""),
            ("/api/overview/rows", {"kind": None}, ""),
        ]
        for path, params, wallet in bad:
            with self.subTest(path=path, params=params, wallet=wallet):
                status, body, kind = app.reply(path, params, wallet, time.monotonic() + 8)
                self.assertEqual((status, kind), (400, JSON))
                self.assertEqual(json.loads(body).get("reason"), "bad_request")
        with patch.object(Urllib, "request", side_effect=AssertionError("outbound")):
            status, body, _ = self.ask(app, "/api/overview", {}, "a" * 64)
        self.assertEqual((status, json.loads(body)["demo"]), (200, True))
        long = dict(kind="trades", cursor="a" * 2048)
        self.assertNotIn(b"bad_request", self.ask(app, "/api/overview/rows", long)[1])

    def test_deadline(self):
        app = self.dashboard(False)
        release = threading.Event()
        self.addCleanup(release.set)
        self.venue.request = lambda *args, **kwargs: release.wait(5)
        late = {
            "error": "Polymarket took too long to answer. Try again.",
            "reason": "deadline",
        }
        status, body, _ = self.ask(app, "/api/overview", {}, ADDRESS, 0.2)
        self.assertEqual((status, json.loads(body)), (503, late))
        self.assertFalse(vars(app).keys() & {"wallet", "expires", "deadline_error"})
        with patch.object(server, "DEADLINE", 0.2):
            begun = time.monotonic()
            for far in (1e12, float("inf"), float("nan")):
                self.assertEqual(app.reply("/api/overview", {}, ADDRESS, far)[0], 503)
        self.assertLess(time.monotonic() - begun, 3)
        # A reply that is ready too late is not sent.
        with patch.object(server.Lookup, "run", lambda *_: time.sleep(0.05) or (200, {})):
            self.assertEqual(self.ask(app, "/api/mode", seconds=0.01)[0], 503)

    def test_busy(self):
        app = self.dashboard()
        for _ in range(8):
            self.assertTrue(app.workers.acquire(timeout=1))
        self.assertEqual(self.ask(app, "/api/mode"), (503, b'{"error": "busy"}', JSON))
        app.workers.release(8)
        self.assertEqual(self.ask(app, "/api/mode")[0], 200)

    def test_unexpected_fault(self):
        app = self.dashboard()
        with patch.object(server.Lookup, "dispatch", side_effect=ZeroDivisionError("inside")):
            status, body, kind = self.ask(app, "/api/overview")
        self.assertEqual((status, kind), (500, JSON))
        self.assertNotIn(b"inside", body)
        self.assertEqual(json.loads(body)["reason"], "failed")
        self.assertEqual(app.reply("/api/mode", {}, "", None)[0], 500)


class Command(unittest.TestCase):
    def run_phone(self, *flags):
        command = types.ModuleType("polywitness.connect.command")
        command.main = Mock(return_value=7)
        package = types.ModuleType("polywitness.connect")
        package.command = command
        modules = {"polywitness.connect": package, "polywitness.connect.command": command}
        with patch.dict(sys.modules, modules), patch.object(cli, "home", return_value="home"):
            self.assertEqual(cli.main(["phone", *flags]), 7)
        command.main.assert_called_once()
        root, settings, *rest = command.main.call_args.args
        self.assertEqual(root, "home")
        self.assertIn("default_fee_rate", settings["wallet"])
        return rest

    def test_flags(self):
        self.assertEqual(self.run_phone(), [15, False, False])
        self.assertEqual(self.run_phone("--for", "1h", "--demo"), [60, False, True])
        self.assertEqual(self.run_phone("--for", "8h", "--forget"), [480, True, False])

    def refuse(self, *flags):
        errors = io.StringIO()
        with redirect_stderr(errors), self.assertRaises(SystemExit) as stopped:
            cli.main(["phone", *flags])
        self.assertEqual(stopped.exception.code, 2)
        return errors.getvalue()

    def test_refused_flags(self):
        for flags in (("--for", "2h"), ("--for", "60"), ("--bind", "0.0.0.0"), ("--port", "1")):
            with self.subTest(flags=flags):
                self.refuse(*flags)

    def test_missing_package(self):
        with patch.dict(sys.modules, {"polywitness.connect": None}):
            self.assertIn("has no phone connection", self.refuse())

    def test_imported_only_when_used(self):
        code = (
            "import sys; from polywitness import cli; import polywitness.web.server\n"
            "try: cli.main(['wallet', 'summary'])\n"
            "except SystemExit: pass\n"
            "print(sorted(n for n in sys.modules if n.startswith('polywitness.connect')))"
        )
        found = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, creationflags=FLAGS
        )
        self.assertEqual(found.stdout.strip(), "[]", found.stderr)


class Documents(unittest.TestCase):
    def test_limits_are_stated(self):
        for name in ("README.md", "SECURITY.md", "docs/ARCHITECTURE.md"):
            with self.subTest(document=name):
                doc = test_packaging.content(name)
                for phrase in (
                    "polywitness phone",
                    "Tailscale",
                    "A paired, unlocked phone can open any audit saved on this computer",
                    "without `--demo`",
                    "The connection and saved audits were tried on an iPhone.",
                    "Android is untested.",
                    "unless",
                    "only",
                ):
                    self.assertIn(phrase, doc)
