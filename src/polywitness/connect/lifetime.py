"""Own one foreground child. The guard waits for the parent before starting it."""

import os
import signal
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path


def windows_job(process):
    # The guard has not started the foreground child yet. Descendants inherit
    # membership, but the only handle to the job belongs to the parent.
    import ctypes as c
    from ctypes import wintypes as w

    kernel = c.WinDLL("kernel32", use_last_error=True)

    def api(name, result, *args):
        fn = getattr(kernel, name)
        fn.argtypes = args
        fn.restype = result
        return fn

    create = api("CreateJobObjectW", w.HANDLE, w.LPVOID, w.LPCWSTR)
    close = api("CloseHandle", w.BOOL, w.HANDLE)
    configure = api("SetInformationJobObject", w.BOOL, w.HANDLE, c.c_int, w.LPVOID, w.DWORD)
    assign = api("AssignProcessToJobObject", w.BOOL, w.HANDLE, w.HANDLE)

    class Basic(c.Structure):
        _fields_ = [
            ("per_process", c.c_longlong),
            ("per_job", c.c_longlong),
            ("flags", w.DWORD),
            ("minimum", c.c_size_t),
            ("maximum", c.c_size_t),
            ("count", w.DWORD),
            ("affinity", c.c_size_t),
            ("priority", w.DWORD),
            ("scheduling", w.DWORD),
        ]

    class Extended(c.Structure):
        _fields_ = [("basic", Basic), ("io", c.c_ulonglong * 6), ("memory", c.c_size_t * 4)]

    limits = Extended()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    handle = create(None, None)
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        if not configure(handle, 9, c.byref(limits), c.sizeof(limits)) or not assign(
            handle, int(process._handle)
        ):
            raise c.WinError(c.get_last_error())
    except BaseException:
        close(handle)
        raise
    return lambda: close(handle)


class Foreground:
    def __init__(self, args, *, deadline=None):
        self.release = None
        self.pipe_lock = threading.Lock()
        # A Windows venv launcher could create the interpreter before job assignment.
        python = getattr(sys, "_base_executable", None) or sys.executable
        if deadline is None:
            deadline = time.monotonic() + 28800
        self.child = subprocess.Popen(
            [python, "-I", str(Path(__file__).resolve()), str(deadline), *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=os.name != "nt",
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        try:
            if os.name == "nt":
                self.release = windows_job(self.child)
            self.child.stdin.write(b"1")
            self.child.stdin.flush()
        except BaseException:
            self.stop()
            raise

    def request_stop(self):
        with self.pipe_lock, suppress(OSError):
            self.child.stdin.close()

    def stop(self):
        try:
            self.request_stop()
            try:
                self.child.wait(timeout=7)
            except subprocess.TimeoutExpired:
                if os.name != "nt":
                    with suppress(ProcessLookupError):
                        os.killpg(self.child.pid, signal.SIGKILL)
                else:
                    self.child.kill()
                self.child.wait(timeout=3)
        finally:
            if os.name != "nt":
                with suppress(ProcessLookupError):
                    os.killpg(self.child.pid, signal.SIGKILL)
            if self.release:
                self.release()
                self.release = None
            self.child.stdout.close()


def guard():
    if sys.stdin.buffer.read(1) != b"1":
        return 1
    windows = os.name == "nt"
    deadline = float(sys.argv[1])
    if time.monotonic() >= deadline:
        return 0
    with subprocess.Popen(
        sys.argv[2:],
        stdin=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    ) as proc:
        stopping = threading.Lock()

        def stop_child():
            # EOF and expiry can coincide. Share one signal and one grace period.
            with stopping:
                if proc.poll() is not None:
                    return
                with suppress(OSError):
                    proc.send_signal(signal.CTRL_BREAK_EVENT if windows else signal.SIGINT)
                try:
                    proc.wait(timeout=5 if windows else 3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()

        def stop_on_eof():
            try:
                os.read(sys.stdin.fileno(), 1)
            finally:
                stop_child()

        threading.Thread(target=stop_on_eof, daemon=True).start()
        # A stalled parent cannot extend the window. Monotonic timestamps are
        # shared across processes, so startup time also counts.
        # Windows process waits can exclude sleep. Recheck the clock on wake.
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                return proc.wait(timeout=min(remaining, 0.5))
            except subprocess.TimeoutExpired:
                continue
        stop_child()
        return 0


if __name__ == "__main__":
    sys.exit(guard())
