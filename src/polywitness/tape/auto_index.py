"""Coordinate low-priority replay indexing, with at most one child at a time."""

import json
import logging
import os
import queue
import signal
import subprocess
import sys
import threading
import time

from .index import build_automatic, label, skip_reason
from .recorder import DECODE_ERRORS, segment, transient_read

LOG = logging.getLogger("polywitness")
FLAGS = (
    subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    if os.name == "nt"
    else 0
)
# Seconds before a builder that died is started again. The pause doubles.
RELAUNCH_SECONDS = 5
RELAUNCH_LIMIT = 600


def launch(root, cache, hour, floor):
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "polywitness.tape.auto_index",
            str(root),
            str(cache),
            str(hour),
            str(floor),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=FLAGS,
    )


def close_input(process):
    try:
        process.stdin.close()
    except OSError:
        # Closing a buffered control pipe can flush a failed stop command.
        pass


def stop_live(process):
    """Request a clean exit so even a racing status 1 is distinguishable."""
    if process.poll() is not None:
        return process.wait()
    try:
        process.stdin.write(b"S")
        process.stdin.flush()
    except OSError, ValueError:
        # A child can exit (or lose its parent pipe) just after poll.
        pass
    try:
        return process.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        # Even a forced stop can race a real exit. Ignore only the expected
        # termination status on this platform, never an unrelated failure.
        try:
            process.kill()
        except OSError:
            close_input(process)
            return process.wait()
        code = process.wait()
        return 0 if code == (1 if os.name == "nt" else -signal.SIGKILL) else code


class AutoIndex:
    def __init__(self, root, cache, floor, *, live=False):
        self.root, self.cache, self.floor = root, cache, floor
        self.jobs = queue.SimpleQueue()
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self.thread = self.process = None
        self.last_build = None
        self.built = self.skipped = self.evicted = 0
        # The writer supplies only the newest hour it has actually written.
        self.live = live
        self.watching = self.active = None
        self.live_thread = self.live_process = None
        self.partial = self.partial_skipped = 0
        self.reported_exit = None
        self.delay, self.retry = 0, None

    def start(self):
        thread = threading.Thread(target=self._run, name="replay index", daemon=True)
        try:
            thread.start()
        except RuntimeError as exc:
            LOG.warning("Could not start automatic replay indexing: %s", exc)
        else:
            self.thread = thread

    def submit(self, hour):
        if self.watching == hour:
            self.watching = None
        if self.thread is None:
            self._record(hour, "builder unavailable")
        else:
            self.jobs.put(hour)

    def stop(self):
        self.stopping.set()
        with self.lock:
            if self.process is not None:
                try:
                    self.process.kill()
                except OSError:
                    self.process.stdin.close()
        self.jobs.put(None)
        if self.thread is not None:
            self.thread.join()

    def status(self):
        with self.lock:
            return dict(
                last_build=self.last_build,
                built=self.built,
                skipped=self.skipped,
                evicted=self.evicted,
                partial=self.partial,
                partial_skipped=self.partial_skipped,
            )

    def _skip_live(self, reason):
        with self.lock:
            self.partial_skipped += 1
        LOG.warning("Skipping live replay index: %s", reason)

    def _drain(self, process):
        try:
            for line in process.stdout:
                event, value = json.loads(line)
                if event in ("result", "skipped", "retry"):
                    # A terminal error can be followed by a nonzero exit.
                    # Per-publication skips do not account for a later crash.
                    self.reported_exit = None if event == "skipped" else event
                    self._skip_live(value)
                else:
                    with self.lock:
                        if event == "evicted":
                            self.evicted += 1
                        elif event == "partial":
                            self.partial += 1
        except DECODE_ERRORS as exc:
            self.reported_exit = "result"
            self._skip_live(skip_reason(exc))

    def _end_live(self):
        # Only the coordinator touches these handles. Reap the child before
        # offering the cache lock to the final build.
        process = self.live_process
        if process is not None:
            code = stop_live(process)
            if self.live_thread is not None:
                self.live_thread.join()
            close_input(process)
            process.stdout.close()
            self.live_process = self.live_thread = None
            if code and self.reported_exit != "result":
                if self.reported_exit != "retry":
                    self._skip_live(f"builder stopped (exit status {code})")
                self._relaunch()
        self.reported_exit = None
        self.active = None

    def _relaunch(self):
        # Nothing else resumes this hour. A builder that reported why it
        # stopped for good would stop again, so its exit does not get here.
        self.delay = min(self.delay * 2 or RELAUNCH_SECONDS, RELAUNCH_LIMIT)
        self.retry = time.monotonic() + self.delay

    def _poll(self):
        from .index_live import FOLD_BYTES

        hour = self.watching
        if self.active == hour:
            if self.live_process is not None and self.live_process.poll() is not None:
                self._end_live()
                self.active = hour
            if self.retry is None or time.monotonic() < self.retry:
                return
        else:
            self._end_live()
            self.delay = 0
        self.retry = None
        if hour is None:
            return
        try:
            if segment(self.root, hour).stat().st_size < FOLD_BYTES:
                self.active = None
                return
            self.active = hour
            process = launch(self.root, self.cache, f"live-{hour}", self.floor)
            self.live_process = process
            thread = threading.Thread(target=self._drain, args=(process,), daemon=True)
            thread.start()
            self.live_thread = thread
        except (OSError, RuntimeError) as exc:
            self._end_live()
            self.active = hour
            self._skip_live(skip_reason(exc))
            self._relaunch()

    def _record(self, hour, reason):
        result = dict(hour=label(hour), result="built")
        with self.lock:
            if reason is None:
                self.built += 1
            else:
                self.skipped += 1
                result.update(result="skipped", reason=reason)
            self.last_build = result
        if reason is not None:
            LOG.warning(
                "Skipping automatic replay index for %s UTC: %s", result["hour"], reason
            )

    def _run(self):
        # The live child has the same priority, parent pipe and cache guard as
        # a sealed build. It never runs concurrently with one from this recorder.
        while True:
            try:
                hour = self.jobs.get(timeout=0.5 if self.live else None)
            except queue.Empty:
                if not self.stopping.is_set():
                    self._poll()
                continue
            self._end_live()
            if hour is None:
                return
            if self.stopping.is_set():
                self._record(hour, "recorder stopped")
                continue
            try:
                reason = self._build(hour)
            except Exception as exc:
                reason = skip_reason(exc)
            self._record(hour, reason)

    def _build(self, hour):
        process = launch(self.root, self.cache, hour, self.floor)
        reason = "builder exited without a result"
        try:
            with self.lock:
                self.process = process
                if self.stopping.is_set():
                    process.kill()
            for line in process.stdout:
                event, value = json.loads(line)
                if event == "evicted":
                    with self.lock:
                        self.evicted += 1
                elif event == "result":
                    reason = value
            returncode = process.wait()
        finally:
            with self.lock:
                self.process = None
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdin.close()
            process.stdout.close()
        if returncode:
            return (
                "recorder stopped"
                if self.stopping.is_set()
                else f"builder stopped (exit status {returncode})"
            )
        return reason


def watch_parent():
    # A requested stop is distinct from an unexpected loss of the parent.
    code = 1
    try:
        if os.read(sys.stdin.fileno(), 1) == b"S":
            code = 0
    finally:
        os._exit(code)


def child(root, cache, hour, floor):
    if os.name != "nt":
        os.nice(10)
    threading.Thread(target=watch_parent, daemon=True).start()

    def send(event, value):
        print(json.dumps([event, value]), flush=True)

    try:
        if hour.startswith("live-"):
            from .index_live import follow

            follow(root, cache, int(hour.removeprefix("live-")), int(floor), send)
            return
        build_automatic(root, cache, int(hour), int(floor), lambda h: send("evicted", h))
    except Exception as exc:
        if hour.startswith("live-") and transient_read(exc):
            # The recorder starts this hour again later. A result is final.
            send("retry", skip_reason(exc))
            sys.exit(1)
        send("result", skip_reason(exc))
    else:
        send("result", None)


if __name__ == "__main__":
    child(*sys.argv[1:])
