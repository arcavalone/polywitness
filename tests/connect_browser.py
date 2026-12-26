"""Offline browser adapter check. Chrome and Playwright required."""

import json
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from polywitness.connect.phone import Store
from polywitness.connect.server import adapter
from polywitness.connect.session import Session
from polywitness.web.server import Dashboard, Page
from tests import FLAGS


class Sample:
    def __init__(self, folder):
        self.dashboard = Dashboard(Path(folder), folder, demo=True)

    def reply(self, path, params, wallet, deadline):
        if hasattr(self.dashboard, "reply"):
            return self.dashboard.reply(path, params, wallet, deadline)
        page = object.__new__(Page)
        page.headers = {}
        status, data = page.overview(self.dashboard, path, params, True)
        return status, json.dumps(data).encode(), "application/json"


def main():
    with tempfile.TemporaryDirectory() as folder:
        s = Session(time.monotonic, 900, Store(folder), "localhost", "http://localhost")
        files = {"/": (b"<!doctype html><script>window.inlineRan=true</script>", "text/html")}
        with adapter(
            Sample(folder), s, "localhost", s.origin, files=files, paths={"/api/overview"}
        ) as server:
            server.host = f"localhost:{server.server_port}"
            s.origin = "http://" + server.host
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                with subprocess.Popen(
                    ["node", str(Path(__file__).with_suffix(".cjs"))],
                    creationflags=FLAGS,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                ) as child:
                    timer = threading.Timer(90, child.kill)
                    timer.start()
                    try:
                        print(
                            json.dumps(dict(url=s.origin, code=s.pair())),
                            file=child.stdin,
                            flush=True,
                        )
                        s.confirm(child.stdout.readline().strip())
                        print("confirmed", file=child.stdin, flush=True)
                        child.stdin.close()
                        if child.stdout.readline().strip() != "passed" or child.wait(65):
                            raise RuntimeError("Browser checks failed")
                        print(
                            "Virtual phone: pair, unlock, three sample routes, close, reconnect, storage and CSP passed"
                        )
                    finally:
                        timer.cancel()
                        if child.poll() is None:
                            child.kill()
            finally:
                s.end()
                server.shutdown()
                t.join()


if __name__ == "__main__":
    main()
