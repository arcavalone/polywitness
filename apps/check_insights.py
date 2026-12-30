"""Exercise the optional desktop export in Chrome without contacting a venue.

Run with PYTHONPATH=src from the repository after making the Expo web export.
Install Playwright for Node and Chrome separately. Uses fresh browser contexts.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import desktop

from polywitness.demo.generate import recording
from polywitness.http import Response

ADDRESS = "0x" + "0" * 39 + "a"
PAGE = {"limit": 25, "offset": 0, "has_more": False, "next_cursor": None}


class Venue:
    """Fixed local replies for exercised venue reads. No network fallback."""

    def __init__(self):
        self.attempts = []
        self.readings = 0
        self.day = int(time.time() // 86400) * 86400

    def request(self, url, **options):
        name = urlsplit(url).path.rsplit("/", 1)[-1]
        self.attempts.append(name)
        if name == "leaderboard":
            rows = [
                dict(
                    user_id=ADDRESS, user_name="Example Rain", rank=1, pnl="44", volume="5000"
                ),
            ]
            reply = dict(data=rows, pagination=PAGE)
        elif name == "markets":
            reply = [
                dict(
                    conditionId="0x" + "a" * 64,
                    question="A rainy morning?",
                    active=True,
                    closed=False,
                    outcomes='["Rain","Dry"]',
                    outcomePrices='["0.57","0.43"]',
                    bestBid=0.56,
                    bestAsk=0.58,
                    oneDayPriceChange=0.03,
                    volume24hr=81500,
                    liquidityNum=15200,
                )
            ]
        elif name == "user-stats":
            self.readings += 1
            value = [120, 164, 180][min(2, self.readings - 1)]
            stats = dict(
                position_pnl=value,
                realized_pnl=value - 34,
                unrealized_pnl=34,
                fees_paid="-3.65",
                fees_refunded="0.35",
                maker_rebate="0",
                taker_rebate="0",
                reward_income="1.5",
            )
            reply = {"data": {"all_time_pnl": stats}}
        elif name == "user-pnl":
            if self.readings >= 3:
                return Response(503, b"{}", {})
            points = [
                dict(
                    timestamp=self.day - i * 86400,
                    position_pnl=(120 if self.readings == 1 else 164) - i * 3,
                )
                for i in range(9)
            ]
            reply = {"data": {"points": points}}
        elif name == "activity":
            rows = [
                dict(
                    proxy_wallet=ADDRESS,
                    type="TRADE",
                    title="Rain by noon?",
                    condition_id="0x" + "a" * 64,
                    outcome="Rain",
                    token_id="1",
                    timestamp=3,
                    size=50,
                    usdc_size="28.57",
                    price="0.5714",
                    side="BUY",
                )
            ]
            reply = dict(data=rows, pagination=PAGE)
        else:
            raise AssertionError("Unexpected fixture request")
        return Response(200, json.dumps(reply).encode(), {})


@contextmanager
def serve(demo, tape, venue, workspace=None):
    with ExitStack() as stack:
        s = stack.enter_context(
            desktop.dashboard(demo, 0, insights=True, recording=tape, workspace=workspace)
        )
        stack.enter_context(patch.object(s.api.client.transport, "request", venue.request))
        stack.enter_context(patch.object(s.api.client.bucket, "wait"))
        worker = threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.1})
        worker.start()
        try:
            yield f"http://127.0.0.1:{s.server_port}/insights"
        finally:
            s.shutdown()
            worker.join(5)


@contextmanager
def packaged_demo():
    """Exercise the bundled app, including its actual assets and notices."""
    folder = Path("dist/Polywitness")
    exe = folder / ("Polywitness.exe" if sys.platform == "win32" else "Polywitness")
    notices = folder / "licenses/THIRD-PARTY-NOTICES.txt"
    dist = Path(__file__).resolve().parent / "mobile/dist"
    assert notices.read_bytes() == (dist / notices.name).read_bytes()
    with subprocess.Popen(
        [exe, "--demo", "--insights", "--no-browser"], stdout=subprocess.PIPE, text=True
    ) as proc:
        try:
            assert "Synthetic demo" in proc.stdout.readline()
            url = proc.stdout.readline().strip()
            assert url == "http://127.0.0.1:18718/insights"
            for route, (_, _, body) in desktop.insights_assets.export_files(dist).items():
                conn = HTTPConnection("127.0.0.1", 18718, timeout=5)
                try:
                    conn.request("GET", route)
                    response = conn.getresponse()
                    assert response.status == 200 and response.read() == body
                finally:
                    conn.close()
            yield url
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)


def check(directory, output, packaged):
    tape = recording(directory / "rain")

    def read_tape():
        return {
            p: (p.stat().st_mtime_ns, p.read_bytes()) for p in tape.rglob("*") if p.is_file()
        }

    before = read_tape()
    fixture = Venue()
    offline = Venue()
    with (
        patch.dict(
            os.environ,
            {"POLYWITNESS_OFFLINE": "1", "POLYWITNESS_HOME": str(directory / "user")},
        ),
        patch.object(desktop, "home", return_value=directory / "user"),
        packaged_demo() if packaged else serve(True, None, offline) as demo,
        serve(False, tape, fixture) as integrated,
        serve(True, None, offline, directory / "workspace") as workspace,
        serve(False, None, offline, directory / "large-library") as large,
    ):
        script = Path(__file__).with_name("check-insights.cjs")
        subprocess.run(
            ["node", str(script), demo, integrated, output, workspace, large],
            check=True,
            timeout=300,
        )
    assert not offline.attempts
    assert fixture.readings == 3 and len(fixture.attempts) == 11, fixture.attempts
    assert fixture.attempts.count("markets") == 1
    assert before == read_tape(), "A file in the recording changed"
    print("Fixture transport verified. Demo made no reads and the recording is unchanged.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packaged", action="store_true", help="Use the local packaged demo")
    parser.add_argument(
        "--output", default="", help="Optional folder for synthetic screenshots"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        check(Path(temp).resolve(), args.output, args.packaged)
