"""Exercise the desktop HTTP handler in memory with synthetic files and transport."""

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from http.client import HTTPResponse
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import desktop
import insights_api
import insights_assets
import package

from polywitness.demo.generate import recording
from polywitness.http import ReplyTooLarge, Response
from polywitness.wallet.client import DATA

SCRIPT = "/_expo/static/js/web/index-" + "ab" * 16 + ".js"
ICON = "/assets/assets/icon." + "cd" * 16 + ".png"
HTML = f'<script src="{SCRIPT}" defer></script>'.encode()
HOST = "127.0.0.1:18718"
MARK = [("X-Polywitness", "insights")]
WALLET = "0x" + "0" * 39 + "A"
LOOKUP = [*MARK, ("X-Wallet", WALLET)]
API = insights_api.API
BOARD = "leaderboard?time_period=month&category=crypto&sort_by=PNL&limit=25"
RAW = b'{"data":{"pnl":0.1234567890123456789, "rank":1e+2,"id":9007199254740993}}'


class Wire:
    def __init__(self, request):
        self.input = io.BytesIO(request)
        self.output = io.BytesIO()

    def makefile(self, *_):
        return self.input

    def sendall(self, data):
        self.output.write(data)

    def shutdown(self, *_):
        pass


def fake_server(address, app, handler):
    assert address == (desktop.HOST, desktop.PORT)
    return nullcontext(SimpleNamespace(api=app, handler=handler, server_port=address[1]))


def request(server, path, headers=(), *, host=HOST, method="GET", body=b""):
    message = [f"{method} {path} HTTP/1.0"]
    if host is not None:
        message.append(f"Host: {host}")
    message.extend(f"{k}: {v}" for k, v in headers)
    wire = Wire(("\r\n".join(message) + "\r\n\r\n").encode() + body)
    server.handler(wire, (desktop.HOST, 1), server)
    response = HTTPResponse(Wire(wire.output.getvalue()))
    response.begin()
    return response.status, response.headers, response.read()


class Insights(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.dist = root / "mobile/dist"
        self.enterContext(
            patch.dict(
                "os.environ",
                {
                    "POLYWITNESS_OFFLINE": "1",
                    "POLYWITNESS_HOME": str(root / "app-data"),
                },
            )
        )
        self.enterContext(patch.object(desktop, "Server", fake_server))
        self.enterContext(patch.object(insights_assets, "DIST", self.dist))
        for path, data in [
            ("/index.html", HTML),
            (SCRIPT, b"app"),
            (ICON, b"icon"),
            ("/metadata.json", b"ignored"),
            (SCRIPT + ".map", b"ignored"),
            (SCRIPT.replace("ab", "bc"), b"old"),
        ]:
            file = self.dist / path[1:]
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
        self.server = self.enterContext(desktop.dashboard(False, insights=True))
        self.wait = self.enterContext(patch.object(self.server.api.client.bucket, "wait"))
        self.read = self.enterContext(patch.object(self.server.api.client.transport, "request"))
        self.read.return_value = Response(200, RAW, {})

    def test_opt_in_and_demo(self):
        with (
            desktop.dashboard(False) as standard,
            desktop.dashboard(True, insights=True) as demo,
        ):
            for path in ("/insights", SCRIPT, ICON, API + BOARD):
                self.assertEqual(request(standard, path, MARK)[0], 404)
            self.assertEqual(request(demo, "/insights")[0], 200)
            self.assertEqual(request(demo, "/api/mode")[0], 200)
            for path in insights_api.ROUTES:
                with patch.object(demo.api.client.bucket, "wait") as wait:
                    self.assertEqual(request(demo, path, LOOKUP)[0], 403)
                    wait.assert_not_called()
            self.assertIsNone(self.server.api.audits.collections)
            self.assertEqual(
                request(standard, "/overview")[1]["Content-Security-Policy"],
                request(self.server, "/overview")[1]["Content-Security-Policy"],
            )

    def test_fixed_files_and_policy(self):
        for path, mime, expected in [
            ("/insights", "text/html", HTML),
            (SCRIPT, "text/javascript", b"app"),
            (ICON, "image/png", b"icon"),
        ]:
            status, headers, body = request(self.server, path)
            self.assertEqual((status, body), (200, expected))
            self.assertEqual(headers.get_content_type(), mime)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        policy = request(self.server, "/insights")[1]["Content-Security-Policy"]
        for value in [
            "default-src 'none'",
            "script-src 'self'",
            "connect-src 'self'",
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data:",
            "frame-ancestors 'none'",
        ]:
            self.assertIn(value, policy.split("; "))
        self.assertNotIn("unsafe-eval", policy)
        for path in [
            "/index.html",
            "/insights/",
            "/metadata.json",
            SCRIPT + ".map",
            SCRIPT.replace("ab", "bc"),
            SCRIPT + "?extra=1",
            "/assets/assets/../../index.html",
            "/THIRD-PARTY-NOTICES.txt",
            "/insights?debug=1",
        ]:
            self.assertEqual(request(self.server, path)[0], 404, path)

    def test_unsupported_export(self):
        index = self.dist / "index.html"
        for body in [
            b"",
            HTML * 2,
            HTML + b"<script>0</script>",
            HTML.replace(SCRIPT.encode(), b"/other.js"),
            b"x" * 65537,
        ]:
            index.write_bytes(body)
            with self.assertRaises(ValueError):
                insights_assets.export_files(self.dist)
        index.write_bytes(HTML)
        (self.dist / SCRIPT[1:]).unlink()
        with self.assertRaises(ValueError):
            with desktop.dashboard(True, insights=True):
                self.fail("missing entry script")

    def test_package_allowlist(self):
        with self.assertRaises(RuntimeError):
            package.insights_data(self.dist)
        notice = self.dist / "THIRD-PARTY-NOTICES.txt"
        notice.write_bytes(b"test notice")
        with self.assertRaisesRegex(RuntimeError, "matching notices"):
            package.insights_data(self.dist)
        notice.write_text(
            "Script SHA-256 " + hashlib.sha256(b"app").hexdigest(), encoding="utf-8"
        )
        args, source = package.insights_data(self.dist)
        self.assertEqual(source, notice)
        self.assertEqual(args[::2], ["--add-data"] * 3)
        self.assertEqual(
            set(args[1::2]),
            {
                f"{self.dist / 'index.html'}:mobile/dist",
                f"{self.dist / SCRIPT[1:]}:mobile/dist/_expo/static/js/web",
                f"{self.dist / ICON[1:]}:mobile/dist/assets/assets",
            },
        )

    def test_origin_and_method(self):
        for path in ["/insights", SCRIPT, API + BOARD]:
            for k, v in [
                ("Origin", "http://localhost:8888"),
                ("Origin", "null"),
                ("Sec-Fetch-Site", "same-site"),
                ("Sec-Fetch-Site", "cross-site"),
            ]:
                self.assertEqual(request(self.server, path, [*MARK, (k, v)])[0], 403)
            self.assertEqual(request(self.server, path, MARK, host="localhost:18719")[0], 403)
            self.assertIn(request(self.server, path, MARK, host=None)[0], (400, 403))
            self.assertEqual(request(self.server, path, [*MARK, ("Host", HOST)])[0], 400)
            self.assertGreaterEqual(request(self.server, path, MARK, method="POST")[0], 400)
        for headers in [[], MARK + MARK, [("X-Polywitness", "other")]]:
            self.assertEqual(request(self.server, API + BOARD, headers)[0], 403)
        self.wait.assert_not_called()
        self.read.assert_not_called()

    def test_fixed_requests_keep_wire_tokens(self):
        wallet = WALLET.lower()
        activity = (
            "activity?start=1&limit=50&sort_by=TIMESTAMP&sort_direction=DESC&exclude_deposits_withdrawals=false&user="
            + wallet
        )
        cursor = "cursor=a%2Bb%26d%3D%2F%23"
        for path, headers, target in [
            (BOARD, MARK, BOARD),
            (
                "leaderboard?limit=1&sort_by=VOLUME&category=sports&time_period=all",
                MARK,
                "leaderboard?time_period=all&category=sports&sort_by=VOLUME&limit=1",
            ),
            ("user-stats", LOOKUP, "user-stats?user=" + wallet),
            ("user-pnl", LOOKUP, f"user-pnl?user={wallet}&interval=all&fidelity=1d"),
            ("activity", LOOKUP, activity),
            ("activity?" + cursor, LOOKUP, activity + "&" + cursor),
        ]:
            self.wait.reset_mock()
            self.read.reset_mock()
            status, meta, body = request(
                self.server,
                API + path,
                [*headers, ("Origin", "http://" + HOST), ("Sec-Fetch-Site", "same-origin")],
            )
            self.assertEqual((status, body), (200, RAW))
            self.assertEqual(meta.get_content_type(), "application/json")
            self.assertEqual(meta["Cache-Control"], "no-store")
            self.assertEqual(meta["X-Content-Type-Options"], "nosniff")
            self.assertIsNone(meta["Access-Control-Allow-Origin"])
            self.wait.assert_called_once_with()
            self.read.assert_called_once()
            args, kwargs = self.read.call_args
            self.assertEqual(args, (DATA + "/" + target,))
            self.assertEqual(kwargs["limit"], 4_000_000)
            self.assertTrue(0 < kwargs["timeout"] <= self.server.deadline)

    def test_only_enabled_local_workspace_can_mutate(self):
        path = API + "workspace"
        body = b'{"action":"status"}'
        hdrs = [
            ("Origin", "http://" + HOST),
            ("Content-Type", "application/json"),
            ("Sec-Fetch-Site", "same-origin"),
            ("X-Polywitness", "workspace"),
            ("Content-Length", str(len(body))),
        ]
        self.assertEqual(request(self.server, path, hdrs, method="POST", body=body)[0], 403)
        with desktop.dashboard(True, insights=True, workspace=self.dist.parent / "work") as app:
            self.assertEqual(request(app, path, hdrs, method="POST", body=body)[0], 200)
            for idx in range(len(hdrs)):
                header = hdrs[idx]
                for bad in [hdrs[:idx] + hdrs[idx + 1 :], hdrs + [header]]:
                    self.assertIn(
                        request(app, path, bad, method="POST", body=body)[0], (400, 403)
                    )
            for extra in [
                ("Host", HOST),
                ("Origin", "null"),
                ("Transfer-Encoding", "chunked"),
                ("X-Wallet", WALLET),
            ]:
                self.assertEqual(
                    request(app, path, hdrs + [extra], method="POST", body=body)[0],
                    400 if extra[0] == "Host" else 403,
                )
            self.assertNotEqual(request(app, path, hdrs)[0], 200)
            self.assertEqual(request(app, path, hdrs, method="POST", body=b"x")[0], 400)

    def test_only_one_fixed_market_page(self):
        self.read.return_value = Response(200, b"[]", {})
        code, meta, body = request(self.server, API + "markets", MARK)
        self.assertEqual((code, body), (200, b"[]"))
        self.assertEqual(
            self.read.call_args.args[0],
            "https://gamma-api.polymarket.com/markets?active=true&closed=false&order=volume24hr&ascending=false&limit=50",
        )
        self.assertEqual(meta["Cache-Control"], "no-store")
        for target, headers in [("markets?limit=1", MARK), ("markets", LOOKUP)]:
            self.assertEqual(request(self.server, API + target, headers)[0], 400)
        self.read.assert_called_once()

    def test_reject_inputs_before_dispatch(self):
        for path in [
            "leaderboard",
            BOARD + "&limit=1",
            BOARD + "&other=",
            BOARD + "#fragment",
            BOARD.replace("25", "0"),
            BOARD.replace("25", "26"),
            BOARD.replace("25", "01"),
            BOARD.replace("month", "year"),
            BOARD.replace("crypto", "other"),
            BOARD.replace("PNL", "unknown"),
            BOARD.replace("PNL", "VOLUME").replace("crypto", "combos"),
        ]:
            self.assertEqual(request(self.server, API + path, MARK)[0], 400, path)
        for path in [
            BOARD,
            "user-stats?user=x",
            "user-pnl?fidelity=1d",
            "activity?start=2",
            "activity?cursor=x&cursor=y",
            "activity?cursor=%0a",
            "activity?cursor=%FB",
            "activity?cursor=",
            "activity?cursor=%",
            "activity?cursor=" + "x" * 2049,
        ]:
            self.assertEqual(request(self.server, API + path, LOOKUP)[0], 400, path)
        for headers in [MARK, MARK + [("X-Wallet", "abc")], LOOKUP + [("X-Wallet", WALLET)]]:
            self.assertEqual(request(self.server, API + "user-stats", headers)[0], 400)
        self.assertEqual(request(self.server, API + "unknown", LOOKUP)[0], 404)
        self.wait.assert_not_called()
        self.read.assert_not_called()

    def test_unavailable_sanitized_single_attempt(self):
        for result, expected in [
            (Response(429, b"private", {}), 429),
            (Response(403, b"private", {}), 403),
            (Response(302, b"private", {}), 502),
            (Response(500, b"private", {}), 502),
            (Response(200, b'{"v":NaN}', {}), 502),
            (Response(200, b"[]", {}), 502),
            (Response(200, b"\xff", {}), 502),
            (Response(200, b"{}" + b" " * 3_999_999, {}), 502),
            (OSError("private"), 502),
            (ReplyTooLarge(4_000_000), 502),
            (TimeoutError(), 503),
        ]:
            self.read.reset_mock()
            self.read.side_effect = [result]
            status, _, body = request(self.server, API + BOARD, MARK)
            self.assertEqual(status, expected)
            self.assertNotIn(b"private", body)
            self.read.assert_called_once()

    def test_recording_is_read_only(self):
        root = recording(self.dist.parent / "tape")

        def snapshot():
            return {
                p: (p.stat().st_mtime_ns, p.read_bytes())
                for p in root.rglob("*")
                if p.is_file()
            }

        before = snapshot()
        with desktop.dashboard(False, insights=True, recording=root) as server:
            self.assertEqual(
                json.loads(request(server, "/api/mode")[2]),
                {"demo": False, "tape": True, "library": True},
            )
            info = json.loads(request(server, "/api/tape/health")[2])
            self.assertEqual(info["replay_index"]["mode"], "manual")
            self.assertEqual(info["source"], "recording")
            self.assertIn("1", json.loads(request(server, "/api/tape/markets")[2])["assets"])
            book = json.loads(request(server, "/api/tape/book_at?asset=1&t=200&levels=2")[2])
            self.assertEqual(book["state"], "ok")
        self.assertEqual(snapshot(), before)
        self.assertFalse((self.dist.parents[1] / "app-data").exists())
        for demo, path in [(True, root), (False, root / "absent")]:
            with self.assertRaises(ValueError):
                with desktop.dashboard(demo, recording=path):
                    self.fail("invalid recording setup")

    def test_library_is_opt_in_and_local_only(self):
        route = API + "library"
        self.assertEqual(json.loads(request(self.server, "/api/mode")[2])["library"], False)
        self.assertEqual(json.loads(request(self.server, route, MARK)[2]), {"recordings": []})
        with (
            desktop.dashboard(False) as standard,
            desktop.dashboard(True, insights=True) as demo,
        ):
            self.assertEqual(request(standard, route, MARK)[0], 404)
            self.assertNotIn("library", json.loads(request(standard, "/api/mode")[2]))
            self.assertEqual(request(demo, route, MARK)[0], 403)
        for headers in [
            [],
            LOOKUP,
            MARK + MARK,
            [*MARK, ("Origin", "null")],
            [*MARK, ("Sec-Fetch-Site", "same-site")],
            [*MARK, ("Sec-Fetch-Site", "cross-site")],
        ]:
            self.assertEqual(request(self.server, route, headers)[0], 403)
        self.assertEqual(request(self.server, route, MARK, host="localhost:8888")[0], 403)
        self.assertGreaterEqual(request(self.server, route, MARK, method="POST")[0], 400)
        self.wait.assert_not_called()
        self.read.assert_not_called()

    def test_library_configuration(self):
        root = self.dist
        alias = "north_1=" + str(root)
        for demo, insights in [(True, True), (False, False)]:
            with (
                self.assertRaises(ValueError),
                desktop.dashboard(demo, insights=insights, library=[alias]),
            ):
                self.fail("invalid mode")
        for names in [
            ["missing"],
            ["bad=relative"],
            ["bad=" + str(root / "index.html")],
            ["bad=" + str(root / "missing")],
            ["default=" + str(root)],
            ["a/../b=" + str(root)],
            ["A" * 33 + "=" + str(root)],
            [alias, "NORTH_1=" + str(root.parent)],
            [alias, "dup=" + str(root)],
            [alias] * 9,
        ]:
            with (
                self.assertRaises(ValueError),
                desktop.dashboard(False, insights=True, library=names),
            ):
                self.fail("invalid recording library")
        with (
            self.assertRaises(ValueError),
            desktop.dashboard(False, insights=True, recording=root, library=[alias]),
        ):
            self.fail("duplicate default recording")
        with (
            patch(
                "sys.argv",
                [
                    "desktop",
                    "--no-browser",
                    "--insights",
                    "--library",
                    alias,
                    "--library",
                    "south=another",
                ],
            ),
            patch.object(desktop, "dashboard") as start,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(desktop.main(), 0)
            start.assert_called_once_with(
                False, insights=True, recording=None, library=[alias, "south=another"]
            )

    def test_library_selection_and_exact_two_time_coverage(self):
        root = recording(self.dist.parent / "private-tape-name")
        route = API + "library"

        def snapshot():
            return {
                p: (p.stat().st_mtime_ns, p.read_bytes())
                for p in root.rglob("*")
                if p.is_file()
            }

        before = snapshot()
        with desktop.dashboard(False, insights=True, library=[f"Rain={root}"]) as server:

            def get(path, expected=200):
                status, headers, body = request(server, route + path, MARK)
                self.assertEqual(status, expected, path)
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertNotIn(root.name.encode(), body)
                return json.loads(body)

            self.assertEqual(
                json.loads(request(server, "/api/mode")[2]),
                dict(demo=False, tape=False, library=True),
            )
            self.assertEqual(server.api.library["Rain"].replay.index_mode, "manual")
            self.assertEqual(
                get(""),
                {
                    "recordings": [
                        dict(
                            alias="Rain",
                            status="ok",
                            first=0,
                            last=10000,
                            count=2,
                            limited=False,
                        )
                    ]
                },
            )
            assets = get("/assets?alias=Rain")
            self.assertEqual(assets["assets"][0], dict(id="1", label="Rain by noon? / Rain"))
            self.assertEqual(
                get("/match?asset=1&t=100&delay=100"),
                dict(
                    asset="1",
                    t=100,
                    arrival=200,
                    status="unique",
                    matches=["Rain"],
                    unavailable=[],
                ),
            )
            for query in [
                "asset=2&t=10000&delay=1",
                "asset=1&t=0&delay=100",
                "asset=1&t=100&delay=1400",
                "asset=1&t=1500&delay=500",
                "asset=1&t=4100&delay=0",
                "asset=01&t=100&delay=0",
            ]:
                self.assertEqual(get("/match?" + query)["status"], "none", query)
                get("/book?alias=Rain&" + query, 409)
            frame = get("/book?alias=Rain&asset=1&t=100&delay=100")
            self.assertEqual(set(frame), {"t", "asset", "bids", "asks", "state"})
            self.assertEqual((frame["t"], frame["asset"], frame["state"]), (200, "1", "ok"))
            self.assertEqual(frame["asks"][0], [0.57, 43])
            self.assertEqual(get("/book?alias=Rain&asset=1&t=10000&delay=0")["t"], 10000)
            get("/assets?alias=rain", 404)
            self.assertIsNone(server.api.tape)
        self.assertEqual(snapshot(), before)
        self.assertFalse((self.dist.parents[1] / "app-data").exists())

    def test_library_ambiguous_incomplete_and_no_paths(self):
        root = recording(self.dist.parent / "private-one")
        other = recording(self.dist.parent / "private-two")
        empty = self.dist.parent / "private-empty"
        empty.mkdir()
        route = API + "library"
        query = "?asset=1&t=100&delay=100"
        for aliases, status, matches in [
            (["other=" + str(other)], "ambiguous", ["default", "other"]),
            (["empty=" + str(empty)], "incomplete", ["default"]),
            (["empty=" + str(empty), "other=" + str(other)], "ambiguous", ["default", "other"]),
        ]:
            with desktop.dashboard(
                False, insights=True, recording=root, library=aliases
            ) as server:
                self.assertIs(server.api.library["default"], server.api.tape)
                code, _, body = request(server, route + "/match" + query, MARK)
                self.assertEqual(code, 200)
                self.assertNotIn(b"private-", body)
                result = json.loads(body)
                self.assertEqual((result["status"], result["matches"]), (status, matches))
                self.assertEqual(
                    request(server, route + "/book" + query + "&alias=default", MARK)[0], 200
                )
                if "empty" in server.api.library:
                    self.assertEqual(result["unavailable"], ["empty"])
                    rows = json.loads(request(server, route, MARK)[2])["recordings"]
                    self.assertEqual(rows[1]["status"], "unavailable")
                    self.assertIsNone(rows[1]["last"])
                    self.assertEqual(
                        request(server, route + "/assets?alias=empty", MARK)[0], 503
                    )
                    self.assertEqual(
                        request(server, route + "/book" + query + "&alias=empty", MARK)[0], 503
                    )

    def test_library_invalid_query_never_reads(self):
        with (
            desktop.dashboard(False, insights=True, recording=self.dist) as server,
            patch.object(server.api.tape, "get") as lookup,
        ):
            for path in [
                "?path=tmp",
                "/assets?alias=..%2Fsecret",
                "/assets?alias=a&alias=b",
                "/assets?alias=default&root=tmp",
                "/book?asset=1&t=100&delay=0",
                "/match?asset=1&t=100&delay=0&alias=default",
                "/match?asset=1&t=100",
                "/match?asset=1&t=100&delay=0&delay=0",
                "/match?asset=1&t=1.0&delay=0",
                "/match?asset=1&t=100&delay=-10",
                "/match?asset=1&t=8640000000000000&delay=1",
                "/match?asset=" + "1" * 79 + "&t=1&delay=1",
                "/match?asset=x&t=1&delay=1",
            ]:
                self.assertEqual(request(server, API + "library" + path, MARK)[0], 400, path)
            lookup.assert_not_called()
        self.read.assert_not_called()

    def test_match_does_not_claim_uniqueness_from_cached_exclusion(self):
        from polywitness.tape.client import listing

        root = recording(self.dist.parent / "growing")
        with desktop.dashboard(False, insights=True, recording=root) as server:
            tape = server.api.tape
            tape.get("health")
            files = listing(root)
            query = API + "library/match?asset=1&t=0&delay=0"
            for reads in ([files + [None], files], [files, files + [None]]):
                with patch("recording_library.listing", side_effect=reads):
                    result = json.loads(request(server, query, MARK)[2])
                    self.assertEqual(result["status"], "incomplete")
                    self.assertEqual(result["unavailable"], ["default"])

    def test_library_display_limit_does_not_hide_exact_matches(self):
        assets = {
            str(i): {"title": "/private/path", "outcome": "x" * 200} for i in range(1, 502)
        }
        health = dict(
            source="recording",
            first_ms=0,
            last_ms=200,
            assets=len(assets),
            catalogue_truncated=False,
        )

        def read(name, params=None):
            if name == "health":
                return health
            if name == "markets":
                return {"assets": assets}
            return dict(t=100, asset="501", state="ok", bids=[], asks=[])

        with (
            desktop.dashboard(False, insights=True, recording=self.dist) as server,
            patch.object(server.api.tape, "get", side_effect=read),
        ):
            route = API + "library"
            rows = json.loads(request(server, route, MARK)[2])["recordings"]
            self.assertEqual(rows[0]["count"], 501)
            self.assertTrue(rows[0]["limited"])
            page = json.loads(request(server, route + "/assets?alias=default", MARK)[2])
            self.assertTrue(page["limited"])
            self.assertEqual(len(page["assets"]), 500)
            self.assertEqual(page["assets"][0]["label"], "Market / " + "x" * 100)

            def status(asset):
                path = route + f"/match?asset={asset}&t=100&delay=0"
                return json.loads(request(server, path, MARK)[2])["status"]

            self.assertEqual(status("501"), "unique")
            self.assertEqual(status("999"), "none")
            health["catalogue_truncated"] = True
            self.assertEqual(status("999"), "incomplete")
            health["assets"] = 100001
            self.assertEqual(status("501"), "incomplete")

    def test_library_unhealthy_book_cannot_match(self):
        with desktop.dashboard(False, insights=True, recording=self.dist) as server:
            tape = server.api.tape
            base = dict(t=100, asset="1", state="ok", bids=[[0.4, 4]], asks=[[0.5, 5]])
            for error in [
                OSError("private-folder"),
                {"reason": "busy"},
                {"reasons": ["gap"]},
                {"asset": "2"},
                {"t": 101},
                {"state": "unavailable"},
                {"bids": [[0.6, 4]]},
                {"bids": [[0.4, 0]]},
                {"asks": [[0.5, 2], [0.5, 3]]},
                {"bids": [[True, 1]]},
                {"asks": [[0.5, 1]] * 10001},
            ]:

                def read(name, params=None):
                    if name == "health":
                        return dict(
                            source="recording",
                            first_ms=0,
                            last_ms=200,
                            assets=1,
                            catalogue_truncated=False,
                        )
                    if name == "markets":
                        return {"assets": {"1": {}}}
                    if isinstance(error, Exception):
                        raise error
                    self.assertEqual(params, dict(asset="1", t=100, levels=10000))
                    return {**base, **error}

                with patch.object(tape, "get", side_effect=read):
                    query = "?asset=1&t=100&delay=0"
                    result = json.loads(request(server, API + "library/match" + query, MARK)[2])
                    self.assertEqual(result["status"], "incomplete")
                    self.assertEqual(result["matches"], [])
                    code, _, body = request(
                        server, API + "library/book" + query + "&alias=default", MARK
                    )
                    self.assertEqual(code, 503)
                    self.assertNotIn(b"private-folder", body)

    def test_command_line(self):
        for flags, page in [([], "/overview"), (["--insights"], "/insights")]:
            with (
                patch("sys.argv", ["desktop", "--no-browser", "--recording", "folder", *flags]),
                patch.object(desktop, "dashboard") as start,
                patch.object(desktop.webbrowser, "open") as launch,
                redirect_stdout(io.StringIO()) as output,
            ):
                start.return_value.__enter__.return_value.server_port = 18718
                self.assertEqual(desktop.main(), 0)
                self.assertIn("http://" + HOST + page, output.getvalue())
                start.assert_called_once_with(
                    False, insights=bool(flags), recording=Path("folder"), library=[]
                )
                launch.assert_not_called()
