"""Single writer per wallet, including during stale owner replacement."""

import json
import os
import time
from contextlib import contextmanager


def alive(pid):
    if os.name == "nt":
        # os.kill(pid, 0) can terminate the target on Windows.
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER
        try:
            return kernel.WaitForSingleObject(handle, 0) != 0
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def reserve(guard):
    # Keep a stable inode. Two contenders must never both unlink an old
    # owner's file after one of them has already installed its replacement.
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)


@contextmanager
def exclusive(root):
    root.mkdir(parents=True, exist_ok=True)
    lock = root / "collect.lock"
    busy = "Another collector holds this wallet folder"
    with (root / ".collect.guard").open("a+b") as guard:
        try:
            reserve(guard)
        except OSError as exc:
            raise BlockingIOError(busy) from exc
        if lock.exists():
            try:
                pid = json.loads(lock.read_bytes())["pid"]
            except ValueError, TypeError, KeyError:
                # A crash between creation and publication leaves no owner.
                pid = None
            if isinstance(pid, int) and pid > 0 and alive(pid):
                raise BlockingIOError(f"{busy} (pid {pid})")
            lock.unlink()
        owner = lock.open("x", encoding="utf8")
        try:
            with owner:
                json.dump(dict(pid=os.getpid(), started=time.time()), owner)
            yield
        finally:
            lock.unlink()
