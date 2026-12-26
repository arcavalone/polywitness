"""Local desktop entry point. The browser is a client, never the server owner."""

import argparse
import http.client
import re
import tempfile
import threading
import webbrowser
from contextlib import contextmanager
from pathlib import Path

from polywitness import __version__
from polywitness.paths import home
from polywitness.tape.api import Server, send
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


@contextmanager
def dashboard(demo, port=PORT):
    with tempfile.TemporaryDirectory() as tmp:
        app = Dashboard(Path(tmp) if demo else home(), tmp, demo=demo)
        with Server((HOST, port), app, handler=AppPage) as server:
            server.deadline = 8
            yield server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="use synthetic data")
    parser.add_argument("--no-browser", action="store_true", help="print the link only")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument(
        "--check-updates",
        action="store_true",
        help="Check GitHub once at startup, except in demo mode",
    )
    args = parser.parse_args()
    try:
        with dashboard(args.demo) as server:
            url = f"http://127.0.0.1:{server.server_port}/overview"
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
    except OSError as error:
        print(f"Could not start Polywitness on {HOST}:{PORT}. {error}")
        print("Check the port and your temporary directory. No other server was opened.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
