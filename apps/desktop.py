"""Local desktop entry point. The browser is a client, never the server owner."""

import argparse
import http.client
import re
import sqlite3
import tempfile
import threading
import webbrowser
from contextlib import contextmanager, nullcontext
from pathlib import Path
from urllib.parse import urlsplit

import insights_api
import insights_assets
import recording_library
from research_space import access as workspace_access
from research_space.service import running

from polywitness import __version__
from polywitness.paths import home
from polywitness.tape.api import Server, send
from polywitness.tape.client import Recording
from polywitness.web.server import Dashboard, Page

VERSION = f"Polywitness {__version__}"
RELEASES = "https://github.com/arcavalone/polywitness/releases"


def update_notice():
    """Inspect a single public release redirect. Never follow or execute it."""
    conn = http.client.HTTPSConnection("github.com", timeout=4)
    try:
        conn.request("HEAD", "/arcavalone/polywitness/releases/latest")
        response = conn.getresponse()
        if response.status in (301, 302, 303, 307, 308):
            tag = re.fullmatch(
                re.escape(RELEASES) + r"/tag/v([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})",
                response.getheader("Location") or "",
            )
            if tag:
                if tuple(map(int, tag.groups())) > tuple(map(int, __version__.split("."))):
                    return "Stable release available: " + tag.group()
                return "No newer stable release found."
    except OSError, http.client.HTTPException:
        pass
    finally:
        conn.close()
    return "Update check unavailable. See " + RELEASES


def announce():
    print(update_notice(), flush=True)


HOST = "127.0.0.1"
PORT = 18718


class AppPage(Page):
    manifest = "/polywitness.webmanifest"

    def do_GET(self):
        if self.path == self.manifest:
            return send(
                self,
                {
                    "name": "Polywitness",
                    "short_name": "Polywitness",
                    "display": "standalone",
                    "start_url": "/overview",
                    "scope": "/",
                    "id": "/overview",
                    "theme_color": "#111b29",
                    "background_color": "#080e17",
                    "icons": [
                        {"src": f"/app-{n}.png", "sizes": f"{n}x{n}", "type": "image/png"}
                        for n in (192, 512)
                    ],
                },
                mime="application/manifest+json",
            )
        for size in (192, 512):
            if self.path == f"/app-{size}.png":
                icon = Path(__file__).with_name("phone") / f"{size}.png"
                return send(self, icon.read_bytes(), mime="image/png")
        return super().do_GET()


class InsightsPage(AppPage):
    """Enabled only on explicit request. Keep the default pages' policy unchanged."""

    def send_header(self, keyword, value):
        if keyword == "Content-Security-Policy" and getattr(self, "path", "") == "/insights":
            value = (
                "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "connect-src 'self'; img-src 'self' data:; base-uri 'none'; "
                "frame-ancestors 'none'; form-action 'none'; worker-src 'none'"
            )
        super().send_header(keyword, value)

    def do_POST(self):
        if self.path == workspace_access.PATH:
            return workspace_access.handle(self)
        return super().do_POST()

    def do_GET(self):
        assets = self.server.insights
        url = urlsplit(self.path)
        if self.path in assets or url.path in insights_api.ROUTES:
            host = self.headers.get("Host", "").lower()
            port = self.server.server_port
            origins = self.headers.get_all("Origin", [])
            if (
                host not in (f"{HOST}:{port}", f"localhost:{port}")
                or origins not in ([], ["http://" + host])
                or self.headers.get_all("Sec-Fetch-Site", [])
                not in ([], ["same-origin"], ["none"])
            ):
                return send(self, {"error": "Local requests only."}, 403)
            if self.path in assets:
                _, mime, body = assets[self.path]
                return send(self, body, mime=mime)
            if self.path != url.geturl():
                return send(self, {"error": "Invalid Insights request."}, 400)
        return super().do_GET()

    def dispatch(self, app, url):
        if url.path in recording_library.FIELDS:
            return recording_library.reply(app, url, self.headers)
        if url.path in insights_api.ROUTES:
            return insights_api.public_read(app, url, self.headers)
        return super().dispatch(app, url)

    def run(self, app, url):
        reply = super().run(app, url)
        if url.path == "/api/mode" and reply[0] == 200:
            active = {"workspace": True} if self.server.workspace is not None else {}
            return 200, dict(reply[1], library=bool(app.library), **active)
        if url.path in insights_api.ROUTES:
            # The base handler labels all byte responses as text downloads.
            return reply[0], reply[1], "application/json"
        return reply


@contextmanager
def dashboard(
    demo,
    port=PORT,
    *,
    insights=False,
    recording=None,
    library=(),
    workspace=None,
    allow_watch=False,
):
    if workspace is not None and not insights:
        raise ValueError("A workspace requires --insights.")
    if allow_watch and (workspace is None or demo):
        raise ValueError("Public monitoring requires a public workspace.")
    if library and (demo or not insights):
        raise ValueError("--library requires --insights without --demo.")
    tape = None
    if recording is not None:
        if demo:
            raise ValueError("--recording cannot be used with --demo.")
        if not Path(recording).is_dir():
            raise ValueError("--recording requires an existing recording directory.")
        tape = Recording(Path(recording), index_mode="manual")
    sources = recording_library.configure(library, tape) if insights else {}
    assets = insights_assets.export_files(insights_assets.DIST) if insights else None
    with tempfile.TemporaryDirectory() as tmp:
        app = Dashboard(Path(tmp) if demo else home(), tmp, demo=demo, tape=tape)
        app.library = sources
        service = (
            running(workspace, demo, app.client, allow_watch)
            if workspace is not None
            else nullcontext()
        )
        with (
            Server((HOST, port), app, handler=InsightsPage if insights else AppPage) as server,
            service as desk,
        ):
            server.workspace = desk
            server.insights = assets
            server.deadline = 8
            yield server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="use synthetic data")
    parser.add_argument(
        "--workspace", action="store_true", help="enable the local Insights workspace"
    )
    parser.add_argument(
        "--allow-watch",
        action="store_true",
        help="permit explicitly armed public wallet checks until exit",
    )
    parser.add_argument(
        "--insights", action="store_true", help="open the built local Insights client"
    )
    parser.add_argument(
        "--recording",
        type=Path,
        metavar="DIR",
        help="read an existing recording without building an index",
    )
    parser.add_argument(
        "--library",
        action="append",
        default=[],
        metavar="NAME=ABS_PATH",
        help="add a named local recording for Insights (repeat for up to eight total)",
    )
    parser.add_argument("--no-browser", action="store_true", help="print the link only")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument(
        "--check-updates",
        action="store_true",
        help="Check GitHub once at startup, except in demo mode",
    )
    args = parser.parse_args()
    try:
        service = {}
        if args.workspace:
            service["workspace"] = home() / "research"
        if args.allow_watch:
            service["allow_watch"] = True
        with dashboard(
            args.demo,
            insights=args.insights,
            recording=args.recording,
            library=args.library,
            **service,
        ) as server:
            page = "insights" if args.insights else "overview"
            url = f"http://127.0.0.1:{server.server_port}/{page}"
            mode = "Synthetic demo" if args.demo else "Read only"
            print(f"{VERSION} | {mode}\n{url}", flush=True)
            print("Keep this window open. Press Ctrl+C here to quit.", flush=True)
            if args.check_updates and not args.demo:
                threading.Thread(target=announce, daemon=True).start()
            if not args.no_browser:
                try:
                    if not webbrowser.open(url):
                        print("Open the link above in your browser.")
                except OSError, webbrowser.Error:
                    print("Open the link above in your browser.")
            server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        return 0
    except sqlite3.Error:
        print("The workspace is in use or unavailable. Check local storage and other windows.")
        return 1
    except ValueError as error:
        print(f"Could not start Polywitness. {error}")
        return 1
    except OSError as error:
        print(f"Could not start Polywitness on {HOST}:{PORT}. {error}")
        print("Check the port and your temporary directory. No other server was opened.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
