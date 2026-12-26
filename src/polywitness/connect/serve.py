"""Foreground-only private transport. The controller never edits existing routes."""

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from .lifetime import Foreground

PORT = 8443
STATUS = ("serve", "status", "--json")
DEVICE = ("status", "--json")


class Problem(RuntimeError):
    pass


class Ended(Problem):
    def __init__(self):
        super().__init__("Phone access ended.")


def reserved(config, port):
    if isinstance(config, dict):
        return any(
            key.split(":")[-1] == str(port) or reserved(value, port)
            for key, value in config.items()
        )
    if isinstance(config, list):
        return any(reserved(value, port) for value in config)
    return False


class Runner:
    def __init__(self):
        name = "tailscale.exe" if os.name == "nt" else "tailscale"
        self.exe = None
        for folder in os.get_exec_path():
            root = Path(folder)
            if not root.is_absolute() or root.resolve() == Path.cwd().resolve():
                continue
            item = root / name
            if item.is_file() and os.access(item, os.X_OK):
                self.exe = str(item)
                break
        if not self.exe:
            raise Problem("Tailscale is required for phone access.")

    def status(self, args, timeout=5):
        if args not in (STATUS, DEVICE):
            raise Problem("Unknown status request.")
        try:
            data = json.loads(
                subprocess.check_output(
                    [self.exe, *args],
                    timeout=timeout,
                    stdin=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            )
            if data is None and args == STATUS:
                return {}
            if isinstance(data, dict):
                return data
        except OSError, ValueError, subprocess.SubprocessError:
            pass
        raise Problem("Cannot read Tailscale status.")

    def launch(self, args, *, deadline):
        if (
            len(args) != 3
            or args[:2] != ("serve", f"--https={PORT}")
            or not re.fullmatch(re.escape("http://127.0.0.1:") + r"[1-9][0-9]{0,4}", args[2])
            or int(args[2].split(":")[-1]) > 65535
        ):
            raise Problem("Invalid private transport.")
        return Foreground([self.exe, *args], deadline=deadline)


class Serve:
    def __init__(self, run):
        self.run = run
        self.process = None
        self.stopping = threading.Event()
        self.bad = threading.Event()
        self.ready = threading.Event()

    def inspect(self):
        device = self.run.status(DEVICE)
        current = device.get("Self")
        dns = current.get("DNSName") if isinstance(current, dict) else None
        name = dns.removesuffix(".").lower() if isinstance(dns, str) else ""
        if (
            device.get("BackendState") != "Running"
            or len(name) > 253
            or "." not in name
            or not all(
                re.fullmatch("[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", p) for p in name.split(".")
            )
        ):
            raise Problem("No active private DNS name. Check Tailscale.")
        self.rp = name
        self.host = f"{name}:{PORT}"
        self.origin = "https://" + self.host
        return self.origin

    def _monitor(self, stream):
        try:
            while chunk := stream.readline(4097):
                line = chunk.decode(errors="replace").strip()
                if len(chunk) > 4096 or any(
                    url.rstrip("/") != self.origin and url != self.target
                    for url in re.findall(r"https?://[^\s]+", line)
                ):
                    self.bad.set()
                    return
                if line.rstrip("/") == self.origin:
                    self.ready.set()
        finally:
            self.bad.set()

    def start(self, local, *, deadline, timeout=20):
        self.before = self.run.status(STATUS)
        if self.stopping.is_set():
            raise Ended()
        if reserved(self.before, PORT):
            raise Problem(f"Private port {PORT} is configured. Check tailscale serve status.")
        self.target = f"http://127.0.0.1:{local}"
        self.process = self.run.launch(
            ("serve", f"--https={PORT}", self.target), deadline=deadline
        )
        # The watchdog may have fired while launch was still returning.
        if self.stopping.is_set():
            self.process.request_stop()
            raise Ended()
        threading.Thread(
            target=self._monitor, args=(self.process.child.stdout,), daemon=True
        ).start()
        if not self.ready.wait(0):
            until = time.monotonic() + timeout
            while not self.ready.wait(0.1):
                if not self.alive() or time.monotonic() >= until:
                    break
        if self.stopping.is_set():
            raise Ended()
        if not self.ready.is_set() or not self.alive():
            raise Problem("No verified private address. Check sign-in and HTTPS availability.")

    def alive(self):
        return (
            not self.bad.is_set()
            and self.process is not None
            and self.process.child.poll() is None
        )

    def request_stop(self):
        """Signal the guard only. The main thread still owns cleanup and status checks."""
        self.stopping.set()
        process = self.process
        if process is not None:
            process.request_stop()

    def stop(self):
        if self.process is None:
            return
        process, self.process = self.process, None
        process.stop()
        until = time.monotonic() + 5
        while (left := until - time.monotonic()) > 0:
            try:
                if self.run.status(STATUS, timeout=left) == self.before:
                    return
            except Problem:
                pass
            time.sleep(0.1)
        raise Problem(
            "Could not confirm the original configuration. Check tailscale serve status. Nothing was reset."
        )
