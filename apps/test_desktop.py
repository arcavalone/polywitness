import io
import json
import threading
import tomllib
import unittest
from contextlib import redirect_stdout
from http.client import HTTPConnection
from unittest.mock import patch

import desktop
import start

from polywitness import __version__
from polywitness.web.collect import ROUTES


class Desktop(unittest.TestCase):
    def setUp(self):
        self.server = self.enterContext(desktop.dashboard(True, 0))
        self.port = self.server.server_port
        worker = threading.Thread(target=self.server.serve_forever, args=(0.02,))
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def request(self, path, headers=None, method="GET"):
        conn = HTTPConnection(desktop.HOST, self.port, timeout=10)
        try:
            conn.request(method, path, headers=headers or {})
            reply = conn.getresponse()
            return reply.status, reply.headers, reply.read()
        finally:
            conn.close()

    def test_dependency(self):
        from packaging.specifiers import SpecifierSet

        deps = tomllib.loads((start.ROOT / "pyproject.toml").read_text())["project"][
            "dependencies"
        ]
        spec = next(v.removeprefix("websockets") for v in deps if v.startswith("websockets"))
        self.assertIn(start.SOCKETS, SpecifierSet(spec))

    def test_isolation(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.request("/api/mode", {"Host": "example.invalid"})[0], 400)
        for site in ["same-site", "cross-site"]:
            self.assertEqual(self.request("/api/mode", {"Sec-Fetch-Site": site})[0], 403)
        with self.assertRaises(OSError):
            with desktop.dashboard(True, self.port):
                self.fail("shared port")

    def test_read_only(self):
        self.assertEqual(
            json.loads(self.request("/api/mode")[2]), {"demo": True, "tape": False}
        )
        for path in ROUTES:
            for method in ["GET", "POST"]:
                self.assertGreaterEqual(self.request(path, method=method)[0], 400)
        with desktop.dashboard(False, 0) as server:
            self.assertIsNone(server.api.audits.collections)
            self.assertFalse(server.api.demo)

    def test_pages(self):
        for path in ["/overview", "/", "/icon.png", "/kalshi", "/api/overview"]:
            code, headers, body = self.request(path)
            self.assertEqual(code, 200, path)
            self.assertTrue(body)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertTrue(json.loads(body)["demo"])

    def test_manifest(self):
        code, headers, raw = self.request(desktop.AppPage.manifest)
        self.assertEqual(code, 200)
        self.assertTrue(headers["Content-Type"].startswith("application/manifest+json"))
        manifest = json.loads(raw)
        self.assertEqual(manifest["start_url"], "/overview")
        for icon in manifest["icons"]:
            self.assertEqual(self.request(icon["src"])[0], 200)
        for url in ["/", "/overview", "/kalshi"]:
            _, headers, html = self.request(url)
            self.assertIn("manifest-src 'self'", headers["Content-Security-Policy"])
            self.assertIn(desktop.AppPage.manifest.encode(), html)
        self.assertIsNone(desktop.Page.manifest)
        self.assertEqual(
            self.request(desktop.AppPage.manifest, {"Sec-Fetch-Site": "cross-site"})[0], 403
        )

    def test_no_attach(self):
        with (
            patch("sys.argv", ["desktop", "--demo"]),
            patch.object(desktop, "dashboard", side_effect=OSError),
            patch.object(desktop.webbrowser, "open") as launch,
        ):
            self.assertEqual(desktop.main(), 1)
            launch.assert_not_called()


class Updates(unittest.TestCase):
    def test_displayed_version(self):
        with (
            patch("sys.argv", ["desktop", "--version"]),
            redirect_stdout(io.StringIO()) as output,
            self.assertRaises(SystemExit) as exit_status,
        ):
            desktop.main()
        self.assertEqual(exit_status.exception.code, 0)
        self.assertEqual(output.getvalue().strip(), f"Polywitness {__version__}")

    def test_versions(self):
        major, minor, micro = map(int, __version__.split("."))
        older = f"v{major}.{minor - 1}.0" if minor else f"v{max(0, major - 1)}.0.0"
        next_minor = f"v{major}.{minor + 1}.0"
        with patch.object(desktop.http.client, "HTTPSConnection") as connection:
            conn = connection.return_value
            response = conn.getresponse.return_value
            response.status = 302
            for tag, expected in [
                (older, "No newer"),
                (f"v{__version__}", "No newer"),
                (f"v{major}.{minor}.{micro + 1}", "Stable"),
                (next_minor, "Stable"),
                (next_minor + "-beta", "Update check unavailable"),
            ]:
                with self.subTest(tag=tag):
                    response.getheader.return_value = desktop.RELEASES + "/tag/" + tag
                    self.assertTrue(desktop.update_notice().startswith(expected))
            response.getheader.return_value = "https://github.com/example/releases/tag/v9.9.9"
            self.assertIn("unavailable", desktop.update_notice())
            conn.request.side_effect = TimeoutError
            self.assertIn("unavailable", desktop.update_notice())
            self.assertEqual(conn.close.call_count, 7)

    def test_offline(self):
        for args in ([], ["--demo", "--check-updates"]):
            with (
                patch("sys.argv", ["desktop", "--no-browser", *args]),
                patch.object(desktop, "dashboard"),
                patch.object(desktop.threading, "Thread") as worker,
                redirect_stdout(io.StringIO()) as output,
            ):
                desktop.main()
                self.assertTrue(output.getvalue().startswith(f"Polywitness {__version__} | "))
                worker.assert_not_called()
