"""Exercise the actual packaged program without visiting a live wallet."""

import json
import subprocess
import sys
from http.client import HTTPConnection
from pathlib import Path

exe = Path("dist/Polywitness/Polywitness" + (".exe" if sys.platform == "win32" else ""))
with subprocess.Popen(
    [exe, "--no-browser", "--demo"], stdout=subprocess.PIPE, text=True
) as proc:
    try:
        if "Synthetic demo" not in proc.stdout.readline():
            raise RuntimeError("Demo startup failed")
        if proc.stdout.readline().strip() != "http://127.0.0.1:18718/overview":
            raise RuntimeError("Unexpected origin")
        for path in [
            "/overview",
            "/kalshi",
            "/api/kalshi/markets",
            "/",
            "/icon.png",
            "/polywitness.webmanifest",
            "/app-192.png",
            "/app-512.png",
            "/api/mode",
            "/api/overview",
        ]:
            connection = HTTPConnection("127.0.0.1", 18718, timeout=10)
            try:
                connection.request("GET", path)
                response = connection.getresponse()
                body = response.read()
                if response.status != 200 or not body:
                    raise RuntimeError(path)
                if path.startswith("/api/") and not json.loads(body)["demo"]:
                    raise RuntimeError("Demo mode missing")
            finally:
                connection.close()
        print("Packaged demo passed")
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)
